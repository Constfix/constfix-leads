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
COUNT_KEYS = ("sent", "failed", "dry_run", "queued_captcha", "queued_tickbox", "skipped", "skipped_captcha",
              "retry_later")
CAPTCHA_REASON = "captcha form (we only use forms without a CAPTCHA)"
# Hard time limits per form (pacing is not counted). Past them the watchdog kills this lane's Chromium, so a hanging
# site can never stall the lane; the browser is relaunched for the next firm.
FORM_BUDGET_S = 75          # load + find the form (up to 4 pages) + gate + write + cookie banner + fill + screenshot
SUBMIT_BUDGET_S = 40        # click, wait for the result (<= 20 s), screenshot
GRACE_S = 15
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
    """Today's forms against the cap: real submissions (sent, or failed after the click) - plus dry-run fills, but
    only while in dry run (so a morning of dry run doesn't eat the live cap after /golive)."""
    day = ctx.now().astimezone(timezone.utc).date().isoformat()
    real = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status IN ('sent','failed','sending') "
                         "AND date(sent_at)=?", (day,), 0)
    if not ctx.dry_run:
        return real
    return real + ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND status='dry_run' "
                                "AND date(created_at)=?", (day,), 0)


def _attempt_key(ctx) -> str:
    """kv prefix marking 'this firm was tried on <date>'. Separate in dry run so a dry-run day never blocks live."""
    return "form_dry:" if ctx.dry_run else "form_try:"


def _jitter(ctx, gap: float) -> float:
    """Up to 40% random extra wait - cut to 5% when the rest of today's cap would not fit in the window otherwise.
    Never below min_seconds_between (locked limit)."""
    try:
        now = ctx.now()
        end = (ctx.limits.get("send_window", default={}) or {}).get("end", "17:30")
        h, m = (int(x) for x in end.split(":"))
        secs_left = (now.replace(hour=h, minute=m, second=0, microsecond=0) - now).total_seconds()
        left = forms_cap_today(ctx) - done_today(ctx)
        if left > 0 and secs_left / left < gap * 1.25:
            return 0.05
    except Exception:
        pass
    return 0.4


def _pace(ctx, sleep) -> bool:
    """Wait until min_seconds_between (+ jitter) has passed since the last real submission.
    Sleeps in short steps so /pause takes effect within a minute. False if paused or the window closed."""
    gap = float(ctx.limits.get("forms", "min_seconds_between", default=150))
    last = float(ctx.db.kv_get("forms_last_submit_ts") or 0)
    wait = last + gap * (1 + random.uniform(0, _jitter(ctx, gap))) - time.time()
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
        page.screenshot(path=str(path), full_page=True, timeout=10_000)
    except Exception:
        page.screenshot(path=str(path), timeout=10_000)
    return str(path)


def _skip(ctx, firm, reason: str, channel: str | None = "none") -> str:
    if channel:
        ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?", (channel, firm["id"]))
    ctx.db.log_event("form_skipped", firm["id"], "forms", {"reason": reason})
    return "skipped"


def _permanent(ctx, firm, reason: str, rotation: bool) -> str:
    """Won't work on a later day either (no form, 'no sales', unfillable, bot blocked...)."""
    ctx.db.kv_set(f"form_retry:{firm['id']}", "0")
    if rotation:     # drop the dead form from the 2-week rotation, but never touch the firm's email channel
        ctx.db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (firm["id"],))
        return _skip(ctx, firm, reason, channel=None)
    return _skip(ctx, firm, reason)


def _transient(ctx, firm, reason: str, rotation: bool) -> str:
    """Timeout / network / 5xx / hung site: one more try on a later day, then treated as permanent."""
    fid = firm["id"]
    if ctx.dry_run:
        _skip(ctx, firm, f"{reason} (would retry another day)", channel=None)
        return "retry_later"
    if ctx.db.kv_get(f"form_retry:{fid}") == "1":
        return _permanent(ctx, firm, f"{reason} (second time)", rotation)
    ctx.db.kv_set(f"form_retry:{fid}", "1")
    _skip(ctx, firm, f"{reason} (will retry another day)", channel=None)
    return "retry_later"


