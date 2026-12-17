"""PHONE-AUDIO 17 Dec: Grace down a real phone line - the measurements (BS.1770 loudness, level, peak, clipping,
hiss), the phone-line simulation, the steady live level and the clips matched to it, v4's similarity setting, and the
diag module that compares voice presets. Synthetic audio stands in for ElevenLabs (no key, no network here)."""
import asyncio
import inspect
import json
import math
import random
import re
import sqlite3
import struct
from array import array

import pytest

from leadbot.voice import agent as A
from leadbot.voice import phoneaudio as P
from leadbot.voice import phonecheck as PC

KEY = "sk_live_never_shown_99999999"
DIAG_LINE = re.compile(r"^[A-Za-z0-9 _|.:'-]{1,80}$")


def tone(freq=997.0, amp_dbfs_peak=-20.0, secs=2.0, rate=16000):
    a = 32767 * 10 ** (amp_dbfs_peak / 20)
    n = int(secs * rate)
    return array("h", (round(a * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))


def pcm(x) -> bytes:
    return array("h", x).tobytes()


# ------------------------------------------------------------------------------------------ measurements
def test_bs1770_loudness_of_a_997_hz_tone():
    """BS.1770: a 997 Hz sine at -20 dBFS (peak) reads -23.0 LUFS (the standard's own check, at 48 kHz)."""
    for rate in (48000, 16000, 8000):
        got = P.lufs(tone(rate=rate, secs=2.0), rate)
        assert abs(got - (-23.0)) < 0.4, (rate, got)
    assert P.lufs(array("h", [0] * 16000), 16000) is None


def test_k_weighting_matches_the_standard_at_48k():
    shelf, hp = P.k_weighting(48000)
    assert abs(shelf[0] - 1.53512485958697) < 1e-6 and abs(shelf[3] - (-1.69065929318241)) < 1e-6
    assert abs(hp[3] - (-1.99004745483398)) < 1e-6 and abs(hp[4] - 0.99007225036621) < 1e-6


def test_active_level_peak_and_clipping():
    x = tone(amp_dbfs_peak=-6.0)
    assert abs(P.active_level_dbfs(x) - (-6.0 - 3.01)) < 0.1             # RMS of a sine = peak - 3 dB
    silence_then_tone = array("h", [0] * 16000) + x
    assert abs(P.active_level_dbfs(silence_then_tone) - (-9.01)) < 0.1    # silence doesn't count
    assert abs(P.peak_dbfs(x) - (-6.0)) < 0.05 and P.clip_pct(x) == 0.0
    loud = array("h", [32767, -32768, 100, 0])
    assert P.clip_pct(loud) == 50.0 and P.active_level_dbfs(array("h", [0] * 800)) is None


def test_sibilance_is_higher_for_hiss_than_for_a_low_voice():
    rnd = random.Random(1)
    hiss = array("h", (int(rnd.gauss(0, 3000)) for _ in range(16000)))
    low = tone(freq=220.0, amp_dbfs_peak=-12.0, secs=1.0)
    assert P.sibilance_db(hiss) > P.sibilance_db(low) + 20
    assert P.sibilance_db(hiss[::2], 8000) > P.sibilance_db(low[::2], 8000)


def test_the_phone_line_keeps_speech_band_and_drops_the_rest():
    m1 = P.samples(P.phone_line(pcm(tone(1000.0, -12.0, 1.0))))
    m5 = P.samples(P.phone_line(pcm(tone(5000.0, -12.0, 1.0))))
    m4 = P.samples(P.phone_line(pcm(tone(4600.0, -12.0, 1.0))))          # would fold back to 3.4 kHz
    assert len(m1) == 8000                                                # 8 kHz out
    assert P.active_level_dbfs(m1, 8000) > -20 and (P.active_level_dbfs(m5, 8000) or -96) < -45
    assert (P.active_level_dbfs(m4, 8000) or -96) < -40


def test_measure_gives_every_number():
    m = P.measure(pcm(tone(500.0, -10.0, 1.5)))
    for k in ("secs", "lufs", "lufs_phone", "active", "active_phone", "peak", "clip_pct", "clip_pct_phone", "sib",
              "sib_phone"):
        assert k in m
    assert m["secs"] == 1.5 and m["lufs_phone"] < m["lufs"] + 1


# ------------------------------------------------------------------------------------------ the steady level
def test_settings_defaults_and_bounds():
    s = P.settings({})
    assert s == {"on": True, "target": -20.0, "max_db": 6.0, "ceiling": -1.0}
    s = P.settings({"out_level": False, "out_level_dbfs": -99, "out_level_max_db": 40, "out_peak_dbfs": 5})
    assert s == {"on": False, "target": -40.0, "max_db": 12.0, "ceiling": 0.0}


def test_gain_holds_peaks_under_the_ceiling():
    x = pcm(tone(amp_dbfs_peak=-3.0, secs=0.2))
    up = P.samples(P.gain_pcm(x, 6.0, -1.0))
    assert P.peak_dbfs(up) <= -0.95 and P.clip_pct(up) == 0.0
    down = P.samples(P.gain_pcm(x, -6.0, -1.0))
    assert abs(P.peak_dbfs(down) - (-9.0)) < 0.1
    assert P.gain_pcm(x, 0.0) == x and len(P.gain_pcm(x, 3.0)) == len(x)


def test_level_match_moves_only_between_sentences_and_is_bounded():
    lm = P.LevelMatch({"out_level_dbfs": -20}, prior_dbfs=-26.0)
    assert lm.gain_db == 6.0                                              # quiet voice: up, at most 6 dB
    quiet = pcm(tone(amp_dbfs_peak=-23.0, secs=0.02))                    # one 20 ms frame, active -26 dBFS
    for _ in range(50):
        out = lm.process(quiet)
        assert abs(P.active_level_dbfs(P.samples(out)) - (-20.0)) < 0.2  # the same gain all sentence long
    lm.sentence_done()
    assert lm.est == -26.0 and lm.sentences == 1 and lm.metrics() == {"out_level_raw_dbfs": -26.0, "out_gain_db": 6.0}
    loud = pcm(tone(amp_dbfs_peak=-11.0, secs=0.02))                     # a louder voice: -14 dBFS active
    for _ in range(50):
        lm.process(loud)
    lm.sentence_done()
    assert lm.est == round(0.6 * -26.0 + 0.4 * -14.01, 2) and abs(lm.gain_db - (-20.0 - lm.est)) < 0.01
    short = P.LevelMatch({}, prior_dbfs=None)
    short.process(loud)
    short.sentence_done()                                                 # < 0.3 s of speech: not counted
    assert short.est is None and short.gain_db == 0.0 and short.metrics() == {}


def test_level_match_off_changes_nothing():
    lm = P.LevelMatch({"out_level": False}, prior_dbfs=-30.0)
    x = pcm(tone(secs=0.02))
    assert lm.process(x) == x


def test_clips_are_brought_to_the_voices_level():
    quiet = pcm(array("h", [0] * 1600) + tone(amp_dbfs_peak=-30.0, secs=0.4))
    got = P.normalise_clip(quiet, {"out_level_dbfs": -20})
    assert abs(P.active_level_dbfs(P.samples(got)) - (-33.01 + 9.0)) < 0.2   # at most +9 dB for a clip
    mid = pcm(tone(amp_dbfs_peak=-21.0, secs=0.4))
    assert abs(P.active_level_dbfs(P.samples(P.normalise_clip(mid, {}))) - (-20.0)) < 0.2
    assert P.normalise_clip(mid, {"out_level": False}) == mid


def test_ack_clips_are_level_matched(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "ACK_PHRASES", ("Right.",))
    monkeypatch.setattr(A, "HOLD_PHRASE", "Bear with me.")
    loud = pcm(tone(amp_dbfs_peak=-9.0, secs=0.5))
    env = {"ELEVENLABS_API_KEY": "k", "LEADBOT_DATA_DIR": str(tmp_path)}
    clips = A.ack_clips({"out_level_dbfs": -20}, fetch=lambda t: loud, cache_dir=str(tmp_path), env=env)
    assert clips and all(abs(P.active_level_dbfs(P.samples(c)) - (-20.0)) < 0.3 for c in clips.values())
    raw = A.ack_clips({"out_level": False}, fetch=lambda t: loud, cache_dir=str(tmp_path), env=env)
    assert all(c == loud for c in raw.values())                           # the disk keeps them as made


class DB:
    def __init__(self):
        self.kv = {}
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.execute("CREATE TABLE voice_calls (id INTEGER PRIMARY KEY, metrics TEXT)")
        self.c.execute("CREATE TABLE spend (provider TEXT, units INTEGER, cost_usd REAL, note TEXT)")
        self.events = []

    def kv_get(self, k, default=None):
        return self.kv.get(k, default)

    def kv_set(self, k, v):
        self.kv[k] = v

    def all(self, sql, params=()):
        return self.c.execute(sql, params).fetchall()

    def execute(self, sql, params=()):
        return self.c.execute(sql, params)

    def log_event(self, kind, **kw):
        self.events.append((kind, kw))


class Ctx:
    def __init__(self):
        self.db = DB()


def test_the_level_is_remembered_for_the_next_calls_first_sentence():
    ctx = Ctx()
    lm = P.LevelMatch({}, None)
    for _ in range(50):
        lm.process(pcm(tone(amp_dbfs_peak=-15.0, secs=0.02)))
    lm.sentence_done()
    P.remember(ctx, "grace", "eleven_v4_turbo", lm)
    assert abs(P.prior(ctx, "grace", "eleven_v4_turbo") - (-18.01)) < 0.05
    P.remember(ctx, "grace", "eleven_v4_turbo", lm)
    assert P.prior(ctx, "grace", "eleven_flash_v2_5") is None and P.prior(object(), "x", "y") is None


def test_the_pipeline_applies_the_level_between_the_voice_and_the_line():
    src = inspect.getsource(A.build_pipeline)
    assert 'level = (services or {}).get("level")' in src and "frame.audio = level.process(frame.audio)" in src
    assert "level.sentence_done()" in src and "not isinstance(frame, clip_cls)" in src
    bs = inspect.getsource(A.build_services)
    assert "LevelMatch(cfg, pr)" in bs and 'out["level_key"]' in bs and "isinstance(pol, VoicePolicy)" in bs
    assert "_remember_level" in inspect.getsource(A._run) and "lvl.metrics()" in inspect.getsource(A._run)


# ------------------------------------------------------------------------------------------ v4 settings
def test_services_carry_a_level_for_a_real_voice(monkeypatch):
    pol = A.VoicePolicy("eleven_v4_turbo", {})
    pol.voice = "grace"

    class Voice:
        leadbot_voice = pol
    monkeypatch.setattr(A, "make_stt", lambda ps, cfg=None, ctx=None: "stt")
    monkeypatch.setattr(A, "tts_service", lambda cfg, ctx=None: Voice())
    monkeypatch.setattr(A, "make_turn_analyzer", lambda cfg: None)
    ctx = Ctx()
    ctx.db.kv[P.KV_LEVEL] = json.dumps({"grace|eleven_v4_turbo": -23.0})
    got = asyncio.run(A.build_services({}, ctx))
    assert got["level_key"] == ("grace", "eleven_v4_turbo") and got["level"].gain_db == 3.0


def test_v4_similarity_only_when_set():
    assert A.ttd_voice_settings({"stability": 0.4, "similarity_boost": 0.75}) == {"stability": 0.4}
    assert A.ttd_voice_settings({"stability": 0.4, "similarity": 1.4}) == {"stability": 0.4, "similarity": 1.0}
    assert A.ttd_extra({}) == {} and A.ttd_extra({"elevenlabs_v4_similarity": None}) == {}
    assert A.ttd_extra({"elevenlabs_v4_similarity": 0.85}) == {"similarity": 0.85}
    assert A.ttd_extra({"elevenlabs_v4_similarity": "x"}) == {}


def test_the_live_v4_voice_sends_similarity_when_set():
    class Base:
        def __init__(self, *a, **kw):
            self.voice_settings = self._set_voice_settings()

        def _set_voice_settings(self):
            return {"stability": 0.4}
    D = A.dialogue_watchdog(Base, extra={"similarity": 0.85})
    assert D().voice_settings == {"stability": 0.4, "similarity": 0.85}
    assert A.dialogue_watchdog(Base)().voice_settings == {"stability": 0.4}
    assert "dialogue_watchdog(dcls, extra=ttd_extra(cfg))" in inspect.getsource(A.dialogue_tts)


def test_flash_requests_never_carry_the_ttd_setting(monkeypatch):
    import httpx
    sent = []

    class R:
        status_code, content = 200, b"pcm"

    def post(url, params=None, headers=None, json=None, timeout=None):
        sent.append((url, json))
        return R()
    monkeypatch.setattr(httpx, "post", post)
    A._eleven_fetch("voice1", "eleven_flash_v2_5", {"stability": 0.4, "similarity": 0.9}, KEY)("Hi.")
    assert "similarity" not in sent[-1][1]["voice_settings"]


def test_a_v4_measurement_is_never_swapped_for_flash(monkeypatch):
    import httpx

    class R:
        status_code, content = 402, b""

        def json(self):
            return {"detail": {"status": "payment_required"}}
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: R())
    with pytest.raises(A.ElevenRefused):
        A._eleven_fetch("voice1", "eleven_v4_turbo", {"stability": 0.4}, KEY, fallback=False)("Hi.")


