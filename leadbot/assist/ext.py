"""Edge extension API (Ray 17:01: CAPTCHAs in his own Edge on his laptop, with the ConstFix helper by agent 15).

The extension asks for up to 3 jobs, fills each form in Ray's own browser (his home connection: usually "just press
Send" or one tick), Ray does the CAPTCHA and presses Send, and the extension reports what happened. The server keeps
everything that matters:
  - a job is only handed out after a FRESH send_gate(assist=True) (corporate, DNC, Ray's 30 days, rotation, Gmail);
  - each job holds a 10-minute claim lock, so no other helper or lane works on the same firm at the same time;
  - results are written down exactly like a forms-lane send (variant 'assist', 2-week rotation, proof columns,
    screenshot under <data>/screenshots).
Contract: docs/CAPTCHA_ASSIST.md, "Edge extension API".
"""
from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from pathlib import Path

from . import core
from .session import AssistError, identity_values

log = logging.getLogger("leadbot.assist")

MAX_N = 3
MAX_JPEG = 800_000
JOB_KEY = "assist_ext:"          # kv assist_ext:<job id> = json {fid, mid, kind, dev, until, done}
RESULTS = ("sent", "unconfirmed", "failed", "skipped", "not_solved", "no_captcha")
SKIP_DAYS = 14
RULES = [
    "Fill only what the job describes: the identity values exactly as given, the message (message_fits[N] when a box "
    "holds at most N characters), the subject, an enquiry-type choice of General / Other / Enquiry.",
    "Never fill hidden fields or honeypots, never tick marketing / newsletter boxes, tick a required privacy box only "
    "when privacy_tick_allowed is true, never type passwords, bank details, VAT or UTR numbers.",
    "Never solve, guess or bypass the CAPTCHA and never use a solving service: Ray does the CAPTCHA himself.",
    "The form is sent once, by Ray's own press of its Send button (or the helper's, right after Ray says so).",
    "When dry_run is true, fill the form but never send it (report skipped with detail 'dry run').",
    "Report every job (result or skip) within its claim time (claim_until); ask /next again to keep a job.",
]


class BadRequest(AssistError):
    """A malformed request (HTTP 400)."""


def _job_rec(ctx, jid) -> dict | None:
    if not isinstance(jid, str) or not re.fullmatch(r"x[A-Za-z0-9_-]{12,24}", jid):
        return None
    try:
        return json.loads(ctx.db.kv_get(f"{JOB_KEY}{jid}") or "null")
    except ValueError:
        return None


def _payload(ctx, firm, notes: dict, kind: str, body: str, jid: str, until: int) -> dict | None:
    from leadbot.forms.submit import fit_message
    from .session import _host
    values = identity_values(ctx, body)
    if values is None:
        return None
    k, eff, label = core.effort(notes)
    try:
        from leadbot.forms.captcha import KIND_LABEL
        kind_label = KIND_LABEL.get(k, k)
    except Exception:
        kind_label = k
    url = firm["form_url"]
    return {
        "job": jid, "firm_id": firm["id"], "firm": firm["name"], "form_url": url,
        "allowed_hosts": sorted({_host(url), _host(firm["website"] or ""),
                                 (firm["domain"] or "").lower().removeprefix("www.")} - {""}),
        "kind": kind, "captcha": {"type": k, "label": kind_label, "effort": eff, "effort_label": label},
        "subject": values["subject"], "message": body,
        "message_fits": {str(n): f for n in (2000, 1000, 500, 300, 200) if (f := fit_message(body, n))},
        "identity": {x: values[x] for x in ("name", "first_name", "last_name", "company", "email", "phone",
                                            "phone_digits", "website", "job_title")},
        "privacy_tick_allowed": ctx.settings.allow_privacy_tickbox is True,
        "field_notes": notes.get("fields") or [], "tickbox_label": notes.get("tickbox_label") or "",
        "claim_until": until, "dry_run": bool(ctx.dry_run), "rules": RULES,
    }


def _own_claims(ctx, device: str) -> list[tuple[int, str]]:
    now = f"{int(time.time()):010d}"
    rows = ctx.db.all("SELECT key, value FROM kv WHERE key LIKE ? AND value > ? AND value LIKE ?",
                      (core.CLAIM_KEY + "%", now, f"%|ext:{device}|%"))
    return [(int(r["key"][len(core.CLAIM_KEY):]), r["value"].rsplit("|", 1)[1]) for r in rows]


