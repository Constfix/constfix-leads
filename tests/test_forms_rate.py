"""leadbot.tools.forms_rate: hour-by-hour forms lane / checker breakdown on a seeded database (read-only)."""
from types import SimpleNamespace
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from leadbot.audit import RODB
from leadbot.tools import forms_rate as fr

NOW = datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)        # Tuesday; December: UK time = UTC
TODAY = "2026-12-15"


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADBOT_DATA_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("DRY_RUN", "0")
    for k in list(os.environ):
        if k.startswith(("OUTREACH_", "SALES_", "TELEGRAM_", "LLM_")):
            monkeypatch.delenv(k, raising=False)
    from leadbot.context import build_context
    return build_context()


def _ev(c, ts, typ, data=None, firm_id=None):
    c.db.execute("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                 (ts, typ, firm_id, "forms", json.dumps(data or {})))


def _firm(c, name, domain, **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}", "source": "seed", **kw}
    q = ",".join("?" * len(cols))
    cur = c.db.execute(f"INSERT INTO firms({','.join(cols)}) VALUES ({q})", tuple(cols.values()))
    return cur.lastrowid


def _run(c, ts, secs, pacing, attempted, sent, **kw):
    _ev(c, ts, "forms_run", {"sent": sent, "sent_unconfirmed": 0, "failed": 0, "dry_run": 0, "attempted": attempted,
                             "secs": secs, "pacing_secs": pacing, **kw})


def seed(c):
    # 13:00-14:00: 30 sent - full speed. Run C inside it, run A spans 13:55-14:20.
    for i in range(30):
        _ev(c, f"{TODAY} 13:{i * 2:02d}:00", "form_sent")
    _run(c, f"{TODAY} 13:50:00", 3000, 2000, 10, 10)
    _run(c, f"{TODAY} 14:20:00", 1500, 600, 10, 5)           # A: 300 s in 13:00, 1200 s in 14:00; ran out
    # 14:00-15:00: 6 sent, 1 unconfirmed, 1 failed, 11 skips; lane idle half the hour
    for m in range(6):
        _ev(c, f"{TODAY} 14:{m * 3:02d}:10", "form_sent")
    _ev(c, f"{TODAY} 14:21:00", "form_sent_unconfirmed")
    _ev(c, f"{TODAY} 14:22:00", "form_failed")
    for m in range(4):
        _ev(c, f"{TODAY} 14:3{m}:00", "form_skipped", {"reason": fr_captcha(), "captcha": True})
    for m in range(3):
        _ev(c, f"{TODAY} 14:4{m}:00", "form_skipped",
            {"reason": f"send_gate: gsp{m}.co.uk found in sales@ Gmail ({m + 1} sent, 0 received)"})
    _ev(c, f"{TODAY} 14:45:00", "form_skipped", {"reason": "required fields we can't fill honestly: budget"})
    _ev(c, f"{TODAY} 14:46:00", "form_skipped", {"reason": "no form"})
    _ev(c, f"{TODAY} 14:47:00", "form_skipped", {"reason": "site not loading (will retry another day)"})
    _ev(c, f"{TODAY} 14:48:00", "form_skipped", {"reason": "net::ERR_TIMED_OUT (will retry another day)"})
    _run(c, f"{TODAY} 14:40:00", 600, 200, 9, 3)             # B: ran out
    # 15:00-15:30: 2 sent, 6 CAPTCHA skips, busy most of the half hour
    _ev(c, f"{TODAY} 15:05:00", "form_sent")
    _ev(c, f"{TODAY} 15:06:00", "form_sent")
    for m in range(6):
        _ev(c, f"{TODAY} 15:1{m}:00", "form_skipped", {"reason": fr_captcha(), "captcha": True})
    _run(c, f"{TODAY} 15:25:00", 1500, 300, 8, 2)            # D: ran out
    # outside the period: ignored
    _ev(c, f"{TODAY} 11:00:00", "form_sent")
    # checker
    for n, (st, ch, why, at) in enumerate([
            ("verified", "form", None, "14:05:00"), ("verified", "form", None, "14:10:00"),
            ("verified", "email", None, "14:15:00"), ("rejected", None, "no website", "14:20:00"),
            ("rejected", None, "dissolved company 12345678", "15:01:00"),
            ("rejected", None, "dissolved company 87654321", "15:02:00"),
            ("checking", None, None, "15:03:00")]):
        _firm(c, f"Checked {n} Ltd", f"checked{n}.co.uk", status=st, channel=ch, reject_reason=why,
              checked_at=f"{TODAY} {at}")


def fr_captcha():
    from leadbot.forms.submit import CAPTCHA_REASON
    return CAPTCHA_REASON


def candidates(c):
    new = _firm(c, "New Form Ltd", "newform.co.uk", status="verified", channel="form",
                form_url="https://newform.co.uk/contact", is_corporate=1)
    tried = _firm(c, "Tried Today Ltd", "triedtoday.co.uk", status="verified", channel="form",
                  form_url="https://triedtoday.co.uk/contact", is_corporate=1)
    c.db.kv_set(f"form_try:{tried}", TODAY)
    rot = _firm(c, "Rotation Ltd", "rotation.co.uk", status="contacted", channel="form",
                form_url="https://rotation.co.uk/contact", is_corporate=1)
    c.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at, sent_at) "
                 "VALUES (?, 'form', 'first', 'x', 'sent', ?, ?)", (rot, "2026-11-25 10:00:00", "2026-11-25 10:00:00"))
    recent = _firm(c, "Recent Ltd", "recent.co.uk", status="contacted", channel="form",
                   form_url="https://recent.co.uk/contact", is_corporate=1)
    c.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at, sent_at) "
                 "VALUES (?, 'form', 'first', 'x', 'sent', ?, ?)", (recent, "2026-12-10 10:00:00", "2026-12-10 10:00:00"))
    _firm(c, "Email Only Ltd", "emailonly.co.uk", status="verified", channel="email", is_corporate=1)
    _firm(c, "Waiting Ltd", "waiting.co.uk", status="found")
    return new, rot


