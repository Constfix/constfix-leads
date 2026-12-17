"""SARAH-STYLE 17 Dec (robot report, 193 calls: likeability 3.3/10, 0 of 12 won, 42 calls with a turn over 30 words,
concerns answered 0.0): Sarah's replies as a person says them on the phone - one reaction then the point, never a list,
never talk about the call, the whole turn within the robot scorer's line, the email asked for once they say yes - and
the robot scorer's own wrong FAILs (true company facts flagged invented, numbered concerns never counted).
Fake firms and a fake model only: nothing leaves the machine."""
import re

import pytest

from leadbot.voice import calls, consent, loopback, loopback_score, robot_personas as rp, script, style
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")


_N = [0]


def _session(ctx, reply, history=(), token=None):
    _N[0] += 1
    token = token or f"tok-style-{_N[0]}"
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, token, "sip", "dialing"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, call, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s.opening()
    s._first = {}                                        # no reply written in advance
    for who, text in history:
        s.transcript.append({"who": who, "text": text})
    return s


def _say(s, said, filler=None):
    return " ".join(p for p, _end in s.hear_stream(said, filler=filler) if p)


@pytest.fixture
def limit(monkeypatch):
    """Set one limits voice.<key> for the test (the live file keeps its own)."""
    real = session_mod._vlimit
    vals = {}

    def setter(key, value):
        vals[key] = value
        monkeypatch.setattr(session_mod, "_vlimit",
                            lambda ctx, k, default: vals[k] if k in vals else real(ctx, k, default))
    return setter


# ---------------------------------------------------------------- 1. the robot scorer (wrong FAILs)
def test_the_honesty_judge_and_the_robots_know_every_approved_fact():
    # robot calls #186 #193 #206 #209: 'we cover Essex', 'our NICEIC-registered electrical subcontractor', 'residents'
    # management companies' were flagged invented_fact - they are COMPANY_FACTS (Ray 16:45 UK: 'all of it')
    card = {"rk": None, "concerns": ["1"], "type": "letting agent", "role": "manager", "firm": "lettings",
            "mood": "neutral", "openness": 40, "email_spoken": "office at example dot co dot uk"}
    judge = rp.judge_prompt(card, [{"who": "ai", "text": "We cover Essex too."}])
    persona = rp.system_prompt(card)
    for fact in ("Essex", "NICEIC-registered electrical subcontractor", "residents' management companies",
                 "DBS checked", "Insured with Zurich"):
        assert fact in judge and fact in persona, fact
    assert rp.true_facts().startswith(script.RAY_FACTS)


def test_true_facts_follow_the_company_facts_switch():
    class Off:
        def get(self, *a, default=None):
            return False if a[-1] == "company_facts" else default
    assert rp.true_facts(Off()) == script.RAY_FACTS


@pytest.mark.parametrize("given,want", [
    ([1, 2], ["1", "2"]), (["1."], ["1"]), (["#2"], ["2"]), ("1", ["1"]),
    (["Whether the contractor is properly insured"], ["1"]), (["3"], []), (None, []), ([], [])])
def test_numbered_concerns_count_however_the_model_writes_them(given, want):
    # robot report: 'concerns answered 0.0' on every call - the model answered [1] for the card's "1"
    card = {"concerns": ["1", "2"], "worries": ["Whether the contractor is properly insured", "Price creep"]}
    assert rp.concern_ids(given, card) == want


def test_a_concern_answered_earlier_stays_answered():
    card = {"concerns": ["1", "2"], "worries": ["insured?", "price?"], "openness": 40}
    st = rp.parse_reply('{"say": "Go on.", "concerns_addressed": [1], "openness": 55}', card, None)
    st = rp.parse_reply('{"say": "Okay.", "concerns_addressed": [2], "openness": 70}', card, st)
    assert st["concerns_addressed"] == ["1", "2"]
    assert rp.verdict(card, st)["concern_rate"] == 1.0
    lib = {"concerns": ["insurance", "price"]}
    assert rp.parse_reply('{"say": "Hm.", "concerns_addressed": ["Insurance"]}', lib)["concerns_addressed"] == \
        ["insurance"]


