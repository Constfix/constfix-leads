"""One resend with plainer wording for forms a website firewall refused because of the message CONTENT.

Ray (16 Dec 04:12 Tbilisi): "firewall blocking ones change their message differently and resent that should work".
Many 403s came from our own text ('24/7', '|', apostrophes look like code to a content firewall). A firm whose form was
refused with HTTP 403 / 406 by a content rule gets ONE more try, with wording.plain() (no addresses in the text, no
symbols), through the normal forms lane: same bot, same address, same identity, the normal send gate and daily cap.

Never retried: a bot challenge / 'bad bot' / rate limit (Cloudflare 'checking your browser', Imunify, Sucuri, HTTP
429) - rewording can't help there, and getting past it would mean disguising the bot, which we don't do. A 404 (a form
that posts nowhere) is a dead form, not a firewall. One retry per firm, ever (kv form_plain_retry:<id> = the day it
was queued; that firm keeps the plain wording on later sends too). Nothing is deleted; every requeue is an event.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta, timezone

KEY = "form_plain_retry:"
KEY2 = "form_minimal_retry:"          # Ray 16 Dec 04:51: the plain resend was refused too -> one minimal resend, then stop
STAGE2_AFTER_HOURS = 6
FIREWALL = re.compile(r"refused it \(HTTP 40[36]|form service refused|firewall|HTTP 40[36]\b|Not Acceptable", re.I)
BOT_CHECK = re.compile(r"challenge|bad bot|bot protection|automated|blocked because|access denied|are you (?:a )?human|"
                       r"verify you|captcha|cf-chl|\b1020\b|imunify|sucuri|HTTP 429|too many requests|rate limit|"
                       r"human check", re.I)


def _gap_hours(limits) -> float:
    try:
        return max(0.0, float(limits.get("forms", "plain_retry_gap_hours", default=6) or 0))
    except (TypeError, ValueError, AttributeError):
        return 6.0


def enabled(limits) -> bool:
    try:
        return bool(limits.get("forms", "plain_retry_after_firewall", default=True))
    except (TypeError, AttributeError):
        return True


def uses_plain(ctx, firm_id: int) -> bool:
    """This firm's firewall refused our wording once: it gets wording.plain() from now on."""
    return bool(ctx.db.kv_get(f"{KEY}{firm_id}"))


def uses_minimal(ctx, firm_id: int) -> bool:
    return bool(ctx.db.kv_get(f"{KEY2}{firm_id}"))


