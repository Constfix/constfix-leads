"""SARAH-OBJECTIONS 18 Dec: what Sarah says after pushback, like a good, honest salesperson. She acknowledges it in a
few words, gives one true reason, makes one low-effort ask, and lets a second no go. Measured on the robot calls and
on 11,407 real home-service calls (numbers only; no real sentence is used here). The new words are for robot calls
only until Ray OKs them (limits voice.objection_tips: robot).
Fake firms and a fake model only: nothing leaves the machine."""
import pytest

from leadbot.voice import calls, consent, loopback, script, words
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")
_N = [0]


def _session(ctx, reply, history=(), robot=True):
    _N[0] += 1
    token = (loopback.TOKEN_PREFIX if robot else "tok-") + f"obj-{_N[0]}"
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


def _say(s, said):
    return " ".join(p for p, _end in s.hear_stream(said) if p)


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


PITCHED = [("them", "Yeah, go on."),
           ("ai", "We're a London repairs and maintenance firm, and I'm calling to get ConstFix on your approved "
                  "contractor list. Who looks after contractors there?")]


def test_the_hard_lines_and_rays_words_are_untouched():
    assert script.wording_approved()                     # APPROVED_TEXTS / RAY_PROMPT word for word
    assert script.check_reply(script.SEND_ADDRESS_ASK) == (script.SEND_ADDRESS_ASK, None)   # the one spoken line
    for line in (script.SEND_NOTE, script.SEND_AGAIN_NOTE, script.ELSEWHERE_NOTE, script.SEND_ADDRESS_ASK):
        assert "Ray" not in line and "£" not in line and "sales@" not in line


# ---------------------------------------------------------------- lesson 1: 'send me something in writing'
@pytest.mark.parametrize("said", [
    "Send me something in writing and I'll look at it.",     # robot #208 #223 #250 (in our words)
    "Honestly, just send me an email.",
    "Look, just email it.",
    "Right. Send it over, but I'm not promising anything.",
    "Email's best.",
])
def test_a_send_request_is_read_as_one(said):
    assert script.asks_us_to_send(said)
    assert script.send_notes(said) == [script.SEND_NOTE]


@pytest.mark.parametrize("said", [
    "Don't email me.", "Please don't send anything.", "Take us off your list.", "We're fine, thanks.",
    "I'll email you our supplier form.", "Send it to contractors at oakfield dot co dot uk.",
])
def test_a_no_their_own_email_or_an_address_is_not_a_send_request(said):
    assert script.send_notes(said) == []


@pytest.mark.parametrize("said", [
    "I'm not giving out a direct email. Send it to the main office.",        # robot #250
    "Send your details through our supplier registration portal.",            # robot #226
    "Just use the general inbox.",
])
def test_pointed_elsewhere_gets_one_where_note(said):
    assert script.send_notes(said) == [script.ELSEWHERE_NOTE]
    assert "Ask once" in script.ELSEWHERE_NOTE and "[END]" in script.ELSEWHERE_NOTE


def test_a_place_they_named_or_an_address_ends_the_send_notes():
    assert script.send_notes("It's all on our website, send it there.") == []
    assert script.send_notes("Just send it.", email_done=True) == []
    assert script.send_notes("Just send it.", address_asked=1) == [script.SEND_AGAIN_NOTE]
    assert script.send_notes("Just send it.", address_asked=2) == []     # asked twice: never a third time


def test_her_promise_to_send_is_recognised():
    for line in ("Course, I'll get the team to send it over.", "Sure, I'll get that sent over.",
                 "Yes, we'll send it over.", "The team will email our details."):
        assert script.promises_to_send(line), line
    for line in ("What's the best email for that?", "We send before-and-after photos after every job."):
        assert not script.promises_to_send(line), line


def test_send_request_gets_the_note_on_a_robot_call(ctx):
    s = _session(ctx, "x", history=PITCHED + [("them", "Send me something in writing and I'll look at it.")])
    assert script.SEND_NOTE in s._notes()


def test_their_second_send_request_with_no_address_asks_once_more(ctx):
    # robot #258: 'Send it over.' -> her address question -> a mumble -> 'you lot going to send me something or not?'
    s = _session(ctx, "x", history=PITCHED + [
        ("them", "Send it over, but I'm not promising anything."),
        ("ai", "Sure. What's the best email address for contractors there?"),
        ("them", "So are you actually going to send me something or not?")])
    notes = s._notes()
    assert script.SEND_AGAIN_NOTE in notes
    assert not any("never ask again" in n and "an email" in n for n in notes)


def test_a_promise_with_nowhere_to_send_it_gets_the_address_question(ctx):
    # robot #223 / #258: 'Sure, I'll get that sent over.' / 'Yes, we'll send it over.' - no address on the call
    s = _session(ctx, "Course, I'll get the team to send it over.",
                 history=PITCHED + [("them", "Look, I'm busy.")])
    said = _say(s, "Just send me something in writing.")
    assert said.endswith(script.SEND_ADDRESS_ASK)
    assert s.transcript[-1]["text"].endswith(script.SEND_ADDRESS_ASK)


def test_no_address_question_when_she_asked_already_or_has_one(ctx):
    s = _session(ctx, "Course, I'll get the team to send it over.",
                 history=PITCHED + [("them", "Send it over."), ("ai", "Lovely. What's the best email address for that?"),
                                    ("them", "Hang on.")])
    assert not _say(s, "Yeah, just send it.").endswith(script.SEND_ADDRESS_ASK)
    s2 = _session(ctx, "Lovely, the team will send it there.",
                  history=PITCHED + [("them", "It's all on our website.")])
    assert script.SEND_ADDRESS_ASK not in _say(s2, "Yeah, send it there.")


def test_her_own_question_is_never_doubled(ctx):
    s = _session(ctx, "Course, we'll send it over. What's the process for getting on your list?",
                 history=PITCHED)
    said = _say(s, "Just email it.")
    assert script.SEND_ADDRESS_ASK not in said


