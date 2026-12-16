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
FIREWALL = re.compile(r"refused it \(HTTP 40[36]|form service refused|firewall|HTTP 40[36]\b|Not Acceptable", re.I)
BOT_CHECK = re.compile(r"challenge|bad bot|bot protection|automated|blocked because|access denied|are you (?:a )?human|"
                       r"verify you|captcha|cf-chl|\b1020\b|imunify|sucuri|HTTP 429|too many requests|rate limit|"
                       r"human check", re.I)


def enabled(limits) -> bool:
    try:
        return bool(limits.get("forms", "plain_retry_after_firewall", default=True))
    except (TypeError, AttributeError):
        return True


def uses_plain(ctx, firm_id: int) -> bool:
    """This firm's firewall refused our wording once: it gets wording.plain() from now on."""
    return bool(ctx.db.kv_get(f"{KEY}{firm_id}"))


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
        if f is None or ctx.db.kv_get(f"{KEY}{fid}"):
            continue
        ctx.db.kv_set(f"{KEY}{fid}", today)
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
        for key in (f"form_try:{fid}", f"form_dry:{fid}", f"rot_defer:{fid}"):          # free for today
            ctx.db.execute("DELETE FROM kv WHERE key=?", (key,))
        ctx.db.execute("UPDATE ray_queue SET status='dismissed' WHERE kind='form_by_hand' AND firm_id=? "
                       "AND status='open'", (fid,))                                         # kept, never deleted
        ctx.db.log_event("form_plain_retry_queued", fid, "forms", {"why": r["why"], "from_channel": f["channel"]})
        n += 1
    return n


def run(ctx) -> int:
    """Every 30 min (job form_filter): queue the new content-firewall refusals for their one plain resend."""
    if getattr(ctx, "dry_run", False) or not enabled(ctx.limits):
        return 0
    return apply(ctx, candidates(ctx))
