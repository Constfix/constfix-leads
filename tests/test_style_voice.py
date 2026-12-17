"""STYLE 17 Dec - closer to Ray's benchmark 'Erica' (a short reaction first, an 'um' right after it on about half the
turns, plain friendly British office words, questions that rise, short turns). Code on Sarah's MODEL sentences only
(leadbot/voice/style.py, per sentence as it streams); Ray's fixed lines, the opening, the AI line and the close never
change. Measured on the live simulation of release 1756 (diag st-b1): 22.9 words a turn, 0.20 'um' a turn, 0 tags.
Fake data only: no network, no phone."""
import json

import pytest

from leadbot.voice import calls, consent, naturalness, script, style
from leadbot.voice import simulate as sim
from leadbot.voice.session import CallSession

pytestmark = pytest.mark.style_on
ALLOW = naturalness.EMOTION_TAGS


_N = iter(range(10 ** 6))


def _session(ctx, replies, seen=None, briefed=1):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management Ltd', 'ok', 1, 'test', ?, 'x', "
                        "datetime('now'))", (f"+44207946{next(_N):04d}", briefed))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tok-style-{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    return CallSession(ctx, call_id, llm=llm)


def _turn(pieces, transcript=(), said="Yes, go on.", unclear=False, cfg=None, allow=ALLOW):
    t = style.TurnStyle(cfg or {}, list(transcript), said, unclear, allow)
    return [t.sentence(p) for p in pieces]


# ---------------------------------------------------------------- 1. words: contractions, plain words, questions rise
@pytest.mark.parametrize("raw, want", [
    ("We are happy to help with that.", "We're happy to help with that."),
    ("I do not think so.", "I don't think so."),
    ("They are not adding anyone at the moment.", "They're not adding anyone at the moment."),
    ("The manager is not in today.", "The manager isn't in today."),
    ("We have got our own van.", "We've got our own van."),
    ("I should have been clearer.", "I should've been clearer."),
    ("There is a form we can fill in.", "There's a form we can fill in."),
    ("We will send that over.", "We'll send that over."),
    # never at a clause end, never where English can't ('how it is', 'who you are', 'What is it?')
    ("Yes, we are.", "Yes, we are."), ("That's just how it is with them.", "That's just how it is with them."),
    ("It depends on who you are with.", "It depends on who you are with."), ("What is it you need?", "What is it you need?"),
])
def test_contractions_are_forced_only_where_english_allows(raw, want):
    assert style.contract(raw) == want


@pytest.mark.parametrize("raw, want", [
    ("We do repairs and maintenance solutions across London.", "We do repairs and maintenance across London."),
    ("I'd be happy to pass that on.", "I can pass that on."),
    ("We'd love to be on your approved list.", "We'd like to be on your approved list."),
    ("Fair enough, I hear you.", "Fair enough."), ("Oh, absolutely.", "Oh, of course."),
    ("We can absolutely do that.", "We can do that."), ("Brilliant, thanks for confirming.", "Brilliant, thanks."),
])
def test_sales_polish_becomes_plain_words(raw, want):
    assert style.plain(raw) == want
    assert not style.SALESY.search(style.plain(raw))


@pytest.mark.parametrize("raw, want", [
    ("Could you spell that for me.", "Could you spell that for me?"),
    ("How does that work on your side.", "How does that work on your side?"),
    ("How it works is pretty simple.", "How it works is pretty simple."),          # not a question
    ("We do leaks and doors.", "We do leaks and doors."),
])
def test_a_question_always_ends_with_a_question_mark_so_the_voice_lifts(raw, want):
    assert style.ask_rises(raw) == want


@pytest.mark.parametrize("line", ["Good to speak to you again.", "We've only got a few slots left this week.",
                                  "As we discussed last time, we can help.", "Spaces are filling up fast."])
def test_fake_familiarity_and_urgency_are_never_said(ctx, line):
    assert style.fake(line)
    s = _session(ctx, [f"{line} Which team looks after contractors there?"])
    s.opening()
    said, _ = s.hear("Yes, go on.")
    assert line not in said and "again" not in said and "left" not in said and "discussed" not in said
    if script.check_reply(line)[1] is None:              # not already stopped by another rule: the question stays
        assert said.endswith("team looks after contractors there?"), said
    assert not style.fake("We're a London repairs and maintenance contractor.")


# ---------------------------------------------------------------- 2. reactions: never twice in a call, never warmer
def test_a_reaction_already_said_on_this_call_is_swapped_for_one_of_the_same_kind():
    used = {"brilliant", "fair enough"}
    assert style.fresh_reaction("Brilliant, thanks.", used)[0] == "Great, thanks."
    alt, r = style.fresh_reaction("Fair enough. Who looks after that?", used)
    assert style.kind(r) == "understand" and r != "fair enough" and alt.endswith("Who looks after that?")
    assert style.fresh_reaction("Okay, so who looks after that?", {"okay"})[0] == "Okay, so who looks after that?"
    every_good = {style._norm(x) for x in style.GOOD}
    assert style.fresh_reaction("Lovely. Who's best to send it to?", every_good)[0] == "Who's best to send it to?"


def test_a_whole_call_never_repeats_a_reaction(ctx):
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?",
                       "Brilliant. And do you use a portal for jobs?",
                       "Brilliant, thanks. What's the best email for that?"])
    s.opening()
    said = [s.hear(x)[0] for x in ("Yeah, go on.", "Yes, it's me.", "Yes, we use Fixflo.")]
    reacts = [style.canon(style.reaction(naturalness.strip_tags(x))) for x in said]
    assert len(set(reacts)) == 3 and all(style.kind(r) in ("good", "neutral") for r in reacts), said