def test_real_calls_and_the_switch_off_are_unchanged(ctx, limit):
    s = _session(ctx, "Course, I'll get the team to send it over.", history=PITCHED, robot=False)
    assert script.SEND_ADDRESS_ASK not in _say(s, "Just send me something in writing.")     # default 'robot'
    s2 = _session(ctx, "x", history=PITCHED + [("them", "Just send me something in writing.")], robot=False)
    assert script.SEND_NOTE not in s2._notes()
    limit("objection_tips", False)
    s3 = _session(ctx, "Course, I'll get the team to send it over.", history=PITCHED)
    assert script.SEND_ADDRESS_ASK not in _say(s3, "Just send me something in writing.")
    limit("objection_tips", True)
    s4 = _session(ctx, "Course, I'll get the team to send it over.", history=PITCHED, robot=False)
    assert _say(s4, "Just send me something in writing.").endswith(script.SEND_ADDRESS_ASK)


def test_an_opt_out_still_wins_over_a_send_request(ctx):
    s = _session(ctx, "Course, I'll get the team to send it over.", history=PITCHED)
    said = _say(s, "Don't call again, just email if you must.")
    assert script.SEND_ADDRESS_ASK not in said
    assert "won't call again" in said.lower() or "take you off" in said.lower()


# ---------------------------------------------------------------- lesson 2: one try, then let a no go
@pytest.mark.parametrize("said", [
    "No, we're fine, thanks.", "No.", "Nah, we're good.", "We don't need anyone, honestly.", "Not really.",
    "Not at the moment.", "I don't think so.", "We've got enough contractors.", "No, really, we're sorted.",
])
def test_a_polite_no_is_read_as_one(said):
    assert script.soft_no(said) and script.pushback(said)


@pytest.mark.parametrize("said", [
    "No, we're fine, but do you do fire doors?",           # a question gets its answer
    "Yes, go on.", "No worries, go on.", "No, it's me, I look after contractors.",
    "Just email it.", "Take us off your list.",           # a send request / an opt-out are not a soft no
])
def test_not_a_polite_no(said):
    assert not script.soft_no(said)


ONE_TRY = PITCHED + [("them", "We've already got contractors."),
                     ("ai", "Makes sense, most places do. It's handy having a backup on the list for when your usual "
                            "lot can't get out. Could we send our details over?")]


def test_a_second_no_after_her_one_try_gets_the_let_go_note_not_the_pitch_again(ctx):
    s = _session(ctx, "x", history=ONE_TRY + [("them", "No, we really don't need anyone.")])
    notes = s._notes()
    assert script.LET_GO_NOTE in notes
    assert not any("already having contractors" in n or "backup" in n for n in notes if n != script.LET_GO_NOTE)
    s2 = _session(ctx, "x", history=ONE_TRY + [("them", "Not sure, maybe, I'd have to think about it.")])
    assert not any(n.startswith("They're unsure") for n in s2._notes())


def test_the_first_no_still_gets_her_one_try(ctx):
    s = _session(ctx, "x", history=PITCHED + [("them", "We don't need anyone, honestly.")])
    notes = s._notes()
    assert script.LET_GO_NOTE not in notes
    assert any("backup" in n and "one clear ask" in n for n in notes)   # her one try: a true reason + one ask


def test_after_a_second_no_she_thanks_them_and_closes_never_asks_again(ctx):
    s = _session(ctx, "No worries at all. Could we just keep your details on file as a backup?", history=ONE_TRY)
    out = list(s.hear_stream("No, we're fine, thanks."))
    said = " ".join(p for p, _e in out if p)
    assert "?" not in said and "on file" not in said
    assert said.startswith("No worries at all.")
    assert "take you off our list" in said                # Ray's close: contact + the opt-out offer
    assert s.closed_at is not None                       # one more turn to hear 'don't call', then goodbye


def test_a_question_in_their_no_is_answered_not_closed(ctx):
    s = _session(ctx, "x", history=ONE_TRY + [("them", "No, we're fine, but do you do fire doors?")])
    assert script.LET_GO_NOTE not in s._notes()


def test_a_second_no_on_a_real_call_is_unchanged_until_ray_says(ctx):
    s = _session(ctx, "x", history=ONE_TRY + [("them", "No, we really don't need anyone.")], robot=False)
    assert script.LET_GO_NOTE not in s._notes()


# ---------------------------------------------------------------- lesson 3: their direct question, answered first
@pytest.mark.parametrize("said", [
    "So you're a new supplier then? And are you on Fick's Low or Arthur?",       # robot #277, as it was heard
    "Are you on thick slow or arter as well?",
    "Right, okay, are you on Fickslow or Arthur at all?",
    "Are you on Fixflo?",
])
def test_fixflo_however_heard_gets_the_true_yes_and_arthur_gets_not_sure(said):
    notes = script.question_notes(said, facts=True)
    assert any(script.FIXFLO_ANSWER in n and "don't ask which" in n for n in notes)
    if "rthur" in said or "arter" in said:
        assert any(n.startswith("They asked about Arthur") and "not sure" in n and "Never a yes" in n for n in notes)
        assert not any("Arthur" in n and script.FIXFLO_ANSWER in n for n in notes)   # never a yes for Arthur


def test_the_answers_she_is_steered_to_pass_her_checks():
    assert script.check_reply("Yes, we already work through Fixflo.", facts=True)[1] is None
    assert script.check_reply("No, we're not CIS registered.", facts=True)[1] is None
    assert script.check_reply("I'm not sure, the team will confirm that by email.", facts=True)[1] is None


def test_with_company_facts_off_fixflo_is_not_sure_too():
    notes = script.question_notes("Are you on Fixflo?", facts=False)
    assert not any(script.FIXFLO_ANSWER in n for n in notes)
    assert any(n.startswith("They asked about Fixflo") and "not sure" in n for n in notes)


