"""Ray's morning digest (DAILY1, 17 Dec 2026): ONE short Telegram message at 09:00 in Ray's time zone (Tbilisi) about
YESTERDAY - the bot's UK day - plus the decisions waiting for him. It is read in the chat; the Mini App is not needed.

  forms accepted / failed / skipped, emails sent, replies by type (leads, declined, stop, automatic, bounces), the new
  warm leads by firm name, AI calls placed and how they ended, and the numbered list of open decisions
  (OPEN_DECISIONS below - the one place they are kept).

Read-only: it changes nothing but its own 'sent today' mark (kv morning_digest_sent). Never an email address, a phone
number or a person's name: a reply with no firm shows its web domain, or 'a free-mail sender'. The time, the time zone
and the switch are in config/limits.yaml (morning_digest: on / time / tz); the 18:00 UK end-of-day report and /today
are unchanged. Notification kind 'morning' (Settings -> Notifications), ping by default.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

DEFAULT_TIME = "09:00"
DEFAULT_TZ = "Asia/Tbilisi"
KV_SENT = "morning_digest_sent"          # Ray's local date of the last digest sent

# the same 'a person wants something' categories as report.interested_today
LEAD_CATS = ("approved", "interested", "job", "price", "certs", "call", "keep_on_file", "question")
AUTO_CATS = ("autoack", "newsletter", "ooo")
STOP_CATS = ("stop", "complaint")

# The decisions waiting for Ray - kept HERE only (stable id + one line). Ray answers them with /decisions or the
# digest's 'Answer decisions' button (leadbot/decisions.py: the answer is only recorded). When a release applies
# Ray's answer, remove its line (and say what he decided in the commit message). Short: they are read on a phone.
OPEN_DECISIONS: tuple[tuple[str, str], ...] = (
    ("surveyors", "Surveyors: keep contacting building / home-buyer surveyors, or drop them? (rule built, OFF)"),
    ("register_proof", "Company proof: for Companies House register firms, is the exact company name on its own "
                       "website enough without a postcode? (built, OFF; the stricter rule stays until you say)"),
    ("email_pace", "Email pace: raise sales@ to the 80-a-weekday plan once the mailbox looks healthy?"),
    ("quote_forms", "Quote-only forms: when a firm's only form is a quote request asking for job details - skip it "
                    "(now) or use it?"),
    ("prs_members", "PRS member list: read it as a lead source (company name, postcode, website only)? (built, OFF)"),
    ("rotation_pause", "Rotation watch: when it spots trouble, also pause repeat forms by itself? (now it only "
                       "messages you)"),
    # SOURCES 17 Dec (wip/sources): new firm sources, built OFF (config/limits.yaml finder.schools /
    # finder.block_secretaries); dry runs 'leadbot finder.schools --report' / 'finder.block_secretaries --report'
    ("schools", "Independent schools near London as leads (DfE school register: name + website only)? About 700 "
                "new firms, ~100 with a usable form (built, OFF)"),
    ("block_secretaries", "Block managers that Companies House lists as company secretary of block companies "
                          "(companies only)? Small: ~100 firms, ~10-15 with a usable form (built, OFF)"),
    # DECIDE1 17 Dec (VALUE1: the 8,000 Companies House searches a day ran out on 16 Dec; ICO used 1,352)
    ("ico_searches", "ICO searches: cut ICO to 400 Companies House searches per backlog run so more of the 8,000 "
                     "daily allowance goes to sources that turn into forms? (ready, not released)"),
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?:\+?\d[\d\s()-]{7,}\d)")


def settings(ctx) -> tuple[bool, str, str]:
    """(on, 'HH:MM', time zone) from config/limits.yaml morning_digest, with the defaults."""
    get = ctx.limits.get
    on = get("morning_digest", "on", default=True)
    hhmm = str(get("morning_digest", "time", default=DEFAULT_TIME) or DEFAULT_TIME)
    if not re.fullmatch(r"[0-2]\d:[0-5]\d", hhmm):
        hhmm = DEFAULT_TIME
    tz = str(get("morning_digest", "tz", default=DEFAULT_TZ) or DEFAULT_TZ)
    try:
        ZoneInfo(tz)
    except Exception:                                    # noqa: BLE001 - a bad zone name: Ray's own
        tz = DEFAULT_TZ
    return on is not False, hhmm, tz


def local_now(ctx):
    return ctx.now().astimezone(ZoneInfo(settings(ctx)[2]))


def due(ctx) -> bool:
    """Past the digest time in Ray's zone, and not sent yet on his local date."""
    on, hhmm, _tz = settings(ctx)
    if not on:
        return False
    loc = local_now(ctx)
    return loc.strftime("%H:%M") >= hhmm and ctx.db.kv_get(KV_SENT) != loc.date().isoformat()