# ---------------------------------------------------------------- 3. 'um': after the reaction, about half the turns
def test_um_goes_right_after_the_reaction():
    out = [w for w, _ in _turn(["Fair enough.", "How do new firms get added?"])]
    assert out == ["Fair enough.", "Um, how do new firms get added?"]
    assert _turn(["Fair enough, how do new firms get added?"])[0][0] == "Fair enough, um, how do new firms get added?"
    assert _turn(["Thanks for that.", "Who looks after contractors at your end?"])[1][0].startswith("Um, who")
    assert _turn(["Who looks after contractors at your end?"])[0][0] == "So, um, who looks after contractors at your end?"
    # LATENCY may hand over the first clause alone: 'Fair enough,' + 'um, how ...' (one sentence, split)
    assert [w for w, _ in _turn(["Fair enough,", "how do new firms get added?"])][1] == "um, how do new firms get added?"


@pytest.mark.parametrize("pieces, said, unclear", [
    (["Sorry, what was that?"], "and up.", True),                                   # a check of what they said
    (["Got it.", "We're insured with Zurich and CHAS accredited."], "Are you insured?", False),     # a fact
    (["Lovely.", "So that's maintenance at green blocks dot co dot uk?"], "Yes.", False),          # a read-back
    (["No problem.", "When would suit you better for a call back?"], "I'm driving, call me back.", False),   # busy
    (["Yes.", "I'm ConstFix's automated calling assistant, not a person."], "Are you real?", False),  # the AI line
    (["Okay.", "We don't do gas or boiler work, but pretty much everything else."], "Gas?", False),
    (["Oh, okay.", "We do pretty much everything except gas."], "What do you do?", False),
    (["No problem at all, take your time."], "Hold on a sec.", False),               # no new point
])
def test_never_an_um_in_a_check_a_fact_a_read_back_a_busy_call_the_ai_line_or_a_non_point(pieces, said, unclear):
    out = _turn(pieces, said=said, unclear=unclear)
    assert not any(style.has_um(w) for w, _ in out), out


def test_never_two_um_turns_running_and_about_half_over_a_call(ctx):
    replies = ["Fair enough. How do new firms get added?", "Ah, right. Who looks after that there?",
               "Oh, okay. Is there a contractor form we could fill in?", "Got it. What's the best way to send it?",
               "That makes sense. Do they ever need a backup over Christmas?", "Oh nice, okay. Shall we send our "
               "insurance over?"]
    s = _session(ctx, replies)
    s.opening()
    said = [s.hear(x)[0] for x in ("Yes, go on.", "We've got a panel.", "Procurement deals with it.", "Maybe.",
                                   "By email I suppose.", "Sometimes, yes.")]
    ums = [style.has_um(x) for x in said]
    assert not any(a and b for a, b in zip(ums, ums[1:])), said
    assert 0.4 <= sum(ums) / len(ums) <= 0.7, said
    for x in said:
        if style.has_um(x):                              # right after the reaction (Erica)
            assert style.reaction(naturalness.strip_tags(x)) and ". Um," in x, x


def test_the_models_own_um_never_makes_two_turns_running(ctx):
    s = _session(ctx, ["Fair enough. How do new firms get added?", "So, um, who looks after that there?"])
    s.opening()
    first, _ = s.hear("Yes, go on.")
    second, _ = s.hear("We've got a panel.")
    assert style.has_um(first) and not style.has_um(second) and second.endswith("who looks after that there?")