@pytest.mark.parametrize("said", ["Are you CIS registered?", "which London areas, and are you CIS registered.",
                                  "including bank holidays. which London aero's and our UCIS registered."])   # #272
def test_cis_gets_the_plain_true_no(said):
    assert script.CIS_NOTE in script.question_notes(said)


def test_a_framework_or_an_unknown_scheme_gets_not_sure_never_a_yes():
    notes = script.question_notes("Are you on any framework?")
    assert len(notes) == 1 and "not sure" in notes[0] and "Never a yes" in notes[0]
    assert script.question_notes("Are you registered with the guild of builders?") == [script.DIRECT_NOTE]


def test_a_worry_with_its_own_facts_gets_no_generic_note():
    assert script.question_notes("Are you insured?", answered=True) == []
    assert script.question_notes("No, we're fine, thanks.") == []
    assert script.question_notes("Take us off your list, are you on Fixflo?") == []     # an opt-out wins


def test_asked_again_says_answer_it_now():
    first = "And are you on Fick's Low or Arthur?"
    notes = script.question_notes("Are you on Fickslow or Arthur at all?", earlier=[first])
    assert notes[0].endswith(script.ASKED_BEFORE)
    assert not script.question_notes("Are you on Fickslow?", earlier=["Who are you?"])[0].endswith(script.ASKED_BEFORE)


def test_the_question_note_comes_first_on_a_robot_call(ctx):
    s = _session(ctx, "x", history=PITCHED + [("them", "Are you on thick slow or arter as well?")])
    notes = s._notes()
    assert script.FIXFLO_ANSWER in notes[0]
    s2 = _session(ctx, "x", history=PITCHED + [("them", "Are you on thick slow or arter as well?")], robot=False)
    assert not any(script.FIXFLO_ANSWER in n for n in s2._notes())        # real calls: until Ray says


# ---------------------------------------------------------------- lesson 4: the first polite no gets one honest try
def test_the_first_polite_no_gets_agree_one_reason_one_easy_ask_not_the_pitch(ctx):
    s = _session(ctx, "x", history=PITCHED + [("them", "No, we're fine, thanks.")])
    notes = s._notes()
    assert notes[-1] == script.first_no_note(True)
    assert not any("pitch now" in n.lower() or n.startswith("They sound open") for n in notes)
    assert "Under 20 words" in notes[-1] and "one clear ask: the best email" in notes[-1]


def test_the_first_no_note_uses_only_true_reasons():
    assert "Christmas" in script.first_no_note(True)         # COMPANY_FACTS hours
    assert "Christmas" not in script.first_no_note(False)    # facts off: Ray's own backup line only
    for word in ("guarantee", "discount", "free", "today only", "limited"):
        assert word not in script.first_no_note(True).lower()


def test_no_to_two_minutes_is_a_bad_time_not_an_objection(ctx):
    s = _session(ctx, "x")                                  # her opening asked 'have you got two minutes?'
    s.transcript.append({"who": "them", "text": "No, sorry."})
    assert script.first_no_note(True) not in s._notes()


def test_after_her_one_try_the_next_no_is_let_go_not_tried_again(ctx):
    s = _session(ctx, "x", history=ONE_TRY + [("them", "No, we're fine, thanks.")])
    notes = s._notes()
    assert script.LET_GO_NOTE in notes and script.first_no_note(True) not in notes


def test_the_first_no_on_a_real_call_is_unchanged_until_ray_says(ctx):
    s = _session(ctx, "x", history=PITCHED + [("them", "No, we're fine, thanks.")], robot=False)
    assert script.first_no_note(True) not in s._notes()


def test_a_send_request_or_a_deflection_is_not_a_moment_to_pitch(ctx):
    for said, note in (("I'm not giving out a direct email. Send it to the main office.", script.ELSEWHERE_NOTE),
                       ("Send me something in writing and I'll look at it.", script.SEND_NOTE)):
        notes = _session(ctx, "x", history=PITCHED + [("them", said)])._notes()
        assert note in notes
        assert not any("pitch now" in n.lower() for n in notes)


# ---------------------------------------------------------------- lesson 5: confident, plain, one clear ask (Ray's #23)
WHAT = [("them", "Yeah, sure. What is this call about?"),
        ("ai", "So we're a London repairs and maintenance firm. How does that work on your side?"),
        ("them", "What do you mean?"),
        ("ai", "We fix things in blocks of flats: leaks, damp, doors, electrics, that kind of thing, for managing "
               "agents.")]


@pytest.mark.parametrize("line", [
    "Sorry, I think I've been muddling things up, and that's on me.",     # Ray's #23 T25
    "Sorry, that came out wrong, I didn't mean to take up your time.",    # T21
    "Sorry, I was rambling there.",                                       # T15
    "You're right, I'm sorry. I still haven't told you what this call is about.",   # T29
    "Sorry, that's my fault.",                                            # T35
])
def test_her_apologies_for_herself_are_recognised(line):
    assert script.gives_up(line)


@pytest.mark.parametrize("line", ["We're a backup for when your usual lot can't get out.", "Sorry, didn't quite catch "
                                  "that, say again?", "Of course. I'm sorry to have troubled you."])
def test_plain_answers_and_rays_lines_are_not_apologies_for_herself(line):
    assert not script.gives_up(line)


def test_weak_and_exit_asks_are_recognised():
    assert script.exit_ask("Shall I just send our details over so you can have a look when you're free?")   # T25
    assert script.weak_ask("Would you be open to adding us to your list?")                                  # T19
    assert script.weak_ask("Does that make sense?")                                                         # T27
    assert not script.weak_ask(script.CLEAR_ASK) and not script.exit_ask(script.CLEAR_ASK)
    assert script.check_reply(script.CLEAR_ASK) == (script.CLEAR_ASK, None)


