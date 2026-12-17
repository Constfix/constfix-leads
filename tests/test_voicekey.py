"""VOICE-KEY 17 Dec (Ray's 11:13 test sounded robotic): his ElevenLabs key can make speech but can't read voices or
models (HTTP 401 missing_permissions), so the old check fell back to Lily on Flash. Now each voice + model is checked
by speaking: Grace on v4 Turbo -> Grace on Flash. VOICE-LOCK (Ray 12:52): never Alice or Lily instead - her voice can't
speak -> no calls, Ray told."""
import json

import pytest

from leadbot.voice import agent as A
from leadbot.voice import naturalness as N

GRACE, ALICE, LILY = (N.ELEVENLABS_VOICES[n] for n in ("grace", "alice", "lily"))
V4 = {"elevenlabs_model": "eleven_v4_turbo", "elevenlabs_voice": "grace"}
KEY = "sk_scoped_never_logged"


@pytest.fixture(autouse=True)
def _fresh():
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
                 A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()
    yield
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
                 A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()


class ScopedAPI:
    """A speech-only key: every read is 401 missing_permissions."""

    def __init__(self):
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(("GET", path))
        return 401, {"detail": {"status": "missing_permissions", "message": "needs voices_read"}}

    def post(self, path, body):
        self.calls.append(("POST", path))
        return 401, {"detail": {"status": "missing_permissions"}}


class KV:
    def __init__(self):
        self.kv, self.queued, self.events = {}, [], []

    def kv_get(self, k):
        return self.kv.get(k)

    def kv_set(self, k, v):
        self.kv[k] = v

    def queue_for_ray(self, kind, title, detail=None, **kw):
        self.queued.append((kind, title, detail))
        return 1

    def log_event(self, *a, **kw):
        self.events.append(a)


class FakeSwitcher:
    """Pipecat's ServiceSwitcher stand-in (V4-TTD): keeps the services and the strategy's event handlers."""

    def __init__(self, services, strategy_type=None):
        self.services, self.handlers = services, {}
        self.strategy = self

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


class Ctx:
    def __init__(self):
        self.db = KV()


def inline(fn):
    return fn()


def speaks(ok_pairs):
    seen = []

    def probe(key, vid, model, vs):
        seen.append((vid, model))
        assert key == KEY and vs["stability"] == 0.4
        return ((True, "audio") if (vid, model) in ok_pairs else (False, "voice_not_found"))
    return probe, seen


NO_HTTP = lambda *a: (False, "HTTP 404 voice_not_found")             # noqa: E731


def test_grace_on_v4_when_the_key_can_speak_with_her(caplog):
    caplog.set_level("INFO")
    probe, seen = speaks({(GRACE, "eleven_v4_turbo")})
    ctx = Ctx()
    got = A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, spawn=inline, probe=probe)
    assert got == (GRACE, "eleven_v4_turbo") and seen == [(GRACE, "eleven_v4_turbo")]
    saved = json.loads(ctx.db.kv[A.KV_RESOLVED])
    assert saved["voice"] == GRACE and saved["model"] == "eleven_v4_turbo" and "spoken" in saved["how"]
    assert not ctx.db.queued                                          # Grace works: nothing for Ray to change
    # the next call: at once, no API read, no probe
    api2 = ScopedAPI()
    assert A.eleven_pick(V4, KEY, "grace", api=api2, ctx=ctx, probe=probe) == (GRACE, "eleven_v4_turbo")
    assert all(c == ("GET", "/v1/voices/" + GRACE) for c in api2.calls) and len(seen) == 1   # only the rights re-check
    assert KEY not in caplog.text


def test_grace_on_flash_when_v4_is_refused():
    probe, seen = speaks({(GRACE, "eleven_flash_v2_5")})
    got = A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=Ctx(), spawn=inline, probe=probe, )
    assert got == (GRACE, "eleven_flash_v2_5")
    assert seen == [(GRACE, "eleven_v4_turbo"), (GRACE, "eleven_flash_v2_5")]


def test_never_alice_when_grace_is_not_usable_and_ray_is_told_what_to_change(caplog):
    caplog.set_level("INFO")
    probe, seen = speaks({(ALICE, "eleven_v4_turbo")})                # Alice WOULD speak: she is never tried
    ctx = Ctx()
    A._mark_scoped()                                                  # the key is speech-only (its reads were 401)
    got = A.scoped_pick(V4, KEY, GRACE, "eleven_v4_turbo", ctx=ctx, spawn=inline, probe=probe, hprobe=NO_HTTP)
    assert got == (GRACE, "eleven_flash_v2_5")                        # VOICE-LOCK: her voice (nominal), no calls
    assert seen == [(GRACE, "eleven_v4_turbo"), (GRACE, "eleven_flash_v2_5")]
    assert "voice.unavailable" in ctx.db.kv and "voice.locked" not in ctx.db.kv
    kinds = [q[0] for q in ctx.db.queued]
    assert kinds == ["voice_unavailable", "voice_key"]
    perm = ctx.db.queued[1][2]
    assert "Voices" in perm and "Models" in perm
    assert "Read + Write" in caplog.text and KEY not in caplog.text
    A._RESOLVED.clear()                                               # a restart the same day: not asked twice
    A.scoped_pick(V4, KEY, GRACE, "eleven_v4_turbo", ctx=Ctx(), spawn=inline, probe=probe, hprobe=NO_HTTP)
    ctx2 = ctx
    A._RESOLVED.clear()
    ctx2.db.kv.pop(A.KV_RESOLVED, None)
    A.scoped_pick(V4, KEY, GRACE, "eleven_v4_turbo", ctx=ctx2, spawn=inline, probe=probe, hprobe=NO_HTTP)
    assert len(ctx2.db.queued) == 2                                   # not asked twice; the alert once an hour


