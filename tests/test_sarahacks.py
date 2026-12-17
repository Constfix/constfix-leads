"""SARAH-ACKS 18 Dec: the first one to three words of Sarah's reply, her reaction, fit what the caller said (real
people: 'Okay' to information, a warm word to a yes, sympathy to a problem, the answer first to a question; robot calls
#190-#308: 'Got it' 27% of her own reactions, 'Right.' to 'the boiler's gone', 'Got it, thanks.' before answers).
Fake firms and a fake model only: nothing leaves the machine."""
import pytest

from leadbot.voice import acks, calls, consent, loopback, script, style
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")
_N = [0]


def _session(ctx, reply, history=(), robot=True):
    _N[0] += 1
    token = (loopback.TOKEN_PREFIX if robot else "tok-") + f"acks-{_N[0]}"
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


def _say(s, said, filler=None):
    return " ".join(p for p, _end in s.hear_stream(said, filler=filler) if p)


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


# ---------------------------------------------------------------- lesson 1: the reaction fits what they said
@pytest.mark.parametrize("said,kind", [
    ("Yeah, go on.", "yes"), ("Hello Sarah. Uh, yeah, sure.", "yes"), ("Sure, two minutes is fine.", "yes"),
    ("later So did. Yeah.", "info"),                     # #285: misheard words never earn 'Lovely.'
    ("Awful week, we've had leaks everywhere.", "trouble"), ("Our last lot never turned up.", "trouble"),
    ("No, we're sorted thanks.", "no"), ("We already have a contractor we use.", "no"),
    ("We've just changed contractors actually.", "news"), ("She's on holiday this week.", "news"),
    ("It's the property manager who looks after that.", "info"), ("We've got about forty blocks.", "info"),
    ("What's this about?", "question"), ("So what do you actually do?", "question"),
    ("I'm in the middle of something, I can't really talk now.", "busy"),
    ("Hello?", None), ("Okay.", None), ("Thanks.", None)])
def test_what_kind_of_thing_they_said(said, kind):
    assert acks.heard_kind(said) == kind


def test_words_surely_misheard_get_no_kind():
    assert acks.heard_kind("Yeah, go on.", unclear=True) is None


@pytest.mark.parametrize("text,kind,want", [
    ("Got it. Could I send our details over?", "info", "Okay. Could I send our details over?"),
    ("Got it, so who looks after contractors?", "info", "Okay, so who looks after contractors?"),
    ("Got it. We do repairs and maintenance.", "yes", "Lovely. We do repairs and maintenance."),
    ("Right. We do a lot of leak work.", "trouble", "Oh no. We do a lot of leak work."),
    ("Brilliant. We'd just be a backup.", "no", "Fair enough. We'd just be a backup."),
    ("Got it, thanks. We're a London repairs firm.", "question", "We're a London repairs firm."),
    ("Mm, okay. Is there a better time?", "busy", "No worries. Is there a better time?"),
    ("Got it. Who looks after that now?", "news", "Oh right. Who looks after that now?"),
    ("Got it.", "question", ""),
    # a reaction that fits stays as written
    ("Okay. Could I send our details over?", "info", "Okay. Could I send our details over?"),
    ("Lovely. We do repairs.", "yes", "Lovely. We do repairs."),
    ("Yeah, so we do repairs.", "question", "Yeah, so we do repairs."),
    ("Fair enough. We'd just be a backup.", "no", "Fair enough. We'd just be a backup."),
    ("We do repairs and maintenance.", "yes", "We do repairs and maintenance."),
    ("Got it.", None, "Got it.")])
def test_a_misfit_reaction_becomes_one_that_fits(text, kind, want):
    assert acks.fit(text, kind) == want


def test_a_warm_word_is_said_once_a_call_then_the_next_one():
    assert acks.fit("Got it. We do repairs.", "yes", used={"lovely"}) == "Great. We do repairs."
    assert acks.fit("Got it. We do repairs.", "yes", used={"oh lovely", "great"}) == "Okay. We do repairs."
    # sympathy twice in a call: the second one, then a plain 'Ah, right.' (never 'Fair enough.' / 'Okay.' to their
    # bad news)
    assert acks.fit("Right. We do leaks.", "trouble", used={"oh no"}) == "Ah, that's a pain. We do leaks."
    assert acks.fit("Right. We do leaks.", "trouble", used={"oh no", "ah that s a pain"}) == "Ah, right. We do leaks."
    assert acks.fit("Right. We do leaks.", "trouble", used={"oh no", "ah that s a pain", "ah right", "oh okay"}) == \
        "We do leaks."


