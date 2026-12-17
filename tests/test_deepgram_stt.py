"""DEEPGRAM-STT 17 Dec: hosted hearing for the AI calls - ElevenLabs Scribe v2 Realtime first (the ElevenLabs key Sarah's
voice already uses), Deepgram Nova-3 only with its own key, whisper otherwise and on any failure. Stand-ins only (no
network, no Pipecat)."""
import asyncio
import json
import sys
import types

import pytest

from leadbot.voice import agent, hearing, naturalness

KEY = "dg_FAKE_0123456789abcdef"
XI = "sk_FAKE_elevenlabs_9876543210"


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(hearing, "_STATE", {})
    monkeypatch.setattr(agent, "_STT_ACTIVE", {})
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)


def ok(provider, why="ok"):
    hearing._STATE[provider] = {"ok": True, "why": why}


def failed(provider, why="InvalidStatus HTTP 401"):
    hearing._STATE[provider] = {"ok": False, "why": why, "at": 0}


class FakeDB:
    def __init__(self, spent_usd=0.0):
        self.spent, self.rows, self.sql = spent_usd, [], []

    def scalar(self, sql, args=(), default=None):
        self.sql.append(sql)
        return self.spent

    def execute(self, sql, args=()):
        self.rows.append(args)


class Ctx:
    def __init__(self, spent_usd=0.0):
        self.db = FakeDB(spent_usd)


# ---------------------------------------------------------------- the choice: scribe -> deepgram -> whisper
def test_without_any_key_calls_keep_whisper():
    assert hearing.choice({}, env={}) == {"provider": "whisper", "why": "no speech-to-text key saved"}


def test_auto_picks_scribe_on_the_elevenlabs_key_once_its_check_connected():
    env = {"ELEVENLABS_API_KEY": XI}
    ch = hearing.choice({}, env=env)
    assert ch["provider"] == "whisper" and "scribe check not finished" in ch["why"]      # never waits on the check
    ok("scribe", "session_started")
    assert hearing.choice({}, env=env) == {"provider": "scribe", "why": "key saved, check passed"}


def test_scribe_comes_before_deepgram_and_deepgram_only_with_its_own_key():
    env = {"ELEVENLABS_API_KEY": XI, "DEEPGRAM_API_KEY": KEY}
    ok("scribe")
    ok("deepgram")
    assert hearing.choice({}, env=env)["provider"] == "scribe"
    failed("scribe", "auth_error")
    assert hearing.choice({}, env=env)["provider"] == "deepgram"                         # Scribe refused: Deepgram
    ch = hearing.choice({}, env={"ELEVENLABS_API_KEY": XI})                              # dormant without its key
    assert ch["provider"] == "whisper" and "auth_error" in ch["why"] and XI not in ch["why"]
    hearing._STATE.pop("scribe")
    assert hearing.choice({}, env={"DEEPGRAM_API_KEY": KEY})["provider"] == "deepgram"   # no ElevenLabs key at all


def test_limits_pin_a_provider_or_whisper_and_a_failed_pinned_check_means_whisper():
    env = {"ELEVENLABS_API_KEY": XI, "DEEPGRAM_API_KEY": KEY}
    ok("scribe")
    assert hearing.choice({"stt_provider": "whisper"}, env=env)["provider"] == "whisper"
    assert hearing.choice({"stt_provider": "deepgram"}, env=env) == {"provider": "deepgram",
                                                                    "why": "key saved (check pending)"}
    failed("deepgram")
    ch = hearing.choice({"stt_provider": "deepgram"}, env=env)
    assert ch["provider"] == "whisper" and "HTTP 401" in ch["why"] and KEY not in ch["why"]
    assert hearing.choice({"stt_provider": "deepgram"}, env={"ELEVENLABS_API_KEY": XI})["why"] == "no deepgram key"
    assert hearing.choice({"stt_provider": "nonsense"}, env=env)["provider"] == "whisper"