def test_nothing_speaks_means_no_calls_never_lily():
    from leadbot.voice.voicelock import gate_why
    probe, _ = speaks(set())
    ctx = Ctx()
    got = A.scoped_pick(V4, KEY, GRACE, "eleven_v4_turbo", ctx=ctx, spawn=inline, probe=probe, hprobe=NO_HTTP)
    assert got == (GRACE, "eleven_flash_v2_5") and got[0] != LILY
    assert gate_why(ctx).startswith("Sarah's voice unavailable")


def test_a_call_never_waits_for_the_chain_and_uses_the_last_good_pair():
    started = []
    probe, seen = speaks({(GRACE, "eleven_v4_turbo")})
    ctx = Ctx()
    A._mark_scoped()
    got = A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, spawn=started.append, probe=probe)
    assert got == (GRACE, "eleven_flash_v2_5") and len(started) == 1 and seen == []   # her voice; check in background
    A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, spawn=started.append, probe=probe)
    assert len(started) == 1                                          # one chain at a time
    started[0]()                                                      # the background run finishes
    assert A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, probe=probe) == (GRACE, "eleven_v4_turbo")


def test_a_restart_uses_the_saved_pair_without_speaking_again():
    ctx = Ctx()
    ctx.db.kv[A.KV_RESOLVED] = json.dumps({"want": f"{GRACE}|eleven_v4_turbo", "voice": GRACE,
                                           "model": "eleven_v4_turbo", "how": "spoken check (websocket)", "at": 1})
    A._mark_scoped()
    boom = lambda *a: (_ for _ in ()).throw(AssertionError("no probe after a saved pair"))   # noqa: E731
    assert A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, probe=boom) == (GRACE, "eleven_v4_turbo")


def test_a_saved_pair_for_another_voice_is_not_used():
    ctx = Ctx()
    ctx.db.kv[A.KV_RESOLVED] = json.dumps({"want": f"{ALICE}|eleven_flash_v2_5", "voice": ALICE,
                                           "model": "eleven_flash_v2_5", "how": "x", "at": 1})
    assert A._kv_resolved(ctx, GRACE, "eleven_v4_turbo") is None


def test_models_list_401_checks_the_model_by_speaking():
    A._MODEL_PENDING.clear()
    seen = []

    def probe(key, vid, model, vs):
        seen.append((vid, model))
        return True, "audio"
    api = ScopedAPI()
    assert A.verify_model(api, KEY, LILY, "eleven_v4_turbo", {"stability": 0.4}, probe=probe) is True
    assert seen == [(LILY, "eleven_v4_turbo")] and A._SCOPED.get("key")


def test_http_check_only_stands_in_when_the_websocket_library_is_missing():
    flash = {"elevenlabs_model": "eleven_flash_v2_5", "elevenlabs_voice": "grace"}
    ctx = Ctx()
    got = A.scoped_pick(flash, KEY, GRACE, "eleven_flash_v2_5", ctx=ctx, spawn=inline,
                        probe=lambda *a: (False, "ImportError: websockets"), hprobe=lambda *a: (True, "audio"))
    assert got == (GRACE, "eleven_flash_v2_5") and "http" in json.loads(ctx.db.kv[A.KV_RESOLVED])["how"]
    A._RESOLVED.clear()
    ctx2 = Ctx()
    got = A.scoped_pick(flash, KEY, GRACE, "eleven_flash_v2_5", ctx=ctx2, spawn=inline,
                        probe=lambda *a: (False, "ConnectionClosedError: voice_not_found"),
                        hprobe=lambda *a: (True, "audio"))
    assert got == (GRACE, "eleven_flash_v2_5") and "voice.unavailable" in ctx2.db.kv   # websocket: no voice, no calls
    A._RESOLVED.clear()                                                   # V4-TTD: v4 never stands in over http
    got = A.scoped_pick(V4, KEY, GRACE, "eleven_v4_turbo", ctx=Ctx(), spawn=inline,
                        probe=lambda *a: (False, "ImportError: websockets"), hprobe=lambda *a: (True, "audio"))
    assert got[1] == "eleven_flash_v2_5"


