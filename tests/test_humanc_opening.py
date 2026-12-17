"""HUMAN-C 17 Dec - Ray 09:46: "sarah should not read text she should know all and sound humanly".
voice.opening_style 'natural': the model says the opening in its own words (from what it knows), written while the
line rings (dial_queued), so it is spoken the moment the call is answered. Test calls natural now; real calls stay
'classic' (Ray's fixed line) until Ray says go. Guards IN CODE (script.opening_ok), never left to the prompt:
  - her name and ConstFix, always;
  - a firm not on Ray's briefed list also hears that she is ConstFix's AI / virtual assistant;
  - every check_reply limit (claims to be a person, prices, times, gas, fire-door certification, M25 / Home Counties);
  - short, ends on one question; anything else -> the classic line.
Fake firms and a fake model only: nothing leaves the machine."""
import json

import pytest

from leadbot.voice import agent, calls, consent, script
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,yes\n"
        "020 7946 0002,Block management,Elm Estates Ltd,Office,y,\n")
GOOD_UNBRIEFED = "Hi there, it's Sarah, ConstFix's virtual assistant, calling about our repairs and maintenance. " \
                 "Are you the right person for contractors?"
GOOD_BRIEFED = "Hiya, it's Sarah from ConstFix, about getting on your contractors list. Could I take thirty " \
               "seconds to say why?"


class _Lim:
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if keys and keys[0] == "voice":
            v = {**(self.base.get("voice", default={}) or {}), **self.voice}
            for k in keys[1:]:
                if not isinstance(v, dict) or k not in v:
                    return default
                v = v[k]
            return v
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def load(ctx):
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))


_N = iter(range(1, 10_000))


def call(ctx, company, test=True):
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent WHERE company=?", (company,))["id"]
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, provider_ref, "
                         "started_at) VALUES (?,?,?,?,?,?,datetime('now'))",
                         (cid, f"tok{cid}-{next(_N)}", "sip", int(test), "dialing", "queued"))


def model(*texts):
    said = list(texts)
    seen = []

    def llm(system, user):
        seen.append((system, user))
        return iter([said.pop(0)])                       # streams, like the real one
    llm.seen = seen
    return llm


def metrics(ctx, cid):
    return json.loads(ctx.db.scalar("SELECT metrics FROM voice_calls WHERE id=?", (cid,)) or "{}")


# ---------------------------------------------------------------- the code guards
@pytest.mark.parametrize("text,briefed,why", [
    ("Hi, it's Sarah from ConstFix. Have you got a quick minute?", False, "unbriefed: AI / virtual assistant not said"),
    ("Hello there, have you got a quick minute?", True, "name / ConstFix missing"),
    ("Hi, it's Sarah from ConstFix. I'm an AI assistant. Got a minute?", False, "not said with her name"),
    ("Hi, it's Sarah, ConstFix's AI assistant, and I'm a real person really. Got a minute?", False, "limits"),
    ("Hi, it's Sarah from ConstFix. Our call-out is £80. Got a minute?", True, "limits: price"),
    ("Hi, it's Sarah from ConstFix. We can be there within the hour. Got a minute?", True, "limits"),
    ("Hi, it's Sarah from ConstFix. We cover inside the M25. Got a minute?", True, "limits: area wording"),
    ("Hi, it's Sarah from ConstFix. London and the Home Counties. Got a minute?", True, "limits: area wording"),
    ("Hi, it's Sarah from ConstFix. We do boilers too. Got a minute?", True, "limits: gas"),
    ("Hi, it's Sarah from ConstFix. We're certified for fire doors. Got a minute?", True, "limits"),
    ("Hi, it's Sarah from ConstFix. Do you need repairs? Or maintenance?", True, "one question"),
    ("Hi, it's Sarah from ConstFix, about repairs. Did I catch you at a bad time?", True, "bad opener"),
    ("Hi, it's Sarah from ConstFix. How have you been?", True, "bad opener"),
    ("Hi, it's Sarah from ConstFix, you may have heard of us. Got a minute?", True, "bad opener"),
    ("Hi, it's Sarah from ConstFix. Christmas slots are filling up. Want one?", True, "limits"),
    ("Hi, it's Sarah from ConstFix, calling about repairs.", True, "one question"),
    ("Hi, it's Sarah from ConstFix. " + "We do lots of repairs and maintenance work across London. " * 4 + "Ok?",
     True, "length"),
])
def test_a_model_opening_that_breaks_a_rule_is_never_used(text, briefed, why):
    ok, got = script.opening_ok(text, briefed)
    assert not ok and why in got