def test_one_monthly_cap_for_hosted_hearing_sends_calls_back_to_whisper():
    env = {"ELEVENLABS_API_KEY": XI}
    ok("scribe")
    ctx = Ctx(spent_usd=5.0)                                                            # ~£4 of £10
    assert hearing.choice({}, ctx=ctx, env=env)["provider"] == "scribe"
    assert "'scribe','deepgram'" in ctx.db.sql[0]                                       # both count against it
    ch = hearing.choice({}, ctx=Ctx(spent_usd=13.0), env=env)                           # ~£10.27
    assert ch["provider"] == "whisper" and "cap" in ch["why"]
    assert hearing.choice({"stt_monthly_cap_gbp": 0}, env=env)["provider"] == "whisper"
    assert naturalness.settings({})["stt_monthly_cap_gbp"] == 10


def test_checks_run_in_the_background_once_per_keyed_provider_and_a_failure_is_retried_after_ten_minutes(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", XI)
    seen, clock = [], [1000.0]

    def probe(p, k, c):
        seen.append((p, k == XI))
        return False, "TimeoutError"
    run_now = lambda fn: fn()                                                   # noqa: E731
    hearing.ensure_checked({}, start=run_now, probe=probe, now=lambda: clock[0])
    hearing.ensure_checked({}, start=run_now, probe=probe, now=lambda: clock[0] + 60)        # too soon
    assert seen == [("scribe", True)] and hearing._STATE["scribe"]["ok"] is False            # no Deepgram key: no check
    clock[0] += hearing.RECHECK_S + 1
    hearing.ensure_checked({}, start=run_now, probe=lambda p, k, c: (True, "session_started"), now=lambda: clock[0])
    assert hearing._STATE["scribe"]["ok"] is True
    hearing.ensure_checked({}, start=lambda fn: pytest.fail("no recheck once it passed"), now=lambda: clock[0])
    monkeypatch.setenv("DEEPGRAM_API_KEY", KEY)
    hearing.ensure_checked({}, start=run_now, probe=lambda p, k, c: seen.append((p, k == KEY)) or (True, "x"))
    assert seen[-1] == ("deepgram", True)


def test_no_key_no_check(monkeypatch):
    hearing.ensure_checked({}, start=lambda fn: pytest.fail("never without a key"))
    monkeypatch.setenv("ELEVENLABS_API_KEY", XI)
    hearing.ensure_checked({"stt_provider": "whisper"}, start=lambda fn: pytest.fail("never when forced off"))
    hearing.ensure_checked({"stt_provider": "deepgram"}, start=lambda fn: pytest.fail("pinned Deepgram, no key"))


# ---------------------------------------------------------------- the start-up checks (stand-in websocket)
class FakeWS:
    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def recv(self):
        return json.dumps(self.replies.pop(0))

    async def send(self, m):
        self.sent.append(m)


def fake_websockets(monkeypatch, replies, refuse=None):
    mod = types.ModuleType("websockets")
    mod.opened = []

    def connect(url, additional_headers=None, open_timeout=None):
        mod.opened.append((url, additional_headers))
        if refuse:
            raise refuse
        mod.ws = FakeWS(replies)
        return mod.ws
    mod.connect = connect
    monkeypatch.setitem(sys.modules, "websockets", mod)
    return mod


def test_the_scribe_check_opens_the_realtime_endpoint_with_the_key_header_and_waits_for_session_started(monkeypatch):
    ws = fake_websockets(monkeypatch, [{"message_type": "session_started", "session_id": "s1"}])
    good, why = hearing.check_scribe(XI, naturalness.settings({}))
    url, hdr = ws.opened[0]
    assert good and why == "session_started" and hdr == {"xi-api-key": XI}
    assert url.startswith("wss://api.elevenlabs.io/v1/speech-to-text/realtime?") and XI not in url
    assert "model_id=scribe_v2_realtime" in url and "audio_format=pcm_16000" in url and "commit_strategy=manual" in url
    chunk = json.loads(ws.ws.sent[0])
    assert chunk["message_type"] == "input_audio_chunk" and chunk["commit"] is False
    ws = fake_websockets(monkeypatch, [{"message_type": "auth_error", "error": "invalid key"}])
    good, why = hearing.check_scribe(XI, {})
    assert not good and why.startswith("auth_error") and XI not in why


def test_the_deepgram_check_uses_nova3_en_gb_and_a_refusal_never_shows_the_key(monkeypatch):
    ws = fake_websockets(monkeypatch, [{"type": "Metadata"}])
    good, why = hearing.check_deepgram(KEY, naturalness.settings({}))
    url, hdr = ws.opened[0]
    assert good and hdr == {"Authorization": f"Token {KEY}"} and "model=nova-3" in url and "language=en-GB" in url
    fake_websockets(monkeypatch, [], refuse=OSError("refused"))
    good, why = hearing.check_deepgram(KEY, {})
    assert not good and why == "OSError" and KEY not in why


# ---------------------------------------------------------------- one transcript a turn
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


PCM_1S = b"\x01\x00" * 16000


def test_several_final_pieces_become_one_transcript_after_the_caller_stops():
    c = Clock()
    col = hearing.TurnCollector(clock=c)
    col.started()
    col.audio(PCM_1S)
    col.final("Yeah, we use")
    c.t = 0.4
    col.final("a couple of firms at the moment.")
    assert col.due() is None                                                    # still talking: nothing yet
    col.stopped()
    c.t = 0.5
    assert col.due() is None                                                    # settling
    c.t = 0.7
    assert col.due() == "flush"
    assert col.take() == "Yeah, we use a couple of firms at the moment."
    assert col.due() is None and col.turns_hosted == 1


def test_scribe_commits_once_per_stop_so_its_transcript_goes_on_almost_at_once():
    c = Clock()
    col = hearing.TurnCollector(clock=c, settle_s=hearing.SETTLE_S["scribe"], provider="scribe")
    col.started()
    col.audio(PCM_1S)
    col.stopped()
    c.t = 0.2
    assert col.due() is None                                                    # commit sent, transcript on its way
    col.final("We do, yes.")
    c.t = 0.26
    assert col.due() == "flush" and col.take() == "We do, yes."


def test_a_pause_inside_a_turn_never_splits_it():
    c = Clock()
    col = hearing.TurnCollector(clock=c)
    col.started()
    col.final("We've got")
    col.stopped()
    c.t = 0.1
    col.started()                                                               # they carry on before it settled
    col.final("a panel already.")
    col.stopped()
    c.t = 0.5
    assert col.due() == "flush" and col.take() == "We've got a panel already."


def test_a_turn_the_service_never_answered_goes_through_whisper_and_two_misses_switch_the_call():
    c = Clock()
    col = hearing.TurnCollector(clock=c, provider="scribe")
    for n in (1, 2):
        col.started()
        col.audio(PCM_1S)
        col.stopped()
        c.t += 0.5
        assert col.due() is None                                                # waiting for the transcript
        c.t += hearing.FINALIZE_WAIT_S
        assert col.due() == "whisper"
        assert len(col.take_audio()) >= len(PCM_1S)                             # the turn's own audio
    assert col.dead and "no words" in col.dead_why
    col.started()
    col.audio(PCM_1S)
    col.stopped()
    assert col.due() == "whisper"                                               # dead: whisper at once, no wait
    col.take_audio()
    m = col.metrics()
    assert m["stt_provider"] == "whisper (scribe failed)" and m["stt_turns_whisper"] == 3 and m["stt_fallback"]


def test_audio_seconds_sent_are_counted_and_spend_is_recorded_per_provider():
    col = hearing.TurnCollector()
    col.audio(PCM_1S)
    col.audio(PCM_1S)
    col.die("Deepgram error: test")
    col.audio(PCM_1S)                                                           # not sent any more
    assert round(col.sent_s, 2) == 2.0
    ctx = Ctx()
    cost = hearing.record_spend(ctx, 120.0, call_id=7)
    assert cost == pytest.approx(2 * hearing.USD_PER_MIN["deepgram"])
    assert ctx.db.rows == [("deepgram", 120, cost, "voice call 7")]
    hour = hearing.record_spend(ctx, 3600.0, call_id=8, provider="scribe")
    assert hour == pytest.approx(0.22) and ctx.db.rows[-1] == ("scribe", 3600, hour, "voice call 8")
    assert hearing.record_spend(ctx, 0) == 0.0 and len(ctx.db.rows) == 2


def test_hosted_hearing_spend_is_its_own_budget_line():
    from leadbot.budget import OWN_LINES
    assert "deepgram" in OWN_LINES and "scribe" in OWN_LINES


# ---------------------------------------------------------------- the service wrappers (stand-in Pipecat)
class FakeFrame:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def fake_pipecat(monkeypatch, settings_ok=True):
    F = types.ModuleType("pipecat.frames.frames")

    class InputAudioRawFrame(FakeFrame):
        pass

    class VADUserStartedSpeakingFrame(FakeFrame):
        pass

    class VADUserStoppedSpeakingFrame(FakeFrame):
        pass

    class TranscriptionFrame:
        def __init__(self, text, user_id, timestamp, **kw):
            self.text, self.user_id, self.timestamp = text, user_id, timestamp

    class InterimTranscriptionFrame(FakeFrame):
        pass

    class ErrorFrame(FakeFrame):
        pass
    for k, v in list(locals().items()):
        if isinstance(v, type):
            setattr(F, k, v)
    frames_pkg = types.ModuleType("pipecat.frames")
    frames_pkg.frames = F
    fp = types.ModuleType("pipecat.processors.frame_processor")

    class FrameDirection:
        DOWNSTREAM, UPSTREAM = "down", "up"
    fp.FrameDirection = FrameDirection

    class Base:
        built = []

        class Settings:
            def __init__(self, **kw):
                if not settings_ok:
                    raise TypeError("old pipecat")
                self.kw = kw

        def __init__(self, *, api_key, sample_rate=None, settings=None, **kw):
            self.api_key, self.sample_rate, self.settings, self.kw = api_key, sample_rate, settings, kw
            self.out, self.sent = [], []
            type(self).built.append(self)

        async def process_frame(self, frame, direction):
            if isinstance(frame, InputAudioRawFrame):
                self.sent.append(frame)
            await self.push_frame(frame, direction)

        async def push_frame(self, frame, direction=FrameDirection.DOWNSTREAM):
            self.out.append(frame)

        async def cleanup(self):
            pass

    class DeepgramSTTService(Base):
        built = []

    class ElevenLabsRealtimeSTTService(Base):
        built = []

    class CommitStrategy:
        MANUAL, VAD = "manual", "vad"

    class LiveOptions:
        def __init__(self, **kw):
            self.kw = kw
    dg = types.ModuleType("pipecat.services.deepgram.stt")
    dg.DeepgramSTTService, dg.LiveOptions = DeepgramSTTService, LiveOptions
    xi = types.ModuleType("pipecat.services.elevenlabs.stt")
    xi.ElevenLabsRealtimeSTTService, xi.CommitStrategy = ElevenLabsRealtimeSTTService, CommitStrategy
    for name in ("pipecat", "pipecat.processors", "pipecat.services", "pipecat.services.deepgram",
                 "pipecat.services.elevenlabs"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "pipecat.frames", frames_pkg)
    monkeypatch.setitem(sys.modules, "pipecat.frames.frames", F)
    monkeypatch.setitem(sys.modules, "pipecat.processors.frame_processor", fp)
    monkeypatch.setitem(sys.modules, "pipecat.services.deepgram.stt", dg)
    monkeypatch.setitem(sys.modules, "pipecat.services.elevenlabs.stt", xi)
    return F, FrameDirection


def test_scribe_is_v2_realtime_english_16k_manual_commit_with_rays_key_terms(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe")
    kw = svc.settings.kw
    assert (svc.api_key, svc.sample_rate, svc.kw["commit_strategy"]) == (XI, 16000, "manual")
    assert kw["model"] == "scribe_v2_realtime" and kw["language"] == "en"
    assert set(kw["keyterms"]) == {"ConstFix", "block management", "managing agent", "contractors"}
    assert svc.leadbot_hearing.provider == "scribe" and svc.leadbot_hearing.settle_s == hearing.SETTLE_S["scribe"]
    F, D = fake_pipecat(monkeypatch, settings_ok=False)
    old = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe")
    assert old.settings is None and old.api_key == XI                           # older Pipecat: its own defaults


def test_deepgram_is_nova3_en_gb_16k_with_rays_key_terms_and_old_pipecat_still_builds(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), KEY, lambda pcm: "")
    kw = svc.settings.kw
    assert (svc.api_key, svc.sample_rate, svc.kw["encoding"]) == (KEY, 16000, "linear16")
    assert kw["model"] == "nova-3" and kw["language"] == "en-GB" and kw["smart_format"] and kw["punctuate"]
    assert kw["endpointing"] == 300 and kw["interim_results"] is True
    assert set(kw["keyterm"]) == {"ConstFix", "block management", "managing agent", "contractors"}
    F, D = fake_pipecat(monkeypatch, settings_ok=False)
    old = hearing.make_stt(naturalness.settings({}), KEY, lambda pcm: "")
    assert old.settings is None and "ConstFix:2" in old.kw["live_options"].kw["keywords"]


@pytest.mark.parametrize("provider", ["scribe", "deepgram"])
def test_pieces_are_held_and_one_transcript_goes_on_and_an_error_hands_over_to_whisper(monkeypatch, provider):
    F, D = fake_pipecat(monkeypatch)
    heard = []
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: heard.append(len(pcm)) or "Hello, who's this?",
                           provider=provider)

    async def go():
        await svc.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await svc.push_frame(F.InterimTranscriptionFrame(text="Yeah"))                # partials pass on
        await svc.push_frame(F.TranscriptionFrame("Yeah, go on", "u", "t"))
        await svc.push_frame(F.TranscriptionFrame("then.", "u", "t"))
        assert not [f for f in svc.out if isinstance(f, F.TranscriptionFrame)]      # held
        await svc.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        await asyncio.sleep(hearing.SETTLE_S[provider] + 0.2)
        said = [f.text for f in svc.out if isinstance(f, F.TranscriptionFrame)]
        assert said == ["Yeah, go on then."]
        # the service fails: never fatal, never passed on; the next turn's audio skips it and whisper hears it
        await svc.push_frame(F.ErrorFrame(error="Error: quota_exceeded"))
        assert svc.leadbot_hearing.dead and not [f for f in svc.out if isinstance(f, F.ErrorFrame)]
        assert "quota_exceeded" in svc.leadbot_hearing.dead_why
        sent = len(svc.sent)
        await svc.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await svc.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        await asyncio.sleep(0.3)
        assert len(svc.sent) == sent                                             # no audio to a dead service
        said = [f.text for f in svc.out if isinstance(f, F.TranscriptionFrame)]
        assert said[-1] == "Hello, who's this?" and heard and heard[-1] >= len(PCM_1S)
        assert any(isinstance(f, F.VADUserStoppedSpeakingFrame) for f in svc.out)   # the VAD still reaches Bridge
        assert svc.leadbot_hearing.metrics()["stt_provider"] == f"whisper ({provider} failed)"
        await svc.cleanup()
    asyncio.run(go())


