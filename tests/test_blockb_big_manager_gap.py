"""Lead 16 Dec: Ray set forms.rotation_days to 7. The IMP4 switch (a big manager / portal user reached only by forms
gets its first email after the form gap) used rotation_days, so the big managers Ray formed on 8-9 Dec (#143 Aspire,
#243 Goodfellows, #335 Mylako, #367 Qbit, #500 Brookings) would have been cold-emailed on 17 Dec. Decoupled: the switch
uses forms.big_manager_email_gap_days (14); the form rotation stays 7 days."""
import datetime as dt
from pathlib import Path

import pytest

from leadbot.checker import big_managers as bm
from leadbot.checker import send_gate
from leadbot.checker.recover import waiting
from tests.test_big_managers import _contact, _firm, _form_sent

pytestmark = [pytest.mark.email_live, pytest.mark.live_rotation]      # the live limits file: rotation 7 days
ROOT = Path(__file__).resolve().parents[1]


def _at(ctx, monkeypatch, day):
    monkeypatch.setattr(ctx, "now", lambda: dt.datetime(*day, 9, 0), raising=False)


def test_live_limits_keep_the_week_rotation_and_a_fortnight_before_the_big_manager_email():
    from leadbot.limits import Limits
    lim = Limits(ROOT / "config" / "limits.yaml")
    assert int(lim.get("forms", "rotation_days")) == 7
    assert int(lim.get("forms", "big_manager_email_gap_days")) == 14


def test_big_manager_formed_on_9_dec_is_not_emailed_on_17_dec(ctx, monkeypatch):
    from leadbot.outreach_mail import sender
    assert int(ctx.limits.get("forms", "rotation_days")) == 7 and bm.email_gap_days(ctx) == 14
    fid = _firm(ctx, channel="email", status="contacted", big=121)
    _contact(ctx, fid, "info@quillbrookblocks.test")
    _form_sent(ctx, fid, "2026-12-09")
    _at(ctx, monkeypatch, (2026, 12, 17))
    ok, why = send_gate(ctx, fid, "email", "first")
    assert not ok and "14-day form gap" in why
    assert all(f != fid for f, _ in sender.candidates(ctx, 10))
    assert any("+14 days" in line for line in waiting(ctx))
    _at(ctx, monkeypatch, (2026, 12, 23))
    ok, why = send_gate(ctx, fid, "email", "first")
    assert ok, why
    assert (fid, "first") in sender.candidates(ctx, 10)


def test_ordinary_form_rotation_still_runs_every_seven_days(ctx, monkeypatch):
    fid = _firm(ctx, "Axeford Lettings Ltd", "axefordlets.test", channel="form", status="contacted", big=2)
    _form_sent(ctx, fid, "2026-12-09")
    _at(ctx, monkeypatch, (2026, 12, 15))
    ok, why = send_gate(ctx, fid, "form", "rotation")
    assert not ok and "7-day form rotation" in why
    _at(ctx, monkeypatch, (2026, 12, 16))
    assert "7-day form rotation" not in send_gate(ctx, fid, "form", "rotation")[1]


def test_a_missing_or_odd_setting_means_fourteen_days(ctx, monkeypatch):
    from types import SimpleNamespace

    class Lim:
        def __init__(self, forms):
            self.forms = forms

        def get(self, *keys, default=None):
            return self.forms if keys == ("forms",) else default
    for forms in ({"rotation_days": 7}, {"rotation_days": 7, "big_manager_email_gap_days": "x"},
                  {"big_manager_email_gap_days": 0}, None):
        assert bm.email_gap_days(SimpleNamespace(limits=Lim(forms))) == 14
    assert bm.email_gap_days(SimpleNamespace(limits=Lim({"big_manager_email_gap_days": 21}))) == 21
