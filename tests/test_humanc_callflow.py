"""HUMAN-C 17 Dec - how the call goes (SALES-STYLE / SALES-RESEARCH-2 rules, coordinator: HUMAN-C owns system_prompt):
  - the prompt carries the call flow (ask who adds contractors, small ask, panel / procurement / portal / fee / board
    answers, Ray sends everything, one clear next step, a no is a no) and example exchanges that obey every limit;
  - code backs it: a model turn stops at its question / ~40 words / 3 full sentences (a goodbye after it still ends
    the call); money said in words is checked like digits; 'I'll email' -> 'Ray will email'; no pretend earlier call,
    no personal mobiles, no portal-marketplace claim, no accreditation outside the facts.
Fake firms and a fake model only: nothing leaves the machine."""
import re

import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,yes\n")


def session(ctx, reply):
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, "tok-flow", "sip", "dialing"))
    s = CallSession(ctx, call, llm=lambda system, user: iter([reply]))
    s.opening()
    return s


# ---------------------------------------------------------------- the prompt
def test_the_prompt_carries_the_call_flow_and_keeps_every_rule():
    p = script.system_prompt("Oak Block Management Ltd", None, False)
    # Ray 17 Dec 14:44: his own prompt is the call flow now; HOUSE_RULES keeps what code enforces anyway
    for must in ["# How a call goes", "Ask how that works on their side", "who they use now for repairs",
                 "Agree a clear next step", "Repeat the next step back in one line", "# Pushback",
                 "Push back gently once at most", "never a person's name", "Never pretend you've spoken before",
                 "A no is a no", "I can get one of the team to give you a ring", "Read an email address back once",
                 "the day and time THEY choose", "never knock another firm",
                 # what was there stays
                 "Never claim to be human", "Never promise an arrival or response time", "Never discuss gas",
                 "Never claim fire-door certification", "Use ONLY these facts"]:
        assert must in p, must
    assert p.index("# How you sound") < p.index("# How a call goes") < p.index("Use ONLY these facts")


def test_every_example_line_obeys_the_limits_and_ends_where_a_turn_would():
    you = re.findall(r"You: (.+)", script.CALL_FLOW + script.EMOTION)
    assert len(you) >= 5
    for line in you:
        said, why = script.check_reply(line)
        assert why is None and said == script.spoken(line), line                    # (an emotion tag is the voice's)
        assert len(line.split()) <= script.TURN_MAX_WORDS, line
        assert line.endswith("?") and line.count("?") - line.count(", right?") == 1, line   # one real question


# ---------------------------------------------------------------- code backs it
@pytest.mark.parametrize("text", ["That would be about eighty pounds.", "It's fifty quid an hour.",
                                  "Roughly two grand for that.", "A hundred and fifty pounds plus VAT.",
                                  "We'd do it for a tenner."])
def test_money_said_in_words_is_checked_like_digits(text):
    assert script.check_reply(text) == (script.FALLBACK, "price")


@pytest.mark.parametrize("text", ["We've got five million pounds public liability cover.",
                                  "We have £5m public liability and £10m employers' liability.",
                                  "That sounds grand, thanks."])
def test_the_approved_money_still_passes_in_words_or_digits(text):
    assert script.check_reply(text) == (text, None)


def test_sarah_never_sends_anything_herself():
    assert script.check_reply("Lovely, I'll email you our details.") == ("Lovely, we'll email you our details.",
                                                                         None)
    assert script.check_reply("And I will send them over.")[0] == "And we'll send them over."