def next_jobs(ctx, device: str, n) -> dict:
    """Up to n (<= 3) jobs: this device's unfinished ones first (re-claimed), then new ones, easiest CAPTCHA first."""
    from leadbot.checker.gate import next_form_kind
    from leadbot.forms import submit as S
    try:
        n = max(1, min(MAX_N, int(n or 1)))
    except (TypeError, ValueError):
        raise BadRequest("n must be 1 to 3") from None
    if not core.is_on(ctx):
        return {"jobs": [], "note": "CAPTCHA help is off: send /assist on to the bot."}
    if not core.gate_hooked():
        return {"jobs": [], "note": "CAPTCHA help isn't switched on in the send gate."}
    why = S._not_now(ctx)
    if why:
        return {"jobs": [], "note": f"Not now: {why}."}
    who = f"ext:{device}"
    jobs: list[dict] = []
    for fid, jid in _own_claims(ctx, device):                     # after a browser restart: the same jobs again
        if len(jobs) >= n:
            break
        rec = _job_rec(ctx, jid)
        firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        msg = ctx.db.one("SELECT * FROM messages WHERE id=?", (rec["mid"],)) if rec else None
        if not rec or rec.get("done") or firm is None or msg is None or msg["status"] != "drafted":
            continue
        until = int(time.time()) + core.CLAIM_S
        core.claim(ctx, fid, who, jid)
        p = _payload(ctx, firm, json.loads(firm["form_notes"] or "{}"), rec["kind"], msg["body"], jid, until)
        if p:
            jobs.append(p)
    room = core.room_today(ctx, running=core.claimed_now(ctx))
    tries = 0
    for r, notes in core.ready_rows(ctx):
        if len(jobs) >= n or room <= 0 or tries >= n * 6:
            break
        tries += 1
        kind = next_form_kind(ctx, r)
        if kind is None:
            continue
        ok, _ = core.gate(ctx, r["id"], kind)                     # fresh, every time a job is handed out
        if not ok:
            continue
        jid = "x" + secrets.token_urlsafe(12)
        until = int(time.time()) + core.CLAIM_S
        if not S.claim_firm(ctx, r["id"]):                        # the forms lane (any worker) has it today
            continue
        if not core.claim(ctx, r["id"], who, jid):
            continue
        mid, body = core.draft(ctx, r, kind, r["form_url"])
        p = _payload(ctx, r, notes, kind, body, jid, until) if mid else None
        if p is None:
            core.release(ctx, r["id"], jid)
            core.close_message(ctx, mid, "cannot be written")
            core.mark_tried(ctx, r["id"], 1)
            continue
        ctx.db.kv_set(f"{S._attempt_key(ctx)}{r['id']}", ctx.now().date().isoformat())   # the forms lane leaves it
        ctx.db.kv_set(f"{JOB_KEY}{jid}", json.dumps({"fid": r["id"], "mid": mid, "kind": kind, "dev": device,
                                                     "captcha": p["captcha"]["type"], "at": int(time.time())}))
        ctx.db.log_event("assist_claimed", r["id"], "assist", {"job": jid[:7], "where": "extension", "kind": kind,
                                                               "captcha": p["captcha"]["type"],
                                                               "effort": p["captcha"]["effort"], "message_id": mid})
        jobs.append(p)
        room -= 1
    out = {"jobs": jobs, "left_today": max(0, room)}
    if not jobs:
        out["note"] = "Nothing ready right now." if room > 0 else "Today's CAPTCHA limit is reached."
    return out


def _picture(ctx, firm, data) -> str | None:
    """The after-screenshot: JPEG (or PNG) <= 800 KB, strict base64. Saved under <data>/screenshots/forms/<day>/."""
    if not data:
        return None
    if not isinstance(data, str) or len(data) > MAX_JPEG * 4 // 3 + 8:
        raise BadRequest("screenshot missing or bigger than 800 KB")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        raise BadRequest("screenshot is not base64") from None
    if len(raw) > MAX_JPEG:
        raise BadRequest("screenshot bigger than 800 KB")
    if raw[:3] == b"\xff\xd8\xff":
        ext = "jpg"
    elif raw[:8] == b"\x89PNG\r\n\x1a\n":
        ext = "png"
    else:
        raise BadRequest("screenshot must be a JPEG")
    d = Path(ctx.settings.screenshots_dir) / "forms" / ctx.now().date().isoformat()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{firm['id']}-{re.sub(r'[^a-z0-9.-]', '_', (firm['domain'] or 'firm').lower())}-ext-after.{ext}"
    path.write_bytes(raw)
    return str(path)


def _clean(v, n: int) -> str:
    return "".join(ch for ch in str(v or "")[:n] if ch.isprintable() or ch == "\n")


