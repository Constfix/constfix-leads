"""Form volume: start 40/day, +20 per complaint-free week since the first form send, hard cap 120.
A complaint halves today's cap; 2 complaints inside 7 days stop forms until Ray sends /resume_forms."""
from __future__ import annotations

from datetime import date, datetime, timedelta


def _today(ctx) -> date:
    return ctx.now().date()


def _lim(ctx, key: str, default: int) -> int:
    return int(ctx.limits.get("forms", key, default=default))


def clean_weeks(ctx) -> int:
    """Completed weeks since the first real form submission that had no form complaint."""
    first = ctx.db.scalar("SELECT MIN(sent_at) FROM messages WHERE channel='form' AND status IN ('sent','failed') "
                          "AND sent_at IS NOT NULL")
    if not first:
        return 0
    d0 = datetime.fromisoformat(first).date()
    weeks = max(0, (_today(ctx) - d0).days // 7)
    bad = [datetime.fromisoformat(r["ts"]).date() for r in
           ctx.db.all("SELECT ts FROM events WHERE type='form_complaint' AND ts >= ?", (first,))]
    return sum(1 for k in range(weeks)
               if not any(d0 + timedelta(days=7 * k) <= d < d0 + timedelta(days=7 * (k + 1)) for d in bad))


def forms_cap_today(ctx) -> int:
    start, inc, hard = _lim(ctx, "start_per_day", 40), _lim(ctx, "weekly_increase", 20), _lim(ctx, "hard_cap_per_day", 120)
    tuned = ctx.tunables.get("forms", "per_day")
    base = max(start, int(tuned)) if isinstance(tuned, (int, float)) else start   # brain may raise the base
    cap = min(hard, base + inc * clean_weeks(ctx))
    if ctx.db.kv_get("forms_cap_halved_on") == _today(ctx).isoformat():
        cap //= 2
    return max(0, cap)


def on_complaint(ctx, firm_id: int) -> None:
    """Firm to DNC, halve today's form cap, alert Ray; complaints_to_stop in the window -> forms_paused=1."""
    firm = ctx.db.one("SELECT id, name, domain FROM firms WHERE id=?", (firm_id,))
    name = firm["name"] if firm else f"firm {firm_id}"
    if firm:
        if firm["domain"]:
            ctx.db.suppress("domain", firm["domain"], "complained about form", "forms")
        ctx.db.suppress("name", firm["name"], "complained about form", "forms")
        ctx.db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE id=?", (firm_id,))
    ctx.db.log_event("form_complaint", firm_id, "forms")
    ctx.db.queue_for_ray("complaint", f"Form complaint: {name}", "Added to do-not-contact. Any reply is yours to send.",
                         firm_id=firm_id)
    if ctx.limits.get("forms", "complaint_halves_cap", default=True):
        ctx.db.kv_set("forms_cap_halved_on", _today(ctx).isoformat())
    domain = f" ({firm['domain']})" if firm and firm["domain"] else ""
    ctx.notifier.alert(f"Form complaint from {name}{domain}. Added to do-not-contact. "
                       f"Today's form cap is now {forms_cap_today(ctx)}.", kind="complaint")
    window, stop_at = _lim(ctx, "complaints_window_days", 7), _lim(ctx, "complaints_to_stop", 2)
    n = ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_complaint' AND ts >= datetime('now', ?)",
                      (f"-{window} days",), 0)
    if n >= stop_at and ctx.db.kv_get("forms_paused") != "1":
        ctx.db.kv_set("forms_paused", "1")
        ctx.db.log_event("forms_paused", source="forms", data={"complaints": n, "window_days": window})
        ctx.notifier.alert(f"{n} form complaints in {window} days: contact forms are stopped. "
                           f"Restart them in the app (Settings, Pause contact forms) or send /resume_forms.",
                           kind="spam_stop")
