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
    assert N.settings(v)["elevenlabs_model"] == "eleven_v4_turbo" == N.DEFAULTS["elevenlabs_model"]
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


FLASH = {"elevenlabs_model": "eleven_flash_v2_5"}                     # the pre-17-Dec model, no model check
GRACE = "LZAcK8Cx5QjdQhfBsJQZ"


@pytest.fixture(autouse=True)
def _fresh_checks():
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED, A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()
    yield
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED, A._CHAIN_PENDING, A._WHY, A._RECHECK):
        memo.clear()


class FakeAPI:
    """ElevenAPI stand-in: get(path, params) / post(path, body) -> (status, json)."""

    def __init__(self, get=None, post=None):
        self._get, self._post, self.calls = get, post, []

    def get(self, path, params=None):
        self.calls.append(("GET", path))
        if self._get is None:
            raise AssertionError("the proven Lily + flash pair must not call the API")
        return self._get(path)

    def post(self, path, body):
        self.calls.append(("POST", path))
        return self._post(path, body) if self._post else (500, None)


NO_NETWORK = FakeAPI()


def inline(fn):                                                      # run the voice add now (not in a thread)
    return fn()


def locked(vid="LZAcK8Cx5QjdQhfBsJQZ", model="eleven_flash_v2_5"):
    """VOICE-LOCK: Sarah's one voice locked and already checked by speaking (no network)."""
    import json as _json
    from types import SimpleNamespace
    db = FakeDB()
    db.kv["voice.locked"] = _json.dumps({"voice_id": vid, "name": "Test", "since": 1, "by": "test"})
    A._ELEVEN_OK[("voice", vid)] = True
    A._RESOLVED[(vid, model)] = (vid, model)
    return SimpleNamespace(db=db)


