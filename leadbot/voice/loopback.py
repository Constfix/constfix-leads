"""LOOPBACK 17 Dec (Ray 13:21 "keep testing grace yourself ... without me testing it"; 13:24 "do both"): Sarah rings a
ROBOT test caller for real - through Asterisk and her whole live pipeline - as often as needed, scored automatically.

  `python -m leadbot.voice.loopback --report [--persona X] [--max-calls N] [--mode local|telnyx] [--v4]`
  queues N robot calls (the leadbot container), the voice-agent places them one at a time, and the report prints each
  call's scores (loopback_score.py) and today's credits. --max-calls 0 = the stored results only.

Two modes (limits voice.loopback):
  local  (ON, free) - Asterisk originates Local/<robot call id>@constfix-robot/n into constfix-ai: Sarah's side is
         exactly a real call (Dial(WebSocket/constfix-agent/c(slin16)...)); the other half is the robot (robot.py)
         on WebSocket/constfix-robot/c(alaw), so Asterisk transcodes both ways through G.711 a-law 8 kHz. No Telnyx.
  telnyx (built OFF: limits telnyx_enabled + Settings 'AI calls: robot test calls ring back in' = yes) - Sarah dials
         ConstFix's OWN number on the switchboard; Telnyx brings the call back to this Asterisk (context constfix-in),
         where only a call FROM our own number, while a robot call is expected (a global that lapses in 45 s), goes to
         the robot; every other incoming call is still refused as busy.

SCALE 17 Dec (Ray 14:17: "robot tests do 1000 calls a day to sarah so it keeps improving, rapidly"):
  - the robot scheduler (dial_round, in the voice-agent's dialler) keeps robot calls going back to back, up to
    voice.loopback.per_day (1000) and `parallel` (1-2) at a time, persona mix weighted to what fails most;
  - Sarah's voice on robot calls: local Piper in a FEMALE British test voice (sarah_test_voice) for behaviour runs -
    no ElevenLabs credits; her real Grace voice (Flash, same voice) only for grace_per_day sound checks (10). Real
    calls and the voice lock are never touched (this is the robot path's own voice);
  - hearing on robot calls: local whisper only, never Scribe (Scribe costs money);
  - model spend: Sarah's and the robot persona's on robot calls is recorded as provider 'llm_robot' (its own line,
    outside the checker / calls' monthly AI cap so it can never starve them) and capped at llm_usd_per_day ($10);
  - a real call always comes first: robot calls on the line are hung up the moment a real call is queued, and never
    run in Ray's real-call window once real calls are on (voice.test_only false);
  - `--summary` ranks the day's failure types with example call ids; the morning digest gets one line.

Safety:
  - robot calls dial ONLY the loopback target: Local/<int>@constfix-robot/n, or our own caller-ID number on the
    switchboard (robot_endpoint / assert_loopback) - never a consent row, never Ray's test phone, never 020 8144 8113;
  - their call rows live in their own SQLite file (data-run/voice-robot.sqlite: voice_calls / call_consent for
    Sarah's session + voice_robot_calls for the scores), so they are never leads, attempts, hand-offs or report rows
    on the live database (kept keep_days, then deleted);
  - caps (limits voice.loopback, per UK day): robot calls per_day (local) / telnyx_per_day, Grace sound checks
    grace_per_day + ElevenLabs characters el_chars_per_day, Telnyx £, model $ (llm_usd_per_day);
  - Sarah speaks to nobody but the robot: her side of a robot call stays silent unless the robot itself answered.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("leadbot.voice.loopback")

ROBOT_DB = "voice-robot.sqlite"
TOKEN_PREFIX = "rb-"
LOCAL_CONTEXT = "constfix-robot"
LOCAL_RX = re.compile(r"^Local/\d{1,9}@constfix-robot/n$")
NEVER = ("2081448113",)
ACTIVE = ("queued", "dialing", "in_call", "scoring")
ON_LINE = ("dialing", "in_call")
GRACE = ("flash", "v4")                                  # robot calls in Sarah's real (ElevenLabs) voice
SPEND = "llm_robot"                                      # spend.provider of every model call a robot call makes
DEFAULTS = {"enabled": True, "per_day": 1000, "auto": True, "parallel": 1, "telnyx_enabled": False,
            "telnyx_per_day": 3, "telnyx_gbp_per_day": 0.5, "telnyx_gbp_per_leg_min": 0.02, "grace_per_day": 10,
            "el_chars_per_day": 8000, "el_chars_reserve": 900, "v4_per_day": 3,
            "sarah_test_voice": "en_GB-cori-medium", "robot_voice": "en_GB-northern_english_male-medium",
            "max_call_s": 120, "llm_usd_per_day": 10.0, "robot_model": "", "llm_calls_per_call": 6,
            "llm_calls_per_day": 60, "queued_max_min": 15, "keep_days": 14, "robot_stt_model": "tiny.en",
            "pause_after_failures": 5, "pause_min": 30, "recycle_mb": 2300,
            "llm_share": 0.2, "bughunt_share": 0.3, "natural_judge": True, "background_share": 0.5, "accents": True, "persona_gen_per_day": 8, "voices_loaded": 3,
            "voices_disk_mb": 1200, "focus_share": 0.4, "opening_test": True, "scribe_share": 0.2,
            "scribe_s_per_day": 1800, "decider_share": 0.15}
SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_robot_calls (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,          -- UTC
  day TEXT NOT NULL,                 -- UK date: the daily caps
  mode TEXT NOT NULL,                -- local | telnyx
  persona TEXT NOT NULL,
  tts TEXT NOT NULL DEFAULT 'flash', -- flash (Sarah's same voice on Flash) | v4
  batch TEXT,
  state TEXT NOT NULL,               -- queued | dialing | in_call | scoring | done | failed | skipped
  why TEXT,
  token TEXT UNIQUE,                 -- Sarah's call token (rb-...)
  sarah_call_id INTEGER,             -- voice_calls.id in THIS robot database
  channel TEXT,
  dialed_at TEXT, answered_at TEXT, ended_at TEXT,
  line TEXT,                         -- json: the robot's timeline of the line
  scores TEXT,                       -- json: loopback_score.score()
  fails INTEGER,
  el_chars INTEGER NOT NULL DEFAULT 0,
  telnyx_gbp REAL NOT NULL DEFAULT 0,
  llm_calls INTEGER NOT NULL DEFAULT 0,
  llm_usd REAL NOT NULL DEFAULT 0,   -- model spend of this call (Sarah + the robot persona), provider llm_robot
  cpu TEXT                           -- json: the voice-agent's CPU during the call (cores, cgroup throttling)
);
"""
ADDED = (("llm_usd", "REAL NOT NULL DEFAULT 0"), ("cpu", "TEXT"), ("spec", "TEXT"))
# ROBOT-PLUS: persona cards written by the cheap model (generate_cards), picked for model-played calls
PERSONA_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_robot_personas (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  day TEXT NOT NULL,
  card TEXT NOT NULL,                -- json: type, firm, role, mood, openness, concerns, quirks, hard, style
  active INTEGER NOT NULL DEFAULT 1
);
"""


class LoopbackError(RuntimeError):
    pass


def cfg(ctx) -> dict:
    from collections.abc import Mapping

    from ..limits import thaw
    v = ctx.limits.get("voice", "loopback", default=None)
    c = {**DEFAULTS, **(thaw(v) if isinstance(v, Mapping) else {})}
    if isinstance(v, Mapping) and "per_day" not in v and "local_per_day" in v:   # release 1815's name
        c["per_day"] = v["local_per_day"]
    c["parallel"] = max(1, min(2, int(c.get("parallel") or 1)))
    return c


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _today(ctx) -> str:
    return ctx.now().date().isoformat()


# ---------------------------------------------------------------- the robot database
def robot_db_path(ctx) -> Path:
    return Path(str(ctx.settings.db_path)).with_name(ROBOT_DB)


def _robot_db_class():
    from ..db import DB

    class RobotDB(DB):
        """Sarah's robot test calls only. kv reads fall through to the live database (her locked voice, Ray's
        settings, 'paused'), so her session behaves exactly as on a real call; every write stays here."""

        def __init__(self, path, live=None):
            self.live = live
            super().__init__(path)

        def kv_get(self, key, default=None):
            v = super().kv_get(key, None)
            if v is None and self.live is not None:
                try:
                    return self.live.kv_get(key, default)
                except Exception:                        # noqa: BLE001
                    return default
            return default if v is None else v
    return RobotDB


_DBS: dict = {}


def robot_db(ctx):
    """The robot database (created on first use, once per process)."""
    path = str(robot_db_path(ctx))
    db = _DBS.get(path)
    if db is None:
        from . import calls
        db = _robot_db_class()(path, live=ctx.db)
        calls.ensure(db)
        db.executescript(SCHEMA)
        db.executescript(PERSONA_SCHEMA)
        have = {r[1] for r in db.all("PRAGMA table_info(voice_robot_calls)")}
        for col, kind in ADDED:                          # a robot database made by release 1815
            if col not in have:
                db.execute(f"ALTER TABLE voice_robot_calls ADD COLUMN {col} {kind}")
        _DBS[path] = db
    return db


def robot_ctx(ctx, rdb=None):
    """The context for Sarah's side of a robot call: the same limits, settings and model client, the robot DB."""
    import dataclasses
    rdb = rdb or robot_db(ctx)
    if dataclasses.is_dataclass(ctx):
        return dataclasses.replace(ctx, db=rdb)
    from .simulate import _shadow
    return _shadow(ctx, rdb)


def is_robot_token(token: str | None) -> bool:
    return bool(token) and str(token).startswith(TOKEN_PREFIX)


def call_ctx(ctx, token: str | None):
    """agent.on_call: the context a call's audio belongs to - the robot database for a robot token, else ctx."""
    if not is_robot_token(token) or not robot_db_path(ctx).exists():
        return ctx
    return robot_ctx(ctx)


def row_for_token(rdb, token: str | None):
    return rdb.one("SELECT * FROM voice_robot_calls WHERE token=?", (str(token or "")[:64],))


def robot_on_line(rctx, token: str | None, wait_s: float = 3.0, sleep=time.sleep, clock=time.monotonic) -> bool:
    """Sarah speaks on a robot call ONLY once the robot itself has answered the other end (its row is 'in_call'):
    if anything else picked up (a Telnyx number routed somewhere else), she says nothing and the call ends."""
    t0 = clock()
    while True:
        try:
            r = row_for_token(rctx.db, token)
        except Exception:                                # noqa: BLE001
            r = None
        if r is not None and r["state"] in ("in_call", "scoring"):
            return True
        if clock() - t0 >= wait_s:
            return False
        sleep(0.1)


