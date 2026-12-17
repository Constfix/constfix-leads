"""SARAH-MOOD 18 Dec 2026: Sarah reads the caller's mood from their words and the length of their turns, and fits her
length, pace and warmth to it the way a person does (leadbot/voice/mood.py). No extra model call, no new spend.
limits voice.mood: true | robot (default: robot calls only) | false. Fake data only: no network, no phone."""
import pytest

from leadbot.voice import calls, consent, mood, script
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

_N = iter(range(10 ** 6))


def _session(ctx, replies, token="rb-mood", seen=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management Ltd', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946{next(_N):04d}",))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 0, 'dialing', datetime('now'))", (cid, f"{token}-{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    return CallSession(ctx, call_id, llm=llm)


def _started(ctx, replies, token="rb-mood", seen=None, pitched=True):
    s = _session(ctx, replies, token, seen)
    s.opening()
    s._say("them", "Yes, go on.")                         # they said now's fine (no time checks in the way)
    if pitched:                                           # the pitch turn is SARAH-PITCH's: these tests come after it
        s._say("ai", "Lovely. We're a London repairs firm, and we'd like to get on your contractor list.")
        s._say("them", "Right.")
        s._say("ai", "Would it be alright if I sent our details over by email?")
        s._say("them", "Maybe, yeah.")
    s._say("ai", "Lovely, thanks. Is it alright if I tell you a bit more about us?")
    return s


def _limit(monkeypatch, key, value):
    """Set one limits voice.<key> for the test (the live file keeps its own)."""
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda ctx, k, default: value if k == key else real(ctx, k, default))


# ---------------------------------------------------------------- lesson 1: her length follows theirs (curt / chatty)
LONG_PITCH = ("Brilliant, thanks. Um, we do repairs and maintenance across London, things like leaks, damp and doors. "
              "Who looks after your contractors at the moment?")                      # 24 words, robot call #273


@pytest.mark.parametrize("callers, want", [
    (["Yeah."], "curt"), (["Okay."], "curt"), (["Go on."], "curt"), (["Yes, go on.", "Mm, okay."], "curt"),
    (["Block management."], "curt"),
    (["Who's this?"], None), (["Hello?"], None), (["Sorry?"], None), (["Bye."], None),       # other code has those
    (["We use a couple of firms but they're slow, so we've had a rough few months with leaks.", "Yeah."], None),
    (["Oh, we've had a nightmare with the last lot, honestly, nobody turned up to a leak in Camden for a week."],
     "chatty"),
    (["Right, so you want onto our list, but you haven't said what you do. What trades does ConstFix cover?"],
     "frustrated"),                                       # lessons 2 / 6: fed up with HER (robot #274) - answer it
    (["Yes, we do use outside contractors for most of the repairs."], None),
])
def test_curt_and_chatty_are_read_from_their_turn_lengths(callers, want):
    assert mood.read(callers).mood == want


def test_a_curt_answer_gets_a_short_turn_back_with_its_question(ctx):
    s = _started(ctx, [LONG_PITCH])
    said, end = s.hear("Yeah.")
    assert not end and said.rstrip().endswith("?")
    assert len(said.split()) <= 16, said                  # was 22: humans after a 1-2 word answer, p75 14
    assert "Who looks after your contractors" in said


def test_the_model_is_told_to_match_a_curt_or_a_chatty_caller(ctx):
    seen = []
    s = _started(ctx, ["Got it. Who sorts your contractors?", "Oh, that sounds a pain. Who sorts new firms?"],
                 seen=seen)
    s.hear("Yeah.")
    assert "answering in a word or two" in seen[-1][1]
    s.hear("Oh, we've had a nightmare with the last lot, honestly, nobody turned up to a leak in Camden for a week.")
    assert "touch warmer" in seen[-1][1] and "No extra length" in seen[-1][1]
    assert "answering in a word or two" not in seen[-1][1]