def test_elevenlabs_built_with_settings_api_at_pipeline_rate():
    tts = A.elevenlabs_tts(FLASH, "k", N.ELEVENLABS_VOICES["lily"], cls=FakeEleven, api=NO_NETWORK,
                           ctx=locked(N.ELEVENLABS_VOICES["lily"]))
    assert tts.sample_rate == A.AUDIO_RATE == 16000                 # = Asterisk slin16: PCM 16 kHz, no 2nd resample
    assert tts.settings.kw == {"voice": "pFZP5JQG7iQjIQuC4Bku", "model": "eleven_flash_v2_5", "stability": 0.4,
                               "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True, "speed": 1.0}
    (_kind, fn), = tts.text_transforms
    assert _kind == "*"
    assert asyncio.run(fn("£120 + VAT on the 31st", "sentence")) == "a hundred and twenty pounds plus VAT on the " \
                                                                    "thirty-first"


def test_elevenlabs_old_pipecat_falls_back_to_the_old_arguments():
    tts = A.elevenlabs_tts(FLASH, "k", "lily", cls=OldEleven, api=NO_NETWORK, ctx=locked(N.ELEVENLABS_VOICES["lily"]))
    assert (tts.voice_id, tts.model, tts.sample_rate) == ("pFZP5JQG7iQjIQuC4Bku", "eleven_flash_v2_5", 16000)


def test_normalising_can_be_switched_off():
    tts = A.elevenlabs_tts({**FLASH, "speak_normalise": False}, "k", "lily", cls=FakeEleven, api=NO_NETWORK,
                           ctx=locked(N.ELEVENLABS_VOICES["lily"]))
    assert tts.text_transforms is None


def test_a_picked_library_voice_is_used_when_the_key_has_it():
    api = FakeAPI(get=lambda p: (200, {"voice_id": "LZAcK8Cx5QjdQhfBsJQZ"}))
    yes = lambda *a: (True, "audio")                                  # noqa: E731 - it SPEAKS (VOICE-V4: required)
    assert A.eleven_pick(FLASH, "k", "grace", api=api, spawn=inline, probe=yes) == ("LZAcK8Cx5QjdQhfBsJQZ",
                                                                                     "eleven_flash_v2_5")
    assert A.eleven_pick(FLASH, "k", "grace", api=api, probe=yes)[0] == "LZAcK8Cx5QjdQhfBsJQZ"
    assert api.calls == [("GET", "/v1/voices/LZAcK8Cx5QjdQhfBsJQZ")]  # checked once per process


def test_a_listed_voice_that_will_not_speak_is_never_used():
    """VOICE-V4 12:06: Grace was listed by the API but every clip in her voice was refused. VOICE-LOCK: no other voice
    instead (Alice speaks here) - Sarah's voice is marked unavailable, nothing is locked, no calls."""
    from types import SimpleNamespace
    api = FakeAPI(get=lambda p: (200, {"voice_id": "LZAcK8Cx5QjdQhfBsJQZ"}))
    alice = N.ELEVENLABS_VOICES["alice"]
    probe = lambda key, vid, model, vs: (vid == alice, "HTTP 402 paid_plan_required")   # noqa: E731
    db = FakeDB()
    got = A.eleven_pick(FLASH, "k", "grace", api=api, ctx=SimpleNamespace(db=db), spawn=inline, probe=probe)
    assert got == ("LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5")             # her voice, never Alice
    assert "voice.locked" not in db.kv and "paid_plan_required" in db.kv["voice.unavailable"]
    assert "paid_plan_required" in A._WHY[("LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5")]


def test_a_call_before_the_spoken_check_is_her_voice_on_flash():
    started = []
    got = A.eleven_pick(FLASH, "k", "grace", api=FakeAPI(get=lambda p: (200, {})), spawn=started.append)
    assert got == ("LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5") and len(started) == 1   # VOICE-LOCK: never Lily


@pytest.mark.parametrize("status", [404, 400, 401, 403, 500, 0])
def test_a_voice_the_key_cannot_use_is_never_swapped_for_another(status):
    api = FakeAPI(get=lambda p: (status, None))
    no = lambda *a: (False, "voice_not_found")                      # noqa: E731 - VOICE-KEY: every spoken check fails
    got = A.eleven_pick(FLASH, "k", "olivia", api=api, spawn=inline, probe=no)
    assert got[0] == "LZAcK8Cx5QjdQhfBsJQZ"                         # VOICE-LOCK: Sarah's voice (Grace), never Lily/Alice
    if status in (401, 403, 500, 0):                                 # no answer / no permission: nothing is added
        assert api.calls == [("GET", "/v1/voices/LZAcK8Cx5QjdQhfBsJQZ")]


MODELS = [{"model_id": "eleven_flash_v2_5", "can_do_text_to_speech": True},
          {"model_id": "eleven_v4_turbo", "can_do_text_to_speech": True}]
V4 = {"elevenlabs_model": "eleven_v4_turbo"}


def test_v4_turbo_used_once_checked_on_the_key_with_this_voice():
    probes = []

    def probe(key, vid, model, vs):
        probes.append((vid, model, vs["stability"]))
        return True, "audio"
    api = FakeAPI(get=lambda p: (200, MODELS))
    assert A.eleven_pick(V4, "k", "lily", api=api, spawn=inline, probe=probe) == (GRACE, "eleven_v4_turbo")
    assert probes == [(GRACE, "eleven_v4_turbo", 0.4)]                # VOICE-LOCK: her voice, whatever is asked
    assert A.eleven_pick(V4, "k", "lily", api=api, probe=probe)[1] == "eleven_v4_turbo" and len(probes) == 1


@pytest.mark.parametrize("models,probe_ok,why", [
    (MODELS[:1], True, "not on this account"),
    ([{"model_id": "eleven_v4_turbo", "can_do_text_to_speech": False}], True, "dialogue only"),
    (MODELS, False, "refused"),
])
def test_v4_refused_keeps_flash_and_says_why(caplog, models, probe_ok, why):
    # VOICE-V4: the models list no longer decides - the spoken check does (12:06 live: the websocket refused v4 with
    # HTTP 400 although the account lists it)
    caplog.set_level("INFO")
    probe = lambda key, vid, model, vs: (model != "eleven_v4_turbo", "InvalidStatus HTTP 400")   # noqa: E731
    got = A.eleven_pick(V4, "sk_secret_9", "grace", api=FakeAPI(get=lambda p: (200, {}) if "/voices/" in p else
                                                                (200, models)),
                        spawn=inline, probe=probe)
    assert got == ("LZAcK8Cx5QjdQhfBsJQZ", "eleven_flash_v2_5")             # Grace stays, on Flash
    assert "HTTP 400" in caplog.text and "sk_secret_9" not in caplog.text


def test_a_call_before_the_check_uses_flash_and_never_waits():
    started = []
    got = A.eleven_pick(V4, "k", "lily", api=FakeAPI(get=lambda p: (200, MODELS)), spawn=started.append)
    assert got[1] == "eleven_flash_v2_5" and len(started) == 1           # checked in the background, once
    A.eleven_pick(V4, "k", "lily", api=FakeAPI(get=lambda p: (200, MODELS)), spawn=started.append)
    assert len(started) == 1
    A._MODEL_PENDING.clear()
    assert A.eleven_pick(V4, "k", "lily", api=FakeAPI(get=lambda p: (0, None)), spawn=inline,
                         probe=lambda *a: (True, "audio"))[1] == "eleven_flash_v2_5"   # models list unreachable


def test_tts_service_routes_elevenlabs_through_the_new_builder(monkeypatch):
    seen = {}
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    for k in ("CARTESIA_API_KEY",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(A, "credit_safe_voice",             # CREDITS: elevenlabs_tts behind the credit-safe chain
                        lambda cfg, key, voice, ctx=None: seen.update(key=key, voice=voice, ctx=ctx) or "tts")
    assert A.tts_service({}, ctx="the call's ctx") == "tts"
    assert seen == {"key": "k", "voice": "LZAcK8Cx5QjdQhfBsJQZ", "ctx": "the call's ctx"}   # Grace by default


def test_grace_by_default_and_lily_if_she_is_not_in_my_voices():
    tts = A.elevenlabs_tts(FLASH, "k", N.DEFAULTS["elevenlabs_voice"], cls=FakeEleven,
                           api=FakeAPI(get=lambda p: (200, {})), spawn=inline, probe=lambda *a: (True, "audio"))
    assert tts.settings.kw["voice"] == "LZAcK8Cx5QjdQhfBsJQZ"
    for memo in (A._ELEVEN_OK, A._RESOLVED, A._CHAIN_PENDING):
        memo.clear()
    tts = A.elevenlabs_tts(FLASH, "k", N.DEFAULTS["elevenlabs_voice"], cls=FakeEleven,
                           api=FakeAPI(get=lambda p: (404, None)), spawn=lambda fn: None)   # add + check: background
    assert tts.settings.kw["voice"] == "LZAcK8Cx5QjdQhfBsJQZ"                 # VOICE-LOCK: her voice on Flash, never Lily


def test_no_key_ever_logged(caplog):
    caplog.set_level("DEBUG")
    A.eleven_pick({"elevenlabs_model": "eleven_v4_turbo"}, "sk_secret_123", "ella",
                  api=FakeAPI(get=lambda p: (401, None)), spawn=inline,
                  probe=lambda *a: (False, "HTTP 401 missing_permissions"))
    assert "sk_secret_123" not in caplog.text


# ---------------------------------------------------------------- adding Grace to Ray's account (approved 17 Dec)
KEY = "sk_test_never_logged"


class FakeDB:
    def __init__(self):
        self.kv, self.events = {}, []

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)

    def kv_set(self, key, value):
        self.kv[key] = value

    def log_event(self, type_, firm_id=None, source=None, data=None):
        self.events.append((type_, source, data))


def eleven_mock(add_status=200, add_body=None, shared=None, account=None, seen=None):
    """httpx.MockTransport playing ElevenLabs: Grace not in the account, then the Voice Library and the add."""
    import json as _json

    import httpx
    shared = [{"voice_id": "someone-else", "public_owner_id": "o0"},
              {"voice_id": GRACE, "public_owner_id": "owner-g", "name": "Grace"}] if shared is None else shared

    def handler(request):
        path = request.url.path
        (seen if seen is not None else []).append((request.method, path, dict(request.url.params),
                                                   request.headers.get("xi-api-key"), request.content or b""))
        if request.method == "GET" and path == "/v1/voices/" + GRACE:
            return httpx.Response(404, json={"detail": {"status": "voice_not_found", "message": "not found"}})
        if request.method == "GET" and path.startswith("/v1/voices/"):
            return httpx.Response(200, json={"voice_id": path.rsplit("/", 1)[1]})
        if request.method == "GET" and path == "/v1/shared-voices":
            return httpx.Response(200, json={"voices": shared, "has_more": False})
        if request.method == "POST" and path == f"/v1/voices/add/owner-g/{GRACE}":
            if request.content:                                       # real httpx: the JSON body
                assert _json.loads(request.content) == {"new_name": "Grace - Sarah"}
            return httpx.Response(add_status, json=add_body if add_body is not None else {"voice_id": "grace-copy-1"})
        if request.method == "GET" and path == "/v1/voices":
            return httpx.Response(200, json={"voices": account or []})
        return httpx.Response(418, json={})
    return httpx.MockTransport(handler)


def _speaks_unless_library_grace(key, vid, model, vs):
    """VOICE-V4: the spoken check - the added copy (any id but the library one) speaks; the library id itself doesn't
    (a free-tier key can't use Voice Library voices through the API without adding them)."""
    return vid != GRACE, "voice_not_found"


def pick(transport, db, now=lambda: 1_000_000.0):
    from types import SimpleNamespace
    api = A.ElevenAPI(KEY, transport=transport)
    return A.eleven_pick(FLASH, KEY, "grace", api=api, ctx=SimpleNamespace(db=db), spawn=inline, now=now,
                         probe=_speaks_unless_library_grace)[0]


def test_grace_added_from_the_voice_library(caplog):
    caplog.set_level("DEBUG")
    db, seen = FakeDB(), []
    assert pick(eleven_mock(seen=seen), db) == "grace-copy-1"         # the added copy's id is what she speaks with
    steps = [(m, p) for m, p, *_ in seen]
    assert steps == [("GET", "/v1/voices/" + GRACE), ("GET", "/v1/shared-voices"),
                     ("POST", f"/v1/voices/add/owner-g/{GRACE}")]
    assert seen[1][2] == {"search": "Grace", "page_size": "100"}
    assert all(k == KEY for *_, k, _b in seen)                        # the key only ever travels in the header
    assert db.kv["voice.elevenlabs_added_id"] == "grace-copy-1" and db.kv["voice.elevenlabs_added_for"] == GRACE
    assert db.events == [("voice_added", "voice", {"voice": "grace", "ok": True, "status": 200}),
                         ("voice_locked", "voice", {"name": "Grace", "by": "first spoken check (Grace, automatic)",
                                                    "was": None})]        # VOICE-LOCK: her copy seeds the lock
    import json as _json
    assert _json.loads(db.kv["voice.locked"])["voice_id"] == "grace-copy-1"
    assert KEY not in caplog.text
    # the next call in this process: no more requests; a new process: the stored copy, checked once, no add
    assert pick(eleven_mock(seen=(again := [])), db) == "grace-copy-1" and again == []
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._RESOLVED):
        memo.clear()
    assert pick(eleven_mock(seen=(fresh := [])), db) == "grace-copy-1"
    assert [(m, p) for m, p, *_ in fresh] == [("GET", "/v1/voices/grace-copy-1")]