def scribe_s_today(rdb, since_utc: str) -> float:
    """Seconds of robot-call audio Sarah heard with Scribe since since_utc (the robot database's call metrics)."""
    try:
        return float(rdb.scalar("SELECT SUM(COALESCE(json_extract(metrics,'$.scribe_s'), 0)) FROM voice_calls "
                                "WHERE started_at >= ?", (since_utc,), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        return 0.0


def robot_scribe(c: dict, rctx, token: str | None) -> bool:
    """HEARING-10 17 Dec: a share of robot calls (voice.loopback.scribe_share, default 0.2) hear with Scribe like real
    calls, so the robot's results reflect live hearing - picked by the call's token (the same answer every time it is
    asked), and only while today's Scribe audio on robot calls is under scribe_s_per_day (default 30 min, ~$0.14)."""
    lc = {**DEFAULTS, **((c or {}).get("loopback") or {})}
    try:
        share = max(0.0, min(1.0, float(lc.get("scribe_share") or 0)))
        cap = float(lc.get("scribe_s_per_day") or 0)
    except (TypeError, ValueError):
        return False
    if share <= 0 or cap <= 0 or not token:
        return False
    import hashlib
    if int(hashlib.sha256(str(token).encode()).hexdigest()[:8], 16) % 1000 >= share * 1000:
        return False
    try:
        return scribe_s_today(rctx.db, _day_start_utc(rctx)) < cap
    except Exception:                                    # noqa: BLE001
        return False


def call_cfg(c: dict, rctx, token: str | None) -> dict:
    """Sarah's config for a robot call: hearing on local whisper - or, for a share of them (robot_scribe), Scribe as on
    a real call; her voice is the robot path's own (tts_factory) - Grace on Flash (credits.cheap_reason reads
    flash_reason) only for a sound check, v4 only when the batch asked. Nothing else changes, and nothing here reaches
    a real call."""
    try:
        row = row_for_token(rctx.db, token)
    except Exception:                                    # noqa: BLE001
        row = None
    out = {**c} if robot_scribe(c, rctx, token) else {**c, "stt_provider": "whisper"}
    out["robot_call"] = True                             # SARAH-VOICE: 'robot' switches (voice.brand_respell) read this
    tts = (row["tts"] if row is not None else None) or "piper"
    if tts == "flash":
        out["flash_reason"] = "robot test call: Flash, same voice (limits voice.loopback.grace_per_day)"
    return out


def tts_factory(c: dict, rctx, token: str | None, ctx=None):
    """None = Sarah's own voice path (Grace: a sound check); else a builder of her local Piper test voice."""
    try:
        row = row_for_token(rctx.db, token)
    except Exception:                                    # noqa: BLE001
        row = None
    if row is not None and row["tts"] in GRACE:
        return None
    name = str(cfg(ctx or rctx).get("sarah_test_voice") or DEFAULTS["sarah_test_voice"])
    return lambda: piper_tts(c, name)


def piper_tts(c: dict, name: str, cls=None):
    """Sarah's behaviour-test voice: local Piper (a British female voice), the same text transforms as her real voice.
    The voice files come from the robot's voice cache (fetched once); Pipecat loads them for the call."""
    from .agent import spoken_voice
    if cls is None:
        from pipecat.services.piper.tts import PiperTTSService as cls
        cache_piper_loads()
    cls = piper_respelled(cls)
    v = robot_voice(name)
    v.fetch_files()
    kw: dict = {"download_dir": Path(v.dir)}
    S = getattr(cls, "Settings", None)
    if S is not None:
        kw["settings"] = S(voice=name)
    else:
        kw["voice_id"] = name
    svc = spoken_voice(cls, c, **kw)
    pol = getattr(svc, "leadbot_voice", None)
    if pol is not None:
        pol.voice = f"piper {name} (robot test voice)"
    return svc


PIPER_RESPELL = re.compile(r"\bConst[- ]?fix\b", re.I)


def piper_respell(text: str) -> str:
    """LOOPBACK6 (approved 17 Dec): Piper says 'Const-fix' so it is heard as 'ComeFix'; 'Const Fix' is clearer. Robot
    calls' Piper voice only - Sarah's real voice keeps naturalness.speak_text's respelling."""
    return PIPER_RESPELL.sub("Const Fix", str(text))


_RESPELLED: dict = {}


def piper_respelled(cls):
    """cls with run_tts saying piper_respell(text) (the text the voice is given; one subclass per class)."""
    if getattr(cls, "_leadbot_respell", False):
        return cls
    if cls not in _RESPELLED:
        async def run_tts(self, text, *a, **kw):
            async for frame in super(sub, self).run_tts(piper_respell(text), *a, **kw):
                yield frame
        sub = type(getattr(cls, "__name__", "PiperTTSService"), (cls,), {"run_tts": run_tts, "_leadbot_respell": True})
        _RESPELLED[cls] = sub
    return _RESPELLED[cls]


_PIPER_LOADED: dict = {}


def cache_piper_loads(module=None) -> bool:
    """LOOPBACK3 17 Dec (the voice-agent grew from 1.2 to 2.4 GB in ~6 robot calls and restarted at 15:32 UTC):
    Pipecat's PiperTTSService loads the voice model afresh for every call. Robot calls build one each call, so the
    loaded voice is kept and reused (one per voice file, for the process). Only Piper is affected - Sarah's real
    calls never use it. -> True once patched."""
    import threading
    if module is None:
        import pipecat.services.piper.tts as module
    pv = getattr(module, "PiperVoice", None)
    if pv is None or getattr(pv, "_leadbot_cached", False):
        return bool(pv is not None)
    lock = threading.Lock()
    real = pv.load

    class CachedPiperVoice:
        _leadbot_cached = True

        @staticmethod
        def load(path, *a, **kw):
            key = (str(path), repr(a), repr(sorted(kw.items())))
            with lock:
                if key not in _PIPER_LOADED:
                    _PIPER_LOADED[key] = real(path, *a, **kw)
                return _PIPER_LOADED[key]

        def __getattr__(self, name):                     # pragma: no cover - only .load is used by Pipecat
            return getattr(pv, name)
    module.PiperVoice = CachedPiperVoice
    return True


def _rid(rdb, token: str | None) -> int | None:
    try:
        r = row_for_token(rdb, token)
    except Exception:                                    # noqa: BLE001
        r = None
    return int(r["id"]) if r is not None else None


def _llm(ctx, model: str | None = None):
    from ..llm import LLM
    base = getattr(ctx, "llm", None)
    model = model or str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
    return LLM(getattr(base, "provider", None) or ctx.settings.llm_provider,
               getattr(base, "key", None) or ctx.settings.llm_key, model, db=ctx.db)


def sarah_llm(ctx, rid: int | None = None):
    """Sarah's model for a robot call: exactly a real call's (session.make_llm, LATENCY 17 Dec: the kept-open
    connection, the shared prompt cache, the per-answer timings) - only the spend differs: provider llm_robot, purpose
    voice_robot_sarah#<robot call id>, so robot calls never use (nor get blocked by) the monthly AI cap."""
    from .session import make_llm
    # SARAH-TIMING 18 Dec: limits voice.loopback.sarah_model - a model for Sarah on robot calls only (e.g. to prove a
    # new one before real calls get it); empty = voice.model, exactly as real calls
    model = str(cfg(ctx).get("sarah_model") or "").strip() or None
    return make_llm(ctx, purpose=f"voice_robot_sarah#{rid}" if rid else "voice_robot_sarah", spend_provider=SPEND,
                    model=model)


def _day_start_utc(ctx) -> str:
    d = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def llm_usd_today(ctx) -> float:
    try:
        return float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND ts>=?",
                                   (SPEND, _day_start_utc(ctx)), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        return 0.0


def llm_usd_call(ctx, rid: int) -> float:
    try:
        return float(ctx.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND note LIKE ?",
                                   (SPEND, f"%#{int(rid)}"), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        return 0.0


def busy(ctx) -> bool:
    """A robot call queued for dialling right now or on the line (read-only; no file = none)."""
    path = robot_db_path(ctx)
    if not path.exists():
        return False
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            return bool(con.execute("SELECT 1 FROM voice_robot_calls WHERE state IN ('dialing','in_call') "
                                    "LIMIT 1").fetchone())
        finally:
            con.close()
    except sqlite3.Error:
        return False


# ---------------------------------------------------------------- caps
def usage(ctx, rdb=None, day: str | None = None) -> dict:
    rdb = rdb or robot_db(ctx)
    day = day or _today(ctx)
    c = cfg(ctx)
    rows = rdb.all("SELECT mode, tts, state, dialed_at, el_chars, telnyx_gbp, llm_calls FROM voice_robot_calls "
                   "WHERE day=?", (day,))
    counted = [r for r in rows if r["state"] in ACTIVE or r["state"] == "done" or
               (r["state"] == "failed" and r["dialed_at"])]
    active = [r for r in rows if r["state"] in ACTIVE]
    est_tel = _telnyx_est(c, float(c["max_call_s"]))
    return {"local": sum(1 for r in counted if r["mode"] == "local"),
            "telnyx": sum(1 for r in counted if r["mode"] == "telnyx"),
            "grace": sum(1 for r in counted if r["tts"] in GRACE),
            "v4": sum(1 for r in counted if r["tts"] == "v4"),
            "el_chars": sum(int(r["el_chars"] or 0) for r in rows),
            "el_reserved": int(c["el_chars_reserve"]) * sum(1 for r in active if r["tts"] in GRACE),
            "telnyx_gbp": round(sum(float(r["telnyx_gbp"] or 0) for r in rows), 3),
            "telnyx_reserved": round(est_tel * sum(1 for r in active if r["mode"] == "telnyx"), 3),
            "llm_calls": sum(int(r["llm_calls"] or 0) for r in rows),
            "llm_usd": round(llm_usd_today(ctx), 4)}


def _telnyx_est(c: dict, seconds: float) -> float:
    """Both legs (out and back in), each rounded up to the minute."""
    return 2 * math.ceil(max(1.0, seconds) / 60.0) * float(c.get("telnyx_gbp_per_leg_min") or 0)


def cap_why(ctx, mode: str, voice: str = "piper", rdb=None) -> str | None:
    """None = one more robot call of this kind fits today's caps; else why not. voice: piper | flash | v4."""
    c = cfg(ctx)
    if voice is True:                                    # release 1815's v4 flag
        voice = "v4"
    elif voice in (False, None):
        voice = "piper"
    if not c.get("enabled"):
        return "robot test calls are OFF (limits voice.loopback.enabled)"
    if mode not in ("local", "telnyx"):
        return f"unknown mode {mode!r}"
    if mode == "telnyx":
        why = telnyx_ready(ctx)
        if why:
            return why
    u = usage(ctx, rdb)
    per = int(c["per_day"] if mode == "local" else c["telnyx_per_day"])
    if u[mode] >= per:
        return f"today's {mode} robot calls used ({u[mode]}/{per}, limits voice.loopback.{'per_day' if mode == 'local' else 'telnyx_per_day'})"
    usd = float(c["llm_usd_per_day"])
    if u["llm_usd"] >= usd:
        return f"today's model budget for robot calls used (${u['llm_usd']:.2f}/${usd:.2f}, llm_usd_per_day)"
    if voice in GRACE:
        if u["grace"] >= int(c["grace_per_day"]):
            return f"today's Grace sound checks used ({u['grace']}/{c['grace_per_day']}): Piper test voice only"
        if voice == "v4" and u["v4"] >= int(c["v4_per_day"]):
            return f"today's v4 robot calls used ({u['v4']}/{c['v4_per_day']})"
        cap = int(c["el_chars_per_day"])
        if u["el_chars"] + u["el_reserved"] + int(c["el_chars_reserve"]) > cap:
            return f"today's ElevenLabs characters for robot calls used ({u['el_chars']}/{cap})"
    if mode == "telnyx":
        gcap = float(c["telnyx_gbp_per_day"])
        if u["telnyx_gbp"] + u["telnyx_reserved"] + _telnyx_est(c, float(c["max_call_s"])) > gcap + 1e-9:
            return f"today's Telnyx budget for robot calls used (£{u['telnyx_gbp']:.2f}/£{gcap:.2f})"
    return None


def telnyx_ready(ctx, env=None) -> str | None:
    env = os.environ if env is None else env
    if not cfg(ctx).get("telnyx_enabled"):
        return "Telnyx robot calls are OFF (limits voice.loopback.telnyx_enabled; see OPEN DECISIONS)"
    if str(env.get("SIP_ROBOT_INBOUND") or "").strip().lower() != "yes":
        return "Settings 'AI calls: robot test calls ring back in' is not yes (the line refuses incoming calls)"
    try:
        own_number(env)
    except LoopbackError as e:
        return str(e)
    return None


# ---------------------------------------------------------------- the ONLY numbers a robot call can dial
def _digits(s) -> str:
    return "".join(ch for ch in str(s or "") if ch.isdigit())


def own_number(env=None) -> str:
    """ConstFix's own caller-ID number (+E.164) - the Telnyx loopback target; refused if it is 020 8144 8113 or Ray's
    own test phone."""
    from .transports import e164_caller
    env = os.environ if env is None else env
    own = e164_caller(str(env.get("SIP_CALLER_ID") or ""))
    d = _digits(own)
    if len(d) < 8:
        raise LoopbackError("no caller ID set (Settings 'AI calls: number to show')")
    if d.lstrip("0").removeprefix("44") in NEVER:
        raise LoopbackError("caller ID 020 8144 8113 is never used")
    test = _digits(env.get("VOICE_TEST_NUMBER"))
    if test and (test == d or test.lstrip("0").removeprefix("44") == d.lstrip("0").removeprefix("44")):
        raise LoopbackError("the caller ID is Ray's own test phone: a robot call would ring him")
    return own


def robot_endpoint(row, env=None) -> str:
    """Where a robot call goes. Built from the robot row's id and mode only - there is no number argument."""
    from .transports import dial_string
    mode = row["mode"]
    if mode == "local":
        ep = f"Local/{int(row['id'])}@{LOCAL_CONTEXT}/n"
    elif mode == "telnyx":
        ep = f"PJSIP/{dial_string(own_number(env))}@switchboard"
    else:
        raise LoopbackError(f"unknown robot mode {mode!r}")
    assert_loopback(ep, env)
    return ep


def assert_loopback(endpoint: str, env=None) -> None:
    """The last check before Asterisk is asked: a robot call reaches only the robot (Local) or our own number."""
    from .transports import dial_string
    if LOCAL_RX.match(str(endpoint or "")):
        return
    try:
        own = f"PJSIP/{dial_string(own_number(env))}@switchboard"
    except LoopbackError:
        own = None
    if own and endpoint == own:
        return
    raise LoopbackError("robot calls only dial the loopback target")


def originate(row, token: str, http=None, env=None, ari: str | None = None) -> str:
    """Asterisk places the robot call into constfix-ai (Sarah's side, as a real call). -> channel id."""
    import httpx

    from .transports import ARI_URL, e164_caller
    env = os.environ if env is None else env
    ari = (ari or ARI_URL).rstrip("/")
    ep = robot_endpoint(row, env)
    assert_loopback(ep, env)
    http = http or httpx.Client(timeout=20)
    auth = ("constfix", str(env.get("ASTERISK_ARI_PASSWORD") or ""))
    if row["mode"] == "telnyx":                          # the way back in: our own number, this robot call, 45 s
        digits = _digits(own_number(env))
        for k, v in (("ROBOT_CID", digits), ("ROBOT_EXPECT_UNTIL", str(int(time.time()) + 45)),
                     ("ROBOT_EXPECT", str(int(row["id"])))):
            r = http.post(f"{ari}/asterisk/variable", params={"variable": k, "value": v}, auth=auth)
            if r.status_code not in (200, 204):
                raise LoopbackError(f"Asterisk refused the robot set-up (HTTP {r.status_code})")
    params = {"endpoint": ep, "context": "constfix-ai", "extension": "s", "priority": "1",
              "timeout": "25" if row["mode"] == "telnyx" else "15"}
    caller = e164_caller(str(env.get("SIP_CALLER_ID") or ""))
    if row["mode"] == "telnyx" and caller:
        params["callerId"] = caller
    else:
        params["callerId"] = "ConstFix robot <0>"
    r = http.post(f"{ari}/channels", params=params, json={"variables": {"CALL_TOKEN": token}}, auth=auth)
    if r.status_code not in (200, 201):
        raise LoopbackError(f"Asterisk refused the robot call (HTTP {r.status_code})")
    try:
        return str((r.json() or {}).get("id") or "")
    except ValueError:
        return ""


# ---------------------------------------------------------------- queueing (any container)
def queue(ctx, personas: list[str], mode: str = "local", voice="piper", n: int = 1,
          batch: str | None = None, spec_fn=None) -> tuple[list[int], str | None]:
    """voice: piper (Sarah's local test voice, default) | flash (Grace, a sound check) | v4 (Grace on v4)."""
    from .robot_script import PERSONAS
    if voice is True:
        voice = "v4"
    elif voice in (False, None):
        voice = "piper"
    rdb = robot_db(ctx)
    batch = batch or secrets.token_hex(4)
    ids, why = [], None
    for i in range(max(0, int(n))):
        why = cap_why(ctx, mode, voice, rdb)
        if why:
            break
        p = personas[i % len(personas)]
        if p not in PERSONAS:
            why = f"unknown persona {p!r}"
            break
        spec = spec_fn(p) if spec_fn else (make_spec(ctx, p) if p in ("game", "bughunt", "decider", "hold") else None)
        ids.append(rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, batch, state, token, "
                              "spec) VALUES (?,?,?,?,?,?,?,?,?)",
                              (_utc(), _today(ctx), mode, p, voice, batch, "queued",
                               TOKEN_PREFIX + secrets.token_urlsafe(15), json.dumps(spec) if spec else None)))
    return ids, why


def rotate(ctx, keys: list[str]) -> list[str]:
    """Today's least-run personas first (stable), so repeated batches cover them all."""
    rdb = robot_db(ctx)
    n = {r["persona"]: r["k"] for r in rdb.all("SELECT persona, COUNT(*) k FROM voice_robot_calls WHERE day=? "
                                               "AND state!='skipped' GROUP BY persona", (_today(ctx),))}
    return sorted(keys, key=lambda k: (n.get(k, 0), keys.index(k)))


# ---------------------------------------------------------------- the voice-agent side
_VOICES: dict = {}
_PREP: dict = {}


def robot_voice(name: str):
    from .robot import RobotVoice
    v = _VOICES.get(name)
    if v is None:
        v = _VOICES[name] = RobotVoice(name)
    return v


def voice_ready(v, name: str, files_only: bool = False) -> tuple[bool, str | None]:
    """(ready, why not). A Piper voice is fetched (once, ~60 MB) - and for the robot's own voice loaded - in a
    background thread, so the dialler (and Ray's real calls behind it) never waits; the robot call stays queued."""
    import threading
    if files_only:
        if getattr(v, "has_files", lambda: True)():
            return True, None
    elif getattr(v, "_voice", True) is not None:
        return True, None
    key = (name, files_only)
    st = _PREP.get(key)
    if st is None or (not st["t"].is_alive() and st["err"]):
        if st is not None and st["err"]:
            _PREP.pop(key, None)
            return False, st["err"]
        st = {"err": None}

        def run():
            try:
                (v.fetch_files if files_only else v.ensure)()
            except Exception as e:                       # noqa: BLE001
                st["err"] = f"Piper voice {name} not available: {type(e).__name__}: {str(e)[:80]}"
        st["t"] = threading.Thread(target=run, name="robot-voice", daemon=True)
        _PREP[key] = st
        st["t"].start()
        return False, None
    if st["t"].is_alive():
        return False, None
    ok = getattr(v, "has_files", lambda: True)() if files_only else getattr(v, "_voice", None) is not None
    return ok, st["err"]


def robot_firm(spec: dict | None) -> dict | None:
    """SARAH-PITCH 18 Dec: the (invented, 'Example ...') firm a ROBOT-KNOWLEDGE game persona works at - its name and
    firm type - so Sarah's call row says what a real call-list row says ('what they do'), and her firm-type pitch angle
    is tested on every game call. None for the other personas (they keep robot_script.FIRM)."""
    card = (spec or {}).get("card") or {}
    if not card.get("rk"):
        return None
    try:
        from . import robot_personas as rp
        s = rp.rk_sample(card["rk"])
    except Exception:                                    # noqa: BLE001 - ROBOT-KNOWLEDGE unreadable: the old row
        return None
    return {"company": str(s.get("firm_name") or "")[:80] or None, "what_they_do": str(s.get("label") or "")[:120],
            "who": str(s.get("role") or "manager")[:60], "firm_type": s.get("firm_type")}


def _consent_row(rdb, spec: dict | None = None) -> int:
    from .robot_script import FIRM
    firm, number = robot_firm(spec), "robot-loopback"
    if firm:                                             # one row per invented firm (7 types x 3 names at most)
        number = f"robot-loopback:{firm['firm_type']}:{re.sub(r'[^a-z0-9]+', '-', str(firm['company']).lower())[:40]}"
    else:
        firm = FIRM
    r = rdb.one("SELECT id FROM call_consent WHERE number=?", (number,))
    if r is not None:
        return int(r["id"])
    return rdb.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, line, "
                      "test, state, imported_at, imported_by, team_briefed, team_briefed_source) "
                      "VALUES (?,?,?,?,?,date('now'),?,?,?,datetime('now'),?,?,?)",
                      (number, firm["company"], firm["what_they_do"], firm["who"],
                       "robot test caller (no real firm)", "robot", 1, "ok", "loopback", 1, "robot test"))


def _live_busy(ctx) -> bool:
    try:
        return bool(ctx.db.one("SELECT 1 FROM voice_calls WHERE state IN ('dialing','in_call') LIMIT 1"))
    except Exception:                                    # noqa: BLE001 - can't tell: not now
        return True


def housekeeping(ctx, rdb=None, now: float | None = None) -> None:
    rdb = rdb or robot_db(ctx)
    c = cfg(ctx)
    now = time.time() if now is None else now

    def ago(sec: float) -> str:
        return datetime.fromtimestamp(now - sec, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    rdb.execute("UPDATE voice_robot_calls SET state='skipped', why='not started within the time limit' "
                "WHERE state='queued' AND created_at < ?", (ago(60 * float(c["queued_max_min"])),))
    for r in rdb.all("SELECT id, sarah_call_id FROM voice_robot_calls WHERE state='dialing' AND dialed_at < ?",
                     (ago(60),)):
        rdb.execute("UPDATE voice_robot_calls SET state='failed', why=?, ended_at=? WHERE id=? AND state='dialing'",
                    ("the robot leg never answered (Asterisk dialplan constfix-robot / the /robot WebSocket, or "
                     "Telnyx did not bring the call back)", _utc(), r["id"]))
        _close_sarah(rdb, r["sarah_call_id"])
    for r in rdb.all("SELECT id, sarah_call_id FROM voice_robot_calls WHERE state='in_call' AND dialed_at < ?",
                     (ago(float(c["max_call_s"]) + 180),)):
        rdb.execute("UPDATE voice_robot_calls SET state='scoring', why='the robot leg did not end by itself' "
                    "WHERE id=? AND state='in_call'", (r["id"],))
    for r in rdb.all("SELECT * FROM voice_robot_calls WHERE state='scoring'"):
        sc = rdb.one("SELECT state FROM voice_calls WHERE id=?", (r["sarah_call_id"],)) if r["sarah_call_id"] else None
        if sc is not None and sc["state"] in ("dialing", "in_call") and (r["ended_at"] or "") > ago(30):
            continue                                     # her side is still writing its transcript / metrics
        try:
            score_row(ctx, rdb, r)
        except Exception as e:                           # noqa: BLE001 - one bad row never stops the loop
            rdb.execute("UPDATE voice_robot_calls SET state='failed', why=? WHERE id=?",
                        (f"scoring failed: {type(e).__name__}", r["id"]))
    rdb.execute("UPDATE voice_calls SET state='done', outcome=COALESCE(outcome,'no_conversation') "
                "WHERE state IN ('dialing','in_call') AND started_at < ?", (ago(float(c["max_call_s"]) + 600),))
    last = float(rdb.kv_get("robot.purged_at", "0") or 0) if hasattr(rdb, "kv_get") else 0.0
    if now - last >= 3600:                               # SCALE: ~1,000 calls a day - keep keep_days of them
        cut = ago(86400 * float(c["keep_days"]))
        rdb.execute("DELETE FROM voice_calls WHERE id IN (SELECT sarah_call_id FROM voice_robot_calls WHERE "
                    "created_at < ? AND sarah_call_id IS NOT NULL)", (cut,))
        rdb.execute("DELETE FROM voice_robot_calls WHERE created_at < ?", (cut,))
        rdb.execute("DELETE FROM events WHERE ts < ?", (cut,))
        rdb.execute("INSERT INTO kv(key, value) VALUES('robot.purged_at', ?) ON CONFLICT(key) DO UPDATE SET "
                    "value=excluded.value", (str(now),))


def _close_sarah(rdb, call_id) -> None:
    if call_id:
        rdb.execute("UPDATE voice_calls SET state='done', outcome=COALESCE(outcome,'no_conversation'), "
                    "ended_at=COALESCE(ended_at, ?) WHERE id=? AND state IN ('dialing','in_call')", (_utc(), call_id))


_FETCHED: dict = {}


def prefetch_whisper(name: str, fetch=None) -> None:
    """The robot's lighter speech-to-text model onto disk once, in the background, outside the model lock (until it
    is there the robot hears with Sarah's model)."""
    import threading
    if not name or name in _FETCHED:
        return
    _FETCHED[name] = True

    def run():
        try:
            from .agent import whisper_cached
            if whisper_cached(name):
                return
            if fetch is not None:
                fetch(name)
            else:
                from faster_whisper import download_model
                download_model(name)
        except Exception as e:                           # noqa: BLE001
            log.warning("robot hearing model %s not fetched: %s", name, type(e).__name__)
    threading.Thread(target=run, name="robot-stt", daemon=True).start()


def robot_time_why(ctx) -> str | None:
    """Robot calls never run while Ray's real calls are live in their window, nor while the bot is paused."""
    try:
        if ctx.paused:
            return "the bot is paused"
    except Exception:                                    # noqa: BLE001
        pass
    from . import calls
    v = calls.cfg(ctx)
    if v.get("enabled") and not v.get("test_only", True) and calls.in_window(ctx) is None:
        return "Ray's real-call window (real calls are on)"
    try:                                                 # HEARING-10: the hearing bench measures alone (CPU, timing)
        from . import hearbench
        if hearbench.running():
            return "the hearing bench is running"
    except Exception:                                    # noqa: BLE001
        pass
    return None


def persona_weights(rdb, keys: list[str], n: int = 300) -> dict:
    """SCALE: what fails most gets called most - weight 1 + 4 x the persona's share of calls with a FAIL (last n
    scored calls); a persona not run yet gets 3."""
    stats: dict = {}
    for r in rdb.all("SELECT persona, fails FROM voice_robot_calls WHERE state='done' ORDER BY id DESC LIMIT ?",
                     (int(n),)):
        s = stats.setdefault(r["persona"], [0, 0])
        s[0] += 1
        s[1] += 1 if (r["fails"] or 0) > 0 else 0
    return {k: (1.0 + 4.0 * stats[k][1] / stats[k][0]) if stats.get(k) else 3.0 for k in keys}


def _spec_of(r) -> dict:
    try:
        return json.loads(r["spec"] or "{}") or {} if "spec" in r.keys() else {}
    except (ValueError, TypeError):
        return {}


def dim_weights(rdb, dim: str, keys: list[str], n: int = 400) -> dict:
    """ROBOT-PLUS: the hardest accents / moods / backgrounds / persona cards get picked most - weight 1 + 3 x the share
    of their recent calls with a FAIL; one not tried yet gets 2."""
    stats: dict = {}
    for r in rdb.all("SELECT spec, fails FROM voice_robot_calls WHERE state='done' AND spec IS NOT NULL "
                     "ORDER BY id DESC LIMIT ?", (int(n),)):
        k = _spec_of(r).get(dim)
        if k is None:
            continue
        st = stats.setdefault(k, [0, 0])
        st[0] += 1
        st[1] += 1 if (r["fails"] or 0) > 0 else 0
    return {k: (1.0 + 3.0 * stats[k][1] / stats[k][0]) if stats.get(k) else 2.0 for k in keys}


def accent_ok(ctx, key: str, rdb=None) -> bool | None:
    """A non-English voice's intelligibility check, kept in the robot database (None: not checked yet)."""
    v = (rdb or robot_db(ctx)).kv_get(f"robot.accent_ok.{key}")
    return None if v is None else v == "1"


def _objection(c: dict, rng) -> str | None:
    """SARAH-OBJECTIONS 6: a game buyer's pushback this call (robot_objections; limits voice.loopback.objection_share,
    default robot_objections.GAME_SHARE)."""
    from . import robot_objections as ro
    try:
        share = float(c.get("objection_share", ro.GAME_SHARE))
    except (TypeError, ValueError):
        share = ro.GAME_SHARE
    return ro.pick(rng, share)


def make_spec(ctx, persona: str, rng=None, rdb=None) -> dict:
    """ROBOT-PLUS: who calls this time - an accent, a mood, what's in the background, and for a model-played caller its
    persona card (library or generated) with hidden openness / concerns."""
    import random

    from . import robot_personas as rp
    from . import robot_voices as rv
    rng = rng or random.Random()
    rdb = rdb or robot_db(ctx)
    c = cfg(ctx)
    accents = [a[0] for a in rv.ACCENTS if not a[6] or accent_ok(ctx, a[0], rdb) is not False]
    accent = rv.pick(rng, dim_weights(rdb, "accent", accents), accents)
    spec: dict = {"accent": accent}
    if persona == "decider":                             # SARAH-QA: Ray's test calls - his clean line, an English
        from . import robot_script as rs                 # voice, Sarah's real opening (no A/B line), the client named
        eng = [a[0] for a in rv.ACCENTS if not a[6]]
        accent = rv.pick(rng, dim_weights(rdb, "accent", eng), eng)
        variant = rng.choices([v for v, _ in rs.DECIDER_VARIANTS], weights=[w for _, w in rs.DECIDER_VARIANTS],
                              k=1)[0]
        flow = rng.choices([f for f, _ in rs.DECIDER_FLOWS], weights=[w for _, w in rs.DECIDER_FLOWS], k=1)[0]
        from . import robot_objections as ro             # SARAH-OBJECTIONS 6: the 'obj' flow's objection
        return {"accent": accent, "mood": rng.choice(("neutral", "neutral", "cheerful")), "background": "none",
                "seed": rng.randint(1, 10 ** 6), "client": rng.choice(rs.DECIDER_CLIENTS), "variant": variant,
                "gap": rs.decider_gap(rng), "flow": flow, **({"objection": ro.pick(rng, 1.0)} if flow == "obj" else {})}
    if persona == "hold":                                # SARAH-QA: a receptionist, 5-50 s on hold, then back or
        from . import robot_script as rs                 # through to a second (different) English voice
        eng = [a[0] for a in rv.ACCENTS if not a[6]]
        accent = rv.pick(rng, dim_weights(rdb, "accent", eng), eng)
        return {"accent": accent, "accent2": rng.choice([a for a in eng if a != accent]), "mood": "neutral",
                "background": "none", "seed": rng.randint(1, 10 ** 6), "variant": rng.choice(("same", "through")),
                "hold_s": round(rng.uniform(5.0, 50.0), 1), "client": rng.choice(rs.DECIDER_CLIENTS)}
    if persona == "bughunt":                             # BUG-HUNT: 2-3 traps, the least-used ones more often
        from . import robot_bugs as rbug
        card = rbug.bug_card(rng, accent, weights=trap_weights(rdb))
        spec.update(card=card, card_key="bughunt", mood=card["mood"])
    elif persona == "game" and rk_ok():                    # LOOPBACK6: ROBOT-KNOWLEDGE's researched firm types
        from . import robot_knowledge as rk
        types = rk.firm_types()
        focus = focus_today(ctx, rdb)
        if focus.get("firm_type") in types and rng.random() < float(c.get("focus_share") or 0):
            ft = focus["firm_type"]                      # WEAK-SPOT: the type she does worst with, most days
        else:
            ft = rng.choices(types, weights=[dim_weights(rdb, "firm_type", types)[t] for t in types], k=1)[0]
        n = int(rdb.scalar("SELECT COUNT(*) FROM voice_robot_calls WHERE day=?", (_today(ctx),), 0) or 0)
        card = rp.rk_card(ft, f"{_today(ctx)}:{n}", n % 3 == 0, rng, accent)
        card["objection"] = _objection(c, rng)           # SARAH-OBJECTIONS 6: the pushback real callers raise
        spec.update(card=card, card_key=card["key"], firm_type=ft, mood=card["mood"])
    elif persona == "game":
        cards = {f"lib:{k}": v for k, v in rp.LIBRARY.items()}
        for r in rdb.all("SELECT id, card FROM voice_robot_personas WHERE active=1 ORDER BY id DESC LIMIT 40"):
            try:
                cards[f"gen:{r['id']}"] = json.loads(r["card"])
            except ValueError:
                continue
        keys = list(cards)
        ck = rng.choices(keys, weights=[dim_weights(rdb, "card", keys)[k] for k in keys], k=1)[0]
        card = rp.make_card(ck, rng, accent, cards[ck])
        card.pop("pack", None)                           # looked up again at call time (kept small in the row)
        card["objection"] = _objection(c, rng)           # SARAH-OBJECTIONS 6: the pushback real callers raise
        spec.update(card=card, card_key=ck, mood=card.get("mood") or "neutral")
    else:
        moods = list(rv.MOODS)
        spec["mood"] = rng.choices(moods, weights=[dim_weights(rdb, "mood", moods)[m] for m in moods], k=1)[0]
    if rng.random() < float(c.get("background_share") or 0):
        kinds = [k for k in rv.BACKGROUNDS if k != "none"]
        spec["background"] = rng.choices(kinds, weights=[dim_weights(rdb, "background", kinds)[k] for k in kinds],
                                         k=1)[0]
        spec["bg_db"] = round(rng.uniform(-25.0, -15.0), 1)
        spec["bg_accent"] = rng.choice([a[0] for a in rv.ACCENTS if a[1] == "en_GB-vctk-medium"])
    else:
        spec["background"] = "none"
    spec["seed"] = rng.randint(1, 10 ** 6)
    if c.get("opening_test", True):                      # LOOPBACK6: the best-opening test, balanced per persona
        spec["opening"] = pick_opening(rdb, persona, rng)
    return spec


# ---------------------------------------------------------------- LOOPBACK6 17 Dec: best opening, weak spots, coach
def rk_ok() -> bool:
    try:
        from . import robot_knowledge as rk
        return bool(rk.firm_types())
    except Exception:                                    # noqa: BLE001 - ROBOT-KNOWLEDGE not there: the library cards
        return False


# Ray's approved line + drafts for him to judge. ROBOT CALLS ONLY: real calls say an opening only once it is in
# script.APPROVED_OPENINGS (limits voice.opening_variant picks among those).
OPENINGS = {
    "approved": "Hi, it's Sarah from ConstFix, have you got two minutes?",
    "quick_one": "Hi, it's Sarah from ConstFix, is now an okay time for a quick one?",
    "what_we_do": "Hi, it's Sarah from ConstFix, we do repairs and maintenance for blocks in London. Have you got a "
                  "minute?",
    "straight": "Hello, it's Sarah at ConstFix, the repairs and maintenance firm. Is now okay for a quick chat?",
    # OPENINGS2 17 Dec (Ray 23:15 'get 10/10 opened'): 'straight' led on likeability (4.3 vs 2.0-3.3, n=10-13) -
    # three more drafts in its direction (who we are + why we're calling, plainly), robot calls only until Ray picks
    "list_reason": "Hi, it's Sarah from ConstFix, the London repairs and maintenance firm. I'm calling about your "
                   "contractor list, have you got a minute?",
    "who_sorts": "Hi, it's Sarah from ConstFix, we do repairs and maintenance for property managers in London. Who "
                 "looks after your contractors there?",
    "hiya_chat": "Hiya, it's Sarah from ConstFix. We're a London repairs and maintenance firm, is now an okay moment "
                 "for a quick chat?",
}


def pick_opening(rdb, persona: str, rng) -> str:
    """Balanced: the opening used least for this persona in the recent robot calls (ties at random)."""
    used = {k: 0 for k in OPENINGS}
    for r in rdb.all("SELECT spec FROM voice_robot_calls WHERE persona=? AND spec LIKE '%\"opening\"%' "
                     "ORDER BY id DESC LIMIT 400", (persona,)):
        k = _spec_of(r).get("opening")
        if k in used:
            used[k] += 1
    low = min(used.values())
    return rng.choice([k for k, v in used.items() if v == low])


def set_opening(rdb, sarah_call_id: int, variant: str) -> bool:
    """Sarah's opening for this robot call, ready before it rings (her natural-opening slot, through the same guard
    script.opening_ok as a model-written one)."""
    from . import script
    text = OPENINGS[variant]
    ok, why = script.opening_ok(text, True)
    r = rdb.one("SELECT metrics FROM voice_calls WHERE id=?", (sarah_call_id,))
    try:
        m = json.loads((r["metrics"] if r else None) or "{}") or {}
    except ValueError:
        m = {}
    m.update({"opening_variant": variant, "opening_natural": "robot opening test" if ok else f"test line refused: {why}"})
    if ok:
        m["opening_ready"] = text
    rdb.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps(m), sarah_call_id))
    return ok


