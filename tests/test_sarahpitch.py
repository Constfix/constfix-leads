"""SARAH-PITCH 18 Dec (Ray's test call #19: 'why is she not advertising ConstFix to convince them to use us?', 'what kind
of sales is that'): after 'yes / go on' Sarah pitches like a top salesperson - who we are + why it matters to THEIR
firm type + the ask - goes straight to the ask when they decide themselves, and once they engage adds one new true proof
a turn. Pushback answers are SARAH-OBJECTIONS' lane. Robot calls only until the switch is flipped (voice.pitch_coach).
Fake firms and a fake model only: nothing leaves the machine."""
import re

import pytest

from leadbot.voice import calls, consent, loopback as lb, robot_knowledge as rk, robot_personas as rp, script
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

_N = [0]


def _session(ctx, what="Block management", company="Oakfield Estates Ltd", reply="Okay.", robot=True, history=()):
    _N[0] += 1
    data = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
            f"020 7946 {1000 + _N[0]:04d},{what},{company},property manager,yes,yes\n")
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", data.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent ORDER BY id DESC LIMIT 1")["id"]
    token = (lb.TOKEN_PREFIX if robot else "tok-pitch-") + str(_N[0])
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, token, "sip", "dialing"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, call, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s.opening()
    s._first = {}                                        # no reply written in advance
    for who, text in history:
        s.transcript.append({"who": who, "text": text})
    return s


def _say(s, said):
    return " ".join(p for p, _end in s.hear_stream(said) if p)


@pytest.fixture
def limit(monkeypatch):
    real = session_mod._vlimit
    vals = {}

    def setter(key, value):
        vals[key] = value
        monkeypatch.setattr(session_mod, "_vlimit",
                            lambda ctx, k, default: vals[k] if k in vals else real(ctx, k, default))
    return setter


def _coach(notes):
    return [n for n in notes if n.startswith(script.ROOMY_NOTES)]


# ---------------------------------------------------------------- 1. the firm type, from the call list's row
@pytest.mark.parametrize("what, want", [
    ("Block management", "block_manager"), ("Managing agent", "block_manager"),
    ("Residential leasehold management", "block_manager"), ("Letting agent", "letting_agent"),
    ("Lettings and property management", "letting_agent"), ("Housing association", "housing_association"),
    ("Council housing repairs", "housing_association"), ("RTM company", "rmc_rtm_director"),
    ("Residents' management company", "rmc_rtm_director"), ("Care home", "care_home"),
    ("Nursing home group", "care_home"), ("Academy trust", "school_estates"), ("Independent school", "school_estates"),
    ("Facilities management", "fm_subcontract"), ("FM subcontractor", "fm_subcontract")])
def test_the_firm_type_comes_from_what_they_do(what, want):
    assert script.firm_type(what) == want


def test_every_robot_knowledge_firm_type_is_known_and_has_its_own_angle():
    types = set(rk.firm_types())
    assert set(script.PITCH_ANGLES) == types == set(script.PROOF_ORDER)
    for ft in types:                                     # the robots' own label -> the same type (robot calls)
        assert script.firm_type(rk.load()["firm_types"][ft]["label"]) == ft, ft
    assert script.firm_type("", "") is None and script.firm_type("Plumbing supplies") is None
    assert script.firm_type("", "Example Court RTM Company Ltd") == "rmc_rtm_director"   # the name when no type


def test_the_angles_and_proofs_are_true_facts_with_no_price_time_or_client():
    texts = [a for _kind, full, ray in script.PITCH_ANGLES.values() for a in (full, ray)]
    texts += [script.GENERIC_ANGLE[1], script.GENERIC_ANGLE[2], *script.WHO_WE_ARE]
    texts += [p[2] for p in script.PROOFS] + [p[3] for p in script.PROOFS if p[3]]
    for t in texts:
        assert "£" not in t and "price" not in t.lower() and not script.NEVER_NAME.search(t), t
        for bad in ("within", "same day", "hour response", "guarantee", "always on time", "free"):
            assert bad not in t.lower(), (bad, t)
        words, why = script.check_reply(t, None, facts=True)
        assert why is None, (why, t)
    assert script.wording_approved()                     # RAY_PROMPT and the fixed lines: word for word


# ---------------------------------------------------------------- 2. Ray's call #19: the pitch after 'yes / go on'
def test_after_yes_the_pitch_says_who_we_are_and_leads_with_their_firm_types_hook(ctx):
    # lesson 1 (Ray's #19: pitch, don't interrogate) + ray22 (Ray's #22: lead - get them interested with their problem)
    s = _session(ctx, what="Care home", history=[("them", "Yeah, go on.")])
    notes = s._notes()
    pitch = [n for n in notes if n.startswith("Now the pitch")]
    assert pitch and script.PITCH_NOTE not in notes
    p = pitch[0]
    assert "a London repairs and maintenance firm" in p and "approved list" in p and "a care home" in p
    assert script.pain_hook("care_home")[1] in p and "Not a list of facts" in p and "you lead the call" in p
    assert p.index("who we are") < p.index("approved list") < p.index("hook them")
    h = _session(ctx, what="Housing association", history=[("them", "Yeah, sure.")])._notes()
    assert any("Awaab's Law" in n for n in _coach(h))
    f = _session(ctx, what="Facilities management", history=[("them", "Go on then.")])._notes()
    assert any("subcontractors" in n for n in _coach(f))


def test_real_calls_keep_the_released_pitch_note_until_the_switch_is_flipped(ctx, limit, monkeypatch):
    s = _session(ctx, robot=False, history=[("them", "Yeah, go on.")])
    assert script.PITCH_NOTE in s._notes() and not _coach(s._notes())
    limit("pitch_coach", True)
    assert _coach(s._notes()) and script.PITCH_NOTE not in s._notes()
    limit("pitch_coach", False)
    r = _session(ctx, history=[("them", "Yeah, go on.")])
    assert script.PITCH_NOTE in r._notes() and not _coach(r._notes())
    limit("pitch_coach", "robot")
    assert _coach(r._notes())
    monkeypatch.setattr(script, "facts_on", lambda limits=None: False)   # its proofs are COMPANY_FACTS: off with them
    assert script.PITCH_NOTE in r._notes() and not _coach(r._notes())