# ------------------------------------------------------------------------------------------ the diag module
def fake_fetch_for(calls):
    def fetch_for(vid, model, vs, key):
        assert key == KEY

        def fetch(text):
            calls.append((vid, model, json.dumps(vs, sort_keys=True), text))
            if vs.get("similarity") == 0.9:
                raise A.ElevenRefused(402, "payment_required")
            amp = -14.0 if model == PC.V4 else -10.0
            return pcm(tone(400.0 + 10 * len(text) % 300, amp, 0.25 + len(text) / 400))
        return fetch
    return fetch_for


def test_report_renders_caches_and_prints_diag_safe_numbers(tmp_path):
    ctx, calls = Ctx(), []
    ctx.db.c.execute("INSERT INTO voice_calls(metrics) VALUES (?)", (json.dumps({"caller_dbfs_p95": -17.5}),))
    out = PC.report(ctx, key=KEY, fetch_for=fake_fetch_for(calls), folder=tmp_path, cfg={})
    lines = out.splitlines()
    assert all(DIAG_LINE.match(x) for x in lines), [x for x in lines if not DIAG_LINE.match(x)]
    assert KEY not in out and "sk_" not in out
    assert any(x.startswith("v4-now") and "|" in x for x in lines)
    assert any(x.startswith("v4-closer") and "refused HTTP 402" in x for x in lines)
    assert any(x.startswith("flash-phone") and "level match: down" in x for x in lines)
    assert "callers loud frames p95 median -17.5 dBFS over 1 calls" in out
    chars = sum(len(t) for _, _, vs, t in calls if '"similarity": 0.9' not in vs)
    assert f"new chars {chars} " in out and f"credits used {round(chars * 0.5)}" in out
    first = len(calls)
    out2 = PC.report(ctx, key=KEY, fetch_for=fake_fetch_for(calls), folder=tmp_path, cfg={})
    assert "credits used 0" in out2 and len(calls) == first + 1           # only the refused one is tried again
    assert ctx.db.all("SELECT units FROM spend")[0]["units"] > 0


