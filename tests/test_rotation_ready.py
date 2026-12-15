"""Agent 7: rotation readiness for 22 Dec (Ray's 8-10 Dec wave): spread, audit section, forms_used pass, patches."""
import inspect
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from leadbot import audit, hygiene
from leadbot.context import UK
from leadbot.http import Page

FORM_OK = '{"has_form": true, "form_kind": "general", "captcha": false}'


def at(ctx, y, mo, d, h=7):
    ctx.now = lambda: datetime(y, mo, d, h, 0, tzinfo=UK)


def wave(ctx, n, day, start=0, **kw):
    """n of Ray's form firms contacted on `day` (contact_history, as imported from forms_used.csv)."""
    ids = []
    for i in range(start, start + n):
        dom = f"wave{i}.co.uk"
        cols = {"name": f"Wave {i} Lettings Ltd", "domain": dom, "website": f"https://{dom}/", "source": "forms_used",
                "status": "verified", "is_corporate": 1, "channel": "form", "form_url": f"https://{dom}/contact",
                "form_notes": FORM_OK, **kw}
        ids.append(ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                 list(cols.values())))
        ctx.db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) "
                      "VALUES (?,?,?,?,?)", (dom, cols["name"], "form", day, "forms_used:sent"))
    return ids


@pytest.fixture
def rctx(ctx, monkeypatch):
    monkeypatch.setattr(ctx.fetcher, "get", lambda url, use_cache=True: Page(url, url, 200, ""))
    ctx.settings.companies_house_key = None
    at(ctx, 2026, 12, 22)                                     # Tue 22 Dec, before the send window
    return ctx


class _FormsWindow:
    """ctx.limits with another forms.window. Since Ray's 15 Dec 17:40 message the live forms window is 24/7
    (bank holidays included); the spread logic is also checked on the old weekday window it was built for."""

    def __init__(self, base, window):
        self._base, self._window = base, window

    def get(self, *keys, default=None):
        if keys == ("forms", "window"):
            return self._window
        return self._base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self._base, name)


@pytest.fixture
def weekdays(rctx, monkeypatch):
    """Mon-Fri forms with bank holidays off and a 250 cap (the policy before 15 Dec 17:35)."""
    import leadbot.forms.caps as caps
    rctx.limits = _FormsWindow(rctx.limits, {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:30",
                                             "skip_bank_holidays": True})
    monkeypatch.setattr(caps, "forms_cap_today", lambda c: 250)
    return rctx


def test_working_days_skip_weekends_and_christmas(weekdays):
    days = hygiene.working_days(weekdays, date(2026, 12, 22), 6)
    assert days == [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 29),
                    date(2026, 12, 30), date(2026, 12, 31)]       # 25 Dec and 28 Dec are bank holidays


def test_working_days_follow_the_24_7_forms_window(rctx):
    from leadbot.forms.submit import forms_window
    win = forms_window(rctx)
    days = hygiene.working_days(rctx, date(2026, 12, 22), 7)
    if sorted(win["days"]) == list(range(7)) and win.get("skip_bank_holidays") is False:   # live config
        assert days == [date(2026, 12, 22) + timedelta(days=i) for i in range(7)]          # Christmas included
    assert all(d.weekday() in win["days"] for d in days)


def test_spread_under_the_live_forms_policy(rctx):
    from leadbot.forms.caps import forms_cap_today
    from leadbot.forms.submit import forms_window
    wave(rctx, 300, "2026-12-08")                                # due 22 Dec
    quota = int(forms_cap_today(rctx) * 0.4)
    out = hygiene.rotation_spread(rctx)
    assert out["quota"] == quota and out["firms"] == 300
    days = hygiene.working_days(rctx, date(2026, 12, 22), 3)
    plan = out["planned_by_day"]
    assert plan[days[0].isoformat()] == min(300, quota) and sum(plan.values()) == 300
    assert out["deferred"] == max(0, 300 - quota)
    if 5 in forms_window(rctx)["days"]:
        assert set(plan) <= {d.isoformat() for d in days}       # pushes go to the next calendar days


def test_spread_caps_rotation_share_oldest_first(weekdays):
    rctx = weekdays
    from leadbot.forms.caps import forms_cap_today
    a = wave(rctx, 300, "2026-12-08")                            # due 22 Dec
    b = wave(rctx, 50, "2026-12-09", start=300)                  # due 23 Dec
    quota = int(forms_cap_today(rctx) * 0.4)
    out = hygiene.rotation_spread(rctx)
    assert out["quota"] == quota == 100 and out["firms"] == 350
    plan = out["planned_by_day"]
    assert plan["2026-12-22"] == 100 and plan["2026-12-23"] == 100 and plan["2026-12-24"] == 100
    assert "2026-12-25" not in plan and "2026-12-28" not in plan
    assert sum(plan.values()) == 350 and out["deferred"] == 250
    # nobody before their 14-day date; pushes are at most 3 send days after their own due day
    for fid in a + b:
        d = rctx.db.kv_get(f"rot_defer:{fid}")
        if d:
            first = date(2026, 12, 22) if fid in a else date(2026, 12, 23)
            assert first < date.fromisoformat(d) <= hygiene.working_days(rctx, first, 4)[-1]
    # oldest contacts keep their day: all of 22 Dec's slots go to 8 Dec firms
    assert all(rctx.db.kv_get(f"rot_defer:{fid}") is None for fid in a[:100])
    assert all(rctx.db.kv_get(f"rot_defer:{fid}") for fid in b)
    # a firm that stops being a rotation firm loses its deferral
    rctx.db.execute("UPDATE firms SET status='dnc' WHERE id=?", (b[0],))
    hygiene.rotation_spread(rctx)
    assert rctx.db.kv_get(f"rot_defer:{b[0]}") is None


