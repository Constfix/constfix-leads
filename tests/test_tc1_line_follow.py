"""TC1 17 Dec: Ray's first test call never rang; Asterisk had accepted it (a channel id) and the app said 'another
call is in progress' for 15 minutes. The agent now follows the line's channel and ends the call with the reason."""
import json

from leadbot.voice import agent, calls, transports
from leadbot.voice import consent


def _call(ctx, ref="1797494281.0", state="dialing"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    num = "+4420794600" + str(10 + (ctx.db.scalar("SELECT COUNT(*) FROM call_consent", (), 0) or 0))
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, consent_source, imported_at) "
                        "VALUES (?, 'Oak Ltd', 'ok', 1, 'test', 'x', datetime('now'))", (num,))
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                         "VALUES (?, ?, 'sip', ?, 1, ?, datetime('now'))", (cid, f"tok{ref}", ref, state))


def _row(ctx, vid):
    return ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (vid,))


def test_gone_before_ringing_is_a_refused_line_and_frees_the_lock(ctx):
    vid = _call(ctx)
    assert calls.busy(ctx, __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    assert agent.follow_lines(ctx, state=lambda ref: "Down") == 0
    assert agent.follow_lines(ctx, state=lambda ref: None) == 0      # one more round for Asterisk's hang-up event
    assert agent.follow_lines(ctx, state=lambda ref: None) == 1
    r = _row(ctx, vid)
    assert (r["state"], r["outcome"]) == ("failed", "failed")
    assert json.loads(r["metrics"])["line_end"] == "refused"
    ev = ctx.db.one("SELECT data FROM events WHERE type='voice_call_failed' ORDER BY id DESC LIMIT 1")
    assert "provider refused" in ev["data"]
    assert not calls.busy(ctx, __import__("datetime").datetime.now(__import__("datetime").timezone.utc))


def test_rang_then_gone_is_no_answer(ctx):
    vid = _call(ctx)
    agent.follow_lines(ctx, state=lambda ref: "Ringing")
    agent.follow_lines(ctx, state=lambda ref: None)
    agent.follow_lines(ctx, state=lambda ref: None)
    r = _row(ctx, vid)
    assert (r["state"], r["outcome"]) == ("no_answer", "no_answer")
    assert json.loads(r["metrics"])["line_seen"] == ["Ringing"]


def test_answered_but_no_audio_is_no_conversation(ctx):
    vid = _call(ctx)
    for st in ("Ringing", "Up", None, None):
        agent.follow_lines(ctx, state=lambda ref, st=st: st)
    r = _row(ctx, vid)
    assert (r["state"], r["outcome"]) == ("done", "no_conversation")
    assert json.loads(r["metrics"])["line_end"] == "no_audio"


def test_asterisk_unreachable_or_call_taken_leaves_it_alone(ctx):
    vid = _call(ctx)
    assert agent.follow_lines(ctx, state=lambda ref: "") == 0           # ARI not reachable
    assert _row(ctx, vid)["state"] == "dialing"
    ctx.db.execute("UPDATE voice_calls SET state='in_call' WHERE id=?", (vid,))
    assert agent.follow_lines(ctx, state=lambda ref: None) == 0         # the agent has the call: not ours to end
    assert _row(ctx, vid)["state"] == "in_call"
    q = _call(ctx, ref="queued")
    assert agent.follow_lines(ctx, state=lambda ref: None) == 0         # not handed to Asterisk yet
    assert _row(ctx, q)["state"] == "dialing"


def test_ari_channel_state_reads_asterisk():
    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    class H:
        def __init__(self, r):
            self.r = r

        def get(self, *a, **k):
            return self.r
    assert transports.ari_channel_state("c1", http=H(R(200, {"state": "Ringing"}))) == "Ringing"
    assert transports.ari_channel_state("c1", http=H(R(404))) is None
    assert transports.ari_channel_state("c1", http=H(R(500))) == ""


def test_diag_can_read_the_line_and_asterisks_log():
    from deploy.updater import core
    for b in ("sipreg", "sipcontacts", "asterisklog"):
        assert b in core.BUILTINS
        argv = core.Cmd("builtin", [b]).argv(["docker", "compose"])
        assert argv[:5] == ["docker", "compose", "exec", "-T", "asterisk"]
    assert "pjsip show registrations" in core.Cmd("builtin", ["sipreg"]).argv(["dc"])
    assert "<phone>" in core.redact("-- Called PJSIP/+447700900123@switchboard")


def test_the_providers_refusal_code_is_the_reason(ctx):
    agent.CAUSES.clear()
    vid = _call(ctx, ref="9.1")
    agent.note_ari_event({"type": "ChannelHangupRequest", "channel": {"id": "9.1"}, "cause": 21})
    agent.note_ari_event({"type": "ChannelDestroyed", "channel": {"id": "9.1"}, "cause": 21,
                          "cause_txt": "Call Rejected", "tech_cause": 403})
    agent.note_ari_event({"type": "StasisStart", "channel": {"id": "9.1"}})          # ignored
    assert agent.follow_lines(ctx, state=lambda ref: None) == 1                       # cause known: no extra round
    r = _row(ctx, vid)
    m = json.loads(r["metrics"])
    assert m["line_cause"] == {"cause": 21, "cause_txt": "Call Rejected", "sip": 403}
    ev = ctx.db.one("SELECT data FROM events WHERE type='voice_call_failed' ORDER BY id DESC LIMIT 1")
    assert "403 Forbidden" in ev["data"] and "caller ID" in ev["data"]


def test_cause_without_sip_code_maps_from_q850():
    assert "403" in agent.cause_why({"cause": 21, "cause_txt": "Call Rejected"})
    assert "does not exist" in agent.cause_why({"cause": 1})
    assert agent.cause_why({"sip": "401"}).startswith("the provider refused the login")
    assert agent.cause_why({}) is None and agent.cause_why({"cause": 99, "cause_txt": "Odd"}).startswith("Asterisk")


def test_603_points_at_allowed_countries():
    assert "allowed countries" in agent.cause_why({"sip": 603})


def test_dialler_round_runs_in_a_worker_thread_with_its_own_connection(ctx):
    import threading
    vid = _call(ctx, ref="queued")
    t = threading.Thread(target=agent.dialler_round, args=(ctx,))
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert ctx.db.kv_get("voice_agent_seen")                                # heartbeat written from the thread
    assert _row(ctx, vid)["state"] in ("dialing", "failed")


def test_asterisk_waits_long_enough_for_the_agents_handshake():
    from pathlib import Path
    conf = (Path(__file__).resolve().parents[1] / "deploy/voice/asterisk/websocket_client.conf").read_text()
    assert "connection_timeout=4000" in conf and "reconnect_attempts=3" in conf
