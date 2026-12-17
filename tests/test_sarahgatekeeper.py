"""SARAH-GATEKEEPER 18 Dec 2026 (lane YOU) - the front desk before the right person is on the line.

Lesson 1 (robot #307, a school reception, and #265 / sarahflow-5's healthcare reception): 'I'm on reception, so I can
take a message, but the premises side is out on inspections today.' got 'Okay. The team will confirm that for you.'
(her 'today' blocked as a time, the reply replaced by FALLBACK), then the pitch again and 'Who looks after contractors
there?' to someone who had just said that side was out. A good human caller leaves a short message or asks for the
best email (real calls: name + reason, or the best email / number).

Every reply below is the model's own words (faked here) or Ray's approved close. Fake data only: no network, and no
sentence from the real calls."""
import pytest

from leadbot.voice import calls, consent, gatekeeper, script
from leadbot.voice.session import CallSession


def _row(ctx, number="+442079460998"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                         "imported_at) VALUES (?, 'Oakfield Block Management', 'ok', 1, 'test', 1, 'x', "
                         "datetime('now'))", (number,))


def _session(ctx, replies, seen=None):
    cid = _row(ctx)
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tokG{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    return CallSession(ctx, call_id, llm=llm)


# ---------------------------------------------------------------- lesson 1: the person is out / take a message
@pytest.mark.parametrize("said", [
    "Hi There. I'm on reception. so I can take a message. but the premise of this side is that I'm in special today.",
    "She's out on inspections all day, can I take a message?",
    "He's in a meeting. Best thing is to email the general inbox.",
    "We don't really put sales calls through, sorry.",
    "I'll pass it on, but I can't promise anything.",
    "Send me what you've got and I'll pass it on.",
    "Our premises side is out today.",
    "The property manager's on site all day.",
    "Nobody's in from that team this week.",
])
def test_front_desk_lines_are_heard(said):
    assert gatekeeper.front_desk(said)


@pytest.mark.parametrize("said", ["We're not interested.", "We manage forty blocks.", "They're not interested really.",
                                  "We're out of budget this year.", "I'm in a meeting.", "Yeah, go on.",
                                  "Who's calling, please?", "The office is out of paper."])
def test_ordinary_lines_are_not_the_front_desk(said):
    assert not gatekeeper.front_desk(said)


def test_robot_307_a_message_not_the_fallback_and_no_push_past_the_desk(ctx):
    seen = []
    s = _session(ctx, ["Oh, out on inspections today, no worries. Could you pass on that Sarah from ConstFix rang "
                       "about your contractor list? Who looks after contractors there?"], seen)
    s.opening()
    reply, end = s.hear("Hi there. I'm on reception, so I can take a message, but the premises side is out on "
                        "inspections today.")
    assert script.FALLBACK not in reply                    # before: 'The team will confirm that for you.'
    assert "today" not in reply and "Who looks after" not in reply
    assert "Could you pass on that Sarah from ConstFix rang about your contractor list?" in reply and not end
    assert reply.endswith("take you off our list. Thanks, bye.")   # lesson 7: our email + thanks (Ray's close)
    assert "front desk" in seen[-1][1] and "our email and the thanks follow" in seen[-1][1]   # the model was told
    assert "anyone's name" in seen[-1][1]                  # Ray's NDA rule: never a name


def test_nothing_left_for_the_desk_is_rays_close_never_the_fallback(ctx):
    s = _session(ctx, ["Oh, she's out today? When will she be back?"])
    s.opening()
    reply, end = s.hear("She's out on inspections all day, can I take a message?")
    assert script.FALLBACK not in reply
    assert "sales at constfix dot co dot uk" in reply and "take you off our list" in reply   # Ray's approved close
    assert s.transcript[-1]["note"].startswith("close")


def test_a_desk_that_wont_put_sales_calls_through_is_not_pushed(ctx):
    seen = []
    s = _session(ctx, ["No problem at all, thanks anyway. Is there anyone else I could speak to? [END]"], seen)
    s.opening()
    reply, end = s.hear("We don't really put sales calls through, sorry.")
    assert "anyone else" not in reply and "take you off our list" in reply
    assert "won't put calls like this through" in seen[-1][1]


def test_desk_note_after_an_email_was_given_is_thanks_and_end(ctx):
    note = gatekeeper.desk_note("I'll pass it on to her.", email_taken=True)
    assert "[END]" in note and "No pitch" in note
    assert gatekeeper.desk_note("We manage forty blocks.") is None


def _switch_off(monkeypatch, key):
    from leadbot.voice import session as sess
    real = sess._vlimit
    monkeypatch.setattr(sess, "_vlimit", lambda ctx, k, default: False if k == key else real(ctx, k, default))


def test_the_desk_switch_off_leaves_the_old_flow(ctx, monkeypatch):
    _switch_off(monkeypatch, "gatekeeper")
    seen = []
    s = _session(ctx, ["Okay, no problem. What's the best email for our details?"], seen)
    s.opening()
    s.hear("She's out on inspections all day, can I take a message?")
    assert "front desk" not in seen[-1][1]


@pytest.mark.parametrize("words,push", [("Who looks after your contractors there?", True),
                                        ("When will she be back?", True), ("Is there a better time to try her?", True),
                                        ("Could I speak to someone else about it?", True),
                                        ("Could you pass on that Sarah from ConstFix called?", False),
                                        ("What's the best email to send our details to?", False)])
def test_pushes_past_the_desk(words, push):
    assert gatekeeper.pushes(words) is push


# ---------------------------------------------------------------- lesson 2: quiet on hold, the same person back
# Real calls (AIxBlock home-service, numbers only): 'let me check / I'll check' is 4,943 of 14,412 hold phrases, 'hang
# on' 308, 'put you on hold' among 1,860 hold asks; real holds run ~10 s median (p90 24-52 s), so the 6 s 'Hello? You
# still there?' went out over most of them when the phrase wasn't recognised. First words back: mostly 'okay / so' or
# the news; a bare 'hello' 116, 'this is / speaking' 96.
def _bridge(ctx, now):
    from leadbot.voice import agent
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,Company,consent,Internal agreement\n020 7946 0001,Oak Block Management Ltd,yes,\n"))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokGK', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokGK", amd="HUMAN", llm=lambda s, u: "Lovely.", cfg={"fillers": 0},
                         clock=lambda: now[0])
    b.defer = lambda fn: None
    return b