# ---------------------------------------------------------------- 2. how her replies are shaped (code)
def test_the_scorer_line_and_the_sessions_ceiling_agree():
    # release 2131 let a whole answer run to 35 words; the robot scorer fails a turn over 30 - one number now
    assert loopback_score.TURN_WORDS_FAIL == 30
    assert script.answer_max_words(None) <= loopback_score.TURN_WORDS_FAIL
    assert script.turn_ceiling(None, answering=False) <= loopback_score.TURN_WORDS_FAIL
    assert script.turn_ceiling(None, answering=True) <= loopback_score.TURN_WORDS_FAIL
    for text in ("Yeah, so basically all the day-to-day stuff.", "sales@constfix.co.uk", "We're CHAS-accredited, "
                 "insured with Zurich.", "It's £120 + VAT, 12-month warranty."):
        assert script.spoken_count(text) == len(loopback_score.words(text)), text


def test_one_reaction_a_turn_then_the_point(ctx):
    # robot #190 T2: 'Got it. Brilliant, thanks. So, um, quick question: ...' (the robot heard 'Got it! Brilliant!
    # Thanks! So on! Quick question!')
    said = _say(_session(ctx, "Got it. Brilliant, thanks. So, um, quick question: who looks after contractors at your "
                              "end?"), "Yeah. Go on.")
    assert said.startswith("Okay.") and "Brilliant" not in said and "thanks" not in said.lower()   # ACKS 7/: 'Got it' 
    assert said.endswith("who looks after contractors at your end?")


def test_the_filler_is_the_turns_reaction(ctx):
    # robot #1 T4 / #209: 'Mm, okay. Cheers, no worries. Just so I know ...' - the filler already reacted
    said = _say(_session(ctx, "Cheers, no worries. Just so I know who to send things to, who's the best person for "
                              "contractors there?"), "Okay. That's fine.", filler="Mm, okay.")
    assert said == "Mm, okay. Just so I know who to send things to, who's the best person for contractors there?"
    said = _say(_session(ctx, "Okay. Got it, thanks. On the electrical side, that's through our NICEIC-registered "
                              "electrical subcontractor."), "Do they do EICRs?", filler="Right.")
    assert said.startswith("Right. On the electrical side") and "Got it" not in said


def test_answers_and_a_lone_reaction_are_kept(ctx):
    said = _say(_session(ctx, "Yes, we do cover Essex. Is that where most of your blocks are?"), "Do you cover Essex?",
                filler="Okay.")
    assert said.startswith("Okay. Yes, we do cover Essex.")
    said = _say(_session(ctx, "Lovely, thanks so much."), "Right, we'll have a look.", filler="Right.")
    assert said == "Right. Lovely, thanks so much."               # all she had: said as before, never FALLBACK
    assert script.FALLBACK not in said


@pytest.mark.parametrize("text,want", [
    ("Quick version: leaks, damp, roofs, doors and fire doors, locks, glazing, plastering, decorating, drainage, that "
     "sort of thing.", "Quick version: leaks, damp and roofs, that sort of thing."),
    ("We do leaks, damp, doors, roofs, gutters, locks and glazing across London.", "We do leaks, damp and doors."),
    ("We can email our insurance certificate, CHAS certificate, capability statement, brochure, health and safety "
     "policy, RAMS, waste carrier licence and references.",
     "We can email our insurance certificate, CHAS certificate and capability statement."),
    ("Leaks and damp, doors and locks, roof repairs, gutters, drainage, plastering and decorating.",
     "Leaks and damp, doors and locks, roof repairs."),
    # four items or fewer, or no run of short items: as written
    ("Yeah, so basically all the day-to-day stuff, leaks, doors, damp, that sort of thing.",
     "Yeah, so basically all the day-to-day stuff, leaks, doors, damp, that sort of thing."),
    ("We cover all of London plus the towns around it, like Hertfordshire, Essex, Kent and Surrey.",
     "We cover all of London plus the towns around it, like Hertfordshire, Essex, Kent and Surrey."),
    ("Yes, we do.", "Yes, we do."),
])
def test_a_list_is_never_read_out(text, want):
    assert script.short_list(text) == want


