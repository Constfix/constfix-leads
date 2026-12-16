"""B6 (16 Dec, REVIEW1 N5 + N8). N5: a one-word mailbox that is a place AND a common surname (hayes@, walton@, sutton@,
holloway@, bedford@) gets the director check (held when the officers can't be checked); true district / role words
(wendover@, eastcote@) still need none. N8: TPO / RICS hosts (tpos.co.uk, ricsfirms.com, rics.org) are never a firm's
site and are never fetched - live #3404 'RICS Find a Surveyor' (ricsfirms.com) is rejected without a fetch."""
import pytest

from leadbot.checker import check
from leadbot.checker import officers as O
from leadbot.finder.store import site_blocked
from tests.test_b6_director_review1 import _firm


@pytest.mark.officers_real
@pytest.mark.parametrize("email", ["hayes@x.co.uk", "walton@x.co.uk", "sutton@x.co.uk", "holloway@x.co.uk",
                                   "bedford@x.co.uk"])
def test_a_place_that_is_a_common_surname_is_checked(ctx, email):
    assert O.person_tokens(email) == [email.split("@")[0]]
    assert O.director_hold(ctx, {"email": email}, _firm(ctx), lookup=False)       # held: can't be checked


@pytest.mark.parametrize("email", ["wendover@x.co.uk", "eastcote@x.co.uk", "lettings@x.co.uk"])
def test_districts_and_roles_still_need_no_check(email):
    assert O.person_tokens(email) == []


@pytest.mark.parametrize("host", ["ricsfirms.com", "www.ricsfirms.com", "tpos.co.uk", "www.tpos.co.uk", "rics.org",
                                  "find.rics.org"])
def test_terms_off_directory_hosts_are_never_a_firms_site(host):
    assert site_blocked(host)


def test_a_firm_on_a_terms_off_host_is_rejected_without_a_fetch(ctx, monkeypatch):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                        "('RICS Find a Surveyor', 'ricsfirms.com', 'https://www.ricsfirms.com/', 'brave', 'found')")
    monkeypatch.setattr(check, "crawl", lambda *a, **k: pytest.fail("ricsfirms.com fetched"))
    assert check.check_firm(ctx, fid) == "rejected"
    assert "terms forbid" in ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,))