def captcha_to_ray(ctx) -> bool:
    """Ray (15 Dec): 'we only care about form leads with no captcha'. CAPTCHA forms are skipped. The old path
    (queue them for Ray to fill by hand) stays behind a switch that is OFF unless set: kv forms_captcha_to_ray=1
    or settings.captcha_forms_to_ray."""
    return ctx.db.kv_get("forms_captcha_to_ray") == "1" or bool(getattr(ctx.settings, "captcha_forms_to_ray", False))


def _skip_captcha(ctx, firm, notes: dict, signals: list[str], mid: int | None, where: str) -> str:
    """Never try to pass a CAPTCHA. Mark the form so it isn't picked again until it's re-checked a rotation
    (forms.rotation_days) later; the firm's channel is left as it is."""
    notes = {**notes, "captcha": True, "usable": False,
             "captcha_signals": list(dict.fromkeys((notes.get("captcha_signals") or []) + signals))[:8]}
    store_notes(ctx, firm["id"], notes)
    if mid:
        ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                       (CAPTCHA_REASON, mid))
    ctx.db.log_event("form_skipped", firm["id"], "forms",
                     {"reason": CAPTCHA_REASON, "captcha": True, "where": where, "signals": notes["captcha_signals"][:4]})
    return "skipped_captcha"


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


REQUEST_SUBMIT_JS = ("f => { const b = f.querySelector('button[type=submit], input[type=submit], input[type=image], "
                     "button:not([type])'); f.requestSubmit(b || undefined); }")


def _submit(page, form: dict, wait_s: float = 20.0, state: dict | None = None) -> tuple[str, str, bool]:
    """Click submit and confirm. -> (status 'sent'|'failed', detail, submitted?).
    state['clicked'] is set just before the submit, so a crash after it is never retried (no double sends).
    If something (e.g. a cookie banner that only offers 'accept') covers the button, the form is submitted with
    requestSubmit() - its own submit event and validation still run - instead of accepting cookies."""
    fr = page.frames[form["frame"]]
    floc = fr.locator(f'form[data-lbf="{form["index"]}"]')
    if not floc.evaluate("f => f.checkValidity()"):
        return "failed", "browser validation stopped the form", False
    before, before_url, before_invalid = _all_text(page), page.url, _invalid(page)
    btn = floc.locator(SUBMIT_SEL).first
    clickable = False
    if btn.count():
        try:
            btn.click(trial=True, timeout=3000)
            clickable = True
        except Exception:
            clickable = False
    if state is not None:
        state["clicked"] = True
    if clickable:
        btn.click(timeout=10_000)
    else:
        floc.evaluate(REQUEST_SUBMIT_JS)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        page.wait_for_timeout(700)
        B.settle(page, 3000)
        verdict = _judge(page, before, before_url, before_invalid)
        if verdict:
            return verdict, "success message seen" if verdict == "sent" else "error or validation message", True
    return "failed", "no success message seen", True