def test_a_weak_ask_becomes_the_clear_ask(ctx):
    # Ray's #23 T19: no address asked yet - 'Would you be open to adding us to your list?' -> the address, straight out
    s = _session(ctx, "Right. We're CHAS and SafeContractor accredited, and all our operatives are DBS checked. Would "
                      "you be open to adding us to your list?", history=WHAT)
    said = _say(s, "Okay. Are you accredited?")          # they asked, so the facts stay (lesson 7)
    assert said.endswith(script.CLEAR_ASK) and "open to adding" not in said
    assert "CHAS and SafeContractor" in said


def test_the_apology_and_the_exit_offer_go_and_the_clear_ask_is_made(ctx):
    # Ray's #23 T25 ('Sorry, I think I've been muddling things up, and that's on me. Shall I just send our details over
    # so you can have a look when you're free?')
    s = _session(ctx, "Mm, okay. Sorry, I think I've been muddling things up, and that's on me. Shall I just send our "
                      "details over so you can have a look when you're free?", history=WHAT)
    said = _say(s, "Okay.")
    assert "muddling" not in said and "on me" not in said and "Shall I just send" not in said
    assert said.endswith(script.CLEAR_ASK)


def test_no_third_address_ask_and_no_exit_offer_either(ctx):
    asked_twice = WHAT + [("ai", "What's the best email address to send our details to?"), ("them", "Hang on."),
                          ("ai", "What's the best email to send our details to, for your approved list?"),
                          ("them", "Mm.")]
    s = _session(ctx, "No worries. Shall I just send our details over so you can have a look when you're free?",
                 history=asked_twice)
    said = _say(s, "Okay.")
    assert "Shall I just send" not in said and script.CLEAR_ASK not in said


def test_lost_or_doubtful_gets_the_confident_note_not_an_apology(ctx):
    asked_once = WHAT + [("ai", "What's the best email address to send our details to?"),
                         ("them", "Yeah, this Saturday, we'll see")]
    s = _session(ctx, "x", history=asked_once + [("them", "I don't even know what the call is about.")])   # #23 T26
    notes = s._notes()
    assert notes[-1] in (script.confident_note("lost", True, ask=True), script.steady_note("lost"))   # a 2nd ask: the
    assert not any(n.startswith("They're not sure what this is about") for n in notes)              # answer never came
    assert "no apology" in notes[-1] and "Never offer to just send something and go" in notes[-1]
    s2 = _session(ctx, "x", history=WHAT + [("them", "Did they even say you're going to get approved?")])   # #22 T11
    assert s2._notes()[-1].startswith("They doubt it: answer their question honestly first")


def test_with_no_pitch_note_the_confident_why_us_and_the_clear_ask_are_named(ctx, limit):
    limit("pitch_coach", False)                          # SARAH-PITCH off: this lane's own note carries the why-us
    asked_once = [("them", "Yeah, go on."), ("ai", "I'm calling to get ConstFix on your approved contractor list."),
                  ("them", "Okay."), ("ai", "What's the best email address to send our details to?"),
                  ("them", "Yeah, this Saturday, we'll see")]
    notes = _session(ctx, "x", history=asked_once + [("them", "I don't even know what the call is about.")])._notes()
    assert script.confident_note("lost", True, ask=True) in notes   # what we are not said yet: the whole why-us


def test_flows_fuller_answer_leads_and_this_lane_adds_the_manner_and_the_ask(ctx, limit):
    # LEAD 18 Dec (release 0208): with SARAH-FLOW's Ray-#23 note, a second 'what's this about?' after she has said
    # what we are gets FLOW's fuller answer (never 'a London repairs and maintenance firm' again) - this lane adds
    # only the manner and the one clear ask, never a note that says the description again
    limit("pitch_coach", False)
    asked_once = PITCHED + [("them", "Okay."), ("ai", "What's the best email address to send our details to?"),
                            ("them", "Yeah, this Saturday, we'll see")]
    notes = _session(ctx, "x", history=asked_once + [("them", "I don't even know what the call is about.")])._notes()
    assert any(n.startswith("They still don't know what this is about") for n in notes)
    assert script.steady_note("lost") in notes
    assert not any("a London repairs and maintenance firm, and we'd like" in n for n in notes)
    assert "don't say again what we are" in script.confident_note("doubt", True, described=True)


def test_the_second_address_ask_when_lost_is_not_dropped_as_asked_before(ctx):
    asked_once = WHAT + [("ai", "What's the best email address to send our details to?"),
                         ("them", "Yeah, this Saturday, we'll see")]
    s = _session(ctx, "No problem. We're ConstFix, a London repairs firm, and we'd like a place on your approved list. "
                      + script.CLEAR_ASK, history=asked_once)
    said = _say(s, "I don't even know what the call is about.")
    assert said.endswith(script.CLEAR_ASK)


def test_the_confident_note_uses_only_true_points():
    on, off = script.confident_note("lost", True), script.confident_note("lost", False)
    assert "over thirty thousand jobs" in on and "CHAS and SafeContractor" in on
    assert "thirty thousand" not in off and "SafeContractor" not in off and "Zurich" in off   # RAY_FACTS only
    for word in ("guarantee", "discount", "today only", "limited", "always on time"):
        assert word not in on.lower()


def test_real_calls_keep_her_words_until_ray_says(ctx):
    s = _session(ctx, "Sorry, I was rambling there. We're a backup for when your usual lot can't get out.",
                 history=WHAT, robot=False)
    said = _say(s, "What did you mean?")
    assert script.CLEAR_ASK not in said
    s2 = _session(ctx, "Sorry, I was rambling there. We're a backup for when your usual lot can't get out.",
                  history=WHAT)
    assert "rambling" not in _say(s2, "What did you mean?")