# ---------------------------------------------------------------- 4. a light tag on the reaction now and then
def test_a_light_tag_goes_on_a_reaction_now_and_then_and_never_on_a_fact():
    assert _turn(["Fair enough.", "How do new firms get added?"], transcript=[
        {"who": "ai", "text": script.OPENING_BRIEFED, "note": "team briefed (Ray): no assistant line"},
        {"who": "ai", "text": "Okay, so who looks after that?"}])[0] == \
        ("Fair enough.", "[warmly]")                     # her 2nd model turn: tag due (about 1 turn in 3)
    assert _turn(["Ah, that's a pain."], transcript=[{"who": "ai", "text": "Okay."}])[0][1] == "[sympathetic]"
    assert _turn(["Fair enough."], transcript=[{"who": "ai", "text": "Okay."}], allow=())[0][1] is None  # emotion off
    assert naturalness.with_tag("[warmly]", "That's 020 3290 8568.") == "That's 020 3290 8568."
    assert [style._tag_due(n, 0.34) for n in range(6)] == [False, True, False, False, True, False]   # 1 in 3


def test_the_tag_reaches_the_voice_but_never_the_transcript(ctx):
    s = _session(ctx, ["Okay, so which team looks after contractors?", "Fair enough. Is there a form we could use?"])
    s.opening()
    s.hear("Yes, go on.")
    said, _ = s.hear("We've got a panel.")
    assert said.startswith("[warmly] Fair enough.") and "[" not in s.transcript[-1]["text"]
    assert naturalness.voice_tags(said, True, [2], ALLOW)[1:] == (1, 0)          # spoken on v4, none dropped
    assert naturalness.voice_tags(said, False, [2], ALLOW)[0] == naturalness.strip_tags(said)   # Flash: none


# ---------------------------------------------------------------- 5. Ray's fixed lines and the rules never change
def test_fixed_lines_are_word_for_word_with_the_style_on(ctx):
    s = _session(ctx, ["Brilliant, thanks. Who looks after contractors there?"])
    assert s.opening() == script.OPENING_BRIEFED
    assert s.hear("Are you a robot?")[0] == script.AI_DISCLOSURE
    assert s.hear("Do you do boilers?")[0] == script.GAS_LINE
    assert s.hear("Is this call recorded?")[0] == script.RECORDING_NO
    said, end = s.hear("Not interested, thanks.")
    assert said == script.opt_out_close(ctx.limits) and end
    for x in (script.AI_DISCLOSURE, script.CLOSE, script.OPT_OUT_CLOSE, script.STILL_THERE):
        assert not style.has_um(x)
    assert script.wording_approved()


def test_call9_replayed_with_the_style_on_still_listens(ctx):
    from tests.test_brain_listen import CALL9_MODEL
    seen = []
    s = _session(ctx, CALL9_MODEL[1:], seen)
    s.opening()
    s._say("ai", script.STILL_THERE, note="silence: still there?")
    assert s.hear("Hello")[0] == script.OPENING_BRIEFED
    second, _ = s.hear("Okay.")
    assert not second.startswith(("Brilliant", "Great", "Perfect", "Oh, lovely")) and "Thanks." in second
    s.hear("So what am I talking about?")
    check = s.transcript[-1]["text"]
    assert not style.has_um(check) and len([x for x in check.split(". ") if x]) == 1
    s.hear("and up.")
    s.hear("I feel you're perfect.")
    spoken = " ".join(t["text"] for t in s.transcript if t["who"] == "ai")
    assert "behalf" not in spoken and "Brilliant" not in spoken and "kind of you" not in spoken


def test_one_idea_a_turn_a_second_long_statement_gives_way_to_the_question(ctx):
    s = _session(ctx, ["Brilliant, thanks. So, we're a London repairs and maintenance contractor covering most "
                       "day-to-day work. I wanted to see whether you'd be interested in getting us on your approved "
                       "contractors list. Who usually looks after repairs for you?"])
    s.opening()
    said, _ = s.hear("Yeah, go on.")
    assert "I wanted to see" not in said and said.endswith("Who usually looks after repairs for you?")
    # Ray's price answer (a short sentence then the point) is said whole
    s2 = _session(ctx, ["It depends on the job, to be honest. The team quotes properly once they know what's "
                        "needed, and every job comes with an itemised invoice."])
    s2.opening()
    assert s2.hear("How much do you charge?")[0].endswith("every job comes with an itemised invoice.")


