"""Daily report and status text for Telegram. Short and plain."""
from __future__ import annotations

from datetime import timedelta, timezone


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
        "WHERE r.received_at>=? AND r.category IN ('interested','job','price','certs','call','keep_on_file','question')",
        (since,),
    )
    return [f"{r['name'] or r['from_addr']} ({r['category']})" for r in rows]


def daily_report(ctx, health: dict | None = None, caps: dict | None = None) -> str:
    n = daily_numbers(ctx)
    lines = [f"📊 {ctx.now():%a %d %b}" + ("  (DRY RUN: nothing really sent)" if ctx.dry_run else "")]
    if ctx.paused:
        lines.append("⏸ Bot is PAUSED (/resume to restart)")
    lines.append(f"Leads: {n['found']} found, {n['verified']} checked OK, {n['rejected']} rejected. Ready to contact: {n['pipeline']}")
    em = n["emails_sent"] if not ctx.dry_run else n["emails_dry"]
    lines.append(f"Emails: {em} sent, {n['bounces']} bounced, {n['replies']} replies, {n['optouts']} opt-outs")
    fm = n["forms_sent"] if not ctx.dry_run else n["forms_dry"]
    lines.append(f"Forms: {fm} sent, {n['forms_failed']} failed")
    if n["blocked"]:
        lines.append(f"Blocked by the rule checker: {n['blocked']}")
    if n["complaints"]:
        lines.append(f"⚠️ Complaints today: {n['complaints']}")
    hot = interested_today(ctx)
    if hot:
        lines.append("🔥 Replies for you: " + "; ".join(hot[:8]))
    if health:
        lights = health.get("lights") or {}
        if lights:
            lines.append(f"Health: {health.get('overall', '')} " +
                         ", ".join(f"{k.split('@')[0]} {v}" for k, v in lights.items()))
        if health.get("spam_check") and health["spam_check"] != "on":
            lines.append("⚠️ " + health["spam_check"])
        if health.get("caps_tomorrow_total") is not None:
            lines.append(f"Next sending day's email cap: {health['caps_tomorrow_total']}")
    elif caps:
        lines.append(f"Email cap today: {sum(caps.values())}")
    pl = placement_today(ctx)
    if pl:
        lines.append("Spam check today: " + ", ".join(f"{k} {v}" for k, v in pl.items()))
    lines.append(f"Paid data this month: ${n['spend_month']} of ${n['budget']:.0f}")
    if n["queue_open"]:
        lines.append(f"Your queue: {n['queue_open']} items (/queue)")
    return "\n".join(lines)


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
