"""PRONUNCIATION 17 Dec 2026: the ElevenLabs 'Sarah UK' pronunciation dictionary (alias rules) - made or updated at
start-up, attached to the call's websocket voice and our own HTTP speech, and never doubled with speak_text's own
respelling. Stand-ins only: no ElevenLabs, never the key in a log."""
import asyncio
import json
import logging

import pytest

from leadbot.voice import agent as A
from leadbot.voice import naturalness as N
from leadbot.voice import pronounce as P

KEY = "sk_TESTKEY_never_logged"
FLASH = {"elevenlabs_model": "eleven_flash_v2_5"}


@pytest.fixture(autouse=True)
def _fresh():
    P._STATE.clear()
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
                 A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()
    yield
    P._STATE.clear()


class API:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def post(self, path, body):
        self.calls.append((path, body))
        return self.answers.pop(0)


# ---------------------------------------------------------------- the rules
def test_rules_cover_constfix_accreditations_vat_and_london_names_as_aliases():
    r = {x["string_to_replace"]: x["alias"] for x in P.rules()}
    want = {"ConstFix": "Const-fix", "CHAS": "Chaz", "RAMS": "rams", "VAT": "V A T", "Southwark": "Suthuk",
            "Holborn": "Hoe-bun", "Marylebone": "Marli-bun", "Greenwich": "Gren-itch",
            "Leicester Square": "Lester Square", "Gloucester Road": "Gloster Road", "Woolwich": "Wool-itch",
            "Plaistow": "Plar-stow", "Theydon Bois": "Thaydon Boyz"}
    assert want.items() <= r.items()
    assert all(x["type"] == "alias" for x in P.rules())
    assert len(P.rules_sha()) == 16


# ---------------------------------------------------------------- make / keep / update
def test_made_once_kept_in_kv_and_not_remade(ctx):
    api = API([(200, {"id": "PD1", "version_id": "V1", "name": "Sarah UK"})])
    assert P.ensure(ctx, KEY, api=api) == [{"pronunciation_dictionary_id": "PD1", "version_id": "V1"}]
    path, body = api.calls[0]
    assert path == "/v1/pronunciation-dictionaries/add-from-rules" and body["name"] == "Sarah UK"
    assert body["rules"] == P.rules()
    kv = json.loads(ctx.db.kv_get(P.KV))
    assert kv == {"id": "PD1", "version_id": "V1", "rules": P.rules_sha()}
    P._STATE.clear()                                             # a restart: kept, no API call at all
    assert P.ensure(ctx, KEY, api=API([])) == P.locators() != []


def test_changed_rules_make_a_new_version_of_the_same_dictionary(ctx, monkeypatch):
    ctx.db.kv_set(P.KV, json.dumps({"id": "PD1", "version_id": "V1", "rules": "oldrules"}))
    api = API([(200, {"id": "PD1", "version_id": "V2", "version_rules_num": len(P.RULES)})])
    assert P.ensure(ctx, KEY, api=api) == [{"pronunciation_dictionary_id": "PD1", "version_id": "V2"}]
    assert api.calls[0][0] == "/v1/pronunciation-dictionaries/PD1/set-rules" and "name" not in api.calls[0][1]


@pytest.mark.parametrize("answer", [(422, {"detail": [{"msg": "bad"}]}), (0, None), (401, {"detail": {
    "status": "missing_permissions"}})])
def test_any_failure_means_no_dictionary_and_no_key_in_the_log(ctx, caplog, answer):
    caplog.set_level(logging.INFO)
    assert P.ensure(ctx, KEY, api=API([answer])) == [] and not P.attached()
    assert ctx.db.kv_get(P.KV) is None
    assert KEY not in caplog.text and "pronunciation dictionary not made" in caplog.text
    assert P.ensure(ctx, "", api=API([])) == []                  # no key: nothing tried


# ---------------------------------------------------------------- attached to the call's voice
class FakeSettings:
    model_fields = {k: None for k in ("voice", "model", "language", "stability", "similarity_boost", "style",
                                      "use_speaker_boost", "speed", "apply_text_normalization")}

    def __init__(self, **kw):
        self.kw = kw


class PronunciationDictionaryLocator:                              # Pipecat 1.18's pydantic model, stand-in
    def __init__(self, pronunciation_dictionary_id, version_id):
        self.pronunciation_dictionary_id, self.version_id = pronunciation_dictionary_id, version_id


