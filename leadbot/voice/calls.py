"""The dialer (B4, 16 Dec): which consented number may be called now, and placing ONE call at a time. BUILT OFF.

A real call is placed only when EVERY one of these holds (gate()):
  - limits voice.enabled is true (false in git);
  - script.WORDING_APPROVED (Ray approves the opening / voicemail / closing lines);
  - the line is set up (transports.py: SIP via Asterisk, or Twilio) - credentials only from env / Ray's Settings page;
  - limits voice.monthly_cap_gbp > what this month's calls are estimated to have cost (+ this one); 0 in git;
  - the call window: Mon-Fri 09:30-17:00 UK, never 24 Dec - 1 Jan nor an England & Wales bank holiday;
  - no other call in progress (one at a time); at most voice.per_day calls a day; the bot isn't paused.
and the number (eligible()):
  - is in call_consent, state 'ok' (a mobile stays 'held' until Ray marks it a company line), not withdrawn;
  - its consent is at most voice.consent_max_days old (183: a house rule, research round 11);
  - is not on the do-not-contact / client / suppression lists (number or company);
  - has had fewer than voice.max_attempts (2) attempts, and none today.

Test mode (python -m leadbot.voice.calls --test-calls N, N <= 10): ONLY rows Ray marked 'test' in the app (his own
phone), whatever voice.enabled, the wording approval or the window say - so he can hear it and measure the pause
before it goes live; the line, the budget cap and one-call-at-a-time still apply.

Every call: a voice_calls row (consent row id, a random token, transport, state, outcome, transcript, metrics); the
number itself is never logged. Finished calls are handed to sales@ + Telegram by handoff.py (leadbot's own job).
Read-only report: python -m leadbot.voice.calls --report
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import date, datetime, timedelta, timezone

from . import consent, script
from .transports import TransportError, transport_for

SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_calls (
  id INTEGER PRIMARY KEY,
  consent_id INTEGER NOT NULL,
  token TEXT NOT NULL UNIQUE,
  transport TEXT NOT NULL,
  provider_ref TEXT,
  test INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL,              -- dialing | in_call | done | no_answer | failed
  answered_by TEXT,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  duration_s INTEGER,
  outcome TEXT,                     -- talked | opted_out | voicemail | no_answer | no_conversation | error | failed
  transcript TEXT,                  -- json [{who: ai|them, text}]
  summary TEXT,                     -- json: what the caller said (interested, who looks after contractors, notes)
  metrics TEXT,                     -- json: turns, reply gap (test calls measure the pause)
  est_gbp REAL NOT NULL DEFAULT 0,
  handed_off INTEGER NOT NULL DEFAULT 0,
  email_given TEXT,                 -- the contractors' address the caller gave (company / role, or a named one held)
  email_kind TEXT,                  -- role | person (the email lane's director check decides at hand-off)
  email_confirmed_at TEXT,          -- EMAILFIX: they said yes to her read-back of email_given (else not confirmed)
  ray_list_at TEXT,                 -- HUMAN-D2: Ray tapped 'on their list' (never inferred)
  ray_job_at TEXT,                  -- HUMAN-D2: Ray tapped 'first job' (never inferred)
  firm_brief TEXT                   -- FIRM-BRIEF: json {brief, contacted, how} - what Sarah knew about the firm
);
"""
DEFAULTS = {"enabled": False, "transport": "sip", "monthly_cap_gbp": 0, "est_gbp_per_call": 0.05,
            "window": {"days": [0, 1, 2, 3, 4], "start": "09:30", "end": "17:00"}, "max_attempts": 2,
            "per_day": 30, "consent_max_days": 183, "stale_minutes": 15, "test_only": True,
            # HUMAN-D 17 Dec: what Ray's own test phone hears - 'briefed' (what signed firms hear) | 'unbriefed'
            "test_opening": "briefed",
            # OPENING-FIX 17 Dec (Ray 14:44: 'Silence for a few seconds? "Hello? You still there?"'): seconds of the
            # caller's silence after Sarah finished speaking -> STILL_THERE (twice at most), then the close
            "still_there_s": 6,
            # OPENING-FIX 17 Dec (call #7: the opening came 0.19 s after pick-up, before Ray's 'Hello'): seconds to
            # wait for the callee's first words before opening anyway (Ofcom: never silent beyond ~2 s). TIMING 17 Dec
            # (call 9: she opened at 1.6 s, nobody had spoken): 1.7 s - heard ~1.9 s after pick-up; agent caps at 1.75
            "open_wait_s": 1.7,
            # HUMAN-C 17 Dec: the opening - 'natural' (the model, from what it knows; guarded in code) or 'classic'
            # (Ray's fixed line). Test calls natural now; real calls stay classic until Ray says go (proposed: natural)
            "opening_style": "classic", "opening_style_test": "natural"}