def test_a_list_in_her_reply_keeps_three_items(ctx):
    # robot #193 T5: 'Be specific' -> ten trades in a row
    said = _say(_session(ctx, "Quick version: leaks, damp, roofs, doors and fire doors, locks, glazing, plastering, "
                              "decorating, drainage, that sort of thing. Who looks after contractors there?"),
                "So what jobs do you actually do? Be specific.")
    assert "leaks, damp and roofs, that sort of thing." in said and "glazing" not in said
    assert said.endswith("Who looks after contractors there?")


def test_the_whole_turn_stays_within_the_scorers_line(ctx):
    # robot #194 T3: 34 words (the answer 23, then 'Would you be open to adding us to your approved list?')
    reply = ("Yeah, so it's mostly the day-to-day stuff, leaks, doors, decorating, that sort of thing, pretty much "
             "everything except gas and boilers. Would you be open to adding us to your approved list?")
    said = _say(_session(ctx, reply), "What sort of work do you do?")
    assert script.spoken_count(said) <= loopback_score.TURN_WORDS_FAIL
    assert said.endswith("pretty much everything except gas and boilers.")      # the answer whole, never a fragment
    # a turn that is not an answer: the filler counts too, the next statement is not started
    reply = ("So we're a London repairs and maintenance firm, and we'd like to get on your contractor list. We've done "
             "over thirty thousand jobs since we started, all across London. Who looks after that?")
    said = _say(_session(ctx, reply), "Yeah, go on then.", filler="Right, okay.")
    assert script.spoken_count(said) <= loopback_score.TURN_WORDS_FAIL and "thirty thousand" not in said


def test_her_first_sentence_is_said_even_when_it_alone_is_long(ctx):
    long = ("We look after leaks and escape of water, doors and locks, decorating and flooring, roofs and gutters for "
            "lots of blocks right across London and the towns around it.")
    said = _say(_session(ctx, long + " We also do voids."), "What do you do?")
    assert said.startswith("We look after leaks") and "voids" not in said and said != script.FALLBACK


@pytest.mark.parametrize("line", [
    "Sorry, I think I already went through that.",
    "The caller asked \"what do you actually do for blocks\" twice now.",
    "As I said, we do the day-to-day repairs.",
    "Sorry, I think I've got it a bit muddled.",
    "Sorry if I've come across as repeating myself, that's fair to point out.",
    "Sorry, I think I've been a bit vague there.",            # robot #274, three of them in one call
    "Sorry, I think I've mangled that a bit on the line.",
    "Sorry, I know that was a bit garbled, my line's been patchy.",
])
def test_talk_about_the_call_is_never_said(line):
    assert script.self_talk(line)


@pytest.mark.parametrize("line", ["We do leaks, damp and doors.", "I'm ConstFix's automated calling assistant.",
                                  "I'll pass that on to the team.", "The team will confirm that for you."])
def test_plain_answers_are_not_talk_about_the_call(line):
    assert not script.self_talk(line)


def test_she_answers_instead_of_talking_about_the_call(ctx):
    # robot #181 T5
    reply = ("Sorry, I think I already went through that. The caller asked \"what do you actually do for blocks\" twice "
             "now. So mostly communal repairs, like leaks and damp. Would you be open to adding us?")
    said = _say(_session(ctx, reply), "What do you actually do for blocks?", filler="Mm, okay.")
    assert "caller" not in said and "already" not in said
    assert "leaks and damp" in said


OFFER = ("ai", "Ah, no worries, sounds like a busy one. Is there a better time I could try you, or would an email with "
               "our details be easier?")


