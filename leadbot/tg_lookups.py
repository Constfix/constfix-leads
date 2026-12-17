"""Ray's Telegram commands added by TG1 (17 Dec, Ray: 'enhance the Telegram bot'): /stop for several firms at once,
/replies and /calls. Only the owner's chat reaches these (telegram_bot's owner check). Nothing here sends anything
to a lead, and /replies and /calls only read.

- /stop site.co.uk other.com "Oak Estates Ltd" ...: every site (or a URL / email address: its domain) and every
  company name is put on the do-not-contact list for good, the same way /stop always did for a site - plus the
  firms' company NAMES, because the AI-call consent list and the forms / finder name checks match on names. Items:
  several sites in one message (spaces, commas or new lines); a company name is the words that are not a site
  (commas or new lines separate several names). One line back per item.
- /replies: today's and yesterday's replies (UK days) by type - lead, declined, stop, automatic, bounce, other - with
  counts and firm names. Never an email address or a person's name (a reply with no firm shows its web domain, or
  'a free-mail sender').
- /calls: the AI-call consent list in numbers (total, signed / briefed, callable, mobiles waiting for the company-line
  tick, withdrawn, last upload), why a real call can't go out right now, the last 7 days' conversion funnel (counts
  only, voice.quality), the last measured call next to the benchmark agent Erica (reply gaps, pitch, pace, ums),
  and the last 5 calls (company, masked number, outcome). Never a phone number (consent.mask) or
  a person's name.
"""
from __future__ import annotations

import re
from datetime import timedelta, timezone

from .db import norm_domain

MAX_ITEMS = 20
DOMAIN_TOKEN = re.compile(r"(?i)^(?:https?://)?(?:www\.)?(?:[^\s@/]+@)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}"
                          r"(?:[/:?#]\S*)?$")
STOP_REASON = "Ray: /stop"
STOP_SOURCE = "telegram"


# ---------------------------------------------------------------- /stop
def stop_items(arg: str) -> list[tuple[str, str]]:
    """'brinpat.com brinpat.co.uk, Oak Estates Ltd' -> [('domain', 'brinpat.com'), ('domain', 'brinpat.co.uk'),
    ('name', 'Oak Estates Ltd')]. Sites are single words; the other words of a chunk (between commas / new lines)
    make one company name. Duplicates dropped, order kept, at most MAX_ITEMS."""
    out: list[tuple[str, str]] = []
    for chunk in re.split(r"[,;\n]+", arg or ""):
        words = [w.strip("\"'()[]<>") for w in chunk.split()]
        name = []
        for w in words:
            if w and DOMAIN_TOKEN.match(w):
                d = norm_domain(w)
                if d:
                    out.append(("domain", d))
            elif w:
                name.append(w)
        if name:
            out.append(("name", " ".join(name)))
    seen, items = set(), []
    for kind, v in out:
        k = (kind, v.lower())
        if k not in seen:
            seen.add(k)
            items.append((kind, v))
    return items[:MAX_ITEMS]


def _usable_name(name: str) -> bool:
    """A name that blocks something specific: at least one word that isn't generic ('property', 'management' ...)."""
    from .finder.store import _GENERIC, name_tokens
    toks = set(name_tokens(name))
    return bool(toks - _GENERIC) and len(re.sub(r"\W", "", name)) >= 3


