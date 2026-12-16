"""ENH1 (16 Dec; Ray 03:00 "its about lead not category of lead"): limited-company landlords that own homes and let /
look after them themselves are leads (ranked by job potential); finance / investment-only firms are not; the
'property sourcing' drop spares firms that manage homes. Offline: the firm's site and Companies House are fakes."""
import json
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401  (site.py needs it; the fixture stubs the leadbot.forms package)
from leadbot.checker import apis, check_firm, fixflags, landlords
from leadbot.http import PoliteFetcher

NO = "02260743"
PROFILE = {"company_name": "X LTD", "company_number": NO, "company_status": "active", "type": "ltd",
           "registered_office_address": {"postal_code": "N12 0AA"}}
CONTACT = """<html><body><h2>Contact us</h2><p>Write to us below.</p>
<form action="/send" method="post"><input name="name"><textarea name="message"></textarea><button>Send</button></form>
</body></html>"""


def page(title, body, ltd="Dorchester Estates Ltd"):
    return f"""<html><head><title>{title}</title></head><body><nav><a href="/contact-us">Contact</a></nav>
<h1>{title.split('|')[0]}</h1>{body}
<footer><p>{ltd}, registered in England and Wales, company number {NO}. 10 High Road, London N12 0AA.</p>
<p>Tel: <a href="tel:02071234567">020 7123 4567</a></p></footer></body></html>"""


LANDLORD = page("Dorchester Estates | Homes in North London",
                "<p>Dorchester Estates is a family-owned property company. We own and manage a portfolio of 120 "
                "residential properties across Barnet and Finchley.</p><p>Homes available to rent now.</p>"
                "<p>Current tenants can report a repair online at any time.</p>")
SMALL_LANDLORD = page("Elm Lodge Homes | North London",
                      "<p>We are a small family landlord. We own two flats in Finchley.</p>"
                      "<p>Our tenants can report a repair by phone.</p>", ltd="Elm Lodge Homes Ltd")
FINANCE = page("Atlas Capital Partners | Insurance-linked capital",
               "<p>We provide capital to insurers and underwriting syndicates in the City of London.</p>"
               "<p>Our team has decades of experience with insurers and underwriting.</p>",
               ltd="Atlas Capital Partners Ltd")
LETTINGS_R2R = page("Hassle Free Lettings | Barnet",
                    "<p>Guaranteed rent for landlords: we take your property on a rent-to-rent basis, fully managed, "
                    "and look after the tenants and every repair.</p><p>Investment deals for portfolio landlords.</p>",
                    ltd="Hassle Free Lettings Ltd")
SOURCER = page("Deal Finders | Property sourcing",
               "<p>We source below market value deals for investors across the UK. BMV deals every week.</p>"
               "<p>Join our investor list for investment deals on properties to let and to rent.</p>",
               ltd="Deal Finders Ltd")


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"sites": {}, "ch": {NO: PROFILE}, "calls": []}

    def handler(req):
        host, path = req.url.host, req.url.path
        state["calls"].append(str(req.url))
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/") and path.count("/") == 2:
                d = state["ch"].get(path.rsplit("/", 1)[1])
                return httpx.Response(200, json=d) if d else httpx.Response(404, json={})
            return httpx.Response(200, json={"items": []})
        pages = state["sites"].get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")

    ctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)      # no Playwright in unit tests
    return state


