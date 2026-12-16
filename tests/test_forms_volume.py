"""Forms at volume (250+ a day for weeks): hard time limits, browser relaunch, cookie banners (reject only),
retry-once for transient failures, nobody twice a day, cap counting, pacing that fits the window."""
import json
import threading
import time
from datetime import datetime, timedelta

import pytest

import leadbot.forms.submit as S
from leadbot.context import UK
from leadbot.forms import submit_due_forms
from tests.test_forms import TUESDAY_10AM, Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


def _event(ctx, kind):
    r = ctx.db.one("SELECT data FROM events WHERE type=? ORDER BY id DESC LIMIT 1", (kind,))
    return json.loads(r["data"]) if r else None


def test_hanging_site_is_killed_and_the_lane_carries_on(fctx, site, browser, monkeypatch):
    """The page loads, then its renderer hangs inside our first read of it: only the watchdog can end that. The
    lane's Chromium is killed after the time limit, relaunched, and the next firm is done. Timings are measured
    against the configured budget with generous slack, so a heavily loaded machine doesn't make it flaky."""
    import leadbot.forms.browser as Bm
    budget, grace = 6, 2
    monkeypatch.setattr(S, "FORM_BUDGET_S", budget)
    monkeypatch.setattr(S, "GRACE_S", grace)
    sessions = []
    real_init = Bm.Session.__init__

    def spy(self, *a, **kw):
        real_init(self, *a, **kw)
        sessions.append(self)
    monkeypatch.setattr(Bm.Session, "__init__", spy)
    hang = add_firm(fctx, site, "hang.html", score=9)
    ok = add_firm(fctx, site, "contact.html", score=1)
    out, t0 = {}, time.monotonic()
    th = threading.Thread(target=lambda: out.update(c=submit_due_forms(fctx, 5)), daemon=True)   # own lane, own Chromium
    th.start()
    while "c" not in out and time.monotonic() - t0 < 240:                     # poll, don't guess a sleep
        time.sleep(0.05)
    assert "c" in out, "the lane never came back from a hanging site"
    c = out["c"]
    assert c["retry_later"] == 1 and c["dry_run"] == 1, c
    err = json.loads(fctx.db.one("SELECT data FROM events WHERE type='form_error' AND firm_id=?", (hang,))["data"])
    assert "time limit" in err["error"], err                                  # ended by the watchdog
    run = _event(fctx, "forms_run")
    assert run["browser_launches"] == 2, run                                  # killed, then relaunched for the next firm
    # the hanging firm took at least the budget (the kill came from the watchdog, not earlier) and not much more
    hung = fctx.db.one("SELECT ts FROM events WHERE type='form_error' AND firm_id=?", (hang,))
    assert run["max_form_secs"] >= budget * 0.9, run
    assert run["max_form_secs"] <= budget + grace + 60, run                   # generous slack for a loaded machine
    assert hung is not None
    assert fctx.db.scalar("SELECT status FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (ok,)) == "dry_run"
    assert sessions and all(s.launches >= 1 for s in sessions)
    deadline = time.monotonic() + 60                                          # this lane's Chromium is gone (killed
    while time.monotonic() < deadline and any(Bm._pids_with(s.marker) for s in sessions if s.marker):  # or closed)
        time.sleep(0.1)
    assert not any(Bm._pids_with(s.marker) for s in sessions if s.marker)
    assert browser.is_connected()                                             # another session's Chromium untouched


def test_transient_failure_retried_once_on_a_later_day_then_dropped(fctx, site, browser):
    fctx.settings.dry_run = False
    dead = fctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, "
                          "is_corporate) VALUES ('Down Ltd','down.test','http://127.0.0.1:9/','test','verified',"
                          "'form',5,'http://127.0.0.1:9/contact',1)")
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["retry_later"] == 1 and fctx.db.kv_get(f"form_retry:{dead}") == "1", c
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (dead,)) == "form"       # kept for the retry
    assert submit_due_forms(fctx, 5, browser=browser)["retry_later"] == 0                  # not twice in one day
    fctx.now = lambda: TUESDAY_10AM + timedelta(days=1)
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["skipped"] == 1 and c["retry_later"] == 0, c                                  # second time: dropped
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (dead,)) == "none"
    assert not Handler.posts


def test_cookie_banner_reject_is_clicked_never_accept(fctx, site, browser):
    fctx.settings.dry_run = False
    a = add_firm(fctx, site, "cookie.html", score=2)
    b = add_firm(fctx, site, "cookie_accept_only.html", score=1)
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["sent"] == 2, c
    choices = [p[1].get("cookie_choice") or "" for p in Handler.posts if p[0] == "/submit"]   # blank = untouched
    assert sorted(choices) == ["", "rejected"], choices          # rejected where offered; accept never clicked
    assert "accepted" not in json.dumps(Handler.posts)
    assert fctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_cookie_banner' AND firm_id=?", (a,)) == 1
    assert fctx.db.scalar("SELECT status FROM firms WHERE id=?", (b,)) == "contacted"


