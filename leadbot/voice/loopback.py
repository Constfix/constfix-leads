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

Safety:
  - robot calls dial ONLY the loopback target: Local/<int>@constfix-robot/n, or our own caller-ID number on the
    switchboard (robot_endpoint / assert_loopback) - never a consent row, never Ray's test phone, never 020 8144 8113;
  - their call rows live in their own SQLite file (data-run/voice-robot.sqlite: voice_calls / call_consent for
    Sarah's session + voice_robot_calls for the scores), so they are never leads, attempts, hand-offs or report rows
    on the live database; Sarah's model spend still goes on the live database under the AI cap;
  - caps (limits voice.loopback, per UK day): robot calls 20 local / 3 telnyx, ElevenLabs characters 8,000, Telnyx
    £0.50; Sarah speaks on Flash in her SAME voice (Grace) unless --v4 (at most v4_per_day calls); the robot speaks
    with local Piper (never ElevenLabs);
  - one call at a time: never while a real call is queued or on the line, and calls.busy sees a robot call.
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
DEFAULTS = {"enabled": True, "local_per_day": 20, "telnyx_enabled": False, "telnyx_per_day": 3,
            "telnyx_gbp_per_day": 0.5, "telnyx_gbp_per_leg_min": 0.02, "el_chars_per_day": 8000,
            "el_chars_reserve": 900, "tts": "flash", "v4_per_day": 3, "robot_voice": "en_GB-northern_english_male-medium",
            "max_call_s": 120, "llm_calls_per_call": 6, "llm_calls_per_day": 60, "queued_max_min": 15}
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
  llm_calls INTEGER NOT NULL DEFAULT 0
);
"""


class LoopbackError(RuntimeError):
    pass


def cfg(ctx) -> dict:
    from collections.abc import Mapping

    from ..limits import thaw
    v = ctx.limits.get("voice", "loopback", default=None)
    return {**DEFAULTS, **(thaw(v) if isinstance(v, Mapping) else {})}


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


def call_cfg(c: dict, rctx, token: str | None) -> dict:
    """Sarah's voice config for a robot call: her SAME voice on Flash (credits.cheap_reason reads flash_reason) unless
    the batch asked for v4. Nothing else changes."""
    try:
        row = row_for_token(rctx.db, token)
    except Exception:                                    # noqa: BLE001
        row = None
    if row is not None and row["tts"] == "v4":
        return c
    return {**c, "flash_reason": "robot test call: Flash, same voice (limits voice.loopback.tts)"}


def sarah_llm(ctx):
    """Sarah's model for a robot call: the same client and model, spend on the LIVE database (AI cap).
    LATENCY 17 Dec: exactly a real call's (session.make_llm: the kept-open connection, the shared prompt cache, the
    per-answer timings in the call's metrics) - only the spend's purpose differs."""
    from .session import make_llm
    return make_llm(ctx, purpose="voice_robot_sarah")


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
            "v4": sum(1 for r in counted if r["tts"] == "v4"),
            "el_chars": sum(int(r["el_chars"] or 0) for r in rows),
            "el_reserved": int(c["el_chars_reserve"]) * len(active),
            "telnyx_gbp": round(sum(float(r["telnyx_gbp"] or 0) for r in rows), 3),
            "telnyx_reserved": round(est_tel * sum(1 for r in active if r["mode"] == "telnyx"), 3),
            "llm_calls": sum(int(r["llm_calls"] or 0) for r in rows)}


def _telnyx_est(c: dict, seconds: float) -> float:
    """Both legs (out and back in), each rounded up to the minute."""
    return 2 * math.ceil(max(1.0, seconds) / 60.0) * float(c.get("telnyx_gbp_per_leg_min") or 0)


def cap_why(ctx, mode: str, v4: bool = False, rdb=None) -> str | None:
    """None = one more robot call of this kind fits today's caps; else why not."""
    c = cfg(ctx)
    if not c.get("enabled"):
        return "robot test calls are OFF (limits voice.loopback.enabled)"
    if mode not in ("local", "telnyx"):
        return f"unknown mode {mode!r}"
    if mode == "telnyx":
        why = telnyx_ready(ctx)
        if why:
            return why
    u = usage(ctx, rdb)
    per = int(c["local_per_day"] if mode == "local" else c["telnyx_per_day"])
    if u[mode] >= per:
        return f"today's {mode} robot calls used ({u[mode]}/{per}, limits voice.loopback.{mode}_per_day)"
    if v4 and u["v4"] >= int(c["v4_per_day"]):
        return f"today's v4 robot calls used ({u['v4']}/{c['v4_per_day']}): Flash only"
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
def queue(ctx, personas: list[str], mode: str = "local", v4: bool = False, n: int = 1,
          batch: str | None = None) -> tuple[list[int], str | None]:
    from .robot_script import PERSONAS
    rdb = robot_db(ctx)
    batch = batch or secrets.token_hex(4)
    ids, why = [], None
    for i in range(max(0, int(n))):
        why = cap_why(ctx, mode, v4, rdb)
        if why:
            break
        p = personas[i % len(personas)]
        if p not in PERSONAS:
            why = f"unknown persona {p!r}"
            break
        ids.append(rdb.insert("INSERT INTO voice_robot_calls(created_at, day, mode, persona, tts, batch, state, token) "
                              "VALUES (?,?,?,?,?,?,?,?)", (_utc(), _today(ctx), mode, p, "v4" if v4 else "flash",
                                                           batch, "queued", TOKEN_PREFIX + secrets.token_urlsafe(15))))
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