def test_every_replacement_is_a_reaction_the_style_layer_knows():
    for _bad, alts in acks.MISFIT.values():
        for a in alts or ():
            r = style.reaction(a)
            assert r, a
            assert style.is_reaction_only(a), a


# ---------------------------------------------------------------- lesson 1 in the call (robot calls by default)
def test_a_yes_gets_a_warm_word_not_got_it(ctx):
    s = _session(ctx, "Got it. We do repairs and maintenance for block managers across London.")
    out = _say(s, "Yeah, go on.")
    assert out.startswith("Lovely.") and "Got it" not in out


def test_a_problem_of_theirs_gets_sympathy(ctx):
    s = _session(ctx, "Right. Leaks are a lot of what we do, so we could help there.")
    out = _say(s, "Awful week, we've had leaks everywhere.")
    assert out.startswith("Oh no.")


def test_their_question_gets_the_answer_first(ctx):
    s = _session(ctx, "Got it, thanks. We would be a backup on your contractor list.")
    out = _say(s, "How would that work then?")
    assert out.startswith("We would be a backup") or out.startswith("We'd be a backup")


def test_information_gets_okay_not_got_it(ctx):
    s = _session(ctx, "Got it. Could I send our details over to them?")
    out = _say(s, "It's the property manager who looks after that.")
    assert out.startswith("Okay.") and "Got it" not in out


def test_real_calls_keep_the_old_behaviour_until_ray_decides(ctx):
    # (only 'Got it' is gone on every call - lesson 7; the rest of the fit waits for Ray)
    s = _session(ctx, "Right. Leaks are a lot of what we do, so we could help there.", robot=False)
    assert _say(s, "Awful week, we've had leaks everywhere.").startswith("Right.")


def test_the_switch_turns_it_off_and_on(ctx, limit):
    for key in ("react_fit", "react_vary", "react_filler", "react_sorry", "react_okay"):
        limit(key, False)
    s = _session(ctx, "Right. Leaks are a lot of what we do, so we could help there.")
    assert _say(s, "Awful week, we've had leaks everywhere.").startswith("Right.")
    limit("react_fit", True)
    s = _session(ctx, "Right. Leaks are a lot of what we do, so we could help there.", robot=False)
    assert _say(s, "Awful week, we've had leaks everywhere.").startswith("Oh no.")


def test_the_ai_answer_is_never_touched(ctx, limit):
    limit("react_fit", True)
    s = _session(ctx, "Got it. Anyway.")
    out = _say(s, "Are you a robot?")
    assert "AI" in out or "automated" in out
    assert out in (script.AI_DISCLOSURE, script.AI_TRUTH) or out.startswith(("Yes, I am.", "I'm ConstFix's"))


def test_fixed_lines_are_never_changed_and_only_the_reaction_ever_is():
    # Ray's fixed lines are word for word (they never reach this in a call; the guard holds even if one did)
    for line in script.APPROVED_TEXTS:
        for kind in acks.MISFIT:
            assert acks.fit(line, kind) == line, (line, kind)
    # nothing invented: after the reaction, her sentence is kept word for word
    for text in ("Brilliant, thanks. We do leaks.", "Got it. We cover London.", "Mm, okay. Is now bad?"):
        for kind in acks.MISFIT:
            out = acks.fit(text, kind)
            tail = text.split(". ", 1)[1]
            assert out.endswith(tail) or out == "", (text, kind, out)


