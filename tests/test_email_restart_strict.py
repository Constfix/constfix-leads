"""Ray 16 Dec 14:40 Tbilisi: sales@ was stopped for a week at 10:36 UTC (bounce rate 4/55 over 7 days, the 4th a
branch mailbox belsizepark@stonesresidential.co.uk forwarding to a dead box). His choice: 'resume tomorrow, stricter'
- restart on 17 Dec at 20 a day, count only bounces since the restart, and stricter addresses (no free personal
mailboxes, branch / department mailboxes held while a main address exists, seen on their site in the last 30 days)."""
from datetime import date

from tests.test_address_rules import contact, firm, live  # noqa: F401  (fixtures)
from tests.test_mail import SALES, _health, at, m  # noqa: F401  (fixtures)
from leadbot.outreach_mail import address_rules as A


def test_free_personal_mailbox_is_never_cold_emailed(live):
    c = contact(live, firm(live, "reputex.co.uk", "Reputex Property Solutions Ltd"), "nisaralvi347@gmail.com")
    assert "free personal mailbox" in A.static_hold(live, c)


def test_branch_mailbox_held_while_the_firm_publishes_a_main_address(live):
    fid = firm(live, "stonesresidential.co.uk", "Stones Residential")
    branch = contact(live, fid, "belsizepark@stonesresidential.co.uk", generic=0)
    assert A.static_hold(live, branch) is None                       # no main address: the branch box is all there is
    contact(live, fid, "info@stonesresidential.co.uk")
    assert "branch / department mailbox" in A.static_hold(live, branch)
    person = contact(live, fid, "richard@stonesresidential.co.uk", generic=0)
    live.db.execute("UPDATE contacts SET first_name='Richard' WHERE id=?", (person["id"],))
    person = live.db.one("SELECT * FROM contacts WHERE id=?", (person["id"],))
    assert A.static_hold(live, person) is None                       # a named person is still fine
    jane = contact(live, fid, "jane@stonesresidential.co.uk", generic=0)
    assert A.static_hold(live, jane) is None                         # a person's box (no name stored) is not a branch
    main = live.db.one("SELECT * FROM contacts WHERE email='info@stonesresidential.co.uk'")
    assert A.static_hold(live, main) is None


def test_seen_days_is_30(live):
    assert int(A.cfg(live).get("seen_days")) == 30


def _stop_on_bounce_rate(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import check_stop, mailbox_row
    m.settings.outreach_mailboxes = []
    daily_caps(m)
    for d, s, b in (("2026-12-14", 20, 1), ("2026-12-15", 20, 2), ("2026-12-16", 15, 1)):
        _health(m, SALES, d, s, bounces=b)
    check_stop(m, SALES, date(2026, 12, 16))
    r = mailbox_row(m, SALES)
    assert r["state"] == "stopped" and r["reason"].startswith("bounce rate") and r["stopped_until"] == "2026-12-23"


def test_restarts_on_rays_date_at_20_a_day_and_old_bounces_dont_re_trip(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import check_stop, mailbox_row, window_totals
    _stop_on_bounce_rate(m)
    assert daily_caps(m)[SALES] == 0                                 # 16 Dec: stopped
    m.now = lambda: at(2026, 12, 17, 9)
    assert daily_caps(m)[SALES] == 20                                # Ray's date and volume
    assert m.db.kv_get(f"manual_restart:{SALES}") == "2026-12-17"
    assert window_totals(m, SALES, date(2026, 12, 17))["bounces"] == 0
    check_stop(m, SALES, date(2026, 12, 17))
    assert mailbox_row(m, SALES)["state"] != "stopped"               # the old 4 bounces no longer count
    _health(m, SALES, "2026-12-17", 20)
    m.now = lambda: at(2026, 12, 18, 9)
    assert daily_caps(m)[SALES] == 20                                # still capped until 23 Dec
    m.now = lambda: at(2026, 12, 23, 9)
    assert daily_caps(m)[SALES] > 20 or daily_caps(m)[SALES] == 0    # back to the normal rules


def test_new_bounces_after_the_restart_still_stop_it(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import record_bounce
    _stop_on_bounce_rate(m)
    m.now = lambda: at(2026, 12, 17, 9)
    assert daily_caps(m)[SALES] == 20
    for _ in range(3):
        record_bounce(m, SALES)
    assert daily_caps(m)[SALES] == 0                                 # 3 hard bounces today: no more today


def test_other_mailboxes_and_other_stops_are_untouched(m):
    from leadbot.outreach_mail import daily_caps
    from leadbot.outreach_mail.caps import record_complaint
    m.settings.outreach_mailboxes = []
    daily_caps(m)
    record_complaint(m, SALES)                                       # a complaint stop is not Ray's bounce restart
    m.now = lambda: at(2026, 12, 17, 9)
    assert daily_caps(m)[SALES] == 0
