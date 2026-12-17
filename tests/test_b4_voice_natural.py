"""B4 16 Dec 23:31 (Ray: on his own test calls it should be hard to tell the caller is automated - a QUALITY target;
the always-rules stay exactly as they are): replies streamed sentence by sentence (each checked before it is spoken),
barge-in (the caller talks over Sarah: her speech stops, the rest of the reply is dropped), occasional fillers,
backchannels, per-turn latency logged (numbers only), the voices as limits settings, and test-number mode (Ray's
own number: any time, beyond per_day, but only with voice.enabled and the line). Fakes only: nothing leaves the
machine."""
import json
import random
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest

from leadbot import app_api
from leadbot.limits import Limits, thaw
from leadbot.llm import LLM
from leadbot.voice import agent, calls, consent, naturalness as N, relay, script
from leadbot.voice.session import CallSession

ROOT = Path(__file__).resolve().parents[1]
LIST = ("Number,What they do,Company,Who to call,consent\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes\n")


class _Lim:
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if keys and keys[0] == "voice":
            v = {**(thaw(self.base.get("voice", default={})) or {}), **self.voice}
            for k in keys[1:]:
                if not isinstance(v, dict) or k not in v:
                    return default
                v = v[k]
            return v
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def _call(ctx, test=0, transport="twilio"):
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                         "(?,?,?,?,?,datetime('now'))", (cid, f"tok{test}{transport}", transport, test, "dialing"))


class Stream:
    """A model that writes in pieces; remembers how far it got and whether it was stopped."""

    def __init__(self, pieces, delay=0.0):
        self.pieces, self.delay, self.given, self.closed = list(pieces), delay, 0, False

    def __call__(self, system, user):
        def gen():
            try:
                for p in self.pieces:
                    if self.delay:
                        time.sleep(self.delay)
                    self.given += 1
                    yield p
            finally:
                self.closed = True
        return gen()


# ---------------------------------------------------------------- streaming, each sentence checked first
def test_the_first_sentence_is_spoken_while_the_model_still_writes(ctx):
    st = Stream(["Oh, lov", "ely! Who looks", " after your contractors?"])
    s = CallSession(ctx, _call(ctx), llm=st)
    s.opening()
    gen = s.hear_stream("Yes, that could be of interest.")
    assert next(gen) == ("Oh, lovely!", False) and st.given == 2          # the third piece isn't written yet
    assert list(gen) == [("Who looks after your contractors?", False)]
    assert s.transcript[-1]["text"] == "Oh, lovely! Who looks after your contractors?"


def test_a_sentence_that_breaks_a_rule_is_replaced_and_the_model_stopped(ctx):
    st = Stream(["Great. ", "It's £95 a visit. ", "Anything else? ", "More. "])
    s = CallSession(ctx, _call(ctx), llm=st)
    s.opening()
    assert list(s.hear_stream("What do you charge?")) == [("Great.", False), (script.FALLBACK, False)]
    assert st.closed and st.given < 4                                     # never asked for the rest
    assert s.transcript[-1]["note"] == "replaced (price)"
    st2 = Stream(["Sure! ", "I'm at my desk now. ", "Go on."])
    s2 = CallSession(ctx, _call(ctx, transport="sip"), llm=st2)
    s2.opening()
    assert list(s2.hear_stream("Have you got a pen?")) == [("Sure!", False), (script.AI_TRUTH, False)]


def test_fixed_lines_never_get_a_filler_and_stay_word_for_word(ctx):
    s = CallSession(ctx, _call(ctx), llm=lambda *a: pytest.fail("the truth never comes from the model"))
    s.opening()
    assert list(s.hear_stream("Am I talking to a real person?", filler="Right.")) == [(script.AI_TRUTH, False)]
    s2 = CallSession(ctx, _call(ctx, transport="sip"), llm=Stream(["No problem. [END]"]))
    s2.opening()
    out = list(s2.hear_stream("We're busy, sorry.", filler="Okay."))
    assert out == [("Okay.", False), ("No problem.", False), (script.close(ctx.limits), False)]   # the PECR close


# ---------------------------------------------------------------- barge-in
def test_barge_in_drops_the_rest_and_notes_the_turn(ctx):
    st = Stream(["Oh, lovely! ", "We look after blocks right across London. ", "Who handles contractors?"])
    s = CallSession(ctx, _call(ctx), llm=st)
    s.opening()
    gen = s.hear_stream("Yes, go on.")
    assert next(gen) == ("Oh, lovely!", False)
    gen.close()                                                           # the caller talked over her
    s.interrupted("Oh, lovely")
    assert st.closed and s.transcript[-1]["text"] == "Oh, lovely!" and s.transcript[-1]["note"] == "interrupted"
    assert s.transcript[-1]["heard_upto"] == "Oh, lovely"


def test_an_interrupted_close_is_said_again(ctx):
    s = CallSession(ctx, _call(ctx), llm=Stream(["No worries. [END]"]))
    s.opening()
    s.hear("Not now, thanks, we're busy.")
    s.interrupted("Thanks for your time. You can")
    assert s.transcript[-1]["note"] == "interrupted close"
    assert s.hear("Sorry, what was that?") == (script.close(ctx.limits), False)
    assert s.hear("OK, bye.") == ("", True)                   # BRAIN2: the close said 'Thanks, bye.' already


