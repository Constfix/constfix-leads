"""BRAIN6 17 Dec - Ray's live test call 15 (17:02 UTC, release 2055): the full opening three times, 'Thanks, Sarah...'
(he said 'Hello, Sarah'), 'Is now alright?' after 'yeah, sure', 'Fair question, and to be honest.' (an answer cut to a
fragment to keep a question), 'Mm, okay.' before answering a question, the list ask again after 'why?', and 'I think
I'm going round in circles' to a confused caller. The model's words below are call 15's own. Fake data only."""
import pytest

from leadbot.voice import agent, calls, consent, script
from leadbot.voice.session import CallSession

CALL15 = {
    "Hello, Sarah. Uh, yeah, sure.":
        "Right. Thanks, Sarah... I'll keep it quick. It's just about ConstFix, our repairs and maintenance work, and "
        "whether you'd want us on your contractors list. Is now alright?",
    "It's all right, but why should I want you on my contractors list?":
        "Fair question. We're insured with Zurich and CHAS accredited, and every job comes with before-and-after "
        "photos and an itemised invoice. So would you be open to adding us to your list?",
    "But why? What's the benefit? What, what does ConstFix do that others don't?":
        "Mm, okay. Fair question, and to be honest, we've done over thirty thousand jobs and we cover London round the "
        "clock, Christmas included, with no extra charge. Would you be open to adding us to your list?",
    "Um, you know, you don't know. I don't know what it is. I don't know. What? Tell you I don't know what.":
        "Sorry, I think I'm going round in circles. Let me be clearer: we're a London repairs and maintenance firm. "
        "Does that sound like something you deal with?",
}


def _session(ctx, seen):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460990', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tok15', 'sip', 1, 'dialing', datetime('now'))", (cid,))

    def llm(system, user):
        seen.append(user)
        last = user.split("\nCaller: ")[-1].split("\n")[0]
        return CALL15[last]
    return CallSession(ctx, call_id, llm=llm)


def _replay(ctx):
    seen = []
    s = _session(ctx, seen)
    s.opening()
    out = {said: s.hear(said)[0] for said in CALL15}
    return s, out, seen


def test_the_opening_is_said_again_at_most_once_and_short(ctx):
    seen = []
    s = _session(ctx, seen)
    first = s.opening()
    s.interrupted(heard_words=2)
    assert s.hear("Hello?") == (script.REOPEN_SHORT, False)               # short, never the full line again
    again = s.reopen_opening()                                            # the cut-opening path: never a third time
    assert again == "" and [t["text"] for t in s.transcript if t["who"] == "ai"].count(first) == 1


def test_greeting_plus_answer_is_the_answer(ctx):
    s, out, _ = _replay(ctx)
    assert not any(str(t.get("note") or "").startswith("opening said again") for t in s.transcript)


def test_never_calls_ray_sarah_and_never_asks_for_time_again(ctx):
    s, out, _ = _replay(ctx)
    first = out["Hello, Sarah. Uh, yeah, sure."]
    assert "Sarah" not in first and "Is now alright?" not in first
    assert first.startswith("Right. Thanks... I'll keep it quick.")


def test_why_gets_a_whole_answer_and_no_mm_okay(ctx, monkeypatch):
    # SARAH-PITCH (Ray's test call #20: 'why should we choose them?' got stats): on Ray's own test phone the pitch
    # coach (voice.pitch_coach 'test') gives one reason tied to them + one proof + the ask instead of this playbook;
    # with the coach off, the BRAIN5/6 playbook is unchanged
    from leadbot.voice import session as session_mod
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda c, k, d: False if k == "pitch_coach" else real(c, k, d))
    s, out, seen = _replay(ctx)
    ans = out["But why? What's the benefit? What, what does ConstFix do that others don't?"]
    assert not ans.startswith("Mm") and "and to be honest." not in ans
    assert "thirty thousand jobs" in ans and "Christmas included" in ans     # the whole answer sentence
    assert "adding us to your list" not in ans                                  # not the list ask again
    assert any("What's hardest to get covered" in u for u in seen)              # the why-us playbook