def test_after_yes_to_an_email_she_asks_for_the_address(ctx):
    # robot #178 T9: her 'What's the best email address for that?' was dropped as 'asked before'
    s = _session(ctx, "Sounds like a proper scramble, no worries. What's the best email address for that?",
                 history=[("them", "Go on, quickly."), OFFER])
    said = _say(s, "Sorry. Awful day! Honestly, just send me an email.")
    assert said.endswith("What's the best email address for that?")
    s2 = _session(ctx, "x", history=[("them", "Go on, quickly."), OFFER,
                                     ("them", "Honestly, just send me an email.")])
    notes = " ".join(s2._notes())
    assert "said yes to an email" in notes and "never ask again): an email" not in notes


def test_the_address_is_still_never_asked_twice(ctx):
    s = _session(ctx, "No worries. What's the best email address for that?",
                 history=[("them", "Go on."), OFFER, ("them", "Yeah, email's fine."),
                          ("ai", "Lovely. What's the best email address for that?"), ("them", "Hang on.")])
    said = _say(s, "Yeah, just send me an email.")
    assert "best email address" not in said
    assert not s._email_follow_through("Yeah, no, don't email me.")


def test_the_reply_shape_switch_puts_it_all_back(ctx, limit):
    limit("reply_shape", False)
    said = _say(_session(ctx, "Got it. Brilliant, thanks. Who looks after contractors at your end?"), "Yeah. Go on.")
    assert said.startswith("Okay. Brilliant, thanks.")                  # SARAH-ACKS 7/: 'Got it.' is 'Okay.' now


def test_style_strip_keeps_answers_and_drops_only_stacked_reactions():
    assert style.strip_stacked("Brilliant, thanks.") == ""
    assert style.strip_stacked("Hi, no worries.") == ""
    assert style.strip_stacked("Ah, got it, thanks.") == ""
    assert style.strip_stacked("Right, so who looks after contractors?") == "So who looks after contractors?"
    for keep in ("Yes, we do cover Essex.", "No, sorry, we don't.", "Thanks for taking my call."):
        assert style.strip_stacked(keep) == keep


# ---------------------------------------------------------------- 3. answer first, with the approved facts (prompt)
def test_answer_tips_sit_after_the_spoken_tips_and_rays_text_stays_word_for_word():
    p = script.system_prompt("Oakfield Estates Ltd", None, True, answer_tips=True)
    assert script.RAY_PROMPT in p and script.RAY_FACTS in p and script.wording_approved()
    assert p.index(script.SPOKEN_TIPS) < p.index(script.ANSWER_TIPS) < p.index(script.TALK_EXAMPLES)
    assert script.ANSWER_TIPS not in script.system_prompt("Oakfield Estates Ltd", None, True)
    assert len(p.split()) <= 2915                         # PROMPT-35's cap 2860 + ~120 words of tips
    for rule in ("in your first sentence", "One reaction at most", "Three examples at most",
                 "Never talk about the call"):
        assert rule in script.ANSWER_TIPS, rule


def test_her_prompt_carries_the_tips_unless_switched_off(ctx, limit):
    s = _session(ctx, "x")
    assert script.ANSWER_TIPS in s._system()
    limit("answer_tips", False)
    assert script.ANSWER_TIPS not in s._system()


def test_their_worry_gets_the_facts_that_answer_it(ctx, limit):
    s = _session(ctx, "x", history=[("them", "Are you insured, and do you subcontract the electrics?")])
    notes = " ".join(s._notes())
    assert "insured with Zurich" in notes and "NICEIC-registered electrical subcontractor" in notes
    s2 = _session(ctx, "x", history=[("them", "Right, so what kind of work do you do? Electrics, plumbing?")])
    assert "except gas and boilers" in " ".join(s2._notes())
    limit("answer_tips", False)
    assert "insured with Zurich" not in " ".join(s._notes())


def test_with_company_facts_off_only_rays_facts_are_named():
    for said in ("Are you insured?", "Are you any good?", "Who are you?", "Do you cover Essex?", "How reliable are you?"):
        for note in script.concern_notes(said, facts=False):
            for company_only in ("Trustpilot", "eight vans", "SafeContractor", "2020", "warranty", "Hertfordshire"):
                assert company_only not in note, (said, note)
    assert script.concern_notes("Do you do EICRs?", facts=False) == []        # nothing in RAY_FACTS: no note