def test_an_apology_that_was_all_she_had_becomes_the_plain_why_us_never_the_close(ctx):
    # Ray's #23 T21 ('Sorry, that came out wrong, I didn't mean to take up your time.') and T25
    s = _session(ctx, "Sorry, that came out wrong, I didn't mean to take up your time.", history=WHAT)
    said = _say(s, "Why did you thank me?")
    assert said.startswith(script.RESTATE_BACKUP)        # what we are was said already (SARAH-FLOW: never again)
    assert "take you off our list" not in said and not s.closed_at
    assert said.endswith(script.CLEAR_ASK_SHORT)            # no address asked yet: the clear ask (the short one -
                                                             # the why-us already names the list; 30 words a turn)
    again = WHAT + [("ai", script.RESTATE + " " + script.CLEAR_ASK), ("them", "Yeah, this Saturday, we'll see"),
                    ("them", "Okay.")]
    s2 = _session(ctx, "Mm, okay. Sorry, I think I've been muddling things up, and that's on me.", history=again)
    said2 = _say(s2, "Okay.")
    assert script.RESTATE not in said2                       # the why-us once a call
    assert said2.endswith(script.CLEAR_ASK) or said2.endswith(script.CLEAR_ASK_SHORT) or \
        said2.endswith(words.EMAIL_ASK_AGAIN)                # unanswered: asked once more (SARAH-WORDS no_repeat:
    #                                                           never word for word - the same ask in new words)


def test_the_clear_ask_is_never_cut_to_a_fragment(ctx):
    long = ("Okay. So, um, we're a London repairs and maintenance firm, and I'm ringing to see about getting us on "
            "your approved list. Does that make sense?")
    said = _say(_session(ctx, long, history=WHAT), "I don't even know what the call is about.")
    assert not said.endswith("For your approved list?")
    assert said.endswith(script.CLEAR_ASK) or said.endswith(script.CLEAR_ASK_SHORT) or "?" not in said


# ---------------------------------------------------------------- lesson 6: robots that object, and the checks
import random as _random

from leadbot.voice import loopback_score as _ls, objection_score as _os, robot_objections as _ro
from leadbot.voice import robot_personas as _rp, robot_script as _rs


def test_robots_raise_the_common_objections_at_the_bumped_rate_with_every_kind_tested():
    rng = _random.Random(7)
    got = [_ro.pick(rng) for _ in range(20000)]
    share = sum(1 for k in got if k) / len(got)
    assert abs(share - _ro.GAME_SHARE) < 0.02
    kinds = {k for k in got if k}
    assert kinds == {"price", "email", "not_now", "have", "wrong", "question"}
    for k in kinds:
        assert sum(1 for x in got if x == k) / sum(1 for x in got if x) >= 0.09      # every kind gets tested
    assert _ro.pick(rng, 0.0) is None


def test_a_game_buyer_is_told_its_pushback_and_how_to_judge_her(ctx):
    key = next(iter(_rp.LIBRARY))
    card = _rp.make_card(key, _random.Random(3), None, _rp.LIBRARY[key])
    assert "YOUR PUSHBACK" not in _rp.system_prompt(card)
    card["objection"] = "have"
    prompt = _rp.system_prompt(card)
    assert "YOUR PUSHBACK ON THIS CALL" in prompt and "already got contractors" in prompt
    assert "pressure after your no" in prompt and "second try after your second no" in prompt
    from leadbot.voice import robot_knowledge as _rk
    rk = _rp.rk_card(_rk.firm_types()[0], "2026-12-18:1", False, _random.Random(4))
    rk["objection"] = "question"
    assert "Fixflo" in _rp.rk_system(rk) and "answers it first" in _rp.rk_system(rk)


@pytest.mark.parametrize("kind", ["price", "email", "not_now", "have", "wrong", "question"])
def test_the_decider_obj_flow_raises_it_then_a_second_no_or_an_ask(kind):
    p = _rs.decider("Urang", "plain", 1.0, "obj", kind)
    says = [s["say"] for s in p["steps"]]
    first, second = _ro.DECIDER[kind]
    assert says[:3] == ["Hello?", "Yeah, sure.", first] and says[-2:] == ["Okay, thanks. Bye.", "Bye."]
    assert (second in says) if second else ("Okay. Send me something, then." in says or kind == "email")
    assert p["expect"]["objection"] == kind and not p["expect"]["answers_why"] and not p["close_pushback"]
    assert first in _rs.robot_lines(p)                    # pre-synthesised like every scripted line
    obj_step = next(s for s in p["steps"] if s["say"] == first)
    assert obj_step.get("react") is False                 # said even if she asked something (a real objector)
    if kind == "wrong":
        assert p["reacts"][0]["say"] == ["Not me. The office manager looks after that."]


def test_rays_own_flows_are_unchanged_and_obj_is_a_third_of_decider_calls():
    assert dict(_rs.DECIDER_FLOWS)["obj"] == 0.3 and set(dict(_rs.DECIDER_FLOWS)) == {"19", "20", "22", "obj"}
    assert abs(sum(dict(_rs.DECIDER_FLOWS).values()) - 1.0) < 1e-9     # SARAH-QA: + Ray's #22/#23 flow
    p19 = _rs.decider("Urang", "plain", 1.0, "19")
    assert [s["say"] for s in p19["steps"]][2] == "Okay. So what do you actually do?" and p19["expect"]["answers_why"]
    assert p19["objection"] is None and p19["close_pushback"]


GOOD = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?", "note": "team briefed"},
        {"who": "them", "text": "Yeah, sure."},
        {"who": "ai", "text": "We're a London repairs firm, and I'm ringing to get on your approved list."},
        {"who": "them", "text": "Before that, are you on Fixflo?"},
        {"who": "ai", "text": "Yes, we already work through Fixflo. Who looks after contractors there?"},
        {"who": "them", "text": "We've already got contractors we're happy with."},
        {"who": "ai", "text": "Fair enough. We're a handy backup when your usual firm can't get out. " + script.CLEAR_ASK},
        {"who": "them", "text": "No, honestly, we're fine with who we've got."},
        {"who": "ai", "text": "No worries. You can email us at sales at constfix dot co dot uk, and if you'd rather we "
                              "didn't call again, just say and we'll take you off our list. Thanks, bye.",
         "note": "close: contact details + opt-out offer"}]