def voice_ready(v, name: str) -> tuple[bool, str | None]:
    """(ready, why not). The robot's Piper voice is fetched (once, ~60 MB) and loaded in a background thread, so the
    dialler - and Ray's real calls behind it - never wait for it; the robot call stays queued meanwhile."""
    import threading
    if getattr(v, "_voice", True) is not None:
        return True, None
    st = _PREP.get(name)
    if st is None or (not st["t"].is_alive() and st["err"]):
        if st is not None and st["err"]:
            _PREP.pop(name, None)
            return False, st["err"]
        st = {"err": None}

        def run():
            try:
                v.ensure()
            except Exception as e:                       # noqa: BLE001
                st["err"] = f"robot voice (Piper) not available: {type(e).__name__}: {str(e)[:80]}"
        st["t"] = threading.Thread(target=run, name="robot-voice", daemon=True)
        _PREP[name] = st
        st["t"].start()
        return False, None
    if st["t"].is_alive():
        return False, None
    return getattr(v, "_voice", None) is not None, st["err"]


def _consent_row(rdb) -> int:
    from .robot_script import FIRM
    r = rdb.one("SELECT id FROM call_consent WHERE number='robot-loopback'")
    if r is not None:
        return int(r["id"])
    return rdb.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, line, "
                      "test, state, imported_at, imported_by, team_briefed, team_briefed_source) "
                      "VALUES (?,?,?,?,?,date('now'),?,?,?,datetime('now'),?,?,?)",
                      ("robot-loopback", FIRM["company"], FIRM["what_they_do"], FIRM["who"],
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

    def ago(s: float) -> str:
        return datetime.fromtimestamp(now - s, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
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
        score_row(ctx, rdb, r)
    rdb.execute("UPDATE voice_calls SET state='done', outcome=COALESCE(outcome,'no_conversation') "
                "WHERE state IN ('dialing','in_call') AND started_at < ?", (ago(float(c["max_call_s"]) + 600),))


def _close_sarah(rdb, call_id) -> None:
    if call_id:
        rdb.execute("UPDATE voice_calls SET state='done', outcome=COALESCE(outcome,'no_conversation'), "
                    "ended_at=COALESCE(ended_at, ?) WHERE id=? AND state IN ('dialing','in_call')", (_utc(), call_id))


def dial_round(ctx, originate_fn=None, voice_fn=None, env=None) -> int:
    """One round in the voice-agent's dialler (after the real calls): tidy up, score finished robot calls, and place
    the next queued one if nothing else is on the line. -> robot calls placed (0 / 1)."""
    from .robot_script import PERSONAS, robot_lines
    c = cfg(ctx)
    if not robot_db_path(ctx).exists():
        return 0
    rdb = robot_db(ctx)
    housekeeping(ctx, rdb)
    if not c.get("enabled") or _live_busy(ctx) or busy(ctx):
        return 0
    try:
        if ctx.db.one("SELECT 1 FROM voice_calls WHERE state='dialing' AND provider_ref='queued' LIMIT 1"):
            return 0                                     # a real call waits: it goes first
    except Exception:                                    # noqa: BLE001
        return 0
    row = rdb.one("SELECT * FROM voice_robot_calls WHERE state='queued' ORDER BY id LIMIT 1")
    if row is None:
        return 0
    from .voicelock import gate_why
    down = gate_why(ctx)
    if down:                                             # Sarah's one voice can't speak: no robot call either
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
    if persona.get("steps"):                             # the robot's lines are ready before it rings
        v = (voice_fn or robot_voice)(str(c["robot_voice"]))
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
    cid = _consent_row(rdb)
    sarah = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at, "
                       "est_gbp) VALUES (?,?,?,?,?,?,?,?)", (cid, row["token"], "sip", "robot", 1, "dialing", _utc(),
                                                             0))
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
    try:                                                 # Sarah's natural opening, written while it 'rings'
        from .session import CallSession
        CallSession(robot_ctx(ctx, rdb), sarah, llm=sarah_llm(ctx)).prepare_opening()
    except Exception as e:                               # noqa: BLE001
        log.warning("robot call: opening not prepared: %s", type(e).__name__)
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


def _thinker(ctx, c: dict):
    """The 'llm' persona's replies: the cheap model, spend on the live database (purpose voice_robot), capped."""
    def think(prompt: str) -> str | None:
        from ..llm import LLM
        from .robot_script import LLM_SYSTEM
        if usage(ctx)["llm_calls"] >= int(c["llm_calls_per_day"]):
            return None
        base = getattr(ctx, "llm", None)
        model = str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
        llm = LLM(getattr(base, "provider", None) or ctx.settings.llm_provider,
                  getattr(base, "key", None) or ctx.settings.llm_key, model, db=ctx.db)
        if base is not None and getattr(base, "cap_fn", None):
            llm.cap_fn = base.cap_fn
        text = llm.complete(LLM_SYSTEM, prompt, max_tokens=60, purpose="voice_robot")
        return re.split(r"(?<=[.?!])\s", (text or "").strip().strip('"'))[0][:140] or None
    return think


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
    persona = PERSONAS[row["persona"]]
    voice = robot_voice(str(c["robot_voice"])) if persona.get("steps") else None
    call = RobotCall(websocket, persona, voice=voice, hear=whisper_hear,
                     think=_thinker(ctx, c) if persona.get("llm") else None, max_call_s=float(c["max_call_s"]),
                     llm_cap=int(c["llm_calls_per_call"]))
    why = None
    try:
        line = await call.run()
    except Exception as e:                               # noqa: BLE001 - one robot call never stops the agent
        why = f"robot: {type(e).__name__}: {str(e)[:100]}"
        line = call.timeline()
    await asyncio.to_thread(
        rdb.execute, "UPDATE voice_robot_calls SET state='scoring', line=?, llm_calls=?, ended_at=?, "
                     "why=COALESCE(?, why) WHERE id=?",
        (json.dumps(line), call.engine.llm_calls, _utc(), why, row["id"]))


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
def score_row(ctx, rdb, row) -> dict:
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
    res = score(line, sarah, expect, still_there_s=st)
    if not line.get("events"):
        res["fails"].insert(0, "no audio timeline from the robot (the call never connected both ways)")
    chars = int(((sarah.get("metrics") or {}).get("tts_chars")) or 0)
    gbp = _telnyx_est(c, float(line.get("ended_s") or 0)) if row["mode"] == "telnyx" and line.get("ended_s") else 0.0
    rdb.execute("UPDATE voice_robot_calls SET state='done', scores=?, fails=?, el_chars=?, telnyx_gbp=? WHERE id=?",
                (json.dumps(res), len(res["fails"]), chars, round(gbp, 3), row["id"]))
    _close_sarah(rdb, row["sarah_call_id"])
    return res


# LATENCY 17 Dec: Sarah's own per-stage numbers (voice_calls.metrics, copied by loopback_score) shown per call: end of
# turn, speech-to-text (and Scribe's commit), the model (first sentence, time to first words), the voice, the whole
# answer (median, p90), answers the model started on partial words (used / missed), prompt-cache hits
STAGE_KEYS = ("eot_ms_median", "eot_ms_max", "stt_ms_median", "stt_commit_ms_median", "llm_first_ms_median",
              "llm_ttft_ms_median", "tts_first_ms_median", "answer_ms_median", "answer_ms_p90", "ahead_used",
              "ahead_missed", "llm_cache_hits", "llm_requests", "short_answer_ends", "smart_timeouts")


def _fmt_call(rdb, r) -> list[str]:
    head = (f"#{r['id']} {r['mode']} {r['persona']} (Sarah on {'v4' if r['tts'] == 'v4' else 'Flash, same voice'}) "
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
                                                         "sarah_tts", "sarah_barge", "sarah_turn_det", "own_"))}
    if own:
        out.append(f"  her own metrics: {json.dumps(own)[:300]}")
    stages = {k: n[f"sarah_{k}"] for k in STAGE_KEYS if n.get(f"sarah_{k}") is not None}
    if stages:                                           # LATENCY: where each reply gap went (ms), never cut short
        out.append(f"  reply stages: {json.dumps(stages)}")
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
        out.append(f"    {e.get('t', 0):6.2f}-{e.get('end', 0):6.2f} {who} {str(e.get('text') or '')[:110]}")
    out.append("  Sarah's transcript (what she heard / said):")
    for t in tr[:24]:
        out.append(f"    {'them' if t.get('who') == 'them' else 'ai  '}: {str(t.get('text') or '')[:110]}"
                   + (f"  [{t.get('note')}]" if t.get("note") else ""))
    return out