def _process(ctx, session, browser, firm, sleep, stats: dict | None = None) -> str:
    """One firm, start to finish. Hard time limits (watchdog) around everything except pacing. Never raises."""
    fid = firm["id"]
    t0 = time.monotonic()
    ctx.db.kv_set(f"{_attempt_key(ctx)}{fid}", ctx.now().date().isoformat())     # one attempt per firm per day
    from leadbot.checker.gate import next_form_kind
    kind = next_form_kind(ctx, firm)
    if kind is None:
        return _skip(ctx, firm, "they replied before, or never had a form from us: no cold form", channel=None)
    rotation = kind == "rotation"
    from leadbot.checker import send_gate                      # lazy: Agent 3. Before the page: saves browser time
    ok, reason = send_gate(ctx, fid, "form", kind)
    if not ok:
        return _skip(ctx, firm, f"send_gate: {reason}", channel=None if rotation else "none")
    page, mid, state = None, None, {"clicked": False}
    wd = wd2 = None
    try:
        with B.Watchdog(session, FORM_BUDGET_S + GRACE_S) as wd:
            page = B.new_page(browser)
            notes, form, plan = inspect_page(ctx, firm, page, t0 + FORM_BUDGET_S)
            if wd.fired:
                raise TimeoutError("time limit hit while loading the site")
            if stats is not None:
                stats["forms_found"] += bool(notes.get("has_form"))
            store_notes(ctx, fid, notes)
            if notes.get("transient"):
                return _transient(ctx, firm, notes.get("reason", "site not loading"), rotation)
            skip = _skip_reason(notes)
            if skip:
                return _permanent(ctx, firm, skip, rotation)
            to_ray = captcha_to_ray(ctx)
            if notes["captcha"] and not to_ray:
                return _skip_captcha(ctx, firm, notes, [], None, "inspection")
            allow = ctx.settings.allow_privacy_tickbox
            if notes["tickbox"] and allow is False and not notes["captcha"]:
                return _permanent(ctx, firm, "required tick box (Ray said no)", rotation)
            ray_kind = "captcha_form" if notes["captcha"] else "tickbox_form" if notes["tickbox"] and allow is None else None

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
                if not rotation:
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
                return _permanent(ctx, firm, "message longer than the form allows", rotation)

            consent = B.dismiss_consent(page)          # reject / necessary-only, never accept
            if consent:
                ctx.db.log_event("form_cookie_banner", fid, "forms", {"clicked": consent[:60]})
            _fill(page, plan, values, tick=allow is True)
            late = B.captcha_live(page)                # CAPTCHAs often load late (on focus / after typing)
            if late:
                return _skip_captcha(ctx, firm, notes, late, mid, "after filling")
            filled = _shot(ctx, page, firm, "filled")
            if ctx.dry_run:
                ctx.db.execute("UPDATE messages SET status='dry_run', screenshot_path=? WHERE id=?", (filled, mid))
                ctx.db.log_event("form_dry_run", fid, "forms",
                                 {"message_id": mid, "url": url, "kind": kind, "secs": round(time.monotonic() - t0, 1)})
                return "dry_run"

        t_filled = time.monotonic()
        if not _pace(ctx, sleep):
            ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                           ("stopped while pacing", mid))
            return _skip(ctx, firm, "stopped while pacing (paused or window closed)", channel=None)
        t1 = time.monotonic()
        with B.Watchdog(session, SUBMIT_BUDGET_S + GRACE_S) as wd2:
            late = B.captcha_live(page)                # last look, right before the click
            if late:
                return _skip_captcha(ctx, firm, notes, late, mid, "before submit")
            # written down BEFORE the click: if the bot dies between the click and the result, the next run
            # finds this 'sending' row and counts it as contacted instead of sending the form again
            ctx.db.execute("UPDATE messages SET status='sending', sent_at=? WHERE id=?", (_utc(ctx), mid))
            status, detail, submitted = _submit(page, form, wait_s=min(20.0, SUBMIT_BUDGET_S - 15), state=state)
            if submitted:
                ctx.db.kv_set("forms_last_submit_ts", str(time.time()))
            # record the outcome first: nothing after this point may cause a retry (no double sends)
            ctx.db.execute("UPDATE messages SET status=?, sent_at=?, blocked_reason=? WHERE id=?",
                           (status, _utc(ctx) if submitted else None, None if status == "sent" else detail, mid))
            if submitted:
                ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=?", (fid,))
                ctx.db.kv_set(f"form_retry:{fid}", "0")
            elif not rotation:
                ctx.db.execute("UPDATE firms SET channel='none', updated_at=datetime('now') WHERE id=?", (fid,))
            else:
                ctx.db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (fid,))
            after = None
            try:
                after = _shot(ctx, page, firm, "after")
                ctx.db.execute("UPDATE messages SET screenshot_path=? WHERE id=?", (after, mid))
            except Exception:
                pass
        ctx.db.log_event("form_sent" if status == "sent" else "form_failed", fid, "forms",
                         {"message_id": mid, "url": url, "detail": detail, "submitted": submitted, "filled_shot": filled,
                          "kind": kind, "secs": round((t_filled - t0) + (time.monotonic() - t1), 1)})   # pacing not counted
        return status
    except Exception as e:  # one bad site never stops the run
        fired = bool((wd and wd.fired) or (wd2 and wd2.fired))
        reason = "time limit hit (site hung)" if fired else f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("form for firm %s failed: %s", fid, reason)
        ctx.db.log_event("form_error", fid, "forms", {"error": reason, "after_click": state["clicked"]})
        if state["clicked"]:          # it may have gone: count it, never retry (no double sends)
            if mid:
                ctx.db.execute("UPDATE messages SET status='failed', sent_at=COALESCE(sent_at, ?), blocked_reason=? "
                               "WHERE id=? AND status NOT IN ('sent','failed')", (_utc(ctx), f"result unknown: {reason}", mid))
            ctx.db.kv_set("forms_last_submit_ts", str(time.time()))
            ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=?", (fid,))
            return "failed"
        if mid:     # never clicked: whatever was written down before the click is undone
            ctx.db.execute("UPDATE messages SET status='blocked', sent_at=NULL, blocked_reason=? WHERE id=? "
                           "AND status IN ('drafted','sending')", (f"not sent: {reason}"[:300], mid))
        return _transient(ctx, firm, reason, rotation)
    finally:
        if page is not None:
            B.close_page(page)


