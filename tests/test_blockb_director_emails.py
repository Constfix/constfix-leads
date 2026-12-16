"""Ray's rule 'never directors' emails' (lead 16 Dec, before the 17 Dec emails): a named address at a company is not
cold-emailed when the name is one of its Companies House officers (director / secretary / LLP member). First name +
surname: any officer with them; first name only: a CURRENT officer with that first name, or the firm's own name /
domain contains it (michael@michaelanthony.co.uk). Officers from the kv cache, else one Companies House call; any
doubt or failure -> treated as a director (fail closed). The firm then gets its general address, else it is held."""
import json
from datetime import datetime, timezone

import pytest

from leadbot.checker import apis
from leadbot.checker import officers as OF
from leadbot.outreach_mail.address_rules import send_hold
from leadbot.outreach_mail.common import pick_contact

pytestmark = pytest.mark.officers_real

DIR = {"name": "ANTHONY, Michael John", "role": "director", "resigned": False}
SEC = {"name": "KING, Christopher", "role": "secretary", "resigned": False}
OLD = {"name": "SMITH, John", "role": "director", "resigned": True}
LLP = {"name": "CAKIR, Levent", "role": "llp-designated-member", "resigned": False}
CORP = {"name": "ACME HOLDINGS LIMITED", "role": "corporate-director", "resigned": False}


@pytest.mark.parametrize("email,officers,hit", [
    ("michael@x.co.uk", [DIR], True),                 # first name of a current director
    ("m.anthony@x.co.uk", [DIR], True),
    ("manthony@x.co.uk", [DIR], True),
    ("michaelanthony@x.co.uk", [DIR], True),
    ("anthony@x.co.uk", [DIR], True),                 # surname alone
    ("john.anthony@x.co.uk", [DIR], True),            # his middle name + surname
    ("chris@x.co.uk", [SEC], True),                   # chris = Christopher, a secretary
    ("chris.king@x.co.uk", [SEC], True),
    ("john.smith@x.co.uk", [OLD], True),              # full name of a resigned director: still his
    ("john@x.co.uk", [OLD], False),                   # first name only: current officers only
    ("levent.cakir@x.co.uk", [LLP], True),            # LLP member
    ("emma@x.co.uk", [DIR, SEC], False),
    ("kris@x.co.uk", [SEC], False),                   # not 'chris'
    ("emma@x.co.uk", [CORP], False),                  # a corporate officer is no person
])
def test_matching(email, officers, hit):
    toks = OF.person_tokens(email)
    assert toks
    assert bool(OF.matches_officer(toks, officers)) is hit


@pytest.mark.parametrize("email", ["info@x.co.uk", "enquiries@x.co.uk", "lettings@x.co.uk", "islington@x.co.uk",
                                   "support@x.co.uk", "en3@x.co.uk", "sales@x.co.uk"])
def test_role_branch_and_odd_addresses_are_not_names(email):
    assert OF.person_tokens(email) == []


def _firm(ctx, name, domain, company_no="08123456", emails=()):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, company_no, "
                        "checked_at) VALUES (?,?,?, 'test', 'verified', 'email', 1, ?, datetime('now'))",
                        (name, domain, f"https://{domain}/", company_no))
    for e in emails:
        generic = e.split("@")[0] in ("info", "office", "enquiries")
        ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, first_name, source_url, source_kind, "
                      "published_on_own_site, mx_ok, verify_status) VALUES (?,?,?,?,?, 'own_site', 1, 1, 'good')",
                      (fid, e, int(generic), None if generic else e.split("@")[0].split(".")[0].title(),
                       f"https://{domain}/contact"))
    return fid


def _cache(ctx, no, items):
    ctx.db.kv_set(f"officers:{no}", json.dumps({"at": datetime.now(timezone.utc).isoformat(), "items": items}))


def _c(ctx, email):
    return ctx.db.one("SELECT * FROM contacts WHERE email=?", (email,))


def test_michael_at_michaelanthony_is_held_by_the_firms_own_name(ctx):
    ctx.settings.dry_run = False
    fid = _firm(ctx, "Michael Anthony Lettings", "michaelanthony.co.uk", emails=["michael@michaelanthony.co.uk"])
    _cache(ctx, "08123456", [])                                     # even with no officer listed
    why = send_hold(ctx, _c(ctx, "michael@michaelanthony.co.uk"))
    assert why and "firm's own name" in why
    assert pick_contact(ctx, fid) is None                           # no general address: held


def test_a_directors_address_falls_back_to_the_general_inbox(ctx):
    ctx.settings.dry_run = False
    fid = _firm(ctx, "Fortis Lettings", "fortisblock.co.uk", emails=["john@fortisblock.co.uk", "info@fortisblock.co.uk"])
    _cache(ctx, "08123456", [{"name": "WALKER, John", "role": "director", "resigned": False}])
    assert "Companies House officer (director)" in send_hold(ctx, _c(ctx, "john@fortisblock.co.uk"))
    assert pick_contact(ctx, fid)["email"] == "info@fortisblock.co.uk"     # old code: john@ (a named person first)


def test_a_staff_address_with_no_matching_officer_is_still_used(ctx):
    ctx.settings.dry_run = False
    fid = _firm(ctx, "Collins Residential", "collins-residential.co.uk", emails=["christi@collins-residential.co.uk"])
    _cache(ctx, "08123456", [{"name": "COLLINS, Peter", "role": "director", "resigned": False}])
    assert send_hold(ctx, _c(ctx, "christi@collins-residential.co.uk")) is None
    assert pick_contact(ctx, fid)["email"] == "christi@collins-residential.co.uk"