class ElevenWithDict:
    Settings = FakeSettings

    def __init__(self, api_key, sample_rate=None, settings=None, text_transforms=None,
                 pronunciation_dictionary_locators=None, **kw):
        self.text_transforms, self.locs = text_transforms, pronunciation_dictionary_locators


class ElevenNoDict:
    Settings = FakeSettings

    def __init__(self, api_key, sample_rate=None, settings=None, text_transforms=None, **kw):
        assert "pronunciation_dictionary_locators" not in kw
        self.text_transforms = text_transforms


def _say(tts, text):
    (_k, fn), = tts.text_transforms
    return asyncio.run(fn(text))


def test_the_websocket_voice_gets_the_dictionary_and_skips_its_own_constfix_respelling():
    P._STATE.update(id="PD1", version_id="V1")
    tts = A.elevenlabs_tts(FLASH, KEY, N.ELEVENLABS_VOICES["lily"], cls=ElevenWithDict)
    assert [(x.pronunciation_dictionary_id, x.version_id) for x in tts.locs] == [("PD1", "V1")]
    assert _say(tts, "It's Sarah from ConstFix, plus VAT.") == "It's Sarah from ConstFix, plus VAT."   # the dict says it


def test_no_dictionary_or_an_older_voice_class_keeps_speak_texts_respelling():
    tts = A.elevenlabs_tts(FLASH, KEY, N.ELEVENLABS_VOICES["lily"], cls=ElevenWithDict)
    assert tts.locs is None and _say(tts, "Sarah from ConstFix.") == "Sarah from Const-fix."
    P._STATE.update(id="PD1", version_id="V1")
    tts = A.elevenlabs_tts(FLASH, KEY, N.ELEVENLABS_VOICES["lily"], cls=ElevenNoDict)
    assert _say(tts, "Sarah from ConstFix.") == "Sarah from Const-fix."


def test_speak_text_skip_only_drops_the_covered_word():
    t = "ConstFix, £120 + VAT, 24/7"
    assert N.speak_text(t) == "Const-fix, a hundred and twenty pounds plus VAT, twenty-four seven"
    assert N.speak_text(t, P.COVERED) == "ConstFix, a hundred and twenty pounds plus VAT, twenty-four seven"


# ---------------------------------------------------------------- our own HTTP speech (clips, benchmark, samples)
def test_http_speech_carries_the_locators_once_ready(monkeypatch):
    import httpx
    sent = []

    class R:
        status_code, content = 200, b"\x00\x00"

    monkeypatch.setattr(httpx, "post", lambda url, **kw: sent.append(kw["json"]) or R())
    fetch = A._eleven_fetch("VOICE", "eleven_flash_v2_5", {"stability": 0.4}, KEY)
    fetch("Mm, okay.")
    assert "pronunciation_dictionary_locators" not in sent[-1]
    P._STATE.update(id="PD1", version_id="V1")
    fetch("Mm, okay.")
    assert sent[-1]["pronunciation_dictionary_locators"] == [{"pronunciation_dictionary_id": "PD1", "version_id": "V1"}]


# ---------------------------------------------------------------- start-up order
def test_startup_makes_the_dictionary_before_the_voice_check(ctx, monkeypatch):
    order = []
    monkeypatch.setenv("ELEVENLABS_API_KEY", KEY)
    monkeypatch.setattr(P, "ensure", lambda c, k: order.append(("dict", k == KEY)) or [])
    monkeypatch.setattr(A, "eleven_resolved", lambda *a, **kw: order.append(("voice", True)))
    A.prewarm_voice({"tts_provider": "elevenlabs"}, ctx, start=lambda fn: fn())
    assert order == [("dict", True), ("voice", True)]


def test_a_dictionary_crash_at_startup_never_stops_the_voice_check(ctx, monkeypatch):
    order = []
    monkeypatch.setenv("ELEVENLABS_API_KEY", KEY)

    def boom(c, k):
        raise RuntimeError("x")
    monkeypatch.setattr(P, "ensure", boom)
    monkeypatch.setattr(A, "eleven_resolved", lambda *a, **kw: order.append("voice"))
    A.prewarm_voice({"tts_provider": "elevenlabs"}, ctx, start=lambda fn: fn())
    assert order == ["voice"]
