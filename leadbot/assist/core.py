"""CAPTCHA assist: settings, the queue of CAPTCHA forms Ray can help with, and how a send is written down.

Safety is the forms lane's: a firm only appears here if leadbot.checker.gate.send_gate(..., assist=True) clears it
(corporate only, suppression / DNC, Ray's 30-day rule, the 2-week rotation, replies, forms paused). The only rule the
assist hook relaxes is "no CAPTCHA forms" - because Ray, a person, solves the CAPTCHA. Without that hook in the gate
the queue is empty (fail closed).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import json
import logging
import re
import secrets
import time
from datetime import timedelta, timezone
from pathlib import Path

log = logging.getLogger("leadbot.assist")

KV_ON, KV_MAX = "assist_on", "assist_daily_max"
DEFAULT_MAX, HARD_MAX = 100, 250  # Ray 15:35: "like 250 a day as well" - its own cap, on top of the forms lane's
VARIANT = "assist"
TRY_KEY = "assist_try:"           # kv assist_try:<firm id> = last day it is NOT offered (sent / failed / skipped)
GATE_CACHE = "assist_gate:"       # kv assist_gate:<firm id> = "<date>|ok|reason" (one gate run per firm per day for lists)
REJECT_PREFIX = "no usable form without CAPTCHA, no email (form has a CAPTCHA"
CLOSED_REASON = "assist: not sent ({why})"


# ---------------------------------------------------------------- settings (off by default)
def queue_allowed(ctx) -> bool:
    """forms.captcha_queue (Ray 16 Dec 04:57: "skip" - off live). Off: the CAPTCHA queue is off whatever /assist says."""
    try:
        v = ctx.limits.get("forms", "captcha_queue", default=True)
    except (TypeError, AttributeError):
        return True
    return v is not False and str(v).strip().lower() not in ("false", "no", "off", "0")


def is_on(ctx) -> bool:
    return queue_allowed(ctx) and ctx.db.kv_get(KV_ON) == "1"


def close_queue(ctx) -> int:
    """Queue switched off: firms parked for Ray's CAPTCHA queue (channel 'assist') are marked 'form doesn't work'
    (channel 'none') and open CAPTCHA-form items are closed ('dismissed'). Kept, never deleted. -> firms moved."""
    if queue_allowed(ctx):
        return 0
    rows = ctx.db.all("SELECT id FROM firms WHERE channel='assist'")
    for r in rows:
        ctx.db.execute("UPDATE firms SET channel='none', updated_at=datetime('now') WHERE id=? AND channel='assist'",
                       (r["id"],))
    n_items = ctx.db.execute("UPDATE ray_queue SET status='dismissed' WHERE kind='captcha_form' AND status='open'"
                             ).rowcount
    if rows or n_items:
        ctx.db.log_event("captcha_queue_closed", source="assist", data={"firms": len(rows), "items": n_items,
                                                                       "why": "Ray 16 Dec 04:57: skip"})
    return len(rows)


def set_on(ctx, on: bool) -> None:
    ctx.db.kv_set(KV_ON, "1" if on else "0")
    ctx.db.log_event("assist_setting", source="assist", data={"on": bool(on)})


def daily_max(ctx) -> int:
    try:
        n = int(ctx.db.kv_get(KV_MAX) or DEFAULT_MAX)
    except ValueError:
        n = DEFAULT_MAX
    return max(0, min(HARD_MAX, n))


def set_max(ctx, n: int) -> int:
    n = max(0, min(HARD_MAX, int(n)))
    ctx.db.kv_set(KV_MAX, str(n))
    ctx.db.log_event("assist_setting", source="assist", data={"daily_max": n})
    return n


# ---------------------------------------------------------------- counting
def _bounds(ctx) -> tuple[str, str]:
    day = ctx.now().astimezone(timezone.utc).date()
    return f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"


def done_today(ctx) -> int:
    """Assisted forms today (sent, probably sent, failed after the click, or being sent; dry-run fills in dry run)."""
    lo, hi = _bounds(ctx)
    n = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND variant=? AND "
                      "status IN ('sent','failed','sending') AND sent_at >= ? AND sent_at < ?", (VARIANT, lo, hi), 0)
    if ctx.dry_run:
        n += ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND variant=? AND status='dry_run' "
                           "AND created_at >= ? AND created_at < ?", (VARIANT, lo, hi), 0)
    return n


def sent_today(ctx) -> int:
    lo, hi = _bounds(ctx)
    return ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND variant=? AND status='sent' "
                         "AND sent_at >= ? AND sent_at < ?", (VARIANT, lo, hi), 0)


def room_today(ctx, running: int = 0) -> int:
    """Ray's own daily max for assisted forms. Counted separately from the forms lane's cap (Ray 15:35): with
    docs/patches/forms_cap_assist.patch the lane no longer counts variant 'assist' rows toward its 250."""
    return max(0, daily_max(ctx) - done_today(ctx) - running)


def report_line(ctx) -> str:
    return f"🧩 CAPTCHA forms you helped with today: {sent_today(ctx)}"


# ---------------------------------------------------------------- what qualifies
def form_ok_but_captcha(notes: dict | None) -> bool:
    """A single-page general enquiry form we'd send to if it weren't for its CAPTCHA: every other rule of
    checker.usable_form still applies (no 'no sales', no residents' repair form, no careers form, nothing required
    that we can't fill honestly)."""
    if not notes or not notes.get("has_form", True) or not notes.get("captcha") or notes.get("blocked"):
        return False
    if any(notes.get(k) for k in ("no_solicitation", "resident_repair_form", "careers", "unfillable_required",
                                  "multi_step", "platform_widget")):
        return False
    if "usable" in notes or notes.get("inspected"):
        return True                       # inspected by the browser: every other blocker was checked above
    if notes.get("unknown_js"):
        return True
    return notes.get("form_kind", "general") == "general"


def captcha_kind(notes: dict | None) -> str:
    sig = " ".join((notes or {}).get("captcha_signals") or []).lower()
    for word, name in (("recaptcha", "reCAPTCHA"), ("grecaptcha", "reCAPTCHA"), ("hcaptcha", "hCaptcha"),
                       ("turnstile", "Cloudflare check"), ("friendly", "Friendly Captcha")):
        if word in sig:
            return name
    if "field:" in sig:
        return "text"                     # a typed answer: letters from a picture or a small sum
    return "other"


def gate_hooked() -> bool:
    """True once leadbot/checker/gate.py has the assist hook (docs/patches/gate_assist.patch)."""
    try:
        from leadbot.checker import gate as G
        return "assist" in inspect.signature(G.send_gate).parameters
    except Exception:
        return False


def checker_hooked() -> bool:
    """True once leadbot/checker/check.py has the assist hook (docs/patches/check_assist.patch)."""
    try:
        from leadbot.checker import check
        return bool(getattr(check, "ASSIST_HOOK", 0))
    except Exception:
        return False


def gate(ctx, firm_id: int, kind: str) -> tuple[bool, str]:
    """The forms lane's send_gate with the one assist exception (a CAPTCHA Ray solves). Fails closed."""
    if not gate_hooked():
        return False, "the send gate has no CAPTCHA-assist hook yet (blocked)"
    from leadbot.checker import gate as G
    return G.send_gate(ctx, firm_id, "form", kind, assist=True)


def assist_wanted(ctx, notes: dict | None) -> bool:
    """For the checker hook: a firm whose only general form has a CAPTCHA (and no sendable email) becomes an assist
    lead (channel 'assist') instead of a rejection - only while Ray has assist on."""
    return is_on(ctx) and gate_hooked() and form_ok_but_captcha(notes)


def _tick_allowed(ctx) -> bool:
    return getattr(ctx.settings, "allow_privacy_tickbox", None) is True


def _cached_gate(ctx, firm_id: int, kind: str) -> tuple[bool, str]:
    today = ctx.now().date().isoformat()
    hit = ctx.db.kv_get(f"{GATE_CACHE}{firm_id}") or ""
    day, _, rest = hit.partition("|")
    if day == today and rest:
        ok, _, why = rest.partition("|")
        return ok == "ok", why
    ok, why = gate(ctx, firm_id, kind)
    ctx.db.kv_set(f"{GATE_CACHE}{firm_id}", f"{today}|{'ok' if ok else 'no'}|{why[:200]}")
    return ok, why


# ---------------------------------------------------------------- claim locks (no double work between lanes)
CLAIM_KEY = "assist_claim:"       # kv assist_claim:<firm id> = "<until epoch, 10 digits>|<who>|<job id>"
CLAIM_S = 600                     # 10 minutes


def claim(ctx, firm_id: int, who: str, job: str, seconds: int = CLAIM_S) -> bool:
    """Lock a firm for one helper (Edge extension, phone session...). False if someone else holds a live claim."""
    now = int(time.time())
    with ctx.db.transaction():
        cur = ctx.db.kv_get(f"{CLAIM_KEY}{firm_id}") or ""
        until, _, rest = cur.partition("|")
        if until.isdigit() and int(until) > now and rest.split("|")[0] != who:
            return False
        ctx.db.kv_set(f"{CLAIM_KEY}{firm_id}", f"{now + int(seconds):010d}|{who}|{job}")
    return True


def claim_of(ctx, firm_id: int) -> tuple[int, str, str] | None:
    until, _, rest = (ctx.db.kv_get(f"{CLAIM_KEY}{firm_id}") or "").partition("|")
    if not until.isdigit():
        return None
    who, _, job = rest.partition("|")
    return int(until), who, job


def release(ctx, firm_id: int, job: str | None = None) -> None:
    c = claim_of(ctx, firm_id)
    if c and (job is None or c[2] == job):
        ctx.db.kv_set(f"{CLAIM_KEY}{firm_id}", None)


def claimed_now(ctx) -> int:
    return ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE ? AND value > ?",
                         (CLAIM_KEY + "%", f"{int(time.time()):010d}"), 0)