# England & Wales bank holidays (gov.uk) 2026-2027; 24 Dec - 1 Jan is always closed (BLACKOUT)
BANK_HOLIDAYS = {"2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04", "2026-05-25", "2026-08-31", "2026-12-25",
                 "2026-12-28", "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31", "2027-08-30",
                 "2027-12-27", "2027-12-28"}
MAX_TEST_CALLS = 10
FOLLOWUP_COLS = (("email_confirmed_at", "TEXT"), ("details_state", "TEXT"), ("details_why", "TEXT"),
                 ("details_emailed_at", "TEXT"), ("details_msg_id", "INTEGER"), ("details_tries", "INTEGER"))


def ensure(db) -> None:
    consent.ensure(db)
    db.executescript(SCHEMA)
    have = {r[1] for r in db.all("PRAGMA table_info(voice_calls)")}
    # Ray 23:19: the contractors' address; HUMAN-D2: Ray's taps 'on their list' / 'first job' (added to old tables);
    # FOLLOWUP 17 Dec: the read-back confirmed + the details email after the call (voice/followup.py)
    for col, typ in (("email_given", "TEXT"), ("email_kind", "TEXT"), ("ray_list_at", "TEXT"), ("ray_job_at", "TEXT"), ("firm_brief", "TEXT"),
                     *FOLLOWUP_COLS):
        if col not in have:
            db.execute(f"ALTER TABLE voice_calls ADD COLUMN {col} {typ}")
    from . import tags                                   # CALL-TAGS 17 Dec: auto_tag / ray_tag / ray_tag_at
    tags.ensure(db)
    scrub_names(db)


SCRUB_KEY = "voice_summary_roles_only"


def scrub_names(db) -> int:
    """Ray's NDA (HUMAN-D2b): summaries stored before the hand-off kept roles only - who looks after contractors is
    rewritten to its role words (a name -> ''). Once per database. -> rows changed."""
    import json
    try:
        if db.kv_get(SCRUB_KEY):
            return 0
    except Exception:                                    # noqa: BLE001 - no kv table (bare test db): nothing to do
        return 0
    from .handoff import role_of
    n = 0
    for r in db.all("SELECT id, summary FROM voice_calls WHERE summary LIKE '%who_looks_after_contractors%'"):
        try:
            s = json.loads(r["summary"] or "{}")
        except ValueError:
            continue
        if not isinstance(s, dict):
            continue
        role = role_of(s.get("who_looks_after_contractors"))
        if role != s.get("who_looks_after_contractors"):
            s["who_looks_after_contractors"] = role
            db.execute("UPDATE voice_calls SET summary=? WHERE id=?", (json.dumps(s), r["id"]))
            n += 1
    db.kv_set(SCRUB_KEY, "1")
    return n


def cfg(ctx) -> dict:
    from collections.abc import Mapping
    from ..limits import thaw
    v = ctx.limits.get("voice", default=None)
    c = {**DEFAULTS, **(thaw(v) if isinstance(v, Mapping) else {})}
    from .samples import apply_override                  # VOICE-SAMPLES: Ray's /voice pick (kv) over limits
    return apply_override(ctx, c)


