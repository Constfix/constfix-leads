"""submit_due_forms: send first-touch messages through verified firms' general enquiry forms, honestly and politely.

Never solves, bypasses or outsources a CAPTCHA: CAPTCHA forms go to Ray's queue. Never ticks marketing boxes.
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from contextlib import nullcontext
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from ..facts import OPT_OUT_LINE, SAFE_OPT_OUT, SIGN_OFF, check_form_message
from . import wording as W
from . import browser as B
from . import captcha as CAP
from . import fieldfmt as F
from . import answers as A
from . import proof as P
from . import unblock as U
from . import load_guard as LG
from . import clicks as _CLICKS
from .caps import forms_cap_today
from .inspect import classify, consents_on, inspect_page, marketing_required_on, pick_form, store_notes, tick_allow

log = logging.getLogger("leadbot.forms")
SUBJECT = "Repairs and maintenance contractor"
# IMP2c (16 Dec): the form's Subject box gets the message's own subject (messages.subject, set by the writer: Ray's
# default unless his subject A/B is switched on), so the record and the box always say the same thing.
USES_MESSAGE_SUBJECT = True
COUNT_KEYS = ("sent", "sent_unconfirmed", "failed", "dry_run", "queued_captcha", "queued_tickbox", "skipped",
              "skipped_captcha", "retry_later")
CAPTCHA_REASON = "captcha form (we only use forms without a CAPTCHA)"
# Hard time limits per form (pacing is not counted). Past them the watchdog kills this lane's Chromium, so a hanging
# site can never stall the lane; the browser is relaunched for the next firm.
FORM_BUDGET_S = 75          # load + find the form (up to 4 pages) + gate + write + cookie banner + fill + screenshot
SUBMIT_BUDGET_S = 70        # click, wait for the result (<= 20 s, +10 s before 'unconfirmed', + up to 20 s while
                            # their server is still answering), screenshots
GRACE_S = 15
STALE_AFTER_S = 110         # fill-to-click stays under ~2 minutes (expired nonces): an older page is never sent
PENDING_WAIT_S = 20.0       # extra wait while the Send button is greyed / a spinner shows / our POST has no answer yet
QUIET_GIVE_UP_S = 8.0       # ... but at most this long while nothing at all has left the browser
RESUBMIT_WAIT_S = 8.0       # after pressing the form's own submit once more (nothing had left the browser)
SUCCESS = re.compile(r"thank\s*(?:you|s)\b|\breceived\b|has\s+been\s+sent|was\s+sent|message\s+sent|successfully|"
                     r"\bsuccess\b|be\s+in\s+touch|get\s+back\s+to\s+you|\bsubmitted\b", re.I)
ERROR = re.compile(r"\berror\b|\binvalid\b|is\s+required|required\s+field|please\s+(?:fill|complete|enter|check|correct)|"
                   r"failed\s+to\s+send|could\s+not\s+be\s+sent|couldn't\s+be\s+sent|was\s+a\s+problem|try\s+again", re.I)
# a redirect to a thank-you page: /thank-you, /thanks, ?sent=1, ?success=true, /confirmation... (whole words only, so
# '/consent' or '/representatives' never count)
THANKS_URL = re.compile(r"(?:^|[/?&#._=-])(?:thank(?:s|[-_]?you)?|success(?:ful(?:ly)?)?|sent|submitted|"
                        r"confirm(?:ation|ed)?|received|complete[d]?|done)(?:$|[/?&#._=-])", re.I)
UNCONFIRMED = "sent_unconfirmed"     # messages.blocked_reason prefix on a 'sent' row: the grey zone (see _submit)
INVALID_JS = ("() => document.querySelectorAll('[aria-invalid=\"true\"], .wpcf7-not-valid, .gfield_error, "
              ".wpforms-error, .has-error, .is-invalid').length")
SUBMIT_SEL = "button[type=submit], input[type=submit], input[type=image], button:not([type])"


def _utc(ctx) -> str:
    return ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def forms_window(ctx) -> dict:
    """forms.window (Ray 15 Dec: 500 a day, 07:00-22:00 every day) if set, else the email send_window."""
    return ctx.limits.get("forms", "window", default=None) or ctx.limits.get("send_window", default={}) or {}


def _not_now(ctx) -> str | None:
    if ctx.paused:
        return "paused"
    if ctx.forms_paused:
        return "forms paused (needs /resume_forms)"
    now, win = ctx.now(), forms_window(ctx)
    if now.weekday() not in tuple(win.get("days", (0, 1, 2, 3, 4))):
        return "not a forms day"
    from leadbot.finder.tenders import bank_holidays          # offices are shut: no forms on bank holidays
    if win.get("skip_bank_holidays", True) and now.date() in bank_holidays(ctx, refresh=False):
        return "bank holiday"
    if not (win.get("start", "08:00") <= now.strftime("%H:%M") < win.get("end", "17:30")):
        return "outside send window"
    return None


# Ray (16 Dec 02:41): the 500 a day counts only forms the SITE ACCEPTED (forms.cap_counts: accepted, the default).
# Accepted = a 'sent' row with evidence (their server, a redirect, a thank-you, an email back): not 'no clear answer',
# not failed, not Ray's CAPTCHA queue ('assist') or send-by-hand list. forms.max_attempts_per_day (900) is the hard
# ceiling on clicks, so failures can never spin the lane. cap_counts: attempts = the old count (every click).
# LEAD3 16 Dec: clicks are counted by messages.clicked_at (forms/clicks.py) - a failed form has no sent_at, so the
# ceiling used to miss every failed click.
_OWN = _CLICKS.OWN
_ATTEMPT = _CLICKS.CLICK
# CONV1 16 Dec: a proven level (email / server / page) counts whatever the old reason says - a 'not sure' form their
# system later answered by email (replies.confirm_form_by_email -> 'email') keeps its 'sent_unconfirmed: ...' reason
_ACCEPTED = (f"channel='form' AND {_OWN} AND (status='sending' OR (status='sent' AND "
             f"(COALESCE(proof_level,'') IN ('email','server','page') OR (COALESCE(proof_level,'') NOT IN "
             f"('unconfirmed','failed') AND COALESCE(blocked_reason,'') NOT LIKE '{UNCONFIRMED}%'))))")
# 'sending' counts: it may be accepted


def cap_counts(ctx) -> str:
    try:
        v = str(ctx.limits.get("forms", "cap_counts", default="accepted") or "accepted").lower()
    except Exception:
        v = "accepted"
    return "attempts" if v.startswith("attempt") else "accepted"


def max_attempts_per_day(ctx) -> int:
    try:
        return max(1, int(ctx.limits.get("forms", "max_attempts_per_day", default=900) or 900))
    except (TypeError, ValueError):
        return 900


def _day_bounds(ctx) -> tuple[str, str]:
    day = ctx.now().astimezone(timezone.utc).date()
    return f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"   # index-friendly


def attempts_today(ctx) -> int:
    """Today's real Send clicks (sent, failed after the click, sending) - plus dry-run fills while in dry run."""
    lo, hi = _day_bounds(ctx)
    real = ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE {_CLICKS.WHERE}", (lo, hi, lo, hi), 0)
    if not ctx.dry_run:
        return real
    return real + ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE channel='form' AND status='dry_run' "
                                f"AND created_at >= ? AND created_at < ? AND {_OWN}", (lo, hi), 0)


def accepted_today(ctx) -> int:
    """Today's forms the site accepted (+ any mid-send), the count Ray's 500 is measured against. In dry run, fills."""
    lo, hi = _day_bounds(ctx)
    real = ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE {_ACCEPTED} AND sent_at >= ? AND sent_at < ?", (lo, hi), 0)
    if not ctx.dry_run:
        return real
    return real + ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE channel='form' AND status='dry_run' "
                                f"AND created_at >= ? AND created_at < ? AND {_OWN}", (lo, hi), 0)


def done_today(ctx) -> int:
    """Today's forms against the cap: accepted forms (forms.cap_counts accepted, the default) or every click
    (cap_counts attempts). Dry-run fills count only while in dry run (a morning of dry run never eats the live cap)."""
    return accepted_today(ctx) if cap_counts(ctx) == "accepted" else attempts_today(ctx)


def room_today(ctx) -> int:
    """How many more clicks today: under the cap (by cap_counts) AND under the attempts ceiling."""
    return max(0, min(forms_cap_today(ctx) - done_today(ctx), max_attempts_per_day(ctx) - attempts_today(ctx)))


def _attempt_key(ctx) -> str:
    """kv prefix marking 'this firm was tried on <date>'. Separate in dry run so a dry-run day never blocks live."""
    return "form_dry:" if ctx.dry_run else "form_try:"


def _jitter(ctx, gap: float) -> float:
    """Up to 40% random extra wait - cut to 5% when the rest of today's cap would not fit in the window otherwise.
    Never below min_seconds_between (locked limit)."""
    try:
        now = ctx.now()
        end = forms_window(ctx).get("end", "17:30")
        h, m = (int(x) for x in end.split(":"))            # "24:00" (24/7 forms) = midnight tonight
        day_end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=h, minutes=m)
        secs_left = (day_end - now).total_seconds()
        left = room_today(ctx)
        if left > 0 and secs_left / left < gap * 1.25:
            return 0.05
    except Exception:
        pass
    return 0.4


MAX_WORKERS = 8            # SPEED1 (16 Dec): forms browsers side by side at most (was 4); Ray's Settings 1-8


def forms_workers(ctx) -> int:
    """How many forms workers (browsers) run side by side: forms.workers in config/limits.yaml, or Ray's Settings
    'Forms side by side' (1-MAX_WORKERS, default 1). Read on every run, so a change applies within a minute."""
    try:
        return max(1, min(MAX_WORKERS, int(ctx.limits.get("forms", "workers", default=1) or 1)))
    except (TypeError, ValueError):
        return 1


# SPEED1: the websites the forms workers are on right now (host -> worker), so no two workers are ever on the same
# website at the same time - more workers never means a site is asked more often. In-process (all workers are
# threads of the one bot process).
_ON_SITE: dict[str, int] = {}
_ON_SITE_LOCK = threading.Lock()


def site_of(firm) -> str:
    """The firm's website host (no 'www.'): its domain, else the host of its form / website address."""
    keys = firm.keys() if hasattr(firm, "keys") else ()
    for k in ("domain", "form_url", "website"):
        v = (firm[k] if k in keys else None) or ""
        host = (urlparse(v).netloc if "//" in v else v).lower().split("@")[-1].split(":")[0].strip()
        if host:
            return host[4:] if host.startswith("www.") else host
    return ""


def take_site(firm, worker: int) -> bool:
    """True (and the site is this worker's until free_site) unless another worker is on the same website now."""
    host = site_of(firm)
    if not host:
        return True
    with _ON_SITE_LOCK:
        if _ON_SITE.get(host, worker) != worker:
            return False
        _ON_SITE[host] = worker
        return True


def free_site(firm, worker: int) -> None:
    host = site_of(firm)
    with _ON_SITE_LOCK:
        if host and _ON_SITE.get(host) == worker:
            del _ON_SITE[host]


def pace_key(worker: int = 0) -> str:
    """Each worker keeps its own min_seconds_between gap since ITS last submission (worker 0: the original key)."""
    return "forms_last_submit_ts" if not worker else f"forms_last_submit_ts:w{int(worker)}"


def claim_firm(ctx, fid: int) -> bool:
    """Atomically mark 'this firm is tried today' (the per-day attempt key). True for exactly one worker per firm per
    day: a second worker - or a second run - that reaches the same firm gets False and must leave it alone.
    Also False while a CAPTCHA helper (Edge extension / phone session) holds a live claim on the firm; the Edge API
    takes this same key for every new job, so the two lanes never work the same firm on the same day."""
    try:
        from leadbot.assist import core as _assist
        held = _assist.claim_of(ctx, fid)
        if held and held[0] > time.time():
            return False
    except Exception:
        pass
    cur = ctx.db.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value "
                         "WHERE kv.value IS NOT excluded.value",
                         (f"{_attempt_key(ctx)}{fid}", ctx.now().date().isoformat()))
    return cur.rowcount > 0


def _reserve_send(ctx, mid: int) -> bool:
    """Right before the click: 'sending' + sent_at in ONE statement that only succeeds while today's count (accepted
    or attempts, forms.cap_counts) is under today's cap AND today's clicks are under forms.max_attempts_per_day. With
    several workers this is what keeps the daily cap exact; SQLite runs writes one at a time."""
    lo, hi = _day_bounds(ctx)
    if cap_counts(ctx) == "accepted":
        counted, cargs = f"{_ACCEPTED} AND sent_at >= ? AND sent_at < ?", (lo, hi)
    else:                                       # cap_counts attempts: every click, as the ceiling counts them
        counted, cargs = _CLICKS.WHERE, (lo, hi, lo, hi)
    now = _utc(ctx)
    cur = ctx.db.execute(
        f"UPDATE messages SET status='sending', sent_at=?, {_CLICKS.COL}=? WHERE id=? AND "
        f"(SELECT COUNT(*) FROM messages WHERE {counted}) < ? AND "
        f"(SELECT COUNT(*) FROM messages WHERE {_CLICKS.WHERE}) < ?",
        (now, now, mid, *cargs, forms_cap_today(ctx), lo, hi, lo, hi, max_attempts_per_day(ctx)))
    return cur.rowcount > 0


def pace_gap(ctx) -> float:
    """forms.min_seconds_between: seconds one worker leaves between its own forms (0 = none, SPEED1 16 Dec: each
    worker goes straight to its next firm, always a different website)."""
    try:
        return max(0.0, float(ctx.limits.get("forms", "min_seconds_between", default=150)))
    except (TypeError, ValueError):
        return 150.0


def _pace_target(ctx, worker: int = 0) -> float:
    """time.time() this worker may press Send again: its last submission + min_seconds_between (+ jitter), drawn
    ONCE per firm (SPEED1: the second look after filling drew a fresh jitter and could wait again). 0 = no wait."""
    gap = pace_gap(ctx)
    if gap <= 0:
        return 0.0
    last = float(ctx.db.kv_get(pace_key(worker)) or 0)
    return last + gap * (1 + random.uniform(0, _jitter(ctx, gap)))


def _pace(ctx, sleep, worker: int = 0, until: float | None = None) -> bool:
    """Wait until min_seconds_between (+ jitter) has passed since this worker's last real submission (or until
    `until`, a _pace_target already drawn for this firm). Sleeps in short steps so /pause takes effect within a
    minute. False if paused or the window closed."""
    wait = (_pace_target(ctx, worker) if until is None else until) - time.time()
    while wait > 0:
        step = min(wait, 10.0)
        sleep(step)
        wait -= step
        if _not_now(ctx):
            return False
    return _not_now(ctx) is None


def _steps(t_claim: float, t0: float, t_loaded: float, t_filled: float, t1: float | None = None,
           t_click: float | None = None, t_result: float | None = None, t_end: float | None = None) -> dict:
    """SPEED1 (16 Dec): where one firm's time went, in seconds (time.monotonic() marks from _process), for the form
    events: pace = waiting before the page (min_seconds_between), load = opening the site and finding the form,
    fill = writing + filling (+ the filled picture), wait = pacing again + the site's own hidden check fields,
    prep = Send checks before the first press, confirm = first press -> verdict (retries included), after = proof
    outline + pictures; total = claim -> outcome. A dry run has pace/load/fill only."""
    def r(a, b):
        return round(max(0.0, b - a), 1)
    out = {"pace": r(t_claim, t0), "load": r(t0, t_loaded), "fill": r(t_loaded, t_filled)}
    if t1 is None or t_result is None or t_end is None:
        out["total"] = r(t_claim, t_filled)
        return out
    click = t_click if t_click is not None else t_result
    out.update(wait=r(t_filled, t1), prep=r(t1, click), confirm=r(click, t_result), after=r(t_result, t_end),
               total=r(t_claim, t_end))
    return out


def _dwell_target(ctx) -> float:
    """Seconds the form page should have been open before we press Send (agent 4, 15 Dec, auto-ack study):
    forms.min_dwell_seconds (default 20) plus 0-dwell_jitter (default 75%) random extra - about 20-35 s, the time a
    person takes. Time-trap anti-spam (Akismet's ak_js stamp, WP Armour, CleanTalk, Antispam Bee) quietly bins forms
    sent within seconds of the page loading. 0 turns it off."""
    base = float(ctx.limits.get("forms", "min_dwell_seconds", default=20) or 0)
    if base <= 0:
        return 0.0
    jit = max(0.0, float(ctx.limits.get("forms", "dwell_jitter", default=0.75) or 0))
    return base * (1 + random.uniform(0, jit))


def _dwell(ctx, sleep, opened_at: float, target: float) -> bool:
    """Wait until the form page has been open `target` seconds (opened_at: time.monotonic() when it was loaded).
    Runs after pacing, so the two waits overlap and only the longer one counts. Short steps so /pause works.
    False if paused or the window closed meanwhile."""
    wait = target - (time.monotonic() - opened_at)
    while wait > 0:
        step = min(wait, 10.0)
        sleep(step)
        wait -= step
        if _not_now(ctx):
            return False
    return True


def _token_check(ctx, page, form: dict) -> tuple[list[str], list[str]]:
    """The site's own hidden check fields in our form (browser.hidden_tokens): wait up to
    forms.hidden_token_wait_seconds (default 8) for its own code to fill them. -> (names seen, names still empty).
    Never fills them for the site."""
    if str(ctx.limits.get("forms", "empty_token_action", default="retry")).lower() == "off":
        return [], []
    toks = B.hidden_tokens(page, form)
    deadline = time.monotonic() + float(ctx.limits.get("forms", "hidden_token_wait_seconds", default=8) or 0)
    while any(t["empty"] for t in toks) and time.monotonic() < deadline:
        page.wait_for_timeout(1000)                # the page keeps running its scripts while we wait
        toks = B.hidden_tokens(page, form)
    return [t["name"] for t in toks], [t["name"] for t in toks if t["empty"]]


def _shots_dir(ctx) -> Path:
    return Path(ctx.settings.screenshots_dir) / "forms" / ctx.now().date().isoformat()


def _shot(ctx, page, firm, stage: str, form: dict | None = None, confirm_frame: int | None = None) -> str:
    """Proof picture: a phone-sized crop centred on the thank-you (outlined) or the form, cookie banners hidden, plus
    the full page next to it (P.full_path_of). -> the crop's path (the full page if the crop failed)."""
    crop, full = P.proof_shots(page, _shots_dir(ctx), firm, stage, form, confirm_frame=confirm_frame)
    if stage == "filled":
        P.unhide(page)                         # the click happens on the page as the site drew it
    if crop is None:
        raise RuntimeError("screenshot failed")
    return crop


# ---------------------------------------------------------------- fitting our words into small boxes
_SENT = re.compile(r"(?<=[.?!])\s+(?=[A-Z'\"(])")


def _box_len(text: str) -> int:
    return len(text) + text.count("\n")          # forms may count a line break as two characters (CRLF)


ADMISSION = re.compile(r"\b(?:wrote|written|got\s+in\s+touch|contacted\s+you|reached\s+out|sent\s+(?:you\s+)?(?:a|an|this|"
                       r"our|my)\s+(?:short\s+)?(?:note|message|enquiry))\b.*\b(?:before|earlier|ago|previously|last)\b|"
                       r"\bagain\b", re.I)