def _frame(obj) -> bytes:
    data = json.dumps(obj).encode()
    mask = b"\x01\x02\x03\x04"
    return bytes([0x81, 0x80 | len(data)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def _read(f):
    head = f.read(2)
    n = head[1] & 0x7F
    if n == 126:
        n = int.from_bytes(f.read(2), "big")
    return json.loads(f.read(n))


def test_twilio_barge_in_stops_the_reply_and_latency_is_logged_for_a_test_call(ctx):
    cid = _call(ctx, test=1)
    st = Stream(["Oh, lovely! ", "We look after blocks right across London. ", "Who handles contractors? "],
                delay=0.3)
    a, b = socket.socketpair()
    done = threading.Event()
    threading.Thread(target=lambda: (relay.converse(ctx, "tok1twilio", a.makefile("rb"), a.makefile("wb"),
                                                    llm=st, sock=a, tick_s=0.05), done.set()), daemon=True).start()
    f = b.makefile("rb")
    b.sendall(_frame({"type": "prompt", "voicePrompt": "Yes, that could be of interest.", "last": True}))
    assert _read(f) == {"type": "text", "token": "Oh, lovely! ", "last": False}
    b.sendall(_frame({"type": "interrupt", "utteranceUntilInterrupt": "Oh, lovely", "durationUntilInterruptMs": 600}))
    assert _read(f) == {"type": "text", "token": "", "last": True}           # nothing more of that reply
    b.shutdown(socket.SHUT_WR)
    assert done.wait(5)
    assert st.given < 3 and st.closed
    t = json.loads(ctx.db.scalar("SELECT transcript FROM voice_calls WHERE id=?", (cid,)))
    assert t[-1]["who"] == "ai" and "interrupted" in t[-1]["note"] and t[-1]["text"] == "Oh, lovely!"
    m = json.loads(ctx.db.scalar("SELECT metrics FROM voice_calls WHERE id=?", (cid,)))
    assert m["latency_turns"] == 1 and m["reply_ms_median"] >= 250                # heard -> first words (ms)
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='voice_test_latency'"))
    assert ev["call"] == cid and "reply_ms_median" in ev and "Oh" not in json.dumps(ev)   # numbers only
    a.close()
    b.close()


def test_sip_bridge_barge_in_backchannel_and_first_audio_latency(ctx):
    _call(ctx, transport="sip")
    clk = {"t": 0.0}
    st = Stream(["Oh, lovely! ", "We look after blocks right across London. ", "Who handles contractors?"])
    br = agent.TurnBridge(ctx, "tok0sip", amd="HUMAN", llm=st, clock=lambda: clk["t"], rng=random.Random(1),
                          cfg={"fillers": 0})
    br.first_words()
    br.caller_started()
    clk["t"] = 5.0
    assert br.backchannel_due() in N.BACKCHANNELS                          # 5 s of talking: 'Mm.'
    assert br.backchannel_due() is None                                    # not again straight away
    br.caller_stopped()
    clk["t"] = 5.3
    gen = br.heard_stream("So we manage about forty blocks in south London.")
    assert next(gen) == ("Oh, lovely!", False)
    clk["t"] = 5.7
    br.audio_started()                                                     # caller stopped -> first audio: 700 ms
    assert br.backchannel_due() is None                                    # never while Sarah speaks
    br.caller_started()                                                    # barge-in
    assert list(gen) == [] and st.closed
    br.closed()
    m = json.loads(ctx.db.scalar("SELECT metrics FROM voice_calls WHERE token='tok0sip'"))
    assert m["first_audio_ms_median"] == 700 and m["first_audio_ms_over_target"] == 0 and m["backchannels"] == 1


# ---------------------------------------------------------------- fillers, backchannels, settings, voices
def test_fillers_are_occasional_neutral_and_never_twice_running():
    f = N.FillerPolicy(0.25, random.Random(7))
    picks = [f.pick(t) for t in range(1, 401)]
    assert picks[0] is None                                                # never on the first turn
    said = [i for i, p in enumerate(picks) if p]
    assert all(b - a >= 2 for a, b in zip(said, said[1:]))                 # never two turns running
    assert 0.1 < len(said) / len(picks) < 0.3
    assert {p for p in picks if p} <= set(N.FILLERS)
    assert all(not any(w in p.lower() for w in ("lovely", "great", "sorry")) for p in N.FILLERS)   # neutral only
    assert N.FillerPolicy(0, random.Random(1)).pick(5) is None


def test_backchannel_timing():
    clk = {"t": 0.0}
    bc = N.Backchannel(lambda: clk["t"], after_s=4, every_s=6, rng=random.Random(2))
    assert bc.due() is None
    bc.caller_started()
    clk["t"] = 3.9
    assert bc.due() is None
    clk["t"] = 4.0
    assert bc.due() in N.BACKCHANNELS
    clk["t"] = 9.0
    assert bc.due() is None
    clk["t"] = 10.0
    assert bc.due() in N.BACKCHANNELS
    bc.caller_stopped()
    assert bc.due() is None and N.Backchannel(on=False).due() is None


def test_pipeline_settings_barge_in_and_voices_from_limits():
    live = thaw(Limits(ROOT / "config" / "limits.yaml").get("voice"))
    ps = N.pipeline_settings(live)
    assert ps["allow_interruptions"] is True and ps["vad_start_s"] <= 0.2       # Sarah stops within ~300 ms
    assert ps["tts_voice"] == live["tts_voice"] == "en_GB-cori-high" and ps["stt_beam_size"] == 1
    assert N.pipeline_settings({"vad_start_s": 0.5})["vad_start_s"] == 0.2      # never slower than 0.2 s
    assert live["twilio_voice"] == "Amy-Generative" and live["first_audio_target_ms"] == 800
    xml = relay.twiml_relay("wss://x/voice/relay?t=1", "Hello.", "Amazon", "Amy-Generative")
    assert 'ttsProvider="Amazon"' in xml and 'voice="Amy-Generative"' in xml and 'interruptible="true"' in xml
    assert live["record"] is False                                              # no audio stored


def test_split_sentences():
    assert N.split_sentences("Oh, lovely! Who looks") == (["Oh, lovely!"], "Who looks")
    assert N.split_sentences("No full stop yet") == ([], "No full stop yet")
    assert N.split_sentences("It's 4.8 from 43 reviews. Next") == (["It's 4.8 from 43 reviews."], "Next")


def test_latency_summary():
    clk = {"t": 0.0}
    lat = N.Latency(lambda: clk["t"])
    for stop, heard, words, audio in ((0, 0.3, 0.6, 0.75), (10, 10.2, 10.9, 11.1)):
        clk["t"] = stop
        lat.stopped()
        clk["t"] = heard
        lat.heard()
        clk["t"] = words
        lat.first_words()
        clk["t"] = audio
        lat.first_audio()
    sm = lat.summary(800)
    assert sm["latency_turns"] == 2 and sm["first_audio_ms_max"] == 1100 and sm["first_audio_ms_over_target"] == 1
    assert sm["stt_ms_median"] == 300


# ---------------------------------------------------------------- the model's words as a stream
def test_llm_stream_yields_pieces_and_records_spend(ctx):
    sse = ("event: message_start\ndata: {\"type\":\"message_start\",\"message\":{\"usage\":{\"input_tokens\":900}}}\n\n"
           "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"Oh, \"}}\n\n"
           "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"lovely!\"}}\n\n"
           "data: {\"type\":\"message_delta\",\"delta\":{\"stop_reason\":\"end_turn\"},\"usage\":{\"output_tokens\":5}}"
           "\n\n")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
    llm = LLM("anthropic", "k", "claude-haiku-5-5", db=ctx.db, client=httpx.Client(transport=httpx.MockTransport(
        handler)))
    assert list(llm.stream("sys", "user", purpose="voice_call")) == ["Oh, ", "lovely!"]
    assert seen["body"]["stream"] is True
    r = ctx.db.one("SELECT * FROM spend ORDER BY id DESC LIMIT 1")
    assert r["units"] == 905 and r["note"] == "voice_call"


# ---------------------------------------------------------------- test-number mode
class FakeLine:
    name = "sip"

    def __init__(self):
        self.calls = []

    def ready(self):
        return None

    def place(self, number, token):
        self.calls.append(number)
        return "chan-1"


def test_rays_test_number_any_time_but_only_with_the_switch_and_the_line(ctx, monkeypatch):
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    rid = ctx.db.scalar("SELECT id FROM call_consent")
    consent.mark(ctx, rid, "test", True)
    line = FakeLine()
    assert calls.test_call_now(ctx, transport=line)["why"] == "voice calls are OFF (limits voice.enabled)"
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=5, per_day=0, test_only=False)   # a firm row
    ctx.now = lambda: datetime(2027, 1, 9, 21, 0, tzinfo=ZoneInfo("Europe/London"))      # Saturday night
    assert calls.gate(ctx, transport=line)                                 # a normal call: not now
    res = calls.test_call_now(ctx, transport=line)
    assert res["placed"] == 1 and line.calls == ["+442079460000"]
    assert ctx.db.scalar("SELECT test FROM voice_calls") == 1
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='voice_call_placed'"))
    assert ev["test"] is True and ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='voice_test_call'") == 2
    assert "7946" not in " ".join(r["data"] or "" for r in ctx.db.all("SELECT data FROM events"))


def test_the_app_button_places_one_test_call(ctx, monkeypatch):
    monkeypatch.setattr(calls, "test_call_now", lambda c: {"placed": 0, "why": "voice calls are OFF"})
    code, body = app_api.voice_post(ctx, "voice/test_call", {}, "Ray")
    assert code == 200 and body["ok"] is False and "OFF" in body["text"]
    assert "voice/test_call" in app_api.POST_OPS
    assert 'data-app="vtest"' in (ROOT / "leadbot" / "webapp" / "app_page.py").read_text()