def _hm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def in_window(ctx, now: datetime | None = None) -> str | None:
    """None inside the call window, else why not."""
    c = cfg(ctx)
    now = now or ctx.now()
    d = now.date()
    if (d.month == 12 and d.day >= 24) or (d.month == 1 and d.day == 1):
        return "closed 24 Dec - 1 Jan"
    if d.isoformat() in BANK_HOLIDAYS:
        return "bank holiday"
    w = c.get("window") or DEFAULTS["window"]
    if now.weekday() not in (w.get("days") or []):
        return "not a call day"
    t = now.hour * 60 + now.minute
    if not _hm(w.get("start", "09:30")) <= t < _hm(w.get("end", "17:00")):
        return f"outside {w.get('start')}-{w.get('end')} UK"
    return None


def month_spend(ctx, today: date) -> float:
    return float(ctx.db.scalar("SELECT SUM(est_gbp) FROM voice_calls WHERE started_at>=?",
                               (today.replace(day=1).isoformat(),), 0.0) or 0.0)


def busy(ctx, now_utc: datetime) -> bool:
    """A call still in progress (one at a time). Rows older than stale_minutes are closed by sweep(). LOOPBACK-SCALE:
    a robot test call never holds a real one up - the voice-agent hangs robot calls up when a real call is queued."""
    return bool(ctx.db.one("SELECT 1 FROM voice_calls WHERE state IN ('dialing','in_call')"))


def sweep(ctx, now_utc: datetime | None = None) -> int:
    """Calls the line never reported back on within stale_minutes: no answer (or ended without a goodbye)."""
    now_utc = now_utc or datetime.now(timezone.utc)
    cut = (now_utc - timedelta(minutes=int(cfg(ctx)["stale_minutes"]))).strftime("%Y-%m-%d %H:%M:%S")
    cur = ctx.db.execute("UPDATE voice_calls SET state='done', outcome=COALESCE(outcome, CASE state WHEN 'dialing' "
                         "THEN 'no_answer' ELSE 'no_conversation' END), ended_at=COALESCE(ended_at, ?) "
                         "WHERE state IN ('dialing','in_call') AND started_at < ?", (now_utc.strftime(
                             "%Y-%m-%d %H:%M:%S"), cut))
    return cur.rowcount or 0


def gate(ctx, test: bool = False, transport=None, now: datetime | None = None) -> str | None:
    """None = a call may be placed now; else why not (shown in the report and the app)."""
    c = cfg(ctx)
    if ctx.paused:
        return "the bot is paused"
    if not c.get("enabled"):                             # test calls too (lead 16 Dec 23:31): switch + line needed
        return "voice calls are OFF (limits voice.enabled)"
    from .voicelock import gate_why                      # VOICE-LOCK: her one voice can't speak -> no call, test ones too
    why = gate_why(ctx)
    if not why:
        try:                                             # CREDITS: Sarah's voice refused on every model - test calls
            from .credits import voice_block             # too (never another voice); resumes after a re-check
            why = voice_block(ctx)
        except Exception:                                # noqa: BLE001 - the gate never fails on this
            why = None
    if why:
        return why
    if not test:                                         # test numbers: any time, beyond per_day (Ray's own phone)
        if c.get("test_only", True):                     # lead 16 Dec: only Ray's test numbers until the lead flips it
            return "test-only mode (limits voice.test_only): only the numbers marked 'test' are called"
        if not script.wording_approved():
            return "the call wording is not approved by Ray yet (voice/script.py)"
        why = in_window(ctx, now)
        if why:
            return why
    tr = transport or transport_for(ctx)
    why = tr.ready()
    if why:
        return why
    cap = float(c.get("monthly_cap_gbp") or 0)
    today = (now or ctx.now()).date()
    if cap <= 0:
        return "monthly call budget is £0 (limits voice.monthly_cap_gbp)"
    if month_spend(ctx, today) + float(c.get("est_gbp_per_call") or 0) > cap:
        return f"monthly call budget (£{cap:g}) used up"
    if busy(ctx, datetime.now(timezone.utc)):
        return "another call is in progress"
    if not test and ctx.db.scalar("SELECT COUNT(*) FROM voice_calls WHERE test=0 AND started_at>=?",
                                  (today.isoformat(),), 0) >= int(c.get("per_day") or 0):
        return "today's call limit reached"
    return None


