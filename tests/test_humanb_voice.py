"""HUMAN-B 17 Dec: Sarah's voice quality - how ElevenLabs is built (Settings API, 16 kHz, natural voice settings,
voice / model checks) and how text is spoken (naturalness.speak_text). No Pipecat or network needed."""
import asyncio
from pathlib import Path

import pytest
import yaml

from leadbot.voice import agent as A
from leadbot.voice import naturalness as N

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- speaking the words like a Londoner
@pytest.mark.parametrize("text,spoken", [
    ("We can come on the 31st.", "We can come on the thirty-first."),
    ("the 1st, 2nd, 3rd, 12th and 22nd", "the first, second, third, twelfth and twenty-second"),
    ("The visit is £120 + VAT.", "The visit is a hundred and twenty pounds plus VAT."),
    ("£930+VAT, materials included", "nine hundred and thirty pounds plus VAT, materials included"),
    ("£360 + VAT", "three hundred and sixty pounds plus VAT"),
    ("£12.50", "twelve pounds fifty"),
    ("£1,500", "a thousand five hundred pounds"),
    ("£1", "one pound"),
    ("Call 020 3290 8568.", "Call oh-two-oh, three-two-nine-oh, eight-five-six-eight."),
    ("+44 20 3290 8568", "oh-two-oh, three-two-nine-oh, eight-five-six-eight"),
    ("02032908568", "oh-two-oh, three-two-nine-oh, eight-five-six-eight"),
    ("07700 900123", "oh-seven-seven-oh-oh, nine-oh-oh-one-two-three"),
    ("ConstFix Ltd", "Const-fix Limited"),
    ("We cover 24/7.", "We cover twenty-four seven."),
    ("from 9:30 to 17:00", "from nine thirty to five p.m."),
    ("at 9:05 or 12:00", "at nine oh five or midday"),
    ("doors & locks, e.g. a lock change", "doors and locks, for example a lock change"),
    ("Sure - no problem.", "Sure, no problem."),
    ("Mon 21 Dec", "Monday the twenty-first of December"),
    ("on Monday 21st December", "on Monday the twenty-first of December"),
    ("the 21st of December 2026", "the twenty-first of December, twenty twenty-six"),
    ("21/12/2026", "the twenty-first of December, twenty twenty-six"),
    ("Wed 23 Dec, 9:30", "Wednesday the twenty-third of December, nine thirty"),
    ("between 9am and 2.30pm", "between nine a.m. and two thirty p.m."),
    ("at 10.15 a.m. sharp", "at ten fifteen a.m. sharp"),
    ("approx. 2 hrs, w/c 4 Jan", "approximately 2 hours, week commencing the fourth of January"),
    ("about 30 mins, i.e. a quick job", "about 30 minutes, that is a quick job"),
    ("Is it 4? No. 5.", "Is it 4? No. 5."),                     # a reply "No." never becomes "number"
    ("1 hr", "1 hour"),
])
def test_speak_text_says_it_like_a_londoner(text, spoken):
    assert N.speak_text(text) == spoken


def test_speak_text_never_changes_meaning_or_the_ai_disclosure():
    # the AI disclosure is spoken word for word (only the brand's pronunciation and the dash's pause differ)
    said = N.speak_text("Yes - I'm an AI assistant, a virtual assistant for ConstFix.")
    assert "I'm an AI assistant, a virtual assistant for Const-fix." in said
    for plain in ("Order 2026, ref 12345.", "Is that the managing agent?", "", "   ", "Hello there.",
                  "May I ask who looks after repairs?", "12/25/2026", "We have 2 doors and 1 hour."):
        assert N.speak_text(plain) == plain                          # nothing to say differently: unchanged
    assert N.speak_text(None) == ""
    # every figure survives as words: no number is dropped or changed
    assert "a hundred and twenty pounds" in N.speak_text("£120 + VAT") and "plus VAT" in N.speak_text("£120 + VAT")


def test_years_are_said_the_british_way():
    assert [N.year_words(y) for y in (2026, 2005, 2000, 1999, 1905)] == [
        "twenty twenty-six", "two thousand and five", "two thousand", "nineteen ninety-nine", "nineteen oh five"]


def test_number_words_are_british():
    assert N.num_words(120, a_hundred=True) == "a hundred and twenty"
    assert N.num_words(120) == "one hundred and twenty"
    assert N.num_words(1005) == "one thousand and five"
    assert N.num_words(2450) == "two thousand four hundred and fifty"
    assert [N.ordinal_words(n) for n in (1, 2, 3, 5, 9, 11, 20, 21, 31)] == [
        "first", "second", "third", "fifth", "ninth", "eleventh", "twentieth", "twenty-first", "thirty-first"]