# ---------------------------------------------------------------- lesson 2: never the same opener twice in a row
@pytest.mark.parametrize("text,last,kind,want", [
    ("Sorry, I didn't quite catch that, what was that?", "Sorry, what was that?", None,
     "I didn't quite catch that, what was that?"),                                   # #227 #257: 'Sorry' x3
    ("Okay. Could I send our details over?", "Okay, so who looks after it?", "info",
     "Right. Could I send our details over?"),
    ("Okay, could I send our details over?", "Okay, so who looks after it?", "info",
     "Right, could I send our details over?"),
    ("Hi there, thanks for making time. We do repairs.", "Hi, sorry, it's Sarah from ConstFix.", None,
     "Thanks for making time. We do repairs."),                                     # #264 #265 #286
    ("Lovely. We do repairs.", "Lovely, thanks.", "yes", "Great. We do repairs."),
    ("Okay.", "Okay, thanks.", "question", ""),
    # left as written: a different opener, content words, or too little left without the word
    ("Okay. Could I send it?", "Right, so who looks after it?", "info", "Okay. Could I send it?"),
    ("We do repairs.", "We cover London.", None, "We do repairs."),
    ("Sorry, what?", "Sorry, I missed that.", None, "Sorry, what?"),
    ("Okay.", None, "info", "Okay.")])
def test_never_the_same_opener_twice_in_a_row(text, last, kind, want):
    assert acks.not_again(text, last, kind) == want


def test_the_quick_filler_is_never_the_word_her_last_line_opened_with():
    assert acks.fresh_filler("Right.", "Right, so who looks after it?") == "Okay."
    assert acks.fresh_filler("Okay.", "Okay. Who looks after it?") == "Right."
    assert acks.fresh_filler("Mm, okay.", "Right. Who looks after it?") == "Mm, okay."
    assert acks.fresh_filler(None, "Right.") is None


def test_in_the_call_her_reply_never_opens_like_her_last_line(ctx):
    s = _session(ctx, "Okay. Could I send our details over to them?",
                 history=[("ai", "Okay, so who looks after contractors there?")])
    out = _say(s, "It's the property manager who looks after that.")
    assert out.startswith(("Right.", "Ah, right.")) and not out.startswith("Okay")


def test_in_the_call_the_filler_never_repeats_her_last_opener(ctx):
    s = _session(ctx, "Could I send our details over to them?",
                 history=[("ai", "Right, so who looks after contractors there?")])
    out = _say(s, "It's the property manager who looks after that.", filler="Right.")
    assert not out.startswith("Right") and out.split()[0].rstrip(".,") in ("Okay", "Mm", "I")


def test_real_calls_keep_their_openers_until_ray_decides(ctx):
    # (the old 'never the same reaction twice running' still holds there: it swaps in REACTIONS' next one, which
    # since lesson 7 is never 'Got it.')
    s = _session(ctx, "Okay. Could I send our details over to them?",
                 history=[("ai", "Okay, so who looks after contractors there?")], robot=False)
    assert _say(s, "It's the property manager who looks after that.").startswith("Ah, right.")


# ---------------------------------------------------------------- lesson 3: the quick reaction while she thinks
@pytest.mark.parametrize("filler,kind,last,want", [
    ("Mm, okay.", "busy", None, "No worries."),           # #311 #315: 'Mm, okay.' to 'I'm in the middle of something'
    ("Mm, okay.", "yes", None, "Lovely."),                # #261 #284: 'Mm, okay.' to 'Yeah, go on.'
    ("Sure.", "yes", None, "Lovely."),                    # #304: 'Sure.' to 'Yeah. Go on.'
    ("Okay.", "question", None, "Right."),                # BRAIN6: never 'Okay.' in front of the answer
    ("Mm, okay.", "question", None, "Right."),
    ("Right.", "question", "Right, so who looks after it?", "I see."),
    ("Right.", "trouble", None, "Oh no."),                # #271: 'Right.' to 'the boiler's gone at home'
    ("Right.", "news", None, "Oh right."),
    ("Mm, okay.", "no", None, "Fair enough."),
    ("I see.", "info", None, "I see."),                   # information keeps the agent's plain one
    ("Okay.", "info", "Okay. Who looks after it?", "Right."),
    (None, "yes", None, None)])                           # no filler stays no filler (when: SARAH-TIMING's)
def test_the_quick_filler_fits_what_they_said(filler, kind, last, want):
    assert acks.filler_for(filler, kind, last) == want


def test_a_warm_filler_is_not_said_twice_a_call():
    assert acks.filler_for("Mm, okay.", "yes", None, used={"lovely"}) == "Great."


CLIPS = ("Mm, okay.", "Right.", "Got it.", "Sure.")