def test_the_pitch_turn_stays_sarah_pitchs_for_a_curt_caller(ctx):
    seen = []
    s = _started(ctx, [LONG_PITCH], seen=seen, pitched=False)
    said, _ = s.hear("Yeah.")
    assert "answering in a word or two" not in seen[-1][1] and len(said.split()) > 16


def test_mood_is_robot_calls_only_by_default_and_can_be_switched(ctx, monkeypatch):
    s = _started(ctx, [LONG_PITCH], token="tok-real")     # a real call: as before until Ray says
    said, _ = s.hear("Yeah.")
    assert len(said.split()) > 18
    _limit(monkeypatch, "mood", True)
    s = _started(ctx, [LONG_PITCH], token="tok-real")
    said, _ = s.hear("Yeah.")
    assert len(said.split()) <= 18
    _limit(monkeypatch, "mood", False)
    s = _started(ctx, [LONG_PITCH])
    said, _ = s.hear("Yeah.")
    assert len(said.split()) > 18


def test_a_direct_question_still_gets_a_whole_answer(ctx):
    answer = ("We cover all of London, plus Hertfordshire and Essex, for leaks, damp and doors. Who looks after your "
              "contractors?")
    s = _started(ctx, [answer])
    said, _ = s.hear("Which areas?")
    assert said == answer


def test_the_mood_notes_never_push_and_never_touch_the_ai_answer(ctx):
    for n in mood.NOTE.values():
        assert not any(w in n.lower() for w in ("hurry", "urgent", "push", "flatter", "person", "human"))
    s = _started(ctx, [LONG_PITCH])
    said, _ = s.hear("Okay. Am I talking to a real person?")
    assert script.AI_TRUTH in said or "AI" in said


# ---------------------------------------------------------------- lesson 2: annoyed - shorter, calmer, sorry once, a way out
@pytest.mark.parametrize("said", [
    "I get 10 of these calls a day.", "Sarah, you've been all over the place.", "My back day. What are we talking for?",
    "Right. Also you're a robot, that's a bit odd, honestly.", "Look.",
    "Not another sales call.",                                                       # social.py's own list still counts
])
def test_annoyed_callers_are_read_from_the_words_robot_callers_used(said):
    assert mood.annoyed(said) and mood.read([said]).mood == "annoyed" and mood.read([said]).budget == 14


@pytest.mark.parametrize("said", ["Yes, go on.", "Come on then, tell me.", "It's a bit odd that the boiler went.",
                                  "We use a couple of firms for most things.", "Look, we use a couple of firms."[6:]])
def test_ordinary_lines_are_not_annoyed(said):
    assert not mood.annoyed(said)


@pytest.mark.parametrize("sentence, want", [
    ("Sorry, I'll keep it quick.", "I'll keep it quick."),
    ("Ah, I get that, sorry to add to the pile.", "Ah, I get that."),
    ("I'm sorry to have troubled you.", ""), ("Okay, sorry to bother you.", ""),
    ("Sorry to catch you mid-task, is there a better time?", "Is there a better time?"),
    # never counted, never touched: a check, sympathy, the re-open line, the AI line
    ("Sorry, what was that?", "Sorry, what was that?"), ("Sorry, I didn't quite catch that.", None),
    ("Oh, I'm sorry to hear that.", None), ("Hi, sorry, it's Sarah from ConstFix.", None),
    ("Sorry, I'm ConstFix's automated calling assistant.", None), ("I'm sorry, I'm an AI, not a person.", None),
])
def test_a_second_apology_is_cut_and_nothing_else_is(sentence, want):
    assert mood.drop_apology(sentence) == (sentence if want is None else want)
    assert mood.apology(sentence) == (want is not None and want != sentence)