def test_style_off_is_the_old_behaviour_word_for_word(ctx, monkeypatch):
    real = style.settings
    monkeypatch.setattr(style, "settings", lambda cfg: {**real(cfg), "style": False})
    reply = "Brilliant, thanks. Who looks after contractors there? We are happy to help!"
    s = _session(ctx, [reply])
    s.opening()
    assert s.hear("Yeah, go on.")[0] == "Brilliant, thanks. Who looks after contractors there?"


def test_the_settings_are_in_limits_and_clamped():
    from pathlib import Path

    import yaml
    v = yaml.safe_load(Path("config/limits.yaml").read_text())["voice"]
    assert v["style"] is True and v["style_um_rate"] == 0.6 and v["style_um_run"] == 1
    assert 0 < v["style_tag_rate"] < 1 and v["turn_max_words"] == 20
    c = style.settings({"style": "off", "style_um_rate": 7, "turn_max_words": 3})
    assert c["style"] is False and c["style_um_rate"] == 1.0 and c["turn_max_words"] == 12


# ---------------------------------------------------------------- 6. measured: the simulation prints the style counts
def test_the_simulation_prints_style_counts(ctx):
    def llm(system, user):
        if "Say your opening now" in user:
            return "Hi, it's Sarah from ConstFix, have you got two minutes?"
        return "Brilliant, thanks. We are a London contractor offering maintenance solutions. Who looks after that?"
    out = sim.report(ctx, "managers", llm=llm)
    assert "  style: {" in out
    tot = json.loads(out.split("\nSTYLE: ", 1)[1])
    assert tot["salesy"] == 0 and tot["uncontracted"] == 0 and tot["repeated_reactions"] == 0
    assert tot["um_turns_in_a_row_max"] <= 1 and tot["ums_per_turn"] > 0


def test_score_counts_what_makes_her_sound_salesy():
    sc = style.score(["Brilliant, thanks! We are a London contractor offering amazing solutions. Who looks after it?",
                      "Brilliant. Um, we would love to help, absolutely.", "Fair enough. Um, how does it work?"])
    assert sc["repeated_reactions"] == 1 and sc["salesy"] >= 4 and sc["exclaims"] == 1 and sc["uncontracted"] >= 1
    assert sc["um_turns_in_a_row_max"] == 2 and sc["ums_per_turn"] == round(2 / 3, 2)


# ---------------------------------------------------------------- 7. why a call's voice spoke no tag (calls 6-8)
def test_the_call_metrics_say_why_no_tag_was_spoken():
    from leadbot.voice import agent

    class NoTransforms:                                  # a TTS class that refuses text_transforms
        def __init__(self, **kw):
            if "text_transforms" in kw:
                raise TypeError("text_transforms")
    svc = agent.spoken_voice(NoTransforms, {}, tts_model="eleven_v4_turbo")
    pol = svc.leadbot_voice
    said = pol.turn("[warmly] Fair enough. Um, how does that work?", [2])
    assert "[" not in said
    m = pol.metrics()
    assert m["tags_spoken"] == 0 and m["tags_dropped"] == 1 and m["tags_off"] == "NoTransforms takes no text_transforms"
    assert "tags_off" not in agent.VoicePolicy("eleven_v4_turbo", {}).metrics()           # v4 that can: nothing to say
    assert agent.VoicePolicy("eleven_flash_v2_5", {}).metrics()["tags_off"].endswith("reads tags out (Flash)")


def test_the_twilio_relay_never_sends_a_tag_to_its_voice(ctx):
    import socket
    import threading

    from leadbot.voice import relay
    from tests.test_b4_voice_natural import Stream, _call, _frame, _read
    cid = _call(ctx, test=1)
    st = Stream(["[warmly] Oh, lovely. ", "Who handles contractors there? "])
    a, b = socket.socketpair()
    done = threading.Event()
    threading.Thread(target=lambda: (relay.converse(ctx, "tok1twilio", a.makefile("rb"), a.makefile("wb"),
                                                    llm=st, sock=a, tick_s=0.05), done.set()), daemon=True).start()
    f = b.makefile("rb")
    b.sendall(_frame({"type": "prompt", "voicePrompt": "Yes, that could be of interest.", "last": True}))
    got = []
    while True:
        m = _read(f)
        got.append(m.get("token", ""))
        if m.get("last"):
            break
    b.shutdown(socket.SHUT_WR)
    assert done.wait(5)
    assert "Oh, lovely." in "".join(got) and "[" not in "".join(got), got
    assert cid
    a.close()
    b.close()
