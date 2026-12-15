"""Agent 13 (coordinator, 15 Dec): THE ROYAL PARKS LIMITED (royalparks.org.uk, ch_bulk, event_driven 'restoration
firm') got a form and an auto-reply from Visitor Support. Now:
- 'restoration firm' needs property-damage words next to it (fire, flood, water damage, insurance claims, disaster
  recovery, mould, make-safe), not heritage / park / habitat restoration;
- firm_types drop 'public_attraction' (parks, gardens, museums, galleries, zoos, cathedrals, visitor attractions);
- firm_types drop 'public_body' (Council, NHS, Police, Fire and Rescue Service, Borough of; royalparks.org.uk and
  .gov.uk / .nhs.uk / .police.uk domains), before the crawl and at the send gate;
- housing associations (Peabody), almshouses, schools and care homes are left alone."""
import sys

import httpx
import pytest

import leadbot.forms.captcha  # noqa: F401
from leadbot.checker import apis, check_firm, firm_types, rules
from leadbot.checker.gate import send_gate
from leadbot.http import PoliteFetcher

FORM = ('<form action="/send" method="post"><input name="name"><textarea name="message"></textarea>'
        '<button>Send</button></form>')

PARK_HOME = """<html><head><title>{name} | Plan your visit</title></head><body>
<nav><a href="/contact-us">Contact</a><a href="/visit">Plan your visit</a></nav>
<h1>Welcome to the park</h1>
<p>Plan your visit: opening times for the park and gardens, cafes and toilets.</p>
<p>Habitat restoration and the restoration of the historic rose garden are under way.</p>
<p>Our building surveyors look after the listed lodges; building surveyor reports guide the work.</p>
<p>Learning programmes for schools. Office: Old Police House, Hyde Park, London W2 2UH.</p>
<p>{name} Ltd. Registered in England and Wales No. 09999999.</p></body></html>"""

RESTORE_HOME = """<html><head><title>Rapid Restore | Fire and flood restoration in London</title></head><body>
<nav><a href="/contact-us">Contact</a></nav><h1>Fire and flood restoration specialists</h1>
<p>Water damage restoration and make-safe for insurers and loss adjusters across South London.</p>
<p>Opening times: Monday to Friday, 8am to 6pm.</p>
<p>Rapid Restore Ltd. Registered in England and Wales No. 08888881. 4 High Street, Croydon CR0 1AA.</p>
</body></html>"""

PEABODY_HOME = """<html><head><title>Peabody | Housing association in London</title></head><body>
<nav><a href="/contact-us">Contact</a></nav><h1>Homes for Londoners</h1>
<p>Peabody is a housing association. Residents can report a repair online.</p>
<p>Plan your visit to our community gardens: opening times for the gardens are on the noticeboard.</p>
<p>Peabody Trust is a registered society under the Co-operative and Community Benefit Societies Act 2014.
45 Westminster Bridge Road, London SE1 7JB.</p></body></html>"""

ALMS_HOME = """<html><head><title>The Bramble Almshouses | Almshouse charity in Hackney</title></head><body>
<nav><a href="/contact-us">Contact</a></nav><h1>Almshouse homes for older people</h1>
<p>The Bramble Almshouses is an almshouse charity. Plan your visit to the chapel on our open days;
opening times for the chapel garden are below.</p>
<p>The Bramble Almshouses is a charitable incorporated organisation. 2 Mare Street, London E8 1AA.</p>
</body></html>"""


@pytest.fixture
def web(ctx, tmp_path, monkeypatch):
    state = {"sites": {}, "ch": {}, "calls": []}

    def handler(req):
        host, path = req.url.host, req.url.path
        state["calls"].append(str(req.url))
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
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
    monkeypatch.setitem(sys.modules, "leadbot.forms", None)
    return state


def ch(name, no):
    return {"company_name": name, "company_number": no, "company_status": "active", "type": "ltd",
            "registered_office_address": {"postal_code": "W2 2UH"}}