def _rank(sentence: str) -> int:
    """What to keep longest when a box is small: the ask, then who we are and - in a rotation message - that we
    wrote before (never pass a repeat off as a first message), then the personal line."""
    if sentence.rstrip().endswith("?"):
        return 3
    if "ConstFix" in sentence or ADMISSION.search(sentence):
        return 2
    if re.match(r"I (?:saw|noticed|got in touch|wrote)", sentence):
        return 1
    return 0


def fit_message(body: str, maxlen: int | None) -> str | None:
    """Our message, shortened to fit a box of `maxlen` characters: whole sentences only (never cut mid-sentence),
    least important first; the greeting, the ask, the opt-out line and our name always stay. None if even the
    shortest honest version doesn't fit."""
    if not maxlen or _box_len(body) <= maxlen:
        return body
    blocks = body.split("\n\n")
    opt = next((x for x in (OPT_OUT_LINE, SAFE_OPT_OUT) if x in blocks), None)
    if opt is None:
        return None
    k = blocks.index(opt)
    greeting, middle, tail = blocks[0], blocks[1:k], blocks[k + 1:]
    sign = "\n\n".join(tail)
    short_sign = sign.replace(f"{SIGN_OFF}\n", "") if sign.startswith(SIGN_OFF) else sign
    paras = [[x.strip() for x in _SENT.split(p) if x.strip()] for p in middle]
    order = sorted(((_rank(x), -i, -j) for i, para in enumerate(paras) for j, x in enumerate(para)))
    versions, keep = [], {(i, j) for i, para in enumerate(paras) for j in range(len(para))}
    versions.append([list(p) for p in paras])
    for rank, mi, mj in order:
        if rank >= 2:                                 # the ask and the 'who we are' sentence always stay
            break
        keep.discard((-mi, -mj))
        versions.append([[x for j, x in enumerate(para) if (i, j) in keep] for i, para in enumerate(paras)])
    shorter_intro = [[re.sub(r",?\s+already working for [^.?!]+([.?!])", r"\1", x) for x in para] for para in versions[-1]]
    versions.append(shorter_intro)
    sigs = [sign, short_sign]
    if "\n" in short_sign and "ConstFix Ltd" in short_sign:      # Ray's multi-line form signature (16 Dec): in a small
        compact = "Ray, ConstFix Ltd · 020 3290 8568 · constfix.co.uk"   # box the contact lines shrink before any
        sigs += [f"{SIGN_OFF}\n{compact}", compact, f"{SIGN_OFF}\nRay, ConstFix Ltd", "Ray, ConstFix Ltd"]  # sentence goes
    for v in versions:
        mid = [" ".join(para) for para in v if para]
        for sig in sigs:
            for joiner in ("\n\n", "\n"):
                text = joiner.join([greeting, *mid, opt, sig])
                if _box_len(text) <= maxlen and check_form_message(text).ok:
                    return text
    return None


def _fit_fields(values: dict, plan: list[dict]) -> tuple[dict | None, str]:
    """Make every value fit its box's maxlength (shorter honest alternatives), or say which box is too small."""
    alts = {"subject": list(dict.fromkeys([values.get("subject") or SUBJECT, SUBJECT, "Contractor enquiry", "Enquiry"])),
            "phone": [values["phone"], values["phone_digits"]],
            "company": [values["company"], "ConstFix"],
            "website": [values["website"], "constfix.co.uk"]}
    limits: dict[str, int] = {}
    for st in plan:
        if st["act"] != "fill" or not st.get("maxlen"):
            continue
        if st.get("value") is not None:              # a fixed answer for this box (phone format, 'United Kingdom'...)
            if len(st["value"]) > int(st["maxlen"]):
                return None, f"the {st['role'].replace('_', ' ')} box is too small (max {st['maxlen']} characters)"
            continue
        limits[st["role"]] = min(limits.get(st["role"], 10**6), int(st["maxlen"]))
    out = dict(values)
    for role, limit in limits.items():
        if role == "message":
            fitted = fit_message(values["message"], limit)
            if fitted is None:
                return None, f"message box too small (max {limit} characters)"
            out["message"] = fitted
            continue
        options = [v for v in alts.get(role, [values[role]]) if v]
        fit = next((v for v in options if len(v) <= limit), None)
        if fit is None:
            return None, f"the {role.replace('_', ' ')} box is too small (max {limit} characters)"
        out[role] = fit
    return out, ""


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


def _failed_submit(ctx, firm, detail: str, rotation: bool) -> None:
    """The form didn't go (error shown, validation, nothing happened). The firm stays a form lead - same status,
    same channel - and gets one more try another day. Only a second failure gives up, with a clear reason."""
    fid = firm["id"]
    if ctx.db.kv_get(f"form_retry:{fid}") == "1":
        ctx.db.kv_set(f"form_retry:{fid}", "0")
        reason = f"gave up: form failed twice ({detail})"
        if rotation:      # out of the form rotation; its email channel is never touched
            ctx.db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (fid,))
            _skip(ctx, firm, reason, channel=None)
        else:
            _skip(ctx, firm, reason, channel="none")
        ctx.db.log_event("form_given_up", fid, "forms", {"reason": reason})
        return
    ctx.db.kv_set(f"form_retry:{fid}", "1")
    from . import retry_gate as RG
    if RG.on_failure(ctx, fid, detail):
        # CONV1: a failure that repeats on the same page with the same code ('form unchanged', a list left
        # unanswered, Send greyed out ...): no retry until a release fixes that class (retry_gate.unpark)
        return
    ctx.db.log_event("form_retry_later", fid, "forms", {"reason": f"form failed: {detail}"})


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
    (forms.rotation_days) later. A verified (never contacted) form lead moves to email if it has a sendable address,
    else to 'none'; a contacted firm's channel is left as it is."""
    notes = {**notes, "captcha": True, "usable": False,
             "captcha_signals": list(dict.fromkeys((notes.get("captcha_signals") or []) + signals))[:8]}
    store_notes(ctx, firm["id"], notes)
    from ..checker.recheck import channel_after_captcha
    channel_after_captcha(ctx, firm["id"])      # a verified form lead moves to Ray's CAPTCHA queue (channel assist)
    if mid:
        ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                       (CAPTCHA_REASON, mid))
    ctx.db.log_event("form_skipped", firm["id"], "forms",
                     {"reason": CAPTCHA_REASON, "captcha": True, "where": where, "signals": notes["captcha_signals"][:4]})
    return "skipped_captcha"


def _auto_answered(plan: list[dict], state: dict | None = None) -> list[dict]:
    """Required questions answered from our own data (Ray 15 Dec): box label -> what kind of answer (short; never
    the long values). Includes boxes answered after the site asked for them (state['auto'], unblock.fill_empty)."""
    out = [{"label": (st.get("label") or "")[:60 if st.get("act") in ("tick", "consent", "choice_tick") else 40],
            "as": A.describe(st["auto"])} for st in plan if st.get("auto")]
    return (out + list((state or {}).get("auto") or []))[:10]


def _captcha_on(page, form) -> bool:
    try:
        return bool(CAP.live_signals(page, form))
    except Exception:
        return False


def _captcha_refused(ctx, firm, notes: dict, detail: str) -> None:
    """We pressed Send and the form's own CAPTCHA (often an invisible reCAPTCHA v3) refused it - 'reCAPTCHA
    verification failed', a CF7 'spam' verdict on a CAPTCHA page, or nothing at all on a CAPTCHA form. Nothing went.
    The form is marked as a CAPTCHA form, so a verified lead moves to Ray's CAPTCHA queue (channel 'assist')."""
    notes = {**(notes or {}), "captcha": True, "usable": False, "captcha_refused": detail[:120],
             "captcha_signals": list(dict.fromkeys(list((notes or {}).get("captcha_signals") or [])
                                                   + ["refused after submit"]))[:8]}
    store_notes(ctx, firm["id"], notes)
    from ..checker.recheck import channel_after_captcha
    new = channel_after_captcha(ctx, firm["id"])
    ctx.db.kv_set(f"form_retry:{firm['id']}", "0")
    ctx.db.log_event("form_captcha_refused", firm["id"], "forms", {"detail": detail[:160], "channel": new})


def _evidence(page, form: dict, st: dict, before: dict | None = None) -> None:
    """CONV1 (lead 16 Dec: our-side failures must explain themselves): evidence only, decides nothing. Which boxes
    their form flags right now - label, type, their message, our answer (fieldfmt.flagged / ours_of: a value we didn't
    put there is never shown) - and, from the press's own network log, the hosts the requests after the click went to
    and how each ended (never a path or a body). Kept in st['evidence'] / st['flagged'] / st['net_after_send'] for the
    attempt's form_failed event."""
    try:
        info = st.get("field_info") or {}
        names = [str(f.get("name")) for f in info.values() if f.get("name")]
        r = F.flagged(page, form, names)
        items = r.get("items") or []
        answered = {str(x) for x in st.get("answered") or []}
        answered_names = {str((info.get(i) or {}).get("name") or "") for i in answered} - {""}
        ours = [F.ours_of(it, st.get("initial") or [], answered, answered_names) for it in items]
        st["flagged"] = [{"label": it.get("label"), "type": it.get("type"), "ours": o, "said": it.get("words") or "",
                          "how": "/".join(it.get("why") or []), "required": bool(it.get("req"))}
                         for it, o in zip(items, ours)]
        st["evidence"] = F.evidence_line(items, ours) + (" (their page drew the form again)" if items and r.get("refound") else "")
    except Exception:                                          # noqa: BLE001 - evidence never stops an attempt
        log.debug("evidence", exc_info=True)
    nl = (before or {}).get("net")
    if nl is not None and hasattr(nl, "tail"):
        try:
            st["net_after_send"] = nl.tail()
        except Exception:                                      # noqa: BLE001
            pass


def net_words(tail: list[dict] | None) -> str:
    """'hcaptcha.com: 3 (GET, POST; script, xhr; 200, pending) · abelsresidential.com: 1 (GET; fetch; failed: ...)'"""
    return " · ".join(f"{h['host']}: {h['n']} ({', '.join(h['methods'])}; {', '.join(x for x in h['kinds'] if x)}; "
                      f"{', '.join(h['ended'])})" for h in (tail or [])) or "no request left the browser"


CAPTCHA_ON_SEND = "captcha_on_send:"     # kv per firm (kept): a CAPTCHA ran when we pressed Send (review A3)


def _captcha_ran_on_send(ctx, firm, notes: dict, ran: str, refused: bool) -> None:
    """Review A3: their CAPTCHA ran when we pressed Send. Kept for good (kv captcha_on_send:<id>): a later look that
    again finds only 'reCAPTCHA script loaded, nothing uses it' still treats the form as a CAPTCHA form (_process).
    Probably sent: the form is marked a human-check form (prefilter.mark: the send gate refuses another lane form for
    60 days, the one CAPTCHA-form route, no rotation); refused: _captcha_refused does the same for a form that failed."""
    ctx.db.kv_set(f"{CAPTCHA_ON_SEND}{firm['id']}", json.dumps({"at": _utc(ctx), "what": ran[:160]}))
    ctx.db.log_event("form_captcha_on_send", firm["id"], "forms", {"what": ran[:160], "refused": refused})
    if refused:
        return
    notes = {**(notes or {}), "captcha": True, "usable": False, "captcha_on_send": ran[:120],
             "captcha_signals": list(dict.fromkeys(list((notes or {}).get("captcha_signals") or [])
                                                   + ["ran on Send"]))[:8]}
    store_notes(ctx, firm["id"], notes)
    from . import prefilter as _pf
    fresh = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm["id"],))
    if fresh is not None:
        _pf.mark(ctx, fresh, "human_check", f"CAPTCHA ran on Send ({ran})"[:160])
    ctx.db.kv_set(f"form_retry:{firm['id']}", "0")


def _captcha_before(ctx, fid: int, notes: dict) -> bool:
    """Review A3: a form whose CAPTCHA ran on Send before is a CAPTCHA form while the page still loads that CAPTCHA
    ('reCAPTCHA script loaded, but nothing on this page uses it' is what the look before Send can't tell apart)."""
    if notes.get("captcha") or not ctx.db.kv_get(f"{CAPTCHA_ON_SEND}{fid}"):
        return False
    seen = " ".join(str(x) for x in (notes.get("captcha_elsewhere") or []) + (notes.get("captcha_signals") or []))
    return bool(re.search(r"recaptcha|hcaptcha|turnstile", seen, re.I))


TICK_REASON = {None: "needs privacy tick (Ray to decide)", False: "required tick box (Ray said no)"}


def _note_blockers(ctx, fid: int, cats: list[str], stats: dict | None) -> None:
    """Which kinds of field stop us filling forms (Ray wants to see what blocks volume)."""
    cats = [c for c in dict.fromkeys(cats) if c]
    if not cats:
        return
    ctx.db.log_event("form_field_blockers", fid, "forms", {"fields": cats})
    if stats is not None:
        for c in cats:
            stats["blocked_by"][c] = stats["blocked_by"].get(c, 0) + 1


QUIET_SKIPS = ("no_message_box", "no_honest_answer")   # Ray 16 Dec 04:30: ignored, not a failure, not red on the card
# APP1: no_honest_answer = their form insists on ticks no honest sender would make (unblock.no_honest_ticks)


def _note_skipped(ctx, fid: int, cat: str, stats: dict | None) -> None:
    """A form left alone on purpose (no box for our message): an event, and the run's 'skipped_by' count."""
    ctx.db.log_event("form_skipped_quietly", fid, "forms", {"why": cat})
    if stats is not None:
        sk = stats.setdefault("skipped_by", {})
        sk[cat] = sk.get(cat, 0) + 1


def _widgets(page, form: dict, state: dict, plan: list[dict]) -> None:
    """Styled drop-down lists of our form (widgets.py, Ray 16 Dec 04:33). Never stops the form on its own."""
    try:
        from . import widgets as WG
        WG.answer_custom(page, form, state, plan)
    except Exception:
        log.exception("styled list answers failed")


def forms_blockers(ctx, days: int = 7, top: int = 8) -> list[tuple[str, int]]:
    """What stopped us filling forms, most common first: [(field type, forms), ...]. days=1 means today (since UK
    midnight), days=7 today and the 6 days before. From the per-run 'blocked_by' totals the forms job logs; older
    data without them falls back to the per-skip form_field_blockers events (never both, so nothing counts twice)."""
    from ..context import UK
    start = (ctx.now().astimezone(UK) - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0,
                                                                                microsecond=0)
    since = start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    totals: dict[str, int] = {}
    runs = ctx.db.all("SELECT data FROM events WHERE type='forms_run' AND ts >= ?", (since,))
    for r in runs:
        try:
            for k, v in (json.loads(r["data"] or "{}").get("blocked_by") or {}).items():
                totals[str(k)] = totals.get(str(k), 0) + int(v or 0)
        except (ValueError, AttributeError, TypeError):
            continue
    if not totals:
        for r in ctx.db.all("SELECT data FROM events WHERE type='form_field_blockers' AND ts >= ?", (since,)):
            try:
                cats = json.loads(r["data"] or "{}").get("fields") or []
            except ValueError:
                continue
            for c in set(cats):
                totals[c] = totals.get(c, 0) + 1
    return sorted(((k, v) for k, v in totals.items() if v > 0), key=lambda kv: (-kv[1], kv[0]))[:top]


def _page_blockers(notes: dict) -> list[str]:
    if notes.get("blocked"):
        return ["bot_blocked"]
    if not notes.get("has_form"):
        return ["no_message_box"] if notes.get("no_message_form") else ["no_form"]
    cats = [k2 for k, k2 in (("no_solicitation", "no_solicitation"), ("resident_repair_form", "residents_form"),
                             ("careers", "careers_form")) if notes.get(k)]
    return cats + list(notes.get("blockers") or [])


def _skip_tick(ctx, firm, notes: dict, allow, stats: dict | None, mid: int | None = None) -> str:
    """A required privacy tick box. Ray decides (settings.allow_privacy_tickbox): until he says yes the form is
    skipped but the firm stays a form lead (picked again once ticking is allowed)."""
    reason = TICK_REASON.get(allow, TICK_REASON[None])
    if mid:
        ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                       (reason, mid))
    _note_blockers(ctx, firm["id"], ["privacy_tick"], stats)
    return _skip(ctx, firm, f"{reason}: '{(notes.get('tickbox_label') or '')[:60]}'", channel=None)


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


# a tick box styled off-screen ('Element is outside of the viewport', live 15 Dec): its label, then the box's own
# click() - the same thing a person's tap on the label does (the site's change handlers run)
CLICK_BOX_JS = ("e => { if (!e.checked) { const l = (e.labels && e.labels[0]) || e.closest('label');"
                " if (l) l.click(); if (!e.checked) e.click(); } return e.checked; }")
# ENH-B2 17 Dec (live firm 748 easthomesestates.co.uk, twice: 'tick box could not be ticked' on an OPTIONAL 'I have
# read and agree to the ... Privacy Policy' box -> the whole form blocked): a box hidden behind a styled look-alike
# that neither click reaches. Last try: the box set the way their script reads it (checked + input / change events).
# Only ever for a box the plan already allows us to tick (privacy / consent / our own choice) - never anything else.
SET_BOX_JS = ("e => { if (!e.checked) { e.checked = true; for (const t of ['input', 'change'])"
              " e.dispatchEvent(new Event(t, {bubbles: true})); } return e.checked; }")
# an optional box we planned to tick (Ray 16 Dec 04:33: optional 'I accept the privacy policy') that still can't be
# ticked is left as it is and the form goes on - it was never needed to send (their own check, if any, says so)
OPTIONAL_TICK = ("privacy_optional", "consent_optional")
# (16 Dec, IMP6: Locator.evaluate calls fn(element, arg) - the old '([e, v]) =>' form threw 'object is not
# iterable' every time, so this fallback never worked)
# a box Playwright can't type into in time (covered, re-rendered: 'Locator.fill: Timeout', live 15 Dec): the value
# set the way React / Vue read it (the native setter), then the input / change / blur events
SET_JS = ("(e, v) => { const p = e.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;"
          " const d = Object.getOwnPropertyDescriptor(p, 'value'); if (d && d.set) d.set.call(e, v); else e.value = v;"
          " for (const t of ['input', 'change']) e.dispatchEvent(new Event(t, {bubbles: true}));"
          " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); return e.value === v; }")


def _one(loc):
    """The box behind our marker - the one that is SHOWING when a copy of the form (a hidden mobile / desktop twin, a
    modal copy their script made) carries the same marker (BUG2, Ray 16 Dec 05:02)."""
    try:
        n = loc.count()
    except Exception:
        return loc
    if n <= 1:
        return loc
    for k in range(min(n, 6)):
        try:
            if loc.nth(k).is_visible():
                return loc.nth(k)
        except Exception:
            continue
    return loc.first


def _gone(loc) -> bool:
    """The box we planned for isn't there or isn't showing any more (a script replaced it, a section closed): it is
    skipped, never typed into blind (live 15 Dec: 'Locator.fill: Timeout' on platform.life, aohomelettings). A
    required one the site still wants is answered after a fresh look (unblock.fill_empty)."""
    try:
        return loc.count() == 0 or not loc.first.is_visible()
    except Exception:
        return True