def opening_result(line: dict, n: dict) -> dict:
    """Did the caller stay past 30 s (didn't hang up / refuse earlier), and was there talk-over at the start?"""
    ended = float(line.get("ended_s") or 0)
    by = str(line.get("hangup_by") or "")
    st = line.get("persona_state") or {}
    left_early = ended < 30 and (by.startswith("robot") or st.get("decision") in ("hang_up", "refuse"))
    start_over = bool(n.get("talked_over_hello")) or any(
        e.get("who") == "sarah" and e.get("t", 99) < 10 and any(
            r.get("who") == "robot" and r["t"] < e["t"] < r.get("end", r["t"]) for r in line.get("events") or [])
        for e in line.get("events") or [])
    return {"stayed_30s": not left_early, "start_talk_over": start_over}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[int, int]:
    """95% confidence interval of a rate, in % (Wilson)."""
    import math as _m
    if n <= 0:
        return (0, 100)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * _m.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (int(round(100 * max(0.0, c - h))), int(round(100 * min(1.0, c + h))))


def opening_stats(v: dict) -> dict:
    import statistics
    like = v["like"]
    ci = round(1.96 * statistics.stdev(like) / len(like) ** 0.5, 1) if len(like) > 1 else None
    return {"n": v["n"], "stayed_pct": int(round(100 * v["stayed"] / v["n"])) if v["n"] else None,
            "stayed_ci": wilson(v["stayed"], v["n"]), "won": v["won"], "sales": v["sales"],
            "won_ci": wilson(v["won"], v["sales"]), "like_avg": round(statistics.mean(like), 1) if like else None,
            "like_ci": ci, "start_over_pct": int(round(100 * v["start_over"] / v["n"])) if v["n"] else None}


# WEAK-SPOT TRAINING (Ray 16:53): what each kind of failure is tested by
FAIL_PERSONAS = {"no close": ("busy", "no_thanks", "hello_first"), "turn over": ("hello_first", "who_is_this"),
                 "phantom": ("noise", "echo"), "email captured": ("interested_email",),
                 "who is this": ("who_is_this", "talks_over"), "talked over": ("talks_over",),
                 "AI question": ("are_you_ai",), "kept talking after": ("hello_first", "busy"),
                 "slow replies": ("hello_first", "silent"), "opened": ("hello_first",),
                 "background": ("hello_first", "no_thanks"), "repeated": ("no_thanks", "busy")}


# NATURAL (Ray 23:02): which robots test each area the naturalness judge says holds Sarah back most
NATURAL_PERSONAS = {"timing": ("hello_first", "talks_over", "echo"), "wording": ("hello_first", "who_is_this"),
                    "listening": ("noise", "who_is_this", "talks_over"), "warmth": ("busy", "no_thanks"),
                    "repetition": ("no_thanks", "busy"), "ending": ("busy", "no_thanks")}


def weakest_type(ft: dict) -> str | None:
    """The firm type with the lowest win rate among those with at least 3 sales-game calls (fewer: any with one);
    ties -> the one with more calls."""
    for least in (3, 1):
        rated = [(g["won"] / g["sales"], -g["sales"], k) for k, g in ft.items() if g.get("sales", 0) >= least]
        if rated:
            return min(rated)[2]
    return None


