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
    assert "front desk" in seen[-1][1] and "best email" in seen[-1][1]   # the model was told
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