def _check(loc) -> None:
    try:
        if loc.count() == 0:
            return
    except Exception:
        return
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        loc.check(timeout=5000)
        return
    except Exception:
        pass
    try:
        loc.check(force=True, timeout=3000)
        return
    except Exception:
        pass
    if loc.evaluate(CLICK_BOX_JS):
        return
    try:
        if loc.evaluate(SET_BOX_JS):
            return
    except Exception:
        pass
    raise RuntimeError("tick box could not be ticked")


def _type(loc, value: str) -> None:
    if _gone(loc):
        return
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        loc.fill(value, timeout=8000)
        return
    except Exception:
        pass
    if not _box_there(loc):
        # APP1: re-drawn while we typed (live 16 Dec: firms 2607, 2160 - 'Locator.evaluate: Timeout 15000ms' here
        # failed the whole form). _fill looks for the replacement; the checks before Send answer it if there is none.
        return
    if not loc.evaluate(SET_JS, value, timeout=BOX_JS_TIMEOUT_MS):
        raise RuntimeError("box could not be filled")


# Ray 16 Dec 04:33 (screenshot: only the signature lines showing, the 'Message' label still over the text): the whole
# message must be IN the box and registered by the page's own script, not just typed. After typing: the box's value
# is compared with ours (whitespace aside), the box is scrolled back to its first line, and input / change / keyup
# fire so floating-label scripts see a value. Still different -> set it the way React / Vue read it and check again.
MESSAGE_JS = ("(e, v) => { const n = s => (s || '').replace(/\\s+/g, ' ').trim(); const ok = n(e.value) === n(v);"
              " try { e.setSelectionRange(0, 0); } catch (x) {} e.scrollTop = 0;"
              " for (const t of ['input', 'change', 'keyup']) e.dispatchEvent(new Event(t, {bubbles: true}));"
              " return ok; }")


def _message_in_box(loc, value: str, timeout_ms: float | None = None) -> None:
    """The full message is in the box (see MESSAGE_JS); raises when the page won't keep it (never sent cut short).
    timeout_ms: how long to look for the box (APP1: our own marked box, so short; default = the page's)."""
    kw = {"timeout": timeout_ms} if timeout_ms else {}
    try:
        if loc.evaluate(MESSAGE_JS, value, **kw):
            return
        loc.evaluate(SET_JS, value, **kw)
        if loc.evaluate(MESSAGE_JS, value, **kw):
            return
    except Exception:
        return                                 # the box went away (re-rendered): the send checks catch real trouble
    raise RuntimeError("the message box did not keep our full message")


LEAVE_JS = ("e => { e.dispatchEvent(new Event('change', {bubbles: true}));"
            " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); e.dispatchEvent(new FocusEvent('blur')); }")
TICK_ACTS = ("radio", "consent", "choice_tick", "copy_tick")   # copy_tick: 'send me a copy' (INV1)      # 'tick' (privacy) only when Ray allows it


def _typed(plan: list[dict], values: dict, form: dict) -> dict:
    """{marker: the answer we typed} for the boxes of the form Send belongs to (BUG2: read again before Send)."""
    out = {}
    for st in plan:
        if st["act"] == "fill" and st["frame"] == form["frame"]:
            v = st["value"] if st.get("value") is not None else values.get(st.get("role"))
            if v:
                out[str(st["i"])] = str(v)
    return out


# APP1 (16 Dec, live forms speed): a box their script re-draws (React-style: when it gets focus, after the first key
# press in another box, after its own validation) is a NEW element without our marker. Every later look-up by the
# old marker waited the page's 15 s default before giving up - twice per such form (~30 s, platform.life /
# aohomelettings). Now our marker missing = re-drawn: its replacement (same kind of box, same name - or id when it
# has no name - in the same form, not marked by us, only one showing) is looked for REDRAW_TRIES times within
# REDRAW_WAIT_MS and given our marker, so the step finishes on the box really on the page. None (or more than one
# candidate) -> the box is skipped at once, as before after the timeouts; the checks right before Send answer it
# again (unblock.fill_empty). What counts as sent, failed or proof is unchanged.
REDRAW_WAIT_MS = 2500
REDRAW_TRIES = 5
BOX_JS_TIMEOUT_MS = 2500       # our own marked box is there at once - or it was re-drawn
SNAP_JS = r"""(ids) => ids.map(i => { const e = document.querySelector('[data-lb="' + i + '"]');
  const f = e && e.closest('[data-lbf]');
  return e ? {i: String(i), tag: e.tagName.toLowerCase(), name: e.getAttribute('name') || '', id: e.id || '',
              f: f ? f.getAttribute('data-lbf') : null} : {i: String(i)}; })"""
REMARK_JS = r"""([i, tag, name, id, fi]) => {
  if (document.querySelector('[data-lb="' + i + '"]')) return 'there';
  if (!name && !id) return 'missing';
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none'; };
  const roots = fi === null || fi === undefined ? [] : Array.from(document.querySelectorAll('[data-lbf="' + fi + '"]'));
  const hit = [];
  for (const r of roots) for (const e of r.querySelectorAll(tag))
    if (!e.getAttribute('data-lb') && (name ? e.getAttribute('name') === name : e.id === id)) hit.push(e);
  const shown = hit.filter(vis);
  const pick = shown.length === 1 ? shown[0] : (!shown.length && hit.length === 1 ? hit[0] : null);
  if (!pick) return hit.length ? 'unclear' : 'missing';
  pick.setAttribute('data-lb', String(i));
  return 'found';
}"""


def _box_there(loc) -> bool:
    """Our marked box is on the page (count() never waits)."""
    try:
        return loc.count() > 0
    except Exception:
        return False


def _snap(page, plan: list[dict]) -> dict:
    """{marker: its kind / name / id / form} for the boxes we type into, read before typing (a box can be re-drawn
    by the first key press in another one)."""
    out: dict = {}
    by_frame: dict = {}
    for st in plan:
        if st["act"] == "fill":
            by_frame.setdefault(st["frame"], []).append(str(st["i"]))
    for fi, ids in by_frame.items():
        try:
            for r in page.frames[fi].evaluate(SNAP_JS, ids) or []:
                if r.get("tag"):
                    out[(fi, r["i"])] = r
        except Exception:
            continue
    return out


def _redrawn(frame, loc, info: dict | None) -> str:
    """'there' | 'found' (the replacement of a re-drawn box, now carrying our marker) | 'missing'. Bounded."""
    if _box_there(loc):
        return "there"
    if not info:
        return "missing"
    for k in range(REDRAW_TRIES):
        try:
            r = frame.evaluate(REMARK_JS, [info["i"], info["tag"], info.get("name") or "", info.get("id") or "",
                                           info.get("f")])
        except Exception:
            r = "missing"
        if r in ("there", "found"):
            return r
        if r == "unclear":
            return "missing"                  # two candidates: never guess which box to type into
        if k < REDRAW_TRIES - 1:
            frame.wait_for_timeout(REDRAW_WAIT_MS / REDRAW_TRIES)
    return "missing"


def _fill(page, plan: list[dict], values: dict, tick: bool) -> list[str]:
    """Type our answers. Each box also gets the change / blur events JS forms (React, Wix, Vue) check on; a required
    <select> hidden behind a styled dropdown is set directly (its own change event updates the styled one).
    Ticks: radio answers, required consent boxes (forms.tick_required_consents) and choice groups always; privacy
    boxes only when Ray allows them (tick). -> notes on boxes their page re-drew while we typed (APP1)."""
    snap = _snap(page, plan)
    notes: list[str] = []
    for st in plan:
        fr = page.frames[st["frame"]]
        loc = _one(fr.locator(f'[data-lb="{st["i"]}"]'))
        if st["act"] == "fill":
            v = st["value"] if st.get("value") is not None else values[st["role"]]
            what = st.get("role") or "a"
            info = snap.get((st["frame"], str(st["i"])))
            r = _redrawn(fr, loc, info)
            if r == "missing":
                notes.append(f"their page re-drew the {what} box before we typed (answered again before Send)")
                continue
            if r == "found":
                notes.append(f"their page re-drew the {what} box before we typed: answered the new one")
            _type(loc, v)
            r = _redrawn(fr, loc, info)                    # re-drawn by its own focus / input
            if r == "missing":
                notes.append(f"their page re-drew the {what} box as we typed (answered again before Send)")
                continue
            if r == "found":
                notes.append(f"their page re-drew the {what} box as we typed: answered the new one")
                _type(loc, v)
            if st.get("role") == "message":
                _message_in_box(loc, v, BOX_JS_TIMEOUT_MS)
            r = _redrawn(fr, loc, info)                    # re-drawn by its own check (change / input events)
            if r == "missing":
                notes.append(f"their page re-drew the {what} box after its check (answered again before Send)")
                continue
            if r == "found":
                notes.append(f"their page re-drew the {what} box after its check: found the new one")
        elif st["act"] == "select":
            if loc.count() == 0:
                continue
            U.set_select(loc, st["value"], bool(st.get("hidden")))     # BUG2: a choice their page snaps back
        elif st["act"] in TICK_ACTS or (st["act"] == "tick" and tick):
            try:
                _check(loc)
            except RuntimeError:
                if st.get("auto") not in OPTIONAL_TICK:
                    raise
                notes.append(f"an optional tick box ('{(st.get('label') or '')[:50]}') could not be ticked: "
                             "left as it was (not needed to send)")
            continue
        else:
            continue
        try:
            loc.evaluate(LEAVE_JS, timeout=BOX_JS_TIMEOUT_MS)
        except Exception:
            pass
    return notes


# ---------------------------------------------------------------- our answers still there right before Send (BUG2)
# Ray 16 Dec 05:02 (live remlimited.com, 01:01 UTC): 'browser validation stopped the form: Your Name ('Please fill out
# this field.'), Email Address ...' with the WHOLE form empty - our answers were typed (and typed again by fill_empty)
# but their page emptied them each time: its script keeps its own copy of the answers from real key presses and redraws
# the boxes from it. So: right before Send, read every box we answered again; an emptied one is typed once more key by
# key (the events such a script reads); still empty -> stop with a clear reason, Send never pressed.
HOLD_JS = r"""
([formIndex, ids]) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const fs = Array.from(document.querySelectorAll('[data-lbf="' + formIndex + '"]'));
  const f = fs.find(vis) || fs[0]; if (!f) return null;
  const txt = el => ((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').replace(/\*/g, '').trim();
  const out = [];
  for (const i of ids) {
    const el = Array.from(f.querySelectorAll('[data-lb="' + i + '"]')).find(vis);
    if (!el) { out.push({i, state: 'gone'}); continue; }
    if (el.disabled || el.readOnly) continue;
    const lab = (txt(el.labels && el.labels[0]) || el.getAttribute('aria-label') || el.placeholder || el.name || '').slice(0, 40);
    const req = !!(el.required || el.getAttribute('aria-required') === 'true' ||
                   /\*/.test((el.labels && el.labels[0] && el.labels[0].textContent) || ''));
    out.push({i, state: (el.value || '').trim() ? 'ok' : 'empty', label: lab, req, area: el.tagName === 'TEXTAREA'});
  }
  return out;
}
"""
DEDUPE_JS = r"""
(formIndex) => {
  const vis = el => { if (!el || !el.getClientRects().length) return false; const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none'; };
  const fs = Array.from(document.querySelectorAll('[data-lbf="' + formIndex + '"]'));
  if (fs.length < 2) return 0;
  const keep = fs.find(vis) || fs[0];
  for (const f of fs) if (f !== keep) {
    f.removeAttribute('data-lbf');
    f.querySelectorAll('[data-lb], [data-lbsend]').forEach(e => { e.removeAttribute('data-lb'); e.removeAttribute('data-lbsend'); });
  }
  return fs.length - 1;
}
"""


def _dedupe(page, form: dict) -> int:
    """A copy of our form their script made after we read the page (a modal / mobile twin cloned with our markers):
    the markers stay only on the copy that is SHOWING, so the boxes we check, the Send we press and the result we
    read all belong to that one form (BUG2, Ray 16 Dec 05:02)."""
    try:
        return int(page.frames[form["frame"]].evaluate(DEDUPE_JS, form["index"]) or 0)
    except Exception:
        return 0


HOLD_ROLES = ("email", "message")             # a box of these left empty always stops the Send (required or not)


def _key_type(loc, value: str, area: bool) -> None:
    """Our answer typed with real key presses (no delays) and the box left - what a person's typing gives their
    script. Never an Enter in a one-line box (that would press Send)."""
    v = value if area else " ".join((value or "").split())
    loc.click(timeout=3000)
    if not _box_there(loc):                    # APP1: their page re-drew it on the click: never wait 15 s for it
        raise RuntimeError("the box was re-drawn")
    loc.press("Control+A", timeout=BOX_JS_TIMEOUT_MS)
    loc.press("Delete", timeout=BOX_JS_TIMEOUT_MS)
    loc.press_sequentially(v, delay=0)
    try:
        loc.evaluate(LEAVE_JS, timeout=BOX_JS_TIMEOUT_MS)
    except Exception:
        pass


def _read_ours(page, form: dict, st: dict) -> list[dict]:
    typed = st.get("typed") or {}
    if not typed:
        return []
    try:
        return page.frames[form["frame"]].evaluate(HOLD_JS, [form["index"], list(typed)]) or []
    except Exception:
        return []


def _hold_values(page, form: dict, st: dict, when: str) -> str | None:
    """-> None when every box we answered (that is showing) still holds an answer - an emptied one typed once more key
    by key, a re-drawn one answered again (unblock.fill_empty) - else the plain reason to stop before Send."""
    rows = _read_ours(page, form, st)
    lost = [r for r in rows if r["state"] != "ok"]
    if not lost:
        return None
    roles = st.get("roles") or {}
    if not st.get("held"):
        st["held"] = True
        fr = page.frames[form["frame"]]
        again = []
        for r in lost:
            if r["state"] != "empty":
                continue
            try:
                _key_type(_one(fr.locator(f'[data-lb="{r["i"]}"]')), (st.get("typed") or {})[str(r["i"])], r.get("area"))
                again.append(r.get("label") or roles.get(str(r["i"])) or "a box")
            except Exception:
                continue
        if any(r["state"] == "gone" and roles.get(str(r["i"])) in ("name", "email", "message") for r in lost):
            # their page drew the boxes again (our markers went with the old ones): answer the new ones
            again += U.fill_empty(page, form, st)
        page.wait_for_timeout(500)
        if again:
            st.setdefault("fixes", []).append(f"{when}: their page had emptied our answers - typed again key by key: "
                                              + ", ".join(again[:5]))
        rows = _read_ours(page, form, st)
    still = [r for r in rows if r["state"] == "empty" and (r.get("req") or roles.get(str(r["i"])) in HOLD_ROLES)]
    if not still:
        return None
    names = ", ".join((r.get("label") or roles.get(str(r["i"])) or "a box") for r in still[:4])
    return (f"not sent: their page kept emptying our answers before Send ({names}) even when typed key by key - "
            "Send was never pressed")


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


def _proof(before: dict, level: str, text: str | None, net: dict) -> None:
    # BUG1: a thank-you proof names what took our message ('carrier: their site (HTTP 200)' / 'carrier: Formspree ...');
    # a thank-you with no request carrying our details becomes 'unconfirmed' (P.with_carrier)
    level, summ = P.with_carrier(level, net.get("summary") or "", before.get("net"))
    before["proof"] = {"level": level, "text": text, "net": summ}


# BUG2: a Send button that plainly only opens an app on the visitor's device - never pressed
COMPOSER_BUTTON = re.compile(r"whatsapp|\b(?:compose|prepare|draft)\b.{0,25}\b(?:e-?mail|mail)\b|\b(?:open|opens)\s+(?:in\s+)?"
                             r"(?:your\s+|my\s+)?(?:e-?mail|mail)\s+(?:app|program|client)\b|по\s+e-?mail|по\s+почте", re.I)
COMPOSER_PREFIX = "not sent: their form only opens"


def composer_detail(kind: str, why: str = "") -> str:
    """Ray's words for a 'form' that only opens an app on the visitor's device (failure_report groups it 'their side'),
    with what showed it (their own words, their Send button's label, or the link their page opened)."""
    if kind == "whatsapp":
        out = f"{COMPOSER_PREFIX} WhatsApp on the visitor's phone - nothing goes to their website"
    else:
        out = f"{COMPOSER_PREFIX} an email program on the visitor's computer (mailto) - nothing goes to their website"
    return out + (f"; {why}" if why else "")


def _composer(page, before: dict) -> tuple[str, str] | None:
    """After the click: did Send only open an email program / WhatsApp? The browser's own navigation to mailto: or
    wa.me (any tab), or their page newly saying 'your email app should open...'. Sets before['composer_why']."""
    nl = before.get("net")
    c = getattr(nl, "composer", None) if nl is not None else None
    if c:
        before["composer_why"] = "their page opened " + ("WhatsApp (wa.me)" if c[0] == "whatsapp" else "a mailto: link")
        return c
    try:
        from .inspect import MAILTO_NOTE
        added = P.texts(page).get("added") or ""
        m = MAILTO_NOTE.search(added)
        if m and not MAILTO_NOTE.search((before.get("texts") or {}).get("all") or ""):
            seg = next((x for x in re.split(r"\s*\|\s*|\n+", added) if MAILTO_NOTE.search(x)), m.group(0))
            parts = re.split(r"(?<=[.!?])\s", " ".join(seg.split()))
            seg = next((x for x in parts if MAILTO_NOTE.search(x)), parts[0] if parts else seg)
            before["composer_why"] = f"their words: '{seg[:100]}'"
            return "email", ""
    except Exception:
        pass
    return None