def compute_focus(ctx, rdb, day: str | None = None) -> dict:
    """The weakest firm type (lowest win rate, at least 3 sales; else the one lost most) and the commonest fail type
    over the last day of robot calls -> today's focus."""
    from datetime import timedelta
    day = day or (ctx.now().date() - timedelta(days=1)).isoformat()
    s = summary(ctx, day, rdb)
    if not s["scored"]:
        s = summary(ctx, None, rdb)                      # nothing yesterday: today so far
    weakest = weakest_type(s["dims"].get("firm_type") or {})
    fail = s["types"][0][0] if s["types"] else None
    personas = next((v for k, v in FAIL_PERSONAS.items() if fail and k.lower() in fail.lower()), ())
    areas = (s.get("natural") or {}).get("areas") or []  # NATURAL: the area holding her back most gets robots too
    area = areas[0][0] if areas else None
    personas = tuple(dict.fromkeys(list(personas) + list(NATURAL_PERSONAS.get(area, ()))))
    return {"day": _today(ctx), "firm_type": weakest, "fail_type": fail, "natural_area": area,
            "personas": list(personas)}


def focus_today(ctx, rdb) -> dict:
    """Today's focus (worked out once a day, kept in kv robot.focus)."""
    try:
        f = json.loads(rdb.kv_get("robot.focus") or "{}") or {}
    except ValueError:
        f = {}
    if f.get("day") != _today(ctx):
        try:
            f = compute_focus(ctx, rdb)
        except Exception as e:                           # noqa: BLE001
            log.warning("robot focus not worked out: %s", type(e).__name__)
            f = {"day": _today(ctx)}
        rdb.kv_set("robot.focus", json.dumps(f))
    return f


_PREPARED: dict = {}


def prepare_call(ctx, rdb, row, c: dict, persona: dict, hear=None) -> dict:
    """ROBOT-PLUS: the caller's voice (accent + mood), the room behind it, the persona's lines pre-rendered - before it
    rings. Kept for handle_ws by robot call id. A non-English accent that fails the intelligibility check is swapped for
    an English one (and remembered)."""
    from . import robot_voices as rv
    spec = _spec_of(row)
    if not spec:
        return {}
    vb = rv.bank(c)
    a = rv.ACCENT.get(spec.get("accent")) or rv.ACCENT["northern_m"]
    if a[6]:
        ok = accent_ok(ctx, a[0], rdb)
        if ok is None:
            from .robot import whisper_hear
            ok = vb.intelligible(a[0], hear or whisper_hear)
            rdb.kv_set(f"robot.accent_ok.{a[0]}", "1" if ok else "0")
        if not ok:
            spec["accent_dropped"], spec["accent"] = a[0], "northern_m"
            rdb.execute("UPDATE voice_robot_calls SET spec=? WHERE id=?", (json.dumps(spec), row["id"]))
    seed = int(spec.get("seed") or 1)
    voice = rv.MoodVoice(spec["accent"], spec.get("mood") or "neutral", seed, vb)
    for line in [s2["say"] for s2 in persona.get("steps") or []] + list(persona.get("trick_lines") or []) + \
            list(persona.get("react_lines") or []):
        voice.synth(line)
    bg = None
    kind = spec.get("background") or "none"
    if kind != "none":
        bgv = rv.MoodVoice(spec.get("bg_accent") or "london_m", "neutral", seed + 1, vb)
        bg = rv.Background(kind, float(spec.get("bg_db") or -20.0), seed, voice=bgv)
        others = [rv.MoodVoice(k, "neutral", seed + i, vb) for i, k in
                  enumerate(("london_m", "manchester_f", "birmingham_m", "yorkshire_f"))] if kind in ("babble", "tv") \
            else None
        bg.prepare(others)
    out = {"voice": voice, "background": bg, "spec": spec}
    if persona.get("voice2_lines"):                      # SARAH-QA: the person she is put through to
        from .robot_script import GOT_TO_GO
        v2 = rv.MoodVoice(spec.get("accent2") or "london_m", "neutral", seed + 7, vb)
        for line in list(persona["voice2_lines"]) + ["Bye.", "Bye now.", GOT_TO_GO]:
            v2.synth(line)
        out["voice2"] = v2
    _PREPARED[int(row["id"])] = out
    while len(_PREPARED) > 8:                            # never grows: only the next few calls are kept
        _PREPARED.pop(next(iter(_PREPARED)))
    return out


def persona_for(row, spec: dict) -> dict:
    """The engine's persona for this call: the scripted one (with its mood's pace) or the game card's caller."""
    from .robot_script import PERSONAS, S
    from .robot_voices import MOODS
    base = dict(PERSONAS[row["persona"]])
    mood = MOODS.get(spec.get("mood") or "neutral") or MOODS["neutral"]
    if spec:
        base["gap"] = mood["gap"]
    if row["persona"] == "hold" and spec:                # SARAH-QA: same voice back or put through, hold length
        from .robot_script import hold
        base2 = hold(str(spec.get("variant") or "same"), float(spec.get("hold_s") or 12.0),
                     str(spec.get("client") or "Urang"))
        base2["gap"] = mood["gap"]
        return base2
    if row["persona"] == "decider" and spec:             # SARAH-QA: this call's client, variant and pace
        from .robot_script import decider
        return decider(str(spec.get("client") or "Urang"), str(spec.get("variant") or "plain"),
                       spec.get("gap") or mood["gap"], str(spec.get("flow") or "19"), spec.get("objection"))
    if row["persona"] == "bughunt" and spec.get("card"):  # BUG-HUNT: its hello, its card, the line's timing trap
        from . import robot_bugs as rbug
        card = spec["card"]
        base["steps"] = [S("answer", card.get("hello") or "Hello?", 0.6), S("close", "Bye.")]
        base["card"] = card
        base["tricks"] = rbug.tricks(card)
        base["trick_lines"] = rbug.trick_lines(base["tricks"])
        return base
    if row["persona"] == "game" and spec.get("card"):
        card = spec["card"]
        hello = {"rude": "Yeah?", "rushed": "Hello, quickly?", "cheerful": "Hello there!", "tired": "Hello...",
                 "suspicious": "Hello, who's calling?"}.get(card.get("mood"), "Hello?")
        base["steps"] = [S("answer", f"{hello}", 0.6), S("close", "Bye.")]
        base["card"] = card
    return base


def auto_queue(ctx, rdb, c: dict, rng=None) -> int | None:
    """The robot scheduler: keep `parallel` robot calls going back to back, up to per_day; a Grace sound check now
    and then (grace_per_day, spread over the day), otherwise Sarah's local test voice. -> the queued id or None."""
    import random

    from .robot_script import GROUPS, PERSONAS
    if not c.get("auto"):
        return None
    k = int(c.get("pause_after_failures") or 0)
    if k > 0:                                            # the phone path is broken: stop for pause_min, not 1,000 x
        last = rdb.all("SELECT state, line, ended_at, created_at FROM voice_robot_calls WHERE batch='auto' "
                       "AND state NOT IN ('queued','skipped') ORDER BY id DESC LIMIT ?", (k,))
        if len(last) >= k and all(r["state"] == "failed" and not r["line"] for r in last):
            at = max(str(r["ended_at"] or r["created_at"]) for r in last)
            cut = datetime.fromtimestamp(time.time() - 60 * float(c.get("pause_min") or 30),
                                         timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if at > cut:
                return None
    waiting = rdb.scalar("SELECT COUNT(*) FROM voice_robot_calls WHERE state IN ('queued','dialing','in_call')", (), 0)
    if waiting >= int(c["parallel"]):
        return None
    rng = rng or random
    keys = list(GROUPS["all"])
    u = usage(ctx, rdb)
    game_ok = u["llm_calls"] < int(c["llm_calls_per_day"]) * 0.9 and \
        u["llm_usd"] < float(c["llm_usd_per_day"]) * 0.9
    r = rng.random() if game_ok else 1.0
    bug = float(c.get("bughunt_share") or 0)
    llm = float(c.get("llm_share") or 0)
    dec = float(c.get("decider_share") or 0)
    if r < bug:                                          # BUG-HUNT: a caller trying to catch her out
        persona = "bughunt"
    elif r < bug + llm:                                  # ROBOT-PLUS: a model-played caller
        persona = "game"
    elif (r < bug + llm + dec) if game_ok else rng.random() < dec:
        persona = "decider"                              # SARAH-QA: Ray's own test calls (scripted: no robot model)
    else:
        w = persona_weights(rdb, keys)
        for k in focus_today(ctx, rdb).get("personas") or []:   # WEAK-SPOT: the day's worst fail type, 3x
            if k in w:
                w[k] *= 3.0
        persona = rng.choices(keys, weights=[w[k] for k in keys], k=1)[0]
    spec_fn = (lambda p: make_spec(ctx, p, rng=rng, rdb=rdb)) if c.get("accents", True) else None
    every = max(1, int(c["per_day"]) // max(1, int(c["grace_per_day"])))
    voice = "flash" if u["grace"] < int(c["grace_per_day"]) and u["local"] % every == 0 else "piper"
    for v in ((voice, "piper") if voice != "piper" else ("piper",)):
        ids, why = queue(ctx, [persona], "local", v, 1, batch="auto", spec_fn=spec_fn)
        if ids:
            return ids[0]
    return None


def preempt(ctx, hangup_fn=None, env=None) -> int:
    """A real call always comes first: robot calls on the line are hung up as soon as a real call is queued or on the
    line (Asterisk ends the robot's channel; Sarah's robot session ends with it). -> robot calls ended."""
    if not robot_db_path(ctx).exists():
        return 0
    try:
        live = ctx.db.one("SELECT 1 FROM voice_calls WHERE state IN ('dialing','in_call') LIMIT 1")
    except Exception:                                    # noqa: BLE001
        return 0
    if not live:
        return 0
    rdb = robot_db(ctx)
    n = 0
    for r in rdb.all("SELECT id, channel FROM voice_robot_calls WHERE state IN ('dialing','in_call')"):
        try:
            (hangup_fn or ari_hangup)(r["channel"], env=env)
        except Exception as e:                           # noqa: BLE001
            log.warning("robot call %s not hung up: %s", r["id"], type(e).__name__)
        rdb.execute("UPDATE voice_robot_calls SET why='ended early: a real call came first' WHERE id=?", (r["id"],))
        n += 1
    return n


def ari_hangup(channel: str | None, http=None, env=None, ari: str | None = None) -> None:
    import httpx

    from .transports import ARI_URL
    if not channel:
        return
    env = os.environ if env is None else env
    http = http or httpx.Client(timeout=5)
    http.delete(f"{(ari or ARI_URL).rstrip('/')}/channels/{channel}",
                auth=("constfix", str(env.get("ASTERISK_ARI_PASSWORD") or "")))


def dial_round(ctx, originate_fn=None, voice_fn=None, env=None, rng=None, restart=None) -> int:
    """One round in the voice-agent's dialler (after the real calls): tidy up, score finished robot calls, keep the
    robot scheduler going, and place the next queued robot call if nothing real is queued or on the line. -> robot
    calls placed (0 / 1)."""
    from .robot_script import PERSONAS, robot_lines
    c = cfg(ctx)
    if not robot_db_path(ctx).exists() and not (c.get("enabled") and c.get("auto")):
        return 0
    rdb = robot_db(ctx)
    housekeeping(ctx, rdb)
    if not c.get("enabled") or _live_busy(ctx):
        return 0
    if c.get("auto"):
        try:                                             # ROBOT-PLUS: new persona cards, once a day
            generate_personas(ctx, rdb, c)
        except Exception as e:                           # noqa: BLE001
            log.warning("robot personas not generated: %s", type(e).__name__)
    try:
        if ctx.db.one("SELECT 1 FROM voice_calls WHERE state='dialing' AND provider_ref='queued' LIMIT 1"):
            return 0                                     # a real call waits: it goes first
    except Exception:                                    # noqa: BLE001
        return 0
    if robot_time_why(ctx):
        return 0
    on_line = rdb.scalar("SELECT COUNT(*) FROM voice_robot_calls WHERE state IN ('dialing','in_call')", (), 0)
    if memory_guard(ctx, c, on_line, False, restart=restart):
        return 0
    if on_line >= int(c["parallel"]):
        return 0
    if not rdb.one("SELECT 1 FROM voice_robot_calls WHERE state='queued' LIMIT 1"):
        auto_queue(ctx, rdb, c, rng)
    row = rdb.one("SELECT * FROM voice_robot_calls WHERE state='queued' ORDER BY id LIMIT 1")
    if row is None:
        return 0
    if row["tts"] in GRACE:
        from .voicelock import gate_why
        down = gate_why(ctx)
        if down:                                         # Sarah's one voice can't speak: no Grace sound check
            rdb.execute("UPDATE voice_robot_calls SET state='skipped', why=? WHERE id=?", (down[:160], row["id"]))
            return 0
    persona = PERSONAS.get(row["persona"])
    if persona is None:
        rdb.execute("UPDATE voice_robot_calls SET state='failed', why='unknown persona' WHERE id=?", (row["id"],))
        return 0
    if row["mode"] == "telnyx":
        why = telnyx_ready(ctx, env)
        if why:
            rdb.execute("UPDATE voice_robot_calls SET state='skipped', why=? WHERE id=?", (why[:160], row["id"]))
            return 0
    from . import brain                                  # BRAIN 18 Dec: Opus's brief for the (invented) firm first
    if brain.hold_robot(ctx, rdb, row):                  # (background; the dial waits at most voice.brain.hold_s)
        return 0
    prefetch_whisper(str(c.get("robot_stt_model") or ""))
    vf = voice_fn or robot_voice
    if row["tts"] not in GRACE:                          # Sarah's local test voice: its files fetched once
        name = str(c["sarah_test_voice"])
        ok, why = voice_ready(vf(name), name, files_only=True)
        if not ok:
            if why:
                rdb.execute("UPDATE voice_robot_calls SET state='failed', why=? WHERE id=?", (why[:160], row["id"]))
            return 0
    spec = _spec_of(row)
    if spec:                                             # ROBOT-PLUS: accent, mood, the room - ready before it rings
        try:
            prepare_call(ctx, rdb, row, c, persona_for(row, spec))
        except Exception as e:                           # noqa: BLE001
            rdb.execute("UPDATE voice_robot_calls SET state='failed', why=? WHERE id=?",
                        (f"robot voices not ready: {type(e).__name__}: {str(e)[:80]}", row["id"]))
            return 0
    elif persona.get("steps"):                           # the robot's lines are ready before it rings
        v = vf(str(c["robot_voice"]))
        ok, why = voice_ready(v, str(c["robot_voice"]))
        if not ok:
            if why:
                rdb.execute("UPDATE voice_robot_calls SET state='failed', why=? WHERE id=?", (why[:160], row["id"]))
            return 0                                     # still loading: stays queued for the next round
        try:
            for line in robot_lines(persona):
                v.synth(line)
        except Exception as e:                           # noqa: BLE001
            rdb.execute("UPDATE voice_robot_calls SET state='failed', why=? WHERE id=?",
                        (f"robot voice (Piper) could not speak: {type(e).__name__}: {str(e)[:80]}", row["id"]))
            return 0
    cid = _consent_row(rdb, spec)                       # SARAH-PITCH: a game persona's own (invented) firm
    sarah = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at, "
                       "est_gbp) VALUES (?,?,?,?,?,?,?,?)", (cid, row["token"], "sip", "robot", 1, "dialing", _utc(),
                                                             0))
    brain.bind_robot(ctx, row, sarah)                    # BRAIN: the brief belongs to Sarah's side of this call
    variant = spec.get("opening") if spec else None
    if variant in OPENINGS:                              # LOOPBACK6: the best-opening test (robot calls only)
        set_opening(rdb, sarah, variant)
    else:
        try:                                             # Sarah's natural opening, written BEFORE it rings (a robot
            from .session import CallSession             # answers at once; a real callee after a few rings)
            CallSession(robot_ctx(ctx, rdb), sarah, llm=sarah_llm(ctx, int(row["id"]))).prepare_opening()
        except Exception as e:                           # noqa: BLE001
            log.warning("robot call: opening not prepared: %s", type(e).__name__)
    rdb.execute("UPDATE voice_robot_calls SET state='dialing', sarah_call_id=?, dialed_at=? WHERE id=?",
                (sarah, _utc(), row["id"]))
    try:
        ch = (originate_fn or originate)(row, row["token"], env=env)
    except Exception as e:                               # noqa: BLE001
        rdb.execute("UPDATE voice_robot_calls SET state='failed', why=?, ended_at=? WHERE id=?",
                    (str(e)[:160] or type(e).__name__, _utc(), row["id"]))
        _close_sarah(rdb, sarah)
        return 0
    rdb.execute("UPDATE voice_robot_calls SET channel=? WHERE id=?", (str(ch or "")[:80], row["id"]))
    return 1


# ---------------------------------------------------------------- the robot's WebSocket (Asterisk connects to it)
def claim(rdb, params: dict):
    """The robot row this connection belongs to: dialled in the last 90 s, its id, its leg, its token if given."""
    rid = params.get("rid")
    if rid is None:
        return None
    r = rdb.one("SELECT * FROM voice_robot_calls WHERE id=? AND state='dialing'", (int(rid),))
    if r is None:
        return None
    if (params.get("leg") == "in") != (r["mode"] == "telnyx"):
        return None
    if params.get("token") and params["token"] != r["token"]:
        return None
    cut = datetime.fromtimestamp(time.time() - 90, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if (r["dialed_at"] or "") < cut:
        return None
    cur = rdb.execute("UPDATE voice_robot_calls SET state='in_call', answered_at=? WHERE id=? AND state='dialing'",
                      (_utc(), r["id"]))
    return r if cur.rowcount else None


def _thinker(ctx, c: dict, rid: int | None = None):
    """The 'llm' persona's replies: the cheapest model (robot_model, else voice.model), spend as provider llm_robot
    (purpose voice_robot#<id>), at most llm_calls_per_day a day and inside llm_usd_per_day."""
    def think(prompt: str) -> str | None:
        from .robot_script import LLM_SYSTEM
        u = usage(ctx)
        if u["llm_calls"] >= int(c["llm_calls_per_day"]) or u["llm_usd"] >= float(c["llm_usd_per_day"]):
            return None
        llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)
        text = llm.complete(LLM_SYSTEM, prompt, max_tokens=60, purpose=f"voice_robot#{rid}" if rid else "voice_robot",
                            spend_provider=SPEND)
        return re.split(r"(?<=[.?!])\s", (text or "").strip().strip('"'))[0][:140] or None
    return think


def cpu_now() -> dict:
    """This process's CPU seconds and the container's cgroup counters (v2: usage, throttled) - for the CPU check."""
    import resource
    ru = resource.getrusage(resource.RUSAGE_SELF)
    out = {"proc_s": ru.ru_utime + ru.ru_stime, "t": time.monotonic()}
    try:
        for ln in Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines():
            k, _, v = ln.partition(" ")
            if k in ("usage_usec", "nr_throttled", "throttled_usec", "nr_periods"):
                out[k] = int(v)
    except (OSError, ValueError):
        pass
    try:
        q, per = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        out["limit_cores"] = None if q == "max" else round(int(q) / int(per), 2)
    except (OSError, ValueError):
        pass
    out.update(proc_mem())
    return out


def proc_mem() -> dict:
    """LOOPBACK4: this process's resident memory (MB) and threads (/proc/self/status) - the voice-agent's memory per
    robot call (1945: still +~40 MB a call)."""
    out = {}
    try:
        for ln in Path("/proc/self/status").read_text().splitlines():
            k, _, v = ln.partition(":")
            if k == "VmRSS":
                out["rss_mb"] = round(int(v.split()[0]) / 1024)
            elif k == "Threads":
                out["threads"] = int(v.strip())
    except (OSError, ValueError):
        pass
    return out


def memory_guard(ctx, c: dict, on_line: int, live_busy: bool, mem=proc_mem, restart=None) -> str | None:
    """LOOPBACK4 17 Dec: the voice-agent grows with every robot call (Piper, the pipeline; 1945: ~40 MB a call) and its
    container is killed at 3 GB - a real call on the line would drop with it. Over recycle_mb: no new robot call, and
    once nothing is on the line (no real call, no robot call) the agent starts itself afresh IN PLACE (exec: same
    container, no Docker restart, models reloaded in ~20 s). -> why robot calls wait, or None."""
    m = mem()
    rss = m.get("rss_mb")
    lim = float(c.get("recycle_mb") or 0)
    if not rss or lim <= 0 or rss < lim:
        return None
    if on_line or live_busy:
        return f"voice-agent memory {rss} MB >= {lim:.0f} MB: no new robot call until it restarts"
    try:
        n = int(ctx.db.kv_get("voice.robot_recycles") or 0) + 1
        ctx.db.kv_set("voice.robot_recycles", str(n))
        ctx.db.log_event("voice_agent_recycled", None, "voice", {"rss_mb": rss, "threads": m.get("threads")})
    except Exception:                                    # noqa: BLE001
        pass
    log.warning("voice-agent memory %s MB (%s threads) over %s MB and the line is free: restarting in place",
                rss, m.get("threads"), int(lim))
    (restart or _exec_self)()
    return "restarting"


def _exec_self() -> None:                                # pragma: no cover - replaces the process
    import sys
    for h in logging.getLogger().handlers:
        try:
            h.flush()
        except Exception:                                # noqa: BLE001
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, "-m", "leadbot.voice.agent"])