@pytest.mark.social_on
def test_an_annoyed_caller_gets_a_short_calm_turn_and_the_model_is_told_sorry_once(ctx):
    seen = []
    s = _started(ctx, ["[cheerfully] Oh, I get that. We're a London repairs firm, we do leaks, damp and doors for "
                       "blocks, and we'd love to get on your list. Who looks after your contractors?"], seen=seen)
    said, end = s.hear("Ugh, go on then.")
    note = seen[-1][1]
    assert "Keep it to about a dozen words" in note and "sorry at most once" in note
    assert not end and "[cheerfully]" not in said and said.rstrip().endswith("?")
    assert len(said.split()) <= 18, said                  # was 27
    seen.clear()
    s = _started(ctx, ["Ah, I get that, sorry to add to the pile."], seen=seen)
    said, _ = s.hear("I get 10 of these calls a day.")    # robot #270: missed by social.py's list
    assert "They sound annoyed" in seen[-1][1] and "offer to leave it" in seen[-1][1]


def test_she_says_sorry_once_a_call(ctx):
    seen = []
    s = _started(ctx, ["Sorry, I'll keep it short. Who sorts your contractors?"], seen=seen)
    s._say("them", "Hang on, I'm in the middle of a viewing.")
    s._say("ai", "Sorry to catch you at a busy moment. Is there a better time?")
    said, _ = s.hear("Sarah, you've been all over the place.")
    assert "already said sorry" in seen[-1][1]
    assert said == "I'll keep it short. Who sorts your contractors?"


def test_annoyed_again_gets_no_pitch_and_a_way_out(ctx):
    seen = []
    s = _started(ctx, ["Fair enough. We do leaks, damp and doors across London.",
                       "We do repairs and maintenance across London. Who looks after your contractors?"], seen=seen)
    s.hear("I get 10 of these calls a day.")
    said, _ = s.hear("Look, this is a waste of my time.")             # annoyed at the call, not at her (lesson 6)
    assert "still annoyed" in seen[-1][1] and "Never argue" in seen[-1][1]
    assert "Who looks after" not in said and "repairs and maintenance" not in said
    assert "take you off our list" in said and s.transcript[-1]["note"].startswith("close")   # the close + opt-out


def test_an_annoyed_ai_question_still_gets_the_ai_answer(ctx):
    s = _started(ctx, ["We do repairs across London."])
    s.hear("I get 10 of these calls a day.")
    said, _ = s.hear("Honestly, is this a robot? That's a bit odd.")
    assert "AI" in said


# ---------------------------------------------------------------- lesson 3: confused / unsure - slower, simpler
@pytest.mark.parametrize("said, want", [
    ("Right, okay, so you're on Fixflo then? Right, I'm getting a bit lost here.", "confused"),      # robot #277
    ("Sorry, are you the plumbers?", "confused"), ("You've lost me.", "confused"), ("What do you mean?", "confused"),
    ("I don't know what this is.", "confused"),                                      # BRAIN6's own list still counts
    ("Um, I'm not sure, maybe, er, I'd have to check.", "hesitant"),
    ("Um, yeah, go on.", None), ("We're a bit lost without a decent roofer, to be honest with you.", None),
    ("Which areas?", None),
])
def test_confused_and_unsure_callers_are_read(said, want):
    got = mood.read([said])
    assert got.mood == want
    assert (got.budget == 14) == (want in ("confused", "hesitant"))


@pytest.mark.parametrize("sentence, want", [
    ("We do leaks, damp, doors, roofs and gutters across London.", "We do leaks and damp."),
    ("We're a London repairs firm, and we'd like to get on your contractor list.",
     "We're a London repairs firm. We'd like to get on your contractor list."),
    ("Who looks after your repairs?", "Who looks after your repairs?"),
    ("Yes, I'm ConstFix's AI assistant, not a person, and we do leaks, damp, doors and roofs.",
     "Yes, I'm ConstFix's AI assistant, not a person, and we do leaks, damp, doors and roofs."),   # never touched
])
def test_one_thing_at_a_time(sentence, want):
    assert mood.plainer(sentence) == want