def _judge(page, before: dict) -> tuple[str, str] | None:
    """-> ('sent' | 'failed', detail) once there is clear evidence, else None (keep waiting). Sets before['proof'].
    Order: Send only opened an email program / WhatsApp (nothing can reach their site), a recognised form endpoint
    saying no (overrides anything on the page), a form builder's own error / confirmation, the server saying yes, a
    thank-you redirect, then new error / thank-you wording - next to the form or newly shown (cookie banners never
    count)."""
    comp = _composer(page, before)
    if comp and not _left_browser(before):      # a site that ALSO posts to its server is judged as usual
        before["composer"] = comp
        _proof(before, "failed", before.get("composer_why"), P.empty_net())
        return "failed", composer_detail(comp[0], before.get("composer_why") or "")
    st = B.judge_state(page, before["frame"], before["index"], before["fields"])
    new_bad = [b for b in st["bad"] if b not in before["state"]["bad"]]
    new_ok = [o for o in st["ok"] if o not in before["state"]["ok"]]
    net = before["net"].evaluate() if before.get("net") else P.empty_net()
    if net["rejected"]:
        _proof(before, "failed", None, net)
        r0 = net["rejected"][0]
        detail = r0["note"]
        if r0.get("fields") or "validation_failed" in detail:
            # BUG2 (live 16 Dec nriglobalservices, avanton: 'a field was wrong' - which?): the form's own words box by
            # box (CF7's tips are drawn from the same answer a moment later), so the reason names the box and the
            # next try answers the right one
            fm = {"frame": before["frame"], "index": before["index"]}
            errs = []
            for _ in range(4):
                errs = [e for e in F.field_errors(page, fm) if e.get("words")]
                if errs:
                    break
                page.wait_for_timeout(300)
            if errs:
                before["error_words"], before["field_errs"] = errs[0]["words"], errs
                detail = f"{detail}: {F.say(errs)}"[:300]
            elif r0.get("fields"):
                f0 = r0["fields"][0]
                before["error_words"] = f0["message"] or f0["field"]
            # CONV1 (live #682 goodbyeasbestos): the 'wrong field' is their anti-spam plugin saying no ('Spamming or
            # your Javascript is disabled !!') - a bot check: never retyped or retried, the CAPTCHA-form route
            spam = next((w for w in [e.get("words") or "" for e in errs] + [before.get("error_words") or ""]
                         if U.CAPTCHA_ERR.search(w)), None)
            if spam:
                return "failed", f"CAPTCHA refused: '{spam[:100]}' ({detail[:120]})"
        return "failed", detail
    if new_bad:
        _proof(before, "failed", None, net)
        before["error_words"] = new_bad[0].split(":", 1)[-1]
        if U.CAPTCHA_ERR.search(new_bad[0]):
            return "failed", f"CAPTCHA refused: '{before['error_words'][:100]}'"
        return "failed", "error shown: " + new_bad[0]
    if new_ok:
        words = new_ok[0].split(":", 1)[1] if ":" in new_ok[0] and not new_ok[0].startswith("cf7:") else None
        generic = all(o.startswith("generic:") for o in new_ok)
        if not _left_browser(before):      # a 'success' box with nothing sent is not proof - a form builder's too (BUG1)
            before["page_ok"] = "confirmation shown: " + new_ok[0]
        else:
            refused = _thanks_refused(before, net, words or new_ok[0])
            if refused:
                return refused
            _proof(before, "page" if generic else "server", words, net)
            return "sent", "confirmation shown: " + new_ok[0]
    if net["accepted"]:
        _proof(before, "server", None, net)
        return "sent", "server accepted (" + net["accepted"][0]["note"] + ")"
    url = urlparse(page.url)
    if page.url != before["url"] and _left_browser(before):
        # INV1 (live 15 Dec, Quillo: a 302 back to index.html): an old script's redirect read against the form's OWN
        # success setting, and an error page named in the address
        if P.same_target(page.url, before.get("targets") or []):
            _proof(before, "server", None, net)
            return "sent", f"their server sent us to the form's own success page ({url.path or '/'})"[:120]
        if P.error_url(page.url):
            _proof(before, "failed", f"{url.path}?{url.query}"[:140], net)
            before["error_words"] = f"redirected to an error page ({url.path}?{url.query})"[:120]
            return "failed", f"their form sent us to an error page ({url.path}{'?' + url.query if url.query else ''})"[:200]
    if page.url != before["url"] and THANKS_URL.search(url.path + "?" + url.query + "#" + url.fragment):
        where = f"redirected to {url.path}{'?' + url.query if url.query else ''}"[:120]
        if _left_browser(before):
            refused = _thanks_refused(before, net, where)
            if refused:
                return refused
            _proof(before, "page", None, net)
            return "sent", where
        before["page_ok"] = where                     # a thank-you page reached with nothing sent to any server
    after = P.texts(page)
    refused = U.new_captcha_refusal(before["texts"], after)
    if refused:                                # 'reCAPTCHA verification failed': their hidden CAPTCHA said no
        _proof(before, "failed", refused, net)
        return "failed", f"CAPTCHA refused: '{refused}'"
    fm = {"frame": before["frame"], "index": before["index"]}
    if P.new_error(before["texts"], after) or _invalid(page) > before["invalid"]:
        errs = [e for e in F.field_errors(page, fm) if e.get("words")]
        if errs:                               # the site's own words, box by box (INV1: crownlets4u 15 Dec)
            before["error_words"], before["field_errs"] = errs[0]["words"], errs
            _proof(before, "failed", F.say(errs)[:140], net)
            return "failed", F.say(errs)
        _proof(before, "failed", None, net)
        words = U.new_error_words(before["texts"], after, P.ERROR)
        if not words:                          # no readable words: name the boxes their page flagged instead
            bad = U.invalid_fields(page, fm)
            words = ("boxes flagged: " + U.describe(bad))[:120] if bad else ""
        before["error_words"] = words
        return "failed", "error or validation message" + (f": '{words}'" if words else "")
    nl = before.get("net")
    if not (nl is not None and hasattr(nl, "posts") and nl.posts()) and time.monotonic() - before.get("t_click", 0) > 1.5:
        # INV1 (live 15 Dec, crownlets4u): an error the site put under a box BEFORE the click (jQuery Validate checks a
        # box when we leave it) is not 'new' text, but it still stops the Send - read it, box by box
        errs = [e for e in F.field_errors(page, fm) if e.get("words")]
        if errs:
            before["error_words"], before["field_errs"] = errs[0]["words"], errs
            _proof(before, "failed", F.say(errs)[:140], net)
            return "failed", F.say(errs)
    if P.new_success(before["texts"], after, before.get("ours") or ""):
        if not _left_browser(before):          # INV1: a thank-you with nothing sent (live: featfactory's Send button
            before["page_ok"] = "success message seen"     # relabelled itself 'Thank you') - keep waiting, then judge
            return None
        refused = _thanks_refused(before, net, P.thanks_words(before["texts"], after, before.get("ours") or ""))
        if refused:
            return refused
        _proof(before, "page", None, net)
        return "sent", "success message seen"
    if not st["form_present"] and _left_browser(before):
        # FORMS-SPEED 17 Dec (live #1097 Netlify 'Thank you! Your form submission has been received.' -> 'not sure';
        # #1093 their PHP shown as text -> 'not sure'): Send replaced the page - read the NEW page on its own terms
        said = P.new_page_says(page, before, before.get("ours") or "")
        if said and said[0] == "broken":
            _proof(before, "failed", said[1], net)
            before["error_words"] = "their form's program showed as text instead of running"
            return "failed", f"{SOURCE_SHOWN_PREFIX} instead of running ('{said[1][:60]}') - nothing was sent"[:300]
        if said:
            refused = _thanks_refused(before, net, said[1])
            if refused:
                return refused
            _proof(before, "page", said[1], net)
            return "sent", f"their new page says '{said[1]}'"[:200]
    words = _send_says_thanks(page, before)     # CONV1: their Send button itself now says thank you (Framer-style)
    if words and _carried_and_taken(before):
        _proof(before, "page", words, net)
        return "sent", f"success message seen on their Send button ('{words}') after their server took our message"
    return None


def _thanks_refused(before: dict, net: dict, what: str | None) -> tuple[str, str] | None:
    """BUG1 (live 16 Dec #432 ecolionhousing: 'Success!' shown, the only request answered HTTP 405): a thank-you their
    page draws is no proof when every request that left the browser was turned away and none was taken.
    4xx only -> 'failed' (it never reached them); 5xx / no answer at all -> 'sent_unconfirmed' (their server may have
    kept it before falling over). None -> the thank-you stands."""
    nl = before.get("net")
    try:
        ref = nl.refusal() if nl is not None and hasattr(nl, "refusal") else None
    except Exception:
        ref = None
    if not ref:
        return None
    kind, st = ref
    shown = f" ('{_short_words(what)}')" if what and _short_words(what) else ""
    if kind == "refused":
        _proof(before, "failed", _short_words(what) or None, net)
        before["error_words"] = f"their server refused it (HTTP {st})"
        return "failed", (f"their page showed a thank-you{shown} but their server refused the message (HTTP {st}) - "
                          "it never reached them")[:300]
    _proof(before, "unconfirmed", _short_words(what) or None, net)
    why = f"their server had an error (HTTP {st})" if kind == "error" else "their server never answered"
    return UNCONFIRMED, f"their page showed a thank-you{shown} but {why} - it may not have arrived"[:300]


SEND_LABEL_JS = ("e => ((e.innerText || e.textContent || '') + ' ' + (e.tagName === 'INPUT' ? (e.value || '') : ''))"
                 ".replace(/\\s+/g, ' ').trim()")


def _send_says_thanks(page, before: dict) -> str:
    """CONV1 (live 16 Dec #637 frameboundsurveys.co.uk, a Framer-style form): after Send, their button itself read
    'Thank you. We will be in contact.' - the bot said 'no confirmation and the form is unchanged' (button text is
    never read as their answer: featfactory's button said 'Thank you' with nothing sent). -> the new thank-you words on
    the Send button we pressed (its label before the click had none), or ''. Proof only together with
    _carried_and_taken: our message left in a request their side answered."""
    try:
        fr = page.frames[before["frame"]]
        loc = fr.locator("[data-lbsend]")
        if not loc.count():                    # their script drew the button again: the form's own submit button(s)
            loc = fr.locator(f'[data-lbf="{before["index"]}"]').locator(SUBMIT_SEL + ", [role=button]")
        for i in range(min(loc.count(), 3)):
            el = loc.nth(i)
            if not el.is_visible():
                continue
            words = " ".join(str(el.evaluate(SEND_LABEL_JS) or "").split())
            if 2 < len(words) <= 160 and P._hits(P.STRONG, words) and not P._hits(P.STRONG, before.get("send_text") or ""):
                return words[:80]
    except Exception:
        return ""
    return ""


def _still_showing(page, words: str) -> bool:
    """CONV1: are these words of theirs still on the page (any frame)?"""
    key = " ".join(P.plain_quotes(words).split())[:40].lower()
    if len(key) < 6:
        return False
    try:
        return key in " ".join((P.texts(page).get("all") or "").split()).lower()
    except Exception:
        return False


def _carried_and_taken(before: dict) -> dict | None:
    """CONV1: the request that carried OUR details (our email / 'constfix' seen in its body) was answered 2xx/3xx, and
    nothing that left was refused or still out. -> the carrier {'who', 'status'}, or None."""
    nl = before.get("net")
    try:
        if nl is None or not hasattr(nl, "carrier"):
            return None
        c = nl.carrier()
        if not c or not c.get("status") or not 0 < int(c["status"]) < 400 or c.get("static"):
            return None
        a = nl.answers()
        if a["refused"] or a["error"] or a["pending"]:
            return None
        return c
    except Exception:
        return None


def _taken_verdict(before: dict, net: dict) -> tuple[str, str] | None:
    """ENH-B3 (live 16-17 Dec resadore.com, a Framer form: their server answered HTTP 201 to the request that carried
    our message, the page showed nothing we could read -> 'no confirmation and the form is unchanged' -> sent AGAIN the
    next day). The request that carried OUR details was answered 2xx / 3xx and nothing that left was refused, broke or
    is still out -> it reached them: 'sent_unconfirmed' (counts as sent, never retried), never 'failed'."""
    if (net or {}).get("rejected"):            # a form endpoint's own 'no' (CF7 validation_failed on HTTP 200 ...)
        return None
    c = _carried_and_taken(before)
    if not c:
        return None
    _proof(before, "unconfirmed", None, net)
    return UNCONFIRMED, (f"our message went to {c['who']}, which took it (HTTP {c['status']}), but their page showed "
                         "no thank-you - counted as sent, never sent twice")[:300]


def _short_words(s: str | None) -> str:
    s = re.sub(r"^(?:confirmation shown: )?(?:generic|wpforms|gravity|elementor|ninja|formidable|squarespace|webflow|"
               r"hubspot|wix|cf7):", "", " ".join(str(s or "").split()))
    return s[:80]


def _retype(page, form: dict, st: dict) -> list[str]:
    """Every box we filled, typed again with real key presses (select all, delete, type) and left - the events an app
    that keeps its own state listens to. Only our own values, never anything else on the page."""
    fr = page.frames[form["frame"]]
    out = []
    for i, role in (st.get("roles") or {}).items():
        loc = fr.locator(f'[data-lb="{i}"]').first
        try:
            if not loc.count() or not loc.is_visible():
                continue
            val = loc.input_value()
            if not val:
                continue
            loc.click(timeout=3000)
            loc.press("Control+A")
            loc.press("Delete")
            loc.press_sequentially(val, delay=0)
            loc.evaluate("e => { e.dispatchEvent(new Event('change', {bubbles: true}));"
                         " e.dispatchEvent(new FocusEvent('focusout', {bubbles: true})); e.dispatchEvent(new FocusEvent('blur')); }")
            out.append(role)
        except Exception:
            continue
    return out


def _fix_flagged(page, form: dict, st: dict, when: str, rounds: int = 4) -> list[dict]:
    """INV1 (live 15 Dec, crownlets4u): boxes the site flags (its words under the box, aria-invalid, error classes,
    the browser's own validationMessage) go in their next allowed format - a phone as digits only for a 'valid
    number' rule, +44 for intl-tel-input, a postcode without the space... -> the boxes still flagged."""
    errs = F.field_errors(page, form)
    for _ in range(rounds):
        if not errs:
            break
        fx = F.refit(page, form, st, errs)
        if not fx:
            break
        st.setdefault("fixes", []).append(f"{when} ('{(errs[0].get('words') or errs[0].get('label') or '')[:50]}'): "
                                          + ", ".join(fx))
        page.wait_for_timeout(400)
        errs = F.field_errors(page, form)
    st["flagged_left"] = errs
    return errs


def _left_browser(before: dict) -> bool:
    """Did our message leave the browser for a server (their site, a form service, a CRM...) after the click? A page
    can only be proof when something was sent: no request at all means the 'thank you' was drawn by their own script
    and nothing reached anyone (INV1, live 15 Dec: featfactory, aeon). Older callers without a network log: yes."""
    nl = before.get("net")
    if nl is None or not hasattr(nl, "any_posts"):
        return True
    try:
        return bool(nl.any_posts() - (nl.static_posts() if hasattr(nl, "static_posts") else 0) > 0)
    except Exception:
        return True


LATE_REQUEST_S = 6.0          # FORMRATE1: how long a page that acted as if sent may take to send its request


def _late_request(page, before: dict, wait_s: float | None = None) -> bool:
    """Their page showed a thank-you / moved on / emptied the form but no request had left yet: wait up to
    LATE_REQUEST_S for one (their script may post after drawing the thank-you). True once one has left."""
    end = time.monotonic() + (LATE_REQUEST_S if wait_s is None else wait_s)
    while True:
        if _left_browser(before):
            return True
        if time.monotonic() >= end:
            return False
        try:
            page.wait_for_timeout(500)
        except Exception:
            return _left_browser(before)


def _grey_zone(page, before: dict) -> tuple[str, str]:
    """No clear message after waiting. Form emptied (or gone), or the site's server took the POST, and no error ->
    probably sent ('sent_unconfirmed': counts toward the cap, rotates like a send, shown separately in amber).
    A bare HTTP error from the form's request, or nothing at all, -> it didn't go."""
    st = B.judge_state(page, before["frame"], before["index"], before["fields"])
    net = before["net"].evaluate() if before.get("net") else P.empty_net()
    took = f"; the site's server took it ({net['posted'][0]['note']})" if net["posted"] else ""
    _proof(before, "unconfirmed", None, net)
    if net["weak_rejected"] and not net["posted"]:
        taken = _taken_verdict(before, net)    # ENH-B3: our carrier was taken - an unrelated request's failure
        if taken:                              # (a page asset, a widget) never makes it 'failed' and sent twice
            return taken
        _proof(before, "failed", None, net)
        return "failed", net["weak_rejected"][0]["note"]
    nl0 = before.get("net")
    logged = nl0 is not None and hasattr(nl0, "any_posts")
    left = _left_browser(before)
    if logged and not left and (before.get("page_ok") or page.url != before["url"] or not st["form_present"]
                                or st["cleared"]):
        # FORMRATE1 17 Dec (live krisleakdetection: thank-you first, its POST to LeadConnector a moment later): their
        # page reacted as if sent - give a late request a few seconds before deciding nothing left
        left = _late_request(page, before)
        if left:
            st = B.judge_state(page, before["frame"], before["index"], before["fields"])
            net = before["net"].evaluate() if before.get("net") else net
            taken = _taken_verdict(before, net)
            if taken:
                return taken
    if logged and not left:
        errs = [e for e in F.field_errors(page, {"frame": before["frame"], "index": before["index"]}) if e.get("words")]
        if errs:                               # the site refused a box (its own words) and nothing was sent
            before["error_words"], before["field_errs"] = errs[0]["words"], errs
            _proof(before, "failed", F.say(errs)[:140], net)
            return "failed", F.say(errs)
        if _get_submitted(page, before):       # an old GET form: our message went out in the web address
            return UNCONFIRMED, "their form sent our message in the web address (a GET form) - no confirmation"
        if before.get("page_ok"):
            static = nl0.static_posts() if hasattr(nl0, "static_posts") else 0
            if static:
                return UNCONFIRMED, (f"{before['page_ok']}, but their form only posts to a plain web page, which "
                                     "can't receive messages - result unknown")
            _proof(before, "failed", None, net)
            return "failed", (f"{NOT_CONNECTED_PREFIX} ({before['page_ok']}) but no request "
                              "left the browser - their form isn't connected to anything")
        if not st["form_present"] or st["cleared"] or page.url != before["url"]:
            _proof(before, "failed", None, net)
            what = ("went to another page" if page.url != before["url"] else
                    "emptied the form" if st["cleared"] else "hid the form")
            return "failed", f"nothing was sent: their page {what}, but no request left the browser"
    if not st["form_present"] and page.url != before["url"]:
        return UNCONFIRMED, "left the form page, no confirmation and no error" + took
    if st["cleared"]:
        return UNCONFIRMED, "form cleared, no confirmation and no error" + took
    if not st["form_present"]:
        return UNCONFIRMED, "form disappeared, no confirmation and no error" + took
    if net["posted"]:
        return UNCONFIRMED, f"the site's server took it ({net['posted'][0]['note']}) but showed no thank-you"
    taken = _taken_verdict(before, net)        # ENH-B3: any host (Framer, a CRM, a webhook ...) that took OUR message
    if taken:
        return taken
    nl = before.get("net")
    if nl is not None and hasattr(nl, "pending") and nl.pending():
        return UNCONFIRMED, "we pressed Send and our message left for their server, which hadn't answered after 50 s"
    _proof(before, "failed", None, net)
    sent_any = bool(nl is not None and hasattr(nl, "any_posts") and nl.any_posts())
    if not sent_any:                          # BUG1 (live 16 Dec #502 / #451 / #394): the site says its form only
        mail_app = P.mail_app_words(P.texts(page), before.get("send_text") or "")    # opens a draft in a mail app
        if mail_app:
            return "failed", (f"their form only opens an email program with a draft ({mail_app}) - nothing goes "
                              "to their website")[:300]
    try:                                      # nothing happened: is a hidden CAPTCHA holding the form back?
        cap = CAP.live_signals(page, {"frame": before["frame"], "index": before["index"]})
    except Exception:
        cap = []
    if cap:
        return "failed", f"CAPTCHA refused: nothing happened and the form has a hidden CAPTCHA ({cap[0][:50]})"
    if U.send_disabled(page, {"frame": before["frame"], "index": before["index"]}):
        if not sent_any:
            return "failed", ("their page never sent it: the Send button went grey and stayed grey, and nothing was "
                              "sent to their site (a check on their side held it back)")
        return "failed", "no confirmation and the form is unchanged (the Send button went grey and stayed grey)"
    if not sent_any:
        return "failed", "no confirmation and the form is unchanged (nothing was sent to their site)"
    return "failed", "no confirmation and the form is unchanged"