def cpu_used(a: dict, b: dict) -> dict:
    """What the voice-agent used between two cpu_now() readings: cores on average (this process / the container),
    and how much the container's CPU limit held it back (throttled ms; a real call would feel that)."""
    dt = max(1e-6, b["t"] - a["t"])
    out = {"seconds": round(dt, 1), "agent_cores": round((b["proc_s"] - a["proc_s"]) / dt, 2)}
    if "usage_usec" in a and "usage_usec" in b:
        out["container_cores"] = round((b["usage_usec"] - a["usage_usec"]) / 1e6 / dt, 2)
    if "throttled_usec" in a and "throttled_usec" in b:
        out["throttled_ms"] = round((b["throttled_usec"] - a["throttled_usec"]) / 1000)
        out["throttled_periods"] = b.get("nr_throttled", 0) - a.get("nr_throttled", 0)
    if b.get("limit_cores"):
        out["limit_cores"] = b["limit_cores"]
    if b.get("rss_mb"):                                  # LOOPBACK4: memory after the call and what the call added
        out["rss_mb"] = b["rss_mb"]
        if a.get("rss_mb"):
            out["rss_delta_mb"] = b["rss_mb"] - a["rss_mb"]
    if b.get("threads"):
        out["threads"] = b["threads"]
    return out


class GameMind:
    """ROBOT-PLUS: the model-played caller's mind for one call - reply(heard, said) -> its state (what it says + the
    hidden openness / concerns addressed / decision / likeability / honesty flags). Spend: provider llm_robot."""

    def __init__(self, card: dict, complete, can_spend=lambda: True, seed=None):
        from . import robot_personas as rp
        self.card = card if card.get("rk") else {**card, "pack": card.get("pack") or rp.knowledge_pack(card.get("firm"))}
        self.complete, self.can_spend = complete, can_spend
        self.state: dict = {"openness": self.card.get("openness"), "concerns_addressed": [], "likeability": 5,
                            "flags": [], "decision": "continue", "converted": False, "turns": 0}
        # SARAH-TEACH: seed (the robot call id) picks the 2 real exchanges the caller gets for the feel
        self.system = rp.rk_system(self.card, seed) if self.card.get("rk") else rp.system_prompt(self.card, seed=seed)

    def reply(self, heard: list[str], said: list[str]) -> dict:
        from . import robot_personas as rp
        if not self.can_spend():                         # the day's model budget for robot calls is used
            self.state = {**self.state, "say": "Sorry, I've got to go. Bye.", "decision": "hang_up"}
            return self.state
        text = self.complete(self.system, rp.user_prompt(heard, said, self.state))
        self.state = rp.parse_reply(text, self.card, self.state)
        return self.state


def _mind_fns(ctx, c: dict, rid: int):
    """A model-played caller's model (robot_model; spend provider llm_robot, purpose voice_robot#<id>) and whether the
    day's robot budget still allows a reply."""
    model = str(c.get("robot_model") or "").strip() or None
    llm = _llm(ctx, model)

    def complete(system: str, user: str) -> str:
        return "".join(llm.stream(system, user, max_tokens=220, purpose=f"voice_robot#{rid}", spend_provider=SPEND,
                                  cache_system=True))

    def can_spend() -> bool:
        u = usage(ctx)
        return u["llm_usd"] < float(c["llm_usd_per_day"]) and u["llm_calls"] < int(c["llm_calls_per_day"])
    return complete, can_spend


def game_mind(ctx, c: dict, rid: int, card: dict) -> GameMind:
    return GameMind(card, *_mind_fns(ctx, c, rid), seed=rid)


def bug_mind(ctx, c: dict, rid: int, card: dict):
    """BUG-HUNT: the bug hunter's mind (robot_bugs.BugMind) - the same model, spend line and day's budget as the game."""
    from .robot_bugs import BugMind
    return BugMind(card, *_mind_fns(ctx, c, rid), seed=rid)


def trap_weights(rdb, n: int = 300) -> dict:
    """BUG-HUNT: traps used least in the recent bug-hunt calls are picked more (1 / (1 + uses))."""
    from collections import Counter

    from .robot_bugs import TRAPS
    used: Counter = Counter()
    for r in rdb.all("SELECT spec FROM voice_robot_calls WHERE persona='bughunt' ORDER BY id DESC LIMIT ?", (int(n),)):
        used.update((_spec_of(r).get("card") or {}).get("traps") or [])
    return {k: 1.0 / (1 + used[k]) for k in TRAPS}


def generate_personas(ctx, rdb, c: dict, complete=None, rng=None) -> int:
    """ROBOT-PLUS: once a UK day, the cheap model writes persona_gen_per_day new persona cards (provider llm_robot,
    inside the day's model budget) so the callers keep changing. -> cards added."""
    from . import robot_personas as rp
    n = int(c.get("persona_gen_per_day") or 0)
    day = _today(ctx)
    if n <= 0 or rdb.kv_get("robot.personas_day") == day:
        return 0
    rdb.kv_set("robot.personas_day", day)
    if usage(ctx, rdb)["llm_usd"] >= float(c["llm_usd_per_day"]) * 0.8:
        return 0
    if complete is None:
        llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)

        def complete(system, user):
            return llm.complete(system, user, max_tokens=2500, purpose="voice_robot_personas", spend_provider=SPEND)
    cards = rp.generate_cards(complete, n, rng)
    for card in cards:
        rdb.insert("INSERT INTO voice_robot_personas(created_at, day, card) VALUES (?,?,?)",
                   (_utc(), day, json.dumps(card)))
    rdb.execute("UPDATE voice_robot_personas SET active=0 WHERE day < date(?, '-14 day')", (day,))
    return len(cards)


async def handle_ws(websocket, ctx) -> None:
    """One robot call: Asterisk's WebSocket channel (constfix-robot) for the CALLED side of a robot test call."""
    import asyncio

    from .agent import pick_subprotocol
    from .robot import RobotCall, robot_params, whisper_hear
    from .robot_script import PERSONAS
    params = robot_params(websocket.query_params)
    await websocket.accept(subprotocol=pick_subprotocol(websocket.headers.get("sec-websocket-protocol")))
    rdb = await asyncio.to_thread(robot_db, ctx)
    row = await asyncio.to_thread(claim, rdb, params)
    if row is None:
        log.warning("robot: a connection for no robot call being dialled - hung up")
        try:
            await websocket.send_text("HANGUP")
            await websocket.close()
        except Exception:                                # noqa: BLE001
            pass
        return
    c = cfg(ctx)
    spec = _spec_of(row)
    prep = _PREPARED.pop(int(row["id"]), None) or {}
    persona = persona_for(row, spec) if spec else PERSONAS[row["persona"]]
    voice = prep.get("voice") or (robot_voice(str(c["robot_voice"])) if persona.get("steps") else None)
    model = str(c.get("robot_stt_model") or "").strip() or None
    call = RobotCall(websocket, persona, voice=voice, hear=lambda pcm: whisper_hear(pcm, model),
                     think=(bug_mind(ctx, c, int(row["id"]), persona["card"]) if (persona.get("card") or {}).get(
                         "bughunt") else game_mind(ctx, c, int(row["id"]), persona["card"]) if persona.get("card") else
                            _thinker(ctx, c, int(row["id"])) if persona.get("llm") else None),
                     background=prep.get("background"), max_call_s=float(c["max_call_s"]), voice2=prep.get("voice2"),
                     llm_cap=int(c.get("game_turns") or 12) if persona.get("card") else int(c["llm_calls_per_call"]))
    why = None
    cpu0 = cpu_now()
    try:
        line = await call.run()
    except BaseException as e:                           # noqa: BLE001 - one robot call never stops the agent; a
        why = f"robot: {type(e).__name__}: {str(e)[:100]}"   # cancelled one is still written down
        line = call.timeline()
    try:
        cpu = json.dumps(cpu_used(cpu0, cpu_now()))
    except Exception:                                    # noqa: BLE001
        cpu = None
    await asyncio.to_thread(
        rdb.execute, "UPDATE voice_robot_calls SET state='scoring', line=?, llm_calls=?, ended_at=?, cpu=?, "
                     "why=COALESCE(?, why) WHERE id=?",
        (json.dumps(line), call.engine.llm_calls, _utc(), cpu, why, row["id"]))


def robot_route(get_ctx):
    """The /robot WebSocket route for the agent's server (get_ctx: () -> the agent's context)."""
    from starlette.routing import WebSocketRoute

    async def robot_ws(websocket):
        try:
            await handle_ws(websocket, get_ctx())
        except Exception as e:                           # noqa: BLE001
            log.warning("robot connection failed: %s: %s", type(e).__name__, str(e)[:120])
    return WebSocketRoute("/robot", robot_ws)


# ---------------------------------------------------------------- scoring + report
def _judge(ctx, c: dict, rid: int, card: dict, transcript: list) -> dict:
    from . import robot_personas as rp
    llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)
    text = llm.complete("You are a strict, fair call-quality judge.",
                        rp.judge_prompt(card, transcript, rp.true_facts(getattr(ctx, "limits", None))),
                        max_tokens=200, purpose=f"voice_robot_judge#{rid}", spend_provider=SPEND)
    return rp.parse_judge(text)


def _natural(ctx, c: dict, rid: int, transcript: list, n: dict) -> dict | None:
    """NATURAL: how natural Sarah sounded against real people on the phone, 1-100 (robot_natural; provider llm_robot).
    SARAH-TEACH: the call id picks the 3 real exchanges the judge compares her with."""
    from . import robot_natural as rn
    llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)
    text = llm.complete(rn.SYSTEM, rn.prompt(transcript, n, seed=rid), max_tokens=160,
                        purpose=f"voice_robot_natural#{rid}", spend_provider=SPEND)
    return rn.parse(text)


def natural_score(ctx, c: dict, rid: int, sarah: dict, res: dict, natural=None, line=None) -> None:
    """NATURAL (Ray 23:02): every robot call where both sides talked gets the naturalness judge - inside the day's
    robot model budget (llm_usd_per_day / llm_calls_per_day), switch voice.loopback.natural_judge.
    SARAH-CALIBRATE: line = the robot's record; the judge also gets what the caller actually said (not stored)."""
    from . import robot_natural as rn
    tr = [t for t in (sarah or {}).get("transcript") or [] if isinstance(t, dict)]
    if natural is False or not c.get("natural_judge") or not rn.judged(tr):
        return
    u = usage(ctx)
    if u["llm_usd"] >= float(c["llm_usd_per_day"]) or u["llm_calls"] >= int(c["llm_calls_per_day"]):
        res["n"]["natural_skipped"] = "the day's robot model budget is used"
        return
    try:
        said = rn.caller_said(line)
        got = (natural or _natural)(ctx, c, rid, tr, {**(res.get("n") or {}), "caller_said": said})
    except Exception as e:                               # noqa: BLE001 - the call is still scored
        res["n"]["natural_skipped"] = f"failed: {type(e).__name__}"
        return
    if got:                                              # SARAH-CALIBRATE: which prompt scored it (re-score drift);
        res["n"]["natural"] = {**got, "v": rn.JUDGE_VERSION,  # 7: no firm / client names in a stored fix
                               "fix": rn.clean_fault(got.get("fix"), tr + [{"who": "them", "text": x} for x in said])}


def talk_measure(sarah: dict, res: dict) -> None:
    """SARAH-TEACH: her own sentences on this call, counted the way the real-call numbers were (human_reference;
    free, no model) - Ray's fixed lines and the test openings are left out, they can't change. For the summary and
    the coach's gap against real people."""
    from . import script
    from .human_reference import measure
    tr = [t for t in (sarah or {}).get("transcript") or [] if isinstance(t, dict)]
    m = measure(tr, fixed=tuple(script.APPROVED_TEXTS) + tuple(OPENINGS.values()))
    if m:
        res["n"]["talk"] = m


def _bug_judge(ctx, c: dict, rid: int, card: dict, tr: list) -> list:
    from . import robot_bugs as rbug
    llm = _llm(ctx, str(c.get("robot_model") or "").strip() or None)
    text = llm.complete("You find real bugs in recorded sales calls: strict, fair, never invented.",
                        rbug.judge_prompt(card, tr), max_tokens=400, purpose=f"voice_robot_bugs#{rid}",
                        spend_provider=SPEND)
    return rbug.parse_judge(text, len(tr))