def test_emotion_tags_follow_the_resolved_model():
    class FakeEleven:
        class Settings:
            def __init__(self, **kw):
                self.kw = kw

        def __init__(self, api_key, sample_rate, settings, text_transforms=None):
            self.settings, self.text_transforms = settings, text_transforms
    probe, _ = speaks({(GRACE, "eleven_flash_v2_5")})
    tts = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeEleven, api=ScopedAPI(), ctx=Ctx(), spawn=inline, probe=probe)
    assert tts.settings.kw["voice"] == GRACE and tts.settings.kw["model"] == "eleven_flash_v2_5"
    assert tts.leadbot_voice.can_tag is False                         # Flash reads tags out: none
    A._RESOLVED.clear()
    A._SCOPED.clear()
    probe, _ = speaks({(GRACE, "eleven_v4_turbo")})
    tts = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeEleven, api=ScopedAPI(), ctx=Ctx(), spawn=inline, probe=probe,
                           dcls=FakeEleven, switcher=(FakeSwitcher, object))      # V4-TTD: v4 on Text to Dialogue
    assert tts.leadbot_dialogue.settings.kw["model"] == "eleven_v4_turbo" and tts.leadbot_voice.can_tag is True
    assert tts.leadbot_flash.settings.kw == {"voice": GRACE, "model": "eleven_flash_v2_5", **{
        k: v for k, v in tts.leadbot_flash.settings.kw.items() if k not in ("voice", "model")}}


# ---------------------------------------------------------------- coordinator 11:22: a 401 is never final
def test_a_speech_only_key_is_read_again_after_ten_minutes_then_grace_is_added_the_usual_way():
    t = [1_000_000.0]
    clock = lambda: t[0]                                              # noqa: E731
    probe, _ = speaks({(ALICE, "eleven_flash_v2_5")})
    ctx = Ctx()
    got = A.eleven_pick(V4, KEY, "grace", api=ScopedAPI(), ctx=ctx, spawn=inline, probe=probe, now=clock)
    assert got == (GRACE, "eleven_flash_v2_5") and A._SCOPED.get("key")   # VOICE-LOCK: never Alice
    t[0] += A.SCOPED_RECHECK_S + 1                                    # Ray widened the key meanwhile
    ctx.db.kv.pop(A.KV_RESOLVED, None)

    class Widened:
        calls = []

        def get(self, path, params=None):
            self.calls.append(path)
            return (404, {"detail": {"status": "voice_not_found"}}) if path.startswith("/v1/voices/") else (200, [])

        def post(self, path, body):
            return 500, None
    added = []
    got = A.eleven_pick(V4, KEY, "grace", api=Widened(), ctx=ctx, spawn=added.append, probe=probe, now=clock)
    assert not A._SCOPED and got[0] == GRACE and len(added) == 2      # normal path: Grace added + v4 checked, in background


def test_each_call_start_rechecks_the_key_in_the_background():
    A._mark_scoped()
    jobs = []

    class Now200:
        def get(self, path, params=None):
            return 200, {"voice_id": GRACE}
    A._RESOLVED[(GRACE, "eleven_v4_turbo")] = (LILY, "eleven_flash_v2_5")
    A._recheck_scoped(Now200(), GRACE, spawn=jobs.append)
    A._recheck_scoped(Now200(), GRACE, spawn=jobs.append)             # at most one at a time / a minute
    assert len(jobs) == 1
    jobs[0]()
    assert not A._SCOPED and not A._RESOLVED                          # the next call takes the normal path


def test_the_missing_permission_is_named_never_the_key(caplog):
    caplog.set_level("INFO")

    class Named:
        def get(self, path, params=None):
            return 401, {"detail": {"status": "missing_permissions",
                                    "message": "The API key you used is missing the permission voices_read to "
                                               "execute this operation."}}
    assert A._usable_voice(Named(), GRACE) is A.SCOPED
    assert "missing permission voices_read" in caplog.text and KEY not in caplog.text
    assert A.eleven_missing({"detail": "nothing"}) == ""


def test_metrics_say_what_really_spoke_and_why():
    class FakeEleven:
        class Settings:
            def __init__(self, **kw):
                self.kw = kw

        def __init__(self, api_key, sample_rate, settings, text_transforms=None):
            self.settings, self.text_transforms = settings, text_transforms
    probe, _ = speaks(set())                                          # nothing speaks: still her voice (no calls start)
    tts = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeEleven, api=ScopedAPI(), ctx=Ctx(), spawn=inline, probe=probe)
    m = A.voice_metrics({"tts": tts})
    assert m["tts_model"] == "eleven_flash_v2_5" and m["tts_voice"] == "grace"
    assert "spoken check" in m["tts_fallback"] and KEY not in m["tts_fallback"]
    A._RESOLVED.clear()
    A._SCOPED.clear()
    A._WHY.clear()
    probe, _ = speaks({(GRACE, "eleven_v4_turbo")})
    tts = A.elevenlabs_tts(V4, KEY, "grace", cls=FakeEleven, api=ScopedAPI(), ctx=Ctx(), spawn=inline, probe=probe,
                           dcls=FakeEleven, switcher=(FakeSwitcher, object))
    m = A.voice_metrics({"tts": tts})
    assert m["tts_voice"] == "grace" and m["tts_model"] == "eleven_v4_turbo" and "tts_fallback" not in m