def test_fail_closed_without_a_company_number_key_or_lookup(ctx, monkeypatch):
    ctx.settings.dry_run = False
    _firm(ctx, "Avery Real Estate", "averyre.com", company_no=None, emails=["james@averyre.com"])
    assert "can't be checked" in send_hold(ctx, _c(ctx, "james@averyre.com"))
    _firm(ctx, "Smith Ericsson", "smithericsson.com", company_no="11223344", emails=["kris@smithericsson.com"])
    monkeypatch.setattr(ctx.settings, "companies_house_key", None, raising=False)
    assert "can't be checked" in send_hold(ctx, _c(ctx, "kris@smithericsson.com"))     # no key: no lookup
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)

    def boom(*a, **k):
        raise apis.APIError("Companies House HTTP 500")
    monkeypatch.setattr(apis, "_ch_get", boom)
    OF._FAILED.clear()
    assert "can't be checked" in send_hold(ctx, _c(ctx, "kris@smithericsson.com"))     # failed call: held


def test_one_lookup_is_cached_and_counted(ctx, monkeypatch):
    ctx.settings.dry_run = False
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    calls = []

    def fake(c, path, params=None):
        calls.append(path)
        return {"items": [{"name": "ERICSSON, Kristian", "officer_role": "director"},
                          {"name": "OLD, Person", "officer_role": "secretary", "resigned_on": "2020-01-01"}]}
    monkeypatch.setattr(apis, "_ch_get", fake)
    OF._FAILED.clear()
    _firm(ctx, "Smith Ericsson", "smithericsson.com", company_no="11223344",
          emails=["kris@smithericsson.com", "anna@smithericsson.com"])
    assert "officer (director)" in send_hold(ctx, _c(ctx, "kris@smithericsson.com"))   # kris = Kristian
    assert send_hold(ctx, _c(ctx, "anna@smithericsson.com")) is None
    assert calls == ["/company/11223344/officers"]                                     # one call, then the cache
    assert json.loads(ctx.db.kv_get("officers:11223344"))["items"][1]["resigned"] is True
    assert ctx.db.kv_get(f"officer_lookups:{ctx.now().date().isoformat()}") == "1"
    monkeypatch.setattr(OF, "OFFICER_LOOKUPS_PER_DAY", 1)
    _firm(ctx, "Other Ltd", "otherltd.co.uk", company_no="99887766", emails=["sam@otherltd.co.uk"])
    assert "can't be checked" in send_hold(ctx, _c(ctx, "sam@otherltd.co.uk"))        # the day's allowance used


def test_role_addresses_never_need_a_lookup(ctx, monkeypatch):
    ctx.settings.dry_run = False
    monkeypatch.setattr(ctx.settings, "companies_house_key", None, raising=False)
    fid = _firm(ctx, "UDL Estate Management", "udl-estatemanagement.co.uk", company_no=None,
                emails=["info@udl-estatemanagement.co.uk"])
    assert send_hold(ctx, _c(ctx, "info@udl-estatemanagement.co.uk")) is None
    assert pick_contact(ctx, fid)["email"] == "info@udl-estatemanagement.co.uk"


def test_officers_are_looked_up_before_the_window(ctx, monkeypatch):
    """Job hygiene (02:30) warms the cache for email-lane firms with named addresses - one call each, roles skipped."""
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    calls = []
    monkeypatch.setattr(apis, "_ch_get", lambda c, path, params=None: calls.append(path) or {"items": []})
    OF._FAILED.clear()
    _firm(ctx, "Smith Ericsson", "smithericsson.com", company_no="11223344", emails=["kris@smithericsson.com"])
    _firm(ctx, "UDL Estate Management", "udl.co.uk", company_no="55667788", emails=["info@udl.co.uk"])
    out = OF.warm(ctx)
    assert out["looked_up"] == 1 and calls == ["/company/11223344/officers"]
    assert OF.warm(ctx)["cached"] == 1 and len(calls) == 1


def test_no_lookup_when_the_day_count_cannot_be_kept(ctx, monkeypatch):
    """A read-only database (a diagnostics report over 500+ firms): no count can be kept, so no call is made."""
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    calls = []
    monkeypatch.setattr(apis, "_ch_get", lambda c, path, params=None: calls.append(path) or {"items": []})
    OF._FAILED.clear()
    real = ctx.db.kv_set

    def ro(key, value):
        if key.startswith("officer_lookups:"):
            raise RuntimeError("attempt to write a readonly database")
        return real(key, value)
    monkeypatch.setattr(ctx.db, "kv_set", ro)
    assert OF.officers(ctx, "11223344") is None and calls == []


def test_officer_lookups_live_inside_the_finders_allowance(ctx, monkeypatch):
    """Lead 16 Dec: officer look-ups never starve discovery - counted in finder_used:ch_requests (consumer 'officers'),
    at most 5% of finder.ch_requests_per_day, none once the day's allowance is used (fail closed)."""
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    monkeypatch.setattr(apis, "_ch_get", lambda c, path, params=None: {"items": []})
    OF._FAILED.clear()
    day = ctx.now().date()
    daily = int(ctx.tunables.get("finder", "ch_requests_per_day", default=2500))
    assert OF.officers(ctx, "11223344") == []
    assert ctx.db.kv_get(f"finder_used:ch_requests:{day}") == "1"
    assert ctx.db.kv_get(f"finder_used:ch_requests:officers:{day}") == "1"
    ctx.db.kv_set(f"finder_used:ch_requests:{day}", str(daily))                  # discovery used the day
    assert OF.officers(ctx, "22334455") is None                                   # no call: fail closed
    ctx.db.kv_set(f"finder_used:ch_requests:{day}", "10")
    ctx.db.kv_set(f"finder_used:ch_requests:officers:{day}", str(int(daily * OF.OFFICER_SHARE)))
    assert OF.officers(ctx, "33445566") is None                                   # its own share used
