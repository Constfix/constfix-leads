"""VOICE-DESIGN 17 Dec (Ray 12:34: 'use all the $11 plan features that make us more human'): /designvoices makes one
phone-simulated preview for each of three Voice Design prompts and sends them to Ray; /voice design-X saves only the
one he picks and makes Sarah try it first. Stand-ins only: nothing reaches ElevenLabs or Telegram; the key never shows."""
import base64
import json
import math
import struct
import wave
import io

import pytest

from leadbot.voice import design as D
from leadbot.voice import phone_sim as P

KEY = "sk_TESTKEY_never_shown"


def tone(freq, secs=0.5, rate=16000, amp=8000):
    n = int(secs * rate)
    return struct.pack(f"<{n}h", *[int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)])


def wav_samples(data):
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 8000 and w.getnchannels() == 1 and w.getsampwidth() == 2
        raw = w.readframes(w.getnframes())
    return struct.unpack(f"<{len(raw) // 2}h", raw)


def rms(xs):
    xs = xs[len(xs) // 4:]                               # past the filters' settling
    return math.sqrt(sum(x * x for x in xs) / max(1, len(xs)))


# ---------------------------------------------------------------- phone simulation
def test_phone_sim_keeps_the_speech_band_and_cuts_what_a_phone_line_cuts():
    mid = rms(wav_samples(P.phone_wav(tone(1000), 16000)))
    low = rms(wav_samples(P.phone_wav(tone(80), 16000)))
    high = rms(wav_samples(P.phone_wav(tone(6000), 16000)))
    assert mid > 3000                                    # 1 kHz passes (about 5600 rms in)
    assert low < mid / 4 and high < mid / 8              # below 300 Hz / above 3.4 kHz: mostly gone
    assert len(wav_samples(P.phone_wav(tone(1000, 1.0), 16000))) == 8000      # 1 s at 8 kHz


def test_mulaw_round_trip_is_close_but_lossy():
    xs = [0, 100, -100, 1000, -12000, 32000]
    back = P.ulaw_roundtrip(xs)
    for a, b in zip(xs, back):
        assert abs(a - b) <= max(16, abs(a) * 0.07)
    assert back != xs                                    # it is the real 8-bit companding, not a copy


# ---------------------------------------------------------------- stand-in ElevenLabs
class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class FakeEleven:
    """Records every request; answers design with one PCM (or mp3) preview per prompt, create with a voice id."""

    def __init__(self, design_status=200, pcm=True, refuse_pcm=False):
        self.calls, self.design_status, self.pcm, self.refuse_pcm = [], design_status, pcm, refuse_pcm

    def post(self, url, params=None, headers=None, json=None):
        self.calls.append((url, params or {}, json or {}))
        assert headers == {"xi-api-key": KEY}
        if url.endswith("/v1/text-to-voice/design"):
            if self.design_status != 200:
                return Resp(self.design_status, {"detail": {"status": "payment_required"}})
            if self.refuse_pcm and (params or {}).get("output_format"):
                return Resp(422, {"detail": {"status": "invalid_output_format"}})
            n = len([c for c in self.calls if c[0].endswith("/design")])
            pcm = (params or {}).get("output_format") == "pcm_16000"
            audio = tone(440, 0.3) if pcm else b"ID3fake-mp3"
            return Resp(200, {"previews": [{"generated_voice_id": f"gen{n}", "audio_base_64":
                                            base64.b64encode(audio).decode(), "media_type": "audio/pcm" if pcm
                                            else "audio/mpeg"}] * 3, "text": D.PREVIEW_TEXT})
        if url.endswith("/v1/text-to-voice"):
            return Resp(200, {"voice_id": "designed-voice-1"})
        return Resp(404)

    def close(self):
        pass


class FakeN:
    def __init__(self):
        self.sent = []

    def send_audio(self, path, caption=""):
        self.sent.append((path, caption))
        return True


@pytest.fixture
def dctx(ctx, monkeypatch):
    monkeypatch.setattr(D, "api_key", lambda c: KEY)
    return ctx


def test_three_previews_one_each_phone_simulated_and_nothing_saved(dctx, caplog):
    el, n = FakeEleven(), FakeN()
    out = D.design_previews(dctx, n, client=el, now=lambda: 1_000_000)
    designs = [c for c in el.calls if c[0].endswith("/design")]
    assert len(designs) == 3 and not [c for c in el.calls if c[0].endswith("/v1/text-to-voice")]   # nothing saved
    assert [c[2]["voice_description"] for c in designs] == [D.PROMPTS[x] for x in "ABC"]
    assert all(c[2]["text"] == D.PREVIEW_TEXT and c[2]["model_id"] == "eleven_ttv_v4" and c[1] ==
               {"output_format": "pcm_16000"} for c in designs)
    assert [p.endswith(f"design {x} (phone).wav") for x, (p, _) in zip("ABC", n.sent)] == [True] * 3
    assert all("/voice design-" in cap and "phone line" in cap for _, cap in n.sent)
    with open(n.sent[0][0], "rb") as fh:
        assert wav_samples(fh.read())                    # a real 8 kHz WAV
    kept = json.loads(dctx.db.kv_get(D.KV_PREVIEWS))
    assert {k: v["gid"] for k, v in kept.items()} == {"A": "gen1", "B": "gen2", "C": "gen3"}
    assert dctx.db.kv_get(D.KV_DESIGNED) is None
    assert "Nothing is saved" in out and KEY not in out and KEY not in caplog.text
    # at most once every 30 min
    again = D.design_previews(dctx, n, client=el, now=lambda: 1_000_000 + 600)
    assert "once every 30 min" in again and len([c for c in el.calls if c[0].endswith("/design")]) == 3


def test_pcm_refused_falls_back_to_mp3_sent_as_is(dctx):
    el, n = FakeEleven(refuse_pcm=True), FakeN()
    D.design_previews(dctx, n, client=el, now=lambda: 2_000_000)
    assert len(n.sent) == 3 and all(p.endswith(".mp3") and "not phone-simulated" in cap for p, cap in n.sent)
    assert len([c for c in el.calls if c[0].endswith("/design")]) == 4      # PCM asked once only, then mp3


def test_a_plan_refusal_stops_at_once_and_says_why(dctx):
    el, n = FakeEleven(design_status=402), FakeN()
    out = D.design_previews(dctx, n, client=el, now=lambda: 3_000_000)
    assert not n.sent and "payment_required" in out and len(el.calls) == 3      # one try per prompt, no retries
    assert dctx.db.kv_get(D.KV_PREVIEWS) is None


def test_no_key_no_request(ctx, monkeypatch):
    monkeypatch.setattr(D, "api_key", lambda c: "")
    el = FakeEleven()
    assert "No ElevenLabs key" in D.design_previews(ctx, FakeN(), client=el)
    assert not el.calls


# ---------------------------------------------------------------- saving the one Ray picks
def test_save_only_the_chosen_design_and_flag_a_recheck(dctx):
    el = FakeEleven()
    D.design_previews(dctx, FakeN(), client=el, now=lambda: 4_000_000)
    out = D.save_design(dctx, "b", client=el, now=lambda: 4_000_100)   # VOICE-LOCK: no confirm -> nothing saved
    assert "this changes Sarah's voice for good" in out and "/voice design-B confirm" in out
    assert not [c for c in el.calls if c[0].endswith("/v1/text-to-voice")] and dctx.db.kv_get("voice.locked") is None
    out = D.save_design(dctx, "b confirm", client=el, now=lambda: 4_000_100)
    create = [c for c in el.calls if c[0].endswith("/v1/text-to-voice")]
    assert len(create) == 1
    body = create[0][2]
    assert body["generated_voice_id"] == "gen2" and body["voice_name"] == D.VOICE_NAME
    assert body["voice_description"] == D.PROMPTS["B"] and sorted(body["played_not_selected_voice_ids"]) == ["gen1",
                                                                                                          "gen3"]
    assert dctx.db.kv_get(D.KV_DESIGNED) == "designed-voice-1" and dctx.db.kv_get(D.KV_RERESOLVE) == "4000100"
    assert "Design B saved" in out and "for good" in out and KEY not in out
    import json
    lock = json.loads(dctx.db.kv_get("voice.locked"))
    assert lock["voice_id"] == "designed-voice-1" and lock["by"] == "Ray (/voice design-B confirm)"


def test_save_needs_a_recent_preview_and_a_real_letter(dctx):
    el = FakeEleven()
    assert "Use /voice design-A" in D.save_design(dctx, "x", client=el)
    assert "send /designvoices first" in D.save_design(dctx, "A", client=el)
    D.design_previews(dctx, FakeN(), client=el, now=lambda: 5_000_000)
    assert "send /designvoices first" in D.save_design(dctx, "A", client=el, now=lambda: 5_000_000 + 25 * 3600)
    assert not [c for c in el.calls if c[0].endswith("/v1/text-to-voice")]


# ---------------------------------------------------------------- the voice agent tries the design first
def test_only_a_confirmed_design_is_checked_never_one_merely_saved(ctx):
    """VOICE-LOCK: a design saved before the lock (kv voice.designed_id) is never tried by itself; once Ray confirmed
    it (kv voice.locked) it is the ONLY voice the spoken check tries."""
    import json

    from leadbot.voice import agent as A
    from leadbot.voice.naturalness import ELEVENLABS_VOICES
    grace = ELEVENLABS_VOICES.get("grace") or "LZAcK8Cx5QjdQhfBsJQZ"
    assert A._chain({}, grace, "eleven_flash_v2_5") == [(grace, "eleven_flash_v2_5")]
    ctx.db.kv_set(A.KV_DESIGNED, "designed-voice-1")
    tried = []

    def probe(key, vid, m, vs):
        tried.append(vid)
        return True, "audio"
    A._RESOLVED.clear()
    A._CHAIN_PENDING.clear()
    got = A.resolve_chain({}, KEY, grace, "eleven_flash_v2_5", ctx=ctx, probe=probe, hprobe=probe, now=lambda: 10)
    assert got == (grace, "eleven_flash_v2_5") and tried == [grace]   # Grace, then locked as Sarah's voice
    assert json.loads(ctx.db.kv_get("voice.locked"))["voice_id"] == grace
    ctx.db.kv_set("voice.locked", json.dumps({"voice_id": "designed-voice-1", "name": "Sarah (Design A)", "since": 1,
                                              "by": "Ray (/voice design-A confirm)"}))
    tried.clear()
    got = A.resolve_chain({}, KEY, "designed-voice-1", "eleven_flash_v2_5", ctx=ctx, probe=probe, hprobe=probe,
                          now=lambda: 20)
    assert got == ("designed-voice-1", "eleven_flash_v2_5") and tried == ["designed-voice-1"]


def test_a_newer_reresolve_flag_reruns_the_check_without_a_restart(ctx):
    from leadbot.voice import agent as A
    want, model = "LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5"
    A._RESOLVED.clear()
    A._CHAIN_PENDING.clear()
    A._RESOLVED_AT.clear()
    A._RESOLVED[(want, model)] = (want, "eleven_v4_turbo")
    A._RESOLVED_AT[(want, model)] = 100
    runs = []

    def spawn(fn):
        runs.append(1)
        return (want, model)
    assert A.scoped_pick({}, KEY, want, model, ctx=ctx, spawn=spawn) == (want, "eleven_v4_turbo")   # no flag: cached
    ctx.db.kv_set(A.KV_RERESOLVE, "200")
    assert A.scoped_pick({}, KEY, want, model, ctx=ctx, spawn=spawn) == (want, model)
    assert runs == [1]
    A._RESOLVED[(want, model)] = ("alice-id", model)                # VOICE-LOCK: a remembered OTHER voice is ignored
    A._CHAIN_PENDING.clear()
    assert A.scoped_pick({}, KEY, want, model, ctx=ctx, spawn=spawn) == (want, model) and runs == [1, 1]


# ---------------------------------------------------------------- Ray's commands
def test_ray_commands_route_to_design_and_save(ctx, monkeypatch):
    from leadbot.telegram_bot import HELP, TelegramBot
    assert "/designvoices" in HELP and "/voice design-A" in HELP
    seen = []
    monkeypatch.setattr(D, "design_previews", lambda c, n: seen.append("design") or "made")
    monkeypatch.setattr(D, "save_design", lambda c, letter: seen.append(letter) or "saved")   # 'C confirm' parsed there

    class N:
        db = ctx.db
        owner = 111

        def __init__(self):
            self.sent = []

        def send(self, text, **kw):
            self.sent.append(text)

        def alert(self, text, **kw):
            self.sent.append(text)
    n = N()
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", "111")
    b = TelegramBot(ctx, n, claim_code="x")
    b.handle_command("/designvoices")
    b.handle_command("/voice design-C")
    assert seen == ["design", "C"]