@pytest.mark.parametrize("said", ["Let me check if she's in.", "Hang on, I'll just get her for you.",
                                  "I'll put you on hold.", "Okay, let me check.", "Give me two secs.",
                                  "Let me see if he's free."])
def test_the_real_calls_hold_phrases_put_her_on_hold(ctx, said):
    from leadbot.voice import agent
    now = [10.0]
    b = _bridge(ctx, now)
    assert b.hold_turn(said) == (agent.HOLD_OK, False) and b.on_hold is not None
    now[0] += 20                                          # a real hold's p75: no 'still there?' over it
    b.quiet_from, b.media_at = 10.0, 0.0
    assert b.tick() is None


@pytest.mark.parametrize("said", ["I'll see if we need anyone, send me an email.", "I've got two minutes, go on.",
                                  "Hold on, who's calling please?", "Let me check, what's it regarding?",
                                  "Right, I'll check with the team and get back to you if we need anyone."])
def test_a_turn_that_wants_her_answer_is_never_a_hold(ctx, said):
    b = _bridge(ctx, [10.0])
    assert b.hold_turn(said) is None and b.on_hold is None


def test_the_same_receptionist_back_is_answered_never_the_opening_again(ctx):
    b = _bridge(ctx, [10.0])
    b.hold_turn("I'll just see if she's free.")
    assert b.hold_turn("Hi, sorry, she's in a meeting, can I take a message?") is None   # before: the opening again
    assert b.on_hold is None
    assert not any("put through" in str(t.get("note") or "") for t in b.session.transcript)


def test_a_bare_hello_after_let_me_check_is_the_same_person_after_a_transfer_a_new_one(ctx):
    from leadbot.voice import agent
    b = _bridge(ctx, [10.0])
    b.hold_turn("Let me check if he's around.")
    assert b.hold_turn("Hello?") is None                  # the same person checking she's still there
    b.hold_turn("Okay, I'll put you through now.")
    said, end = b.hold_turn("Hello?")                    # whoever picked up after the transfer
    assert said == script.opening(b.session.briefed()) and end is False
    assert agent.HOLD_OK == "Yes, of course."


