"""SARAH-TEACH 18 Dec (Ray: 'give Sarah the knowledge of how to be as human as possible, instantly'): the whole
pattern at once - script.HUMAN_PLAYBOOK, the real-call numbers plus 27 short example exchanges WRITTEN FOR HER in a UK
repairs setting with the real calls' rhythm, in the cached part of her prompt behind limits voice.human_playbook
('robot' = robot calls + Ray's own test phone). Never a line copied from a call, never a name, number or address; the
AI rules, the approved lines and the opt-out are unchanged. Fake firms and a fake model only."""
import re

import pytest
import yaml

from leadbot.voice import calls, consent, human_reference as hr, loopback, script
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

PB = script.HUMAN_PLAYBOOK
PAIRS = [ln.split(" / You: ", 1) for ln in PB.splitlines() if " / You: " in ln]
KNOWN = {"Sarah", "ConstFix", "ConstFix's", "AI", "I", "I'm", "I'll", "I've", "Okay", "Oh", "Them", "You", "Yes", "Yeah", "No", "Sure",
         "Right", "Mm", "Sorry", "Good", "Grim", "Isn't", "Anyway", "Ring", "Depends", "Could", "Who", "What",
         "We", "We've", "We're", "Do", "How", "Are", "Our", "Can", "Hang", "Send", "Is", "That's", "Mostly", "Doors",
         "Me", "Will", "Hi", "So", "Fair", "Real", "Didn't", "Busy", "They", "Goodbyes", "React", "Answer", "Their",
         "Copy", "Measured", "END", "It's", "The", "Otherwise", "Don't"}


def test_the_block_is_the_whole_pattern_with_the_honesty_lines():
    assert PB.startswith("How real people sound on the phone")
    for want in ("Copy the rhythm only: never copy a fact from these lines",
                 "you are still ConstFix's AI assistant and say so whenever asked",
                 "you never claim a life of your own",
                 "React first in one to three words", "Real sentences are about five words",
                 "'Sorry?' - two words", "'Who's this?' gets your name in a few words",
                 "Goodbyes are quick"):
        assert want in PB, want
    assert 25 <= len(PAIRS) <= 40 and len(PB.split()) <= 600


def test_no_names_numbers_emails_or_places_in_it():
    assert not re.search(r"\d", PB) and "@" not in PB and " dot " not in PB
    for ln in PB.splitlines():
        for s in re.split(r"(?<=[.?!:])\s+|\s/\s", ln):
            for w in s.split()[1:]:
                if w.startswith("'"):                                    # a quoted line starts a sentence
                    continue
                w = w.strip(".,?!:'()[]-")
                assert not (w[:1].isupper() and w not in KNOWN), (w, ln)


def test_never_a_line_copied_from_a_real_call():
    real = {" ".join(t.lower().split()) for e in hr.exchanges() for _, t in e["lines"] if len(t.split()) >= 3}
    low = " ".join(PB.lower().split())
    assert not [t for t in real if t in low]


@pytest.mark.parametrize("them, you", PAIRS)
def test_every_example_reply_is_short_and_passes_her_own_checks(them, you):
    said = you.replace(" [END]", "")
    assert script.check_reply(said) == (said, None), said              # no price, time, invented fact, ...
    assert not script.LIFE_CLAIM.search(said), said                      # never a life of her own
    assert len(said.split()) <= 14 and len(them.split()) <= 10            # the reason and the price rule: 13-14


def test_ending_examples_follow_her_end_rule():
    ends = [y for _t, y in PAIRS if y.endswith("[END]")]
    assert len(ends) == 3 and not any(re.search(r"(?i)\b(?:bye|thanks|thank you)\b", y) for y in ends)


# ---------------------------------------------------------------- in the prompt: gated, cached part, rules unchanged
def test_off_by_default_and_in_the_cached_part_when_on():
    off = script.system_prompt("Oak Ltd", None, True)
    on = script.system_prompt("Oak Ltd", None, True, human_playbook=True)
    assert PB not in off and PB in on
    assert on.index(script.TALK_EXAMPLES) < on.index(PB) < on.index("Why you called:")     # shared, before the call's
    assert on.replace(PB, "") == off                                                         # own part; nothing else
    for p in (on, script.system_prompt("Oak Ltd", None, False, human_playbook=True)):        # moves
        assert "say truthfully that you are ConstFix's automated calling assistant" in p
        assert "Never claim to be human and never imply it." in p and "Never invent a personal life" in p
    assert script.wording_approved()                                       # every approved line, word for word
    assert not any(PB[:60] in t for t in script.APPROVED_TEXTS)


LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")
_N = [0]


def _session(ctx, robot=True):
    _N[0] += 1
    token = (loopback.TOKEN_PREFIX if robot else "tok-teach-") + f"p{_N[0]}"
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, token, "sip", "dialing"))
    return CallSession(ctx, call, llm=lambda system, user: iter(["Okay."]))


@pytest.fixture
def limit(monkeypatch):
    real = session_mod._vlimit
    vals = {}

    def setter(key, value):
        vals[key] = value
        monkeypatch.setattr(session_mod, "_vlimit",
                            lambda ctx, k, default: vals[k] if k in vals else real(ctx, k, default))
    return setter


def test_robot_calls_get_it_real_calls_do_not_until_ray_says(ctx):
    assert PB in _session(ctx, robot=True)._system()
    assert PB not in _session(ctx, robot=False)._system()


def test_the_switch_turns_it_on_everywhere_or_off(ctx, limit):
    limit("human_playbook", True)
    assert PB in _session(ctx, robot=False)._system()
    limit("human_playbook", False)
    assert PB not in _session(ctx, robot=True)._system()


def test_live_setting_is_robot_only():
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["human_playbook"] == "robot"


def test_it_rides_in_the_prompt_cache_shared_by_every_call():
    from leadbot.voice.session import split_system
    a = split_system(script.system_prompt("Oak Ltd", "the property manager", True, human_playbook=True))
    b = split_system(script.system_prompt("Birch Lettings Ltd", None, True, human_playbook=True))
    assert PB in a[0] and PB not in a[1] and a[0] == b[0]        # one cached prefix for every robot call
