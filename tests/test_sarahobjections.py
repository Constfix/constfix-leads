"""SARAH-OBJECTIONS 18 Dec: what Sarah says after pushback, like a good, honest salesperson. She acknowledges it in a
few words, gives one true reason, makes one low-effort ask, and lets a second no go. Measured on the robot calls and
on 11,407 real home-service calls (numbers only; no real sentence is used here). The new words are for robot calls
only until Ray OKs them (limits voice.objection_tips: robot).
Fake firms and a fake model only: nothing leaves the machine."""
import pytest

from leadbot.voice import calls, consent, loopback, script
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
    assert any("backup" in n and "?" in n for n in notes)  # her one try: the true reason (a backup) + one ask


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
    assert "Under 20 words" in notes[-1] and "one easy question" in notes[-1]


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