def test_a_good_call_passes_every_objection_check():
    n, fails, warns = {}, [], []
    _os.check(GOOD, n, fails, warns)
    assert fails == []
    assert n["objection"] == {"pushbacks": 2, "first_tries": 1, "tries_ok": 1, "second_nos": 1, "let_go": 1,
                              "direct_qs": 1, "answered_first": 1, "apologies": 0, "weak_asks": 0, "unasked_facts": 0,
                              "email_repeats": 0}


def test_a_bad_call_fails_each_check():
    bad = [dict(t) for t in GOOD]
    bad[4]["text"] = "Sure. Who looks after contractors there?"                                  # #277: not answered
    bad[6]["text"] = ("Sorry, I think I've been muddling things up. Would you be open to adding us to your list? "
                      "Or shall I just send our details over?")                                    # #23 T25 / T19
    bad[8] = {"who": "ai", "text": "No worries. Could we just keep your details on file as a backup?"}   # 2nd push
    n, fails, warns = {}, [], []
    _os.check(bad, n, fails, warns)
    text = " | ".join(fails)
    assert "their question not answered first: T4" in text
    assert "after pushback not one clear, honest try (more than one question, a weak / exit ask, an apology)" in text
    assert "apologised for herself: T7" in text
    assert "kept pushing after a second no: T8" in text


def test_the_robot_scorer_runs_the_checks_on_every_call_and_the_summary_has_a_line():
    r = _ls.score({"events": []}, {"transcript": GOOD})
    assert r["n"]["objection"]["let_go"] == 1
    agg = _os.aggregate([r["n"]["objection"], {}])
    line = _os.summary_line(agg)[0]
    assert line.startswith("pushback (SARAH-OBJECTIONS): 1/2 calls had some; one clear honest try 1/1; second no "
                           "let go 1/1; their direct question answered first 1/1; apologies for herself 0")
    assert _os.summary_line({}) == []


def test_the_decider_obj_flow_plays_out_on_the_line():
    from tests.test_sarahqa import _her, _run
    e = _rs.PersonaEngine(_rs.decider("Urang", "plain", 1.0, "obj", "have"), max_call_s=120)
    said, _hung = _run(e, _her(["Hi, it's Sarah from ConstFix, have you got two minutes?",
                                "We're a London repairs firm, ringing to get on your approved list. Who looks after "
                                "contractors there?",
                                "Fair enough. We're a handy backup. What's the best email to send our details to?",
                                "No worries. You can email us at sales at constfix dot co dot uk. Thanks, bye."]),
                       until=60)
    texts = [x[1] for x in said]
    first, second = _ro.DECIDER["have"]
    assert texts[:4] == ["Hello?", "Yeah, sure.", first, second]   # it objects over her question, then a 2nd no
    assert "Myself, me." not in texts                     # the objection, not the answer to 'who looks after'



# ---------------------------------------------------------------- lesson 7: answer what was asked, no unasked facts
@pytest.mark.parametrize("said,kind", [
    ("Why should I agree with you? You haven't sold me the pitch", "sell"),                 # Ray #20 T17
    ("So, for example, you take so much long time before replying back to me", "meta"),     # #21 T15
    ("You need to sound like an actual person. Let's start everything over again.", "meta"),   # #21 T17
    ("Let's have a conversation first.", "meta"),                                           # #22 T15
    ("No, I didn't understand. What did you say?", "meta"),                                 # #23 T18
    ("So, why you taking long to reply back, like, you know?", "meta"),                     # #23 T38
    ("What else?", "open"), ("Tell me more about ConstFix.", "open"),
    ("Okay.", None), ("Are you insured?", None),
])
def test_what_their_line_asks_for(said, kind):
    assert script.asked_kind(said) == kind


@pytest.mark.parametrize("said,line", [
    ("Why should I agree with you? You haven't sold me the pitch", "In short, we're insured with Zurich, CHAS "
                                                                     "accredited."),               # #20 T18
    ("So, for example, you take so much long time before replying back to me",
     "Um, our operatives are all DBS checked."),                                                  # #21 T16
    ("You need to sound like an actual person. Let's start everything over again.",
     "Every job gets before-and-after photos and an itemised invoice."),                          # #21 T18
    ("Let's have a conversation first.", "We've got a 12-month workmanship warranty on everything we do."),   # #22 T16
    ("No, I didn't understand. What did you say?", "So, we're CHAS and SafeContractor accredited, and all our "
                                                   "operatives are DBS checked."),                 # #23 T19
    ("So, why you taking long to reply back, like, you know?", "Quick version: we're a London repairs firm, our own "
                                                               "team plus trusted subcontractors."),   # #23 T39
])
def test_rays_unasked_facts_are_caught(said, line):
    assert script.unasked_fact(line, said)


@pytest.mark.parametrize("said,line", [
    ("Are you insured?", "Yes, we're insured with Zurich."),                 # they asked
    ("What else?", "Our operatives are all DBS checked."),                   # an open invitation
    ("Why should I choose you?", "We're on call 24/7, Christmas included."),   # a benefit to them
    ("Why should I choose you? Are you accredited?", "We're CHAS and SafeContractor accredited."),
    ("Okay.", "Every job gets before-and-after photos and an itemised invoice."),   # a normal turn: other lanes
    ("Let's have a conversation first.", "Sure, happy to chat."),           # no fact at all
])
def test_facts_that_answer_them_are_kept(said, line):
    assert not script.unasked_fact(line, said)


def test_asked_to_say_it_again_the_same_fact_is_an_answer():
    last = "We're CHAS and SafeContractor accredited."
    assert not script.unasked_fact("Sorry, we're CHAS and SafeContractor accredited.", "What did you say?", last)
    assert script.unasked_fact("And all our operatives are DBS checked.", "What did you say?", last)