def test_back_with_another_put_through_stays_on_hold(ctx):
    from leadbot.voice import agent
    now = [10.0]
    b = _bridge(ctx, now)
    b.hold_turn("One moment please.")
    now[0] += 10                                          # back after a real hold (past the tail window)
    assert b.hold_turn("She's free, I'll put you through now.") == (agent.HOLD_OK, False)
    assert b.on_hold is not None and b.hold_transfer
    said, _ = b.hold_turn("Facilities, Jo speaking.")
    assert said == script.opening(b.session.briefed())


def test_the_hold_switch_off_is_the_old_hold(ctx, monkeypatch):
    _switch_off(monkeypatch, "gatekeeper")
    b = _bridge(ctx, [10.0])
    assert b.hold_turn("Let me check if she's in.") is None          # the old patterns only
    assert b.hold_turn("Hold on, I'll put you through.") is not None


# ---------------------------------------------------------------- lesson 3: a fresh short intro after a transfer
# Real calls: after a transfer the new person opens with 'this is / speaking / how can I help', and the caller's
# re-intro to them is short (median 15 words), not the whole story again. Before, the questions she had asked the
# front desk counted as 'already asked' of the new person ('never ask again: adding us'), and nothing told the model
# the new person had heard only her name.
def _bridge_llm(ctx, now, replies, seen):
    from leadbot.voice import agent
    consent.import_rows(ctx, consent.rows_from_upload(
        "l.csv", b"Number,Company,consent,Internal agreement\n020 7946 0002,Oak Block Management Ltd,yes,\n"))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokGT', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    replies = list(replies)

    def llm(system, user):
        seen.append(user)
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    b = agent.TurnBridge(ctx, "tokGT", amd="HUMAN", llm=llm, cfg={"fillers": 0}, clock=lambda: now[0])
    b.defer = lambda fn: None
    return b


def test_after_a_transfer_the_new_person_gets_a_fresh_short_intro_and_her_questions(ctx):
    seen = []
    b = _bridge_llm(ctx, [10.0], ["It's about getting ConstFix on your contractor list. Would you be open to adding "
                                  "us to your contractor list?",
                                  "I'm calling about getting ConstFix on your approved contractor list. Would you be "
                                  "open to adding us to your contractor list?"], seen)
    b.session.opening()
    b.heard("Yeah, go on, what's it about?")              # the front desk
    assert b.hold_turn("Okay, I'll put you through to facilities.")[0] == "Yes, of course."
    said, _ = b.hold_turn("Facilities, Jo speaking.")
    assert said == script.opening(b.session.briefed())    # the short approved opening: who she is, again
    reply, end = b.heard("Yeah, hi, go on.")
    assert "put through to someone new" in seen[-1] and "never give the whole pitch" in seen[-1]
    assert "Already asked on this call" not in seen[-1]  # before: 'adding us' asked of the front desk counted
    assert "adding us to your contractor list?" in reply and not end


def test_since_put_through_is_the_whole_call_without_a_transfer():
    t = [{"who": "ai", "text": "Hi.", "note": "team briefed"}, {"who": "them", "text": "Hello."}]
    assert gatekeeper.since_put_through(t) == t
    t2 = t + [{"who": "ai", "text": "Hi, it's Sarah from ConstFix.", "note": gatekeeper.PUT_THROUGH_NOTE},
              {"who": "them", "text": "Go on."}]
    assert gatekeeper.since_put_through(t2) == t2[2:]
    assert gatekeeper.transfer_note(t2) and gatekeeper.transfer_note(t) is None


# ---------------------------------------------------------------- lesson 4: a short, clear reason to the screener
# Robot #265 / #307 ('Hello, Example Healthcare, reception. Who's calling, please?'): the briefed who line asks a
# screener 'Have you got two minutes?' and gives no reason. Real answers to 'who's calling / what's it regarding' run
# median 6 words, p90 17. SCREEN_WHO is new wording: robot calls only (limits voice.gatekeeper_who 'robot').
def _robot_session(ctx, replies, seen=None, robot=True, number="+442079460998"):
    from leadbot.voice import loopback
    cid = _row(ctx, number)
    token = f"{loopback.TOKEN_PREFIX}gk{cid}" if robot else f"tokS{cid}"
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, token))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append(user)
        return replies.pop(0) if replies else pytest.fail("the model was not expected here")
    return CallSession(ctx, call_id, llm=llm)