def recover_unfinished(ctx, older_than_min: int = 10) -> int:
    """Forms left in 'sending' (the bot stopped between the click and the result): they may have arrived, so they
    count as sent-with-unknown-result (status 'failed', sent_at kept) and the firm as contacted. Never re-sent."""
    rows = ctx.db.all("SELECT id, firm_id FROM messages WHERE channel='form' AND status='sending' "
                      "AND sent_at <= datetime('now', ?)", (f"-{int(older_than_min)} minutes",))
    for r in rows:
        ctx.db.execute("UPDATE messages SET status='failed', blocked_reason=? WHERE id=? AND status='sending'",
                       ("result unknown: the bot stopped right after the click", r["id"]))
        ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                       "AND status IN ('verified','checking','found')", (r["firm_id"],))
        ctx.db.log_event("form_result_unknown", r["firm_id"], "forms", {"message_id": r["id"]})
    return len(rows)


def rotation_due(ctx, limit: int) -> list:
    """Firms we've sent a form to before whose last touch is forms.rotation_days ago or more (Ray's 2-week rotation).
    Crossed off = status approved / dnc / replied / rejected, or any suppression (checked again by send_gate).
    A firm tried in this rotation window is not picked again, except once on a later day after a transient failure."""
    from leadbot.checker.gate import touches
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    today = ctx.now().date()
    cutoff = (today - timedelta(days=rot)).isoformat()
    key = _attempt_key(ctx)
    rows = ctx.db.all(
        "SELECT * FROM (SELECT f.*, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND m.status='sent'),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS last_touch "
        " FROM firms f WHERE f.status IN ('verified','contacted') AND f.form_url IS NOT NULL AND f.is_corporate=1 "
        "   AND NOT EXISTS (SELECT 1 FROM kv t WHERE t.key=?||f.id AND t.value > ? AND NOT (t.value < ? AND "
        "       EXISTS (SELECT 1 FROM kv r WHERE r.key='form_retry:'||f.id AND r.value='1')))) "
        "WHERE last_touch != '' AND last_touch <= ? ORDER BY last_touch, id LIMIT ?",
        (key, cutoff, today.isoformat(), cutoff, limit * 3))
    gap = int(ctx.limits.get("contact_rules", "min_days_between_messages", default=30))
    out = []
    for r in rows:
        past, replied = touches(ctx, r)
        if not past or replied or not any(ch == "form" for _, ch in past):    # rotation = firms we've used forms on
            continue
        days = (today - past[-1][0]).days
        if days >= rot and (past[-1][1] == "form" or days >= gap):           # same rule as send_gate
            out.append(r)
        if len(out) >= limit:
            break
    return out


