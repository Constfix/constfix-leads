"""Emotion (Ray 17 Dec 10:33: 'our sarah should have emotions'): Eleven v4 Turbo audio tags from an allowlist, for the
voice only - stripped on Flash (it would read '[laughs]' out), never in the transcript, never what check_reply sees,
never on Ray's fixed lines, never next to a number / price, at most one a sentence and two a turn. Fakes only."""
import asyncio

import pytest
import yaml
from pathlib import Path

from leadbot.voice import agent as A
from leadbot.voice import calls, consent, script
from leadbot.voice import naturalness as N
from leadbot.voice.session import CallSession

ROOT = Path(__file__).resolve().parents[1]
LIST = ("Number,What they do,Company,Who to call,consent\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes\n")


def _call(ctx, tok="tokemo"):
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                         "(?,?,?,?,?,datetime('now'))", (cid, tok, "sip", 0, "dialing"))


def model(*pieces):
    return lambda system, user: iter(pieces)


def transform(tts_model, allow=None):
    (_kind, fn), = A.speak_transforms(tts_model, allow)
    return lambda text: asyncio.run(fn(text, "sentence"))


# ---------------------------------------------------------------- Flash never hears a tag
@pytest.mark.parametrize("m", ["eleven_flash_v2_5", "eleven_turbo_v2_5", "eleven_multilingual_v2", None])
def test_tags_are_stripped_on_models_without_tags(m):
    say = transform(m)
    assert say("[warmly] Oh, lovely. [chuckles] That's great.") == "Oh, lovely. That's great."
    assert say("[laughs] Ha, fair enough.") == "Ha, fair enough."
    assert "[" not in say("[sighs] [whispers] a stray ] bracket [")
    assert not N.model_takes_tags(m)


def test_a_flash_voice_built_from_a_v4_config_speaks_no_tags():
    p = A.VoicePolicy("eleven_flash_v2_5", {"emotion": True})
    assert p.turn("[warmly] Oh, lovely.", [2]) == "Oh, lovely." and p.stats == {"tags_spoken": 0, "tags_dropped": 1}


# ---------------------------------------------------------------- v4: the allowlist, one a sentence, two a turn
def test_only_allowlisted_tags_reach_v4():
    say = transform("eleven_v4_turbo")
    assert say("[warmly] Oh, lovely.") == "[warmly] Oh, lovely."
    assert say("[shouts] Oh, lovely.") == "Oh, lovely."                       # not on the list: gone
    assert say("[whispers] [sympathetic] Oh no, sorry to hear that.") == "[sympathetic] Oh no, sorry to hear that."
    assert say("[Laughs Softly] Fair enough.") == "[laughs softly] Fair enough."
    assert say("[warmly] Oh, lovely [cheerfully] thanks.") == "[warmly] Oh, lovely thanks."    # one a sentence
    assert set(N.EMOTION_TAGS) == {"[warmly]", "[cheerfully]", "[laughs softly]", "[chuckles]", "[sympathetic]",
                                   "[apologetically]", "[curious]", "[relieved]", "[thoughtful]"}


def test_no_tag_next_to_a_number_price_or_email():
    say = transform("eleven_v4_turbo")
    assert say("[cheerfully] It's £120 + VAT.") == "It's a hundred and twenty pounds plus VAT."
    assert say("[warmly] Call 020 3290 8568.").startswith("Call oh-two-oh")
    assert "[" not in say("[warmly] It's sales@constfix.co.uk.")


def test_two_tags_a_turn_at_most():
    async def go():
        q, said = asyncio.Queue(), []
        for it in [("[warmly] Oh, lovely.", False), ("[curious] Who looks after repairs?", False),
                   ("[cheerfully] Brilliant.", False), ("[relieved] Great.", False), None]:
            q.put_nowait(it)
        voice = A.VoicePolicy("eleven_v4_turbo", {})

        async def say(c):
            said.append(c)

        async def finish():
            pass
        await A.speak_turn(q, say, finish, join_s=0.01, voice=voice)
        return said, voice.stats
    said, stats = asyncio.run(go())
    assert said == ["[warmly] Oh, lovely. [curious] Who looks after repairs?", "Brilliant.", "Great."]
    assert stats == {"tags_spoken": 2, "tags_dropped": 2}