def add(ctx, web, name, dom, html, **kw):
    web["sites"][dom] = {"/": html, "/contact-us": CONTACT}
    cols = {"name": name, "domain": dom, "website": f"https://{dom}/", "source": "companies_house", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def event(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND type=? ORDER BY id DESC LIMIT 1", (fid, typ))
    return json.loads(r["data"]) if r else {}


# ---------------------------------------------------------------- through the checker
def test_landlord_company_is_a_lead(ctx, web):
    fid = add(ctx, web, "DORCHESTER ESTATES LIMITED", "dorchesterestates.co.uk", LANDLORD)
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert (f["segment"], f["firm_type"], f["is_corporate"]) == ("core", landlords.LABEL, 1)
    ev = event(ctx, fid, "verified")
    assert ev["segment_from"] == "landlord" and "owns homes" in ev["landlord"]["why"]
    assert "landlord_factor" in ev


def test_landlord_switch_off_keeps_old_reject(ctx, web, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "landlords", False)
    fid = add(ctx, web, "DORCHESTER ESTATES LIMITED", "dorchesterestates.co.uk", LANDLORD)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith("no target segment fit")


def test_big_portfolio_ranks_above_two_flats(ctx, web):
    big = add(ctx, web, "DORCHESTER ESTATES LIMITED", "dorchesterestates.co.uk", LANDLORD)
    small = add(ctx, web, "ELM LODGE HOMES LTD", "elmlodgehomes.co.uk", SMALL_LANDLORD)
    assert check_firm(ctx, big) == "verified" and check_firm(ctx, small) == "verified"
    assert row(ctx, big)["score"] > row(ctx, small)["score"]
    assert event(ctx, big, "verified")["landlord_factor"] > event(ctx, small, "verified")["landlord_factor"]


def test_finance_firm_is_not_a_lead(ctx, web):
    """Live: ATLAS CAPITAL PARTNERS LTD was verified as an 'insurance broker' because its pages say insurers and
    underwriting; it provides capital and looks after no buildings."""
    fid = add(ctx, web, "ATLAS CAPITAL PARTNERS LTD", "atlascapitalpartners.co.uk", FINANCE)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == landlords.FINANCE_REASON


def test_letting_firm_mentioning_rent_to_rent_is_no_longer_dropped(ctx, web):
    fid = add(ctx, web, "HASSLE FREE LETTINGS LIMITED", "hasslefreelettings.co.uk", LETTINGS_R2R)
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["firm_type_kept"].startswith("manages homes")


def test_deal_sourcer_stays_dropped(ctx, web):
    fid = add(ctx, web, "DEAL FINDERS LTD", "dealfinders.co.uk", SOURCER)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == landlords.SOURCING_REJECT


# ---------------------------------------------------------------- the judgement on its own
def test_judge_signals():
    j = landlords.judge("X LTD", "", "We own a portfolio of 40 residential properties. Homes available to rent.")
    assert j.lead and "a portfolio of homes" in j.signals
    assert landlords.judge("X", "", "Our tenants can report a repair online. Flats to let in Barnet.").lead
    assert not landlords.judge("X", "", "We own a portfolio of 40 residential properties.").lead   # owns, nothing else
    assert not landlords.judge("X", "", "We invest in offices and logistics warehouses. Report a repair.").lead
    assert not landlords.judge("X", "", "We help landlords let their homes. Flats to let.").lead     # an agent's pitch


def test_finance_only():
    assert landlords.finance_only("ATLAS CAPITAL PARTNERS LTD", "", "We provide capital to insurers.")
    assert landlords.finance_only("Acme Ltd", "bridging finance and development finance for developers", "")
    assert not landlords.finance_only("CAPITAL FIRE SAFETY LTD", "fire risk assessments in london", "")
    assert not landlords.finance_only("CAPITAL PARTNERS LETTINGS", "", "Fully managed lettings and rent collection.")
    assert not landlords.finance_only("SMITH FINANCE HOLDINGS", "", "We own a portfolio of 30 homes. Our tenants "
                                                                     "can report a repair.")


def test_allowlisted_read_only_report():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core2", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core2"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.landlords --report --days 7 --examples 10\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.landlords --apply\n")


def test_old_none_from_the_ai_is_asked_again(ctx):
    from leadbot.checker import check
    ctx.db.kv_set("segai:a.co.uk", json.dumps({"segment": None, "firm_type": "property company", "at": "2026-12-15T10:00:00"}))
    ctx.db.kv_set("segai:b.co.uk", json.dumps({"segment": "core", "firm_type": "letting agent", "at": "2026-12-15T10:00:00"}))
    ctx.db.kv_set("segai:c.co.uk", json.dumps({"segment": None, "firm_type": "bakery", "at": "2026-12-15T10:00:00",
                                               "v": check.SEG_PROMPT_V}))
    assert check._seg_cache_get(ctx, "a.co.uk") is None
    assert check._seg_cache_get(ctx, "b.co.uk")["segment"] == "core"
    assert check._seg_cache_get(ctx, "c.co.uk")["firm_type"] == "bakery"


# ---------------------------------------------------------------- the one-off re-run + report
def test_sweep_and_report(ctx, web, monkeypatch, tmp_path):
    import argparse
    monkeypatch.setitem(fixflags.ON, "landlords", False)            # the old checks
    monkeypatch.setitem(fixflags.ON, "lettings_name", False)        # (BUG1's name rule would keep HASSLE FREE LETTINGS)
    a = add(ctx, web, "DORCHESTER ESTATES LIMITED", "dorchesterestates.co.uk", LANDLORD)
    b = add(ctx, web, "HASSLE FREE LETTINGS LIMITED", "hasslefreelettings.co.uk", LETTINGS_R2R)
    c = add(ctx, web, "DEAL FINDERS LTD", "dealfinders.co.uk", SOURCER)
    d = add(ctx, web, "ATLAS CAPITAL PARTNERS LTD", "atlascapitalpartners.co.uk", FINANCE)
    assert [check_firm(ctx, x) for x in (a, b, c, d)] == ["rejected", "rejected", "rejected", "verified"]
    monkeypatch.setitem(fixflags.ON, "landlords", True)
    out = landlords.report(argparse.Namespace(days=7, examples=10, db=str(ctx.settings.db_path),
                                              cache=str(ctx.fetcher.cache_dir)))
    assert "segment reject: NOW A TARGET TYPE" in out and "property sourcing drop: NOW A TARGET TYPE" in out
    assert "dorchesterestates.co.uk" in out and "ATLAS CAPITAL PARTNERS" in out
    assert (row(ctx, a)["status"], row(ctx, d)["status"]) == ("rejected", "verified")     # report changed nothing
    res = landlords.sweep(ctx, apply=True)
    assert (res["leads"], res["requeued"], res["finance_out"]) == (2, 2, 1)
    assert [row(ctx, x)["status"] for x in (a, b, c, d)] == ["found", "found", "rejected", "rejected"]
    assert row(ctx, d)["reject_reason"] == landlords.FINANCE_REASON
    assert check_firm(ctx, a) == "verified" and row(ctx, a)["firm_type"] == landlords.LABEL
    assert landlords.sweep(ctx, apply=True) is None                                     # each firm once
