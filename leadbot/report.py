"""Daily report and status text for Telegram. Short and plain."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

NOT_A_REPLY = ("bounce", "ooo", "autoack", "newsletter")   # same as outreach_mail.replies.NOT_A_REPLY
_NOT_A_REPLY_SQL = "(" + ",".join(f"'{c}'" for c in NOT_A_REPLY) + ")"


def _day_bounds_utc(ctx):
    start_local = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def daily_numbers(ctx) -> dict:
    db = ctx.db
    since = _day_bounds_utc(ctx)
    q = lambda sql, *p: db.scalar(sql, p, 0)  # noqa: E731
    return {
        "found": q("SELECT COUNT(*) FROM firms WHERE created_at>=?", since),
        "verified": q("SELECT COUNT(*) FROM events WHERE type='verified' AND ts>=?", since),
        "rejected": q("SELECT COUNT(*) FROM events WHERE type='rejected' AND ts>=?", since),
        "emails_sent": q("SELECT COUNT(*) FROM messages WHERE channel='email' AND status='sent' AND sent_at>=?", since),
        "emails_dry": q("SELECT COUNT(*) FROM messages WHERE channel='email' AND status='dry_run' AND created_at>=?", since),
        "forms_sent": q("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='sent' AND sent_at>=?", since),
        "forms_failed": q("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' AND created_at>=?", since),
        "forms_dry": q("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='dry_run' AND created_at>=?", since),
        "blocked": q("SELECT COUNT(*) FROM messages WHERE status='blocked' AND created_at>=?", since),
        "bounces": q("SELECT COUNT(*) FROM replies WHERE category='bounce' AND received_at>=?", since),
        "replies": q("SELECT COUNT(*) FROM replies WHERE category NOT IN " + _NOT_A_REPLY_SQL + " AND received_at>=?", since),
        "optouts": q("SELECT COUNT(*) FROM replies WHERE category IN ('stop','declined') AND received_at>=?", since),
        "complaints": q("SELECT COUNT(*) FROM replies WHERE category='complaint' AND received_at>=?", since),
        "pipeline": q("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel IN ('email','form')"),
        "queue_open": q("SELECT COUNT(*) FROM ray_queue WHERE status='open'"),
        "spend_month": round(ctx.budget.spent_usd(), 2),
        "budget": ctx.budget.cap_usd,
    }


def placement_today(ctx) -> dict:
    since = _day_bounds_utc(ctx)
    rows = ctx.db.all("SELECT COALESCE(result,'waiting') r, COUNT(*) n FROM placement_tests WHERE sent_at>=? GROUP BY 1",
                      (since,))
    return {("in inbox" if r["r"] == "inbox" else r["r"]): r["n"] for r in rows}


def interested_today(ctx) -> list[str]:
    since = _day_bounds_utc(ctx)
    rows = ctx.db.all(
        "SELECT r.category, r.from_addr, f.name FROM replies r LEFT JOIN firms f ON f.id=r.firm_id "
        "WHERE r.received_at>=? AND r.category IN ('approved','interested','job','price','certs','call','keep_on_file',"
        "'question')",
        (since,),
    )
    return [f"{r['name'] or r['from_addr']} ({REPLY_LABELS.get(r['category'], r['category'])})" for r in rows]


REPLY_LABELS = {"interested": "interested", "job": "job", "price": "price", "certs": "certs asked",
                "call": "call asked", "keep_on_file": "keep on file", "question": "question", "other": "other",
                "approved": "approved us", "stop": "stop", "complaint": "complaint", "declined": "declined"}


def _since_utc(ctx, day_offset: int = 0) -> str:
    start = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=day_offset)
    return start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


FRIENDLY_REASONS = [            # first match wins: plain words for Ray
    (r"\d+-day form rotation|\d+-day rule|contacted on", "not due yet"),
    (r"no usable contact form|^no form|no_form", "no form"),
    (r"no_solicitation|no sales", "site says no sales"),
    (r"resident_repair_form", "residents' repair form"),
    (r"careers", "careers form"),
    (r"can't fill honestly|unfillable", "fields we can't fill"),
    (r"captcha", "CAPTCHA form, skipped"),          # before 'site blocks bots'; shown as its own count
    (r"block|challenge", "site blocks bots"),
    (r"replied", "they replied before"),
    (r"suppressed|do-not-contact|dnc", "do-not-contact"),
    (r"phrase checker|check_form_message|blocked by", "message failed checks"),
    (r"pacing|window closed|paused", "paused / out of hours"),
    (r"tick box", "tick box (you said no)"),
    (r"timeout|timed out|error", "site error"),
]


def _friendly(reason: str | None) -> str:
    r = reason or ""
    for rx, label in FRIENDLY_REASONS:
        if re.search(rx, r, re.I):
            return label
    return _reason_key(r)


def _reason_key(reason: str | None) -> str:
    """Group similar skip reasons: drop dates, numbers, urls and the 'send_gate:' prefix."""
    r = (reason or "unknown").strip()
    r = re.sub(r"^send_gate:\s*", "", r)
    r = re.sub(r"https?://\S+", "", r)
    r = re.sub(r"\(.*?\)", "", r)
    r = re.sub(r"\b\d{4}-\d\d-\d\d\b|\d+", "#", r)
    r = re.sub(r"'[^']*'", "", r)
    return " ".join(r.split())[:45] or "unknown"


def _sales_address(ctx) -> str:
    mb = getattr(ctx.settings, "sales_mailbox", None)
    return (mb.address if mb else None) or ctx.limits.get("identity", "reply_to", default="sales@")


def forms_target(ctx) -> int:
    try:
        from .forms.caps import forms_cap_today
        return int(forms_cap_today(ctx))
    except Exception:
        return int(ctx.limits.get("forms", "start_per_day", default=250))


SENT_STATUSES = ("sent", "sent_unconfirmed")   # submitted; 'unconfirmed' = no thank-you page seen (still counts)
ICON = {"email": "✉️", "server": "✅", "page": "✅"}   # form proof levels (leadbot/proof_words.py)


def _done_sql(ctx) -> tuple[str, str]:
    """(status condition, time column) for forms/emails 'done': filled in dry run, submitted when live."""
    if ctx.dry_run:
        return "status='dry_run'", "created_at"
    return "status IN ('sent','sent_unconfirmed')", "sent_at"


# INV3 15 Dec: also proof_level 'unconfirmed' - the tracking backfill stores it on old 'sent' rows that have no evidence
# CONV1 16 Dec: a stored proof level wins over the old 'sent_unconfirmed: ...' reason (as proof_words.level_of does).
# A 'not sure' form whose firm then auto-replied is proof_level 'email' (replies.confirm_form_by_email) but keeps
# its reason, so it was still counted amber on the Live card and left out of the accepted count.
PROVEN = "('email','server','page','failed')"
UNCONF_SQL = ("(COALESCE(proof_level,'')='unconfirmed' OR (COALESCE(proof_level,'') NOT IN " + PROVEN + " AND "
              "(status='sent_unconfirmed' OR COALESCE(blocked_reason,'') LIKE 'sent_unconfirmed%')))")
M_UNCONF_SQL = ("(COALESCE(m.proof_level,'')='unconfirmed' OR (COALESCE(m.proof_level,'') NOT IN " + PROVEN + " AND "
                "(m.status='sent_unconfirmed' OR COALESCE(m.blocked_reason,'') LIKE 'sent_unconfirmed%')))")
FIELD_TYPES = [                 # first match wins: what kind of required field stopped an honest fill
    (r"\b(?:landlord|tenant|owner|leaseholder|resident|buyer|seller|vendor|applicant)\b.*no fitting option|"
     r"no fitting option.*\b(?:landlord|tenant|owner|leaseholder|resident|buyer|seller|vendor|applicant)\b",
     "landlord/tenant-only dropdown"),
    (r"address|postcode|post code|flat|house (?:no|number)|street", "required property address"),
    (r"budget|price|rent|valuation|£", "budget / price"),
    (r"bedroom|property type|type of property|no\.? of (?:units|flats)", "property details"),
    (r"\bdate\b|\bwhen\b|\btime\b", "date / time"),
    (r"upload|attach|\bfile\b|\bcv\b|resume", "file upload"),
    (r"hear about|find us|\bsource\b|referr", "'how did you hear'"),
    (r"consent|agree|terms|privacy|gdpr|marketing", "tick box we won't tick"),
    (r"no fitting option", "dropdown with no fitting option"),
]


def _split_fields(text: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _field_type(label: str) -> str:
    for rx, name in FIELD_TYPES:
        if re.search(rx, label or "", re.I):
            return name
    return " ".join((label or "other").lower().split())[:30] or "other"


def _blocking_fields(d: dict) -> list[str]:
    """Field types that made a form unfillable, from a form_skipped event ('fields' list or the reason text)."""
    labels = d.get("fields") if isinstance(d.get("fields"), list) else None
    if labels is None:
        m = re.search(r"can't fill honestly:\s*(.+)$", d.get("reason") or "", re.I | re.S)
        labels = _split_fields(m.group(1)) if m else []
    return list(dict.fromkeys(_field_type(str(x)) for x in labels if str(x).strip()))


BLOCKER_WORDS = {
    "captcha": "CAPTCHA", "bot_blocked": "site blocks bots", "no_form": "no form on the site",
    "no_solicitation": "site says no sales", "residents_form": "residents-only repair form",
    "careers_form": "careers form", "privacy_tick": "privacy tick box", "message_box": "message box too short",
    "field_length": "a field too short for our details", "multi_step": "multi-step form",
    "marketing_tickbox": "required marketing tick box", "other_tickbox": "required tick box we won't tick",
    "file_upload": "file upload", "phone_format": "phone number format", "last_name": "surname box",
    "unknown_text": "a question we can't answer", "date": "date box", "flat_number": "flat number",
    "property_address": "property address", "postcode": "postcode", "address": "address",
    "date_of_birth": "date of birth", "budget": "budget", "password": "password / account needed",
    "who_are_you": "'are you a landlord/tenant' choice", "heard_about": "'how did you hear' with no fit",
    "dropdown": "dropdown with no fitting option", "radio": "options with no fitting choice",
    "no_message_box": "no box for our message", "multi_step_stuck": "a form page that wouldn't move on",
    "no_honest_answer": "insists on a tick that isn't true for us",
    "declaration_tickbox": "a declaration tick box", "signup_tickbox": "a tick box on a sign-up page",
    "firewall": "their firewall (send by hand)", "mail_broken": "their email is broken (send by hand)",
    "server_error": "their site errored", "stale_page": "their page had gone stale",
    "not_connected": "their form shows a thank-you but sends nothing",
    "bank_details": "bank details", "tax_number": "tax number", "id_number": "personal ID",
}


def forms_blockers_today(ctx, n: int = 3) -> list[tuple[str, int]]:
    """Top reasons forms couldn't be filled today, in plain words (CAPTCHA has its own count, so it's left out).
    Uses forms.forms_blockers(ctx, days) when the forms package has it, else today's forms_run 'blocked_by'."""
    counts: dict[str, int] = {}
    data = None
    try:
        from .forms import submit as _sub
        fb = getattr(_sub, "forms_blockers", None)
        if fb is None:
            from . import forms as _f
            fb = getattr(_f, "forms_blockers", None)
        data = fb(ctx, 1) if fb else None
    except Exception:
        data = None
    if isinstance(data, dict):
        counts = {str(k): int(v or 0) for k, v in data.items()}
    elif isinstance(data, list):
        for item in data:
            k, v = (item if isinstance(item, (list, tuple)) else (item.get("category"), item.get("n")))
            counts[str(k)] = counts.get(str(k), 0) + int(v or 0)
    if not any(v > 0 for k, v in counts.items() if k != "captcha"):
        counts = {}                       # the helper had nothing (e.g. no per-field events yet): use forms_run
        for r in ctx.db.all("SELECT data FROM events WHERE type='forms_run' AND ts>=?", (_since_utc(ctx),)):
            try:
                for k, v in (json.loads(r["data"] or "{}").get("blocked_by") or {}).items():
                    counts[k] = counts.get(k, 0) + int(v or 0)
            except (ValueError, AttributeError, TypeError):
                pass
    counts.pop("captcha", None)
    words: dict[str, int] = {}
    for k, v in counts.items():
        if v > 0:
            w = BLOCKER_WORDS.get(k, k.replace("_", " "))
            words[w] = words.get(w, 0) + v
    return sorted(words.items(), key=lambda kv: -kv[1])[:n]