def test_report_stops_at_the_credit_cap(tmp_path):
    calls = []
    out = PC.report(Ctx(), key=KEY, fetch_for=fake_fetch_for(calls), folder=tmp_path, cfg={}, max_credits=200)
    assert "skipped: credit cap for this run" in out
    used = int(re.search(r"credits used (\d+)", out).group(1))
    assert used <= 200


def test_report_without_a_key_renders_nothing(tmp_path):
    out = PC.report(Ctx(), key="", fetch_for=fake_fetch_for([]), folder=tmp_path, cfg={})
    assert "nothing rendered" in out and all(DIAG_LINE.match(x) for x in out.splitlines())


def test_presets_cover_both_models_with_their_own_settings():
    ps = PC.presets({})
    names = [p[0] for p in ps]
    assert names == ["v4-now", "v4-steady", "v4-closer", "flash-now", "flash-phone", "flash-noboost"]
    for name, model, vs in ps:
        if model == PC.V4:
            assert set(vs) <= {"stability", "similarity"}                 # all Text to Dialogue reads
        else:
            assert {"stability", "similarity_boost", "style", "speed", "use_speaker_boost"} <= set(vs)
    assert len(PC.lines()) == 6 and PC.lines()[0].startswith("Hi, it's Sarah from Const")


def test_the_locked_or_resolved_voice_is_measured():
    from leadbot.voice.naturalness import ELEVENLABS_VOICES as V
    ctx = Ctx()
    assert PC.voice_id(ctx, {}) == V["grace"]
    ctx.db.kv["voice.elevenlabs_resolved"] = json.dumps({"voice": V["alice"], "model": "x"})
    assert PC.voice_id(ctx, {}) == V["alice"]
    ctx.db.kv["voice.locked"] = "grace"
    assert PC.voice_id(ctx, {}) == V["grace"]


def test_the_updater_allows_the_module_read_only():
    from deploy.updater import core
    m = core.MODULES["voice.phonecheck"]
    assert "--report" in m["flags"] and "--max-credits" in m["flags"] and not m["pos"]


def test_limits_carry_the_switches():
    import yaml
    with open("config/limits.yaml") as f:
        v = yaml.safe_load(f)["voice"]
    assert v["out_level"] is True and v["out_level_dbfs"] == -20 and v["out_level_max_db"] == 6
    assert v["out_peak_dbfs"] == -1 and v["elevenlabs_v4_similarity"] is None


def test_safe_lines():
    assert PC.safe("a (b) +3% = c/d") == "a  b   3    c d" and len(PC.safe("x" * 200)) == 80
    assert struct.calcsize("h") == 2 and asyncio.iscoroutinefunction(A.build_services)