def test_never_cut_inside_a_list():
    t = ("No, we're not plumbers as such, we're a London repairs and maintenance firm, so we do leaks, damp and doors "
         "for blocks of flats.")
    assert script.shorten(t, 20).endswith("so we do leaks.")             # the old cut: a list's first item alone
    assert mood.cut(t, 20) == "No, we're not plumbers as such, we're a London repairs and maintenance firm."


def test_a_lost_caller_gets_one_short_thing_and_an_easy_question(ctx):
    seen = []
    s = _started(ctx, ["Okay, thanks. Um, we're a backup option, so if your usual lot can't get out, you've got someone "
                       "on the list. Would you be open to that?"], seen=seen)              # robot #277: 27 words
    said, _ = s.hear("Right, okay. Right, I'm getting a bit lost here.")
    assert "They're confused: slow down" in seen[-1][1] and "one thing at a time" in seen[-1][1]
    # SARAH-WORDS 7/ (robot calls): one plain question - 'Would you be open to that?' -> 'Would that be okay?'
    assert said == "Okay, thanks. Um, we're a backup option. Would that be okay?"


def test_a_confused_question_gets_a_plain_answer_with_no_list(ctx):
    s = _started(ctx, ["No, we're not plumbers as such, we're a London repairs and maintenance firm, so we do leaks, "
                       "damp, doors, roofs and gutters for blocks of flats. Who looks after your repairs?"])
    said, _ = s.hear("Sorry, are you the plumbers?")
    assert "doors" not in said and "roofs" not in said
    assert max(len(x.split()) for x in said.split(". ")) <= 14, said


def test_an_unsure_caller_hears_no_pressure(ctx):
    seen = []
    s = _started(ctx, ["No worries. Who looks after your repairs?"], seen=seen)
    s.hear("Um, I'm not sure, maybe, er, I'd have to check.")
    assert "be patient and simple" in seen[-1][1] and "No pressure" in seen[-1][1]


# ---------------------------------------------------------------- lesson 4: rushed - their questions first, no detour
@pytest.mark.parametrize("said, rushed, asked", [
    ("Right. I've got about two minutes. What trades do you cover, and which London areas?", True, 2),   # robot #272
    ("Make it quick, I've got a meeting.", True, 0), ("Keep it short, what is it?", True, 1),
    ("Which areas do you cover, and are you 24/7?", False, 2), ("Yes, go on.", False, 0),
])
def test_rushed_callers_and_their_questions_are_read(said, rushed, asked):
    assert mood.rushed(said) == rushed and mood.questions(said) == asked


def test_short_of_time_stays_true_for_the_call():
    r = mood.read(["I've only got a minute.", "Right, okay.", "Which areas do you cover?"])
    assert r.mood == "rushed" and r.budget == 14 and "short of time" in r.note


def test_a_rushed_caller_with_two_questions_gets_both_answers_and_no_detour(ctx):
    seen = []
    s = _started(ctx, ["Quick one then. We do leaks, damp, doors and roofs, across all of London plus Herts and Essex. "
                       "Which area is your block in?"], seen=seen)                     # robot #272: her own question
    said, _ = s.hear("Right. I've got about two minutes. What trades do you cover, and which London areas?")
    assert "answer each one" in seen[-1][1] and "No question back" in seen[-1][1]
    assert "Herts and Essex" in said and not said.rstrip().endswith("?"), said


def test_a_rushed_caller_still_hears_a_question_when_she_had_nothing_else(ctx):
    s = _started(ctx, ["Who's the best person to send our details to?"])
    said, _ = s.hear("I've got about two minutes. What do you need from me, and how long will it take?")
    assert said.rstrip().endswith("?")


@pytest.mark.parametrize("sentence, n, want", [                     # replay of robot #296 / #284 / #272
    ("Yeah, so basically, we cover leaks, damp, doors and that sort of day-to-day repair work.", 12,
     "Yeah, so basically, we cover leaks, damp, doors and that sort of day-to-day repair work."),
    ("So basically we take on the day-to-day repairs, leaks, damp, doors, that sort of thing.", 12,
     "So basically we take on the day-to-day repairs."),
    ("Yeah, we cover all London boroughs, plus the towns around it like Hertfordshire, Essex, Kent and Surrey.", 8,
     "Yeah, we cover all London boroughs, plus the towns around it like Hertfordshire, Essex, Kent and Surrey."),
])
def test_the_short_turn_cut_keeps_lists_and_the_areas_whole(sentence, n, want):
    assert mood.cut(sentence, n) == want


