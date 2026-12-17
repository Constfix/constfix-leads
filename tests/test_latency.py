"""LATENCY 17 Dec: Sarah's reply gap (caller stops -> Sarah heard) from ~1.7 s median (call 9) towards <= 1.2 s.
The model's prompt cache is pre-warmed while the phone rings and shared between calls, its connection kept open, the
model started on the speech-to-text's partial words the moment the turn ends (used only when the final words ask the
same), Scribe's words passed on the moment they arrive, and every stage measured per call. Fake data only: no network,
no Pipecat."""
import asyncio
import json
import threading
import time

import pytest

from leadbot import llm as L
from leadbot.voice import agent, calls, consent, hearing, naturalness, script, session as S
from leadbot.voice.session import CallSession

SSE = ["event: message_start",
       'data: {"type":"message_start","message":{"usage":{"input_tokens":40,"cache_read_input_tokens":2900,'
       '"cache_creation_input_tokens":0}}}',
       'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Oh, "}}',
       'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"lovely."}}',
       'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":4}}']


class Resp:
    def __init__(self, status=200, lines=(), body=None):
        self.status_code, self.lines, self.body = status, list(lines), body or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        yield from self.lines

    def read(self):
        return json.dumps(self.body).encode()

    @property
    def text(self):
        return json.dumps(self.body)

    def json(self):
        return self.body


class Client:
    def __init__(self, statuses=(200,), usage=None, lines=SSE, boom=None):
        self.statuses, self.usage, self.lines, self.boom = list(statuses), usage, lines, boom
        self.posts, self.streams = [], []

    def post(self, url, headers=None, json=None):
        if self.boom:
            raise self.boom
        self.posts.append(dict(json))
        st = self.statuses.pop(0) if self.statuses else 200
        return Resp(st, body={"usage": self.usage or {"input_tokens": 12, "cache_creation_input_tokens": 2900,
                                                      "cache_read_input_tokens": 0, "output_tokens": 0}})

    def stream(self, method, url, headers=None, json=None):
        self.streams.append(json)
        return Resp(200, self.lines)


def _llm(ctx=None, **kw):
    return L.LLM("anthropic", "k", "claude-haiku-5-5", db=getattr(ctx, "db", None), client=Client(**kw))


# ---------------------------------------------------------------- 1. the prompt cache, warm before the first words
def test_prewarm_caches_the_prompt_while_it_rings_and_writes_no_answer(ctx):
    m = _llm(ctx)
    got = m.prewarm(["You are Sarah ... shared words. ", "Why you called: the firm, Oak Ltd."], purpose="voice_prewarm")
    body = m.client.posts[0]
    assert body["max_tokens"] == 0 and "stream" not in body                       # Anthropic: max_tokens 0 = no answer
    assert body["thinking"] == {"type": "disabled"}                              # the same setting as the calls
    assert [b["cache_control"] for b in body["system"]] == [{"type": "ephemeral"}] * 2
    assert body["system"][1]["text"].startswith("Why you called")
    assert got["cache_write"] == 2900 and got["cache_read"] == 0 and got["ms"] >= 0
    r = ctx.db.one("SELECT * FROM spend ORDER BY id DESC LIMIT 1")
    assert r["note"] == "voice_prewarm" and r["units"] == 12 + round(1.25 * 2900)


def test_prewarm_asks_for_one_token_if_zero_is_refused_and_never_raises(ctx):
    m = _llm(ctx, statuses=(400, 200))
    assert m.prewarm("system words") is not None
    assert [p["max_tokens"] for p in m.client.posts] == [0, 1] and m.prewarm_zero_ok is False
    m.prewarm("system words")
    assert m.client.posts[-1]["max_tokens"] == 1                                 # remembered
    down = _llm(ctx, boom=ConnectionError("offline"))
    assert down.prewarm("system words") is None                                  # never stops a call
    assert L.LLM("openai", "k", "gpt", client=Client()).prewarm("x") is None    # Anthropic only


