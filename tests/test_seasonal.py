"""SEASONAL HOOK 17 Dec - Ray 16:53 UK ('1 do it'): one seasonal line a call, once, only where it fits (they ask what
we do, a related job, why us); never in the opening, never twice, never when they're closing or busy. Lines by month in
limits voice.seasonal; housing associations / councils get the housing line (any month). Fake data only."""
import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

WINTER = script.SEASONAL_DEFAULT["months"][12]
HOUSING = script.SEASONAL_DEFAULT["housing"]


class L:
    def __init__(self, base, seasonal):
        self.base, self.seasonal = base, seasonal

    def get(self, *keys, default=None):
        return self.seasonal if keys == ("voice", "seasonal") else self.base.get(*keys, default=default)


def _session(ctx, replies, seen, what="Block management", company="Oak Block Management Ltd", month=12):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, what_they_do, state, test, line, team_briefed, "
                        "consent_source, imported_at) VALUES ('+442079460992', ?, ?, 'ok', 1, 'test', 1, 'x', "
                        "datetime('now'))", (company, what))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (cid, f"tokS{cid}"))
    replies = list(replies)

    def llm(system, user):
        seen.append(user)
        if "Say your opening now" in user:
            return "Hi, it's Sarah from ConstFix, have you got two minutes?"
        return replies.pop(0)
    s = CallSession(ctx, call_id, llm=llm)
    s._month = lambda: month
    return s


def test_the_line_is_offered_where_it_fits_and_said_once(ctx):
    seen = []
    s = _session(ctx, ["Lovely. Who looks after contractors there?",
                       "Oh, all sorts, leaks and doors mostly. " + WINTER,
                       "Ah, that's a pain. " + WINTER + " Is it all sorted now?"], seen)
    s.opening()
    s.hear("Yeah, go on.")                                 # no door opened yet: no seasonal note
    assert "you may say this once" not in seen[-1]
    said, _ = s.hear("What sort of work do you do?")
    assert "you may say this once" in seen[-1] and WINTER in said
    said2, _ = s.hear("We had a burst pipe last week, actually.")
    assert WINTER not in said2 and said2 == "Ah, that's a pain. Is it all sorted now?"   # never twice
    assert "you may say this once" not in seen[-1]


def test_never_in_the_opening(ctx):
    seen = []
    s = _session(ctx, [], seen)
    assert WINTER not in s.opening() and not any("you may say this once" in u for u in seen)


def test_not_before_they_open_the_door(ctx):
    seen = []
    s = _session(ctx, ["Lovely. " + WINTER + " Who looks after contractors there?"], seen)
    s.opening()
    said, _ = s.hear("Yeah, go on.")
    assert WINTER not in said and "Who looks after contractors there?" in said


@pytest.mark.parametrize("said", ["Okay, thanks.", "Sorry, I'm really busy, I'm driving."])
def test_never_when_closing_or_busy(ctx, said):
    seen = []
    s = _session(ctx, ["Lovely, what sort of work do you need?", WINTER], seen)
    s.opening()
    s.hear("Yeah, go on.")
    s.transcript.append({"who": "ai", "text": "We do leaks and burst pipes."[:0] + "We do day-to-day repairs."})
    assert not s._seasonal_ok(said)


@pytest.mark.parametrize("what, company, line", [
    ("Housing association", "Riverside Homes", HOUSING), ("Council housing department", "Borough of Testing", HOUSING),
    ("Social housing", "Test Homes", HOUSING), ("Block management", "Oak Block Management Ltd", WINTER)])
def test_housing_providers_get_their_line(ctx, what, company, line):
    s = _session(ctx, [], [], what=what, company=company)
    assert s._seasonal_line() == line


def test_month_switch(ctx):
    assert script.seasonal_line(ctx.limits, 12) == WINTER and script.seasonal_line(ctx.limits, 1) == WINTER
    assert script.seasonal_line(ctx.limits, 6) == ""                          # no line until Ray adds one
    assert script.seasonal_line(ctx.limits, 6, housing=True) == HOUSING        # any month
    summer = L(ctx.limits, {"enabled": True, "months": {"6": "Summer line."}, "housing": ""})
    assert script.seasonal_line(summer, 6) == "Summer line." and script.seasonal_line(summer, 12) == ""
    assert script.seasonal_line(L(ctx.limits, {"enabled": False}), 12) == ""


def test_a_june_call_gets_no_seasonal_note(ctx):
    seen = []
    s = _session(ctx, ["Oh, all sorts, leaks and doors mostly."], seen, month=6)
    s.opening()
    s.hear("What sort of work do you do?")
    assert "you may say this once" not in seen[-1]


@pytest.mark.parametrize("bad", ["With the cold weather we're covering burst pipes within 24 hours.",
                                 "We'll meet your deadlines over Christmas.", "Burst pipes are £95 a visit."])
def test_check_reply_still_blocks_times_promises_and_prices(bad):
    assert script.check_reply(bad)[1] is not None


@pytest.mark.parametrize("line", [WINTER, HOUSING])
def test_the_lines_themselves_pass(line):
    assert script.check_reply(line) == (line, None)


def test_the_lines_are_in_limits(ctx):
    from pathlib import Path

    import yaml
    v = yaml.safe_load(Path("config/limits.yaml").read_text())["voice"]["seasonal"]
    assert v["enabled"] is True and v["months"][12] == WINTER and v["housing"] == HOUSING and 6 not in v["months"]