# ---------------------------------------------------------------- lesson 5: 'hold on' / 'I'm busy' - a few words back
BUSY_REPLY = ("Mm, okay. Sorry to catch you at a busy moment. Is there a better time to give you a ring, or would an "
              "email with our details be easier?")                                   # robot #299: 25 words


@pytest.mark.parametrize("said, want", [
    ("Hold on.", "holding"), ("Hang on, let me grab a pen.", "holding"), ("One sec, someone's at the door.", "holding"),
    ("Hang on, you're a robot?", None), ("Hang on, who is this?", None),               # those are questions about her
    ("Sorry, I'm in the middle of something. I can't really talk now.", "busy"),
])
def test_hold_on_and_busy_are_read(said, want):
    assert mood.read([said]).mood == want


@pytest.mark.parametrize("q, want", [
    ("Is there a better time to try you, or would an email with our details be easier?",
     "Is there a better time to try you?"),
    ("Um, is there a better time for me to try you, or would an email with our details be easier?",
     "Um, is there a better time for me to try you?"),
    ("Who looks after your contractors?", "Who looks after your contractors?"),
])
def test_an_either_or_question_keeps_its_first_option(q, want):
    assert mood.one_option(q) == want
    if want != q:
        assert mood.one_option(q, second=True) == "Would an email with our details be easier?"


def test_a_busy_caller_gets_a_few_words_and_one_plain_question(ctx):
    seen = []
    s = _started(ctx, [BUSY_REPLY], seen=seen)
    said, end = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert "about four words" in seen[-1][1] and "not an either/or" in seen[-1][1]
    # they said yes to the time earlier, so BRAIN6 would drop a time ask: the email option, short (lesson 8)
    assert said.endswith(". " + mood.BUSY_Q_EMAIL) and len(said.split()) <= 6 and not end
    assert "Sorry" not in said and "better time" not in said   # was 25 words: reactions, an apology, an either/or
    said, _ = s.hear("I can't really talk now.")                                            # SARAH-FLOW's close, as before
    assert "take you off our list" in said


def test_busy_straight_after_the_opening_keeps_the_better_time(ctx):
    s = _session(ctx, [BUSY_REPLY])                       # robot #280 / #299: busy is their first answer
    s.opening()
    said, end = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert said.endswith(". " + mood.BUSY_Q) and len(said.split()) <= 6 and not end                # lesson 8


def test_hold_on_gets_a_word_and_she_waits(ctx):
    seen = []
    s = _started(ctx, ["Sure, no rush. While you're there, who looks after your contractors?",
                       "Sure, take your time, I'll wait right here for you."], seen=seen)
    said, end = s.hear("Hang on, let me grab a pen.")
    assert "asked you to hold on" in seen[-1][1]
    assert said == "Sure, no rush." and not end           # no question, nothing else: she waits
    said, end = s.hear("One sec, someone's at the door.")
    assert said == "No worries." and not end               # nothing short enough of hers: an existing reaction line


def test_busy_and_hold_on_are_as_before_with_mood_off(ctx, monkeypatch):
    _limit(monkeypatch, "mood", False)
    s = _started(ctx, [BUSY_REPLY])
    said, _ = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert "Sorry to catch you" in said and len(said.split()) > 13


# ---------------------------------------------------------------- lesson 6: annoyed WITH HER (Ray's call #23)
RAY23 = ['Why did you say, "Got it"? Why could you not say something else, like, "Okay, let me explain to you"? Why '
         "can't you be more humanly like we agreed, you know?",
         "Did I ask you for that? Why are you taking your time mumbling, bumbling all these things?",
         "I don't even know what the call is about.", "Why you talking about an email?",
         "So, why you taking long to reply back, like, you know?", "You still haven't said what you actually do."]