# ---------------------------------------------------------------- voice settings and voice names
def test_voice_settings_natural_phone_defaults_and_clamped():
    vs = N.elevenlabs_voice_settings({})
    assert vs == {"stability": 0.4, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True, "speed": 1.0}
    assert 0.35 <= vs["stability"] <= 0.45
    wild = N.elevenlabs_voice_settings({"elevenlabs_stability": 7, "elevenlabs_speed": 3, "elevenlabs_style": "x"})
    assert wild["stability"] == 1.0 and wild["speed"] == 1.2 and wild["style"] == 0.0


def test_limits_carry_the_voice_settings_and_grace_is_the_default():
    v = yaml.safe_load((ROOT / "config/limits.yaml").read_text())["voice"]
    assert N.elevenlabs_voice_settings(v)["stability"] == 0.4
    assert N.elevenlabs_voice_id(v["elevenlabs_voice"]) == N.ELEVENLABS_VOICES["grace"] == "LZAcK8Cx5QjdQhfBsJQZ"
    assert N.elevenlabs_voice_id(N.DEFAULTS["elevenlabs_voice"]) == N.ELEVENLABS_VOICES["grace"]
    assert N.settings(v)["elevenlabs_model"] == "eleven_flash_v2_5"
    assert N.settings(v)["speak_normalise"] is True


def test_voice_names_map_to_ids():
    assert N.elevenlabs_voice_id("Grace") == "LZAcK8Cx5QjdQhfBsJQZ"
    assert N.elevenlabs_voice_id("olivia") == "hirW4m9pmnP4XSEykXGe"
    assert N.elevenlabs_voice_id("ella") == "kzu3kyvzVxdPA7NdrgD7"
    assert N.elevenlabs_voice_id("alice") == "Xb7hH8MSUJpSbSDYk0k2"
    assert N.elevenlabs_voice_id("Ophelia") == "YCMgeo2Dvws6xwm7kQNN"
    assert N.elevenlabs_voice_id("abc123") == "abc123"               # an id stays an id
    assert N.elevenlabs_voice_id("") == N.ELEVENLABS_VOICES["lily"]


# ---------------------------------------------------------------- the ElevenLabs service
class FakeSettings:
    model_fields = {k: None for k in ("voice", "model", "language", "stability", "similarity_boost", "style",
                                      "use_speaker_boost", "speed", "apply_text_normalization")}

    def __init__(self, **kw):
        self.kw = kw


class FakeEleven:
    Settings = FakeSettings

    def __init__(self, api_key, sample_rate=None, settings=None, text_transforms=None, **kw):
        assert "voice_id" not in kw and "model" not in kw           # the deprecated arguments are not used
        self.api_key, self.sample_rate, self.settings, self.text_transforms = api_key, sample_rate, settings, \
            text_transforms


class OldEleven:                                                    # a Pipecat without Settings / text_transforms
    def __init__(self, api_key, voice_id, model, sample_rate=None):
        self.voice_id, self.model, self.sample_rate = voice_id, model, sample_rate


@pytest.fixture(autouse=True)
def _fresh_checks():
    A._ELEVEN_OK.clear()
    yield
    A._ELEVEN_OK.clear()


def no_network(path, key):
    raise AssertionError("the proven Lily + flash pair must not call the API")