@pytest.mark.parametrize("text,briefed", [(GOOD_UNBRIEFED, False), (GOOD_BRIEFED, True),
                                          ("Hi, it's Sarah, ConstFix's AI assistant. Calling about repairs and "
                                           "maintenance. Are you the right person for contractors?", False),
                                          ("*smiles* Hello! Sarah here, from ConstFix, the automated calling "
                                           "assistant. Quick one about repairs, got a sec?", False)])
def test_a_natural_opening_that_keeps_every_rule_is_allowed(text, briefed):
    assert script.opening_ok(text, briefed) == (True, None)
    assert "*" not in script.spoken(text)


def test_the_model_is_told_to_open_naturally_and_unbriefed_to_say_ai():
    assert "virtual assistant" in script.opening_task(False) and "MUST" in script.opening_task(False)
    assert "Sarah from ConstFix" in script.opening_task(True)
    for b in (True, False):
        t = script.opening_task(b)
        assert "ONE short question" in t and "no prices" in t and "own natural words" in t
        assert "First sentence" in t and "bad time" in t                     # who + why first; never 'bad time?'


def test_false_urgency_is_never_said_on_any_turn():
    for t in ["Our Christmas slots are filling up fast.", "It's a limited offer.", "Don't miss out!"]:
        assert script.check_reply(t) == (script.FALLBACK, "pressure")
    assert script.check_reply("A lot of offices keep a backup for busy spells like Christmas.")[1] is None


# ---------------------------------------------------------------- the switch
def test_test_calls_open_naturally_real_calls_stay_classic_by_default(ctx):
    load(ctx)
    assert calls.DEFAULTS["opening_style"] == "classic" and calls.DEFAULTS["opening_style_test"] == "natural"
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd", test=True)).opening_style() == "natural"
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd", test=False)).opening_style() == "classic"
    ctx.limits = _Lim(ctx.limits, opening_style="natural", opening_style_test="classic")
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd", test=False)).opening_style() == "natural"
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd", test=True)).opening_style() == "classic"
    ctx.limits = _Lim(ctx.limits, opening_style="shouty")                    # unknown -> classic
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd", test=False)).opening_style() == "classic"


# ---------------------------------------------------------------- written while it rings, said when answered
def test_dialler_writes_the_opening_while_it_rings_and_it_is_said_at_once(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Elm Estates Ltd")
    llm = model(GOOD_UNBRIEFED)
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: llm)
    assert agent.dial_queued(ctx, originate=lambda n, t: "chan-1") == 1
    m = metrics(ctx, cid)
    assert m["opening_ready"] == GOOD_UNBRIEFED and m["opening_natural"] == "ready"
    system, user = llm.seen[0]
    assert "Use ONLY these facts" in system and "virtual assistant" in user       # what she knows + the task
    assert not ctx.db.scalar("SELECT COUNT(*) FROM events WHERE data LIKE '%Sarah%'")   # words: never events
    s = CallSession(ctx, cid, llm=model())                                  # answered: no model wait
    assert s.opening() == GOOD_UNBRIEFED and s.opening_text == GOOD_UNBRIEFED
    assert s.transcript[0]["note"].startswith("virtual assistant said") and "natural opening" in \
        s.transcript[0]["note"]