@pytest.mark.parametrize("said,last,want", [
    ("What do you actually do?", None, ["Right."]),       # before an answer: never 'Mm, okay.' / 'Got it.' / 'Sure.'
    ("Can you send it over?", None, ["Right.", "Sure."]),  # 'Sure.' answers a request
    ("Yeah, go on.", None, ["Right."]),
    ("It's the property manager who does that.", None, ["Mm, okay.", "Right."]),
    ("It's the property manager who does that.", "Right, who does?", ["Mm, okay."]),
    ("I'm in the middle of something, can't talk.", None, ["Right.", "Sure."])])
def test_grace_s_clip_fits_what_they_said(said, last, want):
    assert acks.clip_for(CLIPS, said, last) == want


def test_no_fitting_clip_leaves_the_agent_s_options():
    assert acks.clip_for(("Got it.",), "Yeah, go on.") == ["Got it."]


def test_the_filler_fits_in_the_call(ctx):
    s = _session(ctx, "We do repairs and maintenance for block managers across London.")
    out = _say(s, "Yeah, go on.", filler="Mm, okay.")
    assert out.startswith("Lovely.") and "Mm, okay" not in out


def test_no_ack_in_front_of_the_answer_even_from_the_filler(ctx):
    s = _session(ctx, "We would be a backup on your contractor list.")
    out = _say(s, "How would that work then?", filler="Mm, okay.")
    assert out.startswith("Right.") and "Mm, okay" not in out


def test_real_calls_keep_the_agent_s_filler_until_ray_decides(ctx):
    s = _session(ctx, "We do repairs and maintenance for block managers across London.", robot=False)
    assert _say(s, "Yeah, go on.", filler="Mm, okay.").startswith("Mm, okay.")


def test_the_agent_picks_a_fitting_clip_on_a_switched_on_call():
    from leadbot.voice.agent import TurnBridge

    class S:
        transcript = [{"who": "ai", "text": "Right, so who looks after contractors there?"}]

        def __init__(self, on):
            self.on = on

        def _switch(self, key, default):
            return self.on

    class B:
        _fitting_clips = TurnBridge._fitting_clips

        def __init__(self, on):
            self.session = S(on)

    t = {"said": "It's the property manager who does that."}
    assert B(True)._fitting_clips(list(CLIPS), t) == ["Mm, okay."]
    assert B(False)._fitting_clips(list(CLIPS), t) == list(CLIPS)


# ---------------------------------------------------------------- lesson 4: 'Sorry,' only where a person says it
@pytest.mark.parametrize("text,want", [
    ("Sorry, I'll keep it quick. We do leaks.", "I'll keep it quick. We do leaks."),      # #285 #308
    ("Ah, sorry, I'll keep it tight.", "I'll keep it tight."),                             # #204
    ("Sorry, I can't say where we got your number.", "I can't say where we got your number."),   # #258
    ("Sorry, that wasn't clear: we're a London repairs firm.", "That wasn't clear: we're a London repairs firm."),
    # asking to hear it again, or the apology itself, keeps it
    ("Sorry, what was that?", "Sorry, what was that?"),
    ("Sorry?", "Sorry?"),
    ("Sorry, I didn't quite catch that last bit, could you say it again?",
     "Sorry, I didn't quite catch that last bit, could you say it again?"),
    ("Sorry, I'm getting a lot of garbled bits on this line.", "Sorry, I'm getting a lot of garbled bits on this line."),
    ("Sorry about the line, it's Sarah from ConstFix.", "Sorry about the line, it's Sarah from ConstFix."),
    ("Sorry to catch you at a busy moment.", "Sorry to catch you at a busy moment."),
    ("Sorry, yes.", "Sorry, yes."),                      # too little left
    ("Hi, sorry, it's Sarah from ConstFix.", "Hi, sorry, it's Sarah from ConstFix.")])     # Ray's re-open line
def test_sorry_only_to_ask_again_or_to_apologise(text, want):
    assert acks.sorry_less(text) == want


def test_ray_s_fixed_lines_keep_their_sorry():
    for line in script.APPROVED_TEXTS:
        assert acks.sorry_less(line) == line


def test_in_the_call_no_sorry_tic_before_the_answer(ctx):
    s = _session(ctx, "Sorry, I'll keep it quick. We do repairs and maintenance across London.")
    out = _say(s, "Look, I've only got a minute, so go on.")
    assert not out.lower().startswith("sorry") and "keep it quick" in out