@pytest.mark.parametrize("said", RAY23)
def test_annoyance_with_her_is_read(said):
    r = mood.read([said])
    assert r.mood == "frustrated" and "One calm, short acknowledgement" in r.note and "no 'sorry'" in r.note


@pytest.mark.parametrize("said", ["Are you a real person?", "Hang on, are you a robot?", "Why are you calling?",
                                  "Which areas do you cover?", "Not another sales call."])
def test_ai_questions_and_ordinary_lines_are_not_annoyance_with_her(said):
    assert mood.read([said]).mood != "frustrated"


def test_annoyed_with_her_twice_is_not_a_way_out():
    r = mood.read(RAY23[:2])                              # they still want the call - lesson 2's close is for the call
    assert r.mood == "frustrated" and not r.again


@pytest.mark.parametrize("sentence, blame", [
    ("Sorry, that's my fault.", True), ("I've been muddling this up.", True), ("I was rambling there.", True),
    ('I said "Got it" and I still haven\'t told you what this call is about.', True),
    ("That came out wrong, I didn't mean to take up your time.", True),
    ("We're a London repairs firm.", False), ("Fair point, I'm an AI, so I'll keep it simple.", False),
])
def test_talk_about_her_own_muddling_is_found_and_ai_lines_never_are(sentence, blame):
    assert mood.self_blame(sentence) == blame


def test_a_line_said_before_is_found_whatever_the_fillers():
    before = ["Got it. So, um, we're a London repairs and maintenance firm. I'm calling to see about getting us on "
              "your approved list."]
    assert mood.repeats("We're a London repairs and maintenance firm.", before)
    assert mood.repeats("You asked what this is about, so, quickly: we're a London repairs and maintenance firm.", before)
    assert mood.repeats("I'm ringing to see about getting us on your approved list.", before)
    assert not mood.repeats("We'd like to be on your contractor list for repairs in your blocks.", before)


def test_one_calm_acknowledgement_then_what_they_asked_for(ctx):
    seen = []
    s = _started(ctx, ["Got it. You're right, I'm sorry. I said \"Got it\" and I still haven't told you what this call "
                       "is about."], seen=seen)            # Ray #23 T29
    s._say("them", "What is this call about?")
    s._say("ai", "So we're a London repairs firm. How does that work on your side?")
    said, end = s.hear(RAY23[0])
    assert "what this call is about - in" in seen[-1][1] and "without saying again what we are" in seen[-1][1]   # 0244
    assert "sorry" not in said.lower() and "Got it" not in said and "I said" not in said and not end
    assert said.startswith(("You're right. We're ConstFix, a London repairs and maintenance firm",   # OBJECTIONS'
                            "You're right. We'd just like a place on your approved list"))   # RESTATE_BACKUP (0244:
    assert "London repairs" not in said                    # what we are was said already - never again)
    # restate (release 0208) or mood.CLEARER: either way, why we're calling, given plainly


def test_no_apology_loop_and_never_the_clearer_line_twice(ctx):
    s = _started(ctx, ["Sorry, that's my fault. I've been muddling this up.",
                       "Sorry, that's my fault. I've been muddling this up."])                 # Ray #23 T35, twice
    said, _ = s.hear(RAY23[1])
    assert "fault" not in said and "muddling" not in said and said.startswith(("We're ConstFix",   # was the apology
                                                                               script.RESTATE_BACKUP[:30]))
    said2, _ = s.hear("So, why you taking long to reply back, like, you know?")
    assert "fault" not in said2 and "muddling" not in said2 and said2 != said      # not the same line again
    assert mood.CLEARER not in said2                       # nothing added after OBJECTIONS' clear ask