@pytest.mark.parametrize("said", ["Hello, Example Healthcare, reception. Who's calling, please?",
                                  "Who's calling, and what's it about?", "Hello? Who's this, and what's it regarding?"])
def test_the_screener_hears_who_and_why_in_one_short_line_on_robot_calls(ctx, said):
    s = _robot_session(ctx, [])
    s.opening()
    reply, end = s.hear(said)
    assert reply == gatekeeper.SCREEN_WHO and not end      # before: BRIEFED_WHO, '... Have you got two minutes?'
    assert "Sarah" in reply and "ConstFix" in reply and "contractor list" in reply
    assert len(reply.split()) <= 17                        # real answers: p90 17 words
    assert script.check_reply(reply, None)[1] is None      # within Ray's rules (no time, price, name ...)


def test_real_calls_keep_rays_who_line_until_approved(ctx):
    s = _robot_session(ctx, [], robot=False)
    s.opening()
    reply, _ = s.hear("Who's calling, and what's it about?")
    assert reply == script.BRIEFED_WHO
    assert script.wording_approved()                       # Ray's approved texts untouched


def test_a_plain_whos_calling_still_gets_rays_line_and_the_screen_line_is_never_said_twice(ctx):
    seen = []
    s = _robot_session(ctx, ["Sorry, I'm calling to see if you'd add ConstFix to your contractor list for repairs."],
                       seen)
    s.opening()
    first = s.hear("Who's calling?")[0]          # no screening words: Ray's line, as before (SARAH-FLOW's
    assert first != gatekeeper.SCREEN_WHO and first.startswith("It's Sarah from ConstFix")   # who_short may cut it)
    s2 = _robot_session(ctx, ["It's about getting ConstFix onto your contractor list for repairs."], seen,
                        number="+442079460999")
    s2.opening()
    assert s2.hear("Hello, reception. Who's calling, please?")[0] == gatekeeper.SCREEN_WHO
    reply, _ = s2.hear("Sorry, who's this and what's it regarding?")  # asked again: SARAH-FLOW's who-loop guard
    assert reply != gatekeeper.SCREEN_WHO


def test_whats_it_regarding_alone_gets_a_one_line_reason_note(ctx):
    seen = []
    s = _session(ctx, ["It's about getting ConstFix onto your contractor list for repairs."], seen)
    s.opening()
    s.hear("And what's it regarding?")
    assert "what the call is about" in seen[-1][1] and "two minutes" in seen[-1][1]


# ---------------------------------------------------------------- lesson 5: the desk passes it on, not her
# SARAH-TEACH #10 (886 real calls where a front desk takes a message; the caller gives it in a sentence) and robot
# #307 T9: 'Sure, um, I can pass it on.' - she took the receptionist's role. My count (gk_message.py, 408 clear offers
# in 11,405 calls): the reply is median 15 words (p75 20), one sentence in 46%, and never 'I'll pass it on' back (0).
@pytest.mark.parametrize("words,role", [("Sure, um, I can pass it on.", True), ("I'll let her know.", True),
                                        ("I'll take a message.", True), ("I'd pass that along.", True),
                                        ("Could you pass on that Sarah from ConstFix called?", False),
                                        ("Could you pass it on to her?", False), ("I'll leave it with you.", False),
                                        ("We do repairs for blocks in London.", False)])
def test_taking_the_front_desks_role(words, role):
    assert gatekeeper.takes_role(words) is role


def test_robot_307_t9_she_never_says_she_will_pass_it_on(ctx):
    seen = []
    s = _session(ctx, ["Sure, um, I can pass it on. It's Sarah from ConstFix, we do repairs for London blocks and "
                       "would love a spot on your contractor list. What's the best email for our details?"], seen)
    s.opening()
    reply, end = s.hear("Could you tell me what the call is about? and what you're with. I'll pass it on.")
    assert "pass it on" not in reply                       # before: 'Sure, um, I can pass it on.' said first
    assert reply.startswith("It's Sarah from ConstFix") and "best email" not in reply   # lesson 7: no ask
    note = seen[-1][1]
    assert "ONE statement" in note and "never say you'll pass it on" in note