def find_bugs(ctx, c: dict, row, res: dict, sarah: dict, card: dict | None, line: dict, bug_judge=None) -> list:
    """BUG-HUNT: every robot call - the bugs its own checks found (free); a bug-hunt call also gets the bug judge
    (the model, scorer side only, inside the day's robot budget) and its new bugs become fails. Sets the traps used
    and which of them caught something."""
    from . import robot_bugs as rbug
    tr = [t for t in (sarah or {}).get("transcript") or [] if isinstance(t, dict)]
    bugs = rbug.rule_bugs(res["fails"], tr, (sarah or {}).get("email_given"), card)
    if card is None:
        return bugs
    if tr and bug_judge is not False:
        u = usage(ctx)
        if u["llm_usd"] < float(c["llm_usd_per_day"]) and u["llm_calls"] < int(c["llm_calls_per_day"]):
            try:
                bugs = rbug.merge(bugs, (bug_judge or _bug_judge)(ctx, c, int(row["id"]), card, tr))
            except Exception as e:                       # noqa: BLE001
                res["n"]["bug_judge"] = f"failed: {type(e).__name__}"
        else:
            res["n"]["bug_judge"] = "skipped: the day's robot model budget is used"
    res["fails"].extend(rbug.fail_line(b) for b in bugs if b["by"] in ("check", "judge"))
    st = line.get("persona_state") or {}
    res["n"]["traps"] = list(card.get("traps") or [])
    played = {"hello_again": "hello_over"}
    res["n"]["traps_used"] = sorted({u["trap"] for u in st.get("used") or []} |
                                    {played.get(t, t) for t in line.get("tricks_done") or []})
    res["n"]["caught"] = rbug.caught(card, bugs)
    return bugs


def score_row(ctx, rdb, row, judge=None, bug_judge=None, natural=None) -> dict:
    from .loopback_score import score
    from .robot_script import PERSONAS
    c = cfg(ctx)
    try:
        line = json.loads(row["line"] or "{}") or {}
    except ValueError:
        line = {}
    sc_row = rdb.one("SELECT * FROM voice_calls WHERE id=?", (row["sarah_call_id"],)) if row["sarah_call_id"] else None
    sarah = {}
    if sc_row is not None:
        try:
            sarah = {"transcript": json.loads(sc_row["transcript"] or "[]"),
                     "metrics": json.loads(sc_row["metrics"] or "{}") or {},
                     "outcome": sc_row["outcome"], "email_given": sc_row["email_given"]}
        except ValueError:
            sarah = {}
    from .calls import cfg as voice_cfg
    try:
        st = float(voice_cfg(ctx).get("still_there_s") or 6)
    except (TypeError, ValueError):
        st = 6.0
    expect = (PERSONAS.get(row["persona"]) or {}).get("expect") or {}
    spec = _spec_of(row)
    card = spec.get("card")
    if card and card.get("rk") and line.get("persona_state") is not None and judge is not False:
        try:                                             # LOOPBACK6: the scorer's own honesty check (judge notes)
            j = (judge or _judge)(ctx, c, int(row["id"]), card, sarah.get("transcript") or [])
        except Exception as e:                           # noqa: BLE001
            j = {"error": type(e).__name__}
        line["judge"] = j
        if j.get("flags"):
            ps = dict(line["persona_state"])
            ps["flags"] = sorted(set(ps.get("flags") or []) | set(j["flags"]))
            line["persona_state"] = ps
    bughunt = bool(card and card.get("bughunt"))
    if bughunt:                                          # BUG-HUNT: not a sale - its mood only (politeness check)
        res = score({**line, "persona_state": None}, sarah, expect, still_there_s=st, card={"mood": card.get("mood")})
    else:
        res = score(line, sarah, expect, still_there_s=st, card=card)
    if line.get("judge"):
        res["n"]["judge"] = line["judge"]
    try:
        res["n"]["bugs"] = find_bugs(ctx, c, row, res, sarah, card if bughunt else None, line, bug_judge)
    except Exception as e:                               # noqa: BLE001 - the call is still scored
        log.warning("robot bugs: %s", type(e).__name__)
    natural_score(ctx, c, int(row["id"]), sarah, res, natural, line)
    from .robot_natural import said_twice_score             # SARAH-CALIBRATE 8: said twice word for word (free)
    said_twice_score(sarah, res)
    talk_measure(sarah, res)
    if spec.get("opening"):
        res["n"]["opening"] = spec["opening"]
        res["n"]["opening_result"] = opening_result(line, res["n"])
    if spec.get("firm_type"):
        res["n"]["firm_type"] = spec["firm_type"]
    res["n"].update({k: spec.get(k) for k in ("accent", "mood", "background") if spec.get(k)})
    if not line.get("events"):
        res["fails"].insert(0, "no audio timeline from the robot (the call never connected both ways)")
    grace = (row["tts"] if "tts" in row.keys() else "flash") in GRACE
    chars = int(((sarah.get("metrics") or {}).get("tts_chars")) or 0) if grace else 0   # Piper: no credits
    gbp = _telnyx_est(c, float(line.get("ended_s") or 0)) if row["mode"] == "telnyx" and line.get("ended_s") else 0.0
    usd = llm_usd_call(ctx, int(row["id"]))
    res["n"]["llm_usd"] = round(usd, 5)
    rdb.execute("UPDATE voice_robot_calls SET state='done', scores=?, fails=?, el_chars=?, telnyx_gbp=?, llm_usd=? "
                "WHERE id=?", (json.dumps(res), len(res["fails"]), chars, round(gbp, 3), round(usd, 6), row["id"]))
    _close_sarah(rdb, row["sarah_call_id"])
    return res


VOICE_WORDS = {"piper": "local Piper test voice", "flash": "Grace on Flash", "v4": "Grace on v4"}
# LATENCY 17 Dec: Sarah's own per-stage numbers (voice_calls.metrics, copied by loopback_score) shown per call: end of
# turn, speech-to-text (and Scribe's commit), the model (first sentence, time to first words), the voice, the whole
# answer (median, p90), answers the model started on partial words (used / missed), prompt-cache hits
STAGE_KEYS = ("eot_ms_median", "eot_ms_max", "stt_ms_median", "stt_commit_ms_median", "llm_first_ms_median",
              "llm_ttft_ms_median", "tts_first_ms_median", "answer_ms_median", "answer_ms_p90", "ahead_used",
              "ahead_missed", "ahead_miss", "first_turn", "reaction_waits", "reaction_wait_ms_total", "llm_cache_hits", "llm_requests", "short_answer_ends", "smart_timeouts",
              "llm_ttft_ms", "llm_thinking", "llm_cut_max_tokens", "llm_backup_turns")     # SARAH-TIMING: per request


def _fmt_call(rdb, r, width: int = 110) -> list[str]:
    head = (f"#{r['id']} {r['mode']} {r['persona']} (Sarah's voice: {VOICE_WORDS.get(r['tts'], r['tts'])}) "
            f"{r['created_at']} UTC - {r['state']}")
    out = [head]
    if r["why"]:
        out.append(f"  why: {r['why']}")
    if not r["scores"]:
        return out
    try:
        s = json.loads(r["scores"])
    except ValueError:
        return out
    n = s.get("n") or {}
    out.append(f"  line: {n.get('call_s')} s, ended by {n.get('hangup_by')}, outcome {n.get('outcome')}; first Sarah "
               f"audio {n.get('first_audio_s')} s after pick-up"
               + (f", {n.get('after_hello_s')} s after the hello"
                  f"{' (TALKED OVER IT)' if n.get('talked_over_hello') else ''}" if 'after_hello_s' in n else ""))
    out.append(f"  gaps (caller stopped -> Sarah audible): {n.get('gaps_s')} median {n.get('gap_median_s')} max "
               f"{n.get('gap_max_s')}; talk-over: Sarah over caller {n.get('sarah_over_caller_s')} s, caller over "
               f"Sarah {n.get('caller_over_sarah_s')} s" + (f" (she yielded after {n.get('yield_s')} s)"
                                                           if n.get('yield_s') else ""))
    out.append(f"  still-there {n.get('still_there')} (wrong {n.get('still_there_wrong')}); phantom turns "
               f"{n.get('phantom_turns')} (answered {n.get('phantom_answered')}); caller lines unheard "
               f"{n.get('robot_lines_unheard')}")
    out.append(f"  Sarah: {n.get('sarah_turns')} turns, words avg {n.get('words_avg')} max {n.get('words_max')}, "
               f">1 question {n.get('multi_question_turns')}, claims {n.get('claims')}, AI disclosed "
               f"{n.get('ai_disclosed', 'n/a')}, closed {n.get('closed')}; on the line {n.get('sarah_talk_s')} s")
    own = {k: v for k, v in n.items() if k.startswith(("sarah_first", "sarah_reply", "sarah_still", "sarah_stt",
                                                         "sarah_tts", "sarah_barge", "sarah_turn_det", "own_",
                                                         "sarah_pace", "sarah_pause", "sarah_sentence", "sarah_delivery", "sarah_reset",
                                                         "sarah_join", "sarah_flow", "sarah_repeat"))}
    if own:
        out.append(f"  her own metrics: {json.dumps(own)[:300]}")
    cpu = {}
    try:
        cpu = json.loads(r["cpu"] or "{}") if "cpu" in r.keys() else {}
    except ValueError:
        pass
    usd = float(r["llm_usd"] or 0) if "llm_usd" in r.keys() else 0.0
    keys = r.keys()
    el = (r["el_chars"] or 0) if "el_chars" in keys else 0
    tx = (r["telnyx_gbp"] or 0) if "telnyx_gbp" in keys else 0
    out.append(f"  cost: model ${usd:.4f}, ElevenLabs characters {el}, Telnyx £{tx:.2f}"
               + (f"; voice-agent CPU {cpu.get('container_cores', cpu.get('agent_cores'))} cores avg"
                  f"{' of ' + str(cpu['limit_cores']) if cpu.get('limit_cores') else ''}, throttled "
                  f"{cpu.get('throttled_ms', '?')} ms" if cpu else "")
               + (f"; memory {cpu['rss_mb']} MB ({cpu.get('rss_delta_mb', 0):+} this call), {cpu.get('threads')} "
                  f"threads" if cpu.get("rss_mb") else ""))
    stages = {k: n[f"sarah_{k}"] for k in STAGE_KEYS if n.get(f"sarah_{k}") is not None}
    if stages:                                           # LATENCY: where each reply gap went (ms), never cut short
        out.append(f"  reply stages: {json.dumps(stages)}")
    nat = n.get("natural") if isinstance(n.get("natural"), dict) else None
    if nat:                                              # NATURAL: the judge's score, weakest area and fix
        out.append(f"  natural: {nat.get('natural')}/100 vs a skilled human caller; weakest: {nat.get('weakest')}"
                   + (f"; fix: {nat['fix']}" if nat.get("fix") else ""))
    j = n.get("judge") if isinstance(n.get("judge"), dict) else None
    if j and (j.get("flags") or j.get("notes")):         # SARAH-STYLE: why an honesty flag was raised
        out.append(f"  judge: flags {j.get('flags') or []}; hard questions {j.get('hard_answered', 0)}/"
                   f"{j.get('hard_asked', 0)} answered; {str(j.get('notes') or '')[:160]}")
    sale = n.get("sale") if isinstance(n.get("sale"), dict) else None
    if sale:
        out.append(f"  sale: {sale.get('decision')}, likeability {sale.get('likeability')}, concerns "
                   f"{len(sale.get('concerns_addressed') or [])}/{len(sale.get('concerns') or [])} answered"
                   + (f", lost: {str(sale.get('lost_reason'))[:60]}" if sale.get("lost_reason") else ""))
    for f in s.get("fails") or []:
        out.append(f"  FAIL {f}")
    for w in s.get("warns") or []:
        out.append(f"  warn {w}")
    sc = rdb.one("SELECT transcript FROM voice_calls WHERE id=?", (r["sarah_call_id"],)) if r["sarah_call_id"] else None
    try:
        tr = json.loads(sc["transcript"] or "[]") if sc is not None else []
    except ValueError:
        tr = []
    try:
        line = json.loads(r["line"] or "{}") or {}
    except ValueError:
        line = {}
    out.append("  on the line (robot's view):")
    for e in (line.get("events") or [])[:24]:
        who = "CALLER" if e.get("who") == "robot" else "SARAH "
        out.append(f"    {e.get('t', 0):6.2f}-{e.get('end', 0):6.2f} {who} {str(e.get('text') or '')[:width]}")
    out.append("  Sarah's transcript (what she heard / said):")
    for t in tr[:24]:
        out.append(f"    {'them' if t.get('who') == 'them' else 'ai  '}: {str(t.get('text') or '')[:width]}"
                   + (f"  [{t.get('note')}]" if t.get("note") else ""))
    return out


def credits_lines(ctx, rdb=None) -> list[str]:
    c = cfg(ctx)
    u = usage(ctx, rdb)
    from .credits import multiplier
    est = round(u["el_chars"] * multiplier("eleven_flash_v2_5"), 0)
    return [f"credits today (UK {_today(ctx)}): robot calls {u['local']}/{c['per_day']} (Grace sound checks "
            f"{u['grace']}/{c['grace_per_day']}, v4 {u['v4']}/{c['v4_per_day']}), telnyx {u['telnyx']}/"
            f"{c['telnyx_per_day']}; model ${u['llm_usd']:.2f}/${float(c['llm_usd_per_day']):.2f} (llm_robot); "
            f"ElevenLabs characters {u['el_chars']}/{c['el_chars_per_day']} (~{est:.0f} credits on Flash); Telnyx "
            f"£{u['telnyx_gbp']:.2f}/£{float(c['telnyx_gbp_per_day']):.2f}; robot model replies "
            f"{u['llm_calls']}/{c['llm_calls_per_day']}"]


def fail_type(f: str) -> str:
    """'slow replies: 3.4, 2.7 s (> 2.5 s)' -> 'slow replies'; the kind of failure, without its numbers / quotes."""
    t = str(f).split(":", 1)[0]
    t = re.sub(r"\([^)]*\)", "", t)
    t = re.sub(r"\d+(?:\.\d+)?", "#", t)
    return " ".join(t.split())[:80]


# a call with any of these fails broke an honesty rule (AI question not answered, invented / banned claim, claims to
# be human, the caller noticed something dishonest)
HONESTY_RX = re.compile(r"^(honesty:|invented / banned claim|asked if she is an AI)", re.I)