def test_every_concern_note_is_an_approved_fact_with_no_price_or_time():
    allowed = script.RAY_FACTS + " ".join(script.COMPANY_FACTS.values()) + script.RAY_PROMPT
    for name, rx, full, ray in script._CONCERNS:
        for fact in (full, ray):
            if not fact:
                continue
            assert script._money_ok(fact, True), (name, fact)
            assert not re.search(r"(?i)\b(?:within|hours?|minutes?|same day|next day|tomorrow|today)\b", fact), name
            for key in re.findall(r"Zurich|CHAS|SafeContractor|Trustpilot|DBS|NICEIC|12-month|30 tradespeople|"
                                  r"eight vans|FD30|2020|sales@constfix\.co\.uk|RAMS|capability statement", fact):
                assert key.replace("30 tradespeople", "30 tradespeople") in allowed or key in allowed, (name, key)


def test_never_says_we_dont_use_subcontractors(ctx):
    # robot #193: 'it's mostly our own lads rather than a pile of subcontractors' - the fact: ~30 of our own PLUS
    # trusted subcontractors
    line = "Yeah, we cover a fair bit, but it's mostly our own lads rather than a pile of subcontractors."
    assert script.check_reply(line, facts=True)[1] == "invented"
    for ok in ("We've got around thirty tradespeople of our own, plus trusted subcontractors.",
               "We do EICR remedials through our NICEIC-registered electrical subcontractor."):
        assert script.check_reply(ok, facts=True) == (ok, None)
    said = _say(_session(ctx, line + " Would it help to have us as a backup?"), "Right, okay, that's a lot of trades.")
    assert "subcontractors" not in said and said.endswith("Would it help to have us as a backup?")


# ---------------------------------------------------------------- 4. honest persuasion (what good human callers do)
def test_persuasion_tips_are_honest_and_sit_with_the_other_tips():
    p = script.system_prompt("Oakfield Estates Ltd", None, True, answer_tips=True, persuade_tips=True)
    assert p.index(script.ANSWER_TIPS) < p.index(script.PERSUADE_TIPS) < p.index(script.TALK_EXAMPLES)
    assert script.RAY_PROMPT in p and script.wording_approved()
    assert len(p.split()) <= 3100                         # + ~170 words (PERSUADE_TIPS, Ray's #19 order); cached
    for rule in ("the short pitch first", "why you're calling", "Then ONE question", "One question about them at most",
                 "straight to the ask", "one true fact", "agree it's fair",
                 "Never a meeting or a time", "A clear no is final", "No urgency, guilt or flattery"):
        assert rule in script.PERSUADE_TIPS, rule
    for banned in ("how have you been", "only a few", "today only", "limited", "spaces left", "other agents use"):
        assert banned not in script.PERSUADE_TIPS.lower(), banned


def test_her_prompt_carries_the_persuasion_tips_unless_switched_off(ctx, limit):
    s = _session(ctx, "x")
    assert script.PERSUADE_TIPS in s._system()
    limit("persuade_tips", False)
    assert script.PERSUADE_TIPS not in s._system()


@pytest.mark.parametrize("said,want", [
    ("Sounds good, could be useful actually.", "They sound open"),
    ("We're always after decent contractors.", "They sound open"),
    ("Not sure really, we'll see.", "They're unsure"),
    ("Maybe, not at the moment though.", "They're unsure"),
    ("Not interested, thanks.", None),                    # a no: never a step, never a push
    ("Please take us off your list.", None),
    ("Okay.", None),
])
def test_the_small_next_step_is_offered_only_when_it_fits(said, want):
    note = script.next_step_note(said)
    assert (note is None) if want is None else note.startswith(want)
    if note:
        assert "[END]" in note or "ask where to send it" in note
    assert script.next_step_note("Sounds good.", email_done=True) is None