def test_elevenlabs_built_with_settings_api_at_pipeline_rate():
    tts = A.elevenlabs_tts({}, "k", N.ELEVENLABS_VOICES["lily"], cls=FakeEleven, get=no_network)
    assert tts.sample_rate == A.AUDIO_RATE == 16000                 # = Asterisk slin16: PCM 16 kHz, no 2nd resample
    assert tts.settings.kw == {"voice": "pFZP5JQG7iQjIQuC4Bku", "model": "eleven_flash_v2_5", "stability": 0.4,
                               "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True, "speed": 1.0}
    (_kind, fn), = tts.text_transforms
    assert _kind == "*"
    assert asyncio.run(fn("£120 + VAT on the 31st", "sentence")) == "a hundred and twenty pounds plus VAT on the " \
                                                                    "thirty-first"


def test_elevenlabs_old_pipecat_falls_back_to_the_old_arguments():
    tts = A.elevenlabs_tts({}, "k", "lily", cls=OldEleven, get=no_network)
    assert (tts.voice_id, tts.model, tts.sample_rate) == ("pFZP5JQG7iQjIQuC4Bku", "eleven_flash_v2_5", 16000)


def test_normalising_can_be_switched_off():
    tts = A.elevenlabs_tts({"speak_normalise": False}, "k", "lily", cls=FakeEleven, get=no_network)
    assert tts.text_transforms is None


def test_a_picked_library_voice_is_used_when_the_key_has_it():
    calls = []

    def get(path, key):
        calls.append(path)
        return 200, {"voice_id": "LZAcK8Cx5QjdQhfBsJQZ"}
    assert A.eleven_pick({}, "k", "grace", get=get) == ("LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5")
    assert A.eleven_pick({}, "k", "grace", get=get)[0] == "LZAcK8Cx5QjdQhfBsJQZ"
    assert calls == ["/v1/voices/LZAcK8Cx5QjdQhfBsJQZ"]             # checked once per process


@pytest.mark.parametrize("status", [404, 400, 401, 403, 500, 0])
def test_a_voice_the_key_cannot_use_falls_back_to_lily(status):
    assert A.eleven_pick({}, "k", "olivia", get=lambda p, k: (status, None))[0] == N.ELEVENLABS_VOICES["lily"]


def test_model_option_checked_and_falls_back_to_flash():
    models = [{"model_id": "eleven_flash_v2_5", "can_do_text_to_speech": True},
              {"model_id": "eleven_v4_turbo", "can_do_text_to_speech": True}]
    ok = A.eleven_pick({"elevenlabs_model": "eleven_v4_turbo"}, "k", "lily", get=lambda p, k: (200, models))
    assert ok == (N.ELEVENLABS_VOICES["lily"], "eleven_v4_turbo")
    A._ELEVEN_OK.clear()
    missing = A.eleven_pick({"elevenlabs_model": "eleven_v4_turbo"}, "k", "lily",
                            get=lambda p, k: (200, models[:1]))
    assert missing[1] == "eleven_flash_v2_5"
    A._ELEVEN_OK.clear()
    assert A.eleven_pick({"elevenlabs_model": "eleven_v4_turbo"}, "k", "lily",
                         get=lambda p, k: (0, None))[1] == "eleven_flash_v2_5"


def test_tts_service_routes_elevenlabs_through_the_new_builder(monkeypatch):
    seen = {}
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    for k in ("CARTESIA_API_KEY",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(A, "elevenlabs_tts", lambda cfg, key, voice: seen.update(key=key, voice=voice) or "tts")
    assert A.tts_service({}) == "tts"
    assert seen == {"key": "k", "voice": "LZAcK8Cx5QjdQhfBsJQZ"}                  # Grace by default


def test_grace_by_default_and_lily_if_she_is_not_in_my_voices():
    tts = A.elevenlabs_tts({}, "k", N.DEFAULTS["elevenlabs_voice"], cls=FakeEleven, get=lambda p, k: (200, {}))
    assert tts.settings.kw["voice"] == "LZAcK8Cx5QjdQhfBsJQZ"
    A._ELEVEN_OK.clear()
    tts = A.elevenlabs_tts({}, "k", N.DEFAULTS["elevenlabs_voice"], cls=FakeEleven, get=lambda p, k: (404, None))
    assert tts.settings.kw["voice"] == "pFZP5JQG7iQjIQuC4Bku"                 # never silent: Lily


def test_no_key_ever_logged(caplog):
    caplog.set_level("DEBUG")
    A.eleven_pick({"elevenlabs_model": "eleven_v4_turbo"}, "sk_secret_123", "ella", get=lambda p, k: (401, None))
    assert "sk_secret_123" not in caplog.text


# ---------------------------------------------------------------- the other voices say it the same way
def _fake_pipecat(monkeypatch, path, name):
    import sys
    import types

    class Voice:
        def __init__(self, text_transforms=None, **kw):
            self.kw, self.text_transforms = kw, text_transforms
    Voice.__name__ = name
    for i in range(1, path.count(".") + 1):
        monkeypatch.setitem(sys.modules, ".".join(path.split(".")[:i]),
                            sys.modules.get(".".join(path.split(".")[:i])) or types.ModuleType("x"))
    mod = types.ModuleType(path)
    setattr(mod, name, Voice)
    monkeypatch.setitem(sys.modules, path, mod)
    return Voice


@pytest.mark.parametrize("env,path,name,kw", [
    ({"CARTESIA_API_KEY": "k"}, "pipecat.services.cartesia.tts", "CartesiaTTSService",
     {"api_key": "k", "voice_id": "79a125e8-cd45-4c13-8a67-188112f4dd22"}),
    ({"DEEPGRAM_API_KEY": "k"}, "pipecat.services.deepgram.tts", "DeepgramTTSService",
     {"api_key": "k", "voice": "aura-2-pandora-en"}),
    ({}, "pipecat.services.piper.tts", "PiperTTSService", {"voice_id": N.DEFAULTS["tts_voice"]}),
])
def test_every_voice_gets_the_spoken_form(monkeypatch, env, path, name, kw):
    for k in ("CARTESIA_API_KEY", "ELEVENLABS_API_KEY", "DEEPGRAM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    _fake_pipecat(monkeypatch, path, name)
    tts = A.tts_service({})
    assert tts.kw == kw
    (_kind, fn), = tts.text_transforms
    assert asyncio.run(fn("£120 + VAT", "sentence")) == "a hundred and twenty pounds plus VAT"


def test_a_voice_without_text_transforms_still_speaks():
    class Plain:
        def __init__(self, voice_id):
            self.voice_id = voice_id
    assert A.spoken_voice(Plain, {}, voice_id="v").voice_id == "v"