_BASE = ("SELECT * FROM firms f WHERE f.status IN ('verified','contacted') AND f.is_corporate=1 AND f.form_url IS NOT NULL "
         "AND COALESCE(f.channel,'') IN ('form','assist') AND COALESCE(json_extract(f.form_notes,'$.captcha'),0)=1 "
         "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id AND kv.value >= ?) "
         "AND NOT EXISTS (SELECT 1 FROM kv c WHERE c.key='" + CLAIM_KEY + "'||f.id AND c.value > ?) "
         "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status IN ('drafted','sending') "
         "                AND COALESCE(m.variant,'') != 'assist' AND m.created_at >= datetime('now','-15 minutes')) ")


def _base_args(ctx) -> tuple:
    return TRY_KEY, ctx.now().date().isoformat(), f"{int(time.time()):010d}"


def effort(notes: dict | None) -> tuple[str, str, str]:
    """(kind, effort, Ray's words) from agent 5's per-form CAPTCHA notes (leadbot.forms.captcha)."""
    try:
        from leadbot.forms.captcha import EFFORT_LABEL, notes_kind
        k, eff = notes_kind(notes)
        return k, eff or "unknown", EFFORT_LABEL.get(eff or "unknown", "a CAPTCHA")
    except Exception:
        return captcha_kind(notes), "unknown", "a CAPTCHA"


