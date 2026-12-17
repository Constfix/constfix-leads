"""BRAIN5 17 Dec - Ray's live test call 14 (16:14-16:16 UTC, release 2003): 'sooo many errors'. Five checks in five
phrasings, 'who do you usually go to?' asked twice, 'Sure.' before an answer to 'why should I add you?' (which got a
question back), an 'Mm, okay.' clip in front of 'Sorry, I didn't quite catch that', 'Say that again.' answered with a
new check, and 'I'm outta here' answered with a dangling 'Sounds like this isn't a great moment ...'. The model's words
below are call 14's own. Fake data only: no network."""
import pytest

from leadbot.voice import agent, calls, consent, script
from leadbot.voice.session import CallSession

# call 14's model replies, in order (each caller turn that reached the model on the call)
CALL14 = {
    "Yeah, sure.": "Brilliant, thanks. Um, we're a London repairs and maintenance firm. Who usually looks after "
                   "repairs on your side at the moment?",
    "You run, you know, on many different companies, you know? Blah, blah.":
        "Sorry, I didn't quite catch that, what was it you said about the companies?",
    "YooRang, YooRang.": "Got it, thanks. So, um, would you be open to adding us to your contractor list?",
    "Last should I add?": "Sorry, I'm not quite sure I've got that right. Are you asking whether you should add us to "
                          "your list?",
    "Why should I add you to the list, you know?":
        "Sure. Fair question. It's handy to have a backup contractor on the list for when your usual lot can't get "
        "out. Who do you usually go to for that at the moment?",
    "You're wrong.": "Sorry, what was that?",
    "We got it all wrong.": "I see. Right, thanks. Um, is that about how things work on your side with contractors?",
    "Say that again.": "Is it about how contractors are set up on your side, or something else?",
    "Blah, blah, blah, blah.": "Are you saying you've got a set contractor already, or that you're not sure how the "
                               "list works?",
    "Damn. No phone, piano... I'm outta here. All the water...":
        "Sounds like this isn't a great moment, and I don't want to hold you up.",
    "I'm paid for.": "Sorry, I think I've lost the thread a bit there. Did you say you're already paid up with "
                     "someone, or something else?",
}
MOVE_ON = "Got it, thanks. What's the best email to send our details to?"
SAID_MOVE_ON = "Okay, thanks. What's the best email to send our details to?"   # SARAH-ACKS 7/: never 'Got it' (Ray #23)


def _session(ctx, seen):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460995', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tok14', 'sip', 1, 'dialing', datetime('now'))", (cid,))

    def llm(system, user):
        seen.append(user)
        if "\nNote: " in user[user.rfind("Write the assistant"):]:
            return MOVE_ON                                # the re-ask: told to move on
        last = user.split("\nCaller: ")[-1].split("\n")[0]
        return CALL14[last]
    return CallSession(ctx, call_id, llm=llm)


def _replay(ctx):
    seen = []
    s = _session(ctx, seen)
    s.opening()
    out = []
    for said in CALL14:
        if s.done:
            break
        out.append((said, *s.hear(said)))
    return s, out, seen


def _ai(s):
    return [t for t in s.transcript if t["who"] == "ai"]


def test_call14_at_most_two_checks(ctx):
    s, out, _ = _replay(ctx)
    checks = [t["text"] for t in _ai(s) if script.is_check(t["text"])]
    assert len(checks) <= script.CHECKS_PER_CALL, checks


def test_call14_never_asks_the_same_question_twice(ctx):
    s, out, _ = _replay(ctx)
    qs = [q for t in _ai(s) if not str(t.get("note") or "").startswith(("they asked her", "close"))
          for q in (x for x in t["text"].replace("?", "?|").split("|") if x.strip().endswith("?"))
          if not script.is_check(q) and "two minutes" not in q]
    for i, a in enumerate(qs):
        assert not any(script.same_question(a, b) for b in qs[i + 1:]), qs


def test_why_should_i_add_you_gets_no_sure_and_no_question_back(ctx):
    s, out, _ = _replay(ctx)
    reply = dict((said, r) for said, r, _ in out)["Why should I add you to the list, you know?"]
    assert not reply.startswith("Sure") and "Who do you usually go to" not in reply
    assert reply.startswith("Fair question. It's handy to have a backup contractor on the list")


