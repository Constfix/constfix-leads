"""Agent 10 (Ray 16 Dec: 'more failed than confirmed'): the supply autopilot reports what the SITES ACCEPTED, not only
how many forms were sent - accepted today, the accept rate (today / learned / default) and the forecast in accepted
forms, in the pulse line and the read-only report. Caps are unchanged."""
import json
from datetime import datetime, timezone

from leadbot import supply as S
from leadbot.context import UK
from leadbot.forms import prefilter as P
from tests.test_supply import base


def _msg(ctx, status, track=None, proof=None, variant=None, sent="2026-12-16 10:00:00"):
    fid = ctx.db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                         (f"F{status}{track}{proof}{variant}{sent}", f"f{ctx.db.scalar('SELECT COUNT(*) FROM firms')}"
                          ".co.uk", "https://x/", "test", "contacted")).lastrowid
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, track_state, proof_level, variant, "
                   "sent_at) VALUES (?, 'form', 'first', 'x', ?, ?, ?, ?, ?)", (fid, status, track, proof, variant, sent))


def test_accepted_today_counts_only_what_the_site_took(ctx):
    from leadbot.forms import tracking
    tracking.ensure_columns(ctx.db)
    ctx.now = lambda: datetime(2026, 12, 16, 15, 0, tzinfo=UK)
    _msg(ctx, "sent", track="accepted", proof="server")
    _msg(ctx, "sent", track=None, proof="page")                 # not tracked yet, real proof: counts
    _msg(ctx, "sent", track=None, proof="unconfirmed")          # no clear answer: doesn't
    _msg(ctx, "sent", track="unknown", proof="unconfirmed")
    _msg(ctx, "failed", track="rejected")
    _msg(ctx, "sent", track="accepted", variant="assist")       # Ray's CAPTCHA queue: own cap
    _msg(ctx, "sent", track="accepted", sent="2026-12-15 10:00:00")   # yesterday
    assert S._accepted_today(ctx) == 2


def test_accept_rate_today_then_learned_then_default(ctx):
    assert S.accept_rate(ctx, 30, 40) == (0.75, "today")
    assert S.accept_rate(ctx, 3, 5) == (S.DEFAULT_ACCEPT_RATE, "default")
    ctx.db.kv_set(P.KV_RATES, json.dumps({"overall": {"n": 120, "ok": 66, "rate": 0.55}}))
    assert S.accept_rate(ctx, 3, 5) == (0.55, "learned (30 days)")


def test_forecast_and_pulse_line_in_accepted_forms():
    m = base(accepted=60, accept_rate=0.6, accept_rate_from="today")
    f = S.forecast(m)                                  # 100 done + 270 more sends -> 370; accepted 60 + 270 x 0.6
    assert f["expected"] == 370 and f["expected_accepted"] == 60 + int(270 * 0.6)
    line = S.summary_line(m, f)
    assert "forecast 370/500 by midnight (~222 accepted at 60%)" in line
    m2 = base(accepted=310, accept_rate=0.62, done=500)
    assert "today 500/500 (310 accepted by the sites) (cap reached)" in S.summary_line(m2, S.forecast(m2))


def test_measure_and_report_show_accepted(ctx):
    m = S.measure(ctx)
    assert {"accepted", "accept_rate", "accept_rate_from"} <= set(m)
    from leadbot.audit import RODB
    from leadbot.tools.forms_rate import RoCtx
    text = S.report(RoCtx(RODB(ctx.settings.db_path), ctx.limits, ctx.settings))
    assert "Accepted by the sites today: " in text and "accepted -> " in text