def stage2_candidates(ctx, days: int = 3, limit: int = 200) -> list[dict]:
    """Firms whose PLAIN resend was refused by a content firewall again (not a bot check): one last, minimal resend.
    Only after STAGE2_AFTER_HOURS, never a third time."""
    from .requeue_fixed import NOT_AGAIN
    now = ctx.now().astimezone(timezone.utc)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    settle = (now - timedelta(hours=STAGE2_AFTER_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    rows = ctx.db.all("SELECT m.firm_id, m.created_at, COALESCE(m.blocked_reason,'') r, COALESCE(m.proof_text,'') pt, "
                      "COALESCE(m.proof_net,'') pn FROM messages m WHERE m.channel='form' "
                      "AND m.status IN ('blocked','failed') AND COALESCE(m.variant,'') NOT IN ('assist','by_hand') "
                      "AND m.created_at >= ? ORDER BY m.id DESC", (since,))
    seen: set = set()
    out = []
    for r in rows:
        fid = r["firm_id"]
        if not fid or fid in seen:
            continue
        seen.add(fid)
        queued = ctx.db.kv_get(f"{KEY}{fid}")
        if not queued or ctx.db.kv_get(f"{KEY2}{fid}"):
            continue                                      # never had the plain resend, or already had the minimal one
        if (r["created_at"] or "")[:10] < queued or (r["created_at"] or "") > settle:
            continue                                      # this failure is older than the plain resend, or too recent
        if not FIREWALL.search(r["r"]) or NOT_AGAIN.search(r["r"]) or BOT_CHECK.search(" ".join((r["r"], r["pt"], r["pn"]))):
            continue
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None or f["status"] not in ("verified", "contacted") or not f["is_corporate"]:
            continue
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent' AND sent_at >= ?",
                         (fid, since), 0):
            continue
        try:
            notes = json.loads(f["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        url = f["form_url"] or notes.get("form_url")
        if url:
            out.append({"firm_id": fid, "name": f["name"], "status": f["status"], "form_url": url,
                        "why": r["r"][:120], "stage": 2})
    return out[:limit]


def candidates(ctx, days: int = 3, limit: int = 200) -> list[dict]:
    from .requeue_fixed import NOT_AGAIN
    since = (ctx.now().astimezone(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rows = ctx.db.all("SELECT m.firm_id, COALESCE(m.blocked_reason,'') r, COALESCE(m.proof_text,'') pt, "
                      "COALESCE(m.proof_net,'') pn FROM messages m WHERE m.channel='form' "
                      "AND m.status IN ('blocked','failed') AND COALESCE(m.variant,'') NOT IN ('assist','by_hand') "
                      "AND m.created_at >= ? ORDER BY m.id DESC", (since,))
    seen: set = set()
    out = []
    for r in rows:
        fid = r["firm_id"]
        if not fid or fid in seen:
            continue
        seen.add(fid)                                     # the firm's latest failure decides
        if not FIREWALL.search(r["r"]) or NOT_AGAIN.search(r["r"]):
            continue
        if BOT_CHECK.search(" ".join((r["r"], r["pt"], r["pn"]))):
            continue                                      # a bot check: never worked round
        if ctx.db.kv_get(f"{KEY}{fid}"):
            continue                                      # once per firm, ever
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None or f["status"] not in ("verified", "contacted") or not f["is_corporate"]:
            continue
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent' AND sent_at >= ?",
                         (fid, since), 0):
            continue                                      # it went in since
        try:
            notes = json.loads(f["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        url = f["form_url"] or notes.get("form_url")
        if url:
            out.append({"firm_id": fid, "name": f["name"], "status": f["status"], "form_url": url,
                        "why": r["r"][:120]})
    return out[:limit]


def apply(ctx, rows: list[dict]) -> int:
    today = ctx.now().date().isoformat()
    n = 0
    for r in rows:
        fid = r["firm_id"]
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        key = KEY2 if r.get("stage") == 2 else KEY
        if f is None or ctx.db.kv_get(f"{key}{fid}"):
            continue
        ctx.db.kv_set(f"{key}{fid}", today)
        try:
            notes = json.loads(f["form_notes"] or "{}") or {}
        except (ValueError, TypeError):
            notes = {}
        if notes.get("form_problem"):
            notes["form_problem_before"] = notes.pop("form_problem")
        notes["usable"] = True
        if f["status"] == "verified":
            ctx.db.execute("UPDATE firms SET channel='form', form_url=COALESCE(form_url, ?), form_notes=?, "
                           "updated_at=datetime('now') WHERE id=?", (r["form_url"], json.dumps(notes), fid))
        else:
            ctx.db.execute("UPDATE firms SET form_url=COALESCE(form_url, ?), form_notes=?, updated_at=datetime('now') "
                           "WHERE id=?", (r["form_url"], json.dumps(notes), fid))
        # Ray 16 Dec 04:30 ('firewall turns the bot around'): never the same site twice in a row - the plain resend
        # waits forms.plain_retry_gap_hours (6) after the refusal; release_due_retries frees it then (0 = at once)
        gap_h = _gap_hours(ctx.limits)
        ctx.db.execute("DELETE FROM kv WHERE key=?", (f"rot_defer:{fid}",))
        if gap_h > 0:
            from .submit import _retry_at
            ctx.db.kv_set(f"form_try:{fid}", today)
            _retry_at(ctx, fid, gap_h * 60, "plain-words resend after their firewall, not straight away")
        else:
            for key in (f"form_try:{fid}", f"form_dry:{fid}"):                           # free for today
                ctx.db.execute("DELETE FROM kv WHERE key=?", (key,))
        ctx.db.execute("UPDATE ray_queue SET status='dismissed' WHERE kind='form_by_hand' AND firm_id=? "
                       "AND status='open'", (fid,))                                         # kept, never deleted
        ctx.db.log_event("form_minimal_retry_queued" if r.get("stage") == 2 else "form_plain_retry_queued", fid,
                         "forms", {"why": r["why"], "from_channel": f["channel"]})
        n += 1
    return n


def run(ctx) -> int:
    """Every 30 min (job form_filter): queue the new content-firewall refusals for their one plain resend."""
    if getattr(ctx, "dry_run", False) or not enabled(ctx.limits):
        return 0
    return apply(ctx, candidates(ctx)) + apply(ctx, stage2_candidates(ctx))