def test_grace_already_added_counts_as_done():
    db = FakeDB()
    copy = {"voice_id": "grace-mine", "name": "Grace - Sarah", "sharing": {"original_voice_id": GRACE}}
    got = pick(eleven_mock(add_status=400, add_body={"detail": {"status": "voice_already_added", "message": "x"}},
                           account=[{"voice_id": "other", "name": "Rachel"}, copy]), db)
    assert got == "grace-mine"
    assert db.events[0] == ("voice_added", "voice", {"voice": "grace", "ok": True, "status": 400})
    assert [e[0] for e in db.events] == ["voice_added", "voice_locked"]


def test_grace_not_in_the_voice_library_search_means_no_voice_not_another():
    db, seen = FakeDB(), []
    got = pick(eleven_mock(shared=[{"voice_id": "someone-else", "public_owner_id": "o0"}], seen=seen), db)
    assert got == GRACE and "voice.unavailable" in db.kv                # VOICE-LOCK: no calls, never Alice / Lily
    assert "voice.locked" not in db.kv
    assert not any(m == "POST" for m, *_ in seen)                     # nothing added
    assert [e for e in db.events if e[0] == "voice_added"] == [("voice_added", "voice", {"voice": "grace", "ok": False,
                                                                                       "status": "not_shared"})]