def _emptied_after_send(page, before: dict) -> tuple[str, str, bool] | None:
    """After a 'failed' verdict: did their page EMPTY our boxes after our request left the browser, with no server
    saying no? That is how most sites finish a send (a 'required' flag on the emptied boxes is their reset, not a
    refusal). -> ('sent', ...) when a thank-you is also newly shown, else ('sent_unconfirmed', ...); None otherwise."""
    try:
        if not _left_browser(before) or not before.get("net") or not hasattr(before["net"], "any_posts"):
            return None
        net = before["net"].evaluate()
        if net["rejected"] or net["weak_rejected"]:
            return None
        st = B.judge_state(page, before["frame"], before["index"], before["fields"])
        if not st["form_present"] or not st["cleared"]:
            return None
        if P.new_success(before["texts"], P.texts(page), before.get("ours") or ""):
            _proof(before, "page", None, net)
            return "sent", "success message seen (their page then emptied the form)", True
        _proof(before, "unconfirmed", None, net)
        took = f" ({net['posted'][0]['note']})" if net["posted"] else ""
        return (UNCONFIRMED, "their page emptied the form after our request went out" + took
                + ", then flagged the empty boxes - probably sent, never sent twice", True)
    except Exception:
        return None


def _get_submitted(page, before: dict) -> bool:
    """A GET form puts the boxes in the address: our email address in the new URL means the message did go out."""
    try:
        from urllib.parse import unquote_plus
        u = unquote_plus(page.url or "").lower()
        return page.url != before["url"] and ("@constfix.co.uk" in u or "constfix" in u)
    except Exception:
        return False


REQUEST_SUBMIT_JS = ("f => { if (!f.requestSubmit) return false;   /* a contact widget has no form submit (IMP6) */"
                     " const b = f.querySelector('button[type=submit], input[type=submit], input[type=image], "
                     "button:not([type])'); f.requestSubmit(b || undefined); return true; }")


def _booking_press(floc, send: dict) -> str | None:
    """BUG1 (live 15 Dec #327 defoelettings: the '17:00' slot was pressed as Send and a valuation got booked at our
    address): what would be pressed - the marked Send, else the form's own first submit button - must not be a time
    slot, a date, or a 'Book / Reserve / Schedule / Request a viewing' control. -> why not, or None."""
    label = send.get("text") if send.get("found") else None
    if not send.get("found"):
        try:
            b = floc.locator(SUBMIT_SEL).first
            if b.count():
                label = (b.inner_text(timeout=2000) or b.get_attribute("value", timeout=2000) or "").strip()
        except Exception:
            label = None
    label = " ".join(str(label or "").split())
    if label and U.BOOK_LABEL.search(label):
        return f"not pressed: its button says '{label[:40]}' - that books something, and the bot never books anything"
    return None


def _click(page, form: dict, floc, send: dict) -> None:
    """Press Send. The marked Send button (U.find_send) if there is one: a real click, or - when something like a
    cookie banner that only offers 'accept' covers it - the button's own click event (never accepting cookies).
    No button found: the form's requestSubmit(), so its own submit event and validation still run."""
    if send.get("found"):
        btn = page.frames[form["frame"]].locator("[data-lbsend]").first
        try:
            btn.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        try:
            btn.click(trial=True, timeout=3000)
            btn.click(timeout=10_000)
        except Exception:
            btn.dispatch_event("click")
        return
    btn = floc.locator(SUBMIT_SEL).first
    clickable = False
    if btn.count():
        try:
            btn.click(trial=True, timeout=3000)
            clickable = True
        except Exception:
            clickable = False
    if clickable:
        btn.click(timeout=10_000)
    else:
        floc.evaluate(REQUEST_SUBMIT_JS)


def _before_send(page, form: dict, st: dict) -> tuple[str, str, bool] | None:
    """BUG2, before anything else in _submit -> a 'failed' result (Send never pressed), or None to go on:
    - their Send button plainly only opens an app on the visitor's device ('Send via WhatsApp', 'WhatsApp quote',
      'Compose the email', 'Prepare email enquiry'): pressing it can't reach them (and would hand our text to WhatsApp)
    - every box we answered still holds our answer (Ray 05:02, remlimited): else typed once more key by key, or stop."""
    send = U.find_send(page, form)
    if send.get("found") and COMPOSER_BUTTON.search(send.get("text") or ""):
        st["send"] = {k: send.get(k) for k in ("found", "text", "inside", "count", "aspnet")}
        kind = "whatsapp" if re.search(r"whatsapp", send.get("text") or "", re.I) else "email"
        st["composer"] = (kind, "")
        st["composer_why"] = f"their Send button says '{(send.get('text') or '')[:40]}'"
        return "failed", composer_detail(kind, st["composer_why"]), False
    held = _hold_values(page, form, st, "before Send")
    if held:
        st["send"] = {k: send.get(k) for k in ("found", "text", "inside", "count", "aspnet")}
        return "failed", held, False
    return None


def _submit(page, form: dict, wait_s: float = 20.0, state: dict | None = None,
            fields: list[int] | None = None, extra_s: float = 0.0) -> tuple[str, str, bool]:
    """Click submit and read the result. -> (status 'sent' | 'sent_unconfirmed' | 'failed', detail, submitted?).
    Before the click: the right Send button (next to our message box), and - if the form isn't ready (browser
    validation fails, or the Send button is greyed out) - honest fixes (U.unblock_before_click); a disabled button
    is never clicked. After the click: a site error we can fix (phone format, privacy tick) gets up to two more
    tries; nothing the site accepted is ever sent again. state['clicked'] is set just before the first click, so a
    crash after it is never retried (no double sends). state: phone_fields / phone / allow_tick (from _process),
    fixes (what was tried), before (the last snapshot)."""
    st = state if state is not None else {}
    fr = page.frames[form["frame"]]
    if _dedupe(page, form):
        st.setdefault("fixes", []).append("their page had copied our form: used the copy that is showing")
    floc = fr.locator(f'[data-lbf="{form["index"]}"]')          # a <form> or a contact widget (IMP6)
    if not _box_there(floc):
        # APP1 (live 16 Dec, warrenputney 3383: 'Locator.evaluate: Timeout 15000ms ... form[data-lbf="0"]' crashed the
        # attempt): their page drew the whole form again while we filled it, so none of our answers are in it. Never
        # pressed; one more try another day (the normal failed-form rule), without waiting 15 s for the old form.
        return "failed", ("their page re-drew the whole form while we filled it, so our answers were lost - "
                          "nothing was sent"), False
    early = _before_send(page, form, st)       # BUG2: an app-only Send, or answers their page emptied
    if early:
        return early
    send = U.find_send(page, form)
    st["send"] = {k: send.get(k) for k in ("found", "text", "inside", "count", "aspnet")}
    st.setdefault("fixes", [])
    booking = _booking_press(floc, send)
    if booking:                                # BUG1: never pressed (a time slot / 'Book ...' is no Send button)
        return "failed", booking, False
    real = U.tick_real_required(page, form, st)          # CONV1: the REAL required consent box, not its stand-in
    if real:
        st["fixes"].append("before Send, ticked the real required box: " + ", ".join(real[:2]))
    if st.get("no_honest_answer"):
        # review A4: a required box that declares something or states a fact about us ('I confirm I am the property
        # owner and accept the privacy policy'): never ticked, so never pressed - skipped honestly (APP1 quiet skip)
        return "skipped", ("required fields we can't fill honestly: their form insists on ticking "
                           + ", ".join(f"'{x}'" for x in st["no_honest_answer"][:5])), False
    if not floc.evaluate(U.VALID_JS) or send.get("disabled"):
        ok, why, fixes = U.unblock_before_click(page, form, st, st.get("nudge_fields") or fields or [])
        st["fixes"] += fixes
        if not ok:
            _evidence(page, form, st)                  # CONV1: which boxes stop it (browser :invalid, their marks)
            return ("skipped" if st.get("no_honest_answer") else "failed"), why, False      # APP1: quiet skip
    done = U.answer_placeholders(page, form, st)       # Ray 01:42: no choice left on its placeholder before Send
    if done:
        st["fixes"].append("before Send, answered: " + ", ".join(done[:4]))
        page.wait_for_timeout(300)
    _fix_flagged(page, form, st, "before Send")
    held = _hold_values(page, form, st, "right before Send")    # Ray 05:02: read our answers once more
    if held:
        return "failed", held, False
    attempts = 0
    while True:
        B.hook_cf7(page)
        P.prepare(page, form)                  # note what appears next to the form after the click
        before = {"frame": form["frame"], "index": form["index"], "fields": fields or [], "url": page.url,
                  "texts": P.texts(page), "invalid": _invalid(page), "ours": st.get("ours") or "",
                  "targets": P.success_targets(page, form), "send_text": send.get("text") or ""}
        try:                                   # FORMS-SPEED: the frame we pressed Send in (P.new_page_says)
            before["form_frame"] = page.frames[form["frame"]]
        except Exception:
            before["form_frame"] = None
        before["state"] = B.judge_state(page, before["frame"], before["index"], before["fields"])
        st["before"] = before
        before["net"] = P.NetLog(page)          # what the site's server answers (summaries only, never bodies)
        before["net"].email = ((st.get("identity") or {}).get("email") or "").lower()
        before["net"].arm()
        if attempts and _booking_press(floc, send):       # a later try never presses a booking control either
            return "failed", _booking_press(floc, send), True
        st["clicked"] = True
        st.setdefault("t_click0", time.monotonic())      # SPEED1: the first press, for the per-step times
        _click(page, form, floc, send)
        before["t_click"] = time.monotonic()
        try:
            verdict = None
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline and not verdict:
                page.wait_for_timeout(700)
                B.settle(page, 3000)
                verdict = _judge(page, before)
            deadline = time.monotonic() + extra_s     # nothing clear yet: a little longer before calling it unconfirmed
            while time.monotonic() < deadline and not verdict:
                page.wait_for_timeout(1000)
                verdict = _judge(page, before)
            # still sending (Send greyed out, a spinner, or our request has no answer yet): wait for their server -
            # up to PENDING_WAIT_S while a request is out; 8 s at most while nothing has left the browser
            t_wait = time.monotonic()
            while not verdict and time.monotonic() < t_wait + PENDING_WAIT_S:
                out = before["net"].pending()
                if not (out or U.busy(page, form) or U.send_disabled(page, form)):
                    break
                if not out and not before["net"].any_posts() and time.monotonic() > t_wait + QUIET_GIVE_UP_S:
                    break
                page.wait_for_timeout(1000)
                verdict = _judge(page, before)
            if not verdict and not before["net"].any_posts() and page.url == before["url"] and not st.get("resubmitted") \
                    and send.get("found") and not before["net"].pending() and not U.send_disabled(page, form) \
                    and not U.busy(page, form) \
                    and not (st.get("send_watch") and st["send_watch"].ran(st.get("t_click0"))):   # review A3
                # nothing at all left the browser: the click may have missed their real submit (a JS-only button):
                # the form's own submit once (its checks still run). Nothing was sent, so nothing is sent twice.
                st["resubmitted"] = True
                try:
                    floc.evaluate(REQUEST_SUBMIT_JS)
                    st["fixes"].append("pressed Send again via the form's own submit (nothing had left the browser)")
                    deadline = time.monotonic() + RESUBMIT_WAIT_S
                    while not verdict and time.monotonic() < deadline:
                        page.wait_for_timeout(1000)
                        verdict = _judge(page, before)
                except Exception:
                    pass
            if not verdict:
                verdict = _grey_zone(page, before)
        finally:
            before["net"].detach()
        status, detail = verdict
        ran = st["send_watch"].ran(st.get("t_click0")) if st.get("send_watch") else ""
        if ran:
            # review A3: their own script ran a CAPTCHA when we pressed Send (an invisible reCAPTCHA made in their
            # submit handler, a token or challenge request): a CAPTCHA form after all. Never pressed again, never
            # counted as accepted (whatever their page then said), never retried (_process marks the form).
            st["captcha_ran"] = ran
            if status == "failed":
                return "failed", f"CAPTCHA refused: their CAPTCHA ran when we pressed Send ({ran}) - {detail}"[:300], True
            before["proof"] = {**(before.get("proof") or {"text": None, "net": ""}), "level": "unconfirmed"}
            return UNCONFIRMED, (f"CAPTCHA ran on Send ({ran}): not counted as accepted - their page: {detail}")[:300], True
        if status == "failed":
            _evidence(page, form, st, before)          # CONV1: which boxes they flag, where the requests went
        if st.get("their_words") and (status == UNCONFIRMED or (
                status == "failed" and detail.startswith("no confirmation and the form is unchanged"))) \
                and _still_showing(page, st["their_words"]):
            # CONV1 (live 16 Dec #730 coverahousing: 'Sorry, that didn't send. Please try again, or call ...'; we
            # answered a box and pressed again; nothing new appeared - reported as 'Send did nothing', OUR side, and
            # retried as an ordinary failure): their own words that the send failed are still showing and nothing says
            # otherwise (their server's 200 meant nothing the first time either), so the reason - and the route for
            # their side - is theirs, and it is no 'probably sent'
            before["error_words"] = st["their_words"]
            _proof(before, "failed", None, before["net"].evaluate() if hasattr(before["net"], "evaluate") else P.empty_net())
            status, detail = "failed", f"error or validation message: '{st['their_words']}' (still showing after we sent it again)"
        if status == "sent" and (before.get("proof") or {}).get("level") == "unconfirmed":     # BUG1 (P.with_carrier)
            status, detail = UNCONFIRMED, f"{detail}, but no request carried our message - not sure it arrived"
        comp = before.get("composer") or getattr(before["net"], "composer", None)
        if comp and status != "sent" and not _left_browser(before):
            # BUG2: Send only opened an email program / WhatsApp and nothing went to any server: it can never reach
            # their site this way - no retype, no second press, no 'form unchanged' (our side) report
            st["composer"] = comp
            st["composer_why"] = before.get("composer_why") or ""
            return "failed", composer_detail(comp[0], st["composer_why"]), True
        nl = before["net"]
        if status == "failed" and hasattr(nl, "missing_ours") and nl.missing_ours() and not nl.evaluate()["accepted"]:
            if not st.get("retyped"):
                # INV1 (live 15 Dec, samsonhousing): their app sent its request without our details - it never took
                # the boxes' values into its own state. Type them again key by key (as a person does), send once more.
                st["retyped"] = True
                typed = _retype(page, form, st)
                if typed:
                    st["fixes"].append("their app hadn't received our details: typed them key by key: " + ", ".join(typed[:5]))
                    attempts += 1
                    send = U.find_send(page, form)
                    continue
            detail = f"the site's app didn't receive our details ({detail})"[:300]
        elif status == "failed" and not st.get("retyped") and hasattr(nl, "any_posts") and not nl.any_posts() \
                and page.url == before["url"] and re.search(r"nothing was sent|form is unchanged", detail) \
                and not st.get("flagged_left") and not before.get("field_errs"):
            # INV1 (live 15 Dec, bank-bridge / Box Fresh / Apartments4All): every box filled, no error, nothing sent -
            # an app that never took our values. Type them key by key, as a person does, and press Send once more
            st["retyped"] = True
            typed = _retype(page, form, st)
            if typed:
                st["fixes"].append("nothing had left the browser: typed our details key by key: " + ", ".join(typed[:5]))
                attempts += 1
                send = U.find_send(page, form)
                continue
        if status != "failed" or attempts >= 2 or detail.startswith("CAPTCHA refused") or page.url != before["url"] \
                or before["net"].evaluate()["accepted"]:
            return status, detail, True
        emptied = _emptied_after_send(page, before)
        if emptied:
            # BUG2 (live 15 Dec, A G Richards, block manager): 'Thank you! Form submitted successfully.', their page
            # emptied the form, then flagged the empty boxes ('This field is required') - and the bot refilled them and
            # pressed Send again. A form their page emptied after our request went out is never refilled or resent.
            return emptied
        words = before.get("error_words") or ""
        if words and not before.get("field_errs") and (U.TRY_AGAIN.search(words) or U.MAIL_BROKEN.search(words)):
            st.setdefault("their_words", words[:100])        # CONV1: their page said the send itself failed
        fix = U.fix_after_error(page, form, st, before.get("error_words") or detail)
        if not fix:
            if detail.startswith(("error or validation message", "error shown", "no confirmation and the form")):
                detail = U.with_empty(detail, page, form)[:300]
            return status, detail, True
        st["fixes"].append(f"after '{(before.get('error_words') or detail)[:50]}': {fix}")
        attempts += 1
        send = U.find_send(page, form)
        if send.get("disabled") and not U.unblock_before_click(page, form, st, st.get("nudge_fields") or fields or [])[0]:
            return status, detail, True


# ---------------------------------------------------------------- multi-step forms
def _next_step(page, form: dict, st: dict) -> tuple[bool, str]:
    """Press the form's Next / Continue and wait for its next page (other boxes showing, or a new page loaded).
    Stuck (the page's own check stopped it): answer the boxes still empty from our data, tick what is allowed, and
    try once more. -> (moved?, why not in plain words)."""
    before = B.step_signature(page, form["frame"], form["index"])
    url0 = page.url
    for attempt in range(2):
        if not B.click_next(page, form["frame"], form["index"]):
            return False, "its Next button couldn't be pressed"
        for _ in range(10):
            if B.step_signature(page, form["frame"], form["index"]) != before or page.url != url0:
                return True, ""
            page.wait_for_timeout(400)
        if attempt:
            break
        fixed = U.fill_empty(page, form, st) + U.answer_groups(page, form, st)
        t = U.tick_privacy(page, form, st)
        if t:
            fixed.append(f"ticked '{t}'")
        U.nudge(page, form, st.get("nudge_fields") or [])
        if not fixed:
            break
        st.setdefault("fixes", []).append("next page: " + ", ".join(fixed[:3]))
    bad = U.invalid_fields(page, form)
    return False, (("their check stopped it: " + U.describe(bad)) if bad else
                   U.with_empty("nothing changed after Next", page, form))[:160]