def test_stream_records_time_to_first_words_cache_reads_and_idle_time():
    m = _llm()
    st = {}
    assert list(m.stream("sys", "user", cache_system=True, stats=st)) == ["Oh, ", "lovely."]
    assert st["cache_read"] == 2900 and st["cache_write"] == 0
    assert isinstance(st["ttft_ms"], int) and st["idle_s"] is None               # first request of this client
    st2 = {}
    list(m.stream("sys", "user", cache_system=True, stats=st2))
    assert st2["idle_s"] is not None and st2["idle_s"] >= 0
    assert m.client.streams[0]["system"] == [{"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]


def test_the_shared_prompt_and_the_calls_own_tail_are_two_cached_blocks():
    m = _llm()
    vm = S.VoiceModel(m)
    a = script.system_prompt("Oak Block Management Ltd", "the property manager", True)
    b = script.system_prompt("Birch Lettings Ltd", None, True)
    for system in (a, b):
        list(vm(system, "The call so far: ..."))
    blocks = [s["system"] for s in m.client.streams]
    assert all(len(x) == 2 and all(y["cache_control"] == {"type": "ephemeral"} for y in x) for x in blocks)
    assert blocks[0][0]["text"] == blocks[1][0]["text"]                          # one cache entry for every call
    assert len(blocks[0][0]["text"].split()) > 1500                              # the bulk of the ~2,200 words
    assert "Oak Block Management" in blocks[0][1]["text"] and "Birch" in blocks[1][1]["text"]
    assert "".join(x["text"] for x in blocks[0]) == a                            # nothing lost or changed
    off = S.VoiceModel(_llm(), split=False)
    list(off(a, "u"))
    assert len(off.llm.client.streams[0]["system"]) == 1
    assert [x.get("ttft_ms") is not None for x in vm.stats] == [True, True]


def test_the_model_connection_stays_open_between_turns(ctx, monkeypatch):
    import httpx
    made = {}

    class Lim:
        def __init__(self, **kw):
            made["limits"] = kw

    class C:
        def __init__(self, **kw):
            made["client"] = kw
    monkeypatch.setattr(httpx, "Limits", Lim)
    monkeypatch.setattr(httpx, "Client", C)
    monkeypatch.setattr(S, "_LLMS", {})
    vm = S.make_llm(ctx)
    assert isinstance(vm, S.VoiceModel) and vm.split is True
    assert made["limits"]["keepalive_expiry"] == 60.0                            # httpx's default: 5 s
    assert S.make_llm(ctx).llm is vm.llm                                         # one client per process


# ---------------------------------------------------------------- 2. the model starts on the partial words
def _session(ctx, replies, seen, clock=time.monotonic, gate=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460999', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tok{time.time_ns()}"))
    replies = list(replies)

    def llm(system, user):
        seen.append(user)
        r = replies.pop(0) if replies else "Sorry, what was that?"
        if isinstance(r, Exception):
            raise r

        def pieces():
            try:
                if gate is not None:
                    gate.wait(2)
                for w in r.split(" "):
                    yield w + " "
            finally:
                closed.append(r)
        return pieces()
    closed = []
    s = CallSession(ctx, call_id, llm=llm, clock=clock)
    s.closed_streams = closed
    s.opening()
    return s


def test_an_answer_started_on_the_partial_words_is_used_when_the_final_words_match(ctx):
    seen = []
    s = _session(ctx, ["Lovely. Who looks after your contractors at the moment?"], seen)
    assert s.ahead("yes go on")                                                  # partial: no punctuation, lower case
    said, end = s.hear("Yes, go on.")
    assert said.endswith("Who looks after your contractors at the moment?") and not end
    assert len(seen) == 1                                                        # one request: the one started ahead
    assert s.ahead_counts == {"started": 1, "used": 1, "missed": 0}
    assert [t["text"] for t in s.transcript if t["who"] == "them"] == ["Yes, go on."]   # the final words are kept


def test_different_final_words_drop_the_early_answer_and_ask_again(ctx):
    seen = []
    s = _session(ctx, ["Sure, what sort of thing?", "Ah, a couple of firms. Who looks after that?"], seen)
    s.ahead("we use a couple")
    said, _ = s.hear("We use a couple of firms at the moment.")
    assert "Who looks after that?" in said and len(seen) == 2
    assert "Caller: We use a couple of firms at the moment." in seen[1]
    assert s.ahead_counts["used"] == 0 and s.ahead_counts["missed"] == 1


def test_an_in_code_answer_drops_the_early_answer(ctx):
    seen = []
    s = _session(ctx, ["Never said."], seen)
    s.ahead("are you a robot")
    said, _ = s.hear("Are you a robot?")
    assert said == script.disclosure_for("Are you a robot?") and s.ahead_counts["missed"] == 1


def test_a_model_error_before_any_words_asks_again_instead_of_ending_the_call(ctx):
    seen = []
    s = _session(ctx, [L.LLMError("anthropic 529"), "Lovely. Who looks after your contractors?"], seen)
    s.ahead("yes go on")
    said, end = s.hear("Yes, go on.")
    assert said.endswith("Who looks after your contractors?") and not end and s.outcome is None


def test_an_old_early_answer_is_never_used(ctx):
    now = [100.0]
    seen = []
    s = _session(ctx, ["Old answer.", "Fresh answer, who looks after your contractors?"], seen, clock=lambda: now[0])
    s.ahead("yes go on")
    now[0] += S.AHEAD_MAX_AGE_S + 1
    said, _ = s.hear("Yes, go on.")
    assert "Fresh answer" in said and len(seen) == 2


def test_a_dropped_early_answer_stops_the_model(ctx):
    gate = threading.Event()
    seen = []
    s = _session(ctx, ["One two three four.", "Fine."], seen, gate=gate)
    s.ahead("hello there")
    a = s._ahead
    s.cancel_ahead()
    gate.set()
    a.thread.join(2)
    assert not a.thread.is_alive() and "One two three four." in s.closed_streams   # closed: spend recorded


# ---------------------------------------------------------------- 3. the bridge: when the model starts
def _bridge(ctx, replies, cfg=None, test=1):
    calls.ensure(ctx.db)
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Jo,yes\n"))
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    tok = f"tb{time.time_ns()}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at, test) VALUES "
                  "(?,?,?,?,datetime('now'),?)", (cid, tok, "sip", "dialing", test))
    seen = []
    replies = list(replies)

    def llm(system, user):
        seen.append(user)
        return replies.pop(0) if replies else "Okay."
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=llm, cfg=cfg)
    b.fillers.rate = 0.0
    return b, seen


def test_the_bridge_starts_the_model_on_the_partial_words_when_the_turn_ends(ctx):
    b, seen = _bridge(ctx, ["Lovely. Who looks after your contractors?"])
    b.mark_opened()
    b.first_words()
    b.vad_started()
    b.partial_words("Yes, go")
    b.partial_words("yes go on")
    b.vad_stopped()
    assert b.start_ahead() and b.turn.get("ahead_at") is not None and b.partial is None
    said, _ = b.heard("Yes, go on.")
    assert said.endswith("Who looks after your contractors?") and len(seen) == 1
    assert b.session.model_metrics()["ahead_used"] == 1


def test_no_early_start_over_sarah_before_the_opening_or_when_switched_off(ctx):
    b, _ = _bridge(ctx, [])
    b.vad_started()
    b.partial_words("hello")
    b.vad_stopped()
    assert not b.start_ahead()                                                   # before the opening: it answers
    b.mark_opened()
    b.vad_started()
    b.partial_words("yes")
    b.vad_stopped()
    b.turn["over_sarah"] = True                                                  # began over her: screened first
    assert not b.start_ahead()
    b.vad_started()
    b.vad_stopped()
    assert not b.start_ahead()                                                   # no partial words (whisper)
    off, _ = _bridge(ctx, [], cfg={"model_ahead": False})
    off.mark_opened()
    off.vad_started()
    off.partial_words("yes go on")
    off.vad_stopped()
    assert not off.start_ahead() and off.session._ahead is None


# ---------------------------------------------------------------- 4. Scribe's words, at once
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_scribes_words_go_on_the_moment_they_arrive_and_the_commit_time_is_kept():
    c = Clock()
    col = hearing.TurnCollector(clock=c, settle_s=hearing.SETTLE_S["scribe"], provider="scribe", at_once=True)
    col.started()
    col.audio(b"\x01\x00" * 16000)
    col.stopped()
    c.t = 0.12
    assert col.due() is None
    col.final("We do, yes.")
    assert col.due() == "flush" and col.take() == "We do, yes."                 # no settle wait
    assert col.metrics()["stt_commit_ms_median"] == 120
    old = hearing.TurnCollector(clock=c, settle_s=hearing.SETTLE_S["scribe"], provider="scribe")
    old.started()
    old.stopped()
    old.final("Yes.")
    assert old.due() is None                                                     # off: the 50 ms settle as before


def test_the_scribe_service_passes_the_words_on_without_waiting_for_its_poll(monkeypatch):
    from test_deepgram_stt import PCM_1S, XI, fake_pipecat
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe")
    assert svc.leadbot_hearing.at_once

    async def go():
        await svc.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await svc.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        await svc.push_frame(F.TranscriptionFrame("Yes, go on.", "u", "t"))
        said = [f.text for f in svc.out if isinstance(f, F.TranscriptionFrame)]  # no sleep: already on its way
        await svc.cleanup()
        return said
    assert asyncio.run(go()) == ["Yes, go on."]
    off = hearing.make_stt(naturalness.settings({"stt_flush_at_once": False}), XI, lambda pcm: "", provider="scribe")
    assert not off.leadbot_hearing.at_once


# ---------------------------------------------------------------- 5. settings, the dialler, the numbers
def test_the_reaction_wait_is_a_setting():
    assert agent.reaction_join_s(None) == naturalness.REACTION_JOIN_S == 0.3
    assert agent.reaction_join_s(naturalness.settings({"reaction_join_s": 0.1})) == 0.1
    assert agent.reaction_join_s({"reaction_join_s": 5}) == 0.5


class Warm:
    def __init__(self):
        self.warmed, self.asked = [], []

    def __call__(self, system, user):
        self.asked.append(user)
        return "Hi, it's Sarah from ConstFix, have you got two minutes?"

    def prewarm(self, system):
        self.warmed.append(system)
        return {"cache_write": 2900, "cache_read": 0, "input": 10, "ms": 300}


def test_the_dialler_prewarms_the_model_while_a_classic_opening_rings(ctx):
    b, _ = _bridge(ctx, [], test=0)                                              # a real call: the classic opening
    w = Warm()
    ran = []
    assert agent.prepare_opening(ctx, b.session.call_id, llm=w, spawn=lambda fn: ran.append(fn) or fn()) is None
    assert ran and len(w.warmed) == 1 and not w.asked                            # no words written
    assert "Oak Ltd" in w.warmed[0]
    assert CallSession(ctx, b.session.call_id).model_metrics()["llm_prewarm"]["cache_write"] == 2900


def test_a_natural_opening_needs_no_prewarm_its_own_request_writes_the_cache(ctx):
    b, _ = _bridge(ctx, [], test=1)                                              # Ray's test calls: natural opening
    assert b.session.opening_style() == "natural"
    w = Warm()
    agent.prepare_opening(ctx, b.session.call_id, llm=w, spawn=lambda fn: fn())
    assert w.asked and not w.warmed


def test_no_prewarm_when_switched_off(ctx):
    b, _ = _bridge(ctx, [])
    from test_b4_voice import _Lim
    ctx.limits = _Lim(ctx.limits, llm_prewarm=False)
    w = Warm()
    agent.prepare_opening(ctx, b.session.call_id, llm=w, spawn=lambda fn: fn())
    assert not w.warmed


def test_the_call_metrics_hold_each_stage(ctx):
    b, _ = _bridge(ctx, [])
    b.eot_ms = [180, 240, 600]
    b.turn_log = [{"end": 0.0, "vad_at": 0.25, "heard": True, "ahead_at": 0.25, "heard_at": 0.45, "chunk_at": 0.9,
                   "answer_at": 0.98, "first_at": 1.13},
                  {"end": 0.0, "vad_at": 0.3, "heard": True, "heard_at": 0.6, "chunk_at": 1.3, "answer_at": 1.4}]
    out = b.turn_summary()
    assert b.turn_metrics()["eot_ms_median"] == 240
    assert out["ahead_lead_ms_median"] == 200 and out["answer_ms_p90"] == 1400
    assert out["answer_ms_median"] in (980, 1400)


# ---------------------------------------------------------------- 6. the live measurement (diag channel)
def test_the_latency_report_times_every_case_with_numbers_only(ctx):
    from leadbot.voice import latency
    made = []

    def make(keep):
        m = _llm(ctx)
        made.append(keep)
        return m
    out = latency.report(ctx, n=2, make=make)
    for kind in ("A cold", "B warm", "C cached", "D shared", "E prewarm", "F playbook"):   # SARAH-TEACH: + F
        assert kind in out
    assert "TTFT [" in out and "prewarm ms [" in out and "Latency Test Ltd" not in out
    assert made.count(5.0) == 2                                                  # a fresh connection each cold round
    assert latency.report(ctx, n=2).startswith("voice.latency: ran")             # one run per 10 min


def test_the_diag_channel_allows_the_latency_report_with_its_flags_only():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "updater"))
    import core
    assert core.parse_request("leadbot voice.latency --report --n 3\n")
    for bad in ("leadbot voice.latency --report --n 50\n", "leadbot voice.latency --report --dial\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


# ---------------------------------------------------------------- 7. a short answer is a whole turn
@pytest.mark.parametrize("said, short", [
    ("Yes.", True), ("Not really.", True), ("Yeah, go on.", True), ("No, not at the moment.", True), ("No.", True),
    ("Yes please.", True), ("Okay, thanks.", True),
    ("Yes, but", False), ("Well", False), ("So the", False), ("I look after the", False),
    ("We use a couple of firms,", False), ("Yes, we use", False), ("", False), (None, False)])
def test_short_answers(said, short):
    assert naturalness.short_answer(said) is short


def test_a_short_answer_ends_the_turn_without_waiting_for_the_silence_cap():
    from test_smartturn import Clock as SClock, FakeAnalyzer
    for words, want in (("Yes.", True), ("I look after the", False)):
        c = SClock()
        a = FakeAnalyzer(["INCOMPLETE"])
        g = agent.TurnGate(a, 0.25, 1.5, clock=c, quick=lambda w=words: w, quick_s=0.6)
        g.on_started(0.2)
        assert asyncio.run(g.on_stopped()) is False                              # Smart Turn: 'not finished'
        c.t += 0.2
        assert g.on_audio(b"\x00" * 640) is False                                # 0.45 s of silence: not yet
        c.t += 0.2
        assert g.on_audio(b"\x00" * 640) is want                                 # 0.65 s: 'Yes.' is a whole turn
        assert g.quick_ends == (1 if want else 0)
    off = agent.TurnGate(FakeAnalyzer(["INCOMPLETE"]), 0.25, 1.5, clock=(c := SClock()), quick=lambda: "Yes.",
                         quick_s=0.0)
    off.on_started(0.2)
    asyncio.run(off.on_stopped())
    c.t += 0.5
    assert off.on_audio(b"\x00" * 640) is False                                  # 0: the cap only, as before


def test_the_short_answer_wait_is_a_setting():
    assert naturalness.turn_settings({})["short_answer_s"] == 0.6
    assert naturalness.turn_settings({"short_answer_s": 0})["short_answer_s"] == 0.0
    assert naturalness.turn_settings({"short_answer_s": 9})["short_answer_s"] == 1.5                # never past the cap
    assert naturalness.turn_settings({"short_answer_s": 0.1})["short_answer_s"] == 0.35             # after the pause


def test_robot_test_calls_use_the_same_voice_model_as_a_real_call(ctx, monkeypatch):
    from leadbot.voice import loopback
    monkeypatch.setattr(S, "_LLMS", {})
    cfg = loopback.cfg                                   # SARAH-TIMING: with no robot-only model (sarah_model unset)
    monkeypatch.setattr(loopback, "cfg", lambda c: {**cfg(c), "sarah_model": ""})
    vm = loopback.sarah_llm(ctx)
    assert isinstance(vm, S.VoiceModel) and vm.purpose == "voice_robot_sarah" and vm.split
    assert vm.llm is S.make_llm(ctx).llm                                          # the same kept-open client


def test_without_words_a_short_reply_to_her_question_ends_the_turn_early_but_not_a_long_one():
    from test_smartturn import Clock as SClock, FakeAnalyzer

    def run(voice_s, asked, words=None):
        c = SClock()
        g = agent.TurnGate(FakeAnalyzer(["INCOMPLETE"]), 0.25, 1.5, clock=c, quick=lambda: words, quick_s=0.6)
        g.asked, g.nowords_s, g.short_voice_s = (lambda: asked), 0.9, 0.8
        g.on_started(0.2)
        for _ in range(int(round((voice_s - 0.2) / 0.02))):                     # the caller's voice, 20 ms frames
            g.on_audio(b"\x01\x00" * 320)
        asyncio.run(g.on_stopped())
        c.t += 0.6
        early = g.on_audio(b"\x00" * 640)                                        # 0.85 s of silence: not yet
        c.t += 0.1
        return early, g.on_audio(b"\x00" * 640)                                  # 0.95 s
    assert run(0.5, asked=True) == (False, True)                                 # 'Yes.' after 'two minutes?'
    assert run(1.6, asked=True) == (False, False)                                # a longer start: Smart Turn's cap
    assert run(0.5, asked=False) == (False, False)                               # she asked nothing
    assert run(0.5, asked=True, words="I look after the") == (False, False)      # words say it is unfinished


def test_her_question_is_read_from_the_transcript(ctx):
    b, _ = _bridge(ctx, [])
    assert not b.asked_question()
    b.mark_opened()
    b.first_words()                                                              # '... have you got two minutes?'
    assert b.asked_question()


def test_whisper_gets_the_turns_voice_not_the_held_silence():
    import numpy as np
    rate = 16000
    voice = (np.sin(np.arange(int(0.5 * rate)) / 5.0) * 8000).astype(np.int16)
    pcm = np.concatenate([np.zeros(int(0.4 * rate), np.int16), voice, np.zeros(int(2.4 * rate), np.int16)])
    out = agent.trim_turn_audio(pcm.astype(np.float32) / 32768.0)
    assert 0.95 <= len(out) / rate <= 1.05                                       # 0.2 + 0.5 + 0.3 s (was 3.3 s)
    raw = agent.trim_turn_audio(pcm.tobytes())
    assert isinstance(raw, bytes) and len(raw) == len(out) * 2
    assert raw == pcm.tobytes()[int(0.2 * rate) * 2: int(0.2 * rate) * 2 + len(raw)]   # samples kept as they were
    quiet = np.zeros(rate, np.float32)
    assert agent.trim_turn_audio(quiet) is quiet                                 # nothing voiced: unchanged


def test_robot_call_reports_show_every_reply_stage_uncut():
    from leadbot.voice import loopback, loopback_score
    n = {"call_s": 60, "gaps_s": [0.8], "sarah_reply_gaps_s": [0.7], "sarah_stt_provider": "scribe",
         "sarah_tts_model": "eleven_flash_v2_5", "own_sarah_talk_s": 30.0, "sarah_turn_detector": "smart",
         "sarah_stt_ms_median": 150, "sarah_stt_commit_ms_median": 140, "sarah_eot_ms_median": 310,
         "sarah_llm_first_ms_median": 700, "sarah_llm_ttft_ms_median": 590, "sarah_tts_first_ms_median": 90,
         "sarah_answer_ms_median": 1250, "sarah_answer_ms_p90": 1700, "sarah_ahead_used": 3, "sarah_ahead_missed": 1,
         "sarah_llm_cache_hits": 4, "sarah_llm_requests": 5, "sarah_first_word_ms": 2000}
    row = {"id": 1, "mode": "local", "persona": "hello_first", "tts": "flash", "created_at": "x", "state": "done",
           "why": None, "scores": json.dumps({"n": n, "fails": [], "warns": []}), "line": None, "sarah_call_id": None}
    lines = loopback._fmt_call(None, row)
    st = next(x for x in lines if x.startswith("  reply stages: "))
    got = json.loads(st.split(": ", 1)[1])
    assert got["answer_ms_p90"] == 1700 and got["ahead_used"] == 3 and got["llm_cache_hits"] == 4
    s = loopback_score.summary([{"n": n, "fails": []}, {"n": {**n, "sarah_answer_ms_median": 1050}, "fails": []}])
    assert s["answer_ms_median_of_calls"] == 1150 and s["ahead_used_missed"] == [6, 2]


@pytest.mark.parametrize("partial, final", [
    ("what sort of work do you do", "what sort of work do you do?"), ("Do you do gas", "Do you do gas?"),
    ("yeah go on", "yeah go on."), ("We use a couple of firms.", "We use a couple of firms."),
    ("Is that right?", "Is that right?"), ("", "")])
def test_partial_words_get_their_likely_ending(partial, final):
    assert S.guess_final(partial) == final


def test_a_question_without_its_question_mark_still_matches_the_final_words(ctx):
    seen = []
    s = _session(ctx, ["We do all the day-to-day repairs, leaks, doors. Who looks after that for you?"], seen)
    s.ahead("what sort of work do you do")                                       # Scribe's partial: no '?'
    said, _ = s.hear("What sort of work do you do?")
    assert len(seen) == 1 and s.ahead_counts["used"] == 1                         # the early answer was the right one


def test_every_missed_early_answer_says_why(ctx):
    now = [100.0]
    seen = []
    s = _session(ctx, ["A.", "B, who looks after it?", "C.", "D, who?", "E.", "F, who?", "G.", "H?"], seen,
                 clock=lambda: now[0])
    s.ahead("we use a couple")
    s.hear("We use a couple of firms.")                                           # the partial was the start: lag
    s.ahead("blue sky")
    s.hear("Green fields.")                                                       # other words
    s.ahead("are you a robot")
    s.hear("Are you a robot?")                                                    # an in-code answer
    s.ahead("fine thanks")
    now[0] += S.AHEAD_MAX_AGE_S + 1
    s.hear("Fine, thanks.")                                                       # too old
    s.ahead("hello")
    s.cancel_ahead("new_turn")
    m = s.model_metrics()
    assert m["ahead_miss"] == {"words_lag": 1, "words": 1, "fixed": 1, "stale": 1, "new_turn": 1}
    assert m["ahead_missed"] == 5 and m["ahead_used"] == 0


# ---------------------------------------------------------------- LATENCY3: her first reply, written during the opening
@pytest.mark.parametrize("said, kind", [
    ("Yes.", "yes"), ("Yeah, go on.", "yes"), ("Yes, go ahead.", "yes"), ("Sure, two minutes is fine.", "yes"),
    ("What's it about?", "about"), ("Yeah, go on, what's it about?", "about"), ("Hello, what is this regarding?", "about"),
    ("Okay.", None), ("Hello?", None), ("Yes, but I'm busy.", None), ("Who is this?", None), ("No.", None),
    ("Yes, I look after the contractors here.", None), ("Not really.", None), ("Is this a sales call?", None),
    ("", None)])
def test_only_plain_answers_get_the_reply_written_in_advance(said, kind):
    assert S.first_turn_kind(said) == kind


class _Counting:
    """A model stand-in: counts requests and what each was asked; answers per the sample words in the request."""

    first_turn_ok = True

    def __init__(self):
        self.asked = []

    def __call__(self, system, user):
        self.asked.append(user)
        if "Caller: Yeah, go on, what's it about?" in user:
            return iter(["We do repairs and maintenance across London. ", "Who looks after that for you?"])
        if "Caller: Yes, go on." in user:
            return iter(["Brilliant, thanks. ", "Who looks after your contractors at the moment?"])
        return iter(["Sorry, what was that?"])


def _first_session(ctx, model):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    num = f"+4420794{time.time_ns() % 100000:05d}"
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', datetime('now'))", (num,))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tf{time.time_ns()}"))
    return CallSession(ctx, call_id, llm=model)


def _wait_prepared(s):
    for a, *_ in list(s._first.values()):
        a.thread.join(2)


def test_her_reply_to_a_plain_yes_is_written_while_the_opening_plays_and_used_at_once(ctx):
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    assert set(s._first) == {"yes", "about"} and len(m.asked) == 2              # both written during the opening
    _wait_prepared(s)
    said, end = s.hear("Yeah.")
    assert said.endswith("Who looks after your contractors at the moment?") and not end
    assert len(m.asked) == 2                                                     # no new request: it was ready
    assert s.first_turn == {"prepared": 2, "used": "yes"}
    assert [t["text"] for t in s.transcript if t["who"] == "them"] == ["Yeah."]  # the caller's own words are kept
    assert s.model_metrics()["first_turn"]["used"] == "yes"


def test_whats_it_about_gets_its_own_reply(ctx):
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    _wait_prepared(s)
    said, _ = s.hear("Yeah, go on. What's it about?")                           # (alone, it is answered in code)
    assert "Who looks after that for you?" in said and len(m.asked) == 2 and s.first_turn["used"] == "about"


def test_anything_else_drops_the_written_replies_and_asks_the_model(ctx):
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    _wait_prepared(s)
    said, _ = s.hear("We already have contractors, thanks.")
    assert len(m.asked) == 3 and "Caller: We already have contractors, thanks." in m.asked[-1]
    assert s.first_turn["missed"] == "words" and not s._first
    s2 = _first_session(ctx, _Counting())
    s2.opening()
    s2.hear("Are you a robot?")                                                  # answered in code
    assert s2.first_turn["missed"] == "fixed" and not s2._first


def test_a_bare_okay_is_not_a_yes_so_the_written_reply_is_not_used(ctx):
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    _wait_prepared(s)
    s.hear("Okay.")                                                              # BRAIN: not a yes - no pitch
    assert len(m.asked) == 3 and s.first_turn.get("used") is None


def test_after_the_opening_is_said_again_the_replies_are_written_again(ctx):
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    _wait_prepared(s)
    said, _ = s.hear("Hello?")                                                   # didn't hear it: the opening again
    assert said == script.REOPEN_SHORT and len(m.asked) == 4 and set(s._first) == {"yes", "about"}   # BRAIN6: short
    _wait_prepared(s)
    said, _ = s.hear("Yes, go on.")
    assert said.endswith("at the moment?") and len(m.asked) == 4 and s.first_turn["used"] == "yes"


def test_switched_off_nothing_is_written_in_advance(ctx, monkeypatch):
    from leadbot.voice import calls as C
    base = C.cfg
    monkeypatch.setattr(C, "cfg", lambda c: {**base(c), "first_turn_ahead": []})
    m = _Counting()
    s = _first_session(ctx, m)
    s.opening()
    assert not s._first and not m.asked


def test_the_reaction_wait_is_measured_per_turn():
    got = []

    async def go(gap_s):
        q = asyncio.Queue()
        said = []

        async def say(t):
            said.append(t)

        async def finish():
            pass

        async def feed():
            await q.put(("Brilliant, thanks.", False))
            await asyncio.sleep(gap_s)
            await q.put(("Who looks after your contractors?", False))
            await q.put(None)
        await asyncio.gather(feed(), agent.speak_turn(q, say, finish, join_s=0.1,
                                                      on_join=lambda ms, ok: got.append((ms, ok))))
        return said
    assert asyncio.run(go(0.02)) == ["Brilliant, thanks. Who looks after your contractors?"]   # joined in time
    assert asyncio.run(go(0.3))[0] == "Brilliant, thanks."                                     # said alone
    assert [ok for _, ok in got] == [True, False] and got[1][0] >= 90


def test_a_model_that_cannot_be_reached_never_stops_the_opening(ctx, monkeypatch):
    def broken(c):
        raise RuntimeError("no key")
    monkeypatch.setattr(S, "make_llm", broken)
    s = _first_session(ctx, None)
    assert s.opening() and s.first_turn == {"failed": "RuntimeError"}
