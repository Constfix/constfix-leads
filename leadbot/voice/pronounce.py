"""PRONUNCIATION 17 Dec 2026 (Ray on ElevenLabs Creator; RESEARCH-3 3.1): one ElevenLabs pronunciation dictionary,
"Sarah UK", so Sarah says ConstFix, CHAS, RAMS, VAT and London place names the way a Londoner does.

- Alias rules (they work on every model: Flash v2.5 and v4). Made or updated at the voice agent's start, in the
  background (prewarm_voice): POST /v1/pronunciation-dictionaries/add-from-rules once, then /{id}/set-rules whenever
  RULES change - the id, version and a hash of the rules kept in kv voice.pron_dict.
- Attached wherever ElevenLabs takes `pronunciation_dictionary_locators` ([{pronunciation_dictionary_id, version_id}]):
  the stream-input websocket's first message (Pipecat's ElevenLabsTTSService constructor argument), our own HTTP
  speech requests (ack clips, the STT benchmark, /voices samples) and the Text to Dialogue websocket's first message.
- Anything fails -> no locators, everything as before (speak_text still respells ConstFix). Never the key in a log.
Docs: elevenlabs.io/docs/api-reference/pronunciation-dictionaries/create-from-rules, .../rules/set,
      .../text-to-dialogue/ttd-websocket; elevenlabs-js InitializeConnection(Multi).pronunciationDictionaryLocators."""
from __future__ import annotations

import hashlib
import json
import logging

log = logging.getLogger("leadbot.voice.pronounce")

NAME = "Sarah UK"
KV = "voice.pron_dict"
# (written, said) - alias rules. ConstFix also as 'Constfix' (the model may write it so).
RULES = (
    ("ConstFix", "Const-fix"), ("Constfix", "Const-fix"), ("CHAS", "Chaz"), ("RAMS", "rams"), ("VAT", "V A T"),
    ("Southwark", "Suthuk"), ("Holborn", "Hoe-bun"), ("Marylebone", "Marli-bun"), ("Greenwich", "Gren-itch"),
    ("Leicester Square", "Lester Square"), ("Gloucester Road", "Gloster Road"), ("Woolwich", "Wool-itch"),
    ("Plaistow", "Plar-stow"), ("Theydon Bois", "Thaydon Boyz"),
)
# speak_text's own respellings of words the dictionary already covers: skipped while it's attached (no doubling)
COVERED = ("ConstFix",)

_STATE: dict = {}                                        # {'id', 'version_id'} once made / found this process


def rules() -> list[dict]:
    return [{"string_to_replace": w, "type": "alias", "alias": a} for w, a in RULES]


def rules_sha() -> str:
    return hashlib.sha256(json.dumps(rules(), sort_keys=True).encode()).hexdigest()[:16]


def locators() -> list[dict]:
    """[{'pronunciation_dictionary_id', 'version_id'}] while the dictionary is ready, else []."""
    if _STATE.get("id") and _STATE.get("version_id"):
        return [{"pronunciation_dictionary_id": _STATE["id"], "version_id": _STATE["version_id"]}]
    return []


def attached() -> bool:
    return bool(locators())


def accepts_locators(cls) -> bool:
    try:
        import inspect
        return "pronunciation_dictionary_locators" in inspect.signature(cls).parameters
    except (TypeError, ValueError):
        return False


def pipecat_locators(cls) -> list | None:
    """The locators as Pipecat 1.18's PronunciationDictionaryLocator objects for ElevenLabsTTSService(...,
    pronunciation_dictionary_locators=...) - None when not ready or this Pipecat / class doesn't take them."""
    locs = locators()
    if not locs or not accepts_locators(cls):
        return None
    try:
        import importlib
        mod = importlib.import_module(getattr(cls, "__module__", "") or "pipecat.services.elevenlabs.tts")
        L = getattr(mod, "PronunciationDictionaryLocator")
        return [L(**x) for x in locs]
    except Exception:                                    # noqa: BLE001 - no locator class here: leave it off
        return None


def _from_kv(ctx) -> dict | None:
    try:
        d = json.loads(ctx.db.kv_get(KV) or "null") if ctx is not None else None
    except (ValueError, AttributeError):
        return None
    return d if isinstance(d, dict) and d.get("id") and d.get("version_id") else None


def _save(ctx, d: dict) -> None:
    _STATE.update(id=d["id"], version_id=d["version_id"])
    try:
        if ctx is not None:
            ctx.db.kv_set(KV, json.dumps({"id": d["id"], "version_id": d["version_id"], "rules": rules_sha()}))
    except Exception:                                    # noqa: BLE001
        pass


def _why(status: int, body) -> str:
    from .agent import eleven_error
    return f"HTTP {status} {eleven_error(body) if body is not None else ''}".strip()


def ensure(ctx, key: str, api=None) -> list[dict]:
    """Make or update the dictionary (start-up, in the background); the locators, or [] on any failure."""
    if not key:
        return []
    have = _from_kv(ctx)
    if have and have.get("rules") == rules_sha():
        _STATE.update(id=have["id"], version_id=have["version_id"])
        log.info("pronunciation dictionary '%s' ready (%d rules, kept)", NAME, len(RULES))
        return locators()
    if api is None:
        from .agent import ElevenAPI
        api = ElevenAPI(key, timeout=10.0)
    try:
        if have:                                         # rules changed: one new version of the same dictionary
            st, body = api.post(f"/v1/pronunciation-dictionaries/{have['id']}/set-rules", {"rules": rules()})
        else:
            st, body = api.post("/v1/pronunciation-dictionaries/add-from-rules",
                                {"name": NAME, "rules": rules(),
                                 "description": "Sarah's London pronunciations (leadbot, ConstFix)"})
        if st == 200 and isinstance(body, dict) and body.get("id") and body.get("version_id"):
            _save(ctx, body)
            log.info("pronunciation dictionary '%s' %s (%d rules)", NAME, "updated" if have else "made", len(RULES))
            return locators()
        log.warning("pronunciation dictionary not %s: %s - words go as speak_text spells them",
                    "updated" if have else "made", _why(st, body))
    except Exception as e:                               # noqa: BLE001 - never the key
        log.warning("pronunciation dictionary failed: %s", type(e).__name__)
    return []