# ---------------------------------------------------------------- lesson 7 (SARAH-TEACH #15): who, what, the email,
# then thanks. Reception offers to take a message (886 of 11,285 home-service calls; outbound gatekeepers 45 of 4,004):
# one statement from her (who she is, what we do), then Ray's approved close in code - our email, the opt-out, 'Thanks,
# bye.' - never an ask for their email, never a question back.
def test_a_message_offer_gets_who_and_what_then_our_email_and_thanks(ctx):
    seen = []
    s = _session(ctx, ["No problem at all. It's Sarah from ConstFix, a London repairs and maintenance firm, hoping to "
                       "get onto your approved contractor list. What's the best email for our details?"], seen)
    s.opening()
    reply, end = s.hear("Sorry, the premises officer is out today. Can I take a message?")
    assert "It's Sarah from ConstFix, a London repairs and maintenance firm" in reply      # who + what
    assert "best email" not in reply                                                      # before: asked theirs
    assert reply.endswith("You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call "
                          "again, just say and we'll take you off our list. Thanks, bye.")   # our email, then thanks
    assert s.transcript[-1]["note"].startswith("close")
    assert "our email and the thanks follow in code" in seen[-1][1] and "not a question" in seen[-1][1]


def test_she_is_out_without_a_message_offer_still_asks_for_the_best_email(ctx):
    seen = []
    s = _session(ctx, ["No worries. What's the best email for our details?"], seen)
    s.opening()
    reply, end = s.hear("She's out on inspections all day.")
    assert reply.endswith("What's the best email for our details?") and not end
    assert "ask for the best email" in seen[-1][1]


def test_the_screener_asking_what_the_call_is_about_counts_as_screening():
    assert gatekeeper.screens("Could you tell me what the call is about, and which firm you're with?")


# ---------------------------------------------------------------- lesson 6: SARAH-QA's 'hold' receptionist
def test_hold_robot_same_variant_message_once_then_thanks_and_the_close(ctx):
    """robot_script.hold('same'): 'Hold on, please, I'll see if they're free.' - silence - 'Sorry, the premises officer
    is out today. Can I take a message?' - 'Okay, I'll pass that on.' - 'Okay, bye then.'"""
    from leadbot.voice import agent, robot_script
    seen = []
    now = [10.0]
    b = _bridge_llm(ctx, now, ["No problem, it's Sarah from ConstFix, we'd love a spot on your contractor list for "
                               "repairs. What's the best email for our details?"], seen)
    b.session.opening()
    assert b.hold_turn("Hold on, please, I'll see if they're free.") == (agent.HOLD_OK, False)
    now[0] += 30
    assert b.tick() is None                                # quiet on hold
    assert b.hold_turn(robot_script.RECEPTION_BACK) is None   # the same receptionist: an ordinary turn
    reply, end = b.heard(robot_script.RECEPTION_BACK)
    assert "today" not in reply and "best email" not in reply and not end   # lesson 7: who + what, then
    assert "it's Sarah from ConstFix" in reply and reply.endswith("Thanks, bye.")   # our email and thanks (close)
    reply, end = b.heard("Okay, I'll pass that on.")      # after the close: the line goes down, nothing twice
    assert end and "best email" not in reply


def test_the_email_ask_is_never_made_twice_to_a_desk():
    note = gatekeeper.desk_note("She's out on site all day.", email_asked=True)
    assert "already left your message and asked for an email" in note and "[END]" in note