def test_call14_checks_run_out_then_the_one_ask_then_the_close(ctx):
    s, out, _ = _replay(ctx)
    replies = dict((said, r) for said, r, _ in out)
    assert replies["You're wrong."] == SAID_MOVE_ON       # no third check: the one ask (an email)
    close = replies["We got it all wrong."]               # nothing left to ask: the close, never a dangling line
    # SARAH-STYLE 17 Dec: one reaction a turn - the model's 'I see. Right, thanks.' was two; 'Right, thanks.' goes and
    # the thanks is said once, in Ray's own close ('... Thanks, bye.'), never twice and never a reaction added
    assert close == "I see. " + script.close(ctx.limits, thanked=False)
    assert close.lower().count("thank") == 1
    assert not any(script.blames_line(t["text"]) for t in _ai(s))


def test_im_outta_here_gets_the_close_at_once(ctx):
    seen = []
    s = _session(ctx, seen)
    s.opening()
    s.hear("Yeah, sure.")
    reply, end = s.hear("Damn. No phone, piano... I'm outta here. All the water...")
    assert end and s.done and reply == script.close_and_bye(ctx.limits)   # never 'this isn't a great moment ...'


def test_say_that_again_repeats_her_last_question_in_code(ctx):
    seen = []
    s = _session(ctx, seen)
    s.opening()
    s.hear("Yeah, sure.")
    reply, _ = s.hear("Say that again.")
    assert reply == "Who usually looks after repairs on your side at the moment?"
    assert s.transcript[-1]["note"] == "they asked her to say it again: her last question"


def test_a_wind_down_is_followed_by_the_close_in_the_same_turn(ctx):
    seen = []
    s = _session(ctx, seen)
    s.llm = lambda system, user: "Sounds like this isn't a great moment, and I don't want to hold you up."
    s.opening()
    reply, end = s.hear("Sorry, I'm really busy with the water leak here.")
    assert reply.startswith("Sounds like this isn't a great moment") and script.close(ctx.limits) in reply and not end
    assert s.transcript[-1]["note"].startswith("close")


def test_two_unclear_turns_running_after_a_check_wrap_up_in_code(ctx):
    seen = []
    s = _session(ctx, seen)
    s.llm = lambda system, user: "Sorry, I didn't catch that, say again?"
    s.opening()
    s.hear("Yeah, sure.")                                 # the stand-in's check (1 of 2)
    s.llm = lambda system, user: pytest.fail("no model: two unclear turns running")
    s.transcript.append({"who": "ai", "text": "Would you be open to adding us to your list?"})
    s.transcript.append({"who": "them", "text": "Piano, piano."})
    reply, end = s.hear("Blah, blah, blah.")
    assert end and reply == f"{script.LET_GO} {script.close_and_bye(ctx.limits)}"
    assert s.transcript[-1]["note"] == "close: two unclear turns running"


@pytest.mark.parametrize("said", ["I'm outta here.", "Sorry, I've got to go.", "Gotta go.", "Let's leave it there.",
                                  "I have to go now."])
def test_more_goodbyes(said):
    assert script.says_goodbye(said)


@pytest.mark.parametrize("said", ["I have to go through procurement for that.", "We need to go back to the board.",
                                  "I'm off to a meeting at three, but go on."])
def test_not_goodbyes(said):
    assert not script.says_goodbye(said)


def test_sure_only_before_an_answer_to_a_request():
    assert script.unasked_sure("Sure. Fair question.", "Why should I add you to the list?") == "Fair question."
    assert script.unasked_sure("Sure, I'll pass that on.", "Could you send it to the office?") == \
        "Sure, I'll pass that on."


@pytest.mark.parametrize("check", ["Sorry, I'm not quite sure I've got that right.",
                                   "Are you asking whether you should add us to your list?",
                                   "Is it about how contractors are set up on your side, or something else?",
                                   "Sorry, I think I've lost the thread a bit there."])
def test_every_phrasing_of_a_check_counts(check):
    assert script.is_check(check)


def test_no_ack_clip_before_a_check(ctx):
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clk = Clock()
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460994', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokA', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokA", amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.clips = {p: b"\0\0" for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}
    b.turns_since_ack = b.turns_since_filler = 99
    b.session.opening()
    for said in ("You run, you know, on many different companies, you know? Blah, blah.", "Say that again."):
        clk.t += 1.0
        b.vad_started(wait=False)
        clk.t += 2.0
        b.vad_stopped()
        b.turn_heard(said)
        clk.t += 1.5
        assert b.gap_filler("ack") is None, said          # her answer will be a check: no 'Mm, okay.' first
        b.turns_since_ack = b.turns_since_filler = 99
