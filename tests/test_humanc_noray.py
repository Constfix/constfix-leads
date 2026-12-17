"""HUMAN-C 17 Dec - Ray's decisions in chat (relayed by the coordinator):
  - 10:35 UK 'dont say ray say ur self': Sarah never says 'Ray' on a call. She speaks for herself ('I'll make a note',
    'I'll pass that on') and the company ('we'll send that over'); a person calling back is 'one of the team'. Every
    approved text, the prompt and every model reply (check_reply rewrites) - internal notes may still say Ray;
  - ~10:30 UK, option A: asked 'are you an AI / a robot?' -> 'Yes, I am. I'm ConstFix's AI assistant ...'; asked
    'are you a person / human / real?' -> the line that says 'not a person' first (so 'Yes, I am' is never heard as
    'yes, a person'). Both in code, never the model; both word for word;
  - ~10:40 UK: 'is this recorded?' -> 'No, the call isn't being recorded.' (no audio is kept - true); 'is it written
    down / kept?' -> the truth: a written note is kept. Never denied.
Fake firms and a fake model only."""
import re

import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Office,yes,yes\n")


def session(ctx, reply="Sure."):
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, "tok-noray", "sip", "dialing"))
    s = CallSession(ctx, call, llm=lambda system, user: reply)
    s.opening()
    return s


# ---------------------------------------------------------------- never 'Ray' on a call
def test_no_approved_text_says_ray():
    for t in script.APPROVED_TEXTS:
        assert not re.search(r"\bRay\b", t), t
    assert script.wording_approved()
    for t in (script.voicemail(True), script.voicemail(False), script.close(), script.opt_out_close(),
              script.error_close(), script.unbriefed_line(), script.opening(True), script.opening(False)):
        assert not re.search(r"\bRay\b", t), t


def test_the_prompt_only_names_ray_to_say_never_say_ray():
    for briefed in (True, False):
        p = script.system_prompt("Oak Block Management Ltd", None, briefed) + script.opening_task(briefed)
        said = [m.group(0) for m in re.finditer(r".{0,30}\bRay\b.{0,30}", p)]
        assert all("Never say Ray" in x or "Ray confirmed" in x for x in said), said
        assert "Never say Ray or any staff name: speak for yourself" in p


@pytest.mark.parametrize("raw,want", [
    ("Ray will send that over.", "We'll send that over."),
    ("I'll pass that to Ray.", "I'll pass that on."),
    ("Ray can give you a ring himself.", "I can get one of the team to give you a ring."),
    ("Ray, our manager, can call you back.", "I can get one of the team to give you a ring."),
    ("Shall Ray send our insurance over?", "Shall we send our insurance over?"),
    ("Would it help if Ray sent our details over?", "Would it help if we sent our details over?"),
    ("Ray's team can quote it.", "Our team can quote it."),
    ("Ray sends the RAMS.", "We send the RAMS."),
    ("I'll email you the details.", "We'll email you the details."),
    ("I'll call you back myself.", "We'll give you a ring."),
    ("You could speak to Ray about that.", "You could speak to one of the team about that."),
])
def test_a_model_reply_never_says_ray(raw, want):
    said, why = script.check_reply(raw)
    assert (said, why) == (want, None) and "Ray" not in said


def test_one_of_the_team_ringing_is_fine_but_she_is_never_one_of_the_team():
    assert script.check_reply("I can get one of the team to give you a ring.")[1] is None
    assert script.check_reply("I'm one of the team.") == (script.AI_TRUTH, "claimed to be a person / personal details")


# ---------------------------------------------------------------- the truth when asked, in code
@pytest.mark.parametrize("asked,line", [
    ("Are you a robot?", "AI_DISCLOSURE"), ("Is this AI?", "AI_DISCLOSURE"), ("Are you a bot?", "AI_DISCLOSURE"),
    ("You sound like a robot", "AI_DISCLOSURE"), ("Am I talking to a real person?", "AI_TRUTH"),
    ("Are you human?", "AI_TRUTH"), ("Are you a real person or a robot?", "AI_TRUTH"),
    ("Who am I speaking to?", "AI_TRUTH"), ("Is this a recording?", "AI_TRUTH"),
])
def test_asked_she_always_says_she_is_an_ai_and_yes_i_am_only_answers_are_you_an_ai(ctx, asked, line):
    s = session(ctx, reply="Yes, I'm a real person.")                   # the model is never asked
    want = getattr(script, line)
    assert s.hear(asked) == (want, False)
    assert ("AI assistant" in want) or ("automated calling assistant, not a person" in want)


def test_the_disclosure_lines_are_word_for_word():
    assert script.AI_DISCLOSURE == ("Yes, I am. I'm ConstFix's AI assistant, calling about getting us onto your "
                                    "contractor list. Happy to carry on, or I can get one of the team to ring you if "
                                    "you'd rather?")
    for line in (script.AI_DISCLOSURE, script.AI_TRUTH):
        assert script.spoken(line) == line and script.check_reply(line) == (line, None)
        assert script.AI_DISCLOSURE in script.APPROVED_TEXTS and script.AI_TRUTH in script.APPROVED_TEXTS


# ---------------------------------------------------------------- recorded? written down?
@pytest.mark.parametrize("asked,want", [
    ("Is this call being recorded?", "No, the call isn't being recorded."),
    ("Are you recording this?", "No, the call isn't being recorded."),
    ("Are you writing this down?", "Our system keeps a written note of what we say, so we can follow up properly."),
    ("Is what I say being stored?", "Our system keeps a written note of what we say, so we can follow up properly."),
    ("Is this recorded or transcribed?", "No, the call isn't being recorded. Our system keeps a written note of what "
                                         "we say, so we can follow up properly."),
])
def test_recorded_and_written_down_get_the_truth_in_code(ctx, asked, want):
    s = session(ctx, reply="Of course not, nothing is kept.")            # the model never answers this
    assert s.hear(asked) == (want, False)
    assert s.transcript[-1]["note"] == "asked about recording / notes"


def test_the_written_note_is_never_denied():
    for t in ("We don't keep any notes.", "Nothing is written down."):
        assert script.NOTES_KEPT not in t                                 # the model's denial never stands in
    assert script.RECORDING_NO in script.APPROVED_TEXTS and script.NOTES_KEPT in script.APPROVED_TEXTS
