"""B6 (16 Dec): tomorrow's 08:00 emails are not starved by the director rule. The 02:30 officer prefetch (officers.warm)
takes companies in the email lane's SEND ORDER (sender.candidates), so a small allowance is spent on the firms the
run reaches first; and a firm whose officer check is still pending is held and skipped - the next firm is sent."""
import pytest

from leadbot.checker import apis
from leadbot.checker import officers as OF
from leadbot.outreach_mail import sender
from tests.test_blockb_director_emails import _firm

pytestmark = pytest.mark.officers_real


def test_prefetch_follows_the_send_order_not_the_firm_ids(ctx, monkeypatch):
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    calls = []
    monkeypatch.setattr(apis, "_ch_get", lambda c, path, params=None: calls.append(path) or {"items": []})
    OF._FAILED.clear()
    late = _firm(ctx, "Older Firm", "olderfirm.co.uk", company_no="11111111", emails=["anna@olderfirm.co.uk"])
    first = _firm(ctx, "Newer Firm", "newerfirm.co.uk", company_no="22222222", emails=["j.hayes@newerfirm.co.uk"])
    monkeypatch.setattr(sender, "candidates", lambda c, n: [(first, "first"), (late, "first")])
    out = OF.warm(ctx, limit=1)                                  # an allowance for one company only
    assert out["looked_up"] == 1 and calls == ["/company/22222222/officers"]      # the firm sent first, not id order


def test_a_firm_whose_officer_check_is_pending_is_skipped_not_blocking(ctx, monkeypatch):
    from leadbot.outreach_mail.common import pick_contact
    blocked = _firm(ctx, "Pending Officers", "pendingofficers.co.uk", company_no="33333333",
                    emails=["j.hayes@pendingofficers.co.uk"])             # named only, no officers known: held
    ok = _firm(ctx, "Clear Firm", "clearfirm.co.uk", company_no="44444444", emails=["info@clearfirm.co.uk"])
    monkeypatch.setattr(OF, "officers", lambda c, no, lookup=True: None)   # nothing cached, no look-up possible
    assert pick_contact(ctx, blocked) is None                              # held (fail closed) ...
    assert pick_contact(ctx, ok)["email"] == "info@clearfirm.co.uk"        # ... and the next firm still goes
    import inspect
    src = inspect.getsource(sender.send_due)
    assert "contact = pick_contact(ctx, firm_id)" in src and "continue" in src   # send_due moves on past a held firm