def easy_key(notes: dict | None) -> tuple:
    try:
        from leadbot.forms.captcha import easiest_first
        return easiest_first(notes)
    except Exception:
        return (3, 0)


def _item(ctx, r, *, fresh: bool = False) -> dict | None:
    from leadbot.checker.gate import next_form_kind
    try:
        notes = json.loads(r["form_notes"] or "{}")
    except ValueError:
        return None
    if not form_ok_but_captcha(notes) or (notes.get("tickbox") and not _tick_allowed(ctx)):
        return None
    kind = next_form_kind(ctx, r)
    if kind is None:
        return None
    ok = gate(ctx, r["id"], kind)[0] if fresh else _cached_gate(ctx, r["id"], kind)[0]
    if not ok:
        return None
    k, eff, label = effort(notes)
    return {"firm_id": r["id"], "name": r["name"], "domain": r["domain"], "kind": kind, "captcha": captcha_kind(notes),
            "captcha_type": k, "effort": eff, "effort_label": label}


def ready_rows(ctx, limit: int = 3000) -> list:
    """Every firm that could be offered (cheap checks only, no gate), easiest CAPTCHA first, then best score."""
    rows = ctx.db.all(_BASE + "ORDER BY f.score IS NULL, f.score DESC, f.id LIMIT ?", (*_base_args(ctx), limit))
    out = []
    for r in rows:
        try:
            notes = json.loads(r["form_notes"] or "{}")
        except ValueError:
            continue
        if form_ok_but_captcha(notes) and not (notes.get("tickbox") and not _tick_allowed(ctx)):
            out.append((easy_key(notes), r, notes))
    out.sort(key=lambda t: t[0])                    # stable: best score first within the same effort
    return [(r, n) for _, r, n in out]


