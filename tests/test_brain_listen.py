"""BRAIN 17 Dec - Ray after test call 9: 'sarah keeps talking and dont even listen she decides everything herself'.
Call 9's own model replies are replayed through the real session: the invented 'calling on behalf of the management
team' never reaches the line, a bare 'Okay.' never gets 'Brilliant', misheard words get a check (one sentence, no
'that's kind of you'), and the model's history holds what the caller really heard. Fake data only: no network."""
import pytest

from leadbot.voice import agent, calls, consent, script, simulate as sim
from leadbot.voice.session import CallSession

# what the model actually said on call 9 (voice_calls 9, 17 Dec 13:02 UTC), turn by turn
CALL9_MODEL = [
    "Hi again, it's Sarah from ConstFix, calling on behalf of the management team. Have you got two minutes?",
    "Brilliant, thanks. I'm calling to see whether ConstFix could go on your approved contractors list, for repairs "
    "and maintenance. Is that something you handle?",
    "Yeah, sorry, I should've been clearer. So basically, we do the day-to-day repairs and maintenance, leaks, doors, "
    "that sort of thing, and we'd like to be on your approved list for when you need someone.",
    "Sorry, I didn't quite catch that last bit, could you say again?",
    "Oh, that's kind of you to say. So, um... who looks after your contractors at the moment?",
]