def _settings_phone() -> str | None:
    """Ray's own phone from the Settings page (VOICE_TEST_NUMBER), normalised - or None."""
    import os
    return consent.norm_any_number(os.environ.get("VOICE_TEST_NUMBER"))


def why_not(ctx, r, test: bool, today: date) -> str | None:
    """Why this consent row may not be called now (None = it may)."""
    c = cfg(ctx)
    if r["state"] == "withdrawn" or r["withdrawn_at"]:
        return "consent withdrawn"
    if test:
        if not r["test"]:
            return "not marked for testing"
        if c.get("test_only", True) and r["line"] != "test" and r["number"] != _settings_phone():
            return "test-only mode: only your own test phone (Settings), not a firm's row"   # REVIEW1 R2
    elif r["line"] == "test":
        return "Ray's own test phone: test calls only"
    else:
        if r["state"] != "ok":
            return "mobile held until Ray marks it a company line" if r["state"] == "held" else r["state"]
        if consent.expired(r, int(c.get("consent_max_days") or 183), today):
            return "consent older than the house limit"
        if int(r["attempts"] or 0) >= int(c.get("max_attempts") or 2):
            return "tried twice already"
        if r["last_attempt_at"] and str(r["last_attempt_at"])[:10] == today.isoformat():
            return "already tried today"
    return consent.suppressed(ctx, r)


def eligible(ctx, test: bool = False, today: date | None = None, limit: int = 50) -> list:
    ensure(ctx.db)
    today = today or ctx.now().date()
    rows = ctx.db.all("SELECT * FROM call_consent WHERE state!='withdrawn' ORDER BY attempts, "
                      "COALESCE(last_attempt_at,''), id")
    return [r for r in rows if why_not(ctx, r, test, today) is None][:limit]


def place(ctx, r, transport, test: bool = False) -> dict:
    """One call: the voice_calls row first (its token ties the line back to it), then the provider."""
    token = secrets.token_urlsafe(18)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    est = float(cfg(ctx).get("est_gbp_per_call") or 0)
    from . import firmbrief                              # FIRM-BRIEF 17 Dec: what Sarah knows about the firm, frozen
    brief = firmbrief.for_call(ctx, r)                   # with the call (prebuilt; else held data only, no network)
    cid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at, est_gbp, "
                        "firm_brief) VALUES (?,?,?,?,?,?,?,?)", (r["id"], token, transport.name, int(test), "dialing",
                                                                 stamp, est, json.dumps(brief) if brief else None))
    ctx.db.execute("UPDATE call_consent SET attempts=attempts+1, last_attempt_at=? WHERE id=?",
                   (ctx.now().strftime("%Y-%m-%d %H:%M:%S"), r["id"]))
    try:
        ref = transport.place(r["number"], token)
    except TransportError as e:
        ctx.db.execute("UPDATE voice_calls SET state='failed', outcome='failed', ended_at=? WHERE id=?",
                       (stamp, cid))
        ctx.db.execute("UPDATE call_consent SET attempts=attempts-1 WHERE id=?", (r["id"],))   # not an attempt
        ctx.db.log_event("voice_call_failed", None, "voice", {"call": cid, "consent": r["id"], "why": str(e)[:160]})
        return {"call": cid, "placed": False, "why": str(e)[:160]}
    ctx.db.execute("UPDATE voice_calls SET provider_ref=? WHERE id=?", (ref[:80] or None, cid))
    ctx.db.log_event("voice_call_placed", None, "voice", {"call": cid, "consent": r["id"], "transport": transport.name,
                                                          "test": bool(test)})
    return {"call": cid, "placed": True}