def test_voice_slot_limit_means_no_voice_and_says_why(caplog):
    caplog.set_level("DEBUG")
    db = FakeDB()
    got = pick(eleven_mock(add_status=400, add_body={"detail": {"status": "voice_limit_reached",
                                                               "message": "You have reached your voice limit"}}), db)
    assert got == GRACE and "voice.unavailable" in db.kv                # VOICE-LOCK: never another voice
    assert [e for e in db.events if e[0] == "voice_added"] == [("voice_added", "voice", {"voice": "grace", "ok": False,
                                                                                       "status": 400})]
    assert "voice_limit_reached" in caplog.text and "400" in caplog.text and KEY not in caplog.text
    assert "voice.elevenlabs_added_id" not in db.kv


def test_a_failed_add_is_tried_at_most_once_a_day():
    db, slot_full = FakeDB(), {"detail": {"status": "voice_limit_reached"}}
    assert pick(eleven_mock(add_status=400, add_body=slot_full), db) == GRACE        # VOICE-LOCK: never Alice
    seen = []
    assert pick(eleven_mock(add_status=400, add_body=slot_full, seen=seen), db) == GRACE
    assert seen == []                                                 # same process: not again
    for memo in (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._RESOLVED):
        memo.clear()
    db.kv.pop("voice.elevenlabs_resolved", None)
    pick(eleven_mock(seen=(restart := [])), db, now=lambda: 1_000_000.0 + 3600)
    assert not any(p == "/v1/shared-voices" for _m, p, *_ in restart)  # a restart within the day: not again
    pick(eleven_mock(seen=(tomorrow := [])), db, now=lambda: 1_000_000.0 + 86_401)
    assert any(m == "POST" for m, *_ in tomorrow)                     # a day later: tried once more
    assert len([e for e in db.events if e[0] == "voice_added"]) == 2