def test_in_the_call_asking_again_keeps_its_sorry(ctx):
    s = _session(ctx, "Sorry, I didn't quite catch that, could you say it again?")
    out = _say(s, "the lead shoulder callback.")
    assert out.startswith("Sorry")


def test_real_calls_keep_the_sorry_until_ray_decides(ctx):
    s = _session(ctx, "Sorry, I'll keep it quick. We do repairs and maintenance across London.", robot=False)
    assert _say(s, "Look, I've only got a minute, so go on.").lower().startswith("sorry")


# ---------------------------------------------------------------- lesson 5: 'Okay' is the plain reaction
@pytest.mark.parametrize("text,kind,last,want", [
    ("Got it. Could I send it over?", "info", None, "Okay. Could I send it over?"),
    ("Mm, okay. Could I send it over?", "info", None, "Okay. Could I send it over?"),
    ("I see, so who looks after it?", "info", None, "Okay, so who looks after it?"),
    ("Right, okay. Could I send it over?", "info", None, "Okay. Could I send it over?"),
    # left alone: not twice running, other kinds, British 'Right.' / 'Yeah', warm or sympathetic words
    ("Mm, okay. Could I send it over?", "info", "Okay, so who is it?", "Mm, okay. Could I send it over?"),
    ("Right. Could I send it over?", "info", None, "Okay. Could I send it over?"),      # since lesson 8 (Teacher #10)
    ("Yeah, so we do repairs.", "info", None, "Yeah, so we do repairs."),
    ("Mm, okay. Is there a better time?", "busy", None, "Mm, okay. Is there a better time?"),
    ("Got it, thanks. So who looks after it?", None, None, "Okay, thanks. So who looks after it?"),   # SARAH-WORDS
    ("Got it. Thanks.", "thanks", None, "Okay. Thanks."),
    ("Got it. We do leaks.", "question", None, "Got it. We do leaks."),    # lesson 1 takes it off an answer
    ("Oh no. We do leaks.", "info", None, "Oh no. We do leaks.")])
def test_plain_information_gets_okay(text, kind, last, want):
    assert acks.okay_first(text, kind, last) == want


def test_the_plain_filler_to_information_is_okay():
    assert acks.okay_filler("Mm, okay.", "info") == "Okay."
    assert acks.okay_filler("I see.", "info") == "Okay."
    assert acks.okay_filler("Right, okay.", "info") == "Okay."
    assert acks.okay_filler("Right.", "info") == "Right."
    assert acks.okay_filler("Mm, okay.", "info", "Okay. Who is it?") == "Mm, okay."
    assert acks.okay_filler("Mm, okay.", "yes") == "Mm, okay."
    assert acks.okay_filler(None, "info") is None


def test_in_the_call_plain_information_gets_okay(ctx):
    s = _session(ctx, "I see. Could I send our details over to them?")
    assert _say(s, "It's the property manager who looks after that.").startswith("Okay.")
    s = _session(ctx, "Could I send our details over to them?")
    assert _say(s, "It's the property manager who looks after that.", filler="Mm, okay.").startswith("Okay.")


def test_real_calls_keep_i_see_until_ray_decides(ctx):
    s = _session(ctx, "I see. Could I send our details over to them?", robot=False)
    assert _say(s, "It's the property manager who looks after that.").startswith("I see.")


# ---------------------------------------------------------------- lesson 6: 'Got it' at the source (Ray's #23 T28)
def test_the_prompt_never_teaches_got_it_and_its_examples_follow_the_reaction_rules():
    for block in (script.SPOKEN_STYLE, script.SPOKEN_TIPS, script.HOUSE_RULES, script.ANSWER_TIPS):
        block = block.replace("Never 'Got it.'", "")
        assert "'Got it." not in block and "'Got it," not in block and "('Got it" not in block
    assert "Never 'Got it.'" in script.SPOKEN_STYLE
    assert "'Okay. Um, how do you" in script.SPOKEN_STYLE
    for kind, word in (("info", "Okay."), ("yes", "Lovely."), ("news", "Oh right."), ("trouble", "Oh no."),
                       ("no", "Fair enough."), ("busy", "No worries.")):
        assert f"'{word}'" in script.SPOKEN_STYLE and not acks.misfit(style.reaction(word), kind), word
    assert "Their question gets no reaction: answer it first." in script.SPOKEN_STYLE