def run(ctx, test: bool = False, limit: int = 1, transport=None, now: datetime | None = None) -> dict:
    """Scheduler entry (job voice_calls) and the --test-calls mode: at most one call per run (one line)."""
    ensure(ctx.db)
    sweep(ctx)
    tr = transport or transport_for(ctx)
    why = gate(ctx, test, tr, now)
    if why:
        return {"placed": 0, "why": why}
    rows = eligible(ctx, test, (now or ctx.now()).date(), limit=max(1, limit))
    if not rows:
        if test and cfg(ctx).get("test_only", True):
            return {"placed": 0, "why": "nobody to call now (test-only mode: only your own phone from the Settings "
                                        "page is called)"}
        return {"placed": 0, "why": "nobody to call now" + (" (no row marked 'test')" if test else "")}
    res = place(ctx, rows[0], tr, test)
    return {"placed": int(res["placed"]), **({"why": res["why"]} if not res["placed"] else {}), "call": res["call"]}


def sync_test_phone(ctx) -> int | None:
    """Ray's own phone from the Settings page (VOICE_TEST_NUMBER, any country - a Telnyx trial calls only the number
    verified there) -> a consent row marked 'test', line 'test' (never called by the normal dialer). Live database
    only; the number never goes into an event or a log. -> its row id, or None."""
    num = _settings_phone()
    if not num:
        return None
    ensure(ctx.db)
    r = ctx.db.one("SELECT * FROM call_consent WHERE number=?", (num,))
    if r is None:
        return ctx.db.insert(
            "INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, line, test, "
            "state, imported_at, imported_by) VALUES (?,?,?,?,?,?,?,?,?,datetime('now'),?)",
            (num, "Ray (test phone)", "test calls", "Ray", "Ray's own phone (Settings: test calls only)",
             date.today().isoformat(), "test", 1, "ok", "Settings"))
    if r["state"] != "withdrawn" and (not r["test"] or r["line"] != "test"):
        # OPENING-FIX 17 Dec: Ray's own test phone is the 'test' line (briefed opening, never the normal dialler),
        # also for a row that held this number before it was set on the Settings page
        ctx.db.execute("UPDATE call_consent SET test=1, line='test' WHERE id=?", (r["id"],))
    return r["id"]


def test_call_now(ctx, transport=None) -> dict:
    """Mini App 'Call my test number' (lead 16 Dec 23:31): ONE call to a row Ray marked 'test' - allowed outside the
    call window and beyond per_day, but still only with voice.enabled, the line set up and budget left; logged as a
    test (voice_calls.test, events voice_call_placed / voice_test_latency)."""
    sync_test_phone(ctx)
    res = run(ctx, test=True, transport=transport)
    ctx.db.log_event("voice_test_call", None, "voice", {"placed": bool(res.get("placed")), "why": res.get("why")})
    return res


def test_calls(ctx, n: int, transport=None, wait_s: float = 240.0, sleep=None) -> list[dict]:
    """--test-calls N: up to N calls (<= 10), one at a time, ONLY to rows Ray marked 'test'."""
    import time
    sleep = sleep or time.sleep
    sync_test_phone(ctx)
    out = []
    for _ in range(max(0, min(int(n), MAX_TEST_CALLS))):
        res = run(ctx, test=True, transport=transport)
        out.append(res)
        if not res.get("placed"):
            break
        waited = 0.0
        while waited < wait_s and busy(ctx, datetime.now(timezone.utc)):
            sleep(5)
            waited += 5
    return out