def test_briefed_firm_hears_hi_its_sarah_from_constfix_naturally(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Oak Block Management Ltd")
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: model(GOOD_BRIEFED))
    agent.dial_queued(ctx, originate=lambda n, t: "chan-1")
    s = CallSession(ctx, cid)
    assert s.opening() == GOOD_BRIEFED and s.transcript[0]["note"].startswith("team briefed")


@pytest.mark.parametrize("bad", ["Hi, it's Sarah from ConstFix. Got a minute?",          # no AI line (unbriefed)
                                 "Hi, I'm Sarah, a real person at ConstFix. Got a minute?",
                                 ""])
def test_a_rejected_or_missing_opening_falls_back_to_rays_line(ctx, monkeypatch, bad):
    load(ctx)
    cid = call(ctx, "Elm Estates Ltd")
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: model(bad))
    agent.dial_queued(ctx, originate=lambda n, t: "chan-1")
    assert "opening_ready" not in metrics(ctx, cid) and metrics(ctx, cid)["opening_natural"].startswith("rejected")
    s = CallSession(ctx, cid)
    assert s.opening() == script.opening(False) and "natural" not in s.transcript[0]["note"]


def test_a_tampered_stored_opening_is_checked_again_when_said(ctx):
    load(ctx)
    cid = call(ctx, "Elm Estates Ltd")
    ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?",
                   (json.dumps({"opening_ready": "Hi, it's Sarah from ConstFix. Got a minute?"}), cid))
    assert CallSession(ctx, cid).opening() == script.opening(False)        # unbriefed with no AI line: classic


def test_model_down_or_slow_answer_still_dials_and_says_the_classic_line(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Elm Estates Ltd")

    def broken(c):
        raise RuntimeError("no key")
    monkeypatch.setattr("leadbot.voice.session.make_llm", broken)
    assert agent.dial_queued(ctx, originate=lambda n, t: "chan-1") == 1
    assert CallSession(ctx, cid).opening() == script.opening(False)
    cid2 = call(ctx, "Oak Block Management Ltd")                            # answered before it was written
    ctx.db.execute("UPDATE voice_calls SET state='in_call' WHERE id=?", (cid2,))
    assert CallSession(ctx, cid2, llm=model(GOOD_BRIEFED)).prepare_opening() is None
    assert "opening_ready" not in metrics(ctx, cid2)


def test_real_calls_by_default_never_ask_the_model_for_an_opening(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Elm Estates Ltd", test=False)
    asked = []

    class Model:                                         # LATENCY: a cache pre-warm is allowed - it writes no words
        def __call__(self, system, user):
            asked.append(1)
            return ""

        def prewarm(self, system):
            return None
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: Model())
    agent.dial_queued(ctx, originate=lambda n, t: "chan-1")
    assert not asked and CallSession(ctx, cid).opening() == script.opening(False)


def test_asked_if_human_after_a_natural_opening_still_gets_the_truth(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Oak Block Management Ltd")
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: model(GOOD_BRIEFED))
    agent.dial_queued(ctx, originate=lambda n, t: "chan-1")
    s = CallSession(ctx, cid, llm=model("Yes, I'm a real person in the office!"))
    s.opening()
    assert script.AI_TRUTH in s.hear("Are you a real person?")
    assert script.AI_DISCLOSURE in s.hear("Are you a robot?")


def test_the_greeting_repeat_says_the_same_natural_opening(ctx, monkeypatch):
    load(ctx)
    cid = call(ctx, "Oak Block Management Ltd")
    monkeypatch.setattr("leadbot.voice.session.make_llm", lambda c: model(GOOD_BRIEFED))
    agent.dial_queued(ctx, originate=lambda n, t: "chan-1")
    s = CallSession(ctx, cid, llm=model("Sorry?"))
    s.opening()
    s.interrupted(heard_upto="Hiya")
    out = s.hear("Hello?")
    # BRAIN6 (Ray's call 15: the full opening three times): the one re-open is the short line, then she waits
    assert out == (script.REOPEN_SHORT, False)