def add(ctx, name, domain, **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "ch_bulk", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_royal_parks_is_dropped_before_any_fetch(ctx, web):
    web["sites"]["royalparks.org.uk"] = {"/": PARK_HOME.format(name="The Royal Parks"),
                                         "/contact-us": f"<html><body>{FORM}</body></html>"}
    fid = add(ctx, "THE ROYAL PARKS LIMITED", "royalparks.org.uk", segment="event_driven",
              firm_type="restoration firm", company_no="09999999")
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"].startswith("not a firm type that hires contractors (council / NHS")
    assert not web["calls"]                                         # no page fetched, no Companies House call


def test_park_style_site_on_another_domain_is_dropped_as_an_attraction(ctx, web):
    dom = "lambournepark.org.uk"
    web["sites"][dom] = {"/": PARK_HOME.format(name="Lambourne Park Charity"),
                         "/contact-us": f"<html><body>{FORM}</body></html>"}
    web["ch"]["09999999"] = ch("LAMBOURNE PARK CHARITY LTD", "09999999")
    fid = add(ctx, "Lambourne Park Charity", dom, segment="event_driven", firm_type="restoration firm")
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == \
        "not a firm type that hires contractors (park / garden / museum / visitor attraction)"
    # and the page itself would no longer make it a 'restoration firm'
    seg = rules.classify("lambourne park | plan your visit", PARK_HOME.lower())
    assert seg[1] != "restoration firm"


def test_park_page_words_drop_it_even_with_a_plain_name(ctx):
    text = PARK_HOME.format(name="Greenfields")
    v = firm_types.verdict(ctx, "Greenfields Estate Ltd", "greenfields | plan your visit", text, {"greenfields.org.uk"})
    assert v.drop and v.key == "public_attraction"                # 'schools' on the page does not rescue a park


def test_fire_and_flood_restoration_firm_is_kept(ctx, web):
    dom = "rapidrestore.co.uk"
    web["sites"][dom] = {"/": RESTORE_HOME, "/contact-us": f"<html><body><p>Opening times: 8am-6pm.</p>{FORM}"
                                                         f"</body></html>"}
    web["ch"]["08888881"] = ch("RAPID RESTORE LTD", "08888881")
    fid = add(ctx, "Rapid Restore", dom)
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]
    f = row(ctx, fid)
    assert (f["segment"], f["firm_type"], f["channel"]) == ("event_driven", "restoration firm", "form")


def test_peabody_is_kept(ctx, web):
    dom = "peabody.org.uk"
    web["sites"][dom] = {"/": PEABODY_HOME, "/contact-us": f"<html><body>{FORM}</body></html>"}
    fid = add(ctx, "Peabody Trust", dom)
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]
    assert row(ctx, fid)["segment"] == "core"


def test_almshouse_is_kept(ctx, web):
    dom = "bramblealmshouses.org.uk"
    web["sites"][dom] = {"/": ALMS_HOME, "/contact-us": f"<html><body>{FORM}</body></html>"}
    fid = add(ctx, "The Bramble Almshouses", dom)
    assert check_firm(ctx, fid) == "verified", row(ctx, fid)["reject_reason"]


@pytest.mark.parametrize("name,domain", [
    ("London Borough of Camden", "camden.example.co.uk"), ("Camden Council", "camdencouncil.co.uk"),
    ("NHS Property Services Ltd", "property.nhs.uk"), ("Barts NHS Trust", "barts.co.uk"),
    ("Metropolitan Police", "met.police.uk"), ("London Fire and Rescue Service", "lfrs.org.uk"),
    ("Acme Lettings", "acme.gov.uk"), ("Acme Lettings", "acme.nhs.uk"), ("Acme Lettings", "acme.police.uk"),
    ("THE ROYAL PARKS LIMITED", "royalparks.org.uk"), ("Acme", "www.royalparks.org.uk"),
])
def test_public_bodies_dropped_early(ctx, name, domain):
    v = firm_types.early(ctx, name, {domain})
    assert v.drop and v.key == "public_body"


@pytest.mark.parametrize("name,domain", [
    ("Councillor Lettings Ltd", "councillorlettings.co.uk"),     # 'Councillor' is not 'Council'
    ("Parks & Co Lettings", "parksandco.co.uk"),
    ("Heritage Surveyors Ltd", "heritagesurveyors.co.uk"),       # heritage building surveyors are finders
    ("Peabody Trust", "peabody.org.uk"),
    ("Kensington Tenants' Council", "ktc.org.uk"),               # tenants' bodies stay
    ("St Mary's School", "stmarys.org.uk"), ("Oak Lodge Care Home", "oaklodge.co.uk"),
    ("Royal Parkside Lettings", "royalparksidelettings.co.uk"),
])
def test_not_public_bodies(ctx, name, domain):
    assert not firm_types.early(ctx, name, {domain}).drop


def test_restoration_needs_property_damage_words():
    c = rules.classify
    assert c("acme", "habitat restoration and lake restoration. restoration of the rose garden.")[0] is None
    assert c("acme", "antique furniture restoration and fireplace restoration. stone restoration.")[0] is None
    assert c("acme", "it disaster recovery and data backup. server restoration.")[0] is None
    # a site has to say it more than once (segment score 2, unchanged)
    for t in ("fire and flood restoration. water damage restoration for insurers.",
              "restoration after flooding and fire damage. make-safe and restoration within hours.",
              "mould remediation and restoration. restoration for insurance claims.",
              "property disaster recovery for insurers. restoration of fire damaged homes."):
        assert c("acme", t)[:2] == ("event_driven", "restoration firm"), t


def test_gate_blocks_a_public_body_already_verified(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, fact_text, "
                        "fact_quote, fact_url) VALUES (?,?,?,?,?,?,1,?,?,?)",
                        ("THE ROYAL PARKS LIMITED", "royalparks.org.uk", "https://www.royalparks.org.uk/", "ch_bulk",
                         "contacted", "form", "The Royal Parks look after 5,000 acres", "x", "https://x"))
    for kind in ("first", "rotation"):
        ok, reason = send_gate(ctx, fid, "form", kind)
        assert not ok and "public body" in reason


def test_yaml_and_defaults_carry_the_new_rules():
    import yaml
    from pathlib import Path
    d = yaml.safe_load(Path("config/tunable.yaml").read_text())
    keys = [r["key"] for r in d["firm_types"]["drop"]]
    assert keys[:2] == ["public_body", "public_attraction"] and d["firm_types"] == firm_types.DEFAULTS