# ---------------------------------------------------------------- when their side is the problem (live 15 Dec)
def _utc_in(ctx, minutes: float) -> str:
    return (ctx.now().astimezone(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")


def _retry_at(ctx, fid: int, minutes: float, why: str) -> None:
    """One more try for this firm later (even later today): release_due_retries frees it once the time has come."""
    ctx.db.kv_set(f"form_retry_at:{fid}", _utc_in(ctx, minutes))
    ctx.db.log_event("form_retry_scheduled", fid, "forms", {"in_minutes": int(minutes), "why": why[:120]})


def release_due_retries(ctx) -> int:
    """Firms whose scheduled retry time has come lose today's 'tried' mark, so pick_firms takes them again."""
    now = _utc(ctx)
    rows = ctx.db.all("SELECT key, value FROM kv WHERE key LIKE 'form_retry_at:%' AND value <= ?", (now,))
    for r in rows:
        fid = r["key"].split(":", 1)[1]
        for key in (f"form_try:{fid}", f"form_dry:{fid}", r["key"]):
            ctx.db.execute("DELETE FROM kv WHERE key=?", (key,))
    return len(rows)


def _firm_base(firm) -> str:
    host = firm["domain"] or urlparse(firm["website"] or "").hostname or ""
    return P.base_domain(host)


def own_emails(firm, text: str) -> list[str]:
    """Addresses on the firm's own domain named in their error text / page (never anyone else's)."""
    base = _firm_base(firm)
    out = []
    for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text or ""):
        e = e.strip(".").lower()
        if base and P.base_domain(e.split("@", 1)[1]) == base and e not in out:
            out.append(e)
    return out[:3]


def _add_contacts(ctx, firm, emails: list[str], url: str) -> None:
    from leadbot.checker.check import _store
    for e in emails:
        if ctx.db.is_suppressed("email", e):
            continue
        try:
            _store(ctx.db, firm["id"], e, url, "form_error", True)
            if ctx.db.scalar("SELECT mx_ok FROM contacts WHERE email=?", (e,)) is None:
                mx = ctx.db.scalar("SELECT MAX(mx_ok) FROM contacts c WHERE c.firm_id=? AND c.email LIKE ?",
                                   (firm["id"], "%@" + e.split("@", 1)[1]))
                if mx is None:
                    from leadbot.checker import apis
                    r = apis.mx_lookup(e.split("@", 1)[1])
                    mx = None if r is None else int(r)
                ctx.db.execute("UPDATE contacts SET mx_ok=? WHERE email=?", (mx, e))
        except Exception as ex:       # never stops the run
            log.warning("could not store %s for firm %s: %s", e, firm["id"], ex)


def _reroute(ctx, firm, notes: dict, rotation: bool, why: str, hand: bool, emails=(), url: str = "",
             mid: int | None = None) -> str:
    """The bot can't send this form (their firewall says no, their mail is broken, it keeps erroring): it is never
    tried again by the bot, and nobody is moved to email automatically (Ray 16 Dec 00:13: no extra load on sales@).
    hand=True: Ray's 'send by hand' list (by_hand.py: firm, link, the ready message, why) - channel 'ray'. Else the
    form is marked broken (channel 'none'). A rotation firm just leaves the bot's form rotation.
    Addresses on their own domain named in their error text are kept as contacts (for Ray; nothing is sent).
    -> 'hand' | 'none' | 'rotation' | 'rotation_hand'."""
    from . import by_hand
    fid = firm["id"]
    if hand and not by_hand.enabled(ctx.limits):     # Ray 16 Dec 04:04 Tbilisi: no send-by-hand list
        hand = False
    if emails:
        _add_contacts(ctx, firm, list(emails), url or firm["form_url"] or "")
    store_notes(ctx, fid, {**(notes or {}), "usable": False, "form_problem": why})
    ctx.db.kv_set(f"form_retry:{fid}", "0")
    if hand:
        by_hand.add(ctx, firm, why, url or firm["form_url"], mid, emails)
    if rotation:
        ctx.db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (fid,))
        to = "rotation_hand" if hand else "rotation"
    else:
        to = "hand" if hand else "none"
        ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?",
                       ("ray" if hand else "none", fid))
    ctx.db.log_event("form_rerouted", fid, "forms", {"why": why, "to": to, "emails": list(emails)[:3]})
    return to


def _mailto_route(ctx, firm, notes: dict, rotation: bool, why: str, emails=(), url: str = "",
                  mid: int | None = None) -> str:
    """A 'form' that only opens an email program / WhatsApp (found before the click or at Send): the same normal
    no-form route as a mailto form found at check time (checker/check.py: Ray 16 Dec 04:04, decided by the lead for
    BUG2) - Ray's 'send by hand' list while that is on; otherwise the email lane when the firm has an address that
    passes the checks (contact_sendable; the email lane's own limits and gates apply), else no channel. A rotation
    firm only leaves the form rotation. -> 'hand' | 'email' | 'none' | 'rotation' | 'rotation_hand'."""
    from . import by_hand
    if rotation or by_hand.enabled(ctx.limits):
        return _reroute(ctx, firm, notes, rotation, why, True, emails, url, mid)
    to = _reroute(ctx, firm, notes, rotation, why, False, emails, url, mid)      # form marked unusable, channel none
    _refresh_stale_mx(ctx, firm["id"])
    try:
        from leadbot.checker.check import contact_sendable
        ok = [c for c in ctx.db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 ORDER BY is_generic, id",
                                    (firm["id"],)) if contact_sendable(ctx, c)]
    except Exception as e:                     # never stops the run: no address -> no channel, as before
        log.warning("mailto route for firm %s: %s", firm["id"], e)
        ok = []
    if not ok:
        return to
    ctx.db.execute("UPDATE firms SET channel='email', updated_at=datetime('now') WHERE id=?", (firm["id"],))
    ctx.db.log_event("form_mailto_to_email", firm["id"], "forms",
                     {"why": why[:80], "address": ok[0]["email"].split("@")[0] + "@…"})
    return "email"


MX_STALE_DAYS = 1


def _refresh_stale_mx(ctx, fid: int) -> None:
    """Live 16 Dec (crestgrovelennox): an address stored with 'no mail server' (mx_ok=0) stops the mailto route for
    good, though a DNS answer can be a one-off. When that answer is more than a day old: ONE fresh MX lookup per
    domain (DNS only, nothing sent; at most once a day per domain, kv mx_refresh:<domain>) before the normal address
    checks decide. A domain that now takes mail -> mx_ok=1; no answer / DNS trouble -> the stored 0 stands."""
    try:
        rows = ctx.db.all("SELECT id, email FROM contacts WHERE firm_id=? AND dead=0 AND mx_ok=0 AND "
                          "COALESCE(verified_at, created_at) <= datetime('now', ?)", (fid, f"-{MX_STALE_DAYS} days"))
        if not rows:
            return
        from leadbot.checker import apis
        now = ctx.now().astimezone(timezone.utc).replace(tzinfo=None)
        since = (now - timedelta(days=MX_STALE_DAYS)).isoformat(" ", "seconds")
        seen: dict[str, bool | None] = {}
        for r in rows:
            dom = (r["email"] or "").rsplit("@", 1)[-1].lower()
            if not dom:
                continue
            if dom not in seen:
                key = f"mx_refresh:{dom}"
                last = ctx.db.kv_get(key) or ""
                if last > since:
                    seen[dom] = None               # looked at within the day: the stored answer stands
                else:
                    apis._MX.pop(dom, None)        # the process cache would hand back the old answer
                    seen[dom] = apis.mx_lookup(dom)
                    ctx.db.kv_set(key, now.isoformat(" ", "seconds"))
                    ctx.db.log_event("mx_refreshed", fid, "forms", {"domain": dom, "mx": seen[dom]})
            if seen[dom] is True:
                ctx.db.execute("UPDATE contacts SET mx_ok=1 WHERE id=?", (r["id"],))
    except Exception as e:                         # noqa: BLE001 - extra, never stops the route
        log.warning("stale MX for firm %s: %s", fid, e)


# a thank-you on their page with no request leaving the browser (see _after_failure: never tried again)
NOT_CONNECTED_PREFIX = "nothing was sent: their page showed a thank-you"
SOURCE_SHOWN_PREFIX = "their website is broken: its form program showed as text"    # FORMS-SPEED (_judge)
LANE = {"hand": "put on your 'send by hand' list", "none": "their form is marked broken",
        "email": "moved to the email lane (their address passed the checks; normal email limits)",
        "rotation": "taken out of the bot's form rotation",
        "rotation_hand": "taken out of the bot's rotation and put on your 'send by hand' list"}


def _after_failure(ctx, firm, notes: dict, page, state: dict, detail: str, rotation: bool,
                   stats: dict | None, mid: int | None = None) -> str | None:
    """A send that didn't go, where the cause is on THEIR side: never evaded, only routed. -> the plain reason
    for Ray (and the message row), or None for an ordinary failure (one more try another day)."""
    fid = firm["id"]
    before = state.get("before") or {}
    comp = state.get("composer")
    if comp:
        # BUG2: Send only opens an email program / WhatsApp on the visitor's device: like a mailto form found before
        # the click (above in _process) - never pressed again, the same route; the address it opens, when it is on
        # their own domain, is kept as a contact (nothing is sent to it from here)
        url = (notes or {}).get("form_url") or firm["form_url"] or ""
        emails = own_emails(firm, comp[1] or (notes or {}).get("mailto_to") or "")   # the link it opened, else the
                                                                                     # form's own mailto: address
        why = ("their form only opens WhatsApp on the visitor's phone; nothing goes to their website"
               if comp[0] == "whatsapp" else "this form only opens an email program; nothing goes to their server")
        to = _mailto_route(ctx, firm, {**(notes or {}), "mailto_form": True, "mailto": True, "composer": comp[0]},
                           rotation, why, emails, url, mid)
        _note_blockers(ctx, fid, ["mailto_form"], stats)
        return (composer_detail(comp[0], state.get("composer_why") or "") + " – " + LANE[to]
                + (f" (their address: {emails[0]})" if emails else ""))[:300]
    if (detail or "").startswith(NOT_CONNECTED_PREFIX):
        # CONV1 (live 15-16 Dec ejstewartproperties, snedition, ainsleywilmot, goldlandsurveyors, krisleakdetection: 5
        # in 48 h, each pressed again via the form's own submit and retyped): their page shows a thank-you while no
        # request leaves the browser. Another day gives the same page - and if their form does send in some way the
        # browser can't show us, a second try would send them our message twice. Never tried again; their side.
        url = (notes or {}).get("form_url") or firm["form_url"] or ""
        to = _reroute(ctx, firm, notes, rotation, "their form shows a thank-you but sends nothing", False, url=url,
                      mid=mid)                      # nothing for Ray to do by hand
        _note_blockers(ctx, fid, ["not_connected"], stats)
        return (f"{detail} – not tried again; {LANE[to]}")[:300]
    if (detail or "").startswith(SOURCE_SHOWN_PREFIX):
        # FORMS-SPEED 17 Dec (live #1093 askestates): their server showed its form program as plain text instead of
        # running it - nothing was delivered, and another day gives the same page. Their side; never tried again.
        url = (notes or {}).get("form_url") or firm["form_url"] or ""
        to = _reroute(ctx, firm, notes, rotation, "their form's program shows as text (broken)", False, url=url,
                      mid=mid)
        _note_blockers(ctx, fid, ["server_error"], stats)
        return (f"{detail} – not tried again; {LANE[to]}")[:300]
    try:
        net = before["net"].evaluate() if before.get("net") else P.empty_net()
    except Exception:
        net = P.empty_net()
    try:
        after = P.texts(page)
    except Exception:
        after = {"all": "", "near": "", "added": ""}
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    words = " ".join((detail or "", before.get("error_words") or "", net.get("summary") or ""))
    new_text = after.get("added") or ""
    url = (notes or {}).get("form_url") or firm["form_url"] or ""
    near = after.get("near") or ""
    if U.MAIL_BROKEN.search(words) or U.MAIL_BROKEN.search(near):
        emails = own_emails(firm, words + " " + new_text + " " + (after.get("near") or ""))
        to = _reroute(ctx, firm, notes, rotation, "their website's email is broken", True, emails, url, mid)
        _note_blockers(ctx, fid, ["mail_broken"], stats)
        return ("their website's email is broken, so the message never reached them – " + LANE[to]
                + (f" (their address: {emails[0]})" if emails else ""))
    case = P.http_case(net)
    waf = bool(U.WAF.search(title) or U.WAF.search(after.get("all") or "")) and \
        not U.WAF.search((before.get("texts") or {}).get("all") or "")
    retry_words = U.TRY_AGAIN.search(before.get("error_words") or "") if not case else None
    if (case and case[0] == "stale") or (not case and U.STALE.search(words + " " + new_text)) or retry_words:
        if case:
            what = f"HTTP {case[1]}" + (f": {case[2]}" if case[2] else "")
        else:
            what = f"'{(before.get('error_words') or 'refresh the page')[:60]}'"
        if ctx.db.kv_get(f"form_fresh:{fid}") in ("1", "used"):
            ctx.db.kv_set(f"form_fresh:{fid}", "used")
            to = _reroute(ctx, firm, notes, rotation, f"refused again on a fresh page ({what})", True, url=url, mid=mid)
            _note_blockers(ctx, fid, ["stale_page"], stats)
            return f"their form refused it again on a freshly loaded page ({what}) – {LANE[to]}"
        ctx.db.kv_set(f"form_fresh:{fid}", "1")
        _retry_at(ctx, fid, 15, f"stale page ({what})")
        _note_blockers(ctx, fid, ["stale_page"], stats)
        prov = re.search(r"error shown: ([A-Za-z0-9_-]+):", detail or "")      # keep the form tool's name (Ray's
        tag = f" ({prov.group(1)})" if prov else ""                              # proof list shows which tool said it)
        return (f"their form said {what}{tag} – one more try on a freshly loaded page in 15 minutes" if retry_words
                else f"their page had gone stale ({what}){tag} – one more try on a freshly loaded page in 15 minutes")
    if (case and case[0] == "firewall") or waf:
        what = f"HTTP {case[1]}" if case else "a block page"
        to = _reroute(ctx, firm, notes, rotation, f"their firewall turned the form away ({what})", True, url=url,
                      mid=mid)
        _note_blockers(ctx, fid, ["firewall"], stats)
        return f"their site's firewall turned the form away ({what}) – we never try to get round it; {LANE[to]}"
    if case and case[0] == "server_error":
        if ctx.db.kv_get(f"form_5xx:{fid}") == "1":
            ctx.db.kv_set(f"form_5xx:{fid}", "2")
            to = _reroute(ctx, firm, notes, rotation, f"their site errored twice (HTTP {case[1]})", True, url=url,
                          mid=mid)                                # 5xx twice: Ray's 'send by hand' list (brief)
            _note_blockers(ctx, fid, ["server_error"], stats)
            return f"their site had an error again (HTTP {case[1]}): their form looks broken – {LANE[to]}"
        hours = float(ctx.limits.get("forms", "server_error_retry_hours", default=6) or 6)
        ctx.db.kv_set(f"form_5xx:{fid}", "1")
        _retry_at(ctx, fid, hours * 60, f"their site had an error (HTTP {case[1]})")
        _note_blockers(ctx, fid, ["server_error"], stats)
        return (f"their site had an error (HTTP {case[1]}), so we can't tell whether it arrived – one more try "
                f"in {hours:g} hours")
    return None