def test_ray_s_fixed_lines_and_prompt_are_untouched():
    assert script.wording_approved() and script.texts_sha() == script.APPROVED_SHA
    assert "Got it" not in script.RAY_PROMPT


def test_the_move_on_note_says_okay_thanks(ctx):
    seen = []
    s = _session(ctx, "Okay.")
    s.llm = lambda system, user: (seen.append(user), iter(["Okay, thanks. Would you be open to adding us?"]))[1]
    s._move_on(True, [], None, False)
    assert seen and "Say 'Okay, thanks.'" in seen[-1] and "Got it" not in seen[-1]


@pytest.mark.parametrize("text,kind,last,want", [
    ("Got it, thanks. Would you be open to adding us?", None, None, "Okay, thanks. Would you be open to adding us?"),
    ("Got it, thanks. Would you be open?", None, "Okay, who is it?", "Right, thanks. Would you be open?"),
    ("Got it.", None, "Mm, okay.", "Right."),             # never 'Mm, okay. Okay.'
    ("Got it.", None, "Right, okay.", "Fair enough."),
    ("Got it.", "question", None, ""),
    ("Right, thanks.", None, None, "Right, thanks.")])
def test_no_got_it_on_the_lines_that_skip_the_first_sentence_path(text, kind, last, want):
    assert acks.no_got_it(text, kind, last) == want


def test_the_move_on_reply_never_says_got_it_on_robot_calls_and_ray_s_phone(ctx, monkeypatch):
    import tests.test_brain4_call13 as b4
    monkeypatch.setattr(b4, "MOVE_ON", "Got it, thanks. Would you be open to adding us to your contractor list?")
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+442079460996")     # call 13's row is Ray's own test phone
    s, out, _ = b4._replay(ctx)
    said = [r for r, _ in out]
    assert said[4] in ("Okay, thanks. Would you be open to adding us to your contractor list?",
                       "Would you be open to adding us to your contractor list?")    # (a reaction already said)
    assert not any("Got it" in r for r in said)


# ---------------------------------------------------------------- lesson 7: 'Got it' gone on every call
def test_got_it_is_no_reaction_clip_or_swap_any_more():
    from leadbot.voice import agent, naturalness
    assert "Got it." not in agent.ACK_PHRASES and "Okay." in agent.ACK_PHRASES and len(agent.ACK_PHRASES) == 4
    assert "Got it." not in script.REACTIONS and script.REACTIONS[0] == "Okay."
    assert "Got it." not in naturalness.ACK_TAGGED
    assert script.vary_reaction("Got it. Um, so which team is it?", "got it").startswith("Okay.")
    assert script.vary_reaction("Okay. Who is it?", "okay").startswith("Ah, right.")
    assert script.wording_approved()


@pytest.mark.parametrize("last,want", [(None, "Okay."), ("Mm, okay.", "Right."), ("Right, okay.", "Fair enough."),
                                       ("Okay, so who?", "Right."), ("We do repairs.", "Okay.")])
def test_a_plain_reaction_on_its_own_never_shares_a_word_with_the_last(last, want):
    assert acks.plain_ack(last) == want


def test_real_calls_never_open_with_got_it_either(ctx):
    s = _session(ctx, "Got it. Could I send our details over to them?", robot=False)
    out = _say(s, "It's the property manager who looks after that.")
    assert out.startswith("Okay.") and "Got it" not in out
    s = _session(ctx, "Got it, thanks. We would be a backup on your contractor list.", robot=False)
    out = _say(s, "How would that work then?")          # their question: the answer first
    assert out.startswith(("We would be a backup", "We'd be a backup"))


def test_the_new_okay_clip_is_made_only_once_the_lead_switches_it_on(tmp_path, monkeypatch):
    from leadbot.voice import agent, naturalness as nat
    made = []

    def fetch(text):
        made.append(text)
        return b"\x01\x00" * 800

    monkeypatch.setattr(nat, "tts_choice", lambda cfg, env: {"provider": "elevenlabs", "voice": "grace",
                                                              "key_env": "K"})
    monkeypatch.setattr(agent, "trim_silence", lambda pcm: pcm)
    env = {"K": "k", "XDG_CACHE_HOME": str(tmp_path)}
    clips = agent.ack_clips({}, fetch=fetch, env=env)                  # the 22:11 UTC bundle: no new characters
    assert "Okay." not in clips and set(clips) == {"Mm, okay.", "Right.", "Sure.", agent.HOLD_PHRASE}
    n = len(made)
    clips = agent.ack_clips({"ack_okay_clip": True}, fetch=fetch, env=env)     # after UK midnight
    assert "Okay." in clips and len(made) == n + 1      # one new clip (about 14 characters); the rest from disk
    assert agent.ack_clips({}, fetch=fetch, env=env).get("Okay.")      # on disk: used even with the switch off
    assert len(made) == n + 1