# Robot #366: 'Hold on, please, I'll see if they're free.' heard as 'Hold on there.' + 'Teeth, I'll see you there,
# freeze.' - the second segment ended the hold: 'Sorry, didn't quite catch that, say again?' into it, 'Hello? You
# still there?', then the close and a hang-up while still on hold. Robot #367: 'Hold on.' / 'Please.' / 'I'll see if
# they're free.' got 'Thanks.' into the hold and 'Yes, of course.' twice.
def test_robot_366_the_rest_of_the_hold_line_keeps_her_quiet_on_hold(ctx):
    from leadbot.voice import agent
    now = [10.0]
    b = _bridge(ctx, now)
    assert b.hold_turn("Hold on there.") == (agent.HOLD_OK, False)
    now[0] += 1.5
    assert b.hold_turn("Teeth, I'll see you there, freeze.") == ("", False)   # before: an answer into the hold
    assert b.on_hold is not None
    now[0] += 20
    b.quiet_from, b.media_at = now[0] - 20, 0.0
    assert b.tick() is None                               # no 'Hello? You still there?' and no hang-up on hold


def test_robot_367_a_split_hold_line_gets_one_yes_of_course(ctx):
    from leadbot.voice import agent
    now = [10.0]
    b = _bridge(ctx, now)
    assert b.hold_turn("Hold on.") == (agent.HOLD_OK, False)
    now[0] += 1.0
    assert b.hold_turn("Please.") == ("", False)          # before: 'Thanks.' into the hold
    now[0] += 1.5
    assert b.hold_turn("I'll see if they're free.") == ("", False)   # before: 'Yes, of course.' again
    assert [t["text"] for t in b.session.transcript if t["who"] == "ai"].count(agent.HOLD_OK) == 1


@pytest.mark.parametrize("said", ["Sorry, who's calling?", "She's not in today, sorry.", "Hello, Jo speaking.",
                                  "Are you a real person?", "Okay, bye."])
def test_the_hold_tail_never_swallows_news_a_question_or_a_new_person(ctx, said):
    now = [10.0]
    b = _bridge(ctx, now)
    b.hold_turn("Hold on.")
    now[0] += 1.0
    assert b.hold_turn(said) != ("", False)


def test_a_put_through_in_the_hold_tail_marks_the_transfer(ctx):
    now = [10.0]
    b = _bridge(ctx, now)
    b.hold_turn("Hold on.")
    now[0] += 1.0
    assert b.hold_turn("I'll put you through.") == ("", False) and b.hold_transfer   # one 'Yes, of course.'
    now[0] += 15
    said, _ = b.hold_turn("Hello?")                       # whoever picked up after the transfer
    assert said == script.opening(b.session.briefed())


def test_after_the_tail_window_the_same_person_back_is_answered(ctx):
    now = [10.0]
    b = _bridge(ctx, now)
    b.hold_turn("Hold on.")
    now[0] += 12
    assert b.hold_turn("Sorry about that.") is None and b.on_hold is None


def test_robot_367_back_from_hold_misheard_is_still_the_front_desk_no_pitch(ctx):
    seen = []
    now = [10.0]
    b = _bridge_llm(ctx, now, ["No worries. Um, we're a London repairs firm, and every job gets before-and-after "
                               "photos and an itemised invoice. Could you pass on that Sarah from ConstFix called "
                               "about your contractor list?"], seen)
    b.session.opening()
    b.hold_turn("Hold on, please, I'll see if they're free.")
    now[0] += 20
    assert b.hold_turn("Sorry. The premises officer is up today.") is None   # 'out' heard as 'up'
    reply, _ = b.heard("Sorry. The premises officer is up today.")
    assert "photos" not in reply and "pass on that Sarah from ConstFix" in reply   # before: a 17 s pitch
    assert "back to the phone after putting you on hold" in seen[-1]


def test_robot_367_after_ill_pass_that_on_no_selling(ctx):
    s = _session(ctx, ["Lovely, and it's worth mentioning we're CHAS and SafeContractor accredited. Thanks so much "
                       "for passing it on! [END]"])
    s.opening()
    reply, _ = s.hear("Okay. I'll pass that on. Okay")
    assert "CHAS" not in reply and "accredited" not in reply and "take you off our list" in reply


@pytest.mark.parametrize("words,sell", [("Lovely, and it's worth mentioning we're CHAS accredited.", True),
                                        ("Every job gets before-and-after photos.", True),
                                        ("Could you pass on that Sarah from ConstFix called about your contractor "
                                         "list?", False), ("What's the best email for our details?", False)])
def test_selling_to_the_desk(words, sell):
    assert gatekeeper.selling(words) is sell