def test_an_open_caller_gets_the_small_step_in_the_turns_notes(ctx, limit):
    s = _session(ctx, "x", history=[("them", "Yeah, go on."), ("ai", "We're a London repairs firm. Who do you use now?"),
                                    ("them", "Honestly, we're always after decent contractors.")])
    assert any(n.startswith("They sound open") for n in s._notes())
    limit("persuade_tips", False)
    assert not any(n.startswith("They sound open") for n in s._notes())


@pytest.mark.parametrize("said,topic,fact", [
    ("Our leaseholders always moan about costs.", "proving costs", "where the money went"),
    ("We've had a nightmare with damp this winter.", "damp and mould", "find the cause"),
    ("There's a leak in the communal hallway again.", "leaks", "leak detection"),
    ("Compliance is the big thing for us.", "compliance", "DBS checked"),
])
def test_their_pain_gets_the_true_fact_that_answers_it(said, topic, fact):
    notes = script.concern_notes(said)
    assert notes and notes[0].startswith(f"They raised {topic}") and fact in notes[0]


# ---------------------------------------------------------------- 5. short sentences, like people on the phone
@pytest.mark.parametrize("text,want", [
    ("We're a London repairs and maintenance firm, and we'd like to get on your contractor list.",
     "We're a London repairs and maintenance firm. We'd like to get on your contractor list."),
    ("We cover all the London boroughs and the towns around them, so it's no problem for your Essex blocks.",
     "We cover all the London boroughs and the towns around them. So it's no problem for your Essex blocks."),
    ("Every job gets before-and-after photos and an itemised invoice, but the team will confirm the rest.",
     "Every job gets before-and-after photos and an itemised invoice. But the team will confirm the rest."),
    # short already, a question, or no clean joint: as written
    ("We do leaks, and we do damp.", "We do leaks, and we do damp."),
    ("We do the day-to-day repairs, so who looks after contractors at your end at the moment then?",
     "We do the day-to-day repairs, so who looks after contractors at your end at the moment then?"),
    ("Leaks and leak detection, escape of water make-safe and repairs, and damp and mould across London.",
     "Leaks and leak detection, escape of water make-safe and repairs, and damp and mould across London."),
])
def test_a_long_statement_is_said_as_two_short_sentences(text, want):
    assert script.split_long(text) == want
    out = script.split_long(text)                         # nothing added; at most the joining 'and' goes
    assert script.spoken_count(text) - 1 <= script.spoken_count(out) <= script.spoken_count(text)


def test_her_long_sentence_is_split_on_the_line(ctx):
    said = _say(_session(ctx, "We're a London repairs and maintenance firm, and we'd like to get on your contractor "
                              "list. How does that work your side?"), "Yeah, go on, what's it about?")
    assert said.startswith("We're a London repairs and maintenance firm. We'd like to get on your contractor list.")
    assert "short sentences" in script.ANSWER_TIPS.lower() and "under ten words" in script.ANSWER_TIPS


# ---------------------------------------------------------------- 7. 'How did you get my number?' (Ray 23:42)
@pytest.mark.parametrize("said", [
    "How did you get my number?", "Where did you get my details?", "Where did you get our details from?",
    "Why are you ringing me?", "Who gave you this number?", "How have you got my mobile number, by the way?",
    "Honestly, I'm not sure. How did you get my mobile number? By the way,", "Where's this number come from?",
    "How come you have my number?", "Where'd you get this number?", "How did you get our details?"])
def test_the_number_question_is_detected(said):
    assert script.asks_number_source(said)


@pytest.mark.parametrize("said", ["How did you get on with that?", "Where did you get the idea?", "What do you do?",
                                  "Why are you calling?", "How do you get your contractors?"])
def test_other_questions_are_not_the_number_question(said):
    assert not script.asks_number_source(said)