def test_her_old_line_is_not_said_again_and_her_question_waits(ctx):
    s = _started(ctx, ["Who looks after your contractors? We're a London repairs and maintenance firm."])
    s._say("them", "Okay.")
    s._say("ai", "So, um, we're a London repairs and maintenance firm. Is that useful?")
    said, _ = s.hear("Did I ask you for that? Why are you taking your time mumbling, bumbling all these things?")
    assert "We're a London repairs and maintenance firm." not in said              # her old line, not again
    assert said.endswith("Who looks after your contractors?")                       # her question after the rest


def test_an_ai_line_is_never_touched_for_a_caller_annoyed_with_her(ctx):
    s = _started(ctx, ["Fair point, I'm an AI, so I'll keep it simple. We'd like to be on your contractor list."])
    said, _ = s.hear("Be more human, you're mumbling.")
    assert said.startswith("Fair point, I'm an AI")
    s = _started(ctx, ["Fair point."])
    said, _ = s.hear("Be more human, you sound like a machine.")    # an AI question: the AI line, in code, as before
    assert "not a person" in said or "AI" in said


def test_annoyed_with_her_as_before_with_mood_off(ctx, monkeypatch):
    _limit(monkeypatch, "mood", False)
    s = _started(ctx, ["Sorry, that's my fault. I've been muddling this up."])
    said, _ = s.hear(RAY23[1])
    assert mood.CLEARER not in said                       # the mood fallback is off (the other lanes' rules still run)


def test_talk_about_her_own_muddling_counts_as_her_one_sorry(ctx):
    s = _started(ctx, ["Mm, okay. I think I've been muddling things up, and that's on me. Shall I just send our "
                       "details over?"])                                           # Ray #23 T25
    s._say("them", "What did you mean?")
    s._say("ai", "I was rambling there. We're a backup for when your usual lot can't get out.")
    said, _ = s.hear("Okay.")
    assert said.startswith("Mm, okay.") and said.endswith("?") and "muddling" not in said and "on me" not in said


def test_a_reply_that_was_all_self_blame_never_becomes_the_team_will_confirm(ctx):
    s = _started(ctx, ["That's my fault. I've been muddling this up."])                # Ray #23 T37
    s._say("them", "Why did you tank me?")
    s._say("ai", "Sorry, that came out wrong.")
    said, _ = s.hear("You are.")
    assert said != script.FALLBACK and "fault" not in said and "muddling" not in said and \
        ("ConstFix" in said or said.startswith(script.RESTATE_BACKUP[:30]))   # 0244: the backup once what we are was said


# ---------------------------------------------------------------- lesson 7: what a rushed / unsure caller really says
@pytest.mark.parametrize("said, want", [
    ("Right. Well... Um, I'm not sure. Look, send me something in writing and I'll think about it.", "hesitant"),  # #325
    ("Hmm, I'm not sure. Who else do you do work for round here, then?", "hesitant"),                           # #312
    ("So what we'd want is... The thing is...", "trailing"), ("So what we'd want is, er", "trailing"),           # #334
    ("We use a couple of firms and", "trailing"),
    ("Look, I'm really rushed.", "rushed"), ("I'm really rushed.", "rushed"),                                     # #320
    ("I am... now. Go on.", None), ("Erm... yeah, go on.", "hesitant"),
])
def test_rushed_unsure_and_half_finished_turns_are_read(said, want):
    assert mood.read([said]).mood == want


@pytest.mark.parametrize("said", [
    "Right. Well... Um, I'm not sure. Lick. I'll send me something in writing and I'll think about it.",       # #325
    "Great. Look. I'm really not sure I just send me something in writing and I'll have a thank.",              # #325
    "Look! I'm really rushed. It just sent me something by email.",                                             # #320
    "Just email me the details.", "Can you put it in an email?",
])
def test_a_request_for_it_in_writing_is_found_under_the_hedges(said):
    assert mood.wants_writing(said) and mood.read([said]).mood != "chatty"