def test_the_add_never_holds_up_the_call():
    started = []
    got = A.eleven_pick(FLASH, KEY, "grace", api=A.ElevenAPI(KEY, transport=eleven_mock()), spawn=started.append)
    assert got[0] == GRACE and len(started) == 2   # VOICE-LOCK: her voice on Flash now; the add + the spoken check run
    #                                                 in the background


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


def test_startup_checks_and_adds_the_voice_before_the_first_call(monkeypatch):
    seen = []
    monkeypatch.setenv("ELEVENLABS_API_KEY", KEY)
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    monkeypatch.setattr(A, "eleven_pick", lambda cfg, key, voice, ctx=None, spawn=None: seen.append(
        (key == KEY, voice, ctx, spawn(lambda: "added"))))
    A.prewarm_voice({}, ctx="ctx", start=inline)
    assert seen == [(True, GRACE, "ctx", "added")]                  # the add runs inside the start-up thread
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    A.prewarm_voice({}, ctx="ctx", start=inline)
    assert len(seen) == 1                                           # no ElevenLabs key: nothing to check
    assert "prewarm_voice(c, ctx)" in __import__("inspect").getsource(A._run)


# ---------------------------------------------------------------- whole sentences to the voice (Ray's benchmark)
def run_turn(items, delays=None, join_s=0.05, cut=lambda: False):
    """Feed (sentence, end) items with delays (s) before each; answer what the voice got and when the call ended."""
    async def go():
        q, said = asyncio.Queue(), []

        async def feed():
            for i, it in enumerate([*items, None]):
                await asyncio.sleep((delays or [])[i] if i < len(delays or []) else 0)
                q.put_nowait(it)

        async def say(c):
            said.append(c)

        async def finish():
            said.append("<END>")
        await asyncio.gather(feed(), A.speak_turn(q, say, finish, join_s=join_s, cut=cut))
        return said
    return asyncio.run(go())


def test_a_reaction_is_said_with_the_first_sentence():
    assert run_turn([("Got it. Um,", False), ("so who looks after repairs there?", False), ("Thanks.", True)]) == [
        "Got it. Um, so who looks after repairs there?", "Thanks.", "<END>"]
    assert run_turn([("Right.", False), ("That's fine.", False)]) == ["Right. That's fine."]


def test_a_slow_sentence_does_not_hold_the_reaction_back():
    assert run_turn([("Right.", False), ("That's fine.", False)], delays=[0, 0.2]) == ["Right.", "That's fine."]


def test_only_the_first_short_piece_waits_and_questions_are_never_held():
    assert run_turn([("Is that okay?", False), ("Great.", False)]) == ["Is that okay?", "Great."]
    assert run_turn([("Yes.", True)]) == ["Yes.", "<END>"]                     # a whole answer goes at once
    assert run_turn([("Right.", False)]) == ["Right."]                        # nothing followed: said anyway
    assert run_turn([("Right.", False)], cut=lambda: True) == []              # the caller barged in: dropped


def test_sentences_split_only_at_real_ends():
    assert N.split_sentences("We start at 9 a.m. tomorrow. Is that okay? ") == (
        ["We start at 9 a.m. tomorrow.", "Is that okay?"], "")
    assert N.split_sentences("e.g. a lock change, then a door. Th") == (["e.g. a lock change, then a door."], "Th")
    assert N.split_sentences("one, two, three") == ([], "one, two, three")   # never at a comma
    assert N.split_sentences("Goodbye. [END]") == (["Goodbye."], "[END]")


def test_questions_keep_their_question_mark_and_sentences_their_full_stop():
    for q in ("Shall we say 9am?", "Is Mon 21 Dec okay?", "Can I ask who looks after repairs at ConstFix Ltd?",
              "Is it £120 + VAT?", "Right?", "Is 020 3290 8568 the best number?"):
        assert N.speak_text(q).endswith("?") and N.speak_text(q).count("?") == q.count("?")
    for st in ("We can come on 21 Dec.", "It takes 2 hrs.", "That's ConstFix Ltd.", "Call 020 3290 8568."):
        assert N.speak_text(st).endswith(".")
    assert "<break" not in N.speak_text("Got it. Um, so who manages it?")   # no SSML: commas make the pauses