def forms_runs_today(ctx) -> dict:
    """Totals of today's forms_run events (the forms job logs one per run)."""
    tot = {"skipped_captcha": 0, "queued_captcha": 0, "forms_found": 0, "runs": 0, "per_hour": None}
    for r in ctx.db.all("SELECT data FROM events WHERE type='forms_run' AND ts>=? ORDER BY id", (_since_utc(ctx),)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        tot["runs"] += 1
        for k in ("skipped_captcha", "queued_captcha", "forms_found"):
            tot[k] += int(d.get(k) or 0)
        if d.get("per_hour"):
            tot["per_hour"] = d["per_hour"]
    f = tot["forms_found"]
    tot["no_captcha_rate"] = round((f - tot["skipped_captcha"] - tot["queued_captcha"]) / f, 2) if f else None
    return tot


def forms_today(ctx) -> dict:
    """Forms done today. In dry run, 'done' means filled but not submitted."""
    db, since = ctx.db, _since_utc(ctx)
    cond, col = _done_sql(ctx)
    rows = db.all(f"SELECT kind, ({UNCONF_SQL}) AS unconf, COUNT(*) n FROM messages WHERE channel='form' AND {cond} "
                  f"AND {col}>=? GROUP BY kind, unconf", (since,))
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + r["n"]
    unconfirmed = sum(r["n"] for r in rows if r["unconf"])
    reasons: dict[str, int] = {}
    fields: dict[str, int] = {}
    for r in db.all("SELECT data FROM events WHERE type='form_skipped' AND ts>=?", (since,)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            d = {}
        key = _friendly(d.get("reason"))
        reasons[key] = reasons.get(key, 0) + 1
        for ft in _blocking_fields(d):
            fields[ft] = fields.get(ft, 0) + 1
    for r in db.all("SELECT data FROM events WHERE type='forms_run' AND ts>=?", (since,)):
        try:                                     # if the forms lane logs per-field counts, use them too
            for k, v in (json.loads(r["data"] or "{}").get("field_skips") or {}).items():
                ft = _field_type(k)
                fields[ft] = fields.get(ft, 0) + int(v or 0)
        except (ValueError, AttributeError, TypeError):
            pass
    gave: dict[str, int] = {}
    for r in db.all("SELECT data FROM events WHERE type='form_given_up' AND ts>=?", (since,)):
        try:
            why = json.loads(r["data"] or "{}").get("reason") or ""
        except ValueError:
            why = ""
        why = re.sub(r"(?i)^gave up:\s*", "", why)
        why = re.sub(r"(?i)^form failed twice\s*\((.*)\)$", r"failed twice: \1", why)
        k = _reason_key(why) if why else "unknown"
        gave[k] = gave.get(k, 0) + 1
    # Ray (15 Dec): only no-CAPTCHA forms count; CAPTCHA forms are skipped (older builds queued them for him)
    captcha = reasons.pop("CAPTCHA form, skipped", 0)
    for r in db.all("SELECT data FROM events WHERE type='form_queued_for_ray' AND ts>=?", (since,)):
        try:
            captcha += json.loads(r["data"] or "{}").get("kind") == "captcha_form"
        except ValueError:
            pass
    runs = forms_runs_today(ctx)
    if runs["runs"]:                       # the forms job's own run totals, when it has logged any today
        captcha = max(captcha, runs["skipped_captcha"] + runs["queued_captcha"])
    by_email = 0 if ctx.dry_run else db.scalar(
        f"SELECT COUNT(*) FROM messages WHERE channel='form' AND {cond} AND {col}>=? AND proof_level='email'",
        (since,), 0)
    return {
        "unconfirmed": unconfirmed,
        "confirmed": sum(by_kind.values()) - unconfirmed,
        "by_email": by_email,
        "given_up": sum(gave.values()),
        "given_up_top": sorted(gave.items(), key=lambda kv: -kv[1])[:3],
        "blocking_fields": sorted(fields.items(), key=lambda kv: -kv[1])[:3],
        "no_captcha_rate": runs["no_captcha_rate"],
        "per_hour": runs["per_hour"],
        "done": sum(by_kind.values()),
        "rotation": by_kind.get("rotation", 0),
        "new": sum(v for k, v in by_kind.items() if k != "rotation"),
        "failed": db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' AND "
                            "COALESCE(sent_at, created_at)>=?", (since,), 0),
        "tried": _clicks_today(ctx, since),
        "skipped": sum(reasons.values()),
        "top_reasons": sorted(reasons.items(), key=lambda kv: -kv[1])[:3],
        "captcha_skipped": int(captcha),
        "tickbox_open": db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='tickbox_form' AND status='open'", (), 0),
        "target": forms_target(ctx),
    }


def rotation_due_count(ctx, days_ahead: int = 0) -> int:
    """About how many past-form firms are due their 2-week rotation form on that day (SQL estimate; the forms job
    still runs every send rule before anything goes out)."""
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    day = (ctx.now() + timedelta(days=days_ahead)).date()
    cutoff = (day - timedelta(days=rot)).isoformat()
    return int(ctx.db.scalar(
        "SELECT COUNT(*) FROM (SELECT f.id, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id "
        "           AND m.status IN ('sent','sent_unconfirmed')),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS last_touch "
        " FROM firms f WHERE f.status IN ('verified','contacted') AND f.form_url IS NOT NULL AND f.is_corporate=1 "
        "   AND NOT EXISTS (SELECT 1 FROM suppression s WHERE s.kind='domain' AND s.value=f.domain)) "
        "WHERE last_touch != '' AND last_touch <= ?", (cutoff,), 0))


def emails_today(ctx) -> dict:
    db, since = ctx.db, _since_utc(ctx)
    status, col = ("dry_run", "created_at") if ctx.dry_run else ("sent", "sent_at")
    rows = db.all(f"SELECT kind, COUNT(*) n FROM messages WHERE channel='email' AND status=? AND {col}>=? "
                  "AND kind!='reply' GROUP BY kind", (status, since))
    k = {r["kind"]: r["n"] for r in rows}
    return {"total": sum(v for kk, v in k.items() if kk != "apology"), "first": k.get("first", 0),
            "followup": k.get("followup", 0), "prospect": k.get("prospect", 0),
            "bounces": db.scalar("SELECT COUNT(*) FROM replies WHERE category='bounce' AND received_at>=?", (since,), 0)}


def replies_today(ctx) -> dict[str, int]:
    rows = ctx.db.all("SELECT category, COUNT(*) n FROM replies WHERE received_at>=? AND category NOT IN "
                      "" + _NOT_A_REPLY_SQL + " GROUP BY category ORDER BY n DESC", (_since_utc(ctx),))
    return {r["category"] or "other": r["n"] for r in rows}


def crossed_off_today(ctx) -> dict[str, int]:
    db, since = ctx.db, _since_utc(ctx)
    return {
        "approved": db.scalar("SELECT COUNT(*) FROM events WHERE type='approved' AND ts>=?", (since,), 0),
        "stops": db.scalar("SELECT COUNT(*) FROM replies WHERE category IN ('stop','declined') AND received_at>=?",
                           (since,), 0)
        + db.scalar("SELECT COUNT(*) FROM suppression WHERE source='telegram' AND created_at>=?", (since,), 0),
        "complaints": db.scalar("SELECT COUNT(*) FROM replies WHERE category='complaint' AND received_at>=?",
                                (since,), 0),
    }


def spam_check_line(ctx, health: dict | None = None) -> str:
    seeds = getattr(ctx.settings, "seed_inboxes", None)
    if not seeds:
        return "📬 Spam check: not set up"
    addr = _sales_address(ctx)
    rows = ctx.db.all("SELECT COALESCE(result,'waiting') r, COUNT(*) n FROM placement_tests WHERE mailbox=? "
                      "AND sent_at>=? GROUP BY 1", (addr, _since_utc(ctx)))
    c = {r["r"]: r["n"] for r in rows}
    who = addr.split("@")[0] + "@"
    if not c:
        return f"📬 Spam check ({who}): no test yet today"
    if c.get("spam"):
        return f"⚠️ Spam check ({who}): {c['spam']} landed in SPAM, {c.get('inbox', 0)} in inbox. Cold email held."
    parts = [f"{c.get('inbox', 0)} in inbox"] + [f"{v} {k}" for k, v in c.items() if k not in ("inbox", "spam")]
    return f"📬 Spam check ({who}): " + ", ".join(parts) + (" ✅" if c.get("inbox") and len(c) == 1 else "")


def pipeline_counts(ctx) -> dict[str, int]:
    q = lambda sql: ctx.db.scalar(sql, (), 0)  # noqa: E731
    return {"to_check": q("SELECT COUNT(*) FROM firms WHERE status IN ('found','checking')"),
            "forms": q("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel='form'"),
            "email": q("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel='email'")}


def free_brave_left(ctx) -> tuple[int, int]:
    from .budget import PRICES
    free = int(PRICES["brave"]["free_per_month"])
    return max(0, free - ctx.budget.units_used("brave")), free


def ai_spend(ctx) -> tuple[float, float]:
    cap = float(ctx.limits.get("llm", "monthly_cap_usd", default=5) or 0)
    return round(ctx.budget.spent_usd("llm"), 2), cap


def _pct(a: int, b: int) -> str:
    return f" ({round(100 * a / b)}%)" if b else ""


def daily_report(ctx, health: dict | None = None, caps: dict | None = None, so_far: bool = False) -> str:
    """Ray's report: 18:00 every day (and /today, so far). Short plain lines for a phone."""
    when = f"so far ({ctx.now():%H:%M})" if so_far else "end of day"
    lines = [f"📊 {ctx.now():%a %d %b} · {when}"]
    if ctx.dry_run:
        lines.append("🧪 DRY RUN: nothing is really sent or submitted (forms filled, emails drafted)")
    if ctx.paused or ctx.forms_paused:
        lines.append("⏸ " + " · ".join(x for x in ("Bot is PAUSED (/resume)" if ctx.paused else "",
                                                   "Forms are paused (/resume_forms)" if ctx.forms_paused else "") if x))
    also: list[str] = []          # optional bits share one '➕ Also:' line so the report stays phone-sized

    f = forms_today(ctx)
    verb = "filled" if ctx.dry_run else "sent"
    lines.append(f"📝 Forms {verb} (no CAPTCHA): {f['done']} of {f['target']}{_pct(f['done'], f['target'])}"
                 + f" · {f['new']} new, {f['rotation']} rotation")
    if f["unconfirmed"]:
        lines.append(f"   of which sent (unconfirmed): {f['unconfirmed']} (no thank-you page seen; counted as sent)")
    if not ctx.dry_run:                       # INV3: accepted vs automatic replies, from the tracking columns
        try:
            from .forms.tracking import report_lines as _tracking_lines
            lines += ["   " + x.strip() for x in _tracking_lines(ctx.db, _since_utc(ctx))]
        except Exception:
            pass
    if f["failed"] or f["skipped"] or f["captcha_skipped"]:
        why = ", ".join(f"{k} {v}" for k, v in f["top_reasons"])
        lines.append(f"   Not sent: {f['failed']} failed, {f['skipped']} skipped" + (f" ({why})" if why else "")
                     + f" · skipped – CAPTCHA: {f['captcha_skipped']}"
                     + (f" ({round(100 * f['no_captcha_rate'])}% of forms found had no CAPTCHA)"
                        if f["no_captcha_rate"] is not None else ""))
    blockers = forms_blockers_today(ctx) or f["blocking_fields"]
    if blockers:
        lines.append("   Blocked by: " + ", ".join(f"{k} {v}" for k, v in blockers))
    if f["given_up"]:
        also.append(f"gave up on {f['given_up']} forms (" + ", ".join(f"{k} {v}" for k, v in f["given_up_top"]) + ")")
    if f["tickbox_open"]:
        lines.append(f"   Waiting for you: {f['tickbox_open']} tick-box forms (/queue)")
    try:
        from .assist.core import is_on as assist_on, report_line as assist_line, sent_today as assist_sent
        if assist_on(ctx) or assist_sent(ctx):
            lines.append(assist_line(ctx))
    except Exception:
        pass

    e = emails_today(ctx)
    cap = sum(caps.values()) if caps else None
    if cap is None and health and health.get("mailboxes"):
        cap = sum(int(b.get("cap_today") or 0) for b in health["mailboxes"].values())
    kinds = ", ".join(f"{v} {k}" for k, v in (("new", e["first"]), ("follow-ups", e["followup"]),
                                                ("prospects", e["prospect"])) if v)
    lines.append(f"✉️ Emails {'drafted' if ctx.dry_run else 'sent'}: {e['total']}" + (f" of {cap}" if cap else "")
                 + (f" · {kinds}" if kinds else "") + (f" · {e['bounces']} bounced" if e["bounces"] else ""))

    r = replies_today(ctx)
    auto = ctx.db.scalar("SELECT COUNT(*) FROM replies WHERE category IN ('autoack','newsletter') AND received_at>=?",
                         (_since_utc(ctx),), 0)
    if r or auto:
        lines.append(f"💬 Replies: {sum(r.values())}" + (" (" + ", ".join(
            f"{v} {REPLY_LABELS.get(k, k)}" for k, v in r.items()) + ")" if r else "")
            + (f" · {auto} automatic 'thanks for your enquiry' / newsletters ignored" if auto else ""))
    hot = interested_today(ctx)
    if hot:
        lines.append("🔥 For you: " + "; ".join(hot[:5]))
    try:
        from .bounces import summary_line
        bl = summary_line(ctx)
        if bl:
            lines.append(bl)
    except Exception:
        pass
    try:
        from .reply_rates import report_line
        rl = report_line(ctx)
        if rl:
            lines.append(rl)
    except Exception:
        pass
    try:                                                 # BLOCKB P3: real work recorded automatically
        from .lead_outcomes import report_line as outcomes_line
        ol = outcomes_line(ctx.db)
        if ol:
            lines.append("🏁 " + ol)
    except Exception:
        pass
    try:                                                 # IMP1: which sources' firms reply
        from .finder.source_score import report_line as source_line
        sl = source_line(ctx)
        if sl:
            lines.append(sl)
    except Exception:
        pass
    x = crossed_off_today(ctx)
    lines.append(f"✅ Approved us: {x['approved']} · 🚫 Stops: {x['stops']} · ⚠️ Complaints: {x['complaints']}")

    try:
        from .warm import summary as warm_summary
        w = warm_summary(ctx)
        (also if w.endswith("none yet") else lines).append(w)
    except Exception:               # never block the report
        pass
    lines.append(spam_check_line(ctx, health))
    try:
        from .deliverability import report_line
        d = report_line(ctx)
        (lines if any(m in d for m in ("✗", "⚠", "listed", "not run")) else also).append(d)
    except Exception as e:          # the report must always go out
        lines.append(f"📬 Deliverability: not available ({type(e).__name__})")
    if health:
        lights = health.get("lights") or {}
        if lights and health.get("overall") != "green":
            lines.append(f"Email health: {health.get('overall', '')} " +
                         ", ".join(f"{k.split('@')[0]}@ {v}" for k, v in lights.items()))
        if health.get("caps_tomorrow_total") is not None:
            also.append(f"next sending day's email cap {health['caps_tomorrow_total']}")
    for name, fn in (("hygiene", "summary"), ("portals", "summary")):
        try:
            mod = __import__(f"leadbot.{name}", fromlist=[fn])
            also.append(getattr(mod, fn)(ctx).splitlines()[0])
        except Exception:
            pass

    try:                                   # agent 7: contractor / supplier registration forms
        from .registrations.run import report_line as reg_line
        rl = reg_line(ctx)
        if rl:
            lines.append(rl)
    except Exception:
        pass
    lines.append(f"🔁 Rotation due tomorrow: about {rotation_due_count(ctx, 1)} firms")
    p, n = pipeline_counts(ctx), daily_numbers(ctx)
    lines.append(f"🗂 Leads today: {n['found']} found, {n['verified']} checked OK, {n['rejected']} rejected")
    try:                                   # agent 6 (Ray 16 Dec): dead / forgotten / non-English firms dropped today
        from .checker.activity import report_line as act_line
        al = act_line(ctx, _since_utc(ctx))
        if al:
            lines.append("   " + al)
    except Exception:
        pass
    lines.append(f"   Pipeline: {p['forms']} ready for forms · {p['email']} for email · {p['to_check']} to check")
    left, free = free_brave_left(ctx)
    spent, ai_cap = ai_spend(ctx)
    ai_line = f"🤖 AI ${spent:.2f} of ${ai_cap:.0f} this month"
    try:                                         # IMP3: pace and the date the cap would run out
        from .ai_guard import report_line, status as _ai_status
        ai_line = report_line(_ai_status(ctx.db, ai_cap))
    except Exception:
        pass
    also.append(f"🔎 free Brave searches left {left} of {free} · {ai_line}")
    paid = round(ctx.budget.spent_usd(), 2)
    if paid or ctx.budget.cap_usd:
        also.append(f"paid data ${paid} of ${ctx.budget.cap_usd:.0f}")
    q = ctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE status='open'", (), 0)
    if q:
        lines.append(f"📥 Your queue: {q} items (/queue)")
    if also:
        lines.append("➕ Also: " + " · ".join(a.strip() for a in also if a and a.strip()))
    return "\n".join(lines)


def forms_text(ctx) -> str:
    """/forms: today's forms, the last 5 sent, and the next rotation batch."""
    f = forms_today(ctx)
    verb = "filled today (no CAPTCHA; DRY RUN: not submitted)" if ctx.dry_run else "sent today (no CAPTCHA)"
    lines = [f"📝 Forms {verb}: {f['done']} of {f['target']}"
             + f" · {f['new']} new, {f['rotation']} rotation" + (f" · about {f['per_hour']:g}/hour" if f["per_hour"] else "")]
    if f["failed"] or f["skipped"] or f["captcha_skipped"]:
        lines.append(f"Not sent: {f['failed']} failed, {f['skipped']} skipped · skipped – CAPTCHA: {f['captcha_skipped']}"
                     + (f" · no-CAPTCHA rate {round(100 * f['no_captcha_rate'])}%" if f["no_captcha_rate"] is not None
                        else ""))
    if f["unconfirmed"]:
        lines.insert(1, f"Of which sent (unconfirmed): {f['unconfirmed']}")
    if not ctx.dry_run:                       # INV3: accepted vs automatic replies
        try:
            from .forms.tracking import report_lines as _tracking_lines
            lines += _tracking_lines(ctx.db, _since_utc(ctx))
        except Exception:
            pass
    try:                                         # IMP3: the biggest kinds of failure in the last 24 h
        from .tools.failure_report import build as _fail_build, load_seen as _fail_seen, short_lines as _fail_lines
        lines += _fail_lines(_fail_build(ctx.db, 24, seen=_fail_seen(ctx.db)))
    except Exception:
        pass
    blockers = forms_blockers_today(ctx) or f["blocking_fields"]
    if blockers:
        lines.append("Blocked by: " + ", ".join(f"{k} {v}" for k, v in blockers))
    if f["given_up"]:
        lines.append(f"Gave up on: {f['given_up']} (" + ", ".join(f"{k} {v}" for k, v in f["given_up_top"]) + ")")
    cond, col = _done_sql(ctx)
    rows = ctx.db.all(f"SELECT m.kind, ({M_UNCONF_SQL}) AS unconf, m.{col} AS t, f.name, f.domain FROM messages m "
                      f"JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.{cond} "
                      f"ORDER BY m.{col} DESC, m.id DESC LIMIT 5")
    if rows:
        lines.append("Last 5:")
        for r in rows:
            t = _local_hhmm(ctx, r["t"])
            lines.append(f" {t} {r['name'][:32]} ({r['domain'] or '-'})" + (" · rotation" if r["kind"] == "rotation" else "")
                         + (" · sent (unconfirmed)" if r["unconf"] else ""))
    else:
        lines.append("None yet today." if not f["done"] else "")
    lines.append(f"🔁 Next rotation batch: about {rotation_due_count(ctx, 0)} firms due now "
                 f"(sent after today's new firms) · about {rotation_due_count(ctx, 1)} tomorrow")
    if f["tickbox_open"]:
        lines.append(f"Waiting for you: {f['tickbox_open']} tick-box forms (/queue)")
    if ctx.forms_paused:
        lines.append("⏸ Forms are paused after complaints (/resume_forms)")
    try:
        from .reply_rates import forms_lines
        lines += forms_lines(ctx)
    except Exception:
        pass
    try:                                         # agent 8: replies per form message version
        from .variant_review import lines as variant_lines
        vl = variant_lines(ctx)
        if vl:
            lines += ["✍️ Form message versions (replies, judged after 150 sends):"] + ["   " + x for x in vl[:12]]
    except Exception:
        pass
    return "\n".join(l for l in lines if l)


def _local_hhmm(ctx, utc: str | None) -> str:
    if not utc:
        return "--:--"
    try:
        dt = datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        tz = ctx.now().tzinfo
        return (dt.astimezone(tz) if tz else dt).strftime("%d %b %H:%M")
    except ValueError:
        return utc[:16]


def status_text(ctx) -> str:
    """/status: what mode the bot is in and whether lead supply is keeping up."""
    db = ctx.db
    tick = getattr(ctx.settings, "allow_privacy_tickbox", None)
    tick_txt = ("YES: privacy-consent boxes only, never marketing" if tick else
                "NO: forms with a required tick box are skipped" if tick is False else "not decided (asks you)")
    checked = db.scalar("SELECT COUNT(*) FROM events WHERE type IN ('verified','rejected') "
                        "AND ts>=datetime('now','-15 minutes')", (), 0)
    p = pipeline_counts(ctx)
    srcs = ctx.tunables.get("sources", default={}) or {}
    on = [f"{k} {float(v):g}" for k, v in srcs.items() if float(v or 0) > 0]
    off = [k for k, v in srcs.items() if not float(v or 0) > 0]
    lines = [
        "⚙️ " + ("⏸ PAUSED (/resume)" if ctx.paused else "Running") + " · "
        + ("🧪 DRY RUN: nothing really sent" if ctx.dry_run else "🟢 LIVE: really sending")
        + " · forms " + ("paused (/resume_forms)" if ctx.forms_paused else "on"),
        f"Privacy tick-boxes: {tick_txt}",
        f"Forms cap today: {forms_target(ctx)} · done so far: {forms_today(ctx)['done']}",
        f"Checking: {checked / 15:.1f} firms a minute (last 15 min)",
        f"Form-ready firms waiting: {p['forms']} new + about {rotation_due_count(ctx, 0)} rotation due · "
        f"{p['email']} for email · {p['to_check']} to check",
        ch_bulk_line(ctx),
        "Sources on: " + (", ".join(on) or "none") + (" · off: " + ", ".join(off) if off else ""),
        f"Firms: {db.scalar('SELECT COUNT(*) FROM firms', (), 0)} · do-not-contact entries: "
        f"{db.scalar('SELECT COUNT(*) FROM suppression', (), 0)}",
    ]
    return "\n".join(lines)


def ch_bulk_line(ctx) -> str:
    """Companies House bulk file: load progress, then how many of its companies have been looked up."""
    db = ctx.db
    try:
        st = json.loads(db.kv_get("ch_bulk_load") or "null")
    except ValueError:
        st = None
    if st and st.get("urls") is not None:
        return (f"CH bulk file: loading part {int(st.get('part', 0)) + 1} of {len(st['urls'])} "
                f"({int(st.get('rows', 0)):,} rows read, {int(st.get('kept', 0)):,} kept)")
    try:
        total = db.scalar("SELECT COUNT(*) FROM ch_bulk", (), 0)
        done = db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='done'", (), 0)
    except Exception:          # table not made yet
        total = done = 0
    snap = db.kv_get("ch_bulk_snapshot")
    if not total:
        return "CH bulk file: not loaded yet"
    return (f"CH bulk file: loaded" + (f" ({snap})" if snap else "") + f" · {total:,} companies, "
            f"{done:,} looked up ({_rate(done, total)})")


def queue_text(ctx, limit: int = 15, kinds_out: tuple = ()) -> tuple[str, list]:
    """Ray's open queue (other than kinds_out), at most `limit` items, always under Telegram's size limit."""
    marks = ",".join("?" * len(kinds_out))
    where = "status='open'" + (f" AND kind NOT IN ({marks}) AND kind NOT LIKE '%\\_form' ESCAPE '\\'"
                               if kinds_out else "")
    total = ctx.db.scalar(f"SELECT COUNT(*) FROM ray_queue WHERE {where}", tuple(kinds_out), 0)
    rows = ctx.db.all(f"SELECT id, kind, title, url FROM ray_queue WHERE {where} ORDER BY id LIMIT ?",
                      (*kinds_out, limit))
    if not rows:
        return "Your queue is empty." if not kinds_out else "Nothing else in your queue.", []
    lines, buttons, size = ["Your queue:"], [], 12
    for r in rows:
        line = f"#{r['id']} [{r['kind']}] {r['title'][:120]}" + (f"\n   {r['url'][:200]}" if r["url"] else "")
        if size + len(line) > 3600:          # stay well under Telegram's 4096 with the 'more' line
            break
        lines.append(line)
        size += len(line) + 1
        row = [("Done", f"qdone:{r['id']}")]
        if r["kind"] == "prospect":
            row.insert(0, ("Send prospects", "prospects_ok"))
        buttons.append(row)
    if total > len(buttons):
        lines.append(f"…and {total - len(buttons)} more (tap Done on these to see the rest)")
    return "\n".join(lines), buttons


def weekly_window(ctx, days: int = 7) -> str:
    return (ctx.now() - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- weekly (Monday 08:00)
def _rate(a: int, b: int) -> str:
    return f"{round(100 * a / b)}%" if b else "–"


def weekly_report(ctx, days: int = 7) -> str:
    """Last 7 days for Ray: forms, emails, replies and reply rates, best subject, approvals, stops, top rejection
    reasons, spam check. Under ~25 short lines."""
    db, since = ctx.db, weekly_window(ctx, days)
    sts, col = (("dry_run", "dry_run"), "created_at") if ctx.dry_run else (SENT_STATUSES, "sent_at")
    lines = [f"📅 Week to {ctx.now():%a %d %b}" + ("  (DRY RUN: nothing really sent)" if ctx.dry_run else "")]

    fk = {r["kind"]: r["n"] for r in db.all(
        f"SELECT kind, COUNT(*) n FROM messages WHERE channel='form' AND status IN (?,?) AND {col}>=? GROUP BY kind",
        (*sts, since))}
    forms = sum(fk.values())
    lines.append(f"📝 Forms (no CAPTCHA): {forms} · {forms - fk.get('rotation', 0)} new, {fk.get('rotation', 0)} rotation"
                 f" · about {round(forms / 5)} a weekday")
    ek = {r["kind"]: r["n"] for r in db.all(
        f"SELECT kind, COUNT(*) n FROM messages WHERE channel='email' AND status IN (?,?) AND {col}>=? "
        "AND kind NOT IN ('reply','apology') GROUP BY kind", (*sts, since))}
    lines.append(f"✉️ Emails: {sum(ek.values())} · {ek.get('first', 0)} new, {ek.get('followup', 0)} follow-ups, "
                 f"{ek.get('prospect', 0)} prospects")

    reps = {r["category"] or "other": r["n"] for r in db.all(
        "SELECT category, COUNT(*) n FROM replies WHERE received_at>=? AND category NOT IN " + _NOT_A_REPLY_SQL + " "
        "GROUP BY category ORDER BY n DESC", (since,))}
    lines.append(f"💬 Replies: {sum(reps.values())}" + (" (" + ", ".join(
        f"{v} {REPLY_LABELS.get(k, k)}" for k, v in reps.items()) + ")" if reps else ""))

    # reply rate: firms we contacted this week on that channel who replied (not bounce / out-of-office)
    replied_sql = ("EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=m.firm_id AND r.received_at>=? "
                   "AND r.category NOT IN " + _NOT_A_REPLY_SQL + ")")
    per_channel = []
    for ch in ("form", "email"):
        row = db.one(f"SELECT COUNT(DISTINCT m.firm_id) n, COUNT(DISTINCT CASE WHEN {replied_sql} THEN m.firm_id END) r "
                     f"FROM messages m WHERE m.channel=? AND m.status IN (?,?) AND m.{col}>=?", (since, ch, *sts, since))
        per_channel.append(f"{'forms' if ch == 'form' else 'emails'} {_rate(row['r'], row['n'])} ({row['r']}/{row['n']})")
    lines.append("📈 Reply rate: " + " · ".join(per_channel))
    seg = db.all(f"SELECT COALESCE(f.segment,'other') seg, COUNT(DISTINCT m.firm_id) n, "
                 f"COUNT(DISTINCT CASE WHEN {replied_sql} THEN m.firm_id END) r FROM messages m "
                 f"JOIN firms f ON f.id=m.firm_id WHERE m.status IN (?,?) AND m.{col}>=? AND m.channel IN ('form','email') "
                 "GROUP BY 1 ORDER BY n DESC LIMIT 5", (since, *sts, since))
    if seg:
        lines.append("   By type: " + " · ".join(f"{r['seg']} {_rate(r['r'], r['n'])} ({r['r']}/{r['n']})" for r in seg))

    subj = db.all(f"SELECT m.variant v, MAX(m.subject) subject, COUNT(DISTINCT m.firm_id) n, "
                  f"COUNT(DISTINCT CASE WHEN {replied_sql} THEN m.firm_id END) r FROM messages m "
                  f"WHERE m.channel='email' AND m.kind='first' AND m.status IN (?,?) AND m.{col}>=? "
                  "AND m.variant IS NOT NULL AND m.variant!='ray' GROUP BY m.variant", (since, *sts, since))
    enough = [r for r in subj if r["n"] >= 20]
    if enough:
        best = max(enough, key=lambda r: (r["r"] / r["n"], r["n"]))
        lines.append(f"🏷 Best subject: {best['v']} {_rate(best['r'], best['n'])} replies"
                     + (f" (\"{best['subject'][:60]}\")" if best["subject"] else "") + " · "
                     + ", ".join(f"{r['v']} {_rate(r['r'], r['n'])}" for r in subj if r is not best))
    elif subj:
        lines.append("🏷 Subject test: too early to tell (" + ", ".join(f"{r['v']} {r['n']} sent" for r in subj) + ")")

    ev = lambda t: db.scalar("SELECT COUNT(*) FROM events WHERE type=? AND ts>=?", (t, since), 0)  # noqa: E731
    stops = reps.get("stop", 0) + db.scalar("SELECT COUNT(*) FROM suppression WHERE source='telegram' AND created_at>=?",
                                            (since,), 0)
    lines.append(f"✅ Approved us: {ev('approved')} · 🚫 Stops / not a fit: {stops} · ⚠️ Complaints: {reps.get('complaint', 0)}")
    try:                                 # agent 9's win report: 2 lines (approvals, reply -> approved rate)
        from .warm import win_report
        lines.append(win_report(ctx, compact=True))
    except Exception:                    # the weekly report always goes out
        pass
    try:                                 # IMP2d: Ray's quotes -> win rate (only once he logs quotes)
        from .quotes import summary_line as quotes_line
        ql = quotes_line(db, days)
        if ql:
            lines.append(ql)
    except Exception:
        pass
    try:                                 # agent 10's tenders digest (top few; the report stays phone-sized)
        from .finder.tenders import weekly_digest
        lines += weekly_digest(ctx).splitlines()[:7]
    except Exception:
        pass

    rej: dict[str, int] = {}
    for r in db.all("SELECT data FROM events WHERE type='rejected' AND ts>=?", (since,)):
        try:
            key = _reason_key(json.loads(r["data"] or "{}").get("reason"))
        except ValueError:
            key = "unknown"
        rej[key] = rej.get(key, 0) + 1
    if rej:
        lines.append(f"🧹 Leads rejected: {sum(rej.values())} · top reasons:")
        for k, v in sorted(rej.items(), key=lambda kv: -kv[1])[:5]:
            lines.append(f"   {v} × {k}")

    pl = {r["r"]: r["n"] for r in db.all("SELECT COALESCE(result,'waiting') r, COUNT(*) n FROM placement_tests "
                                         "WHERE sent_at>=? GROUP BY 1", (since,))}
    if pl:
        lines.append(f"📬 Spam checks: {sum(pl.values())} · {pl.get('inbox', 0)} inbox, {pl.get('spam', 0)} spam"
                     + "".join(f", {v} {k}" for k, v in pl.items() if k not in ("inbox", "spam"))
                     + (" ✅" if pl.get("inbox") and not pl.get("spam") else " ⚠️" if pl.get("spam") else ""))
    else:
        lines.append("📬 Spam checks: none this week")
    found = db.scalar("SELECT COUNT(*) FROM firms WHERE created_at>=?", (since,), 0)
    ok = ev("verified")
    lines.append(f"🗂 Leads: {found} found, {ok} checked OK")
    return "\n".join(lines)[:3900]


# ---------------------------------------------------------------- Ray's lookups (/top_keywords, /firm)
def keywords_text(ctx, best: bool = True, n: int = 10) -> str:
    """Which searches find form-ready (no-CAPTCHA) firms. 'verified' in keywords = form-ready firms found."""
    db = ctx.db
    if best:
        rows = db.all("SELECT * FROM keywords WHERE found>0 ORDER BY verified DESC, found DESC LIMIT ?", (n,))
        title = "🔑 Best searches (form-ready firms / firms found):"
    else:
        rows = db.all("SELECT * FROM keywords WHERE runs>=2 AND retired=0 ORDER BY "
                      "CAST(verified AS REAL)/MAX(found,1), runs DESC LIMIT ?", (n,))
        title = "🪫 Weakest searches still running (form-ready / found, runs):"
    lines = [title]
    for r in rows:
        lines.append(f" {r['verified']}/{r['found']}" + ("" if best else f" ({r['runs']} runs)")
                     + f" · {r['query'][:50]} [{r['source']}" + (f", {r['segment']}" if r["segment"] else "") + "]")
    if len(lines) == 1:
        lines.append(" none yet")
    try:
        from .finder.keywords import form_yield
        fy = form_yield(ctx)
        if fy:
            lines.append("By source: " + ", ".join(f"{k} {v}" for k, v in sorted(fy.items(), key=lambda kv: -kv[1])))
    except Exception:
        pass
    return "\n".join(lines)


def firm_text(ctx, arg: str) -> str:
    """One screen about one firm: status, channel, form, last touches, next rotation, replies, why rejected."""
    from .db import norm_domain
    db = ctx.db
    dom = norm_domain(arg or "") if "." in (arg or "") else None
    f = db.one("SELECT * FROM firms WHERE domain=?", (dom,)) if dom else None
    if f is None and (arg or "").strip():
        rows = db.all("SELECT * FROM firms WHERE lower(name) LIKE ? ORDER BY id DESC LIMIT 4",
                      (f"%{arg.strip().lower()}%",))
        if len(rows) > 1:
            return "Several firms match:\n" + "\n".join(f" /firm {r['domain'] or r['name']}" for r in rows)
        f = rows[0] if rows else None
    if f is None:
        return "Send it like: /firm acmeblocks.co.uk (no firm found for that)."
    notes = {}
    try:
        notes = json.loads(f["form_notes"] or "{}")
    except ValueError:
        pass
    lines = [f"🏢 {f['name']} ({f['domain'] or '-'})",
             f"Status: {f['status']} · channel: {f['channel'] or '-'} · type: {f['segment'] or '-'} · found via "
             f"{f['source']}"]
    try:                                                 # B4: a licensed source's attribution (council rates: OGL)
        lic = (json.loads(f["corporate_evidence"] or "{}") or {}).get("licence")
    except (ValueError, TypeError, AttributeError, IndexError, KeyError):
        lic = None
    if lic:
        lines.append(str(lic)[:300])
    if f["company_no"]:
        lines.append(f"Company: {f['company_no']} ({f['company_type'] or '?'}, "
                     + ("corporate ✓" if f["is_corporate"] == 1 else "not confirmed corporate") + ")")
    form = ("CAPTCHA – skipped" if notes.get("captcha") else "no CAPTCHA") if f["form_url"] else None
    lines.append(f"Form: {f['form_url'][:120]} ({form})" if f["form_url"] else "Form: none found")
    past, replied = [], False
    try:
        from .checker.gate import touches
        past, replied = touches(ctx, f)
    except Exception:
        pass
    if past:
        lines.append("Last touches: " + ", ".join(f"{d:%d %b} {ch}" for d, ch in reversed(past[-4:])))
    else:
        lines.append("Last touches: none")
    sup = db.one("SELECT reason FROM suppression WHERE kind='domain' AND value=?", (f["domain"],)) if f["domain"] else None
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    form_days = [d for d, ch in past if ch == "form"]
    if sup or f["status"] in ("dnc", "approved", "rejected"):
        lines.append("Next rotation: none (" + (sup["reason"][:60] if sup else f["status"]) + ")")
    elif replied or f["status"] == "replied":
        lines.append("Next rotation: none (they replied: your conversation)")
    elif not f["form_url"] or notes.get("captcha"):
        lines.append("Next rotation: none (no usable form)")
    elif form_days:
        nxt = max(form_days) + timedelta(days=rot)
        lines.append(f"Next rotation: {nxt:%a %d %b}" + (" (due now)" if nxt <= ctx.now().date() else ""))
    else:
        lines.append("Next rotation: first form not sent yet")
    reps = db.all("SELECT category, received_at FROM replies WHERE firm_id=? ORDER BY id DESC", (f["id"],))
    if reps:
        cats: dict[str, int] = {}
        for r in reps:
            cats[r["category"]] = cats.get(r["category"], 0) + 1
        real = {k: v for k, v in cats.items() if k not in NOT_A_REPLY}
        ign = sum(v for k, v in cats.items() if k in NOT_A_REPLY)
        lines.append(f"Replies: {sum(real.values())}"
                     + (" (" + ", ".join(f"{v} {REPLY_LABELS.get(k, k)}" for k, v in real.items()) + ")" if real else "")
                     + (f" · {ign} automatic ignored" if ign else "")
                     + f" · last {(reps[0]['received_at'] or '')[:10]}: {REPLY_LABELS.get(reps[0]['category'], reps[0]['category'])}")
    else:
        lines.append("Replies: none")
    if f["status"] == "rejected" and f["reject_reason"]:
        lines.append(f"Why rejected: {f['reject_reason'][:120]}")
    if f["fact_text"]:
        lines.append(f"Fact: {f['fact_text'][:140]}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 13:00 ping when forms are behind
def midday_ping(ctx, behind_ratio: float = 0.9) -> str | None:
    """'⏱ 62 forms by 13:00, on track for ~180 today ... main limit: ...' or None when forms are on pace."""
    from .forms.submit import forms_window                 # forms keep their own window (24/7 since 15 Dec)
    win = forms_window(ctx)
    start, end = win.get("start", "08:00"), win.get("end", "17:30")
    now = ctx.now()
    to_min = lambda hm: int(hm[:2]) * 60 + int(hm[3:5])  # noqa: E731
    t0, t1, t = to_min(start), to_min(end), now.hour * 60 + now.minute
    if now.weekday() not in (win.get("days", [0, 1, 2, 3, 4]) or []) or not t0 < t < t1:
        return None
    f = forms_today(ctx)
    target, done = f["target"], f["done"]
    if target <= 0:
        return None
    projected = round(done * (t1 - t0) / (t - t0))
    if projected >= behind_ratio * target:
        return None
    remaining = max(0, target - done)
    waiting = pipeline_counts(ctx)["forms"] + rotation_due_count(ctx, 0)
    hours_left = (t1 - t) / 60
    if ctx.paused:
        why = "the bot is paused (/resume)"
    elif ctx.forms_paused:
        why = "forms are paused (/resume_forms)"
    elif ctx.db.kv_get("forms_cap_halved_on") == now.date().isoformat():
        why = "today's cap was halved after a complaint"
    elif waiting < remaining:
        why = f"not enough form-ready firms ({waiting} waiting)"
    elif f["per_hour"] and f["per_hour"] * hours_left < remaining:
        why = f"forms are slow (about {f['per_hour']:g} an hour)"
    elif f["failed"] + f["skipped"] > done:
        top = f["top_reasons"][0][0] if f["top_reasons"] else "various"
        why = f"many forms fail or get skipped (mostly: {top})"
    elif f["no_captcha_rate"] is not None and f["no_captcha_rate"] < 0.5:
        why = f"most forms found have a CAPTCHA ({100 - round(100 * f['no_captcha_rate'])}%)"
    else:
        why = "a slow start this morning; it should catch up"
    verb = "filled (DRY RUN)" if ctx.dry_run else ""
    return (f"⏱ {done} forms {verb + ' ' if verb else ''}by {now:%H:%M}, on track for ~{projected} today "
            f"(target {target}). Main limit: {why}.")


# ---------------------------------------------------------------- /warm
def warm_text(ctx, limit: int = 5) -> tuple[str, list[tuple[str, list]]]:
    """Warm leads by stage, plus up to `limit` lead cards with buttons (callbacks handled by leadbot.warm)."""
    from .warm import STAGE_LABEL, STAGES, leads
    rows = leads(ctx)
    if not rows:
        return "🤝 Warm leads: none yet. They appear here once a firm really replies.", []
    lines = [f"🤝 Warm leads: {len(rows)}"]
    for st in STAGES:
        group = [r for r in rows if r["stage"] == st]
        if group:
            names = " · ".join(r["name"][:28] for r in group[:6]) + (" …" if len(group) > 6 else "")
            lines.append(f"{STAGE_LABEL[st].capitalize()} ({len(group)}): {names}")
    cards = []
    for r in [x for x in rows if x["stage"] not in ("approved", "lost")][:limit]:
        fid = r["firm_id"]
        wait = (f" · waiting on us {round(r['waiting_hours'])}h" if r.get("waiting_on") == "us" and r.get("waiting_hours")
                else f" · waiting on them {r['waiting_days']} working days" if r.get("waiting_days") else "")
        text = (f"🤝 {r['name']} ({r['domain'] or '-'}) · {STAGE_LABEL[r['stage']]}{wait}\n"
                f"Next: {r['next_action']}" + (f"\nLast: \u201c{r['snippet'][:140]}\u201d" if r.get("snippet") else ""))
        row = []
        if r.get("waiting_on") == "us":
            row.append(("✅ Answered already", f"warm_done:{r['last_in_reply_id']}"))
        elif r["stage"] == "waiting_on_them":
            row.append(("📝 Follow-up draft", f"warm_draft:{fid}"))
        cards.append((text[:900], [row, [("Approved", f"warm_stage:{fid}:approved"), ("Lost", f"warm_stage:{fid}:lost")]]
                      if row else [[("Approved", f"warm_stage:{fid}:approved"), ("Lost", f"warm_stage:{fid}:lost")]]))
    more = len([x for x in rows if x["stage"] not in ("approved", "lost")]) - len(cards)
    if more > 0:
        lines.append(f"(showing the {len(cards)} most urgent below; {more} more on the dashboard)")
    return "\n".join(lines), cards


# ---------------------------------------------------------------- live: hourly pulse, /live
POSITIVE_CATS = ("interested", "job", "approved", "price", "certs", "call")


def _utc(dt) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def livewatch_problems(ctx) -> list[str] | None:
    """Failing 'must be zero' checks from leadbot.livewatch (agent 1), as short texts. None = livewatch not there.
    Accepts must_be_zero(ctx) / checks(ctx) / run(ctx) / check(ctx) returning {name: n}, [(name, n|ok, detail)]
    or [{'name', 'value'|'count'|'ok', 'detail'}]; anything non-zero / not ok is a problem."""
    try:
        import importlib
        lw = importlib.import_module("leadbot.livewatch")
    except ImportError:
        return None
    if callable(getattr(lw, "watch", None)):          # agent 1's livewatch.watch(ctx, minutes) -> dict
        try:
            r = lw.watch(ctx, minutes=60)
        except Exception as e:
            return [f"live check error ({type(e).__name__})"]
        out = []
        for key, title, who in (("blocked_sends", "sent to a firm already blocked", "firm"),
                                ("duplicates", "same firm twice within 14 days", "firm"),
                                ("identity", "info@ / 8144 in a sent message", "firm")):
            rows = (r or {}).get(key) or []
            if rows:
                names = ", ".join(str(x.get(who) or "?") for x in rows[:3] if isinstance(x, dict))
                out.append(f"{title} = {len(rows)}" + (f" ({names[:60]})" if names else ""))
        return out
    fn = next((getattr(lw, n) for n in ("must_be_zero", "checks", "run", "check") if callable(getattr(lw, n, None))),
              None)
    if fn is None:
        return None
    try:
        res = fn(ctx)
    except Exception as e:
        return [f"live check error ({type(e).__name__})"]
    out = []
    items = res.items() if isinstance(res, dict) else (res or [])
    for it in items:
        if isinstance(it, dict):
            name = it.get("name") or it.get("check") or "?"
            val = it.get("value", it.get("count", it.get("ok")))
            detail = it.get("detail") or ""
        else:
            name, val, detail = (list(it) + [None, ""])[:3]
        bad = (val is False) or (isinstance(val, str) and val.upper() == "FAIL") or \
              (isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0)
        if bad:
            out.append(f"{name}" + (f" = {val}" if isinstance(val, (int, float)) and not isinstance(val, bool) else "")
                       + (f" ({str(detail)[:60]})" if detail else ""))
    return out


def window_counts(ctx, a, b) -> dict:
    """What happened between a and b (aware datetimes)."""
    db, ua, ub = ctx.db, _utc(a), _utc(b)
    cond, col = _done_sql(ctx)
    forms = db.one(f"SELECT COUNT(*) n, SUM(CASE WHEN {UNCONF_SQL} THEN 1 ELSE 0 END) u FROM messages "
                   f"WHERE channel='form' AND {cond} AND {col}>=? AND {col}<?", (ua, ub))
    emails = db.scalar(f"SELECT COUNT(*) FROM messages WHERE channel='email' AND {cond} AND {col}>=? AND {col}<? "
                       "AND kind NOT IN ('apology')", (ua, ub), 0)
    reps = db.all("SELECT category FROM replies WHERE received_at>=? AND received_at<? AND category NOT IN "
                  + _NOT_A_REPLY_SQL, (ua, ub))
    failed = 0 if ctx.dry_run else db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' "
                                             "AND created_at>=? AND created_at<?", (ua, ub), 0)
    return {"forms": forms["n"] or 0, "unconfirmed": forms["u"] or 0, "failed": failed,
            "confirmed": (forms["n"] or 0) - (forms["u"] or 0), "emails": emails, "replies": len(reps),
            "positive": sum(r["category"] in POSITIVE_CATS for r in reps),
            "complaints": sum(r["category"] == "complaint" for r in reps)}


def _clicks_today(ctx, since: str) -> int:
    """LEAD3: every real Send click since `since` - the same count as the attempts ceiling (forms/clicks.py)."""
    if ctx.dry_run:
        return 0
    from .forms.clicks import clicks_between
    try:
        return clicks_between(ctx.db.conn, since, "9999-12-31 23:59:59")
    except Exception:                    # noqa: BLE001 - a report line never fails on this
        return 0


def _cap_by_attempts(ctx) -> bool:
    """forms.cap_counts: 'accepted' (default, Ray 16 Dec 02:41) or 'attempts' (the old count)."""
    try:
        return str(ctx.limits.get("forms", "cap_counts", default="accepted") or "accepted").lower().startswith("attempt")
    except Exception:
        return False


def pulse_line(ctx, a, b, problems: list[str] | None = None) -> str | None:
    """'⏱ 14:00-15:00: 31 forms sent (2 unconfirmed), 9 emails, 3 replies (1 interested), 0 problems · today 118/250'.
    None when nothing happened and nothing is wrong."""
    c = window_counts(ctx, a, b)
    n_prob = len(problems or []) + c["complaints"]
    if not (c["forms"] or c["emails"] or c["replies"] or n_prob):
        return None
    f = forms_today(ctx)
    verb = "filled" if ctx.dry_run else "sent"
    proof = "" if ctx.dry_run or not (c["forms"] or c["failed"]) else \
        f" (✅ {c['confirmed']} confirmed · 🟡 {c['unconfirmed']} no thank-you · ❌ {c['failed']} failed)"
    line = (f"⏱ {a:%H:%M}-{b:%H:%M}: {c['forms']} forms {verb}" + proof
            + f", {c['emails']} emails, {c['replies']} replies"
            + (f" ({c['positive']} interested)" if c["positive"] else "")
            + f", {n_prob} problem{'s' if n_prob != 1 else ''} · today "
            + (f"{f['done']}/{f['target']}" if ctx.dry_run or _cap_by_attempts(ctx) else
               f"{f['confirmed']}/{f['target']} accepted · {f.get('tried', f['done'] + (f.get('failed') or 0))} tried"))
    if n_prob:
        line = "⚠️ " + line + "\n   " + "; ".join((problems or []) + (
            [f"{c['complaints']} complaint(s)"] if c["complaints"] else []))[:300]
    try:                                   # agent 10: forms filtered before sending today
        from .forms.prefilter import filtered_line
        day0 = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
        from .forms import by_hand as _bh
        fl = filtered_line(ctx.db, day0.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                           hand_on=_bh.enabled(ctx.limits))
        if fl:
            line += "\n   🧹 " + fl
    except Exception:
        pass
    try:                                   # supply autopilot's last run (every 15 min): ready firms, forecast, fixes
        from .supply import pulse_line as supply_pulse
        sl = supply_pulse(ctx)
        if sl:
            line += "\n   " + sl
    except Exception:
        pass
    return line


def live_text(ctx, n: int = 10) -> str:
    """/live: the last n things the bot did or got (forms, emails, replies), newest first.
    Forms: ✅ confirmed (site / server) · ✉️ confirmed by email · 🟡 no thank-you (probably sent) · 📝 older sends."""
    db = ctx.db
    lvl = "m.proof_level" if "proof_level" in {r["name"] for r in db.all("PRAGMA table_info(messages)")} else "NULL"
    rows = db.all(
        "SELECT * FROM ("
        " SELECT m.sent_at AS t, 'form' AS what, m.kind AS kind, f.name AS name, "
        f"        ({M_UNCONF_SQL}) AS unconf, NULL AS cat, {lvl} AS lvl FROM messages m "
        "  LEFT JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status='sent' AND m.sent_at IS NOT NULL "
        " UNION ALL SELECT m.sent_at, 'email', m.kind, f.name, 0, NULL, NULL FROM messages m "
        "  LEFT JOIN firms f ON f.id=m.firm_id WHERE m.channel='email' AND m.status='sent' AND m.sent_at IS NOT NULL "
        " UNION ALL SELECT r.received_at, 'reply', NULL, COALESCE(f.name, r.from_addr), 0, r.category, NULL FROM replies r "
        "  LEFT JOIN firms f ON f.id=r.firm_id WHERE r.received_at IS NOT NULL "
        ") ORDER BY t DESC LIMIT ?", (n,))
    if not rows:
        return "Nothing yet." + (" (DRY RUN: nothing is really sent.)" if ctx.dry_run else "")
    lines = [f"🔴 Live: last {len(rows)}" + (" (DRY RUN)" if ctx.dry_run else "")]
    today = ctx.now().strftime("%d %b")
    for r in rows:
        t = _local_hhmm(ctx, r["t"])
        t = t[7:] if t.startswith(today) else t
        name = (r["name"] or "?")[:34]
        if r["what"] == "form":
            lv = r["lvl"] if r["lvl"] in ("email", "server", "page") else None
            icon = "🟡" if r["unconf"] else ICON.get(lv, "📝") if lv else "📝"
            lines.append(f"{t} {icon} form → {name}" + (" (rotation)" if r["kind"] == "rotation" else "")
                         + (" · no thank-you (probably sent)" if r["unconf"] else
                            " · confirmed by email" if lv == "email" else " · confirmed" if lv else ""))
        elif r["what"] == "email":
            lines.append(f"{t} ✉️ email → {name}" + (f" ({r['kind']})" if r["kind"] not in (None, "first") else ""))
        else:
            ignored = r["cat"] in NOT_A_REPLY
            lines.append(f"{t} 💬 reply ← {name}: {REPLY_LABELS.get(r['cat'], r['cat'] or 'reply')}"
                         + (" (ignored)" if ignored else ""))
    return "\n".join(lines)