@pytest.mark.parametrize("text,why", [
    ("Hi, I'm returning your call.", "prior contact"), ("She's expecting my call.", "prior contact"),
    ("As we discussed, we'd love to help.", "prior contact"),
    ("Could I take your mobile number?", "personal contact"), ("What's her personal email?", "personal contact"),
    ("We're already on Fixflo.", "portal claim"), ("We're on the Fixflo marketplace.", "portal claim"),
    ("We're Constructionline gold members.", "accreditation"), ("We're NICEIC approved.", "accreditation"),
    ("We're ISO 9001 certified.", "fire-door certification"),          # certif* is caught first: still blocked
    ("Our Christmas slots are filling up.", "pressure"),
    ("We could do the first job for free.", "free work"), ("Your first visit is on us.", "free work"),
    ("We offer a free trial job.", "free work"),
    # Ray's NDA rule: roles only - she never asks for a person's name
    ("Great, and what's their name?", "asks for a name"), ("Could I take your name?", "asks for a name"),
    ("Who should I address it to?", "asks for a name"), ("Who should Ray mark it for?", "asks for a name"),
    ("What's the manager's name?", "asks for a name"), ("And who do I ask for?", "asks for a name"),
])
def test_research_rules_are_enforced_in_code(text, why):
    assert script.check_reply(text) == (script.FALLBACK, why)


@pytest.mark.parametrize("text", ["We're SafeContractor and CHAS accredited.",
                                  "Would you be happy to add us as a contractor on Fixflo?",
                                  "Who looks after adding new contractors there?",
                                  "Shall we send our insurance and accreditations over?",
                                  "Which day would suit you for a call back?",
                                  "Shall we mark it for the maintenance team, or block management?",
                                  "Which team looks after contractors there?",
                                  "Feel free to ask anything about us.",
                                  "It depends on the job, the team quotes properly once they know what's needed."])
def test_the_honest_answers_still_pass(text):
    assert script.check_reply(text) == (text, None)


# ---------------------------------------------------------------- one question, then listen
def test_a_turn_stops_at_its_question(ctx):
    s = session(ctx, "Ah, got it. We do lots of block repairs. Who looks after contractors there? "
                     "Also, do you use Fixflo? And how many blocks do you manage?")
    said, end = s.hear("We manage blocks in Croydon.")
    assert said == "Ah, got it. We do lots of block repairs. Who looks after contractors there?" and not end
    assert "Which team looks after contractors there?" in script.CALL_FLOW                       # roles, not names
    assert s.transcript[-1]["note"].startswith("trimmed")


def test_a_long_turn_stops_after_about_forty_words(ctx):
    # TALK-FIX 17 Dec (Ray's test #7: replies ran long): ~25 words / 2 sentences now, so this stops after the first
    long = ("We look after leaks and escape of water, doors and locks, decorating and flooring, roofs and gutters "
            "for lots of blocks right across London and the towns around it. We have a big team. We also do voids. "
            "And kitchens. And bathrooms too.")
    said, _ = session(ctx, long).hear("What do you do?")
    # BRAIN6 17 Dec (Ray's call 15): 'What do you do?' is their direct question - the whole answer sentence, up to
    # limits voice.answer_max_words (35); never more, never a fragment
    assert said.startswith("We look after leaks and escape of water, doors and locks, decorating and flooring, roofs")
    assert "voids" not in said and "kitchens" not in said and len(said.split()) <= script.answer_max_words(None)
    assert script.turn_done("We do leaks and doors. We do roofs too.", 9, 2)            # two full sentences


def test_a_goodbye_after_the_cut_still_ends_the_call(ctx):
    s = session(ctx, "Lovely, thanks so much. Anything else you'd want to know about us? Have a good day. [END]")
    said, _ = s.hear("Mostly blocks in Croydon.")
    # SARAH-PITCH ray22-2 (Ray's #22: 'Why are you asking me what you'd like to know?'): the hand-back question is
    # never said now; the goodbye after it still ends the call with the PECR close, and 'Have a good day' still goes
    # (her held 'Lovely, thanks so much.' gives way to the close's own thanks - BRAIN2: never thanks twice)
    assert s.closed_at is not None and "want to know" not in said and said.lower().count("thank") == 1
    assert "Have a good day" not in said and s.transcript[-1]["note"].startswith("close")   # PECR close said


def test_short_acknowledgements_do_not_count_as_sentences():
    assert not script.turn_done("Oh, lovely.", 2, 0)
    assert not script.turn_done("We do repairs across London.", 7, 1)
    assert script.turn_done("Who looks after contractors?", 11, 2)
    assert script.turn_done("We also do voids.", 41, 2)
    assert script.turn_done("We also do voids and refurbishment.", 25, 3)
