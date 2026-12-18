"""BRAIN 18 Dec (Ray 00:04 'change to the best model'): Sarah's words come from Claude Opus 5.5 (voice.model); the
robots' own callers and judges stay on Haiku (voice.loopback.robot_model); the spend tracker prices each model as it
is (platform.claude.com, 18 Dec 2026), so the monthly AI cap and the robot day budget stay true. Fake data only."""
import yaml

from leadbot import llm
from leadbot.voice import loopback as lb


def test_each_model_is_priced_as_it_is():
    assert llm.prices("anthropic", "claude-opus-5-5") == (4.0, 20.0)
    assert llm.prices("anthropic", "claude-sonnet-5-5") == (2.0, 10.0)
    assert llm.prices("anthropic", "claude-fable-5-2") == (8.0, 40.0)
    assert llm.prices("anthropic", "claude-haiku-5-5") == (1.0, 5.0)        # kept conservative, as before
    assert llm.prices("anthropic", None) == (1.0, 5.0) and llm.prices("openai", "x") == (0.25, 2.0)


def test_live_settings_opus_for_sarah_haiku_for_the_robots():
    v = yaml.safe_load(open("config/limits.yaml"))["voice"]
    assert v["model"] == "claude-sonnet-5-5" and v["loopback"]["robot_model"] == "claude-haiku-5-5"  # LEAD 18 Dec: Sonnet live (Ray)


def test_robot_callers_and_judges_use_the_robot_model(ctx):
    c = lb.cfg(ctx)
    m = lb._llm(ctx, str(c.get("robot_model") or "").strip() or None)
    assert m.model == "claude-haiku-5-5"


def test_a_spend_row_uses_the_models_price(ctx):
    class Resp:
        status_code = 200

        def json(self):
            return {"content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 1_000_000,
                                                                           "output_tokens": 0}}

    class Client:
        def post(self, *a, **k):
            return Resp()
    m = llm.LLM("anthropic", "k", "claude-opus-5-5", db=ctx.db, client=Client())
    m.complete("s", "u", purpose="t")
    assert abs(ctx.db.scalar("SELECT cost_usd FROM spend WHERE note='t'") - 4.0) < 1e-6
