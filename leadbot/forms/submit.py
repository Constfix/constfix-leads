"""submit_due_forms: send first-touch messages through verified firms' general enquiry forms, honestly and politely.

Never solves, bypasses or outsources a CAPTCHA: CAPTCHA forms go to Ray's queue. Never ticks marketing boxes.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from contextlib import nullcontext
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from ..facts import check_form_message
from . import browser as B
from .caps import forms_cap_today
from .inspect import inspect_page, store_notes

log = logging.getLogger("leadbot.forms")
SUBJECT = "Repairs and maintenance contractor"
COUNT_KEYS = ("sent", "failed", "dry_run", "queued_captcha", "queued_tickbox", "skipped")
SUCCESS = re.compile(r"thank\s*(?:you|s)\b|\breceived\b|has\s+been\s+sent|was\s+sent|message\s+sent|successfully|"
                     r"\bsuccess\b|be\s+in\s+touch|get\s+back\s+to\s+you|\bsubmitted\b", re.I)
ERROR = re.compile(r"\berror\b|\binvalid\b|is\s+required|required\s+field|please\s+(?:fill|complete|enter|check|correct)|"
                   r"failed\s+to\s+send|could\s+not\s+be\s+sent|couldn't\s+be\s+sent|was\s+a\s+problem|try\s+again", re.I)
THANKS_URL = re.compile(r"thank|success|sent|confirm|received", re.I)
INVALID_JS = ("() => document.querySelectorAll('[aria-invalid=\"true\"], .wpcf7-not-valid, .gfield_error, "
              ".wpforms-error, .has-error, .is-invalid').length")
SUBMIT_SEL = "button[type=submit], input[type=submit], input[type=image], button:not([type])"


def _utc(ctx) -> str:
    return ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _not_now(ctx) -> str | None:
    if ctx.paused:
        return "paused"
    if ctx.forms_paused:
        return "forms paused (needs /resume_forms)"
    now, win = ctx.now(), ctx.limits.get("send_window", default={}) or {}
    if now.weekday() not in tuple(win.get("days", (0, 1, 2, 3, 4))):
        return "not a weekday"
    if not (win.get("start", "08:00") <= now.strftime("%H:%M") < win.get("end", "17:30")):
        return "outside send window"
    return None


def done_today(ctx) -> int:
    day = ctx.now().astimezone(timezone.utc).date().isoformat()
    return ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND ((status IN ('sent','failed') "
                         "AND date(sent_at)=?) OR (status='dry_run' AND date(created_at)=?))", (day, day), 0)


def _pace(ctx, sleep) -> bool:
    """Wait until min_seconds_between (+ up to 40% jitter) has passed since the last real submission.
    Sleeps in short steps so /pause takes effect within a minute. False if paused or the window closed."""
    gap = float(ctx.limits.get("forms", "min_seconds_between", default=150))
    last = float(ctx.db.kv_get("forms_last_submit_ts") or 0)
    wait = last + gap * (1 + random.uniform(0, 0.4)) - time.time()
    while wait > 0:
        step = min(wait, 10.0)
        sleep(step)
        wait -= step
        if _not_now(ctx):
            return False
    return _not_now(ctx) is None


def _shot(ctx, page, firm, stage: str) -> str:
    d = Path(ctx.settings.screenshots_dir) / "forms" / ctx.now().date().isoformat()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{firm['id']}-{re.sub(r'[^a-z0-9.-]', '_', (firm['domain'] or 'firm').lower())}-{stage}.png"
    try:
        page.screenshot(path=str(path), full_page=True)
    except Exception:
        page.screenshot(path=str(path))
    return str(path)


def _skip(ctx, firm, reason: str, channel: str | None = "none") -> str:
    if channel:
        ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?", (channel, firm["id"]))
    ctx.db.log_event("form_skipped", firm["id"], "forms", {"reason": reason})
    return "skipped"


def _skip_reason(notes: dict) -> str | None:
    if notes.get("blocked"):
        return notes.get("reason", "site blocks the bot")
    if not notes.get("has_form"):
        return notes.get("reason", "no form")
    for k in ("no_solicitation", "resident_repair_form", "careers"):
        if notes.get(k):
            return k
    if notes.get("unfillable_required"):
        return "required fields we can't fill honestly: " + ", ".join(notes["unfillable_required"])
    return None


def _check(loc) -> None:
    try:
        loc.check(timeout=5000)
    except Exception:
        loc.check(force=True, timeout=5000)


def _fill(page, plan: list[dict], values: dict, tick: bool) -> None:
    for st in plan:
        loc = page.frames[st["frame"]].locator(f'[data-lb="{st["i"]}"]')
        if st["act"] == "fill":
            loc.fill(values[st["role"]])
        elif st["act"] == "select":
            loc.select_option(value=st["value"])
        elif st["act"] == "radio" or (st["act"] == "tick" and tick):
            _check(loc)


def _all_text(page) -> str:
    out = []
    for fr in page.frames:
        try:
            out.append(fr.evaluate("() => document.body ? document.body.innerText : ''"))
        except Exception:
            pass
    return "\n".join(out)


def _invalid(page) -> int:
    try:
        return int(page.main_frame.evaluate(INVALID_JS))
    except Exception:
        return 0


def _judge(page, before: str, before_url: str, before_invalid: int) -> str | None:
    url = urlparse(page.url)
    if page.url != before_url and THANKS_URL.search(url.path + "?" + url.query):
        return "sent"
    after = _all_text(page)
    ok = len(SUCCESS.findall(after)) > len(SUCCESS.findall(before))
    bad = len(ERROR.findall(after)) > len(ERROR.findall(before)) or _invalid(page) > before_invalid
    return "failed" if bad else "sent" if ok else None


def _submit(page, form: dict, wait_s: float = 20.0) -> tuple[str, str, bool]:
    """Click submit and confirm. -> (status 'sent'|'failed', detail, submitted?)."""
    fr = page.frames[form["frame"]]
    floc = fr.locator(f'form[data-lbf="{form["index"]}"]')
    if not floc.evaluate("f => f.checkValidity()"):
        return "failed", "browser validation stopped the form", False
    before, before_url, before_invalid = _all_text(page), page.url, _invalid(page)
    btn = floc.locator(SUBMIT_SEL).first
    if btn.count():
        btn.click(timeout=10_000)
    else:
        floc.evaluate("f => f.requestSubmit()")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        page.wait_for_timeout(700)
        B.settle(page, 3000)
        verdict = _judge(page, before, before_url, before_invalid)
        if verdict:
            return verdict, "success message seen" if verdict == "sent" else "error or validation message", True
    return "failed", "no success message seen", True


def _process(ctx, browser, firm, sleep) -> str:
    fid = firm["id"]
    if not ctx.dry_run:                    # one real attempt per firm per day / per rotation
        ctx.db.kv_set(f"form_try:{fid}", ctx.now().date().isoformat())
    page = B.new_page(browser)
    try:
        notes, form, plan = inspect_page(ctx, firm, page)
        store_notes(ctx, fid, notes)
        skip = _skip_reason(notes)
        if skip:
            return _skip(ctx, firm, skip)
        allow = ctx.settings.allow_privacy_tickbox
        if notes["tickbox"] and allow is False and not notes["captcha"]:
            return _skip(ctx, firm, "required tick box (Ray said no)")
        ray_kind = "captcha_form" if notes["captcha"] else "tickbox_form" if notes["tickbox"] and allow is None else None

        from leadbot.checker import send_gate                      # lazy: Agent 3
        from leadbot.checker.gate import next_form_kind
        kind = next_form_kind(ctx, firm) or "first"
        ok, reason = send_gate(ctx, fid, "form", kind)
        if not ok:
            return _skip(ctx, firm, f"send_gate: {reason}", channel=None if kind == "rotation" else "none")
        from leadbot.outreach_mail import write_message            # lazy: Agent 4
        mid = write_message(ctx, fid, kind=kind, channel="form")
        msg = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
        if msg is None or msg["status"] == "blocked":
            return _skip(ctx, firm, "message blocked by the phrase checker", channel=None)
        body = msg["body"]
        chk = check_form_message(body)
        if not chk.ok:
            ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", ("; ".join(chk.problems), mid))
            return _skip(ctx, firm, "message failed check_form_message", channel=None)
        url = notes["form_url"]
        ctx.db.execute("UPDATE messages SET mailbox=?, subject=COALESCE(subject, ?) WHERE id=?", (url, SUBJECT, mid))

        if ray_kind:   # never solve, bypass or outsource a CAPTCHA; Ray decides on tick boxes
            what = "CAPTCHA form" if ray_kind == "captcha_form" else f"Tick box form ('{notes['tickbox_label'][:60]}')"
            ctx.db.queue_for_ray(ray_kind, f"{what}: {firm['name']}",
                                 f"Form: {url}\nSubject: {SUBJECT}\n\n{body}", url=url, firm_id=fid)
            ctx.db.execute("UPDATE firms SET channel='ray', updated_at=datetime('now') WHERE id=?", (fid,))
            ctx.db.log_event("form_queued_for_ray", fid, "forms", {"kind": ray_kind, "message_id": mid})
            return "queued_captcha" if ray_kind == "captcha_form" else "queued_tickbox"

        ident = ctx.limits.get("identity", default={}) or {}
        values = {"name": ident["form_name"], "first_name": ident["form_name"], "last_name": ident.get("form_last_name", ""),
                  "company": ident["form_company"], "email": ident["form_email"], "phone": ident["form_phone"],
                  "phone_digits": re.sub(r"\D", "", ident["form_phone"]), "subject": SUBJECT, "message": body,
                  "website": "https://constfix.co.uk", "job_title": "Manager"}
        never = [n.lower().replace(" ", "") for n in ident.get("never_use", ())]
        if any(n in v.lower().replace(" ", "") for v in values.values() for n in never):
            return _skip(ctx, firm, "identity would use a forbidden address or number", channel=None)
        if any(st.get("maxlen") and len(values[st["role"]]) > st["maxlen"] for st in plan if st["act"] == "fill"):
            return _skip(ctx, firm, "message longer than the form allows")

        _fill(page, plan, values, tick=allow is True)
        filled = _shot(ctx, page, firm, "filled")
        if ctx.dry_run:
            ctx.db.execute("UPDATE messages SET status='dry_run', screenshot_path=? WHERE id=?", (filled, mid))
            ctx.db.log_event("form_dry_run", fid, "forms", {"message_id": mid, "url": url})
            return "dry_run"

        if not _pace(ctx, sleep):
            return _skip(ctx, firm, "stopped while pacing (paused or window closed)", channel=None)
        status, detail, submitted = _submit(page, form)
        if submitted:
            ctx.db.kv_set("forms_last_submit_ts", str(time.time()))
        after = _shot(ctx, page, firm, "after")
        ctx.db.execute("UPDATE messages SET status=?, screenshot_path=?, sent_at=?, blocked_reason=? WHERE id=?",
                       (status, after, _utc(ctx) if submitted else None, None if status == "sent" else detail, mid))
        ctx.db.execute("UPDATE firms SET status=CASE WHEN ? THEN 'contacted' ELSE status END, "
                       "channel=CASE WHEN ? THEN channel ELSE 'none' END, updated_at=datetime('now') WHERE id=?",
                       (submitted, submitted, fid))
        ctx.db.log_event("form_sent" if status == "sent" else "form_failed", fid, "forms",
                         {"message_id": mid, "url": url, "detail": detail, "submitted": submitted, "filled_shot": filled})
        return status
    except Exception as e:  # one bad site never stops the run
        log.warning("form for firm %s failed: %s", fid, e)
        ctx.db.log_event("form_error", fid, "forms", {"error": f"{type(e).__name__}: {str(e)[:200]}"})
        return "skipped"
    finally:
        page.context.close()


def rotation_due(ctx, limit: int) -> list:
    """Firms we've sent a form to before whose last touch is forms.rotation_days ago or more (Ray's 2-week rotation).
    Crossed off = status approved / dnc / replied / rejected, or any suppression (checked again by send_gate)."""
    from leadbot.checker.gate import touches
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    cutoff = (ctx.now().date() - timedelta(days=rot)).isoformat()
    rows = ctx.db.all(
        "SELECT * FROM (SELECT f.*, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND m.status='sent'),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS last_touch "
        " FROM firms f WHERE f.status IN ('verified','contacted') AND f.form_url IS NOT NULL AND f.is_corporate=1 "
        "   AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='form_try:'||f.id AND kv.value > ?)) "
        "WHERE last_touch != '' AND last_touch <= ? ORDER BY last_touch, id LIMIT ?", (cutoff, cutoff, limit * 3))
    out = []
    for r in rows:
        past, replied = touches(ctx, r)
        if past and not replied and (ctx.now().date() - past[-1][0]).days >= rot:
            out.append(r)
        if len(out) >= limit:
            break
    return out


def pick_firms(ctx, limit: int) -> list:
    """New firms first (best score), then the 2-week rotation, oldest touch first."""
    today = ctx.now().date().isoformat()
    new = ctx.db.all("SELECT * FROM firms f WHERE status='verified' AND channel='form' "
                     "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='form_try:'||f.id AND kv.value=?) "
                     "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status='sent') "
                     "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain "
                     "                AND h.source!='forms_used:worked_not_sent') "
                     "ORDER BY score IS NULL, score DESC, id LIMIT ?", (today, limit))
    if len(new) >= limit:
        return list(new)
    seen = {r["id"] for r in new}
    return list(new) + [r for r in rotation_due(ctx, limit - len(new)) if r["id"] not in seen]


def submit_due_forms(ctx, max_n: int, *, sleep=time.sleep, browser=None) -> dict:
    """Weekdays inside the send window, within today's forms cap, best-scored verified 'form' firms first."""
    counts: dict = dict.fromkeys(COUNT_KEYS, 0)
    why = _not_now(ctx)
    room = 0 if why else min(max_n, forms_cap_today(ctx) - done_today(ctx))
    if why or room <= 0:
        counts["note"] = why or "forms cap reached for today"
        return counts
    firms = pick_firms(ctx, room * 4 + 10)
    if not firms:
        return counts
    with (B.browser_session() if browser is None else nullcontext(browser)) as br:
        done = 0
        for firm in firms:
            if done >= room:
                break
            why = _not_now(ctx)
            if why:
                counts["note"] = why
                break
            out = _process(ctx, br, firm, sleep)
            counts[out] += 1
            done += out in ("sent", "failed", "dry_run")
    ctx.db.log_event("forms_run", source="forms", data=counts)
    return counts
