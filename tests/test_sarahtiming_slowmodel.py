"""SARAH-TIMING 18 Dec (robot calls #355-#363, Sarah on Opus 5.5 at low effort): the model's first words came 1.4-2.0
s after the request (Haiku 0.6-0.8 s), so her real answer came ~2-2.5 s after the caller stopped - people answer in
0.7 s (median; 0.62 s before a reaction word like 'Okay.'). While a slow model thinks, the gap's acknowledgement is due
at ack_slow_at_s (0.8 s) instead of ack_at_s (1.2 s); a fast model keeps 1.2 s. Fake data only."""
import inspect
from types import SimpleNamespace as NS

from leadbot.voice import agent



def due(vm, nat=None):
    b = NS(session=NS(llm=vm), ack_at=1.2, nat=nat or {})
    b.model_slow = lambda: agent.TurnBridge.model_slow(b)
    return agent.TurnBridge.ack_due_s(b), agent.TurnBridge.model_slow(b)


def test_a_model_that_always_thinks_gets_the_sooner_acknowledgement():
    opus = NS(llm=NS(always_thinks=True), switched=None, stats=[])
    assert due(opus) == (0.8, True)
    handed = NS(llm=NS(always_thinks=True), switched="cut at max_tokens", stats=[])
    assert due(handed) == (1.2, False)                    # the backup (Haiku) answers now: as before


def test_a_fast_model_keeps_the_usual_time_and_a_measured_slow_one_does_not():
    haiku = NS(llm=NS(always_thinks=False), switched=None, stats=[{"ttft_ms": 650}, {"ttft_ms": 720}])
    assert due(haiku) == (1.2, False)
    slow = NS(llm=NS(always_thinks=False), switched=None,
              stats=[{"ttft_ms": 600}, {"ttft_ms": 1800}, {"ttft_ms": 1900}, {"ttft_ms": 2000}])
    assert due(slow) == (0.8, True)                       # the last 3 answers: median 1.9 s
    assert due(NS(llm=NS(), stats=[{"ttft_ms": 1900}]))[1] is False   # one answer is not enough to judge


def test_the_setting_is_clamped_and_never_later_than_the_usual_time():
    opus = NS(llm=NS(always_thinks=True), switched=None, stats=[])
    assert due(opus, {"ack_slow_at_s": 0.6})[0] == 0.6
    assert due(opus, {"ack_slow_at_s": 0.1})[0] == 0.5
    assert due(opus, {"ack_slow_at_s": 3})[0] == 1.2      # never later than ack_at_s


def test_the_gap_filler_uses_it():
    src = inspect.getsource(agent.build_pipeline)
    assert 'bridge.ack_due_s() if hasattr(bridge, "ack_due_s")' in src
