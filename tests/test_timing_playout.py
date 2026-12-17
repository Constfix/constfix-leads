"""PLAYOUT 17 Dec (Ray's call 9: 'sarah keeps talking and dont even listen'): Pipecat's Bot(Started|Stopped)Speaking
mark audio handed to the transport, not heard - Asterisk queues up to ~20 s and plays it at real time. Call 9 counted
1.4 s of Sarah talking for ~50 s of speech. The Playout stage keeps the real clock (bridge.play_end / audible), a
barge-in flushes Asterisk's queue, and the hang-up waits for her last words. Fake data only."""
import asyncio
import dataclasses
import inspect
import json

from leadbot.voice import agent, calls, consent

SETTINGS = "+442079460999"                               # fake test phone (Ofcom drama range), never a real number
RATE = 16000


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def _bridge(ctx, clk, cfg=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, 'test', 0, 'x', datetime('now'))",
                        (SETTINGS[:-1] + str(n),))
    tok = f"tok{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk,
                         cfg={"tts_provider": "piper", **(cfg or {})})
    b.media_started()
    return b


def _secs(s):
    return int(s * RATE) * 2                             # bytes of 16-bit mono PCM


def test_call9_her_audio_is_still_playing_after_pipecat_says_she_stopped(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(1.6)
    b.audio_started()                                    # Pipecat: BotStartedSpeaking
    b.audio_out(_secs(3.2), RATE)                        # the opening, 3.2 s of audio, sent in one go (v4 + flow control)
    clk.at(1.8)
    b.audio_stopped()                                    # Pipecat: BotStoppedSpeaking 0.2 s later
    assert b.play_end == 1.6 + 3.2
    clk.at(4.0)
    assert b.speaking and b.audible()                    # the callee still hears her (the old code: not speaking)
    clk.at(4.8 + b.line_delay_s - 0.01)
    assert b.speaking
    clk.at(4.8 + b.line_delay_s + 0.01)
    assert not b.speaking                                # heard to the end
    assert b.audible()                                   # ... and her echo may still come back
    clk.at(4.8 + b.line_delay_s + b.echo_tail_s + 0.01)
    assert not b.audible()


def test_audio_queues_behind_audio_already_playing_and_restarts_on_a_quiet_line(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(10.0)
    b.audio_out(_secs(2.0), RATE)
    clk.at(10.3)
    b.audio_out(_secs(1.0), RATE)                        # the next sentence plays after the first
    assert b.play_end == 13.0 and b.play_runs == 1
    clk.at(20.0)
    b.audio_out(int(0.8 * 8000) * 2, 8000)               # a quiet line: from now (any rate)
    assert abs(b.play_end - 20.8) < 1e-9 and b.play_runs == 2
    assert abs(b.play_s - 3.8) < 1e-9
    assert b.until_heard(19.0) > 0 and b.until_heard(30.0) == 0.0


def test_nothing_counts_before_media_start(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.media_on = False
    b.audio_out(_secs(2.0), RATE)
    assert b.play_end is None and not b.speaking


def test_the_echo_tail_and_line_delay_are_settings(ctx):
    clk = Clock()
    b = _bridge(ctx, clk, {"echo_tail_s": 0.8, "line_delay_s": 0.3})
    assert (b.echo_tail_s, b.line_delay_s) == (0.8, 0.3)
    assert _bridge(ctx, clk, {"echo_tail_s": 9, "line_delay_s": "x"}).echo_tail_s == 1.5
    clk.at(0.0)
    b.audio_out(_secs(1.0), RATE)
    assert b.heard_end() == 1.3
    assert b.audible(2.0) and not b.audible(2.2) and not b.audible(1.4, tail=0.0)


def test_a_flushed_barge_in_stops_her_at_the_phone_an_unflushed_one_plays_on(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    clk.at(0.0)
    b.audio_out(_secs(8.0), RATE)
    clk.at(2.0)
    b.flushed(sent=False)                                # Pipecat dropped its part only
    assert b.play_end == 8.0 and b.flush_unsent == 1 and b.speaking
    b.flushed(sent=True)                                 # Asterisk dropped its queue too
    assert b.play_end == 2.0 and b.flushes == 1
    clk.at(2.0 + b.line_delay_s + 0.01)
    assert not b.speaking


def test_a_bare_bridge_never_breaks_on_the_new_clock():
    bare = agent.TurnBridge.__new__(agent.TurnBridge)
    assert bare.speaking is False and bare.audible() is False and bare.until_heard() == 0.0
    bare.speaking = True
    assert bare.speaking is True


@dataclasses.dataclass
class FakeCommand:                                       # pipecat-asterisk's AsteriskCommandFrame, as a stand-in
    command: str


def test_flush_media_is_built_from_the_command_frame_whatever_its_field(monkeypatch):
    assert agent.flush_command(FakeCommand).command == "FLUSH_MEDIA"

    class Positional:
        def __init__(self, text_):
            self.text_ = text_
    assert agent.flush_command(Positional).text_ == "FLUSH_MEDIA"

    class Odd:
        def __init__(self, a, b):
            pass
    assert agent.flush_command(Odd) is None              # an unknown signature: no flush, never a crash
    monkeypatch.setattr(agent, "_FLUSH", {})
    monkeypatch.setattr(agent, "FLUSH_CANDIDATES", ("no_such_module:AsteriskCommandFrame",))
    assert agent.flush_command() is None                 # pipecat-asterisk without the frame


def test_a_barge_in_tells_asterisk_to_flush_and_the_clock_follows(ctx, monkeypatch):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.audio_out(_secs(6.0), RATE)
    clk.at(1.0)
    got = []

    class Proc:
        async def broadcast_interruption(self):
            got.append("interrupt")

        async def push_frame(self, frame, *a):
            got.append(frame)
    monkeypatch.setattr(agent, "_FLUSH", {"cls": FakeCommand})
    asyncio.run(agent.interrupt(Proc(), b))
    assert got[0] == "interrupt" and got[1] == FakeCommand("FLUSH_MEDIA")
    assert b.flushes == 1 and b.play_end == 1.0
    monkeypatch.setattr(agent, "_FLUSH", {"cls": None})  # no command frame: what Asterisk holds plays on
    b.audio_out(_secs(6.0), RATE)
    asyncio.run(agent.interrupt(Proc(), b))
    assert b.flush_unsent == 1 and b.play_end == 7.0
    asyncio.run(agent.interrupt(Proc()))                 # the old call (no bridge) still works


def test_the_hang_up_waits_for_her_last_words_to_play(ctx, monkeypatch):
    clk = Clock()
    b = _bridge(ctx, clk)
    b.audio_out(_secs(12.0), RATE)                       # the close, 12 s, sent in 0.3 s
    clk.at(0.3)
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    w = asyncio.run(agent.wait_played(b))
    assert abs(w - (11.7 + b.line_delay_s)) < 1e-6 and slept == [w] and b.end_wait_ms == round(w * 1000)
    b.audio_out(_secs(60.0), RATE)
    assert asyncio.run(agent.wait_played(b)) == agent.END_WAIT_MAX_S    # never longer than the cap
    clk.at(500.0)
    assert asyncio.run(agent.wait_played(b)) == 0.0     # already heard: no wait


def test_the_pipeline_counts_audio_last_and_holds_the_end_frame():
    src = inspect.getsource(agent.build_pipeline)
    assert "Playout(), transport.output()])" in src     # the very last stage before the phone
    po = src[src.index("class Playout"):]
    assert "bridge.audio_out(" in po and "isinstance(frame, EndFrame)" in po and "await wait_played(bridge)" in po
    assert src.count("await interrupt(self, bridge)") >= 3     # every barge-in flushes Asterisk too


def test_call_metrics_show_her_real_talk_time(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    for start in (1.6, 12.0, 30.0):                      # three turns: Pipecat says ~0.1 s each
        clk.at(start)
        b.audio_started()
        b.audio_out(_secs(4.0), RATE)
        clk.at(start + 0.1)
        b.audio_stopped()
    clk.at(40.0)
    b.flushed(sent=False)
    b.end_wait_ms = 2100
    b.closed()
    m = json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"])
    assert m["sarah_talk_s"] == 12.0 and m["bot_frames_talk_s"] == 0.3 and m["sarah_play_s"] == 12.0
    assert m["play_runs"] == 3 and m["flush_unsent"] == 1 and m["end_wait_ms"] == 2100


def test_playout_keeps_at_most_the_lead_queued_at_asterisk(ctx):
    clk = Clock()
    b = _bridge(ctx, clk)
    assert b.pace_wait() == 0.0                          # nothing playing: send at once
    b.audio_out(_secs(4.0), RATE)                        # a 4 s sentence from v4, all at once
    assert abs(b.pace_wait() - (4.0 - agent.PLAY_LEAD_S)) < 1e-9   # the next frame waits until 1 s is left
    clk.at(3.5)
    assert b.pace_wait() == 0.0
    assert _bridge(ctx, clk, {"play_lead_s": 99}).play_lead_s == 20.0   # 20 = pacing off (Asterisk's own ~20 s)
    src = inspect.getsource(agent.build_pipeline)
    po = src[src.index("class Playout"):]
    assert po.index("bridge.pace_wait()") < po.index("await asyncio.sleep(wait)") < po.index("bridge.audio_out(")
