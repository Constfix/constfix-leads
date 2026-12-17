"""CREDITS 17 Dec: Sarah's ElevenLabs credits (Ray is on Creator: a monthly allowance; calls must never fail
mid-month because it ran out).

- The plan's usage is read from GET /v1/user/subscription (character_count, character_limit,
  next_character_count_reset_unix, tier, can_extend_character_limit / max_credit_limit_extension = usage-based
  billing) every 30 min by the bot, and by the voice-agent at a call's start when the reading is older than that
  (in the background: a call never waits for it). Kept in kv voice.eleven_subscription. A key without the
  permission to read it: said once (log + Telegram), and everything else carries on.
- /calls and the morning digest show 'ElevenLabs: X% of the month used, resets <date>' with the room left in calls.
  Ray is told in Telegram once at 80% and once at 95% of each month.
- At 98% (or after a quota error on a call since the last reading) a call starts on Flash in the SAME voice. Ray's
  standing rule (17 Dec 12:52 UK): the voice is never switched - no other voice, no Piper. The same voice refused on
  every model: that call ends gracefully, no new call starts ('ElevenLabs credits / voice unavailable', calls.gate),
  Ray is told once, and calls resume by themselves once a re-check hears the voice again (agent.unblock_if_speaks).
- Each call's credits are estimated (characters sent to the voice x the model's multiplier) into voice_calls.metrics.

Credit multipliers: ElevenLabs' API pricing page (elevenlabs.io/pricing/api, read 17 Dec) prices text to speech per
1K characters at $0.08 for v4, v3 and Multilingual v2 and $0.04 for v4 Turbo, v3 Conversational and Flash / Turbo;
the models overview says Flash costs '50% lower price per character'. So 1 credit a character for the first group,
0.5 for the second (limits voice.eleven_credit_multipliers overrides). Never prints or stores a key.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

log = logging.getLogger("leadbot.voice.credits")

ELEVEN_API = "https://api.elevenlabs.io"
KV_SUB = "voice.eleven_subscription"                     # json: the last reading (see parse) + 'at'
KV_NOPERM_TOLD = "voice.eleven_sub_noperm_told"          # '1' once Ray was told the key can't read usage
KV_ALERTED = "voice.eleven_credit_alerts"                # json {reset unix: [80, 95]} - each told once a month
KV_QUOTA_HIT = "voice.eleven_quota_hit"                  # json {at, why}: a call was refused for quota / payment
KV_REFUSED = "voice.eleven_refused_all"                  # json {at, why}: Sarah's voice refused on every model -> no
KV_REFUSED_TOLD = "voice.eleven_refused_all_told"        # new calls until a re-check hears it; the 'at' Ray was told
KV_RESUMED = "voice.eleven_resumed"                      # json {at}: the voice spoke again, calls resumed
KV_RESUMED_TOLD = "voice.eleven_resumed_told"
BLOCK_REASON = "ElevenLabs credits / voice unavailable"
REFRESH_S = 1800
ALERT_AT = (80, 95)
CHEAP_AT = 98.0
PERIOD_S = {"monthly_period": 30.44 * 86400, "3_month_period": 91.3 * 86400, "6_month_period": 182.6 * 86400,
            "annual_period": 365.25 * 86400}
# longest prefix wins (eleven_v4_turbo before eleven_v4); unknown ElevenLabs models count as 1 (the dearer rate)
MULTIPLIERS = {"eleven_v4_turbo": 0.5, "eleven_v4": 1.0, "eleven_v3_conversational": 0.5, "eleven_v3": 1.0,
               "eleven_multilingual_v2": 1.0, "eleven_flash": 0.5, "eleven_turbo": 0.5}
_INFLIGHT: dict = {}


# ------------------------------------------------------------------------------------------ estimates
def multiplier(model: str | None, cfg: dict | None = None) -> float:
    """Credits a character for an ElevenLabs model; 0 for no model (Piper and other local / non-ElevenLabs voices)."""
    m = str(model or "").strip().lower()
    if not m:
        return 0.0
    table = dict(MULTIPLIERS)
    extra = (cfg or {}).get("eleven_credit_multipliers")
    if isinstance(extra, dict):
        table.update({str(k).lower(): float(v) for k, v in extra.items()})
    for k in sorted(table, key=len, reverse=True):
        if m.startswith(k):
            return float(table[k])
    return 1.0 if m.startswith("eleven") else 0.0


def call_credits(chars: int, model: str | None, cfg: dict | None = None) -> float:
    return round(max(0, int(chars or 0)) * multiplier(model, cfg), 1)


# ------------------------------------------------------------------------------------------ reading the plan
def _kv(ctx):
    return getattr(ctx, "db", None)


def _get(ctx, k):
    try:
        return _kv(ctx).kv_get(k) if _kv(ctx) is not None else None
    except Exception:                                    # noqa: BLE001
        return None


def _set(ctx, k, v) -> None:
    try:
        if _kv(ctx) is not None:
            _kv(ctx).kv_set(k, v)
    except Exception:                                    # noqa: BLE001
        log.warning("could not save %s", k)


def _json(raw):
    try:
        d = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def cached(ctx) -> dict | None:
    return _json(_get(ctx, KV_SUB))


def _checked(d: dict) -> float:
    return max(float(d.get("at") or 0), float(d.get("checked_at") or 0))


def stale(d: dict | None, now=time.time, ctx=None) -> bool:
    """No reading, last tried over 30 min ago, or a quota error seen since then."""
    if not d or now() - _checked(d) > REFRESH_S:
        return True
    q = _json(_get(ctx, KV_QUOTA_HIT)) if ctx is not None else None
    return bool(q and float(q.get("at") or 0) > _checked(d))


def parse(js: dict, now=time.time) -> dict:
    """The fields we keep from GET /v1/user/subscription (ElevenLabs API reference: user/subscription)."""
    ext = js.get("max_credit_limit_extension")
    if ext is None:                                      # the older (deprecated) fields
        ext = js.get("max_character_limit_extension")
    overage = bool(js.get("can_extend_character_limit")) and ext not in (0, "0", None)
    count, limit = int(js.get("character_count") or 0), int(js.get("character_limit") or 0)
    return {"at": int(now()), "count": count, "limit": limit,
            "pct": round(100.0 * count / limit, 1) if limit > 0 else None,
            "reset": js.get("next_character_count_reset_unix"), "tier": str(js.get("tier") or "")[:30],
            "status": str(js.get("status") or "")[:20], "period": js.get("character_refresh_period") or
            js.get("billing_period") or "monthly_period", "overage": overage,
            "overage_cap": ext if overage else 0}


def _http_get(key: str, timeout: float = 8.0):
    import httpx
    r = httpx.get(f"{ELEVEN_API}/v1/user/subscription", headers={"xi-api-key": key}, timeout=timeout)
    try:
        js = r.json()
    except ValueError:
        js = {}
    return r.status_code, js


def _status_code(js) -> str:
    d = js.get("detail") if isinstance(js, dict) else None
    return str((d or {}).get("status") or "") if isinstance(d, dict) else ""


def refresh(ctx, key: str, now=time.time, get=None) -> dict | None:
    """Read the plan now and keep it. No permission: noted (said once by the bot), the last reading kept. Never
    raises; never logs the key."""
    if not key:
        return cached(ctx)

    def tried(old):                                      # a failed read is tried again in 30 min, not every minute
        old = dict(old or {})
        old["checked_at"] = int(now())
        _set(ctx, KV_SUB, json.dumps(old))
        return old
    try:
        code, js = (get or _http_get)(key)
    except Exception as e:                               # noqa: BLE001
        log.warning("ElevenLabs usage: not read (%s)", type(e).__name__)
        return tried(cached(ctx))
    if code == 200 and isinstance(js, dict) and "character_limit" in js:
        d = parse(js, now)
        _set(ctx, KV_SUB, json.dumps(d))
        log.info("ElevenLabs usage: %s%% of %s credits (%s), resets %s", d["pct"], d["limit"], d["tier"] or "?",
                 d["reset"])
        return d
    old = cached(ctx) or {}
    if code in (401, 403) and (_status_code(js) in ("missing_permissions", "") or code == 403):
        if not old.get("noperm"):
            log.warning("ElevenLabs usage: the key can't read the plan (HTTP %s %s) - the 'User' read permission "
                        "is needed; calls carry on", code, _status_code(js) or "")
        old.update(noperm=True)
        return tried(old)
    log.warning("ElevenLabs usage: HTTP %s %s", code, _status_code(js))
    return tried(old)


def refresh_in_background(ctx, key: str, spawn=None, now=time.time) -> bool:
    """One refresh at a time per process (a minute apart at most); never delays the caller."""
    if not key or now() - _INFLIGHT.get("at", 0) < 60:
        return False
    _INFLIGHT["at"] = now()
    (spawn or (lambda fn: threading.Thread(target=fn, name="eleven-usage", daemon=True).start()))(
        lambda: refresh(ctx, key, now=now))
    return True


# ------------------------------------------------------------------------------------------ what calls do
def cheap_reason(ctx, cfg: dict | None = None, now=time.time) -> str | None:
    """Why a call should start on the cheapest voice (None: the normal voice)."""
    forced = (cfg or {}).get("flash_reason")
    if forced:                                           # LOOPBACK: robot test calls on Flash, in the SAME voice
        return str(forced)[:80]
    d = cached(ctx) or {}
    at = float((cfg or {}).get("eleven_cheap_at_pct") or CHEAP_AT)
    if d.get("pct") is not None and float(d["pct"]) >= at and not _reset_passed(d, now):
        return f"ElevenLabs credits {float(d['pct']):.0f}% used"
    q = _json(_get(ctx, KV_QUOTA_HIT))
    if q and float(q.get("at") or 0) > float(d.get("at") or 0) and now() - float(q.get("at") or 0) < 86400:
        return f"ElevenLabs refused a call ({str(q.get('why') or 'quota')[:50]})"
    return None


def _reset_passed(d: dict, now=time.time) -> bool:
    try:
        return bool(d.get("reset")) and now() >= float(d["reset"])
    except (TypeError, ValueError):
        return False


def note_quota(ctx, why: str, now=time.time) -> None:
    _set(ctx, KV_QUOTA_HIT, json.dumps({"at": int(now()), "why": clean(why)[:80]}))


def note_refused_all(ctx, why: str, now=time.time) -> None:
    _set(ctx, KV_REFUSED, json.dumps({"at": int(now()), "why": clean(why)[:80]}))


def note_resumed(ctx, now=time.time) -> None:
    _set(ctx, KV_REFUSED, "")
    _set(ctx, KV_RESUMED, json.dumps({"at": int(now())}))


def voice_block(ctx) -> str | None:
    """Why no call may start (Sarah's voice refused on every model, not heard again since), else None."""
    r = _json(_get(ctx, KV_REFUSED))
    if not r or not r.get("at"):
        return None
    why = clean(r.get("why"))[:50]
    return f"{BLOCK_REASON}" + (f" ({why})" if why else "")


_KEYISH = re.compile(r"(sk_|xi-api-key[=: ]*)[A-Za-z0-9_\-]{6,}")


def clean(s) -> str:
    """Never a key in a log, kv or message."""
    return _KEYISH.sub(r"\1…", str(s or ""))


# ------------------------------------------------------------------------------------------ what Ray reads
def _date(unix) -> str:
    import datetime
    try:
        t = datetime.datetime.fromtimestamp(float(unix), datetime.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return "?"
    try:
        from zoneinfo import ZoneInfo
        t = t.astimezone(ZoneInfo("Europe/London"))
    except Exception:                                    # noqa: BLE001 - no tz data: the UTC date
        log.debug("no Europe/London time zone data")
    return f"{t.day} {t:%b}"


def _recent_call_credits(ctx, limit: int = 20) -> list[float]:
    out = []
    try:
        rows = ctx.db.all("SELECT metrics FROM voice_calls WHERE metrics IS NOT NULL ORDER BY id DESC LIMIT 200")
    except Exception:                                    # noqa: BLE001 - no calls table yet
        return out
    for r in rows:
        try:
            v = float((json.loads(r["metrics"]) or {}).get("tts_credits_est") or 0)
        except (TypeError, ValueError, KeyError):
            continue
        if v > 0:
            out.append(v)
        if len(out) >= limit:
            break
    return out


def projection(ctx, d: dict, now=time.time) -> dict:
    """Credits a call (recent average), calls the rest of the allowance covers, and where this month's pace ends."""
    out: dict = {}
    per = _recent_call_credits(ctx)
    if per:
        out["per_call"] = round(sum(per) / len(per))
        if d.get("limit"):
            out["calls_left"] = max(0, int((d["limit"] - d["count"]) / max(out["per_call"], 1)))
    try:
        period = PERIOD_S.get(str(d.get("period")), PERIOD_S["monthly_period"])
        start = float(d["reset"]) - period
        elapsed = max(now() - start, 3600.0)
        if d.get("pct") is not None and elapsed < period:
            out["pace_pct"] = round(float(d["pct"]) * period / elapsed)
        import datetime
        since = datetime.datetime.fromtimestamp(start, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        n = ctx.db.one("SELECT COUNT(*) n FROM voice_calls WHERE started_at>=?", (since,))
        so_far = int((n or {})["n"] or 0) if n else 0
        out["calls_so_far"] = so_far
        if elapsed < period:
            out["calls_month_pace"] = round(so_far * period / elapsed)
    except Exception as e:                               # noqa: BLE001 - no reset date / no calls table
        log.debug("credits projection: %s", type(e).__name__)
    return out


def line(ctx, now=time.time) -> str | None:
    """'ElevenLabs: 42% of the month used, resets 16 Jan · …' for /calls and the morning digest (None: no reading)."""
    d = cached(ctx)
    if not d:
        return None
    if d.get("noperm") and d.get("pct") is None:
        return "ElevenLabs: usage not readable - the key needs the 'User' read permission (calls carry on)"
    if not d.get("at"):
        return None
    if d.get("pct") is None:
        return None
    s = f"ElevenLabs: {float(d['pct']):.0f}% of the month used, resets {_date(d.get('reset'))}"
    p = projection(ctx, d, now)
    if p.get("calls_left") is not None:
        s += f" · room for ~{p['calls_left']} more calls (~{p['per_call']} credits a call)"
    if p.get("calls_month_pace") is not None and p.get("calls_so_far"):
        s += f" · pace ~{p['calls_month_pace']} calls this month"
    if p.get("pace_pct") is not None:
        s += f", ~{min(p['pace_pct'], 999)}% of credits by reset"
    if voice_block(ctx):
        s += " · calls paused: voice refused (re-checked every 10 min)"
    elif float(d["pct"]) >= CHEAP_AT:
        s += " · calls on Flash (same voice) to save credits"
    elif not d.get("overage"):
        s += " · no overage: Flash from 98%"
    if now() - float(d.get("at") or 0) > 3 * REFRESH_S:
        s += f" (read {int((now() - float(d['at'])) // 3600)} h ago)"
    return s


# ------------------------------------------------------------------------------------------ the bot's half
def _voice_key(ctx):
    import os

    from .calls import cfg as voice_cfg
    from .naturalness import tts_choice
    cfg = voice_cfg(ctx)
    ch = tts_choice(cfg)
    if ch["provider"] != "elevenlabs":
        return None, cfg
    return os.environ.get(ch["key_env"] or "", "") or None, cfg


def bot_tick(ctx, send, now=time.time, spawn=None, key=None) -> list[str]:
    """Every Telegram poll: read the plan every 30 min (background), then tell Ray what's due - once at 80% and once
    at 95% a month, once that the key can't read usage, once each time every ElevenLabs voice refused a call."""
    sent: list[str] = []
    if key is None:
        key, _cfg = _voice_key(ctx)
    if not key:
        return sent
    if stale(cached(ctx), now, ctx):
        refresh_in_background(ctx, key, spawn=spawn, now=now)
    d = cached(ctx) or {}

    def tell(text):
        try:
            send(text, kind="alert")
            sent.append(text)
        except Exception as e:                           # noqa: BLE001
            log.warning("ElevenLabs credits note not sent (%s)", type(e).__name__)
    if d.get("noperm") and _get(ctx, KV_NOPERM_TOLD) != "1":
        _set(ctx, KV_NOPERM_TOLD, "1")
        tell("ℹ️ Sarah's ElevenLabs key can't read the plan's usage, so I can't warn you before the month's credits "
             "run out. Calls carry on. To fix: ElevenLabs → Developers → API keys → this key → allow 'User' (read).")
    elif d.get("pct") is not None and not d.get("noperm") and _get(ctx, KV_NOPERM_TOLD) == "1":
        _set(ctx, KV_NOPERM_TOLD, "")
    if d.get("pct") is not None and d.get("reset"):
        done = _json(_get(ctx, KV_ALERTED)) or {}
        this = [int(x) for x in done.get(str(d["reset"]), [])]
        for at in ALERT_AT:
            if float(d["pct"]) >= at and at not in this:
                this.append(at)
                _set(ctx, KV_ALERTED, json.dumps({str(d["reset"]): sorted(this)}))
                more = (" From 98% calls use the cheaper Flash model of the same voice; if the credits run out, "
                        "calls pause (never another voice)." if not d.get("overage")
                        else " Usage past 100% is billed on your plan.")
                tell(f"⚠️ ElevenLabs: {float(d['pct']):.0f}% of this month's voice credits used ({d['tier'] or 'plan'})"
                     f", resets {_date(d['reset'])}.{more}")
                break                                    # one message a tick (80 and 95 crossed at once: 95 next)
    r = _json(_get(ctx, KV_REFUSED))
    if r and r.get("at") and str(r.get("at")) != str(_get(ctx, KV_REFUSED_TOLD) or ""):
        _set(ctx, KV_REFUSED_TOLD, str(r.get("at")))
        tell(f"⚠️ ElevenLabs refused Sarah's voice on every model ({clean(r.get('why'))[:80]}). Calls are paused - "
             "she never uses another voice. They resume by themselves once a re-check (every 10 min) hears her "
             "voice again. Please check the ElevenLabs plan / credits.")
    ok = _json(_get(ctx, KV_RESUMED))
    if ok and ok.get("at") and str(ok.get("at")) != str(_get(ctx, KV_RESUMED_TOLD) or ""):
        _set(ctx, KV_RESUMED_TOLD, str(ok.get("at")))
        if _get(ctx, KV_REFUSED_TOLD):                   # only after Ray heard they were paused
            tell("✅ Sarah's voice speaks again: calls have resumed.")
    return sent
