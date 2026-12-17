"""FORMS-FUNNEL (17 Dec, Ray: 'today only 50 forms ... our task is 1000'): the supply report shows the pool behind
the cap - firms that can take a form, the rotation due over the next 7 days, the accepted-a-day ceiling of that pool
at forms.rotation_days and how big the pool must be for the cap. Live 17 Dec: ~650 firms, 7-day rotation -> a ceiling
of ~75 a day, while 1,000 a day needs ~8,600. Read-only: nothing is changed."""
import math
from datetime import datetime, timedelta

import pytest

from leadbot import supply as S
from leadbot.context import UK

TODAY = datetime(2026, 12, 17, 14, 0, tzinfo=UK)


def _firm(ctx, name, status="contacted", channel="form", form=True):
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate) "
                   "VALUES (?,?,?,?,?,?,?,1)", (name, f"{name}.co.uk", f"https://{name}.co.uk/", "ch_bulk", status,
                                                channel, f"https://{name}.co.uk/contact" if form else None))
    return ctx.db.scalar("SELECT id FROM firms WHERE domain=?", (f"{name}.co.uk",))


def _sent(ctx, fid, days_ago, proof="page"):
    t = (TODAY - timedelta(days=days_ago)).strftime("%Y-%m-%d 10:00:00")
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, clicked_at, proof_level) "
                   "VALUES (?, 'form', 'first', 'x', 'sent', ?, ?, ?)", (fid, t, t, proof))


@pytest.mark.live_rotation
def test_pool_due_days_ceiling_and_needed(ctx):
    ctx.now = lambda: TODAY
    rot = int(ctx.limits.get("forms", "rotation_days"))
    assert rot == 7
    _sent(ctx, _firm(ctx, "due-today"), 7)                    # due today
    _sent(ctx, _firm(ctx, "overdue"), 9)                      # overdue counts as today
    _sent(ctx, _firm(ctx, "in-two"), 5)                       # due in 2 days
    _sent(ctx, _firm(ctx, "in-six"), 1)                       # due in 6 days
    _sent(ctx, _firm(ctx, "next-week"), 0)                    # due in 7 days: outside the 7 shown
    _firm(ctx, "fresh", status="verified")                    # never sent a form
    ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) "
                   "VALUES ('ray-form.co.uk', 'x', 'form', ?, 'forms_used:sent')",
                   ((TODAY - timedelta(days=8)).date().isoformat(),))
    _firm(ctx, "ray-form", status="verified")                 # Ray's own form 8 days ago: due today
    replied = _firm(ctx, "replied")                           # a real reply: out of the pool
    _sent(ctx, replied, 7)
    ctx.db.execute("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source, replied) "
                   "VALUES ('replied.co.uk', 'x', 'email', '2026-12-12', 'ray_inbox', 1)")
    _sent(ctx, _firm(ctx, "email-lane", status="verified", channel="email"), 7)   # moved to email: no forms
    _firm(ctx, "no-form", status="verified", form=False)     # no form address
    p = S.form_pool(ctx, cap=1000)
    assert p["pool"] == 7 and p["never"] == 1
    assert p["due"] == [3, 0, 1, 0, 0, 0, 1]
    assert p["rate_from"] == "default" and p["rate"] == S.DEFAULT_ACCEPT_RATE     # under 20 clicks in 7 days
    assert p["ceiling"] == round(7 * S.DEFAULT_ACCEPT_RATE / 7)
    assert p["needed"] == math.ceil(1000 * 7 / S.DEFAULT_ACCEPT_RATE)


def test_click_accept_rate_from_the_last_7_days(ctx):
    ctx.now = lambda: TODAY
    for i in range(30):
        _sent(ctx, _firm(ctx, f"f{i}"), 1 + i % 5, proof="page" if i < 24 else "failed")
    rate, how = S._click_accept_rate(ctx)
    assert how == "7 d" and rate == 0.8                       # 24 accepted of 30 clicks


@pytest.mark.live_rotation
def test_report_shows_the_pool_and_the_ceiling_read_only(ctx):
    ctx.now = lambda: TODAY
    _sent(ctx, _firm(ctx, "a"), 7)
    _firm(ctx, "b", status="verified")
    from leadbot.audit import RODB
    from leadbot.tools.forms_rate import RoCtx
    ro = RoCtx(RODB(ctx.settings.db_path), ctx.limits, ctx.settings)
    ro.now = lambda: TODAY
    text = S.report(ro)                                       # any write would raise (query_only)
    pool = next(line for line in text.splitlines() if line.startswith("Pool: "))
    assert pool.startswith("Pool: 2 firms can take a form (1 never sent one) · rotation every 7 d, due: Thu 1 · Fri 0")
    ceil = next(line for line in text.splitlines() if line.startswith("Ceiling: "))
    assert "accepted a day from this pool" in ceil and "firms in the pool" in ceil