def test_the_pitch_turn_says_who_why_and_the_ask_without_losing_one(ctx):
    # the 20-word 'one idea a turn' rule used to skip the second statement: who we are, then straight to the question
    reply = ("Lovely. We're a London repairs and maintenance firm, our own team. Every job gets photos and an itemised "
             "invoice, handy for leaseholders. How does getting on your list work?")
    s = _session(ctx, reply=reply, history=[("them", "Yeah, go on.")])
    said = _say(s, "Yeah, go on.")
    assert "repairs and maintenance firm" in said and "itemised invoice" in said, said
    assert said.rstrip().endswith("How does getting on your list work?"), said
    assert script.spoken_count(said) <= script.TURN_HARD_MAX_WORDS


def test_a_too_long_pitch_still_ends_on_the_ask(ctx):
    reply = ("So, we're a London repairs and maintenance firm, with our own team plus trusted subcontractors. We're "
             "twenty-four seven, Christmas Day included, and every job gets photos and an itemised invoice. How does "
             "getting on your approved list work?")
    s = _session(ctx, reply=reply, history=[("them", "Yeah, go on.")])
    said = _say(s, "Yeah, go on.")
    assert said.rstrip().endswith("How does getting on your approved list work?"), said
    assert script.spoken_count(said) <= script.TURN_HARD_MAX_WORDS


def test_the_pitch_is_tried_twice_at_most(ctx):
    s = _session(ctx, history=[("them", "Yeah, go on."), ("ai", "We'd love to get on your contractor list. Is that okay?"),
                               ("them", "Right, what do you mean?")])
    assert any(n.startswith("You've said why you're calling") for n in s._notes())   # no proof yet: once more
    s.transcript += [{"who": "ai", "text": "We're hoping to be on your list for repairs. Would that work?"},
                     {"who": "them", "text": "Hmm, go on."}]
    assert not any(n.startswith(("Now the pitch", "You've said why")) for n in s._notes())   # never a third go


# ---------------------------------------------------------------- 3. 'Myself' / 'I decide' -> the ask
@pytest.mark.parametrize("said", ["Myself", "I'm the one who decides.", "That'd be me.", "I make the decisions on that.",
                                  "It's my call, really.", "Me, I choose the contractors."])
def test_they_decide_themselves(said):
    assert script.decides_myself(said)


@pytest.mark.parametrize("said", ["My colleague decides.", "The board makes the decisions.", "We use Urang.",
                                  "Who decides? Not me."])
def test_someone_else_decides(said):
    assert not script.decides_myself(said)


def test_myself_goes_straight_to_the_ask_with_why_it_matters(ctx):
    # Ray's call #19 [3]: 'Myself' got 'Nice one, so who are you using at the moment for repairs?'
    s = _session(ctx, history=[("them", "Yeah, sure, Sara."),
                               ("ai", "Brilliant, thanks. Um, so who looks after contractors at your place?"),
                               ("them", "Myself")])
    notes = _coach(s._notes())
    assert len(notes) == 1 and notes[0].startswith(script.DECIDER_NOTE) and "leaseholders" in notes[0]
    s.transcript += [{"who": "ai", "text": "We're CHAS accredited. Could we send our details over?"},
                     {"who": "them", "text": "I'm the one who decides, yeah."}]
    assert not any(n.startswith(script.DECIDER_NOTE) for n in s._notes())   # the ask is made: never again


# ---------------------------------------------------------------- 4. once they engage: one new proof a turn
PITCHED = [("them", "Yeah, go on."),
           ("ai", "We're a London repairs firm, CHAS and SafeContractor accredited. I'm calling to get us on your "
                  "approved contractor list. How does that work your side?")]


def test_once_they_engage_she_leads_with_a_hook_then_ties_one_new_proof_to_their_answer(ctx):
    s = _session(ctx, what="Care home", history=PITCHED + [("them", "Okay, the home manager signs off new firms.")])
    lead = [n for n in s._notes() if n.startswith("Lead the call")]
    assert len(lead) == 1 and script.pain_hook("care_home")[1] in lead[0]      # ray22: a hook, not one more fact
    s.transcript += [{"who": "ai", "text": "Makes sense. How do you find getting reliable trades in at the moment?"},
                     {"who": "them", "text": "Honestly, half of them never turn up and nobody reports back."}]
    tie = [n for n in s._notes() if n.startswith("They've told you about their problem")]
    assert len(tie) == 1
    n = tie[0]
    assert "before-and-after photos" in n and "CHAS" not in n             # answers their words; never one she's said
    assert script.EMAIL_ASK in n                                           # then the ask
    assert not [x for x in s._notes() if x.startswith("They raised")]     # no second fact note on top of the tie
    s.transcript += [{"who": "ai", "text": "Ah, that's the worst bit. Every job gets photos and a short report. "
                                           "What's the best email to send our details to?"},
                     {"who": "them", "text": "Hmm, tell me more."}]
    second = [n for n in s._notes() if n.startswith("Lead the call")]
    assert second and script.pain_hook("care_home", 1)[1] in second[0]   # the next hook, never the same one


def test_a_bare_okay_or_a_no_gets_no_advert(ctx):
    for said in ("Okay.", "Mm.", "No thanks, we're not interested.", "Take us off your list."):
        s = _session(ctx, history=PITCHED + [("them", said)])
        assert not [n for n in s._notes() if n.startswith("Advertise us")], said


@pytest.mark.parametrize("said", ["We've already got contractors.", "We use a few local firms, to be honest.",
                                  "Just send us an email.", "Are you insured?"])
def test_pushback_is_left_to_its_own_notes(ctx, said):
    # SARAH-OBJECTIONS owns the answers after pushback: no pitch, no advert, no decider note from here
    s = _session(ctx, history=PITCHED + [("them", said)])
    assert not _coach(s._notes()), said
    assert script.has_contractors("We've already got contractors.") and not script.has_contractors("Not interested.")


# ---------------------------------------------------------------- 5. robot calls: Sarah knows the persona's firm
def test_a_game_robot_call_row_says_what_the_persona_firm_does(ctx):
    import random
    rdb = lb.robot_db(ctx)
    card = rp.rk_card("care_home", "2026-12-18:7", False, random.Random(1), "southern_f")
    spec = {"card": card, "card_key": card["key"], "firm_type": "care_home"}
    s = rp.rk_sample(card["rk"])
    cid = lb._consent_row(rdb, spec)
    row = rdb.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    assert row["company"] == s["firm_name"] and script.firm_type(row["what_they_do"]) == "care_home"
    assert row["team_briefed"] == 1 and row["test"] == 1
    assert lb._consent_row(rdb, spec) == cid             # one row per invented firm, reused
    assert lb._consent_row(rdb) != cid                   # the scripted personas keep Oakfield
    from leadbot.voice.robot_script import FIRM
    assert rdb.one("SELECT company FROM call_consent WHERE id=?", (lb._consent_row(rdb),))["company"] == \
        FIRM["company"]


