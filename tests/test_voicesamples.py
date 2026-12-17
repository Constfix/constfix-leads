"""VOICE-SAMPLES 17 Dec 2026: /voices sends Ray (only Ray) phone-line samples of Sarah in each voice + model his
ElevenLabs key can use; /voice <name> picks one (kv, read by calls.cfg). Stand-ins only: no ElevenLabs, no Telegram,
no key ever in a message, a log or a file name."""
import math
import struct
from pathlib import Path

import pytest

from leadbot.voice import samples as S
from leadbot.voice.agent import ElevenRefused
from leadbot.voice.calls import cfg as voice_cfg

KEY = "sk_TESTKEY_never_shown"


def tone(freq: float, secs: float = 0.5, rate: int = 16000, amp: int = 12000) -> bytes:
    n = int(rate * secs)
    return struct.pack(f"<{n}h", *(int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


def rms(pcm: bytes) -> float:
    n = len(pcm) // 2
    v = struct.unpack(f"<{n}h", pcm[:n * 2])[n // 4:]           # skip the filters' settling
    return math.sqrt(sum(x * x for x in v) / max(1, len(v)))


# ---------------------------------------------------------------- the phone line
def test_phone_line_keeps_speech_band_and_cuts_rumble_and_hiss():
    mid, low, high = (rms(S.phone_line(tone(f))) for f in (1000, 80, 7000))
    assert mid > 0.8 * rms(tone(1000))                           # 1 kHz: through (mu-law adds a little noise)
    assert low < 0.25 * mid and high < 0.25 * mid                # 80 Hz rumble and 7 kHz hiss: cut
    out = S.phone_line(tone(1000, secs=1.0))
    assert len(out) == 8000 * 2                                  # 8 kHz, 16-bit


def test_mu_law_round_trip_is_close_and_signed():
    for v in (0, 100, -100, 5000, -5000, 32000, -32000):
        back = S.ulaw_decode(S.ulaw_encode(v))
        assert (back >= 0) == (v >= 0) or v == 0
        assert abs(back - v) <= max(16, abs(v) * 0.07), (v, back)


def test_wav_is_8k_mono_16bit():
    import io
    import wave
    w = wave.open(io.BytesIO(S.wav8k(b"\x00\x00" * 800)))
    assert (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()) == (8000, 1, 2, 800)


# ---------------------------------------------------------------- the variants
LABELS = ["Grace · Flash · phone", "Grace · v4 · phone", "Lucy · Flash · phone", "Georgia K · Flash · phone",
          "Amelia · Flash · phone", "Alice · Flash · phone"]


def test_the_ab_lineup_grace_on_flash_and_v4_then_lucy_georgia_amelia_alice_on_flash(ctx):
    from leadbot.voice.naturalness import ELEVENLABS_VOICES as V
    v = S.variants(ctx)
    assert [x[0] for x in v] == LABELS
    assert [x[2] for x in v] == ["eleven_flash_v2_5", "eleven_v4_turbo"] + ["eleven_flash_v2_5"] * 4
    assert [x[1] for x in v][2:5] == ["lcMyyd2HUfFzxdCaC4Ta", "bGnz83yTAb7caZSC7BBz", "ZF6FPAbjXT4488VcRRnw"]
    assert V["lucy"] == "lcMyyd2HUfFzxdCaC4Ta" and V["georgia"] == "bGnz83yTAb7caZSC7BBz"
    ctx.db.kv_set("voice.elevenlabs_added_id", "ADDEDGRACE")         # her copy in Ray's account comes first
    assert S.variants(ctx)[0][1] == S.variants(ctx)[1][1] == "ADDEDGRACE"


def test_custom_designed_voices_join_the_samples_and_the_pick_up_to_8(ctx):
    import json
    ctx.db.kv_set(S.KV_CUSTOM, json.dumps({"design-a": "DesignAaaa111", "design-b": "DesignBbbb222",
                                           "design-c": "DesignCccc333", "bad name!": "x", "grace": "Shadow123456"}))
    v = S.variants(ctx)
    assert len(v) == 8 == S.MAX_VARIANTS
    assert [x[0] for x in v][6:] == ["Design-A · Flash · phone", "Design-B · Flash · phone"]
    assert v[0][1] != "Shadow123456"                                  # a custom name never shadows a built-in
    out = S.voice_command(ctx, "design-c")
    assert "this changes Sarah's voice for good" in out and "/voice design-c confirm" in out   # VOICE-LOCK
    assert ctx.db.kv_get("voice.locked") is None
    out = S.voice_command(ctx, "design-c confirm")
    assert out.startswith("✅ Sarah's voice is now Design-C")
    assert json.loads(ctx.db.kv_get("voice.locked"))["voice_id"] == "DesignCccc333"
    assert voice_cfg(ctx)["elevenlabs_voice"] == "DesignCccc333"       # the id reaches the call's settings


def _fetch_for(refuse=()):
    calls = []

    def fetch_for(voice, model, vs, key):
        assert key == KEY and isinstance(vs, dict)

        def fetch(text):
            calls.append((voice, model, text))
            if (voice, model) in refuse:
                raise ElevenRefused(402, "payment_required")
            return tone(800, 0.3)
        return fetch
    return fetch_for, calls


def test_samples_are_sent_with_captions_refusals_listed_files_gone_and_spend_logged(ctx):
    from leadbot.voice.naturalness import ELEVENLABS_VOICES
    sent = []

    def send(path, caption):
        p = Path(path)
        assert p.exists() and p.suffix == ".wav" and "voice-cache" in str(p) and KEY not in str(p)
        sent.append((p, caption, p.read_bytes()[:4]))
        return True
    fetch_for, calls = _fetch_for(refuse={(ELEVENLABS_VOICES["amelia"], "eleven_flash_v2_5")})
    res = S.make_samples(ctx, KEY, fetch_for=fetch_for, send=send)
    assert res["sent"] == [x for x in LABELS if x != "Amelia · Flash · phone"]
    assert res["refused"] == {"Amelia · Flash · phone": "HTTP 402 payment_required"}
    assert all(head == b"RIFF" for _, _, head in sent)
    assert not any(p.exists() for p, _, _ in sent)                 # deleted straight after sending
    texts = {t for _, _, t in calls}
    assert len(texts) == 2 and any("Const-fix" in t for t in texts)  # the calls' spoken form
    assert res["chars"] == 5 * sum(len(t) for t in texts)
    row = ctx.db.one("SELECT provider, units, note FROM spend ORDER BY rowid DESC LIMIT 1")
    assert row["provider"] == "elevenlabs" and row["units"] == res["chars"] and "voice samples" in row["note"]
    ev = ctx.db.one("SELECT data FROM events WHERE type='voice_samples' ORDER BY id DESC LIMIT 1")
    assert ev and KEY not in ev["data"]
    msg = S.summary(res)
    assert "5 sent" in msg and "Amelia · Flash · phone" in msg and "payment_required" in msg and "lucy" in msg
    assert "/voice <name> confirm" in msg and "only to listen to" in msg           # VOICE-LOCK: samples change nothing


def test_voices_command_needs_a_key_runs_once_per_10_min_and_never_shows_the_key(ctx, monkeypatch):
    class N:
        def __init__(self):
            self.sent = []

        def send(self, text, **kw):
            self.sent.append(text)

        def send_file(self, path, caption=""):
            return True
    ctx.notifier = N()
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    assert "no ElevenLabs key" in S.voices_command(ctx)
    monkeypatch.setenv("ELEVENLABS_API_KEY", KEY)
    fetch_for, _ = _fetch_for()
    t = [1000.0]
    first = S.voices_command(ctx, now=lambda: t[0], start=lambda fn: fn(), fetch_for=fetch_for)
    assert "Making 6 short samples" in first
    assert ctx.notifier.sent and "6 sent" in ctx.notifier.sent[-1]
    t[0] += 120
    assert "Try again in 8 min" in S.voices_command(ctx, now=lambda: t[0], start=lambda fn: fn(), fetch_for=fetch_for)
    t[0] += 600
    assert "Making" in S.voices_command(ctx, now=lambda: t[0], start=lambda fn: fn(), fetch_for=fetch_for)
    assert not any(KEY in m for m in ctx.notifier.sent)


def test_a_failure_tells_ray_and_changes_nothing(ctx, monkeypatch):
    class N:
        sent = []

        def send(self, text, **kw):
            self.sent.append(text)

        def send_file(self, path, caption=""):
            raise RuntimeError("telegram down")
    ctx.notifier = N()
    monkeypatch.setenv("ELEVENLABS_API_KEY", KEY)
    fetch_for, _ = _fetch_for()
    S.voices_command(ctx, start=lambda fn: fn(), fetch_for=fetch_for)
    assert "failed (RuntimeError)" in ctx.notifier.sent[-1] and ctx.db.kv_get(S.KV_VOICE) is None
    assert not list((ctx.settings.data_dir / "voice-cache" / "samples").glob("*.wav"))   # nothing left behind


# ---------------------------------------------------------------- /voice
def test_voice_pick_needs_confirm_then_locks_and_asks_for_a_recheck(ctx):
    import json
    assert "/voice grace confirm" in S.voice_command(ctx, "")
    assert "/voice grace confirm" in S.voice_command(ctx, "bob")
    out = S.voice_command(ctx, "Georgia-K")                         # VOICE-LOCK: a warning, nothing changes
    assert "this changes Sarah's voice for good" in out and "/voice georgia confirm" in out
    assert ctx.db.kv_get("voice.locked") is None and ctx.db.kv_get(S.KV_VOICE) is None
    assert S.voice_command(ctx, "Georgia-K confirm").startswith("✅ Sarah's voice is now Georgia K")
    assert "flash or v4" in S.voice_command(ctx, "alice fast confirm")
    out = S.voice_command(ctx, "alice v4")
    assert "/voice alice v4 confirm" in out and json.loads(ctx.db.kv_get("voice.locked"))["name"] == "Georgia K"
    out = S.voice_command(ctx, "alice v4 confirm")
    assert out.startswith("✅ Sarah's voice is now Alice on v4, for good") and "no other voice" in out
    lock = json.loads(ctx.db.kv_get("voice.locked"))
    assert lock["voice_id"] == "Xb7hH8MSUJpSbSDYk0k2" and lock["by"] == "Ray (/voice alice v4 confirm)"
    c = voice_cfg(ctx)
    assert c["elevenlabs_voice"] == "alice" and c["elevenlabs_model"] == "eleven_v4_turbo"
    assert int(ctx.db.kv_get(S.KV_RERESOLVE)) > 1                   # the agent checks it again (no restart)
    assert "Alice (locked since" in S.voice_command(ctx, "")


def test_calls_cfg_without_a_pick_is_the_limits_value(ctx):
    from leadbot.voice.naturalness import settings
    c = voice_cfg(ctx)
    assert ctx.db.kv_get(S.KV_VOICE) is None
    assert settings(c)["elevenlabs_voice"] == settings(voice_cfg(ctx))["elevenlabs_voice"]


# ---------------------------------------------------------------- Telegram: Ray only, listed in /help
def test_telegram_voices_and_voice_are_ray_only_and_in_help(ctx, monkeypatch):
    from tests.test_tg1_commands import make, msg
    from leadbot.telegram_bot import HELP
    assert "/voices - " in HELP and "/voice grace confirm" in HELP
    b, n = make(ctx)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    b.handle_update(msg(999, "/voices"))                       # a stranger: ignored
    b.handle_update(msg(999, "/voice lily"))
    assert not n.sent and ctx.db.kv_get(S.KV_VOICE) is None
    b.handle_update(msg(111, "/voices"))
    assert "no ElevenLabs key" in n.sent[-1]
    b.handle_update(msg(111, "/voice lily"))
    assert "this changes Sarah's voice for good" in n.sent[-1] and ctx.db.kv_get(S.KV_VOICE) is None
    b.handle_update(msg(111, "/voice lily confirm"))
    assert n.sent[-1].startswith("✅ Sarah's voice is now Lily") and ctx.db.kv_get(S.KV_VOICE) == "lily"