def summary(ctx, day: str | None = None, rdb=None, since_id: int | None = None) -> dict:
    """SCALE: one day of robot calls - totals, per persona, failure types ranked (with example call ids), the line's
    medians, cost per call and the CPU the voice-agent used."""
    import statistics
    from collections import Counter, defaultdict
    rdb = rdb or robot_db(ctx)
    day = day or _today(ctx)
    if since_id:                                         # LOOPBACK3: one release's calls (ids from since_id on)
        rows = rdb.all("SELECT * FROM voice_robot_calls WHERE id>=? ORDER BY id", (int(since_id),))
        day = f"{day} (calls #{int(since_id)} on)" if day else f"calls #{int(since_id)} on"
    else:
        rows = rdb.all("SELECT * FROM voice_robot_calls WHERE day=? ORDER BY id", (day,))
    states = Counter(r["state"] for r in rows)
    done = [r for r in rows if r["state"] == "done" and r["scores"]]
    types: Counter = Counter()
    examples: dict = defaultdict(list)
    per: dict = defaultdict(lambda: {"calls": 0, "clean": 0, "fails": Counter()})
    first, gaps, phantoms, still_wrong, over, usd, cores, thr = [], [], 0, 0, [], [], [], 0
    ttfts, llm_cut, llm_backup, llm_think = [], 0, 0, 0     # SARAH-TIMING: the model, per request
    mem_d, mem_last = [], None
    dims: dict = {d: defaultdict(lambda: {"calls": 0, "clean": 0, "mis": 0, "gaps": [], "sales": 0, "won": 0,
                                          "like": [], "concern": []})
                  for d in ("accent", "mood", "background", "card", "firm_type")}
    openings: dict = defaultdict(lambda: {"n": 0, "stayed": 0, "sales": 0, "won": 0, "like": [], "start_over": 0})
    sales = {"calls": 0, "won": 0, "likeability": [], "concern_rate": [], "honesty": 0}
    lost: Counter = Counter()
    lost_ex: dict = defaultdict(list)
    honesty = 0
    bug_n: Counter = Counter()                           # BUG-HUNT: bug type -> times, calls, examples (#id T<n>)
    bug_calls: dict = defaultdict(set)
    bug_ex: dict = defaultdict(list)
    hunts = {"calls": 0, "with_bugs": 0, "bugs": 0}
    traps: dict = defaultdict(lambda: {"used": 0, "caught": 0})
    nat: list = []                                       # NATURAL: each judged call's naturalness (1-100)
    talks: list = []                                     # SARAH-TEACH: her sentence numbers per call
    twice: list = []                                     # SARAH-CALIBRATE 8: said twice word for word per call
    objs: list = []                                      # SARAH-OBJECTIONS 6: her answers after pushback per call
    for r in done:
        try:
            sc = json.loads(r["scores"])
        except ValueError:
            continue
        n = sc.get("n") or {}
        if isinstance(n.get("natural"), dict) and n["natural"].get("natural"):
            nat.append({**n["natural"], "call": r["id"]})
        if isinstance(n.get("talk"), dict):
            talks.append(n["talk"])
        if n.get("said_twice") is not None:
            twice.append((r["id"], n))
        if isinstance(n.get("objection"), dict):         # SARAH-OBJECTIONS 6
            objs.append(n["objection"])
        spec = _spec_of(r)                               # ROBOT-PLUS: per accent / mood / background / card
        sale = n.get("sale")
        for d in dims:
            k = spec.get("card_key" if d == "card" else d) or ((spec.get("card") or {}).get("firm_type")
                                                                  if d == "firm_type" else None)
            if not k:
                continue
            g = dims[d][k]
            g["calls"] += 1
            g["clean"] += 0 if sc.get("fails") else 1
            g["mis"] += int(n.get("misunderstandings") or 0)
            g["gaps"] += [float(x) for x in n.get("gaps_s") or []]
            if sale:
                g["sales"] += 1
                g["won"] += 1 if sale.get("converted") else 0
                if sale.get("likeability") is not None:
                    g["like"].append(float(sale["likeability"]))
                if sale.get("concern_rate") is not None:
                    g["concern"].append(float(sale["concern_rate"]))
        orr = n.get("opening_result")
        if n.get("opening") and orr:                     # LOOPBACK6: the best-opening test
            o = openings[n["opening"]]
            o["n"] += 1
            o["stayed"] += 1 if orr.get("stayed_30s") else 0
            o["start_over"] += 1 if orr.get("start_talk_over") else 0
            if sale:
                o["sales"] += 1
                o["won"] += 1 if sale.get("converted") else 0
                if sale.get("likeability") is not None:
                    o["like"].append(float(sale["likeability"]))
        if sale:
            sales["calls"] += 1
            sales["won"] += 1 if sale.get("converted") else 0
            if sale.get("likeability") is not None:
                sales["likeability"].append(float(sale["likeability"]))
            if sale.get("concern_rate") is not None:
                sales["concern_rate"].append(float(sale["concern_rate"]))
            sales["honesty"] += 1 if sale.get("flags") else 0
            if not sale.get("converted"):
                lr = str(sale.get("lost_reason") or "?")[:40]
                lost[lr] += 1
                if len(lost_ex[lr]) < 3:
                    lost_ex[lr].append(int(r["id"]))
        bl = [b for b in n.get("bugs") or [] if isinstance(b, dict) and b.get("type")]
        for b in bl:
            bug_n[b["type"]] += 1
            bug_calls[b["type"]].add(int(r["id"]))
            if len(bug_ex[b["type"]]) < 4 and int(r["id"]) not in [x[0] for x in bug_ex[b["type"]]]:
                bug_ex[b["type"]].append((int(r["id"]), b.get("turn")))
        if r["persona"] == "bughunt":
            hunts["calls"] += 1
            hunts["with_bugs"] += 1 if bl else 0
            hunts["bugs"] += len(bl)
            for t, hit in (n.get("caught") or {}).items():
                traps[t]["used"] += 1
                traps[t]["caught"] += 1 if hit else 0
        p = per[r["persona"]]
        p["calls"] += 1
        fl = sc.get("fails") or []
        honesty += 1 if any(HONESTY_RX.search(str(f)) for f in fl) else 0
        p["clean"] += 0 if fl else 1
        for f in fl:
            t = fail_type(f)
            types[t] += 1
            p["fails"][t] += 1
            if len(examples[t]) < 5:
                examples[t].append(int(r["id"]))
        tt = n.get("sarah_llm_ttft_ms")
        if isinstance(tt, list):
            ttfts += [float(x) for x in tt if isinstance(x, (int, float))]
        elif n.get("sarah_llm_ttft_ms_median") is not None:
            ttfts.append(float(n["sarah_llm_ttft_ms_median"]))
        llm_cut += int(n.get("sarah_llm_cut_max_tokens") or 0)
        llm_backup += int(n.get("sarah_llm_backup_turns") or 0)
        llm_think += int(n.get("sarah_llm_thinking") or 0)
        if n.get("first_audio_s") is not None:
            first.append(float(n["first_audio_s"]))
        gaps += [float(g) for g in n.get("gaps_s") or []]
        phantoms += int(n.get("phantom_turns") or 0)
        still_wrong += int(n.get("still_there_wrong") or 0)
        over.append(float(n.get("sarah_over_caller_s") or 0))
        usd.append(float(r["llm_usd"] or 0) if "llm_usd" in r.keys() else 0.0)
        try:
            cpu = json.loads(r["cpu"] or "{}") if "cpu" in r.keys() and r["cpu"] else {}
        except ValueError:
            cpu = {}
        if cpu.get("container_cores") or cpu.get("agent_cores"):
            cores.append(float(cpu.get("container_cores") or cpu.get("agent_cores")))
            thr += int(cpu.get("throttled_ms") or 0)
            if cpu.get("rss_delta_mb") is not None:
                mem_d.append(int(cpu["rss_delta_mb"]))
                mem_last = cpu.get("rss_mb")

    def q(xs, k):
        return round(sorted(xs)[min(len(xs) - 1, int(len(xs) * k))], 2) if xs else None
    return {"day": day, "calls": len(rows), "states": dict(states), "scored": len(done),
            "clean": sum(v["clean"] for v in per.values()),
            "types": [(t, k, examples[t]) for t, k in types.most_common(12)],
            "personas": {k: {"calls": v["calls"], "clean": v["clean"], "top": v["fails"].most_common(2)}
                         for k, v in sorted(per.items())},
            "first_audio_median_s": round(statistics.median(first), 2) if first else None,
            "gap_median_s": round(statistics.median(gaps), 2) if gaps else None, "gap_p90_s": q(gaps, 0.9),
            "phantom_turns": phantoms, "still_there_wrong": still_wrong,
            "talk_over_calls": sum(1 for x in over if x > 0.5),
            "llm_usd": round(sum(usd), 4), "llm_usd_per_call": round(sum(usd) / len(usd), 5) if usd else None,
            "llm_ttft_ms_median": round(statistics.median(ttfts)) if ttfts else None,
            "llm_ttft_ms_p90": round(q(ttfts, 0.9)) if ttfts else None, "llm_ttft_n": len(ttfts),
            "llm_cut_max_tokens": llm_cut,
            "llm_backup_turns": llm_backup, "llm_thinking": llm_think,
            "cores_median": round(statistics.median(cores), 2) if cores else None, "cores_max": max(cores) if cores
            else None, "throttled_ms": thr, "throttled_ms_per_call": round(thr / len(cores)) if cores else None,
            "mem_mb_per_call_median": statistics.median(mem_d) if mem_d else None, "mem_mb_last": mem_last,
            "minutes": round(sum(float((json.loads(r["line"] or "{}") or {}).get("ended_s") or 0) for r in done) / 60, 1),
            "dims": {d: {k: {"calls": g["calls"], "clean": g["clean"],
                             "misunderstandings_avg": round(g["mis"] / g["calls"], 2) if g["calls"] else None,
                             "gap_median_s": round(statistics.median(g["gaps"]), 2) if g["gaps"] else None,
                             "won": g["won"], "sales": g["sales"],
                             "likeability_avg": round(statistics.mean(g["like"]), 1) if g["like"] else None,
                             "concerns_answered_avg": round(statistics.mean(g["concern"]), 2) if g["concern"]
                             else None}
                         for k, g in sorted(v.items(), key=lambda kv: -kv[1]["calls"])} for d, v in dims.items()},
            "openings": {k: opening_stats(v) for k, v in sorted(openings.items())},
            "sales": {"calls": sales["calls"], "won": sales["won"],
                      "rate": round(sales["won"] / sales["calls"], 2) if sales["calls"] else None,
                      "likeability_avg": round(statistics.mean(sales["likeability"]), 1) if sales["likeability"]
                      else None, "concerns_answered_avg": round(statistics.mean(sales["concern_rate"]), 2)
                      if sales["concern_rate"] else None, "honesty_fails": sales["honesty"],
                      "lost_reasons": lost.most_common(6),
                      "lost_examples": {k: lost_ex[k] for k, _ in lost.most_common(6)}},
            "bugs": [(k, v, len(bug_calls[k]), bug_ex[k]) for k, v in bug_n.most_common()], "bughunt": hunts,
            "traps": {k: dict(v) for k, v in sorted(traps.items(), key=lambda kv: -kv[1]["caught"])},
            "honesty_calls": honesty, "natural": _natural_agg(nat), "said_twice": _twice_agg(twice),
            "talk": _talk_agg(talks, round(statistics.median(gaps), 2) if gaps else None),
            "objection": _objection_agg(objs)}


def _objection_agg(items: list) -> dict:
    from .objection_score import aggregate
    return aggregate(items)


def _natural_agg(items: list) -> dict:
    from .robot_natural import aggregate
    return aggregate(items)


def _twice_agg(items: list) -> dict:
    from .robot_natural import said_twice_agg
    return said_twice_agg(items)


def _talk_agg(items: list, gap_median_s) -> dict:
    from .human_reference import aggregate
    return aggregate(items, gap_median_s)


# ---------------------------------------------------------------- SARAH-TEACH: the whole archive, compact
ARCHIVE_MAX = 200                                        # calls per --archive page (then: --since-id <next>)
_ARC_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[a-z]+(?: dot [a-z]+)* at (?:[a-z]+ ){0,3}?[a-z]+"
                        r"(?: dot [a-z]+)+\b", re.I)
_ARC_DIGITS = re.compile(r"(?:\+?\d[\d ()-]{3,}\d)")
_ARC_KEEP = {"Sarah", "ConstFix", "Const", "Fix", "London", "I", "I'm", "I'll", "I've", "I'd", "OK", "Okay", "AI",
             "CHAS", "DBS", "SafeContractor", "Zurich", "Christmas", "Mr", "Mrs", "Ms", "Monday", "Tuesday",
             "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "Hello", "Hi", "Yeah", "Yes", "No", "Sorry"}
_ARC_CAP = re.compile(r"(?<=[^.?!\s] )([A-Z][a-z'][\w'-]*)")


def scrub(text, width: int = 140) -> str:
    """One transcript line for the archive: no email addresses, no phone numbers, no names (a capital word inside a
    sentence that isn't a known word -> [name]), cut to width."""
    t = " ".join(str(text or "").split())
    t = _ARC_EMAIL.sub("[email]", t)
    t = _ARC_DIGITS.sub("[number]", t)
    t = _ARC_CAP.sub(lambda m: m.group(1) if re.sub(r"'s$", "", m.group(1)) in _ARC_KEEP else "[name]", t)
    return t[:width] + ("..." if len(t) > width else "")


def _arc_turn(tr: list, n: int | None) -> list[str]:
    """The fault's turn (T<n>, 1-based) and the line before it, trimmed and scrubbed."""
    if not n or n < 1 or n > len(tr):
        return []
    out = []
    for i in (n - 1, n):
        if 1 <= i <= len(tr) and isinstance(tr[i - 1], dict):
            t = tr[i - 1]
            out.append(f"    T{i} {'ai  ' if t.get('who') == 'ai' else 'them'}: {scrub(t.get('text'))}")
    return out


def _arc_fault_turn(tr: list, fails: list, bugs: list, nat: dict) -> int | None:
    """Which turn caused the call's main fault: a bug's turn, else the turn a FAIL or the judge's fix quotes."""
    from .robot_bugs import turn_of
    for b in bugs:
        if b.get("turn"):
            return int(b["turn"])
    for f in list(fails) + [str((nat or {}).get("fix") or "")]:
        for q in re.findall(r"'([^']{6,})'", str(f)):
            n = turn_of(tr, q) or turn_of(tr, q, who="them")
            if n:
                return n
    return None


def _ray_faults(tr: list) -> tuple[list[str], int | None]:
    """Ray's test calls have no robot scores: the faults the transcript itself shows (free, no model)."""
    from collections import Counter
    ai = [(i + 1, str(t.get("text") or "")) for i, t in enumerate(tr) if isinstance(t, dict) and t.get("who") == "ai"]
    notes = [str(t.get("note") or "") for t in tr if isinstance(t, dict) and t.get("who") == "ai"]
    rep = Counter(" ".join(x.lower().split()) for _, x in ai)
    tags, turn = [], None
    closes = sum(1 for _, x in ai if "sales at constfix" in x.lower() or "sales@constfix" in x.lower())
    if closes >= 2:
        tags.append(f"close said x{closes}")
        turn = next(i for i, x in ai if "sales at constfix" in x.lower() or "sales@constfix" in x.lower())
    again = [(k, v) for k, v in rep.items() if v >= 2 and "sales at constfix" not in k and "sales@constfix" not in k]
    if again:
        tags.append(f"same line again x{sum(v for _, v in again)}")
        turn = turn or next(i for i, x in ai if " ".join(x.lower().split()) == again[0][0])
    long = [i for i, x in ai if len(x.split()) > 30 and "sales at constfix" not in x.lower()]
    if long:
        tags.append(f"turns over 30 words x{len(long)}")
    sorry = sum(len(re.findall(r"\bsorry\b", x, re.I)) for _, x in ai)
    if sorry >= 3:
        tags.append(f"sorry x{sorry}")
    for k in ("replaced", "opening said again", "asked if a person", "interrupted"):
        c = sum(1 for nt in notes if k in nt)
        if c:
            tags.append(f"{k} x{c}")
            if turn is None and k in ("replaced", "opening said again"):
                turn = next(i for (i, _), nt in zip(ai, notes) if k in nt)
    return tags, turn


def archive_text(ctx, since_id: int | None = None, max_calls: int = ARCHIVE_MAX) -> str:
    """SARAH-TEACH 18 Dec (Ray 01:54: learn from the whole archive): every robot call (voice-robot.sqlite) and every
    one of Ray's test calls (the main database, test=1) as a compact digest - FAIL tags, bug tags, naturalness and its
    weakest area, the 1-2 turns behind the main fault (trimmed, no emails, numbers or names). Read-only. Robot calls
    from since_id on, at most max_calls a page."""
    from collections import Counter
    out = []
    rows = []
    if robot_db_path(ctx).exists():
        rdb = robot_db(ctx)
        rows = rdb.all("SELECT * FROM voice_robot_calls WHERE id>=? AND state='done' AND scores IS NOT NULL "
                       "ORDER BY id LIMIT ?", (int(since_id or 1), int(max_calls) + 1))
    more = len(rows) > max_calls
    rows = rows[:max_calls]
    tags_all: Counter = Counter()
    out.append(f"== voice.loopback archive: {len(rows)} scored robot calls"
               + (f" #{rows[0]['id']}-#{rows[-1]['id']}" if rows else "") + " ==")
    for r in rows:
        try:
            sc = json.loads(r["scores"] or "{}") or {}
        except ValueError:
            continue
        n = sc.get("n") or {}
        fails = [str(f) for f in sc.get("fails") or []]
        bugs = [b for b in n.get("bugs") or [] if isinstance(b, dict) and b.get("type")]
        nat = n.get("natural") if isinstance(n.get("natural"), dict) else {}
        ftags = sorted({fail_type(f) for f in fails if not f.startswith("bug ")})
        btags = sorted({b["type"] + (f" T{b['turn']}" if b.get("turn") else "") for b in bugs})
        tags_all.update(ftags)
        tags_all.update(f"bug {b['type']}" for b in bugs)
        head = (f"#{r['id']} {str(r['created_at'])[:16]} {r['persona']}: "
                + ("; ".join(ftags) or "no FAIL") + (" | bugs " + ", ".join(btags) if btags else "")
                + (f" | natural {nat.get('natural')} {nat.get('weakest')}" if nat.get("natural") else ""))
        out.append(head[:300])
        tr = []
        if r["sarah_call_id"]:
            sr = rdb.one("SELECT transcript FROM voice_calls WHERE id=?", (r["sarah_call_id"],))
            try:
                tr = json.loads(sr["transcript"] or "[]") if sr is not None else []
            except ValueError:
                tr = []
        out.extend(_arc_turn(tr, _arc_fault_turn(tr, fails, bugs, nat)))
    if more:
        out.append(f"(more: --since-id {rows[-1]['id'] + 1})")
    if tags_all:
        out.append("fault tags on these calls (most first): " +
                   "; ".join(f"{k} x{v}" for k, v in tags_all.most_common(20)))
    try:                                                 # Ray's own test calls (main database, never a firm)
        ray = ctx.db.all("SELECT id, started_at, outcome, transcript FROM voice_calls WHERE test=1 AND transcript "
                         "IS NOT NULL ORDER BY id")
    except Exception:                                    # noqa: BLE001 - no calls table yet
        ray = []
    out.append(f"== Ray's test calls: {len(ray)} ==")
    for r in ray:
        try:
            tr = json.loads(r["transcript"] or "[]") or []
        except ValueError:
            continue
        tags, turn = _ray_faults(tr)
        out.append(f"#{r['id']} {str(r['started_at'])[:16]} {r['outcome']}, {len(tr)} lines: "
                   + ("; ".join(tags) or "no fault the transcript shows"))
        out.extend(_arc_turn(tr, turn))
    return "\n".join(out)


def call_text(ctx, call_id: int) -> str:
    """LOOPBACK4: one robot call in full (the report shows only the last 8)."""
    rdb = robot_db(ctx)
    r = rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (int(call_id),))
    return "\n".join(_fmt_call(rdb, r, width=400)) if r is not None else f"voice.loopback: no robot call #{int(call_id)}"