def candidates(ctx, limit: int | None = None, *, exclude: set[int] | frozenset = frozenset(),
               running: int = 0) -> list[dict]:
    """CAPTCHA forms Ray could help with now: easiest CAPTCHA first ('just press Send', one tick...), then score. Empty while assist is off, the gate hook is missing,
    or today's room is used up. Each firm is gated once a day for lists (send_gate runs again when Ray opens it
    and right before the click)."""
    if not is_on(ctx) or not gate_hooked():
        return []
    room = room_today(ctx, running)
    limit = room if limit is None else min(limit, room)
    if limit <= 0:
        return []
    rows = [r for r, _ in ready_rows(ctx)][: limit * 3 + 10]          # easiest CAPTCHA first
    out: list[dict] = []
    for r in rows:
        if r["id"] in exclude:
            continue
        item = _item(ctx, r)
        if item:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def candidate(ctx, firm_id: int, running: int = 0) -> dict | None:
    """The same checks for one firm (when Ray opens it)."""
    if not is_on(ctx) or not gate_hooked() or room_today(ctx, running) <= 0:
        return None
    r = ctx.db.one(_BASE + "AND f.id=?", (*_base_args(ctx), int(firm_id)))
    return _item(ctx, r) if r else None


def mark_tried(ctx, firm_id: int, days: int = 0) -> None:
    """Not offered again until <days> days from today (0: tomorrow). The forms lane is not affected."""
    ctx.db.kv_set(f"{TRY_KEY}{firm_id}", (ctx.now().date() + timedelta(days=max(0, int(days)))).isoformat())


# ---------------------------------------------------------------- re-check rejected CAPTCHA-only firms
def requeue_captcha_rejects(ctx, limit: int = 5000) -> int:
    """When Ray turns assist on (and the checker hook is in): firms the checker rejected only because their form
    had a CAPTCHA go back to 'found', so the checker looks again and makes them assist leads. Status change only."""
    if not (is_on(ctx) and checker_hooked() and gate_hooked()):
        return 0
    cur = ctx.db.execute(
        "UPDATE firms SET status='found', reject_reason=NULL, updated_at=datetime('now') WHERE id IN ("
        " SELECT id FROM firms WHERE status='rejected' AND reject_reason LIKE ? ORDER BY score IS NULL, score DESC, id "
        " LIMIT ?)", (REJECT_PREFIX + "%", int(limit)))
    n = cur.rowcount or 0
    if n:
        ctx.db.log_event("assist_requeued", source="assist", data={"firms": n})
    return n


# ---------------------------------------------------------------- writing a send down (same rules as the forms lane)
def close_message(ctx, mid: int | None, why: str) -> None:
    """A message that never went (Ray closed it, it timed out, the gate said no): status change only."""
    if mid:
        ctx.db.execute("UPDATE messages SET status='blocked', sent_at=NULL, blocked_reason=? WHERE id=? "
                       "AND status IN ('drafted','sending')", (CLOSED_REASON.format(why=why)[:300], mid))


def draft(ctx, firm, kind: str, url: str) -> tuple[int | None, str]:
    """The message for an assisted form: the forms lane's writer and checker. Today's unsent assist draft for the
    firm is reused (opening a form twice writes one row); older unsent assist drafts are closed (status only).
    -> (message id, body) or (None, why not)."""
    from leadbot.facts import check_form_message
    from leadbot.forms.submit import SUBJECT
    lo, _ = _bounds(ctx)
    old = ctx.db.one("SELECT id, body FROM messages WHERE firm_id=? AND channel='form' AND variant=? AND "
                     "status='drafted' AND kind=? AND created_at >= ? ORDER BY id DESC LIMIT 1",
                     (firm["id"], VARIANT, kind, lo))
    if old and check_form_message(old["body"]).ok:
        return old["id"], old["body"]
    ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE firm_id=? AND channel='form' "
                   "AND variant=? AND status='drafted'", (CLOSED_REASON.format(why="replaced"), firm["id"], VARIANT))
    from leadbot.outreach_mail import write_message            # the forms lane's writer, same rules
    mid = write_message(ctx, firm["id"], kind=kind, channel="form")
    msg = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,)) if mid else None
    if msg is None or msg["status"] == "blocked":
        return None, "message blocked by the phrase checker"
    chk = check_form_message(msg["body"])
    if not chk.ok:
        ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason=? WHERE id=?",
                       ("; ".join(chk.problems)[:300], mid))
        return None, "message failed check_form_message"
    ctx.db.execute("UPDATE messages SET mailbox=?, subject=COALESCE(subject, ?), variant=? WHERE id=?",
                   (url, SUBJECT, VARIANT, mid))
    return mid, msg["body"]