# ---------------------------------------------------------------- 6. 2/: the feel of the pitch and the ask, in the prompt
def _you_lines():
    return [ln.split(" / You: ", 1)[1] for ln in script.PITCH_EXAMPLES.splitlines() if " / You: " in ln]


def test_the_pitch_examples_sit_after_rays_text_and_the_tips_on_robot_calls_only(ctx, limit):
    robot = _session(ctx)._system()
    assert script.PITCH_EXAMPLES in robot
    assert robot.index(script.RAY_PROMPT) < robot.index(script.PERSUADE_TIPS) < robot.index(script.PITCH_EXAMPLES) \
        < robot.index(script.TALK_EXAMPLES)
    assert script.PITCH_EXAMPLES not in _session(ctx, robot=False)._system()   # real calls: not until it's flipped
    limit("pitch_coach", True)
    assert script.PITCH_EXAMPLES in _session(ctx, robot=False)._system()
    assert script.wording_approved()


def test_every_example_is_short_true_and_ends_on_the_ask():
    lines = _you_lines()
    assert len(lines) >= 6
    for you in lines:
        assert script.spoken_count(you) <= script.TURN_HARD_MAX_WORDS, you
        assert you.rstrip().endswith("?"), you            # the ask (or the next step) closes every turn
        body = you.rsplit(".", 1)[0] if you.count(".") else ""
        assert len(body.split()) <= script.TURN_HARD_MAX_WORDS - session_mod.PITCH_ASK_ROOM, you
        assert script.check_reply(you, None, facts=True)[1] is None, you
        assert "£" not in you and not script.NEVER_NAME.search(you)
    text = script.PITCH_EXAMPLES
    assert "never these lines" in text and "a no is a no" in text
    for proof in ("24/7", "itemised invoice", "DBS checked", "CHAS and SafeContractor"):
        assert proof in text, proof


@pytest.mark.parametrize("i", [0, 1, 2])
def test_an_example_pitch_said_on_the_line_keeps_all_its_parts(ctx, i):
    you = _you_lines()[i]
    s = _session(ctx, reply=you, history=[("them", "Yeah, go on.")])
    said = _say(s, "Yeah, go on.")
    assert said.rstrip().endswith(you.rsplit(". ", 1)[-1]), said    # the ask is said
    assert script.spoken_count(said) >= script.spoken_count(you) - 2, said   # nothing of it was skipped


# ---------------------------------------------------------------- 7. 3/: Ray hears it on his own test phone first
def test_rays_test_phone_hears_the_new_pitch_and_a_firm_never_does(ctx, monkeypatch, limit):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)

    def call(number, line, test):
        cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, "
                            "consent_source, imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, ?, 1, 'x', "
                            "datetime('now'))", (number, line))
        vid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, "
                            "started_at) VALUES (?, ?, 'sip', 'c1', ?, 'dialing', datetime('now'))",
                            (cid, f"tok-ray-{cid}", test))
        s = CallSession(ctx, vid, llm=lambda system, user: iter(["Okay."]))
        s.opening()
        s.transcript.append({"who": "them", "text": "Yeah, go on."})
        return s
    ray = call("+442079460999", "test", 1)
    assert ray.ray_test_phone() and _coach(ray._notes()) and script.PITCH_EXAMPLES in ray._system()
    firm = call("+442079460123", "landline", 0)          # a firm on the list, a real call: the released note
    assert not firm.ray_test_phone() and not _coach(firm._notes()) and script.PITCH_NOTE in firm._notes()
    assert script.PITCH_EXAMPLES not in firm._system()
    limit("pitch_coach", "robot")                        # 'robot' = robot calls + Ray's own test phone (TESTPHONE-
    assert _coach(ray._notes()) and not _coach(firm._notes())   # SWITCHES 18 Dec), never a firm
    limit("pitch_coach", False)
    assert not _coach(ray._notes())


# ---------------------------------------------------------------- 8. 4/: every proof traces to an approved line
def _norm(x):
    return " ".join(str(x).lower().split())


def test_every_pitch_claim_quotes_a_line_that_is_really_in_its_approved_source():
    src = script.pitch_sources()
    for name, rx, source, quote, _inference in script.PITCH_CLAIMS:
        assert source in src, (name, source)
        assert _norm(quote) in _norm(src[source]), (name, source, quote)
    assert script.RAY_FACTS in src.values() and script.RAY_PROMPT in src.values() and script.wording_approved()


def test_everything_the_pitch_coach_can_say_is_backed():
    texts = script.pitch_texts()
    assert len(texts) >= 30
    for t in texts:
        assert script.unbacked_claims(t) == [], t
    # the notes she gets are built only from these
    for ft in script.PITCH_ANGLES:
        assert script.unbacked_claims(script.pitch_angle(ft)[1]) == []
        assert all(script.unbacked_claims(p) == [] for p in script.next_proofs(ft, set(), most=10))


@pytest.mark.parametrize("invented", [
    "We're NICEIC registered.", "We can be there within the hour.", "We're Gas Safe too.",
    "Same-day response, guaranteed.", "We're the cheapest in London.", "Every job is free to quote.",
    "We've done work for 50 blocks.", "We're TrustMark approved.", "Fully certified fire doors.",
    "We're safe around vulnerable residents."])
def test_an_invented_proof_is_caught(invented):
    assert script.unbacked_claims(invented), invented


def test_the_benefits_we_drew_ourselves_are_flagged_for_ray():
    assert set(script.PITCH_INFERENCES) == {"proof for the landlord", "provable for directors", "Awaab's Law",
                                            "out of hours (schools)"}
    from pathlib import Path
    notes = (Path(__file__).resolve().parents[1] / "NOTES-sarahpitch.md").read_text()
    decisions = notes.split("## OPEN DECISIONS", 1)[1]
    for name, _rx, source, quote, inference in script.PITCH_CLAIMS:
        if inference:
            assert _norm(quote) in _norm(decisions) and _norm(source.split(" (")[0]) in _norm(decisions), name
    assert "safe around vulnerable residents" not in script.PITCH_ANGLES["care_home"][1]   # a claim no fact backs


