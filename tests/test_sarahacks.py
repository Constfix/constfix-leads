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
    # sympathy twice in a call: the second one, then none (never 'Fair enough.' to their bad news)
    assert acks.fit("Right. We do leaks.", "trouble", used={"oh no"}) == "Ah, that's a pain. We do leaks."
    assert acks.fit("Right. We do leaks.", "trouble", used={"oh no", "ah that s a pain"}) == "We do leaks."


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
    s = _session(ctx, "Got it. Could I send our details over to them?", robot=False)
    assert _say(s, "It's the property manager who looks after that.").startswith("Got it.")


def test_the_switch_turns_it_off_and_on(ctx, limit):
    limit("react_fit", False)
    s = _session(ctx, "Got it. Could I send our details over to them?")
    assert _say(s, "It's the property manager who looks after that.").startswith("Got it.")
    limit("react_fit", True)
    s = _session(ctx, "Got it. Could I send our details over to them?", robot=False)
    assert _say(s, "It's the property manager who looks after that.").startswith("Okay.")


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