def machine_report(db) -> list[str]:
    """HUMAN-A 17 Dec (Ofcom): answering machines (by AMD / by their greeting's words), how many of those may have been
    a person (words like a person's after the decision), calls where Sarah never spoke, first word after answering."""
    ms = []
    for r in db.all("SELECT metrics FROM voice_calls WHERE metrics IS NOT NULL"):
        try:
            ms.append(json.loads(r["metrics"]) or {})
        except (TypeError, ValueError):
            continue
    machines = [m for m in ms if m.get("machine_by") or m.get("voicemail_left")]
    seen = [m for m in ms if "sarah_spoke" in m]
    out = []
    if machines or seen:
        maybe = sum(1 for m in machines if m.get("human_after_machine"))
        rate = f"{100 * maybe / len(machines):.0f}%" if machines else "n/a"
        by = {k: sum(1 for m in machines if m.get("machine_by") == k) for k in ("amd", "transcript")}
        left = sum(1 for m in machines if m.get("voicemail_left"))
        out.append(f"  answering machines: {len(machines)} (AMD {by['amd']}, by their words {by['transcript']}; "
                   f"machine, no message left {len(machines) - left}; message left {left}); "
                   f"possibly a person: {maybe} (false hang-up rate {rate}); "
                   f"Sarah never spoke: {sum(1 for m in seen if not m.get('sarah_spoke'))} of {len(seen)}")
    firsts = sorted(m["first_word_ms"] for m in ms if isinstance(m.get("first_word_ms"), (int, float)))
    if firsts:
        out.append(f"  first word after answering: median {firsts[len(firsts) // 2]} ms, worst {firsts[-1]} ms "
                   f"(Ofcom: within ~2 s); over 2 s: {sum(1 for x in firsts if x > 2000)}")
    dead = sum(1 for m in ms if m.get("voice_failed_midcall"))   # VOICE-LOCK: v4 + Flash failed in her one voice
    if dead:
        out.append(f"  voice_failed_midcall: {dead} (Sarah's voice failed on v4 and Flash, call ended - never "
                   "another voice)")
    return out


def report(db) -> str:
    try:
        rows = db.all("SELECT state, COUNT(*) n FROM call_consent GROUP BY state")
    except Exception:                                    # noqa: BLE001
        return "AI calls: nothing yet (no consent list uploaded)"
    lines = ["AI calls (OFF unless limits voice.enabled + wording approved + line set up + budget)",
             "  consent rows: " + (" · ".join(f"{r['state']} {r['n']}" for r in rows) or "none")]
    try:
        for r in db.all("SELECT COALESCE(outcome, state) o, test, COUNT(*) n FROM voice_calls GROUP BY o, test "
                        "ORDER BY n DESC"):
            what = "voicemail (answering machine)" if r["o"] == "voicemail" else r["o"]
            lines.append(f"  calls{' (test)' if r['test'] else ''}: {what} {r['n']}")
        lines += machine_report(db)
        gaps = [(lambda m: m.get("turn_gap_s") or m.get("reply_gap_s"))(json.loads(r["metrics"])) for r in db.all(
            "SELECT metrics FROM voice_calls WHERE metrics IS NOT NULL ORDER BY id DESC LIMIT 20")]
        gaps = [g for g in gaps if g is not None]
        if gaps:
            lines.append(f"  reply gap (last {len(gaps)} calls): average {sum(gaps) / len(gaps):.1f} s, "
                         f"worst {max(gaps):.1f} s")
    except Exception:                                    # noqa: BLE001
        lines.append("  no calls yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.calls",
                                 description="AI calls: report, or test calls to the numbers Ray marked 'test'.")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--test-calls", type=int, default=0, help="call the rows marked 'test' (at most 10 calls)")
    a = ap.parse_args(argv)
    if a.test_calls:
        from ..context import build_context
        ctx = build_context()
        for r in test_calls(ctx, a.test_calls):
            print(r)
        return 0
    from ..audit import RODB
    from ..config import load_settings
    print(report(RODB(load_settings().db_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