def _process(ctx, session, browser, firm, sleep, stats: dict | None = None, worker: int = 0) -> str:
    """One firm, start to finish. Hard time limits (watchdog) around everything except pacing. Never raises."""
    fid = firm["id"]
    t0 = t_claim = time.monotonic()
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
    wd = wd2 = wd3 = None
    # Pacing BEFORE the page loads (live 15 Dec: 'Please refresh the page and try again', expired WordPress nonces):
    # the form is loaded fresh, filled and sent within seconds, never minutes later.
    until = _pace_target(ctx, worker)          # one draw per firm: the look after filling uses the same target
    if not _pace(ctx, sleep, worker, until):
        ctx.db.execute("DELETE FROM kv WHERE key=? AND value=?", (f"{_attempt_key(ctx)}{fid}", ctx.now().date().isoformat()))
        return _skip(ctx, firm, "stopped while pacing (paused or window closed)", channel=None)
    t0 = time.monotonic()
    try:
        with B.Watchdog(session, FORM_BUDGET_S + GRACE_S) as wd:
            page = B.new_page(browser)
            notes, form, plan = inspect_page(ctx, firm, page, t0 + FORM_BUDGET_S)
            t_loaded = t_open = time.monotonic()        # loaded and read: the dwell / staleness clocks start
            if wd.fired:
                raise TimeoutError("time limit hit while loading the site")
            if stats is not None:
                stats["forms_found"] += bool(notes.get("has_form"))
            if notes.get("transient"):     # a bad day: keep the checker's good notes (and the form lead) as they are
                return _transient(ctx, firm, notes.get("reason", "site not loading"), rotation)
            store_notes(ctx, fid, notes)
            if _captcha_before(ctx, fid, notes):      # review A3: its CAPTCHA ran on Send before
                notes = {**notes, "captcha": True, "usable": False,
                         "captcha_signals": list(dict.fromkeys(list(notes.get("captcha_signals") or [])
                                                               + ["ran on Send before"]))[:8]}
            if notes.get("booking_form"):
                # BUG1 (live 15 Dec #327: a valuation booked at our address): a form that books or requests something
                # real is never filled, never pressed, never sent to Ray's CAPTCHA queue - the site's general form or none
                return _permanent(ctx, firm, f"{notes['booking_form']} - the bot never books or requests anything",
                                  rotation)
            to_ray = captcha_to_ray(ctx)
            if notes.get("captcha") and not to_ray:
                _note_blockers(ctx, fid, ["captcha"], stats)
                return _skip_captcha(ctx, firm, notes, [], None, "inspection")
            if notes.get("mailto_form"):
                # INV1 (live 15 Dec, mlpropertyconsulting): Send only opens the visitor's email program - nothing goes to
                # their server. Never pressed; the normal no-form route (Ray 04:04: email when the address passes)
                why = "this form only opens an email program; nothing goes to their server"
                to = _mailto_route(ctx, firm, {**notes, "mailto": True}, rotation, why,
                                   own_emails(firm, notes.get("mailto_to") or ""),   # the address the form opens
                                   url=notes.get("form_url") or firm["form_url"] or "")
                ctx.db.log_event("form_skipped", fid, "forms", {"reason": why, "to": to})
                return "skipped"
            skip = _skip_reason(notes)
            if skip:
                cats = _page_blockers(notes)
                for c in [c for c in cats if c in QUIET_SKIPS]:
                    _note_skipped(ctx, fid, c, stats)       # Ray 04:30: ignored quietly, not a blocker
                _note_blockers(ctx, fid, [c for c in cats if c not in QUIET_SKIPS], stats)
                return _permanent(ctx, firm, skip, rotation)
            from . import prefilter as _pf
            if form is not None and _pf.wix_on(ctx) and _pf.wix_live(page, form):
                # CONV1 (live 7 days: Wix forms accepted 1 of ~40 tries; 29 ended in Wix's own 'Verification - Please
                # confirm you're human' after Send - a CAPTCHA, never solved or got round): never filled or pressed, no
                # attempt used; the normal route of a CAPTCHA form (email when an address passes the checks, else none)
                to = _pf.route_wix(ctx, firm, notes)
                _note_blockers(ctx, fid, ["captcha"], stats)
                ctx.db.log_event("form_skipped", fid, "forms", {"reason": _pf.WIX_WHY, "captcha": True, "where": "wix",
                                                                "to": to})
                return "skipped_captcha"
            allow = tick_allow(ctx)
            consents = consents_on(ctx)
            if notes["tickbox"] and allow is not True and not notes["captcha"]:
                return _skip_tick(ctx, firm, notes, allow, stats)
            ray_kind = "captcha_form" if notes["captcha"] else None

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
            subject = SUBJECT                  # the message's own subject only where the writer sets FORM subjects
            try:                               # (IMP2c's writer.form_subject); older writers stored an email subject
                from leadbot.outreach_mail import writer as _w
                if hasattr(_w, "form_subject") and "subject" in msg.keys() and msg["subject"]:
                    subject = msg["subject"]
            except Exception:
                pass

            if ray_kind:   # never solve, bypass or outsource a CAPTCHA; Ray decides on tick boxes
                what = "CAPTCHA form" if ray_kind == "captcha_form" else f"Tick box form ('{notes['tickbox_label'][:60]}')"
                ctx.db.queue_for_ray(ray_kind, f"{what}: {firm['name']}",
                                     f"Form: {url}\nSubject: {subject}\n\n{body}", url=url, firm_id=fid)
                if not rotation:
                    ctx.db.execute("UPDATE firms SET channel='ray', updated_at=datetime('now') WHERE id=?", (fid,))
                ctx.db.log_event("form_queued_for_ray", fid, "forms", {"kind": ray_kind, "message_id": mid})
                return "queued_captcha" if ray_kind == "captcha_form" else "queued_tickbox"

            ident = ctx.limits.get("identity", default={}) or {}
            values = {"name": ident["form_name"], "first_name": ident["form_name"], "last_name": ident.get("form_last_name", ""),
                      "company": ident["form_company"], "email": ident["form_email"], "phone": ident["form_phone"],
                      "phone_digits": re.sub(r"\D", "", ident["form_phone"]), "subject": subject, "message": body,
                      "website": "https://constfix.co.uk", "job_title": "Manager"}
            never = [n.lower().replace(" ", "") for n in ident.get("never_use", ())]
            if any(n in v.lower().replace(" ", "") for v in values.values() for n in never):
                return _skip(ctx, firm, "identity would use a forbidden address or number", channel=None)
            if ctx.limits.get("forms", "waf_safe_wording", default=True):    # INV4: no injection look-alikes
                values["message"] = W.waf_safe(values["message"])
            from . import reword as _rw                     # Ray 16 Dec 04:12: their firewall refused our wording once
            if _rw.uses_minimal(ctx, fid):                 # Ray 04:51: the plain version was refused too
                values["message"] = W.minimal(values["message"])
            elif _rw.uses_plain(ctx, fid):
                values["message"] = W.plain(values["message"])
            fitted, why = _fit_fields(values, plan)
            if fitted is None:
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (why, mid))
                _note_blockers(ctx, fid, ["message_box" if why.startswith("message") else "field_length"], stats)
                return _permanent(ctx, firm, why, rotation)
            values = fitted

            consent = B.dismiss_consent(page)          # reject / necessary-only, never accept
            if consent:
                ctx.db.log_event("form_cookie_banner", fid, "forms", {"clicked": consent[:60]})
            try:                                       # CONV1: a phone country picker not on the UK (wfs +49)
                uk = U.uk_phone_country(page, form, state)
                if uk:
                    state.setdefault("fixes", []).append("phone country set to United Kingdom (" + ", ".join(uk) + ")")
            except Exception:
                log.exception("phone country picker")
            state["initial"] = F.snapshot(page, form)  # CONV1 evidence: their own values, before we answer anything
            redrawn = _fill(page, plan, values, tick=allow is True)
            if redrawn:                                # APP1: noted with the send (fixes), decides nothing
                state.setdefault("fixes", []).extend(redrawn[:3])
            state.update(phone=ident.get("form_phone", ""), allow_tick=allow, consents=consents,
                         signup=bool(notes.get("signup_form")), form_age=ident.get("form_age"), identity_cfg=ident,
                         req_marketing=marketing_required_on(ctx),
                         identity={"name": values["name"], "first_name": values["first_name"],
                                   "last_name": values["last_name"], "email": values["email"], "phone": values["phone"],
                                   "company": values["company"], "message": values["message"],
                                   "subject": values["subject"]},
                         nudge_fields=[st["i"] for st in plan if st["act"] in ("fill", "select")],
                         phone_fields=[st["i"] for st in plan if st["act"] == "fill" and st.get("role") == "phone"],
                         # INV1: each box's own rules (pattern, placeholder, validator hints) and what we put in it,
                         # so a box the site flags can go in its next allowed format (fieldfmt.refit)
                         field_info={str(f["i"]): f for f in form.get("fields") or [] if "i" in f},
                         roles={str(st["i"]): st.get("role") for st in plan if st["act"] == "fill" and st.get("role")},
                         typed=_typed(plan, values, form),        # BUG2: what each box should still hold at Send
                         ours=values["message"], tenant_form=bool(notes.get("tenant_form")),
                         choice_ticks=[st["i"] for st in plan if st["act"] == "choice_tick"],
                         answered=[str(st["i"]) for st in plan])        # CONV1 evidence: the boxes we answered
            _widgets(page, form, state, plan)          # Ray 04:33: styled lists ('Region') on their placeholder
            plan_all = list(plan)
            message_done = any(st.get("role") == "message" for st in plan)
            step_no = 1
            while step_no < 6:                         # multi-step forms: fill each page, then Next / Continue
                if time.monotonic() > t0 + FORM_BUDGET_S:
                    raise TimeoutError("time limit hit on a multi-step form")
                nxt = B.find_next(page, form["frame"], form["index"])
                if not nxt:
                    break
                if message_done and not re.match(r"next\b", nxt.get("text") or "", re.I) and not nxt.get("more"):
                    break          # a 'Continue' after our message with nothing left to show is their Send button
                moved, why = _next_step(page, form, state)
                if not moved:
                    reason = f"multi-step form: page {step_no} wouldn't move on ({why})"
                    ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (reason[:300], mid))
                    _note_blockers(ctx, fid, ["multi_step_stuck"], stats)
                    return _transient(ctx, firm, reason, rotation)
                step_no += 1
                info2 = B.analyse(page)
                form2 = next((x for x in info2["forms"] if x["frame"] == form["frame"] and x["index"] == form["index"]
                              and x["vis"]), None) or pick_form(info2["forms"])
                if form2 is None:
                    if message_done:            # the form went away after 'Next': it may have gone - never again
                        state["clicked"] = True
                        raise RuntimeError("the form went away after its 'Next' button")
                    break
                try:                                   # per-form CAPTCHA verdict (agent 5)
                    info2["captcha_form"] = CAP.classify_live(page, form2)
                except Exception:
                    info2.pop("captcha_form", None)
                notes2, plan2 = classify(info2, form2, dict(ident), consents=consents,
                                         req_marketing=state.get("req_marketing", False))
                where = f"step {step_no}"
                if notes2["captcha"]:                  # a later page has a CAPTCHA: Ray's CAPTCHA queue
                    _note_blockers(ctx, fid, ["captcha"], stats)
                    return _skip_captcha(ctx, firm, notes, notes2["captcha_signals"], mid, where)
                skip2 = _skip_reason(notes2)           # bank / tax / ID / password / sign-up on a later page: never
                if skip2:
                    ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (skip2, mid))
                    _note_blockers(ctx, fid, _page_blockers(notes2), stats)
                    return _permanent(ctx, firm, f"{where}: {skip2}", rotation)
                if notes2["tickbox"] and allow is not True:
                    return _skip_tick(ctx, firm, notes2, allow, stats, mid)
                fitted2, why2 = _fit_fields(values, plan2)
                if fitted2 is None:
                    ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (why2, mid))
                    _note_blockers(ctx, fid, ["message_box" if why2.startswith("message") else "field_length"], stats)
                    return _permanent(ctx, firm, f"{where}: {why2}", rotation)
                values = fitted2
                form = form2
                state.setdefault("initial", []).extend(F.snapshot(page, form))
                state.setdefault("answered", []).extend(str(st["i"]) for st in plan2)
                redrawn = _fill(page, plan2, values, tick=allow is True)
                if redrawn:
                    state.setdefault("fixes", []).extend(redrawn[:3])
                _widgets(page, form, state, plan2)
                plan_all += plan2
                state["signup"] = state["signup"] or bool(notes2.get("signup_form"))
                state["nudge_fields"] = [st["i"] for st in plan2 if st["act"] in ("fill", "select")]
                state["phone_fields"] = [st["i"] for st in plan2 if st["act"] == "fill" and st.get("role") == "phone"]
                state["typed"] = _typed(plan2, values, form2)    # the boxes of the page Send is on
                state["roles"] = {**(state.get("roles") or {}),
                                  **{str(st["i"]): st.get("role") for st in plan2 if st["act"] == "fill" and st.get("role")}}
                message_done |= any(st.get("role") == "message" for st in plan2)
            if not message_done:
                # Ray 16 Dec 04:30 ('no box for our message if not ignore'): skipped quietly - nothing pressed, not a
                # failure, shown apart on the card ('skipped: no message box')
                reason = ("skipped: multi-step form, the last page had no box for our message" if step_no > 1
                          else "skipped: no box for our message on this form")
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?", (reason, mid))
                _note_skipped(ctx, fid, "no_message_box", stats)
                return _permanent(ctx, firm, reason, rotation)
            plan = plan_all
            if values["message"] != body:              # record exactly what goes into the form
                ctx.db.execute("UPDATE messages SET body=? WHERE id=?", (values["message"], mid))
                ctx.db.log_event("form_message_shortened", fid, "forms",
                                 {"from_chars": len(body), "to_chars": len(values["message"])})
            late = CAP.live_signals(page, form)        # CAPTCHAs often load late (on focus / after typing); per form
            if late:
                _note_blockers(ctx, fid, ["captcha"], stats)
                return _skip_captcha(ctx, firm, notes, late, mid, "after filling")
            filled = _shot(ctx, page, firm, "filled", form=form)
            from . import ack_predict as _ackp      # INV3: will they auto-reply? Written down only, decides nothing
            _ackp.before_click(ctx, page, form, plan, firm, mid)
            if ctx.dry_run:
                ctx.db.execute("UPDATE messages SET status='dry_run', screenshot_path=? WHERE id=?", (filled, mid))
                ctx.db.log_event("form_dry_run", fid, "forms",
                                 {"message_id": mid, "url": url, "kind": kind, "secs": round(time.monotonic() - t0, 1),
                                  "auto_answered": _auto_answered(plan),
                                  "steps": _steps(t_claim, t0, t_loaded, time.monotonic())})
                return "dry_run"

        t_filled = time.monotonic()
        # pacing (gap since this worker's last send), then the dwell (the page open ~20-35 s, like a person): the
        # two waits overlap, so the dwell only adds time when the pacing wait was shorter
        if not _pace(ctx, sleep, worker, until) or not _dwell(ctx, sleep, t_open, _dwell_target(ctx)):
            ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                           ("stopped while pacing", mid))
            return _skip(ctx, firm, "stopped while pacing (paused or window closed)", channel=None)
        dwell_s = round(time.monotonic() - t_open, 1)
        tok_wait = float(ctx.limits.get("forms", "hidden_token_wait_seconds", default=8) or 0)
        with B.Watchdog(session, tok_wait + GRACE_S) as wd3:
            tok_seen, tok_empty = _token_check(ctx, page, form)
        if tok_empty:          # the site's own script never filled its check field: it would likely bin the message
            action = str(ctx.limits.get("forms", "empty_token_action", default="retry")).lower()
            retry = action == "retry" and ctx.db.kv_get(f"form_retry:{fid}") != "1"
            ctx.db.log_event("form_token_empty", fid, "forms", {"message_id": mid, "url": url, "fields": tok_empty[:6],
                                                                "action": "retry another day" if retry else "sent anyway"})
            if retry:          # once: another day the site's script may load. The second time it goes, flagged.
                why = f"the site's own hidden check field stayed empty ({', '.join(tok_empty[:3])})"
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                               (f"not sent: {why}"[:300], mid))
                return _transient(ctx, firm, why, rotation)
        t1 = time.monotonic()
        with B.Watchdog(session, SUBMIT_BUDGET_S + GRACE_S) as wd2:
            late = CAP.live_signals(page, form)        # last look, right before the click (only OUR form's CAPTCHA)
            if late:
                _note_blockers(ctx, fid, ["captcha"], stats)
                return _skip_captcha(ctx, firm, notes, late, mid, "before submit")
            if time.monotonic() - t_loaded > STALE_AFTER_S:   # a page this old may carry an expired nonce: no click
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                               ("not sent: the page had been open too long (would be stale); fresh try soon", mid))
                _retry_at(ctx, fid, 10, "page open too long before the click")
                return _skip(ctx, firm, "page open too long before the click (fresh try in 10 minutes)", channel=None)
            # written down BEFORE the click: if the bot dies between the click and the result, the next run
            # finds this 'sending' row and counts it as contacted instead of sending the form again. Only while
            # today's cap has room (another worker may have filled it since this run started): else no click.
            if not _reserve_send(ctx, mid):
                ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=? AND status='drafted'",
                               ("daily forms cap reached", mid))
                return _skip(ctx, firm, "daily forms cap reached (stopped before the click)", channel=None)
            fields = [st["i"] for st in plan if st["act"] == "fill" and st["frame"] == form["frame"]]
            state.update(nudge_fields=[st["i"] for st in plan if st["act"] in ("fill", "select")
                                       and st["frame"] == form["frame"]],
                         phone_fields=[st["i"] for st in plan if st["act"] == "fill" and st.get("role") == "phone"
                                       and st["frame"] == form["frame"]])
            main_s, extra_s = P.wait_s(SUBMIT_BUDGET_S)
            state["send_watch"] = CAP.SendWatch(page, form)    # review A3: a CAPTCHA that only runs on Send
            try:
                status, detail, submitted = _submit(page, form, wait_s=main_s, state=state, fields=fields,
                                                    extra_s=extra_s)
            finally:
                state.pop("send_watch").stop()
            t_result = time.monotonic()
            if status == "skipped" and not submitted:
                # APP1: a required question with no honest answer (their form insists): left alone quietly, never
                # pressed, not a failure and not retried (it won't change); what we tried is kept with the event
                ctx.db.execute("UPDATE messages SET status='blocked', sent_at=NULL, clicked_at=NULL, blocked_reason=? "
                               "WHERE id=?", (detail[:300], mid))  # never pressed: not a contact, not an attempt
                ctx.db.log_event("form_no_honest_answer", fid, "forms",
                                 {"message_id": mid, "boxes": (state.get("no_honest_answer") or [])[:6],
                                  "fixes": (state.get("fixes") or [])[:6]})
                _note_skipped(ctx, fid, "no_honest_answer", stats)
                return _permanent(ctx, firm, detail, rotation)
            if submitted:
                ctx.db.kv_set(pace_key(worker), str(time.time()))
            if state.get("message_refit"):             # BUG2: their limit made us send a shorter version: record it
                ctx.db.execute("UPDATE messages SET body=? WHERE id=?", (state["message_refit"], mid))
                ctx.db.log_event("form_message_shortened", fid, "forms",
                                 {"to_chars": len(state["message_refit"]), "limit": state.get("message_refit_limit"),
                                  "after_their_error": True})
            if status == "failed" and state.get("message_too_long") and not state.get("message_refit"):
                detail = (f"message box too small (max {state['message_too_long']} characters, said by their form after "
                          "Send): even our shortest whole-sentence version is longer")
            # record the outcome first: nothing after this point may cause a retry (no double sends)
            sent_like = status in ("sent", UNCONFIRMED)
            note = None if status == "sent" else f"{UNCONFIRMED}: {detail}" if status == UNCONFIRMED else detail
            # sent / probably sent: a contact (sent_at kept). Clearly failed: it didn't reach them, so no sent_at -
            # it's not a contact (send_gate counts failed forms with a sent_at as contacts) and the retry can happen
            # LEAD3: clicked_at (set with the reservation) stays for every real click, failed or not - the attempts
            # ceiling counts it; Send never pressed after all (a check inside _submit stopped first): no click
            ctx.db.execute("UPDATE messages SET status=?, sent_at=?, blocked_reason=?, "
                           "clicked_at=CASE WHEN ? THEN clicked_at ELSE NULL END WHERE id=?",
                           ("sent" if sent_like else "failed", _utc(ctx) if sent_like else None, note,
                            1 if (submitted or sent_like) else 0, mid))
            if sent_like:
                ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=?", (fid,))
                ctx.db.kv_set(f"form_retry:{fid}", "0")
            after = None
            proof = (state.get("before") or {}).get("proof") or {
                "level": "unconfirmed" if status == UNCONFIRMED else "failed" if not sent_like else "page",
                "text": None, "net": ""}

            # BUG1: the proof is written with the outcome as well (and again after the pictures), so a browser killed
            # by the time limit while taking the pictures never leaves a 'sent' row without its proof level
            def _store_proof():
                ctx.db.execute("UPDATE messages SET proof_level=?, proof_text=?, proof_net=? WHERE id=?",
                               (proof["level"], (proof.get("text") or None) and str(proof["text"])[:140],
                                (proof.get("net") or None) and str(proof["net"])[:200], mid))
            _store_proof()
            found = None
            if proof["level"] in ("server", "page"):   # find the site's own words and outline them for the picture
                try:
                    found = P.mark_confirmation(page, B.SUCCESS_SELECTORS, (state.get("before") or {}).get("texts"))
                    if found is None:                  # the server said yes first: give the page a moment to show it
                        page.wait_for_timeout(1500)
                        found = P.mark_confirmation(page, B.SUCCESS_SELECTORS, (state.get("before") or {}).get("texts"))
                except Exception:
                    found = None
            elif proof["level"] == "failed" and (state.get("before") or {}).get("error_words"):
                try:                                   # BUG1: a 'didn't go' picture shows the site's own error words
                    found = P.mark_words(page, state["before"]["error_words"])
                except Exception:
                    found = None
            if found and not proof.get("text") and proof["level"] in ("server", "page"):
                proof["text"] = found[1]
            try:                                       # proof pictures for every send: crop on the thank-you + full page
                after = _shot(ctx, page, firm, "after", form=form, confirm_frame=found[0] if found else None)
                ctx.db.execute("UPDATE messages SET screenshot_path=?, full_shot_path=? WHERE id=?",
                               (after, P.full_path_of(after), mid))
            except Exception:
                pass
            _store_proof()
        refused = not sent_like and (detail.startswith("CAPTCHA refused") or (
            "spam" in detail and _captcha_on(page, form)))
        if state.get("captcha_ran") and submitted:     # review A3: a CAPTCHA ran on Send - a CAPTCHA form for good
            _captcha_ran_on_send(ctx, firm, notes, state["captcha_ran"], refused)
        if refused:                                    # their CAPTCHA said no: Ray's CAPTCHA queue, not a retry
            _captcha_refused(ctx, firm, notes, detail)
        elif not sent_like and state.get("message_too_long") and not state.get("message_refit"):
            ctx.db.execute("UPDATE messages SET blocked_reason=? WHERE id=?", (detail[:300], mid))
            _note_blockers(ctx, fid, ["message_box"], stats)
            _permanent(ctx, firm, detail, rotation)    # the same answer on any day: never tried again
        elif not sent_like:
            plain = _after_failure(ctx, firm, notes, page, state, detail, rotation, stats, mid)
            if plain:                                  # their side is broken / blocks us / the page was stale
                detail = plain
                ctx.db.execute("UPDATE messages SET blocked_reason=? WHERE id=?", (plain[:300], mid))
            else:
                _failed_submit(ctx, firm, detail, rotation)    # still a form lead: one more try another day
        elif ctx.db.kv_get(f"form_fresh:{fid}") == "1":
            ctx.db.kv_set(f"form_fresh:{fid}", "done")    # the fresh reload worked
        ctx.db.log_event({"sent": "form_sent", UNCONFIRMED: "form_sent_unconfirmed"}.get(status, "form_failed"), fid,
                         "forms", {"message_id": mid, "url": url, "detail": detail, "submitted": submitted,
                                   "filled_shot": filled, "after_shot": after, "kind": kind,
                                   "proof": proof["level"], "net": (proof.get("net") or "")[:200],
                                   "fixes": (state.get("fixes") or [])[:6], "send_button": state.get("send"),
                                   "auto_answered": _auto_answered(plan, state),
                                   "dwell": dwell_s, "tokens": tok_seen[:6], "tokens_empty": tok_empty[:6],
                                   "secs": round((t_filled - t0) + (time.monotonic() - t1), 1),   # pacing not counted
                                   "steps": _steps(t_claim, t0, t_loaded, t_filled, t1, state.get("t_click0"),
                                                   t_result, time.monotonic()),
                                   # CONV1 (lead 16 Dec): evidence for a failure - the boxes their form flagged (label,
                                   # type, our answer, their message) and where the requests after the click went
                                   **({"evidence": state.get("evidence") or "", "flagged": state.get("flagged") or [],
                                       "net_after_send": net_words(state.get("net_after_send"))}
                                      if not sent_like and ("evidence" in state or "net_after_send" in state) else {})})
        return status
    except Exception as e:  # one bad site never stops the run
        fired = bool((wd and wd.fired) or (wd2 and wd2.fired) or (wd3 and wd3.fired))
        reason = "time limit hit (site hung)" if fired else f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("form for firm %s failed: %s", fid, reason)
        # FORMS-SPEED 17 Dec (live 15-17 Dec: 43 'time limit hit', 29 before Send on ~14 sites that hang every day,
        # 14 after Send logged 'result unknown' with no proof at all): which step hung, after how long, and - after
        # Send - what their servers had already answered (read from what the log holds; the killed browser is never
        # asked again). Evidence only: the outcome below is unchanged.
        hang = _hang_evidence(state, wd, wd2, wd3, t0)
        ctx.db.log_event("form_error", fid, "forms", {"error": reason, "after_click": state["clicked"], **hang})
        if state["clicked"]:          # it may have gone: count it as probably sent, never retry (no double sends)
            if mid:
                ctx.db.execute("UPDATE messages SET status='sent', sent_at=COALESCE(sent_at, ?), blocked_reason=?, "
                               "proof_level='unconfirmed', proof_net=COALESCE(proof_net, ?) "
                               "WHERE id=? AND status IN ('drafted','sending')",
                               (_utc(ctx), f"{UNCONFIRMED}: result unknown ({reason})"[:300],
                                hang.get("net") or None, mid))
            ctx.db.kv_set(pace_key(worker), str(time.time()))
            ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=?", (fid,))
            ctx.db.log_event("form_sent_unconfirmed", fid, "forms", {"message_id": mid, "detail": f"result unknown: {reason}",
                                                                     **hang})
            return UNCONFIRMED
        if mid:     # never clicked: whatever was written down before the click is undone
            ctx.db.execute("UPDATE messages SET status='blocked', sent_at=NULL, clicked_at=NULL, blocked_reason=? "
                           "WHERE id=? AND status IN ('drafted','sending')", (f"not sent: {reason}"[:300], mid))
        return _transient(ctx, firm, reason, rotation)
    finally:
        if page is not None:
            B.close_page(page)