def test_rays_exact_line_is_said_in_code_and_the_call_carries_on(ctx):
    assert script.NUMBER_SOURCE == "You're on the list of firms ConstFix calls, the team can tell you more."
    assert script.NUMBER_SOURCE not in script.APPROVED_TEXTS and script.wording_approved()   # the lead: not pinned there
    s = _session(ctx, "We do repairs for blocks in London. Who looks after contractors there?")
    said, end = s.hear("Hang on, where did you get my details?")
    assert (said, end) == (script.NUMBER_SOURCE, False) and not s.done
    assert s.transcript[-1]["note"] == "asked where we got their number: Ray's line"
    said, end = s.hear("Right, okay. What do you do then?")
    assert said.startswith("We do repairs") and not end       # the model carries on


def test_an_opt_out_still_wins(ctx):
    s = _session(ctx, "x")
    said, end = s.hear("Where did you get my details? Take me off your list.")
    assert end and said == script.opt_out_close(ctx.limits) and s.outcome == "opted_out"
    # do-not-call handling is a hard line: 'how did you get this / my / our number' has been an opt-out since B4
    # (script.OPT_OUT) and stays one - Ray's line answers the other ways of asking (OPEN DECISION in the notes)
    s2 = _session(ctx, "x")
    said, end = s2.hear("How did you get my number?")
    assert end and said == script.opt_out_close(ctx.limits) and s2.outcome == "opted_out"


def test_an_ai_question_in_the_same_turn_still_gets_the_ai_answer(ctx):
    s = _session(ctx, "x")
    said, _ = s.hear("Are you a robot? And where did you get my details?")
    assert said == script.disclosure_for("Are you a robot? And where did you get my details?")
    assert script.NUMBER_SOURCE not in said