def result(ctx, device: str, body: dict) -> dict:
    from leadbot.forms.submit import UNCONFIRMED
    jid = body.get("job")
    rec = _job_rec(ctx, jid)
    if rec is None:
        raise AssistError("unknown job")
    if rec.get("dev") != device:
        raise AssistError("not your job")
    if rec.get("done"):
        raise AssistError("already recorded")
    status = body.get("status")
    if status not in RESULTS:
        raise BadRequest(f"status must be one of {', '.join(RESULTS)}")
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (rec["fid"],))
    if firm is None:
        raise AssistError("unknown firm")
    detail, proof = _clean(body.get("detail"), 200), _clean(body.get("proof_text"), 500)
    after = _picture(ctx, firm, body.get("screenshot")) if status in ("sent", "unconfirmed", "failed") else None
    fid, mid = rec["fid"], rec["mid"]
    outcome, opened = status, True
    if status in ("sent", "unconfirmed", "failed"):
        if ctx.dry_run:
            ctx.db.log_event("assist_worker_error", fid, "assist", {"job": jid[:7], "error": "sent in dry run"})
        st = {"unconfirmed": UNCONFIRMED}.get(status, status)
        level = body.get("level") if status == "sent" and body.get("level") in ("server", "page") else None
        core.record_send(ctx, firm, mid, st, detail or status, kind=rec["kind"], where="extension",
                         url=firm["form_url"] or "", after=after, proof=proof, proof_level=level)
        outcome = st
    elif status == "no_captcha":
        if firm["channel"] == "assist":
            ctx.db.execute("UPDATE firms SET channel='form', updated_at=datetime('now') WHERE id=?", (fid,))
        core.close_message(ctx, mid, "no CAPTCHA any more")
        core.mark_tried(ctx, fid)
        opened = False
    else:                                                          # skipped / not_solved: nothing was sent
        core.close_message(ctx, mid, f"{status}: {detail}"[:120])
        core.mark_tried(ctx, fid, SKIP_DAYS if status == "skipped" and body.get("permanent") else 0)
        opened = status == "not_solved"
        if status == "skipped":
            ctx.db.log_event("assist_skipped", fid, "assist", {"job": jid[:7], "reason": detail,
                                                               "permanent": bool(body.get("permanent"))})
    rec["done"] = status
    ctx.db.kv_set(f"{JOB_KEY}{jid}", json.dumps(rec))
    core.release(ctx, fid, jid)
    ctx.db.log_event("assist_closed", fid, "assist", {"job": jid[:7], "where": "extension", "via": "extension",
                                                      "captcha": rec.get("captcha") or "other", "opened": opened,
                                                      "outcome": outcome, "reason": detail[:200]})
    return {"ok": True, "recorded": status, "today": today(ctx)}


def skip(ctx, device: str, body: dict) -> dict:
    """Ray skips a job: nothing is sent, the lock is released, not offered again today (14 days if permanent)."""
    return result(ctx, device, {"job": body.get("job"), "status": "skipped",
                                "detail": body.get("reason") or "skipped by Ray", "permanent": body.get("permanent")})


def today(ctx) -> dict:
    lo, hi = core._bounds(ctx)
    failed = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND variant=? AND status='failed' "
                           "AND created_at >= ? AND created_at < ?", (core.VARIANT, lo, hi), 0)
    return {"sent": core.sent_today(ctx), "failed": failed, "used": core.done_today(ctx), "max": core.daily_max(ctx),
            "left": core.room_today(ctx, running=core.claimed_now(ctx))}


def summary(ctx, device: str) -> dict:
    """For the extension's start screen: today's numbers and what's ready, easiest first. 'ready' is a quick count
    (cheap checks only); send_gate runs when a job is handed out."""
    from leadbot.forms import submit as S
    from leadbot.forms.captcha import EFFORT_LABEL, EFFORT_RANK
    by: dict[str, int] = {}
    total = 0
    if core.is_on(ctx):
        for _, notes in core.ready_rows(ctx):
            eff = core.effort(notes)[1]
            by[eff] = by.get(eff, 0) + 1
            total += 1
    return {"on": core.is_on(ctx), "where": core.get_where(ctx), "dry_run": bool(ctx.dry_run),
            "not_now": S._not_now(ctx), "today": today(ctx), "mine": len(_own_claims(ctx, device)),
            "ready": {"total": total, "by_effort": [{"effort": e, "label": EFFORT_LABEL.get(e, e), "n": by[e]}
                                                    for e in sorted(by, key=lambda e: EFFORT_RANK.get(e, 9))]}}
