"""VOICE-V4 17 Dec (release 1601 start-up, 12:06 UK): v4 Turbo refused on the websocket (HTTP 400), every ack clip
failed with a bare 'HTTPStatusError', and the STT benchmark had no sample. Now: a voice is used only once it has
spoken, clip failures say ElevenLabs' status + code (never the key), a refused tagged clip is made plain, the STT
benchmark gets its own phrase, and a voice add that got no answer is retried after 10 minutes."""
import logging
from types import SimpleNamespace

import pytest

from leadbot.voice import agent as A
from leadbot.voice import naturalness as N

ENV = {"ELEVENLABS_API_KEY": "sk_v4_never_logged"}
PCM = b"\x00\x00" * 800 + b"\x10\x27" * 4000 + b"\x00\x00" * 800


@pytest.fixture(autouse=True)
def _fresh():
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
                 A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()
    yield
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
                 A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()


def test_a_refused_clip_says_elevenlabs_status_and_code_never_the_key(tmp_path, caplog):
    def fetch(text):
        raise A.ElevenRefused(402, "paid_plan_required")
    with caplog.at_level(logging.WARNING, logger="leadbot.voice.agent"):
        clips = A.ack_clips({}, fetch=fetch, cache_dir=str(tmp_path), env=ENV)
    assert clips == {}
    assert "HTTP 402 paid_plan_required" in caplog.text and "sk_v4_never_logged" not in caplog.text


def test_a_tagged_clip_that_is_refused_is_made_plain(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(N, "ack_tts_text", lambda text, model, cfg=None: "[warmly] " + text)

    def fetch(text):
        asked.append(text)
        if text.startswith("["):
            raise A.ElevenRefused(400, "invalid_text")
        return PCM
    clips = A.ack_clips({"ack_okay_clip": True}, fetch=fetch, cache_dir=str(tmp_path), env=ENV)   # SARAH-ACKS 7/
    assert set(clips) == {*A.ACK_PHRASES, A.HOLD_PHRASE}
    assert "[warmly] Okay." in asked and "Okay." in asked          # SARAH-ACKS 7/: 'Okay.' replaced 'Got it.' 


def test_the_stt_benchmark_gets_its_own_phrase_when_there_are_no_clips(tmp_path):
    made = []

    def fetch(text):
        made.append(text)
        return PCM * 4
    pcm = A.bench_clip({}, fetch=fetch, cache_dir=str(tmp_path), env=ENV)
    assert pcm and made == [A.BENCH_PHRASE]
    assert A.bench_clip({}, fetch=fetch, cache_dir=str(tmp_path), env=ENV) == pcm and len(made) == 1   # kept on disk
    audio = A._bench_audio({"bench": pcm})
    assert audio is not None and len(audio) == 3 * 16000


def test_stt_autoselect_uses_the_phrase_when_no_clips(monkeypatch):
    A._ACKS.clear()
    monkeypatch.setattr(A, "bench_clip", lambda cfg: PCM * 4)
    loaded = []

    class Model:
        def transcribe(self, audio):
            return [], None
    got = A.stt_autoselect({}, load=lambda n: loaded.append(n) or Model(), candidates=("small.en", "base.en"),
                           budget_ms=10_000)
    assert got == "small.en" and loaded == ["small.en"]


def test_a_voice_add_with_no_answer_is_tried_again_after_ten_minutes():
    class Down:
        def __init__(self):
            self.calls = 0

        def get(self, path, params=None, timeout=None):
            self.calls += 1
            return 0, None                                           # timeout / network: no answer

        def post(self, path, body, timeout=None):
            return 0, None

    class DB:
        def __init__(self):
            self.kv, self.events = {}, []

        def kv_get(self, k, d=None):
            return self.kv.get(k, d)

        def kv_set(self, k, v):
            self.kv[k] = v

        def log_event(self, *a, **k):
            self.events.append(a)
    api, ctx, grace = Down(), SimpleNamespace(db=DB()), N.ELEVENLABS_VOICES["grace"]
    assert A.add_library_voice(api, grace, ctx, now=lambda: 1_000_000.0) is None
    assert A.add_library_voice(api, grace, ctx, now=lambda: 1_000_000.0 + 60) is None and api.calls == 1
    A._ELEVEN_ADD_TRIED.clear()                                       # a restart: the kv note decides
    A.add_library_voice(api, grace, ctx, now=lambda: 1_000_000.0 + A.ADD_RETRY_NET_S + 1)
    assert api.calls == 2                                             # 10 minutes on: tried again (not tomorrow)


def test_the_add_calls_get_a_longer_timeout():
    seen = []

    class Api:
        def get(self, path, params=None, timeout=None):
            seen.append(("GET", timeout))
            return 200, {"voices": []}

        def post(self, path, body, timeout=None):
            seen.append(("POST", timeout))
            return 200, {}
    A.add_library_voice(Api(), N.ELEVENLABS_VOICES["grace"], None, now=lambda: 5.0)
    assert seen and all(t == A.ADD_TIMEOUT_S for _m, t in seen)


def test_the_resolved_pair_records_its_transport():
    import json

    class DB:
        def __init__(self):
            self.kv = {}

        def kv_get(self, k, d=None):
            return self.kv.get(k, d)

        def kv_set(self, k, v):
            self.kv[k] = v
    ctx = SimpleNamespace(db=DB())
    grace = N.ELEVENLABS_VOICES["grace"]
    A.resolve_chain({"elevenlabs_model": "eleven_flash_v2_5"}, "k", grace, "eleven_flash_v2_5", ctx,
                    probe=lambda *a: (True, "audio"), hprobe=lambda *a: (True, "audio"))
    d = json.loads(ctx.db.kv[A.KV_RESOLVED])
    assert d["voice"] == grace and d["transport"] == "websocket"
