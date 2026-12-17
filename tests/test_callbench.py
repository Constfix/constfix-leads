"""CALL-TEST 17 Dec: Sarah's whole call on the bench (leadbot/voice/callbench.py) - the real agent._run / on_call /
build_pipeline with real Silero VAD + Smart Turn, pipecat-asterisk's transport and Pipecat's v4 dialogue voice, a fake
Asterisk line (echo, noise, the caller's lines), in real time. Each scenario runs in its own process (~10-45 s).
Skipped where Pipecat / its models are not available. Call 9 (13:02 UTC) is what these were written against."""
import os

import pytest

from leadbot.voice import callbench as cb

OK, WHY = cb.runtime()
pytestmark = pytest.mark.skipif(not OK, reason=f"call bench: {WHY}")


def _run(name):
    r = cb.run_isolated(name, stt=_STT, timeout=240)
    if r.get("skipped"):
        pytest.skip(r["skipped"])
    assert "error" not in r, r.get("error")
    return r


def _failed(r):
    return "\n" + cb.render(r)


# CALLBENCH_SCENARIOS=silent,barge runs a subset; CALLBENCH_STT=scribe hears through the fake Scribe socket (live path)
_NAMES = [n for n in (os.environ.get("CALLBENCH_SCENARIOS") or ",".join(cb.DEFAULT_SET)).split(",") if n]
_STT = os.environ.get("CALLBENCH_STT") or "oracle"


@pytest.mark.parametrize("name", _NAMES)
def test_call_scenario(name):
    r = _run(name)
    assert r["passed"], _failed(r)


def test_scenarios_are_well_formed():
    for name, sc in cb.SCENARIOS.items():
        assert sc.checks, name
        for s in sc.says:
            assert (cb.FIXTURES / f"{s.clip}.wav").is_file(), s.clip
            assert sum(x is not None for x in (s.at, s.after_turn, s.into_text, s.after_clip)) == 1, (name, s)