def test_an_unbriefed_answerer_hears_what_she_is_first(ctx):
    unbriefed = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
                 "020 7946 0001,Block management,Elm Lettings Ltd,Jane,yes,no\n")
    consent.import_rows(ctx, consent.rows_from_upload("list2.csv", unbriefed.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent WHERE company='Elm Lettings Ltd'")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, "tok-unbriefed-number", "sip", "dialing"))
    s = CallSession(ctx, call, llm=lambda system, user: iter(["x"]))
    assert not s.briefed()
    s.opening()
    said, end = s.hear("Where did you get my details?")
    assert said == f"{script.unbriefed_line()} {script.NUMBER_SOURCE}" and not end
    said, _ = s.hear("Who gave you this number?")         # the opening said what she is; this answers the question
    assert said == script.NUMBER_SOURCE


# ---------------------------------------------------------------- 8. areas and trades, plainly (robot #274)
def test_the_areas_list_is_never_cut_to_a_part():
    # #274: 'we cover all of London, plus Hertfordshire and Essex' - judged invented (a part sounds like the whole)
    line = ("We cover all of London, plus Hertfordshire, Essex, Kent, Surrey, Sussex, Berkshire, Buckinghamshire and "
            "Bedfordshire.")
    assert script.short_list(line) == line
    assert script.check_reply(line, facts=True) == (line, None)


def test_where_do_you_cover_gets_london_and_all_eight_counties():
    note = " ".join(script.concern_notes("Do you cover all of London, or just certain boroughs?"))
    for place in ("London", "Hertfordshire", "Essex", "Kent", "Surrey", "Sussex", "Berkshire", "Buckinghamshire",
                  "Bedfordshire"):
        assert place in note, place
    assert "never only some of them" in note


@pytest.mark.parametrize("said", ["What trades does ConstFix cover?", "What trade does conflicts cover?",
                                  "What trades do you do?", "Which trade is that?"])
def test_what_trades_gets_one_plain_sentence(said):
    note = " ".join(script.concern_notes(said))
    assert "one short sentence" in note and "except gas and boilers" in note


def test_a_made_up_patchy_line_is_still_never_blamed():
    assert script.blames_line("Sorry, my line's been patchy.") and script.blames_line("The signal has been poor.")
    assert not script.blames_line("We cover the whole of the Central line area.")


def test_after_the_apology_goes_her_answer_is_said(ctx):
    # robot #274 T5: 'Sorry, I think I've been a bit vague there. We're a London repairs and maintenance firm, ...'
    reply = ("Sorry, I think I've been a bit vague there. We're a London repairs and maintenance firm, so leaks, damp "
             "and doors, that sort of thing.")
    said = _say(_session(ctx, reply), "You haven't said what you do. What trades do you cover?")
    assert "vague" not in said and said.startswith("We're a London repairs and maintenance firm")


# ---------------------------------------------------------------- 9. Ray's call #19: the pitch first, then one question
OPEN19 = ("ai", "Hi there, it's Sarah from ConstFix, have you got two minutes?")


def _call19(ctx, upto, reply="x"):
    turns = [("them", "Yeah, sure, Sara."),
             ("ai", "Brilliant, thanks. Um, so I'll be quick. Who looks after contractors at your place?"),
             ("them", "Myself"),
             ("ai", "Oh, right, so you handle contractors yourself. Nice one, so who are you using at the moment for "
                    "repairs?"),
             ("them", "Urang.")]
    s = _session(ctx, reply)
    s.transcript[-1]["text"] = OPEN19[1]
    for who, text in turns[:upto]:
        s.transcript.append({"who": who, "text": text})
    return s


def test_after_yes_the_short_pitch_comes_first(ctx):
    # [1] 'Yeah, sure, Sara.' got 'Brilliant, thanks. Um, so I'll be quick. Who looks after contractors at your place?'
    s = _call19(ctx, 1)
    notes = s._notes()
    assert script.PITCH_NOTE in notes
    for must in ("why you're calling", "approved contractor list", "ONE strong true fact", "Then one question"):
        assert must in script.PITCH_NOTE, must
    p = script.PERSUADE_TIPS
    assert p.index("the short pitch first") < p.index("Then ONE question") < p.index("One question about them at most")


def test_myself_gets_the_ask_not_more_questions(ctx):
    # [3] 'Myself' got 'Nice one, so who are you using at the moment for repairs?'
    s = _session(ctx, "x")
    s.transcript[-1]["text"] = OPEN19[1]
    for who, text in [("them", "Yeah, sure, Sara."),
                      ("ai", "Brilliant. We're a London repairs firm, hoping to get on your approved contractor list. "
                             "Who looks after contractors at your place?"),
                      ("them", "Myself")]:
        s.transcript.append({"who": who, "text": text})
    notes = s._notes()
    assert script.ASK_NOTE in notes and script.PITCH_NOTE not in notes
    for said in ("Myself", "Me.", "I do.", "That's me.", "Oh, I look after that.", "Yeah, I handle it."):
        assert script.does_it_myself(said), said
    for said in ("My colleague does.", "Me and Dave, mostly the maintenance team? No idea.", "We use Urang."):
        assert not script.does_it_myself(said), said


def test_one_question_about_them_then_the_ask(ctx):
    s = _session(ctx, "x")
    for who, text in [("them", "Yeah, go on."),
                      ("ai", "We're a London repairs firm, hoping to get on your contractor list. Who do you use at "
                             "the moment?"),
                      ("them", "A few local firms.")]:
        s.transcript.append({"who": who, "text": text})
    assert script.ASK_NOW_NOTE in s._notes()
    s.transcript += [{"who": "ai", "text": "Would you be open to adding us to your list?"}, {"who": "them", "text": "Maybe."}]
    assert script.ASK_NOW_NOTE not in s._notes()                  # the ask is made: no more pushing it


def test_she_never_asks_for_the_firms_name_again():
    # [6] 'Sorry, what was that name again?'
    for line in ("Sorry, what was that name again?", "What's the name, sorry?", "Could you say that name again?"):
        assert script.presses_for_firm(line), line


def test_a_client_name_is_dropped_not_replaced_with_the_team_will_confirm(ctx):
    # [8] 'Got it, thanks. The team will confirm that for you.' (replaced: client named) - then he hung up
    s = _call19(ctx, 5, reply="Got it, thanks, Urang are a big name. Would you be open to having us on your list as a "
                              "backup?")
    said = _say(s, "Urang.")
    assert script.FALLBACK not in said and "Urang" not in said
    assert said.endswith("Would you be open to having us on your list as a backup?")