def utc(ctx) -> str:
    return ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def mark_sending(ctx, mid: int) -> None:
    """Written down BEFORE the click: if anything dies after it, it counts as probably sent, never sent twice."""
    ctx.db.execute("UPDATE messages SET status='sending', sent_at=? WHERE id=?", (utc(ctx), mid))


def unmark_sending(ctx, mid: int) -> None:
    ctx.db.execute("UPDATE messages SET status='drafted', sent_at=NULL WHERE id=? AND status='sending'", (mid,))


def record_send(ctx, firm, mid: int, status: str, detail: str, *, kind: str, where: str, url: str = "",
                after: str | None = None, filled: str | None = None, proof: str = "",
                proof_level: str | None = None) -> bool:
    """Exactly like a forms-lane send: 'sent' / 'sent_unconfirmed' -> message sent (sent_at), firm contacted (the
    2-week rotation starts); 'failed' -> message failed, no sent_at (not a contact). -> sent-like?"""
    from leadbot.forms.submit import UNCONFIRMED
    fid = firm["id"]
    sent_like = status in ("sent", UNCONFIRMED)
    note = None if status == "sent" else f"{UNCONFIRMED}: {detail}" if status == UNCONFIRMED else detail
    ctx.db.execute("UPDATE messages SET status=?, sent_at=?, blocked_reason=?, screenshot_path=COALESCE(?, "
                   "screenshot_path) WHERE id=?", ("sent" if sent_like else "failed", utc(ctx) if sent_like else None,
                                                   (note or None) and note[:300], after, mid))
    if sent_like:
        ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=?", (fid,))
        ctx.db.kv_set(f"form_retry:{fid}", "0")
    level = proof_level or ("page" if status == "sent" else "unconfirmed" if sent_like else "failed")
    set_proof(ctx, mid, level, proof or detail)
    ctx.db.log_event({"sent": "form_sent", UNCONFIRMED: "form_sent_unconfirmed"}.get(status, "form_failed"), fid,
                     "assist", {"message_id": mid, "url": url, "detail": detail[:200], "submitted": True,
                                "filled_shot": filled, "after_shot": after, "kind": kind, "variant": VARIANT,
                                "where": where, **({"proof": proof[:500]} if proof else {})})
    mark_tried(ctx, fid)
    return sent_like


def set_proof(ctx, mid: int, level: str, text: str) -> None:
    """agent 2's delivery-evidence columns (proof_level email|server|page|unconfirmed|failed, proof_text <= 140)."""
    try:
        cols = {r["name"] for r in ctx.db.all("PRAGMA table_info(messages)")}
        if "proof_level" in cols:
            ctx.db.execute("UPDATE messages SET proof_level=?, proof_text=? WHERE id=?",
                           (level, (text or "")[:140] or None, mid))
    except Exception:
        log.warning("proof columns not written for message %s", mid)


def save_png(ctx, firm, stage: str, png: bytes) -> str:
    """A picture sent by Ray's home worker, kept next to the forms lane's own (<data>/screenshots/forms/<day>)."""
    d = Path(ctx.settings.screenshots_dir) / "forms" / ctx.now().date().isoformat()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{firm['id']}-{re.sub(r'[^a-z0-9.-]', '_', (firm['domain'] or 'firm').lower())}-{stage}.png"
    path.write_bytes(png)
    return str(path)


MAX_PNG = 1_500_000


def png_from_b64(data, max_bytes: int = MAX_PNG) -> bytes:
    """A PNG from base64: strict decoding, PNG signature, <= max_bytes, sane size. ValueError otherwise."""
    if not isinstance(data, str) or len(data) > max_bytes * 4 // 3 + 8:
        raise ValueError("picture missing or too big")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        raise ValueError("picture is not base64") from None
    if len(raw) > max_bytes or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise ValueError("not a PNG (or too big)")
    w, h = int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    if not (1 <= w <= 4000 and 1 <= h <= 8000):
        raise ValueError("picture size out of range")
    return raw


def png_size(raw: bytes) -> tuple[int, int]:
    return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")