def _utc(dt) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def yesterday_bounds(ctx):
    """[start, end) of yesterday's UK day as UTC strings, and its start (UK time)."""
    today = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=1)
    return _utc(start), _utc(today), start


def _clean(s: str | None) -> str:
    """A firm name for the chat: never an email address or a phone number."""
    t = _PHONE.sub("", _EMAIL.sub("", str(s or ""))).strip(" -·,")
    return " ".join(t.split())[:60]


def _who(name: str | None, from_addr: str | None) -> str:
    if _clean(name):
        return _clean(name)
    from .outreach_mail.common import FREEMAIL
    dom = str(from_addr or "").rsplit("@", 1)[-1].lower().strip(" >")
    if not dom or "@" not in str(from_addr or ""):
        return "a sender we couldn't match"
    return "a free-mail sender" if dom in FREEMAIL else dom


def numbers(ctx) -> dict:
    """Yesterday's numbers (UK day). Same tables and rules as report.daily_report, with an end to the window."""
    from . import report as R
    db = ctx.db
    a, b, start = yesterday_bounds(ctx)
    cond, col = R._done_sql(ctx)
    rows = db.all(f"SELECT kind, ({R.UNCONF_SQL}) AS unconf, COUNT(*) n FROM messages WHERE channel='form' AND {cond} "
                  f"AND {col}>=? AND {col}<? GROUP BY kind, unconf", (a, b))
    done = sum(r["n"] for r in rows)
    rotation = sum(r["n"] for r in rows if r["kind"] == "rotation")
    failed = db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' AND "
                       "COALESCE(sent_at, created_at)>=? AND COALESCE(sent_at, created_at)<?", (a, b), 0)
    reasons: dict[str, int] = {}
    for r in db.all("SELECT data FROM events WHERE type='form_skipped' AND ts>=? AND ts<?", (a, b)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            d = {}
        k = R._friendly(d.get("reason"))
        reasons[k] = reasons.get(k, 0) + 1
    captcha = reasons.pop("CAPTCHA form, skipped", 0)
    status, ecol = ("dry_run", "created_at") if ctx.dry_run else ("sent", "sent_at")
    emails = db.scalar(f"SELECT COUNT(*) FROM messages WHERE channel='email' AND status=? AND {ecol}>=? AND {ecol}<? "
                       "AND kind NOT IN ('reply','apology')", (status, a, b), 0)
    cats = {r["c"]: r["n"] for r in db.all("SELECT COALESCE(category,'other') c, COUNT(*) n FROM replies "
                                           "WHERE received_at>=? AND received_at<? GROUP BY 1", (a, b))}
    replies = {"leads": sum(cats.get(c, 0) for c in LEAD_CATS), "declined": cats.get("declined", 0),
               "stop": sum(cats.get(c, 0) for c in STOP_CATS), "automatic": sum(cats.get(c, 0) for c in AUTO_CATS),
               "bounces": cats.get("bounce", 0)}
    replies["other"] = sum(cats.values()) - sum(replies.values())
    warm, seen = [], set()
    for r in db.all("SELECT r.category, r.from_addr, r.firm_id, f.name FROM replies r LEFT JOIN firms f ON "
                    "f.id=r.firm_id WHERE r.received_at>=? AND r.received_at<? AND r.category IN (" +
                    ",".join("?" * len(LEAD_CATS)) + ") ORDER BY r.received_at", (a, b, *LEAD_CATS)):
        who = _who(r["name"], r["from_addr"])
        key = r["firm_id"] or who
        if key in seen:
            continue
        seen.add(key)
        warm.append(f"{who} ({R.REPLY_LABELS.get(r['category'], r['category'])})")
    calls = {"placed": 0, "test": 0, "outcomes": {}}
    try:
        for r in db.all("SELECT test, COALESCE(outcome, state) o, COUNT(*) n FROM voice_calls WHERE started_at>=? "
                        "AND started_at<? GROUP BY test, o", (a, b)):
            calls["placed"] += r["n"]
            calls["test"] += r["n"] if r["test"] else 0
            calls["outcomes"][r["o"]] = calls["outcomes"].get(r["o"], 0) + r["n"]
        if calls["placed"]:                              # HUMAN-D2: the conversion funnel, counts only
            from .voice.quality import summary_line
            calls["funnel"] = summary_line(ctx, a, b)
    except Exception:                                    # noqa: BLE001 - no voice_calls table yet: no calls
        pass
    return {"day": start, "forms_done": done, "forms_rotation": rotation, "forms_new": done - rotation,
            "forms_failed": failed, "forms_skipped": sum(reasons.values()) + captcha, "captcha": captcha,
            "skip_top": sorted(reasons.items(), key=lambda kv: -kv[1])[:2], "target": R.forms_target(ctx),
            "emails": emails, "replies": replies, "warm": warm, "calls": calls}


CALL_WORDS = {"talked": "talked", "opted_out": "asked not to be called", "voicemail": "voicemail",
              "no_answer": "no answer", "no_conversation": "no conversation", "error": "line error",
              "failed": "didn't connect"}


def render(ctx, n: dict | None = None) -> str:
    from . import report as R
    n = n or numbers(ctx)
    lines = [f"☀️ Morning digest · {n['day']:%a %d %b} (yesterday, UK day)"]
    if ctx.dry_run:
        lines.append("🧪 DRY RUN: nothing was really sent")
    if getattr(ctx, "paused", False) or getattr(ctx, "forms_paused", False):
        lines.append("⏸ " + " · ".join(x for x in ("Bot is PAUSED (/resume)" if ctx.paused else "",
                                                   "Forms paused (/resume_forms)" if ctx.forms_paused else "") if x))
    skip = ", ".join(f"{k} {v}" for k, v in n["skip_top"])
    lines.append(f"📝 Forms {'filled' if ctx.dry_run else 'accepted'}: {n['forms_done']} of {n['target']}"
                 f"{R._pct(n['forms_done'], n['target'])} · {n['forms_new']} new, {n['forms_rotation']} rotation")
    lines.append(f"   {n['forms_failed']} failed · {n['forms_skipped']} skipped (CAPTCHA {n['captcha']}"
                 + (f"; {skip}" if skip else "") + ")")
    lines.append(f"✉️ Emails {'drafted' if ctx.dry_run else 'sent'}: {n['emails']}")
    rp = n["replies"]
    parts = [f"{rp['leads']} lead{'s' if rp['leads'] != 1 else ''}", f"{rp['declined']} declined",
             f"{rp['stop']} stop", f"{rp['automatic']} automatic", f"{rp['bounces']} bounced"]
    if rp["other"]:
        parts.append(f"{rp['other']} other")
    lines.append("💬 Replies: " + " · ".join(parts))
    if n["warm"]:
        more = len(n["warm"]) - 8
        lines.append("🔥 New warm leads: " + ", ".join(n["warm"][:8]) + (f" (+{more} more: /warm)" if more > 0 else ""))
    else:
        lines.append("🔥 New warm leads: none")
    c = n["calls"]
    if c["placed"]:
        order = list(CALL_WORDS)
        outs = ", ".join(f"{v} {CALL_WORDS.get(k, k)}" for k, v in sorted(
            c["outcomes"].items(), key=lambda kv: (-kv[1], order.index(kv[0]) if kv[0] in order else 99)))
        lines.append(f"📞 AI calls: {c['placed']} placed" + (f" ({c['test']} test)" if c["test"] else "")
                     + (f": {outs}" if outs else ""))
        if c.get("funnel"):
            lines.append(f"🎯 Sarah's conversion: {c['funnel']}")
    else:
        lines.append("📞 AI calls: none placed")
    try:                                                 # CREDITS: the month's ElevenLabs credits
        from .voice.credits import line as credits_line
        el = credits_line(ctx)
        if el:
            lines.append("🔊 " + el)
    except Exception:                                    # noqa: BLE001 - the digest never fails on this
        pass
    try:                                                 # LOOPBACK6 SARAH COACH: yesterday's robot calls, 3-4 lines
        from .voice.loopback import coach, digest_line
        cl = [x for x in coach(ctx).get("lines") or [] if not x.startswith("Sarah coach: no robot calls")]
        if cl:
            lines.append("🤖 " + cl[0])
            lines += ["   " + x for x in cl[1:4]]
        else:                                            # LOOPBACK-SCALE: the one-line version
            rl = digest_line(ctx)
            if rl:
                lines.append("🤖 " + rl)
    except Exception:                                    # noqa: BLE001 - the digest never fails on this
        pass
    from .decisions import open_decisions
    still = open_decisions(ctx)                          # answered yes / no (DECIDE1): no longer listed
    if still:
        lines.append("🧭 Waiting for your decision: tap 'Answer decisions' or send /decisions")
        lines += [f"{i}. {text}" for i, (_k, text) in enumerate(still, 1)]
    lines.append("More: /today · /replies · /calls")
    return "\n".join(lines)


def run(ctx) -> bool:
    """Send the digest once per Ray's local day (after the set time). True when sent."""
    if not due(ctx):
        return False
    text = render(ctx)
    ctx.db.kv_set(KV_SENT, local_now(ctx).date().isoformat())       # first: a send error never repeats it all day
    from .decisions import LIST_BUTTON, open_decisions
    btn = [LIST_BUTTON] if open_decisions(ctx) else []
    ctx.notifier.send(text, kind="morning", buttons=[btn] if btn else None, quick=btn or None)
    ctx.db.log_event("morning_digest", source="report", data={"chars": len(text)})
    return True
