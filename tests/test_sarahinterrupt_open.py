"""SARAH-INTERRUPT 18 Dec, lesson 6: on a silent line she opens before the callee's own 'Hello?'.

Ray's test calls #20 (20:42 UTC) and #23 (01:22): he picks up and says nothing, then 'Hello?' ~1.8-2.0 s in - just as
she opened into the silence (open_wait_s 1.7 s + the voice; #20: first word 1803 ms after the line opened). Her
opening was cut at 'Hi, it's', then 'Hi, sorry, it's Sarah from ConstFix.', then 'Hi Sarah' - two extra exchanges at
the start of every such call. Robot #295 ('silent' persona): first audio 2.07 s after pick-up. Real calls (lead /
SARAH-TEACH): the person who answers speaks first in 79% of calls, early; one who hasn't by ~1 s is waiting for the
caller. With limits voice.open_early on ('robot' = robot calls + Ray's own test phone, never a firm yet), a silent line gets
the opening after open_early_s (1.1 s). A voice starting on the line still holds her, and a callee who spoke first is
answered as before (greet_pause_s, SARAH-TIMING's). Fake data only."""
import pytest
import yaml

from leadbot.voice import agent, calls, consent, loopback
from leadbot.voice import session as S


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def switch(monkeypatch):
    real = S._vlimit

    def setter(value):
        monkeypatch.setattr(S, "_vlimit", lambda ctx, key, default:
                            value if key == "open_early" else real(ctx, key, default))
    return setter


def _bridge(ctx, clk, robot=False, cfg=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946099{n}",))
    tok = (loopback.TOKEN_PREFIX if robot else "tokopen") + f"{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0, **(cfg or {})})
    b.defer = lambda fn: None
    clk.t = 100.0
    b.media_started()
    return b


def _opens_at(b, clk, step=0.05, until=3.0, loud=()):
    """Silence on the line (except frames 'loud' at those times): when does open_due() first say yes (s after
    MEDIA_START)?"""
    t0 = clk.t
    while clk.t - t0 <= until:
        if any(a <= clk.t - t0 < z for a, z in loud):
            b.audio_in(-25.0)
        else:
            b.audio_in(-70.0)
        if b.open_due():
            return round(clk.t - t0, 2)
        clk.t += step
    return None


def test_ray_calls_20_and_23_a_silent_line_gets_her_opening_before_their_hello(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    at = _opens_at(b, clk)
    assert at is not None and abs(at - agent.OPEN_EARLY_S) <= 0.06 and b.open_reason == "silence"
    assert b.opening_metrics().get("open_early") is True
    assert agent.OPEN_EARLY_S + 0.1 + agent.LINE_DELAY_S < 1.8   # heard before Ray's 'Hello?' (~1.8-2.0 s)


def test_before_she_waited_until_they_said_hello():
    assert agent.OPEN_WAIT_S >= 1.7                      # the old wait, still the default on real calls


def test_robot_only_with_robot_and_off_keeps_the_old_wait(ctx, switch):
    switch("robot")                                      # lesson 9: the live file has it off; 'robot' still works
    clk = Clock()
    real = _bridge(ctx, clk)                             # a firm's call: 'robot' = robot calls + Ray's test phone
    assert abs(_opens_at(real, clk) - agent.OPEN_WAIT_S) <= 0.06
    clk2 = Clock()
    robot = _bridge(ctx, clk2, robot=True)
    assert abs(_opens_at(robot, clk2) - agent.OPEN_EARLY_S) <= 0.06
    switch(False)
    clk3 = Clock()
    off = _bridge(ctx, clk3, robot=True)
    assert abs(_opens_at(off, clk3) - agent.OPEN_WAIT_S) <= 0.06


def test_a_voice_starting_still_holds_her_and_a_callee_who_spoke_is_answered_as_before(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk)
    at = _opens_at(b, clk, loud=((0.95, 1.2),))         # their 'Hello?' starting just before her slot
    assert at is not None and at >= 1.2 + agent.ONSET_HOLD_S - 0.06    # held while it may be a voice
    clk2 = Clock()
    b2 = _bridge(ctx, clk2)
    clk2.t = 100.4
    b2.vad_started()
    assert b2.open_due() is False                        # they are talking: never over them
    clk2.t = 100.9
    b2.vad_stopped()
    assert b2.open_due() is True and b2.open_reason == "callee_spoke"


def test_the_setting_is_bounded_and_the_live_setting_is_robot_only(ctx, switch):
    switch(True)
    clk = Clock()
    b = _bridge(ctx, clk, cfg={"open_early_s": 0.2})
    assert b.open_wait_s == 0.8                          # never under 0.8 s (the 79% who speak first, early)
    clk2 = Clock()
    b2 = _bridge(ctx, clk2, cfg={"open_early_s": 3.0})
    assert b2.open_wait_s == agent.OPEN_WAIT_S           # never later than the old wait (Ofcom: ~2 s)
    v = yaml.safe_load(open("config/limits.yaml"))["voice"]
    assert v["open_early"] is False and v["open_early_s"] == agent.OPEN_EARLY_S    # lesson 9: off (real hellos)


def test_lesson_9_real_callees_say_hello_first_so_the_live_wait_stays_17_s():
    """4,004 real outbound calls (insurance_outbound.zip; aix_hello.py): the callee's short hello starts median
    1.04 s after pick-up (p75 1.36, p90 2.48). A hello that starts after her decision and before her voice reaches
    them (+0.2 s to react) collides: 9.3% at a 1.1 s wait, 3.1% at 1.7 s. The default stays the 1.7 s wait."""
    media, tts, line, react = 0.27, 0.10, 0.15, 0.2
    windows = {w: (media + w, media + w + tts + line + react) for w in (agent.OPEN_EARLY_S, agent.OPEN_WAIT_S)}
    assert windows[agent.OPEN_WAIT_S][0] > 1.36 + 0.5    # the 1.7 s wait decides after 75% of hellos have begun
    assert windows[agent.OPEN_EARLY_S][0] <= 1.4         # 1.1 s decides when a quarter of them haven't begun
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["open_early"] is False