def test_cap_counts_real_submissions_and_dry_run_only_in_dry_run(fctx):
    """forms.cap_counts 'attempts' (the old count; the live default is 'accepted': tests/test_cap_accepted.py)."""
    from tests.test_forms_workers import _Limits
    fctx.limits = _Limits(fctx.limits, cap_counts="attempts")
    db = fctx.db
    fid = db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('X Ltd','x.test','test','verified')")
    day = "2026-12-15 09:00:00"
    for st, sent in (("sent", day), ("failed", day), ("failed", None), ("dry_run", None), ("queued", None)):
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at) VALUES "
                  "(?,?,?,?,?,?,?)", (fid, "form", "first", "x", st, sent, day))
    assert S.done_today(fctx) == 3                     # dry run: sent + failed-after-click + dry_run fill
    fctx.settings.dry_run = False
    assert S.done_today(fctx) == 2                     # live: only real submissions


def test_rotation_firm_permanent_skip_keeps_email_channel(fctx, site, browser):
    fctx.settings.dry_run = False
    fid = fctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
        "VALUES (?,?,?,?,?,?,?,?,1)", ("Nosales Ltd", "nosales.test", f"{site}/home.html", "test", "contacted",
                                       "email", 1, f"{site}/nosales.html"))
    fctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES "
                   "(?,?,?,?,?,?)", (fid, "form", "first", "x", "sent", "2026-11-25 10:00:00"))
    assert [r["id"] for r in S.rotation_due(fctx, 5)] == [fid]
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["skipped"] == 1, c
    f = fctx.db.one("SELECT channel, form_url FROM firms WHERE id=?", (fid,))
    assert f["channel"] == "email" and f["form_url"] is None          # out of the form rotation, email untouched
    assert S.rotation_due(fctx, 5) == []


def test_pacing_fits_the_daily_target_in_the_forms_window(fctx, monkeypatch):
    """Ray 15 Dec 17:35/17:40: 500 forms a day, sent 24/7 - one lane at min_seconds_between fits it in the window."""
    from leadbot.forms.submit import forms_window
    fctx.settings.dry_run = False
    gap = float(fctx.limits.get("forms", "min_seconds_between"))
    target = int(fctx.limits.get("forms", "start_per_day"))
    win = forms_window(fctx)
    hm = lambda s: int(s[:2]) * 60 + int(s[3:5])          # noqa: E731
    window = (hm(win["end"]) - hm(win["start"])) * 60
    per_form = 25                                         # load + fill + submit, mostly overlapped with the wait
    assert target * (gap * 1.2 + 5) < window              # average interval ~ gap*1.2 (+ a few s for submit)
    assert target * max(gap * 1.4, per_form) < window     # even with full jitter it fits
    monkeypatch.setattr(S, "forms_cap_today", lambda c: target)
    monkeypatch.setattr(S, "done_today", lambda c: 0)
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UK) + timedelta(minutes=hm(win["start"]) + 30)
    fctx.now = lambda: start
    gap = gap or 45.0                                     # SPEED1: no gap live (0); the jitter rule for a gap > 0
    assert S._jitter(fctx, gap) == 0.4                    # early, all to go: plenty of time each
    late = datetime(2026, 12, 15, 0, 0, tzinfo=UK) + timedelta(minutes=hm(win["end"]) - 120)
    fctx.now = lambda: late
    assert S._jitter(fctx, gap) == 0.05                   # behind: no extra jitter (never < gap)


def test_dry_run_never_reloads_a_firm_the_same_day(fctx, site, browser):
    fid = add_firm(fctx, site, "contact.html")
    assert submit_due_forms(fctx, 5, browser=browser)["dry_run"] == 1
    assert submit_due_forms(fctx, 5, browser=browser)["dry_run"] == 0          # same day: not loaded again
    assert fctx.db.kv_get(f"form_dry:{fid}") == "2026-12-15" and fctx.db.kv_get(f"form_try:{fid}") is None
    fctx.settings.dry_run = False                                              # /golive the same day: live is fresh
    assert [r["id"] for r in __import__("leadbot.forms.submit", fromlist=["x"]).pick_firms(fctx, 5)] == [fid]