def pick_firms(ctx, limit: int) -> list:
    """New firms first (best score), then the 2-week rotation, oldest touch first. Nobody twice in one day."""
    today = ctx.now().date().isoformat()
    cutoff = (ctx.now().date() - timedelta(days=int(ctx.limits.get("forms", "rotation_days", default=14)))).isoformat()
    new = ctx.db.all("SELECT * FROM firms f WHERE status='verified' AND channel='form' "
                     "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id AND kv.value=?) "
                     # a CAPTCHA form is looked at again only a rotation later (it may have been removed by then)
                     "AND NOT (COALESCE(json_extract(f.form_notes, '$.captcha'), 0) "
                     "         AND EXISTS (SELECT 1 FROM kv c WHERE c.key=?||f.id AND c.value > ?)) "
                     "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND (m.status='sent' OR "
                     "                (m.channel='form' AND m.status IN ('failed','sending') AND m.sent_at IS NOT NULL))) "
                     "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain "
                     "                AND h.source!='forms_used:worked_not_sent') "
                     "ORDER BY score IS NULL, score DESC, id LIMIT ?",
                     (_attempt_key(ctx), today, _attempt_key(ctx), cutoff, limit))
    if len(new) >= limit:
        return list(new)
    seen = {r["id"] for r in new}
    return list(new) + [r for r in rotation_due(ctx, limit - len(new)) if r["id"] not in seen]


def _alive(browser) -> bool:
    try:
        return bool(browser.is_connected())
    except Exception:
        return False


def submit_due_forms(ctx, max_n: int, *, sleep=time.sleep, browser=None) -> dict:
    """Weekdays inside the send window, within today's forms cap: new firms first, then the 2-week rotation.
    Own Chromium (relaunched after a crash or watchdog kill, and every browser.RECYCLE_EVERY forms) unless
    `browser` is given (tests). Logs a 'forms_run' event with timings so the report can show forms per hour."""
    counts: dict = dict.fromkeys(COUNT_KEYS, 0)
    recover_unfinished(ctx)
    why = _not_now(ctx)
    room = 0 if why else min(max_n, forms_cap_today(ctx) - done_today(ctx))
    if why or room <= 0:
        counts["note"] = why or "forms cap reached for today"
        return counts
    firms = pick_firms(ctx, room * 4 + 10)
    if not firms:
        return counts
    t_run, paced, form_secs = time.monotonic(), [0.0], []
    stats = {"attempted": 0, "forms_found": 0}

    def _sleep(sec: float) -> None:
        paced[0] += sec
        sleep(sec)

    with (B.managed_session() if browser is None else nullcontext(None)) as sess:
        done = 0
        for firm in firms:
            if done >= room:
                break
            why = _not_now(ctx)
            if why:
                counts["note"] = why
                break
            if sess is None and not _alive(browser):
                counts["note"] = "browser is gone"
                break
            try:
                br = sess.get() if sess is not None else browser
            except Exception as e:      # can't start Chromium at all: stop this run, try again next minute
                ctx.db.log_event("forms_browser_error", source="forms", data={"error": f"{type(e).__name__}: {str(e)[:200]}"})
                counts["note"] = f"browser would not start ({type(e).__name__})"
                break
            t, p0 = time.monotonic(), paced[0]
            stats["attempted"] += 1
            out = _process(ctx, sess, br, firm, _sleep, stats)
            form_secs.append(time.monotonic() - t - (paced[0] - p0))
            counts[out] += 1
            done += out in ("sent", "failed", "dry_run")
        launches = sess.launches if sess is not None else 0
    wall = time.monotonic() - t_run
    real = counts["sent"] + counts["failed"] + counts["dry_run"]
    found = stats["forms_found"]
    data = {**counts, "attempted": stats["attempted"], "forms_found": found,
            "skipped_other": stats["attempted"] - real - counts["skipped_captcha"],
            # share of the forms we found that had no CAPTCHA (Ray only wants those)
            "no_captcha_rate": round((found - counts["skipped_captcha"] - counts["queued_captcha"]) / found, 2)
            if found else None,
            "secs": round(wall, 1), "pacing_secs": round(paced[0], 1),
            "avg_form_secs": round(sum(form_secs) / len(form_secs), 1) if form_secs else 0.0,
            "max_form_secs": round(max(form_secs), 1) if form_secs else 0.0,
            "per_hour": round(real * 3600 / wall, 1) if wall > 0 else 0.0, "browser_launches": launches}
    ctx.db.log_event("forms_run", source="forms", data=data)
    return counts