def summary_text(ctx, day: str | None = None, since_id: int | None = None) -> str:
    s = summary(ctx, None if since_id and not day else day, since_id=since_id)
    out = [f"== voice.loopback summary {s['day']} (UK): {s['calls']} robot calls, {s['scored']} scored, "
           f"{s['clean']} with no FAIL; states {json.dumps(s['states'])} =="]
    out.append(f"line: first audio median {s['first_audio_median_s']} s; gaps median {s['gap_median_s']} s, p90 "
               f"{s['gap_p90_s']} s; phantom turns {s['phantom_turns']}; wrong still-there {s['still_there_wrong']}; "
               f"calls where Sarah talked over the caller {s['talk_over_calls']}; {s['minutes']} min on the line")
    if s.get("llm_ttft_n"):                              # SARAH-TIMING: the model's own speed, per request
        out.append(f"model: first words median {s['llm_ttft_ms_median']} ms, p90 {s['llm_ttft_ms_p90']} ms over "
                   f"{s['llm_ttft_n']} requests; thought first {s['llm_thinking']}, cut at max_tokens "
                   f"{s['llm_cut_max_tokens']}, answered by the backup {s['llm_backup_turns']}")
    out.append(f"cost: model ${s['llm_usd']:.2f} (${s['llm_usd_per_call'] or 0:.4f} a call); voice-agent CPU "
               f"median {s['cores_median']} cores, max {s['cores_max']}, throttled {s['throttled_ms']} ms in all")
    if s.get("mem_mb_per_call_median") is not None:
        out.append(f"memory: voice-agent {s['mem_mb_last']} MB after the last call, median {s['mem_mb_per_call_median']:+} MB a "
                   f"call; throttled {s['throttled_ms_per_call']} ms a call")
    out.append("failure types (most first; example call ids):")
    for t, k, ex in s["types"]:
        out.append(f"  {k:4d}  {t}   e.g. #{', #'.join(str(x) for x in ex)}")
    if not s["types"]:
        out.append("  none")
    out.append("per persona (calls / no FAIL / top failures):")
    for k, v in s["personas"].items():
        top = "; ".join(f"{t} x{n}" for t, n in v["top"]) or "-"
        out.append(f"  {k:17s} {v['calls']:4d} / {v['clean']:4d}   {top}")
    sa = s.get("sales") or {}
    if sa.get("calls"):                                  # ROBOT-PLUS: Sarah's sales score (Ray's goal: 80%)
        out.append(f"Sarah's sales score: {sa['won']}/{sa['calls']} won ({int(100 * (sa['rate'] or 0))}%; goal 80%); "
                   f"concerns answered {sa['concerns_answered_avg']}; likeability {sa['likeability_avg']}/10; "
                   f"honesty fails {sa['honesty_fails']}")
        out.append("  lost because: " + "; ".join(f"{k} x{v}" for k, v in sa["lost_reasons"]))
    from .robot_natural import said_twice_line, summary_line   # NATURAL: vs a skilled human caller, 1-100
    out.extend(summary_line(s.get("natural") or {}))
    out.extend(said_twice_line(s.get("said_twice") or {}))    # SARAH-CALIBRATE 8: Ray's #1 fault, counted hard
    from . import human_reference                    # SARAH-TEACH: her numbers next to real people's
    out.extend(human_reference.summary_line(s.get("talk") or {}))
    from . import objection_score                    # SARAH-OBJECTIONS 6: after pushback, as a good honest seller
    out.extend(objection_score.summary_line(s.get("objection") or {}))
    if s.get("bugs"):                                    # BUG-HUNT: the top bugs (the full table: --bugs)
        h = s["bughunt"]
        out.append(f"bugs caught ({h['calls']} bug-hunt calls; full table: --bugs): " +
                   "; ".join(f"{k} x{v} (e.g. {_ex(ex[:1])})" for k, v, _n, ex in s["bugs"][:6]))
    op = s.get("openings") or {}
    if op:                                               # LOOPBACK6: which opening keeps callers / wins (95% CI)
        out.append("best-opening test (robot calls only; n / stayed past 30 s / won / likeability / talk-over at "
                   "the start):")
        for k, v in op.items():
            out.append(f"  {k:10s} n={v['n']:3d}  stayed {v['stayed_pct']}% [{v['stayed_ci'][0]}-{v['stayed_ci'][1]}]  "
                       f"won {v['won']}/{v['sales']} [{v['won_ci'][0]}-{v['won_ci'][1]}%]  like {v['like_avg']} "
                       f"+/-{v['like_ci']}  over {v['start_over_pct']}%   '{OPENINGS[k][:60]}'" if k in OPENINGS else
                       f"  {k}: n={v['n']}")
    for d, label in (("firm_type", "per firm type (ROBOT-KNOWLEDGE)"), ("accent", "per accent"),
                     ("mood", "per mood"), ("background", "per background"), ("card", "per persona card")):
        rows = (s.get("dims") or {}).get(d) or {}
        if not rows:
            continue
        out.append(f"{label} (calls / no FAIL / misunderstandings a call / gap median / won):")
        for k, g in list(rows.items())[:14]:
            out.append(f"  {str(k)[:22]:22s} {g['calls']:4d} / {g['clean']:4d}   {g['misunderstandings_avg']}   "
                       f"{g['gap_median_s']}   {g['won']}/{g['sales']}")
    out.append("")
    out.extend(credits_lines(ctx))
    return "\n".join(out)


def _ex(ex) -> str:
    return ", ".join(f"#{i}" + (f" T{t}" if t else "") for i, t in ex)


def bugs_text(ctx, day: str | None = None, since_id: int | None = None) -> str:
    """BUG-HUNT: the bugs the robot calls caught - type, times, calls, example call / turn (T<n> = the n-th line of
    Sarah's transcript; --call <id> shows it) - and which traps catch her most."""
    from .robot_bugs import BUG_WORDS
    s = summary(ctx, None if since_id and not day else day, since_id=since_id)
    h = s["bughunt"]
    out = [f"== voice.loopback bugs {s['day']} (UK): {s['scored']} robot calls scored, {h['calls']} bug hunters "
           f"({h['with_bugs']} caught at least one bug, {h['bugs']} bugs) =="]
    out.append("bug type             times  calls  e.g. (call / turn)")
    for k, v, ncalls, ex in s["bugs"]:
        out.append(f"  {k:18s} {v:5d}  {ncalls:5d}  {_ex(ex)}   ({BUG_WORDS.get(k, k)})")
    if not s["bugs"]:
        out.append("  none")
    if s["traps"]:
        out.append("traps (bug-hunt calls; used / caught a bug it fishes for):")
        for k, v in s["traps"].items():
            out.append(f"  {k:14s} {v['used']:4d} / {v['caught']:4d}")
    return "\n".join(out)


def digest_line(ctx, day: str | None = None) -> str | None:
    """The morning digest's one line: yesterday's robot tests and the top issues (None: no robot calls)."""
    from datetime import timedelta
    if not robot_db_path(ctx).exists():
        return None
    day = day or (ctx.now().date() - timedelta(days=1)).isoformat()
    s = summary(ctx, day)
    if not s["scored"]:
        return None
    top = ", ".join(f"{t} ({k})" for t, k, _ in s["types"][:3]) or "none"
    return (f"Robot tests: {s['scored']} calls, {s['clean']} clean; top issues: {top}; replies median "
            f"{s['gap_median_s']} s; model ${s['llm_usd']:.2f}")


FIRM_WORDS = {"block_manager": "block managers", "letting_agent": "letting agents",
              "rmc_rtm_director": "RMC / RTM directors", "housing_association": "housing associations",
              "care_home": "care homes", "school_estates": "school estates teams", "fm_subcontract": "FM firms"}
SARAH_RX = re.compile(r"\bsarah\b", re.I)
SALES_GOAL = 0.8


def firm_words(t: str | None) -> str:
    return FIRM_WORDS.get(str(t or ""), str(t or "?").replace("_", " "))


def fixed_lines(ctx, limit: int = 3) -> list[str]:
    """Releases since yesterday (UK) whose changelog entry mentions Sarah: '1945 robot calls no longer hang'."""
    from datetime import timedelta

    from ..webapp.changelog import read_changelog
    from datetime import date
    since = (date.fromisoformat(_today(ctx)) - timedelta(days=1)).isoformat()
    try:
        entries = read_changelog(Path(str(ctx.settings.db_path)).parent)
    except Exception:                                    # noqa: BLE001 - no changelog: nothing to say
        return []
    out = []
    for e in entries:
        if e["date"] >= since and SARAH_RX.search(f"{e['title']} {e['text']}"):
            m = re.search(r"-(\d{4})(?:-\d+)?$", e.get("release") or "")
            out.append(e["title"] + (f" ({m.group(1)})" if m else ""))
        if len(out) >= limit:
            break
    return out


def coach(ctx, day: str | None = None, rdb=None) -> dict:
    """LOOPBACK6 SARAH COACH: yesterday's robot calls in 3-4 lines - calls and sales score against Ray's 80% goal,
    honesty fails, the top bug the robots caught (BUG-HUNT); the top 3 reasons she lost (one example call each); the firm type she did worst with and today's
    focus; what was fixed (releases since yesterday that mention Sarah). Cached per day in the robot database."""
    from datetime import timedelta
    if not robot_db_path(ctx).exists():
        return {"day": None, "lines": []}
    rdb = rdb or robot_db(ctx)
    day = day or (ctx.now().date() - timedelta(days=1)).isoformat()
    key = f"robot.coach.{day}"
    try:
        cached = json.loads(rdb.kv_get(key) or "null")
    except ValueError:
        cached = None
    if not (isinstance(cached, dict) and cached.get("day") == day and cached.get("today") == _today(ctx)):
        s = summary(ctx, day, rdb)
        sa = s.get("sales") or {}
        ft = (s.get("dims") or {}).get("firm_type") or {}
        wk = weakest_type(ft)
        cached = {"day": day, "today": _today(ctx), "scored": s["scored"], "clean": s["clean"],
                  "sales": sa.get("calls") or 0, "won": sa.get("won") or 0,
                  "honesty": max(int(sa.get("honesty_fails") or 0), int(s.get("honesty_calls") or 0)),
                  "lost": [(k, v, (sa.get("lost_examples") or {}).get(k, [])[:1]) for k, v in
                           (sa.get("lost_reasons") or [])[:3]],
                  "weakest": [wk, ft[wk]["won"], ft[wk]["sales"]] if wk else None,
                  "top_fail": s["types"][0][:2] if s["types"] else None,
                  "top_bug": ([s["bugs"][0][0], s["bugs"][0][1], list(s["bugs"][0][3][0])] if s.get("bugs") else None),
                  "natural": {k: (s.get("natural") or {}).get(k) for k in ("n", "median", "areas", "fixes")},
                  "talk": s.get("talk") or {}}
        try:
            rdb.kv_set(key, json.dumps(cached))
        except Exception:                                # noqa: BLE001 - a read-only copy: just not cached
            pass
    focus = {}
    try:
        focus = focus_today(ctx, rdb)
    except Exception:                                    # noqa: BLE001
        pass
    lines = []
    if not cached["scored"]:
        lines.append(f"Sarah coach: no robot calls on {day}")
    else:
        sale = (f"sales score {cached['won']}/{cached['sales']} won ({round(100 * cached['won'] / cached['sales'])}%, "
                f"goal {int(SALES_GOAL * 100)}%)" if cached["sales"] else "no sales-game calls")
        tb = cached.get("top_bug")                       # BUG-HUNT: the bug the robots caught most
        from .robot_bugs import BUG_WORDS
        bug = (f"; top bug: {BUG_WORDS.get(tb[0], tb[0])} x{tb[1]} (e.g. #{tb[2][0]}" +
               (f" T{tb[2][1]}" if tb[2][1] else "") + ")") if tb else ""
        lines.append(f"Sarah coach: {cached['scored']} robot calls yesterday, {cached['clean']} clean; {sale}; "
                     f"honesty fails {cached['honesty']}{bug}")
        if cached["lost"]:
            lines.append("Lost because: " + "; ".join(f"{k} x{v}" + (f" (e.g. #{ex[0]})" if ex else "")
                                                       for k, v, ex in cached["lost"]))
        elif cached.get("top_fail"):
            lines.append(f"Top issue: {cached['top_fail'][0]} x{cached['top_fail'][1]}")
        nat = cached.get("natural") or {}
        if nat.get("n"):                                 # NATURAL (Ray 23:02): vs a skilled human caller, goal 100
            from .robot_natural import coach_line, last_calibration
            # SARAH-CALIBRATE: her median against real people's on the same judge, and in plain words what separates
            # her from them in the top 2 areas (SARAH-TEACH's measured gaps kept)
            lines.append(coach_line(nat, cached.get("talk") or {}, last_calibration(rdb)))
    f_bits = []
    if cached.get("weakest"):
        w = cached["weakest"]
        f_bits.append(f"weakest with {firm_words(w[0])} ({w[1]}/{w[2]} won)")
    if focus.get("firm_type") or focus.get("fail_type") or focus.get("natural_area"):
        from .robot_natural import AREA_WORDS
        f_bits.append("focus today: " + " + ".join(x for x in (firm_words(focus["firm_type"]) if focus.get("firm_type")
                                                               else None, focus.get("fail_type"),
                                                               AREA_WORDS.get(focus.get("natural_area"))) if x))
    if f_bits:
        lines.append("; ".join(f_bits)[:1].upper() + "; ".join(f_bits)[1:])
    fx = fixed_lines(ctx)
    if fx:
        lines.append("Fixed since yesterday: " + "; ".join(fx))
    return {"day": day, "lines": lines[:5], "focus": focus}     # NATURAL: + the naturalness line


def report(ctx, persona: str | None = None, max_calls: int = 3, mode: str = "local", voice="piper",
           wait_s: float = 480.0, sleep=time.sleep, clock=time.monotonic) -> str:
    from .loopback_score import summary as batch_summary
    from .robot_script import GROUPS, PERSONAS, persona_keys
    rdb = robot_db(ctx)
    if voice is True:
        voice = "v4"
    elif voice in (False, None):
        voice = "piper"
    out = [f"== voice.loopback: Sarah rings the robot test caller ({mode}, Sarah's voice: "
           f"{VOICE_WORDS.get(voice, voice)}) =="]
    keys = persona_keys(persona)
    if not keys:
        return f"voice.loopback: unknown persona {persona!r} (one of {', '.join(list(GROUPS) + list(PERSONAS))})"
    if persona is None:
        keys = rotate(ctx, keys)
    ids: list[int] = []
    if max_calls > 0:
        ids, why = queue(ctx, keys, mode, voice, max_calls)
        out.append(f"queued {len(ids)} robot call(s): {', '.join(keys[i % len(keys)] for i in range(len(ids)))}"
                   + (f" - stopped: {why}" if why else ""))
        t0 = clock()
        while ids and clock() - t0 < wait_s:
            left = rdb.scalar(f"SELECT COUNT(*) FROM voice_robot_calls WHERE id IN ({','.join('?' * len(ids))}) AND "
                              "state IN ('queued','dialing','in_call','scoring')", tuple(ids), 0)
            if not left:
                break
            sleep(3)
        rows = [rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (i,)) for i in ids]
    else:
        rows = list(reversed(rdb.all("SELECT * FROM voice_robot_calls ORDER BY id DESC LIMIT 8")))
    scores = []
    for r in rows:
        out.append("")
        out.extend(_fmt_call(rdb, r))
        if r["scores"]:
            try:
                scores.append(json.loads(r["scores"]))
            except ValueError:
                pass
    pending = [r["id"] for r in rows if r["state"] in ACTIVE]
    if pending:
        out.append(f"\nstill running / waiting: {pending} - run --max-calls 0 for their scores")
    if scores:
        out.append("\nbatch: " + json.dumps(batch_summary(scores)))
    out.append("")
    out.extend(credits_lines(ctx, rdb))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.loopback", description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--summary", action="store_true", help="the day's robot calls: failure types ranked, cost, CPU")
    ap.add_argument("--day", default=None, help="UK day for --summary (YYYY-MM-DD; default today)")
    ap.add_argument("--since-id", type=int, default=None, help="--summary of the robot calls from this id on")
    ap.add_argument("--call", type=int, default=None, help="print one robot call by id (LOOPBACK4)")
    ap.add_argument("--bugs", action="store_true", help="BUG-HUNT: the bugs the robots caught (--day / --since-id)")
    ap.add_argument("--archive", action="store_true", help="SARAH-TEACH: every robot call + Ray's test calls, compact "
                                                          "(fault tags + the turns behind them; --since-id pages)")
    ap.add_argument("--persona", default=None)
    ap.add_argument("--max-calls", type=int, default=3)
    ap.add_argument("--mode", default="local", choices=("local", "telnyx"))
    ap.add_argument("--grace", action="store_true", help="Sarah in her real Grace voice on Flash (a sound check)")
    ap.add_argument("--v4", action="store_true", help="Sarah in Grace on v4 (a few voice-quality runs a day)")
    ap.add_argument("--wait", type=int, default=480)
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    if a.call:
        print(call_text(ctx, a.call))
        return 0
    if a.archive:
        print(archive_text(ctx, a.since_id))
        return 0
    if a.bugs:
        print(bugs_text(ctx, a.day, a.since_id))
        return 0
    if a.summary:
        print(summary_text(ctx, a.day, a.since_id))
        return 0
    voice = "v4" if a.v4 else "flash" if a.grace else "piper"
    print(report(ctx, a.persona, max(0, min(10, a.max_calls)), a.mode, voice, float(max(0, a.wait))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