@pytest.mark.slow                        # B6: 15 s+ of real time; still in every full run
def test_browser_is_recycled_every_n_forms(fctx, site, browser, monkeypatch):
    import leadbot.forms.browser as Bm
    monkeypatch.setattr(Bm, "RECYCLE_EVERY", 4)
    monkeypatch.setattr(Bm.Session.__init__, "__defaults__", (4,))
    for i in range(9):
        add_firm(fctx, site, f"contact.html?{i}", key=f"recycle{i}")
    out = {}
    th = threading.Thread(target=lambda: out.update(c=submit_due_forms(fctx, 20)))
    th.start()
    th.join(120)
    assert out["c"]["dry_run"] == 9, out
    run = _event(fctx, "forms_run")
    assert run["browser_launches"] == 3 and run["per_hour"] > 0, run          # 4 + 4 + 1
    assert browser.is_connected()


# ---------------------------------------------------------------- Ray 15 Dec: no-CAPTCHA forms only
@pytest.mark.parametrize("page,where", [("maths.html", "inspection"), ("turnstile.html", "inspection"),
                                        ("recaptcha.html", "inspection"), ("latecaptcha.html", "after filling")])
def test_any_captcha_is_skipped_never_passed(fctx, site, browser, page, where):
    fctx.settings.dry_run = False
    fid = add_firm(fctx, site, page)
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    assert c["skipped_captcha"] == 1 and c["sent"] == 0 and c["queued_captcha"] == 0, c
    assert not Handler.posts                                                  # nothing submitted
    ev = json.loads(fctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (fid,))["data"])
    assert ev["captcha"] and ev["where"] == where, ev
    assert json.loads(fctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["captcha"] is True
    # coordinator (Ray 15 Dec): a CAPTCHA form lead leaves the bot's form queue for Ray's CAPTCHA queue ('assist')
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "assist"
    assert not fctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='captcha_form'")
    blocked = fctx.db.all("SELECT status FROM messages WHERE firm_id=?", (fid,))
    assert all(m["status"] == "blocked" for m in blocked)                     # a written message never goes out


def test_captcha_firm_is_rechecked_only_a_rotation_later(fctx, site, browser):
    fctx.settings.dry_run = False
    fid = add_firm(fctx, site, "recaptcha.html")
    assert submit_due_forms(fctx, 5, browser=browser)["skipped_captcha"] == 1
    for days, expect in ((1, False), (13, False), (15, False)):
        fctx.now = lambda d=days: TUESDAY_10AM + timedelta(days=d)
        assert (fid in [r["id"] for r in S.pick_firms(fctx, 10)]) is expect, days
    # coordinator (15 Dec live audit): it left the form queue for good (channel 'none' here: no address). A firm put
    # back on 'form' by hand with the CAPTCHA still noted is looked at again only a rotation later.
    fctx.db.execute("UPDATE firms SET channel='form' WHERE id=?", (fid,))
    for days, expect in ((1, False), (13, False), (15, True)):
        fctx.now = lambda d=days: TUESDAY_10AM + timedelta(days=d)
        assert (fid in [r["id"] for r in S.pick_firms(fctx, 10)]) is expect, days


def test_rotation_needs_an_earlier_form_and_gate_runs_before_the_page(fctx, site, browser):
    db = fctx.db
    mail_only = db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate) "
                          "VALUES ('Mail Ltd','mail.test',?, 'test','contacted','email',?,1)",
                          (f"{site}/home.html", f"{site}/contact.html"))
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
              (mail_only, "email", "first", "x", "sent", "2026-11-01 10:00:00"))
    assert S.rotation_due(fctx, 10) == []                                    # emailed only: not a form rotation
    gated = add_firm(fctx, site, "contact.html", key="gated")
    db.kv_set(f"gate_block_{gated}", "1")
    c = submit_due_forms(fctx, 5, browser=browser)
    assert c["skipped"] == 1 and gated in [g[0] for g in fctx.gate_calls]
    assert db.scalar("SELECT form_notes FROM firms WHERE id=?", (gated,)) is None   # page never loaded


def test_embedded_js_form_is_decided_in_the_browser(fctx, site, browser):
    fid = add_firm(fctx, site, "embed.html")
    c = submit_due_forms(fctx, 5, browser=browser)
    assert c["dry_run"] == 1, c                                              # waited for the embed, no CAPTCHA
    assert json.loads(fctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["has_form"] is True


def test_run_stats_show_the_no_captcha_hit_rate(fctx, site, browser):
    for p in ("contact.html", "recaptcha.html", "turnstile.html", "nosales.html"):
        add_firm(fctx, site, p)
    c = submit_due_forms(fctx, 10, browser=browser)
    run = _event(fctx, "forms_run")
    assert (run["attempted"], run["dry_run"], run["skipped_captcha"], run["skipped_other"]) == (4, 1, 2, 1), run
    assert run["forms_found"] == 4 and run["no_captcha_rate"] == 0.5, run