# ---------------------------------------------------------------- lesson 8: fewer stock openers (Teacher #10)
@pytest.mark.parametrize("text,kind,after,want", [
    ("Fair question. It's handy to have a backup on the list.", "question", False,
     "It's handy to have a backup on the list."),                                  # Ray's call 14 / #250
    ("Yeah, fair question. We cover leaks, damp and doors.", "question", False, "We cover leaks, damp and doors."),
    ("That's a good question. We're insured with Zurich.", "question", False, "We're insured with Zurich."),
    ("Fair point, we'd only be the backup.", "no", False, "Fair enough, we'd only be the backup."),
    ("That's fair, we'd only be the backup.", "info", False, "Okay, we'd only be the backup."),
    ("That's fair.", "no", False, "Fair enough."),
    ("Yeah, um, that's fair, I'll get the team to send something over.", "info", False,
     "Yeah, I'll get the team to send something over."),                            # #208: her own 'Yeah' kept
    ("Fair question.", None, True, ""),                   # after her reaction ('Mm, okay.' + 'Fair question.'): goes
    ("Thanks, that's fair. Um, what's the best email?", None, True, "Um, what's the best email?"),
    # left alone: not a stock opener
    ("Fair enough. We do leaks.", "no", False, "Fair enough. We do leaks."),
    ("Fair play to you.", "info", False, "Fair play to you."),
    ("That's fairly simple.", "info", False, "That's fairly simple."),
    ("We'd be the backup, that's fair to say.", "info", False, "We'd be the backup, that's fair to say.")])
def test_no_stock_openers(text, kind, after, want):
    assert acks.no_stock(text, kind, None, (), after) == want


def test_stock_rule_never_touches_fixed_lines():
    for line in script.APPROVED_TEXTS:
        assert acks.no_stock(line, "info") == line and acks.no_stock(line, None, after_reaction=True) == line


@pytest.mark.parametrize("text,last,want", [
    ("Right. Could I send our details over?", None, "Okay. Could I send our details over?"),
    ("Sure, so who looks after it?", None, "Okay, so who looks after it?"),
    ("Right. Could I send our details over?", "Okay, who is it?", "Right. Could I send our details over?"),
    ("Yeah, that's right, we'd be the backup.", None, "Yeah, that's right, we'd be the backup.")])
def test_more_okay_to_plain_information(text, last, want):
    assert acks.okay_first(text, "info", last) == want


def test_in_the_call_a_stock_opener_before_the_answer_goes(ctx):
    s = _session(ctx, "Fair question. We would be a backup on your contractor list.")
    out = _say(s, "How would that work then?")
    assert out.startswith(("We would be a backup", "We'd be a backup")) and "Fair" not in out


def test_in_the_call_a_stock_line_after_the_filler_goes(ctx):
    s = _session(ctx, "Fair question. We would be a backup on your contractor list.")
    out = _say(s, "How would that work then?", filler="Mm, okay.")
    assert "Fair question" not in out and ("We would be a backup" in out or "We'd be a backup" in out)


def test_real_calls_keep_their_stock_openers_until_ray_decides(ctx):
    s = _session(ctx, "Fair question. We would be a backup on your contractor list.", robot=False)
    assert _say(s, "How would that work then?").startswith("Fair question.")


@pytest.mark.parametrize("said", ["Hang on, let me grab a pen.", "One sec, someone's at the door.", "Send it to me."])
def test_a_request_keeps_its_sure(said):
    # SARAH-MOOD's hold-on: 'Sure, no rush.' answers 'Hang on' - lesson 8's 'Okay' is for plain information only
    assert acks.heard_kind(said) == "request"
    assert acks.okay_first("Sure, no rush.", acks.heard_kind(said)) == "Sure, no rush."