def _dump_hash(path):
    con = sqlite3.connect(path)
    try:
        return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
    finally:
        con.close()


def _analyse(c, **kw):
    return fr.analyse(RODB(c.settings.db_path), c.limits, now=NOW, hours=3, settings=c.settings,
                      tunables_path=c.settings.tunable_path, **kw)


def test_hour_by_hour_counts_skips_and_time(c):
    seed(c)
    res = _analyse(c)
    h13, h14, h15 = res["forms"]
    assert [f"{h.start:%H:%M}-{h.end:%H:%M}" for h in res["forms"]] == ["13:00-14:00", "14:00-15:00", "15:00-15:30"]
    assert (h13.sent, h14.sent, h15.sent) == (30, 6, 2)
    assert (h14.unconfirmed, h14.failed) == (1, 1)
    assert h14.skips == {"CAPTCHA": 4, "gate refusal": 3, "fields we can't fill": 1, "no usable form": 1,
                         "transient": 2}
    assert h15.skips == {"CAPTCHA": 6}
    assert h14.gate == {"<domain> found in sales@ Gmail (# sent, # received)": 3}
    # run A (13:55-14:20) is split across the two hours it covers
    assert h13.busy_secs == pytest.approx(3300) and h13.pacing_secs == pytest.approx(2120)
    assert h14.busy_secs == pytest.approx(1800) and h14.pacing_secs == pytest.approx(680)
    assert h14.idle_secs == pytest.approx(1800) and h14.working_secs == pytest.approx(1120)
    assert h15.window_secs == pytest.approx(1800) and h15.idle_secs == pytest.approx(300)
    assert (h13.runs, h14.runs, h15.runs) == (1, 2, 1)
    assert (h13.ran_out, h14.ran_out, h15.ran_out) == (0, 2, 1)
    # verdicts
    assert h13.verdict() == "running at full speed"
    assert h14.verdict().startswith("not enough form-ready firms (lane idle 50% of the window, 2 of 2 runs ran out")
    assert h15.verdict() == "too many skips: CAPTCHA (6 of 8 tried)"
    t = res["total"]
    assert t.real == 40 and t.skipped == 17 and t.window_secs == pytest.approx(9000)
    assert fr.forms_verdict(t).startswith("not enough form-ready firms")
    # checker
    c13, c14, c15 = res["checker"]
    assert (c13.checked, c14.checked, c15.checked) == (0, 4, 2)          # 'checking' is not a verdict yet
    assert (c14.form, c14.email, c14.rejected) == (2, 1, 1)
    assert c15.reasons == {"dissolved company #": 2}
    assert c15.per_min == pytest.approx(2 / 30)


def test_candidates_are_picked_like_the_lane(c):
    new, rot = candidates(c)
    lane = _analyse(c)["lane"]
    assert lane["exact"] is True, lane.get("error")
    assert (lane["new"], lane["rotation_due"], lane["tried_today"]) == (1, 1, 1)
    assert lane["verified_form"] == 2 and lane["waiting_for_checker"] == 1
    assert lane["cap"] == c.limits.get("forms", "start_per_day") and lane["done_today"] == 0
    assert lane["not_now"] is None