def credits_lines(ctx, rdb=None) -> list[str]:
    c = cfg(ctx)
    u = usage(ctx, rdb)
    from .credits import multiplier
    est = round(u["el_chars"] * multiplier("eleven_flash_v2_5"), 0)
    return [f"credits today (UK {_today(ctx)}): robot calls local {u['local']}/{c['local_per_day']}, telnyx "
            f"{u['telnyx']}/{c['telnyx_per_day']} (v4 {u['v4']}/{c['v4_per_day']}); ElevenLabs characters "
            f"{u['el_chars']}/{c['el_chars_per_day']} (~{est:.0f} credits on Flash); Telnyx £{u['telnyx_gbp']:.2f}/"
            f"£{float(c['telnyx_gbp_per_day']):.2f}; robot model replies {u['llm_calls']}/{c['llm_calls_per_day']}"]


def report(ctx, persona: str | None = None, max_calls: int = 3, mode: str = "local", v4: bool = False,
           wait_s: float = 480.0, sleep=time.sleep, clock=time.monotonic) -> str:
    from .loopback_score import summary
    from .robot_script import GROUPS, PERSONAS, persona_keys
    rdb = robot_db(ctx)
    out = [f"== voice.loopback: Sarah rings the robot test caller ({mode}) =="]
    keys = persona_keys(persona)
    if not keys:
        return f"voice.loopback: unknown persona {persona!r} (one of {', '.join(list(GROUPS) + list(PERSONAS))})"
    if persona is None:
        keys = rotate(ctx, keys)
    ids: list[int] = []
    if max_calls > 0:
        ids, why = queue(ctx, keys, mode, v4, max_calls)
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
        out.append("\nbatch: " + json.dumps(summary(scores)))
    out.append("")
    out.extend(credits_lines(ctx, rdb))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.loopback", description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--persona", default=None)
    ap.add_argument("--max-calls", type=int, default=3)
    ap.add_argument("--mode", default="local", choices=("local", "telnyx"))
    ap.add_argument("--v4", action="store_true", help="Sarah on v4 (a few voice-quality runs a day)")
    ap.add_argument("--wait", type=int, default=480)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), a.persona, max(0, min(10, a.max_calls)), a.mode, a.v4, float(max(0, a.wait))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