def stop(ctx, arg: str) -> str:
    db = ctx.db
    items = stop_items(arg)
    if not items:
        return ("Send it like: /stop example.co.uk\nSeveral at once: /stop brinpat.com brinpat.co.uk\n"
                "A company name: /stop Oak Estates Ltd (commas between several names)")
    lines = []
    for kind, v in items:
        if kind == "domain":
            db.suppress("domain", v, STOP_REASON, STOP_SOURCE)
            firms = db.all("SELECT id, name FROM firms WHERE domain=?", (v,))
            for f in firms:
                if f["name"] and _usable_name(f["name"]):
                    db.suppress("name", f["name"], STOP_REASON, STOP_SOURCE)
            db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE domain=?", (v,))
            db.log_event("telegram_stop", data={"domain": v, "firms": len(firms)})
            lines.append(f"🚫 {v} is on the do-not-contact list for good."
                         + (f" ({len(firms)} firm{'s' if len(firms) != 1 else ''})" if firms else ""))
        else:
            if not _usable_name(v):
                lines.append(f"⚠️ '{v[:60]}' is too general to block (send the firm's site or its full name).")
                continue
            db.suppress("name", v, STOP_REASON, STOP_SOURCE)
            firms = db.all("SELECT id, domain FROM firms WHERE lower(trim(name))=lower(trim(?))", (v,))
            for f in firms:
                if f["domain"]:
                    db.suppress("domain", f["domain"], STOP_REASON, STOP_SOURCE)
            db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE lower(trim(name))="
                       "lower(trim(?))", (v,))
            db.log_event("telegram_stop", data={"name": v[:80], "firms": len(firms)})
            lines.append(f"🚫 {v[:80]} (company name) is on the do-not-contact list for good, AI calls included."
                         + (f" ({len(firms)} firm{'s' if len(firms) != 1 else ''})" if firms else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- /replies
GROUPS = (("lead", "Leads", ("interested", "job", "price", "certs", "call", "keep_on_file", "question", "approved")),
          ("declined", "Declined (no thanks)", ("declined",)),
          ("stop", "Asked to stop / complaints", ("stop", "complaint")),
          ("autoack", "Automatic replies", ("autoack", "newsletter", "ooo")),
          ("bounce", "Bounces", ("bounce",)),
          ("other", "Other", ()))
NAMES_PER_GROUP = 12


def _group_of(cat: str | None) -> str:
    for key, _label, cats in GROUPS:
        if (cat or "other") in cats:
            return key
    return "other"


def _who(r) -> str:
    """The firm's name, else the sender's web domain - never the address or a person's name."""
    if r["name"]:
        return " ".join(str(r["name"]).split())[:60]
    from .checker.rules import FREEMAIL
    d = norm_domain(r["from_addr"] or "") if "@" in str(r["from_addr"] or "") else None
    return d if d and d not in FREEMAIL else "a free-mail sender"


def _bounds(ctx):
    """(start of yesterday, start of today, now) as UTC 'YYYY-MM-DD HH:MM:SS' for the UK day."""
    now = ctx.now()
    today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    return f(today0 - timedelta(days=1)), f(today0), today0


def _day_block(rows, label: str) -> list[str]:
    by: dict[str, list] = {k: [] for k, _l, _c in GROUPS}
    for r in rows:
        by[_group_of(r["category"])].append(r)
    out = [f"{label}: {len(rows)} repl{'y' if len(rows) == 1 else 'ies'}"]
    for key, name, _cats in GROUPS:
        rs = by[key]
        if not rs:
            continue
        names = list(dict.fromkeys(_who(r) + (f" ({str(r['category']).replace('_', ' ')})"
                                               if key in ("lead", "stop", "autoack")
                                               and r["category"] not in ("interested", "stop", "autoack") else "")
                                   for r in rs))
        more = len(names) - NAMES_PER_GROUP
        out.append(f"  {name} {len(rs)}: " + ", ".join(names[:NAMES_PER_GROUP]) + (f" +{more} more" if more > 0 else ""))
    return out


def replies_text(ctx) -> str:
    y0, t0, today0 = _bounds(ctx)
    q = ("SELECT r.category, r.from_addr, f.name FROM replies r LEFT JOIN firms f ON f.id=r.firm_id "
         "WHERE r.received_at>=? AND r.received_at<? ORDER BY r.id")
    today = ctx.db.all(q, (t0, "9999"))
    yday = ctx.db.all(q, (y0, t0))
    day = lambda d: f"{d.day} {d.strftime('%b')}"  # noqa: E731
    lines = ["📨 Replies (no email addresses or people's names)"]
    lines += _day_block(today, f"Today ({day(today0)})")
    lines += _day_block(yday, f"Yesterday ({day(today0 - timedelta(days=1))})")
    return "\n".join(lines)


# ---------------------------------------------------------------- /calls
def calls_text(ctx) -> str:
    from .voice import calls as C, consent
    from .voice.handoff import OUTCOME_WORDS
    db = ctx.db
    C.ensure(db)
    k = db.one("SELECT COUNT(*) n, COALESCE(SUM(team_briefed),0) briefed, COALESCE(SUM(state='ok'),0) ok, "
               "COALESCE(SUM(state='held'),0) held, COALESCE(SUM(state='withdrawn'),0) withdrawn, "
               "COALESCE(SUM(consent_source LIKE '%signed contract%'),0) signed, MAX(imported_at) last FROM call_consent")
    cfg = C.cfg(ctx)
    lines = ["📞 AI calls (Sarah)",
             f"Consent list: {k['n']} firms · signed contract {k['signed']} · briefed (no AI line at the start) "
             f"{k['briefed']}",
             f"Callable {k['ok']} · mobiles waiting for your company-line tick {k['held']} · withdrawn "
             f"{k['withdrawn']}",
             f"Last upload: {(k['last'] or 'never')[:16]}" + (" UTC" if k["last"] else "")]
    switch = "on" if cfg.get("enabled") else "off"
    lines.append(f"Calls are {switch}" + (", test calls only" if cfg.get("enabled") and cfg.get("test_only", True)
                                           else ""))
    try:
        why = C.gate(ctx, test=False)
    except Exception as e:                               # noqa: BLE001 - a read-only summary never fails on this
        why = f"couldn't check ({type(e).__name__})"
    lines.append("A real call could go out now." if why is None else f"Real calls now: no - {why}.")
    try:                                                 # CREDITS: the month's ElevenLabs credits
        from .voice.credits import line as credits_line
        el = credits_line(ctx)
        if el:
            lines.append("🔊 " + el)
    except Exception:                                    # noqa: BLE001 - a read-only summary never fails on this
        pass
    try:                                                 # HUMAN-D2: did Sarah get us onto their lists? counts only
        from datetime import datetime, timedelta, timezone
        from .voice.quality import summary_line
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"🎯 Last 7 days: {summary_line(ctx, since)}")
    except Exception as e:                               # noqa: BLE001 - a read-only summary never fails on this
        lines.append(f"🎯 Last 7 days: couldn't count ({type(e).__name__})")
    try:                                                 # HUMAN-D3: how the last call sounded next to Erica
        from .voice.quality import last_call_vs_erica
        erica = last_call_vs_erica(ctx)
        if erica:
            lines.append(f"🎙 Last measured {erica}")
    except Exception:                                    # noqa: BLE001 - a read-only summary never fails on this
        pass
    rows = db.all("SELECT v.started_at, v.outcome, v.state, v.test, c.company, c.number FROM voice_calls v "
                  "LEFT JOIN call_consent c ON c.id=v.consent_id ORDER BY v.id DESC LIMIT 5")
    if rows:
        lines.append("Last calls:")
        for r in rows:
            what = OUTCOME_WORDS.get(r["outcome"] or "", r["outcome"] or r["state"] or "?")
            lines.append(f"  {str(r['started_at'])[:16]} UTC · {(r['company'] or 'a firm')[:50]} "
                         f"{consent.mask(r['number'])} · {what}" + (" (test)" if r["test"] else ""))
    else:
        lines.append("No calls yet.")
    return "\n".join(lines)