# ---------------------------------------------------------------- where to run (server / Ray's PC)
WHERE_KEY = "assist_where"


WHERES = ("extension", "auto", "server", "pc")


def get_where(ctx) -> str:
    """'extension' (default, Ray 17:01: CAPTCHAs in his own Edge with the ConstFix helper); the phone picture flow
    ('auto' / 'server' / 'pc') is the backup, on only when Ray asks (/assist phone)."""
    v = ctx.db.kv_get(WHERE_KEY) or "extension"
    return v if v in WHERES else "extension"


def set_where(ctx, where: str) -> str:
    if where not in WHERES:
        raise ValueError(where)
    ctx.db.kv_set(WHERE_KEY, where)
    ctx.db.log_event("assist_setting", source="assist", data={"where": where})
    return where


# ---------------------------------------------------------------- home worker device keys (only a hash is kept)
KEYS_KV = "assist_device_keys"
KEY_RE = re.compile(r"cfx_([0-9a-f]{8})_([A-Za-z0-9_-]{32,64})")


def _keys(ctx) -> dict:
    try:
        return json.loads(ctx.db.kv_get(KEYS_KV) or "{}")
    except ValueError:
        return {}


def new_device_key(ctx, label: str = "Ray's PC") -> str:
    """A key for one device (Ray pastes it into the home worker once). Shown once; only its SHA-256 is stored."""
    kid, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
    key = f"cfx_{kid}_{secret}"
    keys = _keys(ctx)
    keys[kid] = {"h": hashlib.sha256(key.encode()).hexdigest(), "label": re.sub(r"[^\w .'-]", "", label)[:40],
                 "created": utc(ctx)}
    ctx.db.kv_set(KEYS_KV, json.dumps(keys))
    ctx.db.log_event("assist_device_key", source="assist", data={"id": kid, "action": "created"})
    return key


def check_device_key(ctx, key: str | None) -> str | None:
    """The device id for a valid key, else None (constant-time compare)."""
    m = KEY_RE.fullmatch(key or "")
    if not m:
        return None
    rec = _keys(ctx).get(m.group(1))
    if not rec or not hmac.compare_digest(rec.get("h", ""), hashlib.sha256(key.encode()).hexdigest()):
        return None
    return m.group(1)


def revoke_device_keys(ctx) -> int:
    n = len(_keys(ctx))
    ctx.db.kv_set(KEYS_KV, "{}")
    ctx.db.log_event("assist_device_key", source="assist", data={"action": "revoked_all", "n": n})
    return n


def devices(ctx) -> list[dict]:
    return [{"id": k, "label": v.get("label", ""), "created": v.get("created", "")} for k, v in _keys(ctx).items()]


# ---------------------------------------------------------------- how well each kind of CAPTCHA works, and where
def stats(ctx, days: int = 14) -> list[dict]:
    """Per (where, CAPTCHA kind): forms Ray worked on (the CAPTCHA was on his screen), how many were sent.
    From the assist_closed events (one per session)."""
    since = (ctx.now().astimezone(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    agg: dict[tuple[str, str], dict] = {}
    for r in ctx.db.all("SELECT data FROM events WHERE type='assist_closed' AND ts >= ?", (since,)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        if not d.get("opened"):
            continue
        a = agg.setdefault((d.get("where") or "server", d.get("captcha") or "other"),
                           {"tries": 0, "sent": 0, "failed": 0, "gave_up": 0})
        a["tries"] += 1
        out = d.get("outcome")
        a["sent" if out in ("sent", "sent_unconfirmed") else "failed" if out == "failed" else "gave_up"] += 1
    rows = [{"where": w, "captcha": k, **v, "rate": round(v["sent"] / v["tries"], 2) if v["tries"] else None}
            for (w, k), v in agg.items()]
    return sorted(rows, key=lambda r: (r["where"], -r["tries"], r["captcha"]))


def stats_text(ctx, days: int = 14) -> str:
    rows = stats(ctx, days)
    if not rows:
        return ""
    name = {"server": "Server", "pc": "My PC"}
    lines = [f"Last {days} days (sent / tried):"]
    for r in rows:
        lines.append(f"  {name.get(r['where'], r['where'])} · {r['captcha']}: {r['sent']}/{r['tries']}"
                     f" ({round(100 * (r['rate'] or 0))}%)")
    return "\n".join(lines)