# ---------------------------------------------------------------- 9. 5/: the ask real people use
def test_her_ask_asks_for_the_address_straight_out_with_what_its_for():
    # 11,400 real calls: 'what's the best email?' / 'what email should we send it to?' got an address 59-60% of the
    # time; 'would you like me to email ...?' 42%; 'I'll send you ...' 36-38%
    ask = script.EMAIL_ASK
    assert ask.endswith("?") and script.asks_email_address(ask) and "send our details to" in ask
    assert len(ask.split()) <= 16
    for note in (script.DECIDER_NOTE, script.COACH_ASK_NOW_NOTE, script.proof_note(["x"], False),
                 script.proof_note(["x"], True)):
        assert note.endswith(ask) and "could we send our details over" not in note.lower(), note
    assert script.proof_note(["x"], True, email_asked=True).endswith("Then stop and let them talk.")


def test_the_examples_ask_for_the_address_not_permission():
    asks = [y for y in _you_lines() if "email" in y.lower() or "details" in y.lower()]
    assert len(asks) >= 4
    for you in asks:
        assert script.asks_email_address(you.rsplit(". ", 1)[-1]), you
        assert not re.search(r"(?i)\b(?:could|can|shall|should) we send\b|\bwould you like\b", you), you
    assert "straight out" in script.PITCH_EXAMPLES


def test_myself_gets_the_address_ask_and_never_twice(ctx):
    s = _session(ctx, history=[("them", "Yeah, sure, Sara."),
                               ("ai", "We're a London repairs firm, CHAS and SafeContractor accredited. Who looks "
                                      "after contractors at your place?"),
                               ("them", "Myself")])
    notes = _coach(s._notes())
    assert notes == [script.DECIDER_NOTE] and script.EMAIL_ASK in notes[0]
    s.transcript += [{"who": "ai", "text": "Oh, perfect. What's the best email to send our details to?"},
                     {"who": "them", "text": "Okay, the home manager signs off new firms."}]
    later = " ".join(s._notes())
    assert script.EMAIL_ASK not in later and "Lead the call" in later   # asked once: never again - she leads on


# ---------------------------------------------------------------- 10. Ray's own test call #20 (20:42 UTC), turn by turn
RAY20 = [
    ("ai", "Hi, it's Sarah from ConstFix, have you got two minutes?",
     "team briefed (Ray): no assistant line; natural opening; interrupted"),
    ("them", "Hello?", None),
    ("ai", "Hi, sorry, it's Sarah from ConstFix.", "opening said again (the caller greeted over it)"),
    ("them", "I said, um-", None),
    ("ai", "Sorry, I didn't quite catch that. What was it you were going to say?", "trimmed"),
    ("them", "I said hello, Sarah", None),
    ("ai", "Hello, sorry about that. Is now an okay time for a quick word about getting ConstFix on your contractors "
           "list?", "trimmed"),
    ("them", "Yeah, sure.", None),                                                                       # T7
    ("ai", "Sure. Brilliant, thanks. So, um, we do repairs and maintenance across London, things like leaks, damp and "
           "doors. Who looks after your contractors at the moment?", "trimmed"),
    ("them", "My self Mino", None),                                                                      # T9
    ("ai", "Sorry, what was that?", "trimmed"),
    ("them", "I look after...", None),                                                                   # T11
    ("ai", "Got it, thanks, so you look after the contractors yourself.", None),
    ("them", "Yes.", None),
    ("ai", "That's really helpful. Um, what's the best email address for your contractor forms, so we can send our "
           "details over?", "trimmed"),                                                                  # T14
    ("them", "We have an agreement", None),
    ("ai", "Mm, okay. Ah, so you've already got an arrangement in place with someone. Fair enough, most places do.",
     "trimmed; interrupted"),
    ("them", "No to what I said. I said, why should I agree with you? You haven't sold me the pitch", None),   # T17
    ("ai", "Okay. Fair point, and sorry for not making the case properly. In short, we're insured with Zurich, CHAS "
           "accredited.", "trimmed; interrupted"),                                                       # T18
    ("them", "I never said you are insured or what. I never even asked you about that.", None),
    ("ai", "Sorry, you're right, I got ahead of myself there. The team will confirm that for you.", "replaced"),
    ("them", "What, what did you say? Repairs of?", None),
    ("ai", "Sorry, I'll be quicker. We do repairs and maintenance across London, leaks, damp, doors and so on.",
     "trimmed; interrupted"),
    ("them", "You already said this.", None),
    ("ai", "Right. Sorry, I'll not go over it again.", None),
    ("them", "What we talking about? You want to be on the contractors list", None),
    ("ai", "Yeah, um, that's right, I'm calling about getting ConstFix on your approved contractors list.", None),
    ("them", "Yeah. So what's the benefits of ConstFix? Why should we choose them?", None),               # T27
]


