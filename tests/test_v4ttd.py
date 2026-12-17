"""V4-TTD 17 Dec: Grace / Alice on Eleven v4 through ElevenLabs' Text to Dialogue websocket (the TTS stream-input
sockets refuse v3 / v4), Flash with the same voice as the per-call fallback, and the voice re-checked without a
restart. Pipecat isn't installed here: its services, switcher and the websocket are stand-ins."""
import asyncio
import json
import sys
import types

import pytest

from leadbot.voice import agent as A
from leadbot.voice import naturalness as N

GRACE, ALICE, LILY = (N.ELEVENLABS_VOICES[n] for n in ("grace", "alice", "lily"))
V4 = {"elevenlabs_model": "eleven_v4_turbo", "elevenlabs_voice": "grace"}
KEY = "sk_scoped_never_logged"
MEMOS = ("_ELEVEN_OK", "_ELEVEN_ADDED", "_ELEVEN_ADD_TRIED", "_MODEL_PENDING", "_SCOPED", "_RESOLVED",
         "_CHAIN_PENDING", "_WHY", "_RECHECK", "_RESOLVED_AT")


@pytest.fixture(autouse=True)
def _fresh():
    for m in MEMOS:
        getattr(A, m).clear()
    yield
    for m in MEMOS:
        getattr(A, m).clear()


class KV:
    def __init__(self):
        self.kv, self.queued = {}, []

    def kv_get(self, k, default=None):
        return self.kv.get(k, default)

    def kv_set(self, k, v):
        self.kv[k] = v

    def queue_for_ray(self, kind, title, detail=None, **kw):
        self.queued.append((kind, title))
        return 1

    def log_event(self, *a, **kw):
        pass


class Ctx:
    def __init__(self):
        self.db = KV()


class FakeTTS:
    """Pipecat's ElevenLabs services' shape (Settings + text_transforms)."""

    class Settings:
        def __init__(self, **kw):
            self.kw = kw

    def __init__(self, api_key, sample_rate, settings, text_transforms=None):
        self.api_key, self.sample_rate, self.settings = api_key, sample_rate, settings
        self.text_transforms = text_transforms