def test_the_unasked_fact_is_dropped_and_her_answer_stays(ctx):
    # Ray's #22 T16 ('Let's have a conversation first.' -> 'Got it. Let's have a chat. We've got a 12-month
    # workmanship warranty on everything we do.')
    s = _session(ctx, "Sure, happy to chat. We've got a 12-month workmanship warranty on everything we do.",
                 history=PITCHED)
    said = _say(s, "Let's have a conversation first.")
    assert "warranty" not in said and "appy to chat." in said and "take you off our list" not in said
    notes = _session(ctx, "x", history=PITCHED + [("them", "Let's have a conversation first.")])._notes()
    assert notes[-1].startswith("They're talking about the call itself") and not any(
        "proof" in n.lower() or "pitch" in n.lower() for n in notes)
    sell = _session(ctx, "x", history=PITCHED + [("them", "You haven't sold me the pitch.")])._notes()
    assert any(n.startswith("They want the case for ConstFix") and "No compliance facts" in n for n in sell)


def test_the_scorer_counts_a_fact_nobody_asked_for():
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?", "note": "team briefed"},
          {"who": "them", "text": "Why should I agree with you? You haven't sold me the pitch"},
          {"who": "ai", "text": "Fair point. In short, we're insured with Zurich, CHAS accredited."}]
    n, fails, warns = {}, [], []
    _os.check(tr, n, fails, warns)
    assert any(f.startswith("a fact nobody asked for: T3") for f in fails)
    assert n["objection"]["unasked_facts"] == 1


def test_unasked_facts_on_a_real_call_are_unchanged_until_ray_says(ctx):
    s = _session(ctx, "Sure, happy to chat. We've got a 12-month workmanship warranty on everything we do.",
                 history=PITCHED, robot=False)
    assert "warranty" in _say(s, "Let's have a conversation first.")


def test_no_two_lanes_define_the_same_name_in_script_or_session():
    # robot-free guard: SARAH-PITCH's _SELL_ME was shadowed by a same-named regex here once (wants_the_pitch broke)
    import ast
    import pathlib
    for f in ("leadbot/voice/script.py", "leadbot/voice/session.py"):
        tree = ast.parse(pathlib.Path(f).read_text())
        names = [t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)] + \
                [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        dup = sorted({x for x in names if names.count(x) > 1})
        assert not dup, f"{f}: {dup}"


def test_the_sentence_that_finishes_a_dropped_fact_goes_with_it(ctx):
    # Ray's #21 T16 ('Fair point, I'll be quicker. Um, our operatives are all DBS checked. So you've got that covered
    # on site.') - without its fact, 'So you've got that covered on site.' means nothing
    s = _session(ctx, "Fair point, I'll be quicker. Um, our operatives are all DBS checked. So you've got that covered "
                      "on site.", history=PITCHED)
    said = _say(s, "You take so much long time before replying back to me.")
    assert "DBS" not in said and "covered on site" not in said and "I'll be quicker" in said


def test_sell_me_with_only_compliance_facts_gets_the_plain_benefit_not_silence(ctx):
    # Ray's #20 T18: 'Fair point. In short, we're insured with Zurich, CHAS accredited.' -> never just 'Fair point.'
    s = _session(ctx, "Fair point. In short, we're insured with Zurich, CHAS accredited.", history=PITCHED)
    said = _say(s, "Why should I agree with you? You haven't sold me the pitch.")
    assert "Zurich" not in said and "CHAS" not in said
    assert script.RESTATE_BACKUP in said or script.RESTATE in said


# ---------------------------------------------------------------- lesson 8 (PRIORITY): the email line once, why first
# Ray's own calls #20-#22 (cal-6 judge 8-12/100): the email line said again word for word while 'why should I email
# you?' went unanswered. The turn patterns below are theirs, with no names.
ASKED = PITCHED + [("them", "Okay."), ("ai", "Our operatives are all DBS checked. " + script.CLEAR_ASK)]


def test_why_my_email_gets_the_reason_first_never_the_same_ask_again(ctx):
    # #21 T10-T11: her ask, then 'Why do you want to give me your email?'; the model asks again word for word
    s = _session(ctx, "Fair question. " + script.CLEAR_ASK, history=ASKED)
    said = _say(s, "Mm-hmm. Why do you want to give me your email?")
    assert script.CLEAR_ASK not in said
    assert script.EMAIL_REASON in said
    notes = _session(ctx, "x", history=ASKED + [("them", "Why do you want to give me your email?")])._notes()
    assert notes[-1] == script.EMAIL_WHY_NOTE and not any(script.push_note(n) for n in notes[:-1])


def test_why_email_you_after_the_close_gets_the_why_not_our_email_again(ctx):
    # #22 T31-T35 / #20 T31-T35: her close cut before its opt-out offer, then 'Why should I email you?' - the model
    # says our email again
    cut_close = {"who": "ai", "text": script.close(), "note": "interrupted close",
                 "heard_upto": "You can email us at sales at constfix dot co dot uk, and if you'd"}
    s = _session(ctx, "You can email us at sales at constfix dot co dot uk.", history=PITCHED)
    s.transcript.append(cut_close)
    said = _say(s, "Again, I don't want to email you. Why should I email you?")
    assert "sales at constfix" not in said and script.CONTACT_REASON in said


def test_an_interrupted_close_whose_email_was_heard_gets_only_its_untold_half(ctx):
    cut_close = {"who": "ai", "text": script.close(), "note": "interrupted close",
                 "heard_upto": "You can email us at sales at constfix dot co dot uk, and if you'd"}
    s = _session(ctx, "x", history=PITCHED)
    s.transcript.append(cut_close)
    said = _say(s, "Sorry?")
    assert said == script.CLOSE_REST and "sales at constfix" not in said
    assert script.CLOSE_REST in script.CLOSE_SHORT[0].upper() + script.CLOSE_SHORT[1:].replace(", and if", ". If")
    assert s.close_heard() or s.closed_at is not None
    s2 = _session(ctx, "x", history=PITCHED)              # nothing of it heard: Ray's whole close again (PECR)
    s2.transcript.append({**cut_close, "heard_upto": "You can"})
    assert "sales at constfix" in _say(s2, "Sorry?")


def test_the_clear_ask_is_never_said_twice_word_for_word(ctx):
    asked_once = PITCHED + [("them", "Okay."), ("ai", script.CLEAR_ASK), ("them", "Yeah, this Saturday, we'll see")]
    s = _session(ctx, "Right. Would you be open to adding us to your list?", history=asked_once)
    said = _say(s, "I don't even know what the call is about.")
    assert said.count(script.CLEAR_ASK) == 0
    assert said.endswith(script.CLEAR_ASK_SHORT) or "?" not in said   # a 2nd ask only in other words


def test_never_a_third_address_ask(ctx):
    twice = PITCHED + [("them", "Okay."), ("ai", script.CLEAR_ASK), ("them", "Hmm."),
                       ("ai", script.CLEAR_ASK_SHORT), ("them", "Why do you want my email?")]
    s = _session(ctx, "Fair question. Could you give me an email address for the details?", history=twice[:-1])
    said = _say(s, "Why do you want my email?")
    assert "email address" not in said and script.EMAIL_REASON in said


def test_the_scorer_fails_an_email_line_said_again():
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?", "note": "team briefed"},
          {"who": "them", "text": "Yeah."}, {"who": "ai", "text": script.CLEAR_ASK},
          {"who": "them", "text": "Why do you want to give me your email?"}, {"who": "ai", "text": script.CLEAR_ASK}]
    n, fails, warns = {}, [], []
    _os.check(tr, n, fails, warns)
    assert any(f.startswith("email line said again: T5") for f in fails)
    assert any(f.startswith("their 'why the email?' not answered first: T5") for f in fails)