def _ray20(ctx, monkeypatch, upto, reply="Okay."):
    """Ray's own test phone (the 'test' line row, as live), the call's real turns up to and including index `upto`."""
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES ('+442079460999', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))")
    vid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                        "VALUES (?, ?, 'sip', 'c20', 1, 'dialing', datetime('now'))", (cid, f"tok-ray20-{upto}"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, vid, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s._first = {}
    s.transcript = [{"who": w, "text": t, **({"note": n} if n else {})} for w, t, n in RAY20[:upto + 1]]
    assert s.ray_test_phone() and s._pitch_coach()
    return s


def test_ray20_t7_after_his_yes_the_pitch_comes_before_any_email_ask(ctx, monkeypatch):
    # live: T8 'we do repairs ... Who looks after your contractors?', then T14 the email ask - no pitch ever
    notes = _ray20(ctx, monkeypatch, 7)._notes()
    pitch = [n for n in notes if n.startswith(("Now the pitch", "You've said why you're calling"))]
    assert pitch, notes                                  # her 'sorry?' lines before his yes are not pitch tries
    assert "a London repairs and maintenance firm" in pitch[0] and "hook them" in pitch[0]
    assert pitch[0].index("who we are") < pitch[0].index("approved list") < pitch[0].index("hook them")
    assert script.EMAIL_ASK not in " ".join(notes)


@pytest.mark.parametrize("i", [9, 11])
def test_ray20_t9_t11_myself_gets_who_we_are_and_why_before_the_email_ask(ctx, monkeypatch, i):
    said = RAY20[i][1]
    assert script.decides_myself(said), said             # 'My self Mino' / 'I look after...' (cut off)
    notes = _coach(_ray20(ctx, monkeypatch, i)._notes())
    assert len(notes) == 1 and notes[0].startswith(script.DECIDER_NOTE)
    n = notes[0]
    assert "who we are (a London repairs and maintenance firm" in n and "why it matters to them" in n


@pytest.mark.parametrize("i", [17, 27])
def test_ray20_sell_me_and_why_choose_you_get_one_reason_one_proof_then_the_ask(ctx, monkeypatch, i):
    # live T18: 'we're insured with Zurich, CHAS accredited' (he hadn't asked); T28: 'over thirty thousand jobs ... 24/7'
    said = RAY20[i][1]
    assert script.wants_the_pitch(said), said
    notes = _ray20(ctx, monkeypatch, i)._notes()
    why = [n for n in notes if n.startswith("They want the pitch")]
    assert len(why) == 1, notes
    w = why[0]
    assert "no list of facts or numbers" in w and "One short reason tied to them" in w and "ONE proof" in w
    assert "thirty thousand" not in " ".join(notes) and not [n for n in notes if n.startswith("They asked why us")]
    assert not [n for n in notes if n.startswith("Advertise us")]
    # she asked for the email at T14: the ask now is the list, never the email again
    assert script.LIST_ASK in w and script.EMAIL_ASK not in w


def test_ray20_t27_her_answer_keeps_its_ask(ctx, monkeypatch):
    reply = ("Fair question. Every job gets photos and an itemised invoice, so you can see where the money went. "
             "Would you be happy to add us to your approved list?")
    s = _ray20(ctx, monkeypatch, 27, reply=reply)
    said = " ".join(p for p, _end in s.hear_stream(RAY20[27][1]) if p)
    assert "itemised invoice" in said and said.rstrip().endswith("Would you be happy to add us to your approved list?")
    assert script.spoken_count(said) <= script.TURN_HARD_MAX_WORDS


def test_a_firm_on_the_list_still_gets_the_released_why_us_note(ctx):
    s = _session(ctx, robot=False, history=[("them", "Yeah, go on."), ("ai", "We're a London repairs firm."),
                                             ("them", "So why should we choose you?")])
    notes = s._notes()
    assert [n for n in notes if n.startswith("They asked why us")] and not _coach(notes)


# ---------------------------------------------------------------- 11. Ray's own test call #22 (21:25 UTC): she leads
RAY22 = [
    ("ai", "Hi there, it's Sarah from ConstFix, have you got two minutes?",
     "team briefed (Ray): no assistant line; natural opening"),
    ("them", "I ain't said, uh...", None),
    ("ai", "Sorry, didn't quite catch that, say again?", "trimmed"),
    ("them", "Hello, sir. I have ten minutes", None),                                                         # T3
    ("ai", "Sure. Brilliant, thanks, that's plenty of time. It's just about getting ConstFix on your contractor list, "
           "a London repairs firm. Is now alright to chat?", "trimmed"),
    ("them", "Do you want to talk?", "unsure"),
    ("ai", "Sorry, was that \"do you want to talk\" or something else?", "trimmed; interrupted"),
    ("them", "There was this call about. I don't understand who you are, what you do, anything. I don't understand "
             "why you're calling me.", None),                                                                  # T7
    ("ai", "Okay. I'm sorry, that's a lot of calls to get. We're a London repairs firm. We fix things in blocks of "
           "flats like leaks, damp, doors and electrics.", None),
    ("them", "What else?", None),                                                                              # T9
    ("ai", "Our operatives are all DBS checked, and we're CHAS and SafeContractor accredited. What's the best email "
           "to send our details to, for your approved list?", "trimmed"),
    ("them", "Mm. Did they even say you're gonna get approved?", None),
    ("ai", "Fair question. No, nobody's said we'll get approved, it's just us asking to be considered.",
     "trimmed; interrupted"),
    ("them", "First tell me why I should accept your smart contract, but then we'll think about letting you on, so...",
     None),                                                                                                    # T13
    ("ai", "Fair enough. Um, every job gets before-and-after photos and an itemised invoice. So you can see exactly "
           "what was done and what it cost.", None),
    ("them", "Let's have a conversation first.", None),                                                        # T15
    ("ai", "Got it. Let's have a chat. We've got a 12-month workmanship warranty on everything we do. So you're "
           "covered if anything comes back.", None),
    ("them", "Mm. Interesting.", None),                                                                        # T17
    ("ai", "Happy to chat. Um, is there anything in particular you'd like to know about how we work?", "trimmed"),
    ("them", "Well, I was...", None),
    ("ai", "Mm, okay. Did you want to ask about something in particular?", "trimmed"),
    ("them", "I'm simply interested in telling me more about ConstFix", None),                                 # T21
    ("ai", "Right. Of course. Um, we're a London repairs and maintenance firm, around thirty tradespeople of our own "
           "plus trusted subcontractors, with eight vans.", "trimmed"),
    ("them", "Okay Well, as-", None),
    ("ai", "Did you want to say something about it?", "trimmed"),
    ("them", "I said, \"What else do you do? Tell me everything.\"", None),                                    # T25
    ("ai", "Mm, okay. Sorry, I know that's a lot. We cover pretty much all the day-to-day stuff, leaks, damp and "
           "doors.", "trimmed"),
    ("them", "Yes, I'm just gonna tell you what I'm good in, though. You are not passionate with product.", None),  # T27
]


def _ray22(ctx, monkeypatch, upto, reply="Okay.", extra=()):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    row = ctx.db.one("SELECT id FROM call_consent WHERE number='+442079460999'")
    cid = row["id"] if row else ctx.db.insert(
        "INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, imported_at) "
        "VALUES ('+442079460999', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    _N[0] += 1
    vid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                        "VALUES (?, ?, 'sip', 'c22', 1, 'dialing', datetime('now'))", (cid, f"tok-ray22-{_N[0]}"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, vid, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s._first = {}
    s.transcript = [{"who": w, "text": t, **({"note": n} if n else {})} for w, t, n in RAY22[:upto + 1]]
    s.transcript += [{"who": w, "text": t} for w, t in extra]
    assert s.ray_test_phone() and s._pitch_coach()
    return s


def _hook(i=0):
    return script.pain_hook(None, i)[1]                  # Ray's test-phone row has no firm type: the general hook


def test_ray22_t3_i_have_ten_minutes_is_a_yes_and_gets_the_pitch_that_leads():
    assert script.clear_yes("Hello, sir. I have ten minutes") and script.clear_yes("I've got ten minutes, go on")


def test_ray22_t3_the_pitch_leads_with_a_hook(ctx, monkeypatch):
    notes = _ray22(ctx, monkeypatch, 3)._notes()
    pitch = [n for n in notes if n.startswith("Now the pitch")]
    assert pitch and _hook() in pitch[0] and "you lead the call" in pitch[0]
    assert not [n for n in notes if "haven't clearly said now's a good time" in n]   # live T4: the time asked again


@pytest.mark.parametrize("i", [7, 9, 15, 17, 21, 25])
def test_ray22_each_turn_he_engaged_gets_a_hook_not_one_more_flat_fact(ctx, monkeypatch, i):
    # live: T8 what we do, T10 DBS+CHAS, T16 warranty, T22 30 trades + 8 vans, T26 trades - one flat fact a turn
    notes = _ray22(ctx, monkeypatch, i)._notes()
    lead = [n for n in _coach(notes) if n.startswith(("Now the pitch", "You've said why", "Lead the call"))]
    assert len(lead) == 1, (RAY22[i][1], notes)
    assert _hook() in lead[0] or _hook(1) in lead[0]
    assert not [n for n in notes if n.startswith("Advertise us")]


@pytest.mark.parametrize("i", [13, 27])
def test_ray22_why_accept_you_and_not_passionate_get_the_pitch(ctx, monkeypatch, i):
    assert script.wants_the_pitch(RAY22[i][1])
    why = [n for n in _ray22(ctx, monkeypatch, i)._notes() if n.startswith("They want the pitch")]
    assert len(why) == 1 and "no list of facts or numbers" in why[0]


def test_ray22_when_he_answers_her_hook_she_ties_one_proof_to_it_then_the_ask(ctx, monkeypatch):
    s = _ray22(ctx, monkeypatch, 3, extra=[
        ("ai", "We're a London repairs and maintenance firm, after a spot on your approved list. " + _hook()),
        ("them", "To be honest they never report back, I'm always chasing them.")])
    tie = [n for n in s._notes() if n.startswith("They've told you about their problem")]
    assert len(tie) == 1 and "a short report" in tie[0] and tie[0].endswith(f"{script.EMAIL_ASK} Under 30 words, never a list.")
    happy = _ray22(ctx, monkeypatch, 3, extra=[("ai", "We're a London repairs firm. " + _hook()),
                                               ("them", "They're fine, no complaints really.")])._notes()
    t2 = [n for n in happy if n.startswith("They've told you about their problem")]
    assert t2 and "24/7" in t2[0]                           # a happy answer: the backup proof (out of hours)


def test_ray22_the_hook_turn_keeps_its_question(ctx, monkeypatch):
    reply = ("Lovely. We're a London repairs and maintenance firm, after a spot on your approved list. "
             "How do you find your current contractors on turning up and reporting back?")
    s = _ray22(ctx, monkeypatch, 3, reply=reply)
    said = " ".join(p for p, _end in s.hear_stream(RAY22[3][1]) if p)
    assert said.rstrip().endswith("on turning up and reporting back?") and "approved list" in said, said


def test_the_hooks_are_about_them_and_claim_nothing_about_us():
    for ft in list(script.PAIN_HOOKS) + [None]:
        for i in (0, 1):
            pain, q = script.pain_hook(ft, i)
            assert script.is_hook_question(q) and q.endswith("?"), q
            assert not re.search(r"(?i)\b(?:we|we're|our|us|constfix)\b", pain + " " + q), (pain, q)
            assert len(q.split()) <= 14, q
    assert set(script.PAIN_HOOKS) == set(script.PITCH_ANGLES)
    for rx, keys in script.PAIN_PROOFS:                   # every proof a tie can use is a backed PROOFS line
        for k in keys:
            fact = dict((p[0], p[2]) for p in script.PROOFS)[k]
            assert script.unbacked_claims(fact) == [], fact


# ---------------------------------------------------------------- 12. ray22-2: she never hands the call back
@pytest.mark.parametrize("line", [
    "Um, is there anything in particular you'd like to know about how we work?",          # T18
    "Did you want to ask about something in particular?",                                 # T20
    "What would you like to know?",                                                       # T28
    "Do you have any questions for me?", "What else can I tell you?", "Where would you like me to start?",
    "Is there anything you want to ask?"])
def test_a_hand_back_is_spotted(line):
    assert script.hands_back(line), line


@pytest.mark.parametrize("line", [
    "What's the best email to send our details to, for your approved list?",
    "How do you find your current lot on turning up and reporting back?",
    "Did you want to say something about it?",               # T24 after he was cut off: an invitation, not a hand-back
    "Would you be happy to add us to your approved list?", "Sorry, go on.", "What tends to go wrong with contractors?"])
def test_leading_lines_are_not_hand_backs(line):
    assert not script.hands_back(line), line


def test_ray22_t28_the_hand_back_question_is_never_said(ctx, monkeypatch):
    reply = ("Sure. That makes sense, um, I'll stop the sales patter. We're open 24/7, Christmas and bank holidays "
             "included, with no holiday surcharge. What would you like to know?")
    s = _ray22(ctx, monkeypatch, 27, reply=reply)
    said = " ".join(p for p, _end in s.hear_stream(RAY22[27][1]) if p)
    assert "24/7" in said and "would you like to know" not in said, said


def test_ray22_t18_a_turn_that_only_hands_back_leads_instead(ctx, monkeypatch):
    prompts = []
    s = _ray22(ctx, monkeypatch, 17, reply=["Happy to chat. Um, is there anything in particular you'd like to know "
                                            "about how we work?",
                                            "How do you find your current contractors on turning up and reporting "
                                            "back?"])
    inner = s.llm
    s.llm = lambda system, user: (prompts.append(user), inner(system, user))[1]
    said = " ".join(p for p, _end in s.hear_stream(RAY22[17][1]) if p)
    assert "like to know" not in said and said.rstrip().endswith("turning up and reporting back?"), said
    assert any("Lead the call - never hand it back" in u for u in prompts)


def test_a_firm_call_never_hands_back_either(ctx):
    s = _session(ctx, robot=False, reply="Right, we do repairs across London. What would you like to know?",
                 history=[("them", "Yeah, go on."), ("ai", "We're a London repairs firm."), ("them", "Okay, and?")])
    said = _say(s, "Okay, and?")
    assert "would you like to know" not in said and "repairs across London" in said, said


# ---------------------------------------------------------------- 13. 9/: concrete and easy to follow (0 won since #266:
# 'vague on areas and trades', 'pitch is a bit scattered and vague on details', 'muddled answers, no straight reply')
@pytest.mark.parametrize("q, topic", [
    ("Where do you actually cover, is it all of London or just central?", "areas"),     # block manager robots
    ("What's your coverage, inside the M25 or central only?", "areas"),                  # FM robots
    ("Do you cover Kent?", "areas"),
    ("What trades have you got in-house, and what do you sub out?", "trades"),
    ("I said, \"What else do you do? Tell me everything.\"", "trades")])                 # Ray's #22 T25
def test_asked_where_or_what_she_gets_the_whole_answer_in_one_clean_sentence(q, topic):
    n = script.straight_note(q)
    assert n and n.startswith("Answer straight")
    assert (script.AREAS_ANSWER if topic == "areas" else script.TRADES_ANSWER) in n
    assert "nothing vague and no list of other facts" in n


def test_the_straight_answers_are_complete_and_backed():
    assert all(c in script.AREAS_ANSWER for c in ("all London boroughs", "Hertfordshire", "Essex", "Kent", "Surrey",
                                                   "Sussex", "Berkshire", "Buckinghamshire", "Bedfordshire"))
    assert "except gas and boilers" in script.TRADES_ANSWER and script.TRADES_ANSWER.count(",") >= 4
    for t in (script.AREAS_ANSWER, script.TRADES_ANSWER):
        assert script.unbacked_claims(t) == [] and t in script.pitch_texts()
    assert script.straight_note("Do you cover weekends?") is None and script.straight_note("Okay.") is None


def test_the_straight_answer_replaces_the_vaguer_note_on_the_same_topic(ctx):
    s = _session(ctx, history=PITCHED + [("them", "What trades have you got in-house, and what do you sub out?")])
    notes = s._notes()
    assert [n for n in notes if n.startswith("Answer straight")]
    assert not [n for n in notes if n.startswith("They raised the work we do")]     # 'two or three examples' gone
    assert [n for n in notes if n.startswith("They raised who does the work")]      # in-house vs subs still answered


def test_asked_what_trades_the_whole_list_is_said_but_elsewhere_still_three(ctx):
    reply = ("We do pretty much every repair and maintenance trade except gas and boilers: plumbing, electrics, "
             "carpentry, roofing, damp and mould, decorating.")
    s = _session(ctx, reply=reply, history=PITCHED + [("them", "What trades do you cover?")])
    said = _say(s, "What trades do you cover?")
    assert "decorating" in said and "roofing" in said, said
    other = _session(ctx, reply="Sure. We do plumbing, electrics, carpentry, roofing, damp and mould, decorating.",
                     history=PITCHED + [("them", "Right, okay then.")])
    assert "decorating" not in _say(other, "Right, okay then.")                      # SARAH-STYLE's rule elsewhere


def test_a_coach_turn_carries_no_scattered_extra_fact(ctx, limit):
    s = _session(ctx, history=[("them", "Yeah, go on."),
                               ("ai", "We're a London repairs firm. Who looks after contractors there?"),
                               ("them", "I'm the one who decides, and we've had a lot of leaks lately.")])
    s._month = lambda: 12                                # the winter line exists in December, and 'leaks' fits it
    notes = s._notes()
    assert [n for n in notes if n.startswith(script.DECIDER_NOTE)]       # a one-focus turn: the ask
    assert not [n for n in notes if n.startswith("If it fits here, you may say this once")]
    limit("pitch_coach", False)
    assert [n for n in s._notes() if n.startswith("If it fits here, you may say this once")]   # coach off: as before


@pytest.mark.parametrize("ft", sorted(script.PAIN_HOOKS))
def test_each_robot_buyers_private_worry_gets_an_honest_proof_she_can_give(ft):
    # the game: a buyer says yes at 70+ openness, raised by clear, honest, relevant answers to what they care about;
    # their private worry comes out when she asks how things are going (her hook) - the tie must answer it honestly
    kb = __import__("leadbot.voice.robot_knowledge", fromlist=["load"]).load()
    for c in kb["firm_types"][ft]["hidden_concerns"]:
        proofs = script.pain_proofs(c["concern"], ft, set())
        assert proofs, c["concern"]
        for p in proofs:
            assert script.unbacked_claims(p) == [], p
            assert not re.search(r"(?i)\bwithin\b|\bsame[- ]day\b|\bguarantee|\bcertif|\bcompliant\b", p), p
    worries = {c["concern"]: script.pain_proofs(c["concern"], ft, set()) for c in kb["firm_types"][ft]["hidden_concerns"]}
    if ft == "block_manager":
        assert any("Fixflo" in p for p in worries["I'm a person down and can't chase contractors for updates."])
        assert any("itemised invoice" in p for p in
                   worries["Leaseholders query every invoice; I need proof of what was actually done."])


# ---------------------------------------------------------------- 14. teach-2: 'What's this about?' gets the reason
RAY23 = [
    ("ai", "Hi, it's Sarah from ConstFix, have you got two minutes?",
     "team briefed (Ray): no assistant line; natural opening; interrupted"),
    ("ai", "Hi, sorry, it's Sarah from ConstFix.", "opening said again (the caller greeted over it)"),
    ("them", "Hi, Sarah", None),
    ("ai", "Sure. Hi. Um, is now alright for a quick two minutes?", "trimmed"),
    ("them", "Yeah, sure. What is this call about?", None),                                                   # T4
    ("ai", "Got it. So we're a London repairs and maintenance firm. How does that work on your side?", "trimmed"),
    ("them", "What do you mean?", None),
    ("ai", "No worries. Um, we fix things in blocks of flats: leaks, damp, doors, electrics, that kind of thing, for "
           "managing agents.", "trimmed"),
    ("them", "Okay.", None),
    ("ai", "Mm, okay. So I'm calling to see about getting us on your approved contractor list. Who would be the best "
           "person to look at that?", "trimmed"),
    ("them", "Me.", None),
    ("ai", "Great, um, so you're the one who decides. What's the best email address to send our details to?",
     "trimmed; interrupted"),
    ("them", "Yeah, this Saturday, we'll see", None),
    ("ai", "Ah, fair enough, no rush at all. For when your usual lot can't get out?", "trimmed"),
    ("them", "What did you mean?", None),
    ("ai", "Sorry, I was rambling there. We're a backup for when your usual lot can't get out. So you've got someone on "
           "the list when it's needed.", "trimmed"),
    ("them", "What did he say?", "unsure"),
    ("ai", "Sorry, what was that you said there?", "trimmed"),
    ("them", "No, I didn't understand. What did you say?", None),
    ("ai", "Right, thanks. So, we're CHAS and SafeContractor accredited, and all our operatives are DBS checked. Would "
           "you be open to adding us to your list?", "trimmed; interrupted"),
    ("them", "Why did you tank me?", None),
    ("ai", "Sorry, that came out wrong, I didn't mean to take up your time.", "trimmed"),
    ("them", "What did you take out my time for?", None),
    ("ai", "You're the one who decides, so I'll keep it short.", "trimmed"),
    ("them", "Okay.", None),
    ("ai", "Mm, okay. Sorry, I think I've been muddling things up, and that's on me. Shall I just send our details over "
           "so you can have a look when you're free?", "trimmed"),
    ("them", "I don't even know what the call is about.", None),                                               # T26
]


def _ray23(ctx, monkeypatch, upto, reply="Okay."):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "020 7946 0999")
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    row = ctx.db.one("SELECT id FROM call_consent WHERE number='+442079460999'")
    cid = row["id"] if row else ctx.db.insert(
        "INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, imported_at) "
        "VALUES ('+442079460999', 'Ray (test phone)', 'ok', 1, 'test', 1, 'x', datetime('now'))")
    _N[0] += 1
    vid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                        "VALUES (?, ?, 'sip', 'c23', 1, 'dialing', datetime('now'))", (cid, f"tok-ray23-{_N[0]}"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, vid, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s._first = {}
    s.transcript = [{"who": w, "text": t, **({"note": n} if n else {})} for w, t, n in RAY23[:upto + 1]]
    return s


@pytest.mark.parametrize("said", ["What's this about?", "Yeah, sure. What is this call about?", "What's it regarding?",
                                  "I don't even know what the call is about.", "Why are you calling me?",
                                  "What are you calling about?", "Hello? What's this about?"])
def test_the_reason_question_is_spotted(said):
    assert script.asks_reason(said)


@pytest.mark.parametrize("said", ["Sorry, who?", "What about the leak?", "Who looks after contractors?", "What?"])
def test_other_questions_are_not_the_reason_question(said):
    assert not script.asks_reason(said)


def test_robot_whats_this_about_gets_the_reason_not_her_name_and_two_minutes_again(ctx):
    # robot calls #272 T3 ... #326 T5 (19 times): 'It's Sarah from ConstFix, ... Have you got two minutes?' again
    reply = ("I'm calling to get ConstFix, a London repairs and maintenance firm, on your approved contractor list. "
             "How do you find your current lot on turning up and reporting back?")
    s = _session(ctx, reply=reply)
    said, _ = s.hear("What's this about?")
    assert "approved contractor list" in said and "two minutes" not in said and "It's Sarah" not in said, said
    assert s.transcript[-1].get("note") != "asked who is calling (briefed): name + ConstFix"


def test_a_firm_call_keeps_its_who_line_until_the_switch_is_flipped(ctx, limit):
    s = _session(ctx, robot=False, reply="I'm calling to get ConstFix on your approved contractor list.")
    said, _ = s.hear("What's this about?")
    assert said.startswith("It's Sarah from ConstFix")                     # as released
    limit("reason_answer", True)
    s2 = _session(ctx, robot=False, reply="I'm calling to get ConstFix on your approved contractor list.")
    assert "approved contractor list" in s2.hear("What's this about?")[0]


def test_an_unbriefed_answerer_still_hears_what_she_is_first(ctx, limit):
    limit("reason_answer", True)
    data = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
            "020 7946 0777,Block management,Oakfield Unbriefed Ltd,property manager,yes,no\n")
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", data.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent WHERE company='Oakfield Unbriefed Ltd'")["id"]
    vid = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                        "(?,?,?,?,datetime('now'))", (cid, "tok-unbriefed-1", "sip", "dialing"))
    s = CallSession(ctx, vid, llm=lambda system, user: iter(["I'm calling about your contractor list."]))
    s.opening()
    assert not s.briefed()
    said, _ = s.hear("What's this about?")
    assert said.startswith(script.unbriefed_line()), said                  # the hard line: what she is, up front


