"""BRAIN4 17 Dec - Ray's live test call 13 (15:42-15:44 UTC, release 1929, Scribe hearing): 'a lot of issues'.
Speech-to-text heard Urang as 'You rang' and Reaktik as 'ReactiQ'; Sarah asked four times running, blamed the line
('a bit rough', 'cutting in and out', 'a really poor line') with no sign of a bad line, pressed for 'the one you use
most often', offered to ring another time over a firm's name, and the model (not code) re-introduced her after
'still there?' with 'Sure. Hi, sorry about that ...'. The model's words below are call 13's own. Fake data only."""
import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

# call 13's model replies, in order (the turns that reached the model)
CALL13 = [
    "Brilliant, thanks for bearing with me. So, um, at the moment, who do you usually use for repairs and maintenance?",
    "Right. Ah, that's fair, you've got a lot of different ones on the go. Could you just tell me the one you use most "
    "often?",
    "Sorry, that line's a bit rough. Did you say you use ReactiQ most, or was that something else?",
    "Sorry, I think the line's cutting in and out a bit. Did you say ReactiQ is the one you use most, or is it a "
    "different company?",
    "Sure. Sorry, I'm still not catching it clearly on this line. Could you say the company name once more, or I can "
    "try you another time?",
    "Sorry, it's a really poor line, so I'd rather not guess. Would it be easier if I tried you another time, or is "
    "there an email I can send our details to?",
]
MOVE_ON = "Okay, thanks. Would you be open to adding us to your contractor list?"   # SARAH-ACKS 6/: was 'Got it'
ASK_ONCE = "Sorry, I didn't catch that, say again?"


def _session(ctx, replies, seen):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460996', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tok13', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    replies = list(replies)

    def llm(system, user):
        seen.append(user)
        if "Note: You already asked once what they said: don't ask again. Say 'Okay, thanks.'" in user:
            return MOVE_ON                                # the re-ask: told to move on
        if "Note: If you didn't catch something, say only" in user:
            return ASK_ONCE
        return replies.pop(0)
    return CallSession(ctx, call_id, llm=llm)


def _replay(ctx):
    seen = []
    s = _session(ctx, CALL13, seen)
    s.opening()
    s.interrupted(heard_words=2)                          # Ray spoke over the opening
    s._say("ai", script.STILL_THERE, note="silence: still there?")
    out = [s.hear("Hello, I'm here.")]
    for said in ("Yes, I have.",
                 "We use many different, uh, containers, you know, so I don't know what to tell you. You rang, use, "
                 "uh- ReactiQ. We use so many different ones, you know?",
                 "You've rang.", "You rang, you rang. The company, you rang, you know?", "No, I is you rang.",
                 "I use you rang."):
        out.append(s.hear(said))
    return s, out, seen


def test_hello_im_here_after_still_there_gets_rays_line_in_code(ctx):
    s, out, _ = _replay(ctx)
    assert out[0] == (script.OPENING_BRIEFED, False)      # not the model's 'Sure. Hi, sorry about that ...'
    assert s.transcript[3]["note"].startswith("after 'still there?' they said hello")


def test_call13_never_blames_the_line_presses_or_names_a_firm(ctx):
    s, out, _ = _replay(ctx)
    said = [r for r, _ in out[1:]]
    for r in said:
        assert not script.blames_line(r) and "ReactiQ" not in r and "most often" not in r, r
        assert "another time" not in r and not r.startswith("Sure"), r


def test_call13_asks_once_then_moves_on(ctx):
    s, out, seen = _replay(ctx)
    said = [r for r, _ in out]
    assert said[2] == "Right. Ah, that's fair, you've got a lot of different ones on the go."   # no 'which one most'
    assert said[3] == ASK_ONCE                            # 'You've rang.': one honest 'didn't catch that'
    assert said[4] == MOVE_ON                             # asked once already: 'Okay, thanks.' and the goal
    # BRAIN5 (call 14): two checks a call at most, never the same question twice - with the list already asked and
    # both checks used, 'I use you rang.' gets 'Okay, thanks.' and the close (never a call-back offer)
    assert said[5] == ASK_ONCE
    assert said[6].startswith("Okay, thanks. You can email us at") and s._closing()
    asks = [i for i, t in enumerate(s.transcript) if t["who"] == "ai" and script.asks_to_clarify(t["text"])]
    assert all(b - a > 2 for a, b in zip(asks, asks[1:]))                      # never two asks running
    assert any("You already asked once what they said" in u for u in seen)


@pytest.mark.parametrize("line", ["Sorry, that line's a bit rough.", "Sorry, I think the line's cutting in and out.",
                                  "Sorry, it's a really poor line, so I'd rather not guess.",
                                  "Sorry, I'm still not catching it clearly on this line."])
def test_a_made_up_bad_line_is_never_said(line):
    assert script.blames_line(line)


def test_a_bad_line_may_be_mentioned_when_the_hearing_says_so(ctx):
    seen = []
    s = _session(ctx, ["Sorry, the line's a bit rough. Could you say that again?"], seen)
    s.line_poor = True
    s.opening()
    s.hear("Yes, I have.")
    assert s.transcript[-1]["text"] == "Sorry, the line's a bit rough. Could you say that again?"


def test_sure_only_answers_a_question_or_a_request():
    assert script.unasked_sure("Sure. Who looks after contractors?", "Hello, I'm here.") == "Who looks after contractors?"
    assert script.unasked_sure("Sure, I'll pass that on.", "Can you send it to the office?") == \
        "Sure, I'll pass that on."


@pytest.mark.parametrize("q", ["Could you just tell me the one you use most often?", "Which company is that?",
                               "What's the name of the firm you use?"])
def test_never_presses_for_a_firm(q):
    assert script.presses_for_firm(q)


@pytest.mark.parametrize("ok", ["Who do you usually use for repairs and maintenance?",
                                "Would you be open to adding us to your list?", "Which team looks after contractors?"])
def test_ordinary_questions_pass(ok):
    assert not script.presses_for_firm(ok) and not script.blames_line(ok) and not script.offers_call_back(ok)
