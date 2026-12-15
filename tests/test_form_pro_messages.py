"""Ray (16 Dec 02:02): his chosen professional first form messages, full signature, no call-out price, no firm quote;
the Christmas one only in season."""
import datetime as dt

import pytest

from leadbot.facts import check_form_message
from leadbot.outreach_mail import writer as w

pytestmark = pytest.mark.pro_messages


def _firm(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, channel, is_corporate) "
                        "VALUES ('Quill Block Management', 'quillblocks.co.uk', 'https://quillblocks.co.uk/', 'test', "
                        "'verified', 'core', 'form', 1)")
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_every_pro_message_passes_and_has_no_price_or_quote():
    for label, (p1, p2) in w.FORM_PRO_VARIANTS.items():
        body = w._fit(None, p1, p2, "form")
        assert check_form_message(body).ok, (label, check_form_message(body).problems)
        assert body.startswith("Hello,\n\nI'm Ray, Manager at ConstFix Ltd")
        assert "£" not in body and "120" not in body and "I saw that" not in body
        assert "020 3290 8568" in body and "sales@constfix.co.uk" in body and "constfix.co.uk" in body
        assert "https://" not in body and "8144 8113" not in body and "info@" not in body
        assert "boiler" not in body.lower() and "gas" not in body.lower()
        assert w.words_before_signoff(body) <= w.FORM_MAX_WORDS


def test_pro_set_is_used_for_every_angle(ctx, monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 10, 0))
    f = _firm(ctx)
    seen = set()
    for angle in ("approved_contractor", "two_way_referrals", "reinstatement", "white_label"):
        monkeypatch.setattr(w, "angle_of", lambda c, firm, a=angle: a)
        for _ in range(3):
            label, body = w.form_first(ctx, f, None)
            ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, variant, body) VALUES (?, 'form', "
                           "'first', 'sent', ?, ?)", (f["id"], label, body))
            seen.add(label)
            assert label.startswith("form-pro-")
    assert seen == {"form-pro-1", "form-pro-2", "form-pro-3"}


def test_christmas_message_is_seasonal(ctx, monkeypatch):
    for day, has_xmas in ((dt.datetime(2026, 12, 16), True), (dt.datetime(2027, 1, 1), True),
                          (dt.datetime(2027, 1, 2), False), (dt.datetime(2027, 6, 1), False),
                          (dt.datetime(2027, 12, 1), True)):
        monkeypatch.setattr(w, "now_uk", lambda c, d=day: d)
        assert ("form-pro-1" in w.pro_labels(ctx)) is has_xmas, day


def test_old_angle_set_still_available_by_config(ctx, monkeypatch):
    real = ctx.limits.get

    class L:
        def get(self, *k, default=None):
            return "angles" if k == ("forms", "message_set") else real(*k, default=default)
    assert w._message_set(ctx) == "pro"                  # live config
    monkeypatch.setattr(ctx, "limits", L(), raising=False)
    label, _ = w.form_first(ctx, _firm(ctx), None)
    assert not label.startswith("form-pro-")