def test_a_hedge_with_a_request_gets_the_address_ask_not_more_pitch(ctx):
    seen = []
    s = _started(ctx, ["Really understand, no pressure at all. What's the best email address for it?"], seen=seen)
    s.hear("Great. Look. I'm really not sure I just send me something in writing and I'll have a thank.")
    note = seen[-1][1]
    assert "They want it by email" in note                 # SARAH-OBJECTIONS' address ask stays the one note on it
    assert "They're chatty" not in note and "touch warmer" not in note   # #325: it used to read as chatty (pitch)


def test_an_unsure_caller_who_asked_something_is_told_to_do_that_first(ctx):
    seen = []
    s = _started(ctx, ["We work with managing agents across London. Who looks after your contractors?"], seen=seen)
    s.hear("Hmm, I'm not sure. Who else do you do work for round here, then?")
    assert "they asked for something: do exactly that first" in seen[-1][1]


def test_a_half_sentence_gets_a_word_and_she_lets_them_finish(ctx):
    seen = []
    s = _started(ctx, ["Go on, I'm listening.", "Right, so we're a London repairs firm, and we'd like to be on your "
                       "list. Who handles contractors?"], seen=seen)
    said, end = s.hear("So what we'd want is... The thing is...")                    # robot #334
    assert "stopped mid-sentence" in seen[-1][1] and said == "Go on, I'm listening." and not end
    said, _ = s.hear("We use a couple of firms and")
    assert said == mood.TRAIL_REPLY                        # her reply was a pitch: only a short prompt to go on


def test_really_rushed_is_short_of_time_for_the_call():
    r = mood.read(["Look, I'm really rushed.", "Right.", "What do you do?"])
    assert r.mood == "rushed" and r.budget == 14


def test_a_bare_got_it_to_a_caller_annoyed_with_her_becomes_the_clearer_line(ctx):
    s = _started(ctx, ["Got it."])                       # Ray #23: 'Why did you say "Got it"?'
    said, _ = s.hear(RAY23[0])
    assert said == mood.CLEARER_ACK + " " + mood.CLEARER and said != script.FALLBACK


# ---------------------------------------------------------------- lesson 8 (Teacher's #9): a busy caller, about 4 words
BUSY_ROBOT = [   # her replies to 'I'm in the middle of something / can't talk' on robot calls (#280 #298 #299 #306)
    "Okay. Sorry to catch you mid-task. Is there a better time I could try you, or would an email with our details be "
    "easier?",
    "Oh, no problem at all. Um, is there a better time for me to try you, or would an email with our details be easier?",
    BUSY_REPLY,
    "Mm, okay. Oh, no problem at all. Um, is there a better time to try you, or would an email with our details be "
    "easier?",
]


@pytest.mark.parametrize("reply", BUSY_ROBOT)
def test_a_busy_caller_gets_about_four_words_and_a_kind_exit(ctx, reply):
    s = _session(ctx, [reply, "Lovely, thanks. [END]"])
    s.opening()
    said, end = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert len(said.split()) <= 6 and said.endswith(mood.BUSY_Q) and not end, said   # was 24-29 words (9-16 after 5/)
    assert "um" not in said.lower().split() and "Sorry" not in said and " or " not in said
    said, _ = s.hear("Tomorrow maybe.")                                                # SARAH-FLOW's kind exit
    assert "take you off our list" in said


def test_her_own_short_busy_question_is_kept(ctx):
    s = _session(ctx, ["No problem. When's better?"])
    s.opening()
    said, _ = s.hear("Sorry, I'm in the middle of something. I can't really talk now.")
    assert said == "No problem. When's better?"


@pytest.mark.parametrize("t, want", [("Oh, no problem at all.", "No problem."), ("No worries at all.", "No worries."),
                                     ("Mm, okay.", "Mm, okay."), ("Sorry to catch you mid-task.",
                                                                  "Sorry to catch you mid-task.")])
def test_a_long_reaction_keeps_its_core(t, want):
    assert mood.core_reaction(t) == want