def _hang_evidence(state: dict, wd, wd2, wd3, t0: float) -> dict:
    """FORMS-SPEED: {'phase': load_fill | token_wait | send | other, 'secs': since the page opened, 'net': what their
    servers had answered by then (after Send only), 'net_after_send': hosts / kinds / statuses}. Never raises."""
    out: dict = {}
    try:
        out["phase"] = ("load_fill" if (wd and wd.fired) else "token_wait" if (wd3 and wd3.fired)
                        else "send" if (wd2 and wd2.fired) else "other")
        out["secs"] = round(time.monotonic() - t0, 1)
        nl = (state.get("before") or {}).get("net") if state.get("clicked") else None
        if nl is not None and hasattr(nl, "evaluate"):
            # what carried our details and the status it got are kept as they arrive (no browser needed); answers
            # not read yet stay unread (the browser is gone)
            c = nl.carrier() if hasattr(nl, "carrier") else None
            net = nl.evaluate()
            out["net"] = "; ".join(x for x in (P.carrier_note(c) if c else "", net.get("summary") or "") if x)[:200]
            out["server_said_yes"] = bool(net.get("accepted")) and not net.get("rejected")
            if hasattr(nl, "tail"):
                out["net_after_send"] = net_words(nl.tail())
    except Exception:
        pass
    return out


def recover_unfinished(ctx, older_than_min: int = 10) -> int:
    """Forms left in 'sending' (the bot stopped between the click and the result): they may have arrived, so they
    count as probably sent ('sent' + sent_unconfirmed marker, sent_at kept: a contact that rotates in 14 days) and
    the firm as contacted. Never re-sent."""
    rows = ctx.db.all("SELECT id, firm_id FROM messages WHERE channel='form' AND status='sending' "
                      "AND sent_at <= datetime('now', ?)", (f"-{int(older_than_min)} minutes",))
    for r in rows:
        ctx.db.execute("UPDATE messages SET status='sent', blocked_reason=?, proof_level='unconfirmed' "
                       "WHERE id=? AND status='sending'",
                       (f"{UNCONFIRMED}: result unknown (the bot stopped right after the click)", r["id"]))
        ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? "
                       "AND status IN ('verified','checking','found')", (r["firm_id"],))
        ctx.db.log_event("form_result_unknown", r["firm_id"], "forms", {"message_id": r["id"]})
    return len(rows)


from .retry_gate import NOT_PARKED_SQL as _NOT_PARKED  # noqa: E402


def _tick_ok(ctx) -> int:
    return 1 if tick_allow(ctx) is True else 0


def rotation_due(ctx, limit: int) -> list:
    """Firms we've sent a form to before whose last touch is forms.rotation_days ago or more (Ray's 2-week rotation).
    Crossed off = status approved / dnc / replied / rejected, any reply on record (contact_history replied, a real
    reply row), or any suppression (checked again by send_gate).
    A firm tried in this rotation window is not picked again, except once on a later day after a transient failure."""
    from leadbot.checker.gate import touches
    rot = int(ctx.limits.get("forms", "rotation_days", default=14))
    today = ctx.now().date()
    cutoff = (today - timedelta(days=rot)).isoformat()
    key = _attempt_key(ctx)
    rows = ctx.db.all(
        "SELECT * FROM (SELECT f.*, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND (m.status='sent' OR "
        "  (m.channel='form' AND m.status IN ('failed','sending') AND m.sent_at IS NOT NULL))),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS last_touch "
        " FROM firms f WHERE f.status IN ('verified','contacted') AND f.form_url IS NOT NULL AND f.is_corporate=1 "
        "   AND (? OR NOT COALESCE(json_extract(f.form_notes, '$.tickbox'), 0)) "
        f"   AND {_NOT_PARKED} "                                                # CONV1: retry held back (retry_gate)
        # SOURCES-ON 17 Dec: the subcontract lane is FIRST MESSAGE ONLY (Ray approved one message; the send gate
        # refuses its rotations) - never picked here, so it never takes a rotation slot
        "   AND COALESCE(f.segment, '') != 'subcontract_partner' "
        "   AND NOT EXISTS (SELECT 1 FROM kv d WHERE d.key='rot_defer:'||f.id AND d.value > ?) "   # spread (hygiene)
        # BLOCKB P2: a firm with any reply on record (Ray's conversations included) never gets a rotation form - left
        # out here, so the limit*3 window is never spent on firms touches() would skip anyway
        "   AND NOT EXISTS (SELECT 1 FROM contact_history hr WHERE hr.domain=f.domain AND hr.replied=1) "
        "   AND NOT EXISTS (SELECT 1 FROM replies rr WHERE (rr.firm_id=f.id OR rr.from_domain=f.domain) "
        "       AND rr.category NOT IN ('bounce','ooo','autoack','newsletter')) "
        "   AND NOT EXISTS (SELECT 1 FROM kv t WHERE t.key=?||f.id AND t.value > ? AND NOT (t.value < ? AND "
        "       EXISTS (SELECT 1 FROM kv r WHERE r.key='form_retry:'||f.id AND r.value='1')))) "
        "WHERE last_touch != '' AND last_touch <= ? ORDER BY last_touch, id LIMIT ?",
        (_tick_ok(ctx), today.isoformat(), key, cutoff, today.isoformat(), cutoff, limit * 3))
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


VALUE_POOL_MAX = 1000         # B6 / R3 card C: most new firms looked at when the forms queue is re-ordered


def _pool_size(ctx, limit: int) -> int:
    """How many new firms pick_firms reads: `limit`, or (finder.value on) the ready queue up to VALUE_POOL_MAX, so
    the re-order sees it whole and can tell whether it is longer than an hour of sending (supply.lane_pace)."""
    try:
        from leadbot.finder.value import enabled
        return max(limit, VALUE_POOL_MAX) if enabled(ctx) else limit
    except Exception:                                   # noqa: BLE001
        return limit


def _value_order(ctx, rows: list, limit: int) -> list:
    """B6 / R3 card C 3 (finder.value on, OFF by default): when more new firms are ready than an hour of sending,
    the hour's firms are the ones nearest Ray's clients - Fixflo / Dwellant users first (as before), then
    client_fit (R2's rule, as the email lane), then the checker's score x the firm kind's factor (block 1.4, finder
    1.3, housing / property management 1.0, letting 0.85, other 0.8). Otherwise (or switched off): the old order.
    Only the order changes: the same firms, gates, caps and wording."""
    try:
        from leadbot.finder.value import enabled, kind_factor, kind_of
        if not enabled(ctx) or len(rows) <= limit:
            return rows[:limit]
        from leadbot.supply import lane_pace
        if len(rows) <= lane_pace(ctx):
            return rows[:limit]
        from leadbot.outreach_mail import client_fit as CF
        ids = [r["id"] for r in rows]
        fx = CF.facts(ctx, ids)
        portals = {r["firm_id"] for r in ctx.db.all(
            f"SELECT DISTINCT firm_id FROM firm_portals WHERE firm_id IN ({','.join('?' * len(ids))})", ids)}

        def key(r):
            f = fx.get(r["id"]) or {}
            fit = CF.score(f)[0] if f else 0.0
            kind = kind_of(r["firm_type"], r["segment"], f.get("ch_blocks") or 0, f.get("big_blocks") or 0,
                           r["name"])
            return (-(r["id"] in portals), -fit, -float(r["score"] or 0) * kind_factor(kind), r["id"])
        return sorted(rows, key=key)[:limit]
    except Exception:                                   # noqa: BLE001 - the lane never stops on its order
        log.exception("value order failed: old order")
        return rows[:limit]


def pick_firms(ctx, limit: int) -> list:
    """New firms first (best score), then the 2-week rotation, oldest touch first. Nobody twice in one day."""
    today = ctx.now().date().isoformat()
    cutoff = (ctx.now().date() - timedelta(days=int(ctx.limits.get("forms", "rotation_days", default=14)))).isoformat()
    # Ray's own emails (ray_sync) block a firm for the 30-day gap only; after that it may get a first form
    gap_cutoff = (ctx.now().date() - timedelta(days=int(ctx.limits.get("contact_rules", "min_days_between_messages",
                                                                       default=30)))).isoformat()
    new = ctx.db.all("SELECT * FROM firms f WHERE status='verified' AND channel='form' "
                     "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id AND kv.value=?) "
                     f"AND {_NOT_PARKED} "                     # CONV1: a retry held back until our side changes
                     # a privacy-tick form waits until Ray allows the tick
                     "AND (? OR NOT COALESCE(json_extract(f.form_notes, '$.tickbox'), 0)) "
                     # a CAPTCHA form is looked at again only a rotation later (it may have been removed by then)
                     "AND NOT (COALESCE(json_extract(f.form_notes, '$.captcha'), 0) "
                     "         AND EXISTS (SELECT 1 FROM kv c WHERE c.key=?||f.id AND c.value > ?)) "
                     "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND (m.status='sent' OR "
                     "                (m.channel='form' AND m.status IN ('failed','sending') AND m.sent_at IS NOT NULL))) "
                     "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain "
                     "                AND h.source!='forms_used:worked_not_sent' "
                     "                AND NOT (h.source='ray_sent' AND h.contacted_on < ?)) "
                     # agents that use a repair portal (Fixflo / Dwellant: firm_portals) first (Ray, 16 Dec 00:15)
                     "ORDER BY EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id) DESC, "
                     "score IS NULL, score DESC, id LIMIT ?",
                     (_attempt_key(ctx), today, _tick_ok(ctx), _attempt_key(ctx), cutoff, gap_cutoff,
                      _pool_size(ctx, limit)))
    new = _value_order(ctx, list(new), limit)
    if len(new) >= limit:
        return list(new)
    seen = {r["id"] for r in new}
    return list(new) + [r for r in rotation_due(ctx, limit - len(new)) if r["id"] not in seen]


def _alive(browser) -> bool:
    try:
        return bool(browser.is_connected())
    except Exception:
        return False


def submit_due_forms(ctx, max_n: int, *, sleep=time.sleep, browser=None, worker: int = 0) -> dict:
    """Inside the forms window, within today's forms cap: new firms first, then the 2-week rotation.
    Own Chromium (relaunched after a crash or watchdog kill, and every browser.RECYCLE_EVERY forms) unless
    `browser` is given (tests). Logs a 'forms_run' event with timings so the report can show forms per hour.
    Several workers (forms.workers, one lane thread each) may run this at once: each firm is claimed atomically
    before it is touched (claim_firm), each worker paces itself (pace_key), and the cap is re-checked atomically
    right before every click (_reserve_send) - so no firm is ever done twice and the daily cap is never passed."""
    counts: dict = dict.fromkeys(COUNT_KEYS, 0)
    recover_unfinished(ctx)
    release_due_retries(ctx)
    try:                                        # CONV1: held-back retries whose failure class a release has fixed
        from .retry_gate import unpark
        unpark(ctx)
    except Exception:
        log.exception("retry_gate.unpark failed")
    try:                                        # once after the 16 Dec fixes: the fixed skips / failures try again
        from .requeue_fixed import auto_once, auto_second_once, auto_third_once
        auto_once(ctx)
        auto_second_once(ctx)                  # APP1: choices left unanswered before the 16 Dec fixes, once
        auto_third_once(ctx)                   # CONV1: consents / our message box answered now, once
    except Exception:
        log.exception("requeue_fixed (auto, once) failed")
    try:                                        # CONV1: Wix forms waiting in the lane take the CAPTCHA-form route, once
        from .prefilter import sweep_wix_once
        sweep_wix_once(ctx)
    except Exception:
        log.exception("sweep_wix (auto, once) failed")
    why = _not_now(ctx)
    room = 0 if why else min(max_n, room_today(ctx))
    if why or room <= 0:
        if not why and attempts_today(ctx) >= max_attempts_per_day(ctx):
            why = f"attempts ceiling reached for today ({max_attempts_per_day(ctx)} tries)"
        counts["note"] = why or "forms cap reached for today"
        return counts
    firms = pick_firms(ctx, room * 4 + 10)
    if not firms:
        return counts
    t_run, paced, form_secs = time.monotonic(), [0.0], []
    stats = {"attempted": 0, "forms_found": 0, "blocked_by": {}}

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
            if worker >= forms_workers(ctx):            # Ray lowered 'Forms side by side': this one stops here
                counts["note"] = f"worker {worker + 1} is off now ({forms_workers(ctx)} side by side)"
                break
            if sess is None and not _alive(browser):
                counts["note"] = "browser is gone"
                break
            go, held, hold_why = LG.wait_for_room(ctx, worker, sleep, stop=lambda: bool(_not_now(ctx)))
            stats["held_secs"] = stats.get("held_secs", 0.0) + held       # workers 3+: server short of CPU/memory
            if not go:
                counts["note"] = _not_now(ctx) or f"holding back: {hold_why}"
                break
            if not take_site(firm, worker):           # another worker is on this website right now: later
                stats["site_busy"] = stats.get("site_busy", 0) + 1
                continue
            try:
                if not claim_firm(ctx, firm["id"]):   # another worker (or run) has it today: leave it alone
                    stats["claimed_elsewhere"] = stats.get("claimed_elsewhere", 0) + 1
                    continue
                try:                                  # SPEED1: the browser only once a firm is ours (with several
                    br = sess.get() if sess is not None else browser   # workers most picks are taken elsewhere)
                except Exception as e:  # can't start Chromium at all: stop this run, try again next minute
                    ctx.db.execute("DELETE FROM kv WHERE key=? AND value=?",      # the firm is free again
                                   (f"{_attempt_key(ctx)}{firm['id']}", ctx.now().date().isoformat()))
                    ctx.db.log_event("forms_browser_error", source="forms",
                                     data={"error": f"{type(e).__name__}: {str(e)[:200]}"})
                    counts["note"] = f"browser would not start ({type(e).__name__})"
                    break
                t, p0 = time.monotonic(), paced[0]
                stats["attempted"] += 1
                out = _process(ctx, sess, br, firm, _sleep, stats, worker=worker)
            finally:
                free_site(firm, worker)
            form_secs.append(time.monotonic() - t - (paced[0] - p0))
            counts[out] += 1
            done += out in ("sent", UNCONFIRMED, "failed", "dry_run")
        launches = sess.launches if sess is not None else 0
    wall = time.monotonic() - t_run
    real = counts["sent"] + counts["sent_unconfirmed"] + counts["failed"] + counts["dry_run"]
    found = stats["forms_found"]
    data = {**counts, "attempted": stats["attempted"], "forms_found": found, "blocked_by": stats["blocked_by"],
            "skipped_by": stats.get("skipped_by") or {},
            "skipped_other": stats["attempted"] - real - counts["skipped_captcha"],
            # share of the forms we found that had no CAPTCHA (Ray only wants those)
            "no_captcha_rate": round((found - counts["skipped_captcha"] - counts["queued_captcha"]) / found, 2)
            if found else None,
            "secs": round(wall, 1), "pacing_secs": round(paced[0], 1),
            "avg_form_secs": round(sum(form_secs) / len(form_secs), 1) if form_secs else 0.0,
            "max_form_secs": round(max(form_secs), 1) if form_secs else 0.0,
            "per_hour": round(real * 3600 / wall, 1) if wall > 0 else 0.0, "browser_launches": launches,
            "worker": worker, "claimed_elsewhere": stats.get("claimed_elsewhere", 0),
            "site_busy": stats.get("site_busy", 0), "held_secs": round(stats.get("held_secs", 0.0), 1)}
    ctx.db.log_event("forms_run", source="forms", data=data)
    return counts