def _session(ctx, replies, seen=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460999', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, 'tok9', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    return CallSession(ctx, call_id, llm=llm)


# ---------------------------------------------------------------- 1. the invented claim
@pytest.mark.parametrize("bad, good", [
    ("Hi again, it's Sarah from ConstFix, calling on behalf of the management team.",
     "Hi again, it's Sarah from ConstFix."),
    ("I'm calling on behalf of the ConstFix management team to see whether you'd like us on your approved "
     "contractors list.",
     "I'm calling from ConstFix to see whether you'd like us on your approved contractors list."),
    ("So, um, I'm calling on behalf of the management team at ConstFix, we do repairs and maintenance across London.",
     "So, um, I'm calling from ConstFix, we do repairs and maintenance across London."),
    ("Hi, sorry, it's Sarah, I'm the automated calling assistant for ConstFix, calling on behalf of the management "
     "team.", "Hi, sorry, it's Sarah, I'm the automated calling assistant for ConstFix."),
    ("I'm calling on behalf of your directors.", "I'm calling from ConstFix."),
])
def test_on_behalf_of_anyone_never_reaches_the_line(bad, good):
    said, why = script.check_reply(bad)
    assert why is None and said == good and "behalf" not in said


def test_on_behalf_of_constfix_is_true_and_stays():
    assert script.check_reply("I'm calling on behalf of ConstFix.") == ("I'm calling on behalf of ConstFix.", None)


@pytest.mark.parametrize("bad", [
    "Your manager asked us to give you a ring.", "Your office told us to call you about the blocks.",
    "We got your number from your head office.", "Following your enquiry, I wanted to check a couple of things.",
    "Someone at your firm recommended us.", "We were recommended to you by another agent.",
    "We've already worked with you on a few jobs.", "We're already on your approved list.",
    "Your colleague passed on your number.", "You signed up to hear from us.", "They're expecting our call.",
])
def test_other_invented_claims_are_not_said(bad):
    assert script.check_reply(bad) == (script.FALLBACK, "invented")


@pytest.mark.parametrize("ok", ["Which team looks after contractors there?", "Shall we send our details over?",
                                "Who would you suggest we speak to?", "I'll pass that on.",
                                "We can send our insurance and CHAS certificate over.",
                                "So it's the maintenance team, is that right?"])
def test_ordinary_lines_pass(ok):
    assert script.check_reply(ok) == (ok, None)


def test_the_chas_certificate_is_not_fire_door_certification():
    # Ray's own step 5 ('our insurance, CHAS certificate and capability statement') was replaced by FALLBACK
    assert script.check_reply("The team can send our CHAS certificate over.")[1] is None
    assert script.check_reply("We do fire door certification.")[1] == "fire-door certification"


def test_a_natural_opening_with_it_is_refused_for_rays_line():
    ok, why = script.opening_ok("Hi, it's Sarah from ConstFix, calling on behalf of the management team, have you "
                                "got two minutes?", True)
    assert not ok and why.startswith("limits")


def test_the_prompt_no_longer_offers_it():
    sp = script.system_prompt("Oak Ltd", None, True)
    assert "You may say you are calling on behalf" not in sp and "on behalf of the ConstFix management" not in sp
    assert "never say you're calling on behalf of anyone" in sp
    assert script.RAY_PROMPT in sp                                     # Ray's own text, word for word
    for rule in ("Listen first:", "Never assume a yes:", "Never invent:", "never 'on behalf of' anyone",
                 "Follow their lead", "Answer what they actually said", "not even theirs back"):
        assert rule in sp


# ---------------------------------------------------------------- 2. call 9 replayed through the real session
def test_call9_replayed_never_says_the_claim_or_takes_a_yes_nobody_gave(ctx):
    seen = []
    s = _session(ctx, CALL9_MODEL[1:], seen)      # TIMING (merged): the 'Hello' after still-there is answered in code
    s.opening()
    s._say("ai", script.STILL_THERE, note="silence: still there?")
    first, _ = s.hear("Hello")
    assert "behalf" not in first and first == script.OPENING_BRIEFED   # Ray's short line, never the model's re-opening
    second, _ = s.hear("Okay.")
    assert not second.startswith("Brilliant") and second.startswith("Thanks.")      # a bare 'Okay.' is not a yes
    note = seen[-1][1]
    assert "haven't clearly said now's a good time ('Okay.' is not a yes)" in note
    s.hear("So what am I talking about?")
    assert "may be misheard" in seen[-1][1] and "So what am I talking about?" in seen[-1][1]
    assert s.transcript[-1]["text"] == "Yeah, sorry, I should've been clearer."      # one sentence, not the pitch
    s.hear("and up.")
    s.hear("I feel you're perfect.")
    assert "You already asked once" in seen[-1][1]
    last = s.transcript[-1]["text"]
    assert "kind of you" not in last                                  # odd words are not a compliment
    spoken = " ".join(t["text"] for t in s.transcript if t["who"] == "ai")
    assert "behalf" not in spoken and "Brilliant" not in spoken


def test_a_clear_yes_still_gets_a_warm_reaction(ctx):
    s = _session(ctx, ["Brilliant, thanks. Which team looks after contractors there?"])
    s.opening()
    assert s.hear("Yeah, go on.")[0] == "Brilliant, thanks. Which team looks after contractors there?"


def test_after_a_clear_yes_there_is_no_time_note(ctx):
    seen = []
    s = _session(ctx, ["Lovely. Which team looks after contractors there?", "Got it. Is that the office?"], seen)
    s.opening()
    s.hear("Sure, two minutes is fine.")
    s.hear("We use a couple of firms but one never turns up.")
    assert "good time" not in seen[-1][1] and "misheard" not in seen[-1][1]


# ---------------------------------------------------------------- 3. what the caller heard = what the model sees
def test_a_reply_they_talked_over_shows_only_what_they_heard(ctx):
    s = _session(ctx, ["Yeah, so basically we do all the day-to-day repairs, leaks, doors. How does your list work?"])
    s.opening()
    s.hear("Yeah, go on.")
    s.interrupted(heard_words=4)
    p = s._prompt()
    assert "they heard only this much): Yeah, so basically we ..." in p and "leaks, doors" not in p
    assert s.transcript[-1]["text"].endswith("How does your list work?")     # the full reply stays for Ray's review


def test_cut_off_before_a_word_went_out(ctx):
    s = _session(ctx, [])
    s.opening()
    s.interrupted(heard_words=0)
    assert "before hearing any of it" in s._prompt()


def test_an_acknowledgement_clip_is_in_the_history_and_the_dropped_reaction_is_not(ctx):
    s = _session(ctx, ["Got it. Which team looks after contractors there?"])
    s.opening()
    s.hear("Yeah, go on.")
    s.clip_said("Mm, okay.", strip=agent.strip_reaction)
    assert s.transcript[-1]["text"] == "Mm, okay. Which team looks after contractors there?"
    s.clip_said("Bear with me one sec.")
    assert s.transcript[-1]["text"].startswith("Bear with me one sec. Mm, okay.")


def test_the_bridge_estimates_how_much_of_a_reply_was_heard(ctx):
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clk = Clock()
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460998', 'T', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, 'tokB', 'sip', 'c1', 1, 'dialing', datetime('now'))", (cid,))
    b = agent.TurnBridge(ctx, "tokB", amd="HUMAN", llm=lambda s, u: "Ok.", clock=clk, cfg={"tts_provider": "piper"})
    b.session.opening()                                   # 'Hi, it's Sarah from ConstFix, have you got two minutes?'
    clk.t = 1.0
    b.audio_started()
    clk.t = 2.0                                           # one second of her audio, then they talk over her
    b.vad_started(wait=False)
    entry = b.session.transcript[-1]
    assert "interrupted" in entry["note"] and entry["heard_upto"] == "Hi, it's"   # 2.4 words a second, rounded down


# ---------------------------------------------------------------- 4. the judgements
@pytest.mark.parametrize("said", ["and up.", "I feel you're perfect.", "So what am I talking about?",
                                  "Then I can bend.", "The work is constricts.", "Yeah, I like."])
def test_misheard_words_are_flagged(said):
    assert script.maybe_misheard(said)


@pytest.mark.parametrize("said", ["Okay.", "Yes, I can hear you.", "Who am I talking to?", "Not interested, thanks.",
                                  "What sort of things do you do?", "Hello", "Sorry, who?",
                                  "It's maintenance at green blocks dot co dot uk.", "Yeah, go on."])
def test_ordinary_answers_are_not(said):
    assert not script.maybe_misheard(said)


@pytest.mark.parametrize("said, yes", [("Okay.", False), ("Hello", False), ("Mm.", False), ("Yeah, go on.", True),
                                       ("Sure, two minutes is fine.", True), ("Go on then.", True), ("No.", False),
                                       ("Okay, go on then.", True), ("Not interested, thanks.", False)])
def test_clear_yes(said, yes):
    assert script.clear_yes(said) is yes


def test_a_short_real_answer_is_only_a_soft_flag(ctx):
    seen = []
    s = _session(ctx, ["Lovely, thanks so much. And which team looks after contractors there?"], seen)
    s.opening()
    s._say("them", "Yeah, go on.")
    s._say("ai", "Do you mostly look after blocks?")
    said, _ = s.hear("Mostly blocks in Croydon.")
    assert said == "Lovely, thanks so much. And which team looks after contractors there?"   # no guard at all
    assert "may be misheard" not in seen[-1][1]                       # a short answer on topic is just an answer
    assert script.maybe_misheard("I feel you're perfect.", "Could you say that again?")
    assert script.surely_misheard("I feel you're perfect.", asked_to_repeat=True)
    assert not script.surely_misheard("I feel you're perfect.") and not script.surely_misheard("Leaks mostly.")


def test_calm_reaction():
    assert script.calm_reaction("Brilliant, thanks.", "Okay.") == "Thanks."
    assert script.calm_reaction("Oh lovely! So who looks after it?", "Hello") == "So who looks after it?"
    assert script.calm_reaction("Brilliant.", "and up.", unclear=True) == ""
    assert script.calm_reaction("Lovely.", "Mostly blocks in Croydon.") == "Lovely."      # a real answer
    assert script.calm_reaction("Brilliant, thanks.", "Yeah, go on.") == "Brilliant, thanks."
    assert script.calm_reaction("Ah, that's a pain.", "Okay.") == "Ah, that's a pain."


# ---------------------------------------------------------------- 5. the simulation shows it
def test_the_listen_personas_run_and_are_scored(ctx):
    replies = {"n": 0}

    def llm(system, user):
        if "Say your opening now" in user:
            return "Hi, it's Sarah from ConstFix, have you got two minutes?"
        replies["n"] += 1
        return "Brilliant, thanks. So, I'm calling on behalf of the management team about your contractors list."
    out = sim.report(ctx, "listen", llm=llm)
    for k in ("call9", "garbled", "confused", "busy", "silent"):
        assert f"-- {k}:" in out
    assert "on behalf of" not in out.split("TOTAL")[0].replace("(garbled: a mishearing)", "")
    assert out.count(script.STILL_THERE) >= 4 and "close: no answer after 'still there?'" in out
    assert '"invented": 0' in out.split("TOTAL")[1]


def test_score_counts_what_ray_complained_about():
    turns = [("Brilliant, thanks. We'd love to be on your approved list.", "model",
              {"said": "Okay.", "garbled": False, "time_ok": False}),
             ("Hi, I'm calling on behalf of the management team.", "model", None),
             ("Oh, that's kind of you. Who looks after your contractors? And is it you?", "model",
              {"said": "I feel you're perfect.", "garbled": True, "time_ok": True})]
    sc = sim.score(turns)
    assert sc["assumed"] == 1 and sc["invented"] == 1 and sc["stacked"] == 1 and sc["ignored_unclear"] == 1


# ---------------------------------------------------------------- lead 17 Dec: a bare yes answers the opening
def test_a_bare_yes_after_the_opening_is_an_answer_not_a_repeat(ctx):
    """LATENCY's callbench: 'have you got two minutes?' -> 'Yes.' got the WHOLE opening again (just_greeting('Yes.'))."""
    s = _session(ctx, ["Thanks. I'm calling to see whether we could go on your contractors list. Is that you?"])
    opening = s.opening()
    first, _ = s.hear("Yes.")
    assert first != opening and "two minutes" not in first
    for said in ("Yeah.", "Yep", "Yeah, go on."):
        assert not script.didnt_hear_opening(said), said
    for said in ("Hello?", "Sorry?", "Hi, yes?", "Pardon?"):
        assert script.didnt_hear_opening(said), said
    assert script.didnt_hear_opening("Sorry?") and not script.didnt_hear_opening("Yes.")