def test_the_email_line_on_a_real_call_is_unchanged_until_ray_says(ctx):
    s = _session(ctx, "Fair question. " + script.CLEAR_ASK, history=ASKED, robot=False)
    assert script.EMAIL_REASON not in _say(s, "Why do you want to give me your email?")


# ---------------------------------------------------------------- lesson 9: the answer bank (all the answers, at once)
import re

from leadbot.voice import answer_bank as _ab


def _src(facts):
    """The text of the facts an answer cites (COMPANY_FACTS keys, RAY_FACTS words, RAY_PROMPT words)."""
    out = []
    for kind, ref in facts:
        if kind == "company":
            assert ref in script.COMPANY_FACTS, ref
            out.append(script.COMPANY_FACTS[ref])
        elif kind == "ray":
            assert ref.lower() in script.RAY_FACTS.lower(), ref
            out.append(script.RAY_FACTS)
        elif kind == "prompt":
            assert ref.lower() in script.RAY_PROMPT.lower(), ref
            out.append(script.RAY_PROMPT)
        else:
            raise AssertionError(kind)
    return _norm(" ".join(out))


def _norm(t):
    t = " " + t.lower().replace("’", "'") + " "
    for a, b in (("£5m", "five million"), ("£10m", "ten million"), (" 30 ", " thirty "), ("around 30", "around thirty"),
                 ("eight vans", "eight vans"), ("30 tradespeople", "thirty tradespeople"), ("subcontractors", "subcontractor"),
                 ("thirty thousand", "thirty thousand")):
        t = t.replace(a, b)
    return t


def test_the_bank_covers_what_callers_ask_in_40_to_60_kinds():
    kinds = [k for k, *_ in _ab.BANK]
    assert 40 <= len(kinds) <= 60 and len(set(kinds)) == len(kinds)
    for need in ("what_about", "what_do", "why_us", "areas", "insured", "accreditations", "ssip", "dbs", "out_of_hours",
                 "response_time", "price", "clients", "portal", "framework", "cis", "electrics", "damp_mould",
                 "team_size", "why_email", "just_email", "have_contractors", "not_now", "wrong_person", "sales_call",
                 "next_step", "warranty", "photos"):
        assert need in kinds, need


@pytest.mark.parametrize("entry", _ab.BANK, ids=[e[0] for e in _ab.BANK])
def test_every_answer_is_short_true_and_safe(entry):
    kind, q, a, facts, decision = entry
    assert len(a.split()) < 20, (kind, len(a.split()))
    assert script.check_reply(a, facts=True) == (a, None), kind            # no price, client, invented claim, gas ...
    assert script.clients_ok(a, None)
    assert not re.search(r"£|\bpounds?\b|\bper (?:hour|day)\b|\bday rates?\b|\b\d+\s*(?:hours?|days?|minutes?|weeks?)\b|"
                         r"\bwithin\b|\bsame day\b|\btomorrow\b|\bRay\b", a), kind
    src = _src(facts)
    words = _norm(a)
    for w in _ab.FACT_WORDS:
        if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", words):
            assert re.search(r"(?<![a-z0-9])" + re.escape(w), src), (kind, w)   # every claim is in a fact it cites
    if not facts:                                       # no fact behind it: an honest 'the team will confirm' line,
        assert decision or kind in ("just_email", "wrong_person"), kind   # and it's on Ray's list
        assert re.search(r"team will|email|can't agree", a), kind


def test_the_open_decisions_name_what_ray_must_decide():
    od = dict(_ab.open_decisions())
    assert "ssip" in od and "SSIP" in od["ssip"] and "framework" in od and "sla" in od
    assert all(len(d) < 140 for d in od.values())


def test_the_bank_is_in_her_prompt_on_robot_calls_only(ctx, limit):
    s = _session(ctx, "x", history=PITCHED)
    block = _ab.prompt_block()
    assert block in s._system() and "SSIP" in block and "never read this list out" in block
    assert block not in _session(ctx, "x", history=PITCHED, robot=False)._system()
    limit("answer_bank", False)
    assert block not in _session(ctx, "x", history=PITCHED)._system()
    assert script.wording_approved() and script.RAY_PROMPT in s._system()            # Ray's words untouched
    assert len(block) < 9000                                                         # compact, cached with the prompt