def test_on_rays_test_phone_why_gets_the_pitch_coach_not_the_playbook(ctx):
    s, out, seen = _replay(ctx)
    assert any("They want the pitch" in u for u in seen) and not any("What's hardest to get covered" in u for u in seen)


def test_a_confused_caller_gets_what_we_do_without_self_talk(ctx, monkeypatch):
    # SARAH-PITCH 9/: on Ray's test phone the pitch coach's leading pitch (who we are + the list + a hook) carries
    # 'what we do' on a confused turn, so this BRAIN6 note is checked with the coach off
    from leadbot.voice import session as session_mod
    real = session_mod._vlimit
    monkeypatch.setattr(session_mod, "_vlimit", lambda c, k, d: False if k == "pitch_coach" else real(c, k, d))
    s, out, seen = _replay(ctx)
    ans = out["Um, you know, you don't know. I don't know what it is. I don't know. What? Tell you I don't know what."]
    assert "circles" not in ans and "Let me be clearer" not in ans
    assert ans.startswith("We're a London repairs and maintenance firm.")
    assert any("We fix things in blocks of flats" in u for u in seen)


def test_on_rays_test_phone_a_confused_caller_gets_the_leading_pitch(ctx):
    s, out, seen = _replay(ctx)
    ans = out["Um, you know, you don't know. I don't know what it is. I don't know. What? Tell you I don't know what."]
    assert "circles" not in ans and ans.startswith("We're a London repairs and maintenance firm.")
    assert any("who we are (a London repairs and maintenance firm" in u for u in seen)


def test_no_ack_clip_before_answering_a_question(ctx):
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clk = Clock()
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460989', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokQ', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokQ", amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.media_started()
    b.clips = {p: b"\0\0" for p in (*agent.ACK_PHRASES, agent.HOLD_PHRASE)}
    b.turns_since_ack = b.turns_since_filler = 99
    b.session.opening()
    clk.t = 1.0
    b.vad_started(wait=False)
    clk.t = 3.0
    b.vad_stopped()
    b.turn_heard("But why? What's the benefit?")
    clk.t = 4.5
    assert b.gap_filler("ack") is None


def test_the_reopen_ticker_reopens_once_per_call(ctx):
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clk = Clock()
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460988', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokR', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokR", amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.reopens = 1
    b.reopen = {"at": 1.0, "segs": 0}
    clk.t = 10.0
    assert b.reopen_due() is None and b.reopen is None


@pytest.mark.parametrize("text, want", [("Thanks, Sarah.", "Thanks."), ("Right. Thanks, Sarah... I'll keep it quick.",
                                                                       "Right. Thanks... I'll keep it quick."),
                                        ("Hi, it's Sarah from ConstFix.", "Hi, it's Sarah from ConstFix."),
                                        ("Thanks, ConstFix.", "Thanks.")])
def test_her_own_name_is_never_the_callers(text, want):
    assert script.check_reply(text)[0] == want


def test_a_cut_never_leaves_a_fragment():
    long = ("Fair question, and to be honest, we've done over thirty thousand jobs and we cover London round the clock, "
            "including Christmas.")
    cut = script.shorten(long, 20)
    assert not cut.rstrip(".").endswith(("to be honest", "and", "so")) and len(cut.split()) <= 20
    assert script.shorten("Fair question, and to be honest, it's what we do, all day long, for lots of managing "
                          "agents across London.", 8).startswith("Fair question, and to be honest, it's what")


@pytest.mark.parametrize("said, yes", [("Hello, Sarah. Uh, yeah, sure.", True), ("Hello?", False),
                                       ("Hello, yeah, go on.", True), ("Hello, Sarah.", False)])
def test_a_greeting_then_yes_is_a_yes(said, yes):
    assert script.clear_yes(said) is yes