def test_limits_narrow_or_switch_off_the_tags():
    v = yaml.safe_load((ROOT / "config/limits.yaml").read_text())["voice"]
    assert v["elevenlabs_model"] == "eleven_v4_turbo" and N.emotion_tags(v) == N.EMOTION_TAGS
    assert N.emotion_tags({"emotion_tags": ["warmly", "made-up"]}) == ("[warmly]",)
    assert N.emotion_tags({"emotion": False}) == ()
    p = A.VoicePolicy("eleven_v4_turbo", {"emotion_tags": ["warmly"]})
    assert p.turn("[chuckles] Ha. [warmly] Oh, lovely.", [2]) == "Ha. [warmly] Oh, lovely."
    assert transform("eleven_v4_turbo", ("[warmly]",))("[chuckles] Ha.") == "Ha."


# ---------------------------------------------------------------- the transcript and check_reply never see a tag
def test_transcript_and_check_reply_are_tag_free(ctx, monkeypatch):
    seen = []
    real = script.check_reply
    monkeypatch.setattr(script, "check_reply", lambda t, c=None, **kw: seen.append(t) or real(t, c, **kw))
    s = CallSession(ctx, _call(ctx), llm=model("[warmly] Oh, lovely. ", "[curious] Who looks after ",
                                                "your contractors at the moment?"))
    out = [c for c, _e in s.hear_stream("Yes, that could be of interest.")]
    assert out[0] == "[warmly] Oh, lovely." and out[1].startswith("[curious] Who looks after")
    assert seen and not any("[" in t for t in seen)
    said = [t["text"] for t in s.transcript if t["who"] == "ai"]
    assert said and not any("[" in t for t in said)
    assert "Oh, lovely." in said[-1]


def test_fixed_lines_never_get_a_tag(ctx):
    # a model sentence that claims to be a person is replaced by Ray's AI line: said exactly, no tag
    s = CallSession(ctx, _call(ctx), llm=model("[warmly] I'm a real person, honestly."))
    out = [c for c, _e in s.hear_stream("Have you got a minute?")]
    assert out and not any("[" in c for c in out) and not any("real person" in c for c in out)
    # in-code answers (the truth about being an AI) never come from the model and never carry a tag
    s2 = CallSession(ctx, _call(ctx, "tokemo2"), llm=lambda *a: pytest.fail("the truth never comes from the model"))
    assert all("[" not in c for c, _e in s2.hear_stream("Am I talking to a real person?"))
    assert N.with_tag("[warmly]", "Our number is 020 3290 8568.") == "Our number is 020 3290 8568."


# ---------------------------------------------------------------- acknowledgement clips, metrics
def test_ack_clips_are_warm_on_v4_only():
    assert N.ack_tts_text("Mm, okay.", "eleven_v4_turbo") == "[warmly] Mm, okay."
    assert N.ack_tts_text("Okay.", "eleven_v4_turbo") == "[warmly] Okay."           # SARAH-ACKS 7/: was 'Got it.' 
    assert N.ack_tts_text("Sure.", "eleven_v4_turbo") == "Sure."
    assert N.ack_tts_text("Mm, okay.", "eleven_flash_v2_5") == "Mm, okay."
    assert N.ack_tts_text("Mm, okay.", "eleven_v4_turbo", {"emotion": False}) == "Mm, okay."


def test_metrics_carry_the_model_and_tags():
    class Svc:
        pass
    svc = Svc()
    svc.leadbot_voice = A.VoicePolicy("eleven_v4_turbo", {})
    svc.leadbot_voice.turn("[warmly] Oh, lovely. [chuckles] Ha.", [2])
    assert A.voice_metrics({"tts": svc}) == {"tts_model": "eleven_v4_turbo", "tags_spoken": 2, "tags_dropped": 0}
    assert A.voice_metrics({"tts": object()}) == {}


def test_every_built_voice_carries_its_policy():
    class Plain:
        def __init__(self, voice_id, text_transforms=None):
            self.voice_id = voice_id
    svc = A.spoken_voice(Plain, {}, voice_id="v")                            # Piper etc.: no model, no tags
    assert svc.leadbot_voice.can_tag is False
    svc = A.spoken_voice(Plain, {}, tts_model="eleven_v4_turbo", voice_id="v")
    assert svc.leadbot_voice.can_tag is True and svc.leadbot_voice.model == "eleven_v4_turbo"


def test_start_up_and_the_ack_clips_agree_on_voice_and_model(monkeypatch):
    calls_ = []
    monkeypatch.setattr(A, "eleven_pick", lambda cfg, key, voice, ctx=None, spawn=None: calls_.append(spawn(lambda: 1))
                        or ("grace-copy", "eleven_v4_turbo"))
    assert A.eleven_resolved({}, "k", "grace") == ("grace-copy", "eleven_v4_turbo") and calls_ == [1]