class FakeDialogueBase(FakeTTS):
    """Stands in for ElevenLabsDialogueTTSService: run_tts / _handle_message / interruption / push_error."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.sent, self.handled, self.interrupted, self.errors, self.usable = [], [], [], [], True

    async def run_tts(self, text, context_id):
        self.sent.append((context_id, text))
        yield f"frame:{context_id}"

    async def _handle_message(self, msg):
        self.handled.append(msg)

    async def on_audio_context_interrupted(self, context_id):
        self.interrupted.append(context_id)

    async def push_error(self, error_msg, exception=None, fatal=False, category=None,
                         force_treat_as_permanent=False):
        self.errors.append((error_msg, force_treat_as_permanent))
        if force_treat_as_permanent:
            self.usable = False


class FakeSwitcher:
    def __init__(self, services, strategy_type=None):
        self.services, self.handlers = services, {}
        self.strategy = self

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


def dialogue(stall=0.05, base=FakeDialogueBase):
    D = A.dialogue_watchdog(base, stall_s=stall)
    return D(api_key=KEY, sample_rate=16000, settings=FakeTTS.Settings(voice=GRACE, model="eleven_v4_turbo"))


# ------------------------------------------------------------------------------------------ switches and helpers
def test_dialogue_models_and_the_limits_switch():
    assert A.is_dialogue_model("eleven_v4_turbo") and A.is_dialogue_model("eleven_v3_conversational")
    assert not A.is_dialogue_model("eleven_flash_v2_5") and not A.is_dialogue_model(None)
    assert A.v4_transport({}) == "dialogue" and A.v4_transport({"v4_transport": "off"}) == "off"
    assert A.v4_transport({"v4_transport": "nonsense"}) == "dialogue"
    url = A.ttd_url("eleven_v4_turbo")
    assert url.startswith("wss://api.elevenlabs.io/v1/text-to-dialogue/") and "model_id=eleven_v4_turbo" in url
    assert "output_format=pcm_16000" in url
    assert A.ttd_voice_settings({"stability": 0.4, "similarity_boost": 0.8, "style": 0.3}) == {"stability": 0.4}
    assert A.ttd_voice_settings(None) == {}


def test_limits_carry_the_switch_and_the_recheck_interval():
    import yaml
    with open("config/limits.yaml") as f:
        v = yaml.safe_load(f)["voice"]
    assert v["v4_transport"] == "dialogue" and int(v["reresolve_s"]) == 600


# ------------------------------------------------------------------------------------------ the spoken probe
class FakeWS:
    def __init__(self, replies):
        self.sent, self.replies = [], list(replies)

    async def send(self, m):
        self.sent.append(json.loads(m))

    async def recv(self):
        if not self.replies:
            await asyncio.sleep(10)
        return json.dumps(self.replies.pop(0))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def fake_websockets(monkeypatch, replies, old=False, fail=None):
    seen = {}
    mod = types.ModuleType("websockets")

    if old:
        def connect(url, extra_headers=None, open_timeout=None):
            seen.update(url=url, headers=extra_headers)
            seen["ws"] = FakeWS(replies)
            return seen["ws"]
    else:
        def connect(url, additional_headers=None, open_timeout=None):
            if fail is not None:
                raise fail
            seen.update(url=url, headers=additional_headers)
            seen["ws"] = FakeWS(replies)
            return seen["ws"]
    mod.connect = connect
    monkeypatch.setitem(sys.modules, "websockets", mod)
    return seen


def test_probe_speaks_hi_there_on_text_to_dialogue(monkeypatch):
    seen = fake_websockets(monkeypatch, [{"context_id": "probe", "alignment": {}},
                                         {"context_id": "probe", "audio": "AAAA"}])
    ok, why = A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {"stability": 0.4, "style": 0.2}, timeout=1)
    assert (ok, why) == (True, "audio")
    assert "/v1/text-to-dialogue/" in seen["url"] and "model_id=eleven_v4_turbo" in seen["url"]
    assert seen["headers"] == {"xi-api-key": KEY}                     # the key in the header, never the URL
    assert KEY not in seen["url"]
    first, words, flush = seen["ws"].sent[:3]
    assert first == {"context_id": "probe", "voices": [GRACE], "voice_settings": {"stability": 0.4}}
    assert words == {"context_id": "probe", "inputs": [{"text": "Hi there. ", "voice_id": GRACE, "new_turn": True}]}
    assert flush == {"context_id": "probe", "flush": True}


def test_probe_reports_elevenlabs_refusal_without_the_key(monkeypatch):
    fake_websockets(monkeypatch, [{"error": "payment_required", "message": "v4 needs a paid plan", "code": 402}])
    ok, why = A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {"stability": 0.4}, timeout=1)
    assert not ok and "payment_required" in why and KEY not in why
    fake_websockets(monkeypatch, [{"context_id": "probe", "is_final": True}])
    assert A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {}, timeout=1) == (False, "no audio before is_final")


def test_probe_handshake_failure_and_older_websockets(monkeypatch):
    class Refused(Exception):
        status_code = 403
    fake_websockets(monkeypatch, [], fail=Refused(f"bad key {KEY}"))
    ok, why = A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {}, timeout=1)
    assert not ok and why.startswith("Refused HTTP 403") and KEY not in why
    seen = fake_websockets(monkeypatch, [{"audio": "AAAA"}], old=True)
    assert A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {}, timeout=1) == (True, "audio")
    assert seen["headers"] == {"xi-api-key": KEY}


def test_probe_stall_is_a_failure(monkeypatch):
    fake_websockets(monkeypatch, [])
    ok, why = A.ttd_probe(KEY, GRACE, "eleven_v4_turbo", {}, timeout=0.2)
    assert not ok and "Timeout" in why


# ------------------------------------------------------------------------------------------ the resolver chain
def recorder(ok_pairs):
    seen = []

    def probe(key, vid, model, vs):
        seen.append((vid, model))
        assert key == KEY
        return (True, "audio") if (vid, model) in ok_pairs else (False, "payment_required")
    return probe, seen


def test_chain_tries_v4_on_dialogue_then_flash_on_the_tts_socket():
    tprobe, tseen = recorder(set())
    probe, seen = recorder({(GRACE, "eleven_flash_v2_5")})
    ctx = Ctx()
    got = A.resolve_chain(V4, KEY, GRACE, "eleven_v4_turbo", ctx, probe=probe, hprobe=lambda *a: (False, "no"),
                          tprobe=tprobe)
    assert got == (GRACE, "eleven_flash_v2_5")
    assert tseen == [(GRACE, "eleven_v4_turbo")] and seen == [(GRACE, "eleven_flash_v2_5")]
    assert "text-to-dialogue payment_required" in A._WHY[(GRACE, "eleven_v4_turbo")]
    assert json.loads(ctx.db.kv[A.KV_RESOLVED])["transport"] == "websocket"


def test_full_chain_order():
    """VOICE-LOCK: one voice only - Grace on v4 (Text to Dialogue), then Grace on Flash; Alice / Lily never tried."""
    tprobe, tseen = recorder(set())
    probe, seen = recorder({(LILY, "eleven_flash_v2_5")})
    got = A.resolve_chain(V4, KEY, GRACE, "eleven_v4_turbo", Ctx(), probe=probe, hprobe=lambda *a: (False, "no"),
                          tprobe=tprobe)
    assert tseen == [(GRACE, "eleven_v4_turbo")]
    assert seen == [(GRACE, "eleven_flash_v2_5")]
    assert got == (GRACE, "eleven_flash_v2_5")


def test_grace_v4_on_dialogue_once_it_speaks():
    tprobe, _ = recorder({(GRACE, "eleven_v4_turbo")})
    ctx = Ctx()
    got = A.resolve_chain(V4, KEY, GRACE, "eleven_v4_turbo", ctx, probe=lambda *a: (False, "x"), tprobe=tprobe)
    assert got == (GRACE, "eleven_v4_turbo")
    saved = json.loads(ctx.db.kv[A.KV_RESOLVED])
    assert saved["transport"] == "dialogue" and "text-to-dialogue" in saved["how"] and KEY not in json.dumps(saved)


def test_v4_transport_off_skips_v4_without_a_probe():
    tprobe, tseen = recorder({(GRACE, "eleven_v4_turbo")})
    probe, _ = recorder({(GRACE, "eleven_flash_v2_5")})
    got = A.resolve_chain({**V4, "v4_transport": "off"}, KEY, GRACE, "eleven_v4_turbo", Ctx(), probe=probe,
                          tprobe=tprobe)
    assert got == (GRACE, "eleven_flash_v2_5") and tseen == []
    assert "skipped (voice.v4_transport off)" in A._WHY[(GRACE, "eleven_v4_turbo")]


# ------------------------------------------------------------------------------------------ the call's voice
def build(dcls=FakeDialogueBase, switcher=(FakeSwitcher, object)):
    return A.dialogue_tts(V4, KEY, GRACE, "eleven_v4_turbo", N.elevenlabs_voice_settings(V4), FakeTTS,
                          dcls=dcls, switcher=switcher)


def test_v4_voice_is_dialogue_first_flash_same_voice_second():
    sw = build()
    lead, flash = sw.services
    assert lead is sw.leadbot_dialogue and flash is sw.leadbot_flash
    assert type(lead).__name__ == "LeadbotDialogueTTS" and lead.sample_rate == 16000 and flash.sample_rate == 16000
    assert lead.settings.kw["voice"] == GRACE and lead.settings.kw["model"] == "eleven_v4_turbo"
    assert set(lead.settings.kw) <= {"voice", "model", "stability"}
    assert flash.settings.kw["voice"] == GRACE and flash.settings.kw["model"] == "eleven_flash_v2_5"
    assert sw.leadbot_voice.can_tag is True and sw.leadbot_voice.voice == "grace"   # tags only on v4
    assert flash.leadbot_voice.can_tag is False
    assert lead.text_transforms and flash.text_transforms                  # spoken() on both
    assert "on_service_switched" in sw.handlers


def test_spoken_transform_keeps_tags_on_v4_and_strips_them_on_flash():
    sw = build()
    lead, flash = sw.services
    def run(svc, t):
        return asyncio.run(svc.text_transforms[0][1](t))
    assert "[laughs]" not in run(flash, "[laughs] Oh lovely.") and "Oh lovely" in run(flash, "[laughs] Oh lovely.")
    if "laughs" in A.VoicePolicy("eleven_v4_turbo", V4).allow:
        assert "[laughs]" in run(lead, "[laughs] Oh lovely.")


def test_no_dialogue_service_in_this_pipecat_means_flash_same_voice():
    class Broken:
        def __init__(self, *a, **kw):
            raise RuntimeError("no")
    svc = build(dcls=Broken)
    assert isinstance(svc, FakeTTS) and svc.settings.kw["model"] == "eleven_flash_v2_5"
    assert svc.settings.kw["voice"] == GRACE and "unavailable" in svc.leadbot_voice.fallback
    assert svc.leadbot_voice.can_tag is False


def test_no_switcher_in_this_pipecat_means_flash():
    flash = object()
    try:
        import pipecat.pipeline.service_switcher  # noqa: F401
        pytest.skip("pipecat installed")
    except ImportError:
        pass
    assert A.failover_voice(dialogue(), flash) is flash


def test_elevenlabs_tts_routes_v4_to_dialogue_and_flash_to_the_tts_socket():
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (GRACE, "eleven_v4_turbo")
    sw = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeTTS, ctx=Ctx(), spawn=lambda fn: None,
                          probe=lambda *a: (True, "audio"), dcls=FakeDialogueBase, switcher=(FakeSwitcher, object))
    assert isinstance(sw, FakeSwitcher)
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (GRACE, "eleven_flash_v2_5")
    svc = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeTTS, ctx=Ctx(), spawn=lambda fn: None,
                           probe=lambda *a: (True, "audio"), dcls=FakeDialogueBase, switcher=(FakeSwitcher, object))
    assert isinstance(svc, FakeTTS) and svc.settings.kw["model"] == "eleven_flash_v2_5"


# ------------------------------------------------------------------------------------------ stall / error / barge-in
async def _speak(svc, text, cid):
    return [f async for f in svc.run_tts(text, cid)]


def test_a_stalled_sentence_moves_the_call_to_flash_and_is_owed(caplog):
    async def go():
        sw = build()
        lead = sw.leadbot_dialogue
        lead_stall = A.dialogue_watchdog(FakeDialogueBase, stall_s=0.05)
        lead.__class__ = lead_stall                                       # a short stall for the test
        lead._lb_wait = {}
        await _speak(lead, "Hi, it's Sarah from ConstFix.", "c1")
        await asyncio.sleep(0.15)
        return sw, lead
    caplog.set_level("WARNING")
    sw, lead = asyncio.run(go())
    assert lead.errors and lead.errors[0][1] is True and lead.usable is False     # permanent: the switcher fails over
    assert lead.leadbot_pending == ["Hi, it's Sarah from ConstFix."]
    assert sw.leadbot_voice.can_tag is False and sw.leadbot_voice.model == "eleven_flash_v2_5"
    assert "gave up mid-call" in sw.leadbot_voice.fallback and "no audio" in sw.leadbot_voice.fallback
    assert "Flash for the rest of this call" in caplog.text and KEY not in caplog.text


def test_audio_in_time_is_no_failure():
    async def go():
        d = dialogue()
        await _speak(d, "Hello.", "c1")
        await d._handle_message({"context_id": "c1", "audio": "AAAA"})
        await asyncio.sleep(0.12)
        return d
    d = asyncio.run(go())
    assert d.errors == [] and d.leadbot_failed is None and d.handled


def test_barge_in_drops_the_owed_sentence():
    async def go():
        d = dialogue()
        await _speak(d, "We cover pretty much everything else.", "c1")
        await d.on_audio_context_interrupted("c1")
        await asyncio.sleep(0.12)
        return d
    d = asyncio.run(go())
    assert d.errors == [] and d.interrupted == ["c1"] and d.leadbot_pending == []


def test_a_socket_error_gives_up_once_with_every_waiting_sentence():
    async def go():
        d = dialogue(stall=5)
        hits = []
        d.leadbot_on_fail = hits.append
        await _speak(d, "First.", "c1")
        await _speak(d, "Second.", "c2")
        await d.push_error("ElevenLabs error: payment_required")
        await d.push_error("again")
        return d, hits
    d, hits = asyncio.run(go())
    assert d.leadbot_pending == ["First.", "Second."] and hits == ["ElevenLabs error: payment_required"]
    assert d.errors == [("ElevenLabs error: payment_required", True), ("again", False)]


def test_an_older_pipecat_without_the_permanent_flag_is_marked_unusable():
    class Old(FakeDialogueBase):
        async def push_error(self, error_msg, exception=None, fatal=False):
            self.errors.append(error_msg)

        async def set_usable(self, v):
            self.usable = v
    d = dialogue(base=Old)
    asyncio.run(d.push_error("boom"))
    assert d.errors == ["boom"] and d.usable is False and d.leadbot_failed == "boom"


def test_owed_sentences_are_said_again_on_flash_only():
    sw = build()
    said = []

    async def resay(t):
        said.append(t)
    sw.leadbot_resay = resay
    sw.leadbot_dialogue.leadbot_pending = ["Sorry, where were we?"]
    asyncio.run(sw.handlers["on_service_switched"](sw, sw.leadbot_dialogue))
    assert said == []
    asyncio.run(sw.handlers["on_service_switched"](sw, sw.leadbot_flash))
    assert said == ["Sorry, where were we?"] and sw.leadbot_dialogue.leadbot_pending == []


def test_build_pipeline_binds_the_resay_to_the_bridge():
    import inspect
    src = inspect.getsource(A.build_pipeline)
    assert 'hasattr(tts, "leadbot_resay")' in src and "TTSSpeakFrame(text)" in src


# ------------------------------------------------------------------------------------------ clips over HTTP
class Resp:
    def __init__(self, code, content=b"", js=None):
        self.status_code, self.content, self._js = code, content, js or {}

    def json(self):
        return self._js


def test_v4_clips_use_http_text_to_dialogue_and_fall_back_to_flash(monkeypatch):
    import httpx
    calls = []

    def post(url, params=None, headers=None, json=None, timeout=None):
        calls.append((url, params, json))
        if "text-to-dialogue" in url:
            return Resp(402, js={"detail": {"status": "payment_required"}}) if len(calls) > 1 else Resp(200, b"pcm")
        return Resp(200, b"flash")
    monkeypatch.setattr(httpx, "post", post)
    fetch = A._eleven_fetch(GRACE, "eleven_v4_turbo", {"stability": 0.4, "style": 0.3}, KEY)
    assert fetch("[laughs] Lovely.") == b"pcm"
    url, params, body = calls[0]
    assert url.endswith("/v1/text-to-dialogue") and params == {"output_format": "pcm_16000"}
    assert body == {"inputs": [{"text": "[laughs] Lovely.", "voice_id": GRACE}], "model_id": "eleven_v4_turbo",
                    "settings": {"stability": 0.4}}
    assert fetch("[laughs] Lovely.") == b"flash"
    url, _, body = calls[-1]
    assert "/v1/text-to-speech/" + GRACE in url and body["model_id"] == "eleven_flash_v2_5"
    assert "[laughs]" not in body["text"]


def test_flash_clips_still_use_text_to_speech(monkeypatch):
    import httpx
    calls = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: calls.append(url) or Resp(200, b"x"))
    assert A._eleven_fetch(GRACE, "eleven_flash_v2_5", None, KEY)("Hi.") == b"x"
    assert calls == [f"https://api.elevenlabs.io/v1/text-to-speech/{GRACE}"]


# ------------------------------------------------------------------------------------------ re-check, no restart
def test_reresolve_once_runs_the_chain_and_remakes_clips_on_a_change():
    ctx, remade = Ctx(), []

    def chain_to(pick):                                                   # like resolve_chain: remembered
        def chain(cfg, key, want, model, c):
            assert (want, model) in A._CHAIN_PENDING
            A._RESOLVED[(want, model)] = pick
            return pick
        return chain
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (LILY, "eleven_flash_v2_5")
    old, new = A.reresolve_once(V4, KEY, "grace", ctx, chain=chain_to((GRACE, "eleven_v4_turbo")),
                                remake=remade.append)
    assert (old, new) == ((LILY, "eleven_flash_v2_5"), (GRACE, "eleven_v4_turbo")) and remade == [V4]
    assert not A._CHAIN_PENDING
    A.reresolve_once(V4, KEY, "grace", ctx, chain=chain_to((GRACE, "eleven_v4_turbo")), remake=remade.append)
    assert len(remade) == 1                                               # no change: no clips remade


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_refresh_loop_backs_off_while_off_the_wanted_voice():
    clock, runs = Clock(), []
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (LILY, "eleven_flash_v2_5")

    def once(cfg, key, voice, ctx):
        runs.append(clock.t)
        return (LILY, "eleven_flash_v2_5"), (LILY, "eleven_flash_v2_5")
    A.voice_refresh_loop(V4, Ctx(), KEY, "grace", sleep=clock.sleep, now=clock, rounds=60 * 3, once=once)
    assert runs[:3] == [600.0, 1800.0, 4200.0]                            # 10 min, then 20, then 40 (to 2 h at most)


def test_refresh_loop_is_quiet_on_the_wanted_voice_until_asked():
    clock, runs, ctx = Clock(), [], Ctx()
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (GRACE, "eleven_v4_turbo")

    def once(cfg, key, voice, c):
        runs.append(clock.t)
        return (GRACE, "eleven_v4_turbo"), (GRACE, "eleven_v4_turbo")

    def sleep(s):
        clock.sleep(s)
        if clock.t == 1800:
            ctx.db.kv[A.KV_RERESOLVE] = "1734430000"                       # the diag module asked
    A.voice_refresh_loop(V4, ctx, KEY, "grace", sleep=sleep, now=clock, rounds=60, once=once)
    assert runs == [1800.0] and ctx.db.kv[A.KV_RERESOLVE] == ""            # once, and the flag cleared


def test_refresh_loop_never_dies():
    clock, n = Clock(), []
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (LILY, "eleven_flash_v2_5")

    def once(*a):
        n.append(1)
        raise RuntimeError("network")
    A.voice_refresh_loop({**V4, "reresolve_s": 60}, Ctx(), KEY, "grace", sleep=clock.sleep, now=clock, rounds=5,
                         once=once)
    assert len(n) >= 2


def test_prewarm_in_tests_does_not_start_the_loop(monkeypatch):
    started = []
    monkeypatch.setattr(A, "eleven_resolved", lambda *a, **kw: (GRACE, "eleven_v4_turbo"))
    monkeypatch.setattr(A, "voice_refresh_loop", lambda *a, **kw: started.append(1))
    monkeypatch.setattr(N, "tts_choice", lambda cfg, env=None: {"provider": "elevenlabs", "key_env": "X",
                                                                "voice": "grace"})
    A.prewarm_voice(V4, Ctx(), start=lambda fn: fn())
    assert started == []


# ------------------------------------------------------------------------------------------ the diag module
def test_reresolve_report_sets_the_flag_and_prints_the_pick():
    from leadbot.voice import reresolve as R
    ctx = Ctx()
    ctx.db.kv[A.KV_RESOLVED] = json.dumps({"want": f"{GRACE}|eleven_v4_turbo", "voice": ALICE, "model":
                                           "eleven_flash_v2_5", "how": "spoken check (websocket)",
                                           "transport": "websocket", "at": 1000})
    out = R.report(ctx, now=lambda: 1000 + 600)
    assert ctx.db.kv[R.KV_RERESOLVE] == "1600" and R.KV_RERESOLVE == A.KV_RERESOLVE
    assert R.KV_RESOLVED == A.KV_RESOLVED
    assert "requested" in out and "alice on eleven_flash_v2_5" in out and "10 min ago" in out
    assert "wanted: grace on eleven_v4_turbo" in out and "sk_" not in out
    assert "not resolved yet" in R.report(Ctx())


def test_reresolve_report_lines_pass_the_diag_filter():
    from leadbot.voice import reresolve as R
    ctx = Ctx()
    ctx.db.kv[A.KV_RESOLVED] = json.dumps({"want": f"{GRACE}|eleven_v4_turbo", "voice": GRACE, "model":
                                           "eleven_v4_turbo", "how": "spoken check (text-to-dialogue websocket)",
                                           "transport": "dialogue", "at": 1000})
    for line in R.report(ctx, now=lambda: 1060).splitlines():
        assert len(line) <= 120 and KEY not in line


def test_updater_allows_the_module_with_report_only():
    from deploy.updater import core
    m = core.MODULES["voice.reresolve"]
    assert m["flags"] == {"--report": None} and not m["pos"]
