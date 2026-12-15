"""Daily report and status text for Telegram. Short and plain."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone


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
        "replies": q("SELECT COUNT(*) FROM replies WHERE category NOT IN ('bounce','ooo') AND received_at>=?", since),
        "optouts": q("SELECT COUNT(*) FROM replies WHERE category='stop' AND received_at>=?", since),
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
                "approved": "approved us", "stop": "stop", "complaint": "complaint"}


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
    (r"block|captcha|challenge", "site blocks bots"),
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


def forms_today(ctx) -> dict:
    """Forms done today. In dry run, 'done' means filled but not submitted."""
    db, since = ctx.db, _since_utc(ctx)
    done_status = "dry_run" if ctx.dry_run else "sent"
    col = "created_at" if ctx.dry_run else "sent_at"
    rows = db.all(f"SELECT kind, COUNT(*) n FROM messages WHERE channel='form' AND status=? AND {col}>=? GROUP BY kind",
                  (done_status, since))
    by_kind = {r["kind"]: r["n"] for r in rows}
    reasons: dict[str, int] = {}
    for r in db.all("SELECT data FROM events WHERE type='form_skipped' AND ts>=?", (since,)):
        try:
            key = _friendly(json.loads(r["data"] or "{}").get("reason"))
        except ValueError:
            key = "unknown"
        reasons[key] = reasons.get(key, 0) + 1
    return {
        "done": sum(by_kind.values()),
        "rotation": by_kind.get("rotation", 0),
        "new": sum(v for k, v in by_kind.items() if k != "rotation"),
        "failed": db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' AND "
                            "COALESCE(sent_at, created_at)>=?", (since,), 0),
        "skipped": sum(reasons.values()),
        "top_reasons": sorted(reasons.items(), key=lambda kv: -kv[1])[:3],
        "captcha_open": db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='captcha_form' AND status='open'", (), 0),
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
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND m.status='sent'),''),"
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
                      "('bounce','ooo') GROUP BY category ORDER BY n DESC", (_since_utc(ctx),))
    return {r["category"] or "other": r["n"] for r in rows}


def crossed_off_today(ctx) -> dict[str, int]:
    db, since = ctx.db, _since_utc(ctx)
    return {
        "approved": db.scalar("SELECT COUNT(*) FROM events WHERE type='approved' AND ts>=?", (since,), 0),
        "stops": db.scalar("SELECT COUNT(*) FROM replies WHERE category='stop' AND received_at>=?", (since,), 0)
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
    if ctx.paused:
        lines.append("⏸ Bot is PAUSED (/resume to restart)")
    if ctx.forms_paused:
        lines.append("⏸ Forms are paused after complaints (/resume_forms)")

    f = forms_today(ctx)
    verb = "filled" if ctx.dry_run else "sent"
    lines.append(f"📝 Forms {verb}: {f['done']} of {f['target']}{_pct(f['done'], f['target'])}"
                 f" · {f['new']} new, {f['rotation']} rotation")
    if f["failed"] or f["skipped"]:
        why = ", ".join(f"{k} {v}" for k, v in f["top_reasons"])
        lines.append(f"   Not sent: {f['failed']} failed, {f['skipped']} skipped" + (f" ({why})" if why else ""))
    if f["captcha_open"] or f["tickbox_open"]:
        lines.append(f"   Waiting for you: {f['captcha_open']} CAPTCHA, {f['tickbox_open']} tick-box forms (/queue)")

    e = emails_today(ctx)
    cap = sum(caps.values()) if caps else None
    if cap is None and health and health.get("mailboxes"):
        cap = sum(int(b.get("cap_today") or 0) for b in health["mailboxes"].values())
    kinds = ", ".join(f"{v} {k}" for k, v in (("new", e["first"]), ("follow-ups", e["followup"]),
                                                ("prospects", e["prospect"])) if v)
    lines.append(f"✉️ Emails {'drafted' if ctx.dry_run else 'sent'}: {e['total']}" + (f" of {cap}" if cap else "")
                 + (f" · {kinds}" if kinds else "") + (f" · {e['bounces']} bounced" if e["bounces"] else ""))

    r = replies_today(ctx)
    if r:
        lines.append(f"💬 Replies: {sum(r.values())} (" +
                     ", ".join(f"{v} {REPLY_LABELS.get(k, k)}" for k, v in r.items()) + ")")
    hot = interested_today(ctx)
    if hot:
        lines.append("🔥 For you: " + "; ".join(hot[:5]))
    x = crossed_off_today(ctx)
    lines.append(f"✅ Approved us: {x['approved']} · 🚫 Stops: {x['stops']} · ⚠️ Complaints: {x['complaints']}")

    lines.append(spam_check_line(ctx, health))
    if health:
        lights = health.get("lights") or {}
        if lights and health.get("overall") != "green":
            lines.append(f"Email health: {health.get('overall', '')} " +
                         ", ".join(f"{k.split('@')[0]}@ {v}" for k, v in lights.items()))
        if health.get("caps_tomorrow_total") is not None:
            lines.append(f"Next sending day's email cap: {health['caps_tomorrow_total']}")

    lines.append(f"🔁 Rotation due tomorrow: about {rotation_due_count(ctx, 1)} firms")
    p, n = pipeline_counts(ctx), daily_numbers(ctx)
    lines.append(f"🗂 Leads today: {n['found']} found, {n['verified']} checked OK, {n['rejected']} rejected")
    lines.append(f"   Pipeline: {p['forms']} ready for forms · {p['email']} for email · {p['to_check']} to check")
    left, free = free_brave_left(ctx)
    spent, ai_cap = ai_spend(ctx)
    lines.append(f"🔎 Free Brave searches left: {left} of {free} · 🤖 AI: ${spent:.2f} of ${ai_cap:.0f} this month")
    paid = round(ctx.budget.spent_usd(), 2)
    if paid or ctx.budget.cap_usd:
        lines.append(f"Paid data this month: ${paid} of ${ctx.budget.cap_usd:.0f}")
    q = ctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE status='open'", (), 0)
    if q:
        lines.append(f"📥 Your queue: {q} items (/queue)")
    return "\n".join(lines)


def forms_text(ctx) -> str:
    """/forms: today's forms, the last 5 sent, and the next rotation batch."""
    f = forms_today(ctx)
    verb = "filled (DRY RUN: not submitted)" if ctx.dry_run else "sent"
    lines = [f"📝 Forms today: {f['done']} of {f['target']} {verb} · {f['new']} new, {f['rotation']} rotation"]
    if f["failed"] or f["skipped"]:
        lines.append(f"Not sent: {f['failed']} failed, {f['skipped']} skipped")
    status, col = ("dry_run", "created_at") if ctx.dry_run else ("sent", "sent_at")
    rows = ctx.db.all(f"SELECT m.kind, m.{col} AS t, f.name, f.domain FROM messages m JOIN firms f ON f.id=m.firm_id "
                      f"WHERE m.channel='form' AND m.status=? ORDER BY m.{col} DESC, m.id DESC LIMIT 5", (status,))
    if rows:
        lines.append("Last 5:")
        for r in rows:
            t = _local_hhmm(ctx, r["t"])
            lines.append(f" {t} {r['name'][:32]} ({r['domain'] or '-'})" + (" · rotation" if r["kind"] == "rotation" else ""))
    else:
        lines.append("None yet today." if not f["done"] else "")
    lines.append(f"🔁 Next rotation batch: about {rotation_due_count(ctx, 0)} firms due now "
                 f"(sent after today's new firms) · about {rotation_due_count(ctx, 1)} tomorrow")
    if f["captcha_open"] or f["tickbox_open"]:
        lines.append(f"Waiting for you: {f['captcha_open']} CAPTCHA, {f['tickbox_open']} tick-box forms (/queue)")
    if ctx.forms_paused:
        lines.append("⏸ Forms are paused after complaints (/resume_forms)")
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
    db = ctx.db
    total = db.scalar("SELECT COUNT(*) FROM firms", (), 0)
    ready = db.scalar("SELECT COUNT(*) FROM firms WHERE status='verified'", (), 0)
    contacted = db.scalar("SELECT COUNT(*) FROM firms WHERE status='contacted'", (), 0)
    dnc = db.scalar("SELECT COUNT(*) FROM suppression", (), 0)
    lines = [
        "Status: " + ("PAUSED" if ctx.paused else "running") + (" (dry run)" if ctx.dry_run else ""),
        "Forms: " + ("paused (/resume_forms)" if ctx.forms_paused else "on"),
        f"Firms: {total} total, {ready} ready, {contacted} contacted",
        f"Do-not-contact entries: {dnc}",
        f"Budget: ${ctx.budget.spent_usd():.2f} of ${ctx.budget.cap_usd:.0f} this month",
    ]
    return "\n".join(lines)


def queue_text(ctx, limit: int = 15) -> tuple[str, list]:
    rows = ctx.db.all("SELECT id, kind, title, url FROM ray_queue WHERE status='open' ORDER BY id LIMIT ?", (limit,))
    if not rows:
        return "Your queue is empty.", []
    lines, buttons = ["Your queue:"], []
    for r in rows:
        lines.append(f"#{r['id']} [{r['kind']}] {r['title']}" + (f"\n   {r['url']}" if r["url"] else ""))
        row = [("Done", f"qdone:{r['id']}")]
        if r["kind"] == "prospect":
            row.insert(0, ("Send prospects", "prospects_ok"))
        buttons.append(row)
    return "\n".join(lines), buttons


def weekly_window(ctx, days: int = 7) -> str:
    return (ctx.now() - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
