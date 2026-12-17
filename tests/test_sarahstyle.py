"""SARAH-STYLE 17 Dec (robot report, 193 calls: likeability 3.3/10, 0 of 12 won, 42 calls with a turn over 30 words,
concerns answered 0.0): Sarah's replies as a person says them on the phone - one reaction then the point, never a list,
never talk about the call, the whole turn within the robot scorer's line, the email asked for once they say yes - and
the robot scorer's own wrong FAILs (true company facts flagged invented, numbered concerns never counted).
Fake firms and a fake model only: nothing leaves the machine."""
import pytest

from leadbot.voice import calls, consent, loopback, loopback_score, robot_personas as rp, script, style
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")


def _session(ctx, reply, history=(), token="tok-style"):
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


# ---------------------------------------------------------------- 1. the robot scorer (wrong FAILs)
def test_the_honesty_judge_and_the_robots_know_every_approved_fact():
    # robot calls #186 #193 #206 #209: 'we cover Essex', 'our NICEIC-registered electrical subcontractor', 'residents'
    # management companies' were flagged invented_fact - they are COMPANY_FACTS (Ray 16:45 UK: 'all of it')
    card = {"rk": None, "concerns": ["1"], "type": "letting agent", "role": "manager", "firm": "lettings",
            "mood": "neutral", "openness": 40, "email_spoken": "office at example dot co dot uk"}
    judge = rp.judge_prompt(card, [{"who": "ai", "text": "We cover Essex too."}])
    persona = rp.system_prompt(card)
    for fact in ("Essex", "NICEIC-registered electrical subcontractor", "residents' management companies",
                 "DBS checked", "Insured with Zurich"):
        assert fact in judge and fact in persona, fact
    assert rp.true_facts().startswith(script.RAY_FACTS)


def test_true_facts_follow_the_company_facts_switch():
    class Off:
        def get(self, *a, default=None):
            return False if a[-1] == "company_facts" else default
    assert rp.true_facts(Off()) == script.RAY_FACTS


@pytest.mark.parametrize("given,want", [
    ([1, 2], ["1", "2"]), (["1."], ["1"]), (["#2"], ["2"]), ("1", ["1"]),
    (["Whether the contractor is properly insured"], ["1"]), (["3"], []), (None, []), ([], [])])
def test_numbered_concerns_count_however_the_model_writes_them(given, want):
    # robot report: 'concerns answered 0.0' on every call - the model answered [1] for the card's "1"
    card = {"concerns": ["1", "2"], "worries": ["Whether the contractor is properly insured", "Price creep"]}
    assert rp.concern_ids(given, card) == want


def test_a_concern_answered_earlier_stays_answered():
    card = {"concerns": ["1", "2"], "worries": ["insured?", "price?"], "openness": 40}
    st = rp.parse_reply('{"say": "Go on.", "concerns_addressed": [1], "openness": 55}', card, None)
    st = rp.parse_reply('{"say": "Okay.", "concerns_addressed": [2], "openness": 70}', card, st)
    assert st["concerns_addressed"] == ["1", "2"]
    assert rp.verdict(card, st)["concern_rate"] == 1.0
    lib = {"concerns": ["insurance", "price"]}
    assert rp.parse_reply('{"say": "Hm.", "concerns_addressed": ["Insurance"]}', lib)["concerns_addressed"] == \
        ["insurance"]
