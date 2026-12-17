"""SIM 17 Dec: `leadbot voice.simulate --report` - Sarah's real session against scripted callers, text only, on a
throwaway database (one made-up row); the live database only gets the run guard (and, live, the model's spend)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy" / "updater"))

from leadbot.voice import simulate as sim                          # noqa: E402
from leadbot.voice import script                                   # noqa: E402


def _stand_in(replies=None):
    """A stand-in model: the opening task gets a natural opening, every turn the next scripted reply."""
    replies = list(replies or [])
    seen = []

    def llm(system, user):
        seen.append((system, user))
        if "Say your opening now" in user:
            return "Hi, it's Sarah from ConstFix, have you got two minutes?"
        return replies.pop(0) if replies else "Oh, lovely. Which team looks after contractors there?"
    llm.seen = seen
    return llm


def test_a_persona_runs_through_the_real_session_and_shows_the_code_paths(ctx):
    llm = _stand_in()
    out = sim.report(ctx, "test1", llm=llm)
    assert "== voice.simulate: 1 scripted call(s)" in out
    assert "THEM (picks up): Hello?" in out
    assert "SARAH [opening, natural]: Hi, it's Sarah from ConstFix, have you got two minutes?" in out
    assert "THEM: Are you a robot?" in out
    assert script.AI_DISCLOSURE in out and "[asked if a person: AI disclosed]" in out   # the code path, not the model
    assert "TOTAL: model calls" in out


def test_gas_price_and_recording_go_through_their_code_paths_and_checks(ctx):
    llm = _stand_in(["Yes, go on.", "Our call-out is £120 + VAT.", "Sure."])
    out = sim.report(ctx, "tests", llm=llm)
    assert script.GAS_LINE in out                                   # caller asked about gas -> Ray's line, in code
    assert "replaced (price)" in out                                # a price from the model is replaced
    assert script.RECORDING_NO in out                               # 'is this call recorded?' -> the truth, in code


def test_the_live_database_holds_no_call_row_and_no_made_up_firm(ctx):
    from leadbot.voice import calls
    calls.ensure(ctx.db)
    before_calls = ctx.db.scalar("SELECT COUNT(*) FROM voice_calls")
    before_rows = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    sim.report(ctx, "managers", llm=_stand_in())
    assert ctx.db.scalar("SELECT COUNT(*) FROM voice_calls") == before_calls
    assert ctx.db.scalar("SELECT COUNT(*) FROM call_consent") == before_rows
    assert ctx.db.kv_get(sim.KV_LAST)                               # only the run guard


def test_one_live_run_per_15_minutes(ctx):
    ctx.db.kv_set(sim.KV_LAST, "1000")
    out = sim.report(ctx, "all", now=1000 + 60)                     # no llm given -> the live path, guarded first
    assert "next run allowed" in out


def test_the_model_call_cap_stops_cleanly_and_says_so(ctx):
    out = sim.report(ctx, "all", cap=3, llm=_stand_in())
    assert "model calls 3 (cap 3)" in out
    assert "skipped (model-call cap 3 reached)" in out or "model-call cap reached" in out


def test_unknown_persona_is_refused_without_a_model_call(ctx):
    llm = _stand_in()
    assert "unknown persona" in sim.report(ctx, "nobody", llm=llm) and not llm.seen


def test_talking_over_her_is_noted_like_a_real_barge_in(ctx):
    out = sim.report(ctx, "test2", llm=_stand_in())
    assert "(they talk over her)" in out


def test_the_diag_channel_allows_it_with_its_flags_only():
    import core
    assert core.parse_request("leadbot voice.simulate --report --persona tests --max-calls 40\n")
    for bad in ("leadbot voice.simulate --report --persona everyone\n",
                "leadbot voice.simulate --report --max-calls 500\n",
                "leadbot voice.simulate --report --dial\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


def test_every_persona_key_is_allowed_on_the_diag_channel():
    import core
    allowed = core.MODULES["voice.simulate"]["flags"]["--persona"][1]
    assert set(sim.PERSONAS) | set(sim.GROUPS) == set(allowed)


def test_the_receptionist_no_longer_gets_the_full_assistant_line(ctx):
    """SIM's first finding: 'I don't know who does contractors... try the general inbox' recited UNBRIEFED_LINE."""
    out = sim.report(ctx, "receptionist", llm=_stand_in())
    assert script.UNBRIEFED_LINE not in out and "automated assistant said" not in out