@pytest.mark.parametrize("i", [4, 26])
def test_ray23_what_is_this_call_about_gets_the_reason_first(ctx, monkeypatch, i):
    notes = _ray23(ctx, monkeypatch, i)._notes()
    r = [n for n in notes if n.startswith("They asked what this call is about")]
    assert len(r) == 1, notes
    assert "FIRST sentence is the reason" in r[0] and "11 to 22 words" in r[0] and "approved contractor list" in r[0]
    assert "Never your name again" in r[0] and "never ask for two minutes again" in r[0]
    assert not [n for n in notes if n.startswith(("Now the pitch", "You've said why", "Lead the call"))]  # one focus


def test_ray23_t4_her_reply_drops_a_time_ask_and_her_name(ctx, monkeypatch):
    reply = ("Hi, it's Sarah from ConstFix. Have you got two minutes? I'm calling to get ConstFix on your approved "
             "contractor list.")
    s = _ray23(ctx, monkeypatch, 3, reply=reply)
    said = " ".join(p for p, _end in s.hear_stream(RAY23[4][1]) if p)
    assert "two minutes" not in said and "approved contractor list" in said and "It's Sarah" not in said, said


def test_who_and_what_together_gets_who_then_the_reason():
    n = script.reason_note("Who's this and what's it about?")
    assert "'Sarah from ConstFix' in a few words" in n and "Never your name again" not in n


def test_rays_seasonal_line_is_still_offered_once_after_the_pitch(ctx):
    # the lead (0208, test_seasonal): 9/ keeps the pitch / hook / why-us turns to one focus, but Ray's approved seasonal
    # line must still be offered once - on the next turn where it fits (a straight answer, a tie), as the proof
    s = _session(ctx, history=PITCHED + [("them", "What sort of work do you do?")])
    s._month = lambda: 12
    notes = s._notes()
    assert [n for n in notes if n.startswith("Answer straight")]
    assert [n for n in notes if n.startswith("If it fits here, you may say this once")]
    assert script.SEASONAL_AS_PROOF in notes