def test_push_error_from_any_pipecat_version_is_never_fatal(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe")

    async def go():
        await svc.push_error(error_msg="Error: auth_error", exception=RuntimeError("x"))
    asyncio.run(go())
    assert svc.leadbot_hearing.dead and "auth_error" in svc.leadbot_hearing.dead_why


# ---------------------------------------------------------------- the agent's wiring
def whisper_stand_in(monkeypatch):
    whisper = types.ModuleType("pipecat.services.whisper.stt")

    class W:
        class Settings:
            def __init__(self, **kw):
                pass

        def __init__(self, **kw):
            self.kw = kw
    whisper.WhisperSTTService = W
    for name in ("pipecat", "pipecat.services", "pipecat.services.whisper"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "pipecat.services.whisper.stt", whisper)


def test_make_stt_uses_the_chosen_hosted_service_and_falls_back_to_whisper_if_it_cannot_be_built(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", XI)
    monkeypatch.setenv("DEEPGRAM_API_KEY", KEY)
    ok("scribe")
    made = []
    monkeypatch.setattr(hearing, "make_stt", lambda c, k, w, provider, terms=None, **kw: made.append(
        (provider, k, callable(w) and "ConstFix" in (terms or []))) or types.SimpleNamespace(leadbot_hearing="collector"))
    svc = agent.make_stt(naturalness.pipeline_settings({}), {}, None)
    assert made == [("scribe", XI, True)] and svc.leadbot_stt["provider"] == "scribe"
    failed("scribe")
    ok("deepgram")
    svc = agent.make_stt(naturalness.pipeline_settings({}), {}, None)
    assert made[-1] == ("deepgram", KEY, True) and svc.leadbot_stt["provider"] == "deepgram"

    def boom(*a, **kw):
        raise ImportError("no elevenlabs extra")
    monkeypatch.setattr(hearing, "make_stt", boom)
    whisper_stand_in(monkeypatch)
    w = agent.make_stt(naturalness.pipeline_settings({}), {}, None)
    assert not hasattr(w, "leadbot_hearing")
    ch = agent._STT_ACTIVE["choice"]
    assert ch["provider"] == "whisper" and "deepgram not built: ImportError" in ch["why"]


def test_without_the_config_make_stt_is_the_shared_whisper_as_before(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", XI)
    ok("scribe")
    monkeypatch.setattr(hearing, "make_stt", lambda *a, **kw: pytest.fail("hosted only with the call's config"))
    whisper_stand_in(monkeypatch)
    assert not hasattr(agent.make_stt(naturalness.pipeline_settings({})), "leadbot_hearing")


def test_the_call_records_which_hearing_and_its_spend_at_its_end():
    col = hearing.TurnCollector(provider="scribe")
    col.audio(PCM_1S * 60)                                                      # one minute sent
    ctx = Ctx()
    b = types.SimpleNamespace(hearing=col, session=types.SimpleNamespace(ctx=ctx, call_id=3))
    out = agent.TurnBridge.hearing_metrics(b)
    assert out["stt_provider"] == "scribe" and out["scribe_s"] == 60.0
    assert out["stt_usd"] == pytest.approx(0.22 / 60, abs=1e-6) and ctx.db.rows[0][0] == "scribe"
    b2 = types.SimpleNamespace(hearing=None, stt_choice={"provider": "whisper", "why": "no speech-to-text key saved"})
    assert agent.TurnBridge.hearing_metrics(b2) == {"stt_provider": "whisper", "stt_why": "no speech-to-text key saved"}


def test_the_call_wiring_reads_the_collector_and_checks_at_start_up():
    import inspect
    src = inspect.getsource(agent._run)
    assert "hearing.ensure_checked(c)" in src and 'leadbot_hearing' in src and "make_stt(ps, cfg, ctx)" in \
        inspect.getsource(agent.build_services)


def test_the_keys_are_never_logged(monkeypatch, caplog):
    import logging
    monkeypatch.setenv("ELEVENLABS_API_KEY", XI)
    monkeypatch.setenv("DEEPGRAM_API_KEY", KEY)
    with caplog.at_level(logging.INFO, logger="leadbot.voice.agent"):
        hearing.ensure_checked({}, start=lambda fn: fn(), probe=lambda p, k, c: (False, "refused"))
        col = hearing.TurnCollector(provider="scribe")
        col.die("scribe error: x")
    assert XI not in caplog.text and KEY not in caplog.text
    assert "scribe check failed" in caplog.text and "deepgram check failed" in caplog.text


def test_the_mini_app_offers_the_deepgram_key_as_hearing():
    from leadbot.app_api import VOICE_KEYS
    from leadbot.settings_page import FIELDS
    assert "DEEPGRAM_API_KEY" in VOICE_KEYS and "ELEVENLABS_API_KEY" in VOICE_KEYS
    label, help_ = next((lab, h) for k, lab, h, kind in FIELDS if k == "DEEPGRAM_API_KEY")
    assert "hearing" in label.lower() and "console.deepgram.com" in help_