def test_cap_reached_is_the_verdict_after_it(c):
    seed(c)
    cap = int(c.limits.get("forms", "start_per_day"))           # today's cap from config (no ramp, no tunable)
    f = _firm(c, "Capped Ltd", "capped.co.uk", status="contacted", channel="form", is_corporate=1)
    start = datetime(2026, 12, 15, 8, 0)
    for i in range(cap):                     # the cap-th real form of the day goes out at 14:10
        at = start + timedelta(seconds=i * ((6 * 3600 + 600) / (cap - 1)))
        c.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at, sent_at) "
                     "VALUES (?, 'form', 'first', 'x', 'sent', ?, ?)", (f, at.strftime("%Y-%m-%d %H:%M:%S"),
                                                                         at.strftime("%Y-%m-%d %H:%M:%S")))
    res = _analyse(c)
    assert res["lane"]["cap"] == cap and res["lane"]["done_today"] == cap
    assert f"{res['lane']['cap_reached_at']:%H:%M}" == "14:10"
    h13, h14, h15 = res["forms"]
    assert h13.capped_secs == 0 and h14.capped_secs == pytest.approx(3000) and h15.capped_secs == pytest.approx(1800)
    assert h15.verdict().startswith("daily forms cap reached")
    assert "cap reached 14:10" in fr.render(res)


def test_skip_categories_and_reason_normalising():
    cat = fr.skip_category
    assert cat(fr_captcha(), {"captcha": True}) == "CAPTCHA"
    assert cat("send_gate: contacted 3 days ago") == "gate refusal"
    assert cat("needs privacy tick (Ray to decide)") == "fields we can't fill"
    assert cat("enquiry type (no fitting option: 'Lettings', 'Sales')") == "fields we can't fill"
    assert cat("no_solicitation") == "no usable form"
    assert cat("resident_repair_form") == "no usable form"
    assert cat("page did not load: timeout (will retry another day)") == "transient"
    assert cat("gave up: form failed twice (no confirmation)") == "gave up"
    assert cat("stopped while pacing (paused or window closed)") == "stopped (pause / window closed / cap)"
    assert cat("daily forms cap reached (stopped before the click)") == "stopped (pause / window closed / cap)"
    assert cat("something new") == "other"
    assert fr.norm_reason("send_gate: bob@acme.co.uk on 2026-12-01 'Acme'") == "<email> on <date> '…'"
    assert fr.norm_reason("send_gate: acme.co.uk found in sales@ Gmail (2 sent)") == \
        "<domain> found in sales@ Gmail (# sent)"


class _Lim:
    def __init__(self, data):
        self.data = data

    def get(self, *keys, default=None):
        cur = self.data
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


def test_quiet_and_out_of_window_hours(c):
    res = fr.analyse(RODB(c.settings.db_path), c.limits, now=datetime(2026, 12, 15, 10, 30, tzinfo=timezone.utc),
                     hours=2, settings=c.settings)
    h9, h10 = res["forms"]
    assert h9.verdict().startswith("not enough form-ready firms (the lane had nothing")
    # the forms lane's own window (forms.window) is used, not the email send_window
    win = c.limits.get("forms", "window", default=None) or c.limits.get("send_window")
    sat = fr.analyse(RODB(c.settings.db_path), c.limits, now=datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc),
                     hours=1, settings=c.settings)
    if 5 in win["days"]:
        assert sat["forms"][0].window_secs == pytest.approx(1800)
    weekdays = _Lim({"forms": {"window": {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:30"}},
                     "send_window": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "24:00"}})
    sat = fr.analyse(RODB(c.settings.db_path), weekdays, now=datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc),
                     hours=1, settings=c.settings)
    assert sat["forms"][0].verdict() == "outside the send window"
    early = fr.analyse(RODB(c.settings.db_path), weekdays, now=datetime(2026, 12, 15, 8, 30, tzinfo=timezone.utc),
                       hours=2, settings=c.settings)
    assert [h.window_secs for h in early["forms"]] == [0.0, pytest.approx(1800)]
    late = fr.analyse(RODB(c.settings.db_path), _Lim({"forms": {"window": {"days": [0, 1, 2, 3, 4, 5, 6],
                                                                            "start": "00:00", "end": "24:00"}}}),
                      now=datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc), hours=1, settings=c.settings)
    assert late["forms"][0].window_secs == pytest.approx(59 * 60)