def test_spread_never_touches_captcha_or_emailed_only_firms(rctx):
    wave(rctx, 5, "2026-12-08", form_notes='{"has_form": true, "captcha": true}')
    eid = rctx.db.insert("INSERT INTO firms(name, domain, source, status, is_corporate, channel, form_url, form_notes) "
                         "VALUES ('Mail Only Ltd','mailonly.co.uk','test','verified',1,'form',"
                         "'https://mailonly.co.uk/c', ?)", (FORM_OK,))
    rctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                   (eid, "email", "first", "x", "sent", "2026-11-01 10:00:00"))
    assert hygiene.rotation_spread(rctx)["firms"] == 0


def test_forms_used_pass_counts(rctx):
    from leadbot.importer import import_forms_rotation
    n = import_forms_rotation(rctx.db, rctx.settings.seed_dir)
    rctx.db.execute("UPDATE firms SET name='Rendall and Rittner Lettings' WHERE id=(SELECT MIN(id) FROM firms "
                    "WHERE source='forms_used')")                    # a client slipped into Ray's list
    out = hygiene.forms_used_pass(rctx, pages=0)
    assert out["total"] == n > 900
    assert out["guard_excluded_now"] == 1 and out["status"].get("excluded") == 1
    assert sum(out["status"].values()) == n


def test_audit_rotation_section(weekdays):
    rctx = weekdays
    wave(rctx, 120, "2026-12-08")
    wave(rctx, 3, "2026-12-08", start=500, form_notes='{"has_form": true, "captcha": true}')
    rctx.db.execute("INSERT INTO firms(name, domain, source, status) VALUES ('Unchecked Ltd','unchecked.co.uk',"
                    "'forms_used','found')")
    rctx.db.execute("INSERT INTO firms(name, domain, source, status, reject_reason) VALUES ('Gone Ltd','gone.co.uk',"
                    "'forms_used','rejected','site unreachable or blocks bots (ConnectError)')")
    hygiene.rotation_spread(rctx)
    text = audit.rotation_report(audit.RODB(rctx.settings.db_path), rctx.limits, date(2026, 12, 15))
    assert "will rotate (verified, usable form, no CAPTCHA): 120" in text
    assert "not checked yet: 1" in text and "rejected: 1" in text and "CAPTCHA 3" in text
    assert "22/12:120/100" in text and "23/12:0/20" in text            # natural / planned after the spread
    assert "Pushed back by the spread: 20" in text and "[WARN] 1 firms still to check" in text


def test_audit_rotation_command_line(rctx):
    wave(rctx, 2, "2026-12-08")
    root = Path(__file__).resolve().parent.parent
    p = subprocess.run([sys.executable, "-m", "leadbot.audit", "rotation", "--db", str(rctx.settings.db_path)],
                       cwd=root, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "Rotation readiness" in p.stdout and "[PASS]" not in p.stdout.split("\n")[0], \
        p.stderr


# ------------------------------------------------------------------ patches for agent 2 (forms/submit.py)
from leadbot.forms import submit as _submit  # noqa: E402

DEFER_PATCHED = "rot_defer:" in inspect.getsource(_submit.rotation_due)
HOLIDAY_PATCHED = "bank holiday" in inspect.getsource(_submit._not_now)


@pytest.mark.skipif(not DEFER_PATCHED, reason="docs/patches/forms_rotation_defer.patch not applied yet")
def test_rotation_due_respects_the_spread(rctx):
    from leadbot.forms.submit import rotation_due
    ids = wave(rctx, 3, "2026-12-08")
    rctx.db.kv_set(f"rot_defer:{ids[0]}", "2026-12-23")
    assert ids[0] not in [r["id"] for r in rotation_due(rctx, 10)]
    at(rctx, 2026, 12, 23)
    assert ids[0] in [r["id"] for r in rotation_due(rctx, 10)]


@pytest.mark.skipif(not HOLIDAY_PATCHED, reason="docs/patches/forms_bank_holidays.patch not applied yet")
def test_no_forms_on_bank_holidays(weekdays):
    from leadbot.forms.submit import _not_now
    rctx = weekdays                                             # window with skip_bank_holidays (the default)
    at(rctx, 2026, 12, 25, 10)                                  # Friday, Christmas Day
    assert _not_now(rctx) == "bank holiday"
    at(rctx, 2026, 12, 24, 10)
    assert _not_now(rctx) is None


def test_bank_holidays_follow_the_forms_window_setting(rctx):
    from leadbot.forms.submit import _not_now, forms_window
    at(rctx, 2026, 12, 25, 10)                                  # Christmas Day
    skip = forms_window(rctx).get("skip_bank_holidays", True)
    assert (_not_now(rctx) == "bank holiday") == bool(skip)     # Ray 15 Dec 17:40: forms 24/7 -> false (they go)