def test_read_only_and_render(c):
    seed(c)
    candidates(c)
    c.db.conn.commit() if hasattr(c.db, "conn") else None
    before = _dump_hash(c.settings.db_path)
    db = RODB(c.settings.db_path)
    res = fr.analyse(db, c.limits, now=NOW, hours=3, settings=c.settings, tunables_path=c.settings.tunable_path)
    with pytest.raises(sqlite3.OperationalError):
        db.conn.execute("INSERT INTO kv(key, value) VALUES ('x', 'y')")
    assert _dump_hash(c.settings.db_path) == before
    text = fr.render(res)
    for bit in ("Forms lane, hour by hour:", "13:00-14:00  sent 30", "-> running at full speed",
                "skipped 11 [CAPTCHA 4, gate refusal 3, transient 2", "Send-gate refusals",
                # checked0/1 are verified form firms too (the lane picks them even without a form_url yet)
                "Form candidates now: 3 new form-ready firms · 1 due for the 2-week rotation · 1 already tried today",
                "Checker, hour by hour:", "4 checked", "CHECKER (3 h): checker feeding the forms lane · 6 checked",
                "MAIN LIMIT (3 h): not enough form-ready firms", "then: skips 30% of 57 tried (most: CAPTCHA 10)"):
        assert bit in text, bit
    assert "gsp0.co.uk" not in text                      # domains are normalised away


def test_cli_runs_on_a_db(c, capsys):
    seed(c)
    assert fr.main(["--hours", "2", "--db", str(c.settings.db_path)]) == 0
    out = capsys.readouterr().out
    assert "FORMS RATE · last 2 h" in out and "MAIN LIMIT (2 h)" in out


def test_firms_tried_split_new_vs_rotation(c):
    new, rot = candidates(c)
    _ev(c, f"{TODAY} 14:30:00", "form_sent", firm_id=rot)
    c.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, created_at, sent_at) "
                 "VALUES (?, 'form', 'first', 'x', 'sent', ?, ?)", (rot, f"{TODAY} 14:30:00", f"{TODAY} 14:30:00"))
    _ev(c, f"{TODAY} 14:31:00", "form_skipped", {"reason": "no form"}, firm_id=new)
    h14 = _analyse(c)["forms"][1]
    assert (h14.tried_new, h14.tried_rotation) == (1, 1)
    assert "tried 2 (1 new, 1 rotation)" in fr.render(_analyse(c))


def test_two_workers_are_shown_side_by_side(c):
    """forms.workers = 2: each worker's runs, forms and time; the lane's idle share is of 2 x the window."""
    for w, (sent, secs, pacing) in enumerate([(6, 1800, 900), (3, 900, 300)]):
        _run(c, f"{TODAY} 14:50:00", secs, pacing, sent + 2, sent, worker=w, claimed_elsewhere=w * 4)
    for m in range(9):
        _ev(c, f"{TODAY} 14:{m + 10:02d}:00", "form_sent")
    lim = SimpleNamespace(get=lambda *k, default=None: 2 if k == ("forms", "workers") else c.limits.get(*k, default=default))
    res = fr.analyse(RODB(c.settings.db_path), lim, now=NOW, hours=3, settings=c.settings,
                     tunables_path=c.settings.tunable_path)   # this test is about 2 configured workers (live: 6)
    h14 = res["forms"][1]
    assert h14.n_workers == 2 and h14.capacity_secs == pytest.approx(7200)
    assert h14.idle_secs == pytest.approx(7200 - 2700)
    w0, w1 = h14.workers[0], h14.workers[1]
    assert (w0.runs, w0.real, w0.busy_secs, w0.pacing_secs) == (1, 6, pytest.approx(1800), pytest.approx(900))
    assert (w1.runs, w1.real, w1.claimed_elsewhere) == (1, 3, 4)
    h13 = res["forms"][0]
    assert h13.n_workers == 2 and h13.idle_secs == pytest.approx(7200)          # configured 2, both idle
    text = fr.render(res)
    assert "2 workers" in text and "worker 1: 1 runs, 6 forms (6/h)" in text
    assert "worker 2: 1 runs, 3 forms (3/h), tried 5, 4 already taken by the other worker" in text
    assert "Per worker (whole period, 2 configured):" in text


def test_old_single_lane_events_count_as_one_worker(c):
    seed(c)                                                     # forms_run events without a 'worker' field
    h14 = _analyse(c)["forms"][1]
    assert h14.n_workers == 1 and h14.idle_secs == pytest.approx(1800)
