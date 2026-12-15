"""LCA, FIA, IPLA (live-checked 15 Dec, step 22) and TPO (sitemap + profiles, off until a profile is live-checked).
Saved page shapes from 15 Dec with made-up firms (real members may be on Ray's exclude / contacted lists)."""
import httpx

from urllib.parse import urlparse

from leadbot.finder import directories, guess
from leadbot.finder.directories import (
    clean_url,
    company_no_of,
    first_postcode,
    heading_cards,
    in_our_areas,
    sitemap_urls,
    slug_ok,
    slug_words,
)
from leadbot.finder.store import Store
from leadbot.tools.dircheck import select_options
from tests.test_finder import firm, mock


def cfg_of(name, **over):
    return dict(next(c for c in directories.DIRECTORIES if c["name"] == name), **over)


def serve(ctx, pages, seen):
    """pages: {path or path?query: html}; robots allow all; everything else 404."""
    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        key = req.url.path + ("?" + req.url.query.decode() if req.url.query else "")
        body = pages.get(key, pages.get(req.url.path))
        return httpx.Response(200, html=body) if body is not None else httpx.Response(404)
    mock(ctx, handler)


# ---------------------------------------------------------------- helpers
def test_small_helpers():
    assert clean_url("https://lossassessors.org/members/morgan-clark/?utm_source=directory") == \
        "https://lossassessors.org/members/morgan-clark/"
    assert clean_url("https://x.org/a/?page=2&utm_medium=x#top") == "https://x.org/a/?page=2"
    assert company_no_of("Registered name Springbok Ltd Company number: 9045757 Address") == "09045757"
    assert company_no_of("Company Registration No. SC123456") == "SC123456"
    assert company_no_of("no number here") is None
    assert first_postcode("Unit 2, Kestrel Court, BS20 7AN ... Footer: Salisbury SP1 2TJ") == "BS20 7AN"
    assert (in_our_areas("SE1 7PB"), in_our_areas("BS20 7AN"), in_our_areas(None)) == (True, False, None)
    assert sitemap_urls("<urlset><url><loc> https://a.uk/b/?x=1&amp;y=2 </loc></url></urlset>") == [
        "https://a.uk/b/?x=1&y=2"]


def test_slug_filter_uses_areas_and_london_districts(ctx):
    words = slug_words(ctx, "boroughs+towns")
    keep = ["https://www.tpos.co.uk/business-search/open-house-kingston-upon-thames/",
            "https://www.tpos.co.uk/business-search/london-block-management-ltd/",
            "https://www.tpos.co.uk/business-search/ewemove-guildford/",
            "https://www.tpos.co.uk/business-search/barking-lettings/"]
    drop = ["https://www.tpos.co.uk/business-search/fine-country-new-forest/",
            "https://www.tpos.co.uk/business-search/cheffins/",
            "https://www.tpos.co.uk/business-search/diamond-sales-lettings-hereford-ltd/",
            "https://www.tpos.co.uk/business-search/thamesmead-ish/"]          # 'thames' alone is not a place
    assert [u for u in keep + drop if slug_ok(u, words)] == keep


# ---------------------------------------------------------------- FIA (cards found by heading)
FIA_CARD = """<div><div><img src="/logo{i}.png" alt="{name}"></div>
  <div><h3>{name}</h3>
    <p><strong>Regions:</strong> {regions}</p><p><strong>Services:</strong> {services}</p>
    <p><strong>Accreditations:</strong> {acc}</p>
    <ul><li>{addr}</li><li>{phone}</li><li><a href="mailto:office@{dom}">Email us</a></li>{web}</ul></div></div>"""


def fia_card(i, name, regions, services, acc, addr, dom, web=True):
    return FIA_CARD.format(i=i, name=name, regions=regions, services=services, acc=acc, addr=addr,
                           phone="020 7000 000" + str(i), dom=dom,
                           web=f'<li><a href="https://{dom}" target="_blank">Visit Website</a></li>' if web else "")


FIA_P1 = "<div>" + "".join([
    fia_card(1, "Larkspur Fire Risk Consultants", "London & South East", "Consultancy",
             "BAFE SP205-Life Safety Risk Assessment", "4 Tanner Street, London, SE1 3LE", "larkspurfra.co.uk"),
    fia_card(2, "Pellow Alarms Ltd", "London & South East", "Installation", "BAFE SP203-1 (All Services)",
             "9 Mill Lane, Croydon, CR0 2AP", "pellowalarms.co.uk"),                        # not a risk assessor
    fia_card(3, "Glynmoor Fire Safety", "UK Wide", "Consultancy", "BAFE SP205-Life Safety Risk Assessment",
             "69 Maddox Street, Tonypandy, CF40 2RR", "glynmoorfire.co.uk"),               # outside our areas
]) + '<a href="#" class="js-more">Show more</a></div>'
FIA_P2 = "<div>" + "".join([
    fia_card(4, "Quillon Risk Assessment Services", "East of England", "Suppliers/Service Provider",
             "BAFE SP205-Life Safety Risk Assessment", "Unit 15, Bassett Park, Epping, CM16 6AA", "quillonrisk.co.uk"),
    fia_card(5, "Tarnwell Fire Consultancy", "South East", "Consultancy", "", "2 Bridge St, Guildford, GU1 4RY",
             "tarnwellfire.co.uk", web=False),                                               # no website: skipped
    fia_card(6, "Kingsmere University Estates Fire Team", "London & South East", "",
             "BAFE SP205-Life Safety Risk Assessment", "Gower St, London, WC1E 6BT", "kingsmere.ac.uk"),  # in-house
]) + "</div>"


def test_fia_heading_cards_from_fragment():
    got = heading_cards(FIA_P1, "https://www.fia.uk.com/memberDirectory/loadMore/?page=1", "h3")
    assert [(c["name"], c["postcode"]) for c in got] == [("Larkspur Fire Risk Consultants", "SE1 3LE"),
                                                         ("Pellow Alarms Ltd", "CR0 2AP"),
                                                         ("Glynmoor Fire Safety", "CF40 2RR")]
    assert directories.own_website(got[0]["links"], "www.fia.uk.com") == "https://larkspurfra.co.uk"
    assert "SP205" in got[0]["text"] and "SP205" not in got[1]["text"]
    # headings as plain siblings (no wrapper per card) still split into one card each
    flat = ('<div><h3>Alpha Fire</h3><p>Regions: London</p><a href="https://alphafire.co.uk">Visit Website</a>'
            '<h3>Beta Fire</h3><p>Regions: Wales</p></div>')
    got = heading_cards(flat, "https://www.fia.uk.com/", "h3")
    assert [(c["name"], c["text"]) for c in got] == [("Alpha Fire", "Alpha Fire Regions: London Visit Website"),
                                                     ("Beta Fire", "Beta Fire Regions: Wales")]
    assert got[1]["links"] == []


def test_fia_config_and_crawl_keeps_only_local_risk_assessors(ctx):
    fia = cfg_of("fia")
    assert fia["enabled"] and fia["card_heading"] == "h3" and len(fia["start_urls"]) == 15
    assert all("q=risk+assessment" in u and "LIVECHECK" not in u for u in fia["start_urls"])
    seen = []
    key = lambda u: urlparse(u).path + "?" + urlparse(u).query                      # noqa: E731
    serve(ctx, {key(fia["start_urls"][0]): FIA_P1, key(fia["start_urls"][1]): FIA_P2}, seen)
    ctx.tunables.set(["directories"], [dict(fia, start_urls=fia["start_urls"][:2])], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {
        "larkspurfra.co.uk", "quillonrisk.co.uk"}
    f = firm(ctx, "quillonrisk.co.uk")
    assert (f["name"], f["postcode"], f["segment"], f["source"]) == (
        "Quillon Risk Assessment Services", "CM16 6AA", "finders", "directory:fia")
    assert not any("larkspurfra" in u or "mailto" in u or "page=3" in u for u in seen)   # no card links fetched
    host = "www.fia.uk.com"
    verdicts = {c["name"]: directories.card_verdict(fia, c, host)[1]
                for c in heading_cards(FIA_P1 + FIA_P2, "https://www.fia.uk.com/", "h3")}
    assert verdicts == {"Larkspur Fire Risk Consultants": None, "Pellow Alarms Ltd": "card_keep filter",
                        "Glynmoor Fire Safety": "postcode outside our areas",
                        "Quillon Risk Assessment Services": None, "Tarnwell Fire Consultancy": "no website link",
                        "Kingsmere University Estates Fire Team": "name filter"}


# ---------------------------------------------------------------- LCA (listing -> profiles, name rules)
LCA_LIST = """<html><body><header><a href="/directory/">Browse Members</a></header><main><ul>
<li><a href="/company/aldwickwaterhygieneconsultants/">Aldwick Water Hygiene Consultants Ltd</a></li>
<li><a href="/company/brindlechemicalsltd/">Brindle Chemicals Ltd</a></li>
<li><a href="/company/coldharbourcoolingtowerservices/">Coldharbour Cooling Tower Services</a></li>
<li><a href="/company/dunmorecompliance/"><img src="/l.png" alt=""></a>
    <a href="/company/dunmorecompliance/">Dunmore Compliance Ltd</a></li>
<li><a href="/company/eskdalelegionellarisk/">Eskdale Legionella Risk Management</a></li>
<li><a href="/company/fernleighlaboratories/">Fernleigh Laboratories (Risk Assessment)</a></li>
</ul></main><footer><a href="https://www.linkedin.com/company/legionella-control-association-limited/">LinkedIn</a>
</footer></body></html>"""


def lca_profile(name, addr, site, regions):
    return f"""<html><body><header><a href="/">LCA</a></header><main><h1>{name}</h1>
<h2>Contact Details</h2><p>{addr}</p><p>01438 723733</p>
<p><a href="/cdn-cgi/l/email-protection#abc">[email&#160;protected]</a></p>
<p><a href="{site}" target="_blank">{site}</a></p>
<h2>Scope</h2><p>Legionella Risk Assessment; Hot and Cold Water Monitoring</p>
<h2>Regions covered</h2><p>{regions}</p></main>
<footer><a href="https://www.linkedin.com/company/legionella-control-association-limited/">LinkedIn</a></footer>
</body></html>"""


LCA_PAGES = {
    "/directory/": LCA_LIST,
    "/company/aldwickwaterhygieneconsultants/": lca_profile(
        "Aldwick Water Hygiene Consultants Ltd", "2 Kestrel Court, Harbour Road, Portishead, BS20 7AN",
        "http://www.aldwickwater.co.uk", "East Midlands, Eastern Region, London, South East, Wales"),
    "/company/dunmorecompliance/": lca_profile(
        "Dunmore Compliance Ltd", "40 Station Road, Sevenoaks, Kent, TN13 1XA", "https://dunmorecompliance.co.uk/",
        "London, South East"),
    "/company/eskdalelegionellarisk/": lca_profile(
        "Eskdale Legionella Risk Management", "1 Quay St, Carlisle, CA3 8AB", "https://eskdale-lrm.co.uk",
        "North West, Scotland"),                                                          # doesn't cover London
}


def test_lca_name_rules_profiles_postcode_and_region(ctx):
    lca = cfg_of("lca")
    assert lca["enabled"] and lca["start_urls"] == ["https://www.legionellacontrolassociation.co.uk/directory/"]
    seen = []
    serve(ctx, LCA_PAGES, seen)
    ctx.tunables.set(["directories"], [lca], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {
        "aldwickwater.co.uk", "dunmorecompliance.co.uk"}
    f = firm(ctx, "aldwickwater.co.uk")
    assert (f["name"], f["postcode"], f["segment"]) == ("Aldwick Water Hygiene Consultants Ltd", "BS20 7AN", "finders")
    fetched = [u for u in seen if "/company/" in u]
    assert not any(k in u for u in fetched for k in ("brindle", "coldharbour", "fernleigh"))   # dropped by name
    assert len([u for u in fetched if "dunmore" in u]) == 1                    # logo + name link = one profile
    assert any("eskdale" in u for u in fetched)                                # fetched, then dropped by region
    assert not any("linkedin" in u or "cdn-cgi" in u for u in seen)


def test_long_listing_resumes_where_the_page_cap_stopped(ctx):
    lca = cfg_of("lca")
    seen = []
    serve(ctx, LCA_PAGES, seen)
    ctx.tunables.set(["directories"], [lca], "test")
    ctx.tunables.set(["finder", "directory_pages_per_run"], 2, "test")      # listing + one profile per run
    first = directories.discover(ctx, Store(ctx), 10)
    second = directories.discover(ctx, Store(ctx), 10)
    third = directories.discover(ctx, Store(ctx), 10)
    doms = [ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in first + second + third]
    assert sorted(doms) == ["aldwickwater.co.uk", "dunmorecompliance.co.uk"]
    profiles = [u for u in seen if "/company/" in u]
    assert len(profiles) == len(set(profiles)) == 3                           # each profile fetched once
    kw = ctx.db.one("SELECT runs, last_run FROM keywords WHERE source='directory:lca'")
    assert kw["runs"] == 1 and kw["last_run"]                                # cooldown only once it was read to the end
    assert directories.discover(ctx, Store(ctx), 10) == []                    # now cooling down


# ---------------------------------------------------------------- IPLA (no website on profiles -> free guess)
IPLA_LIST = """<html><body><main>
<a href="/members/brackley-loss-assessors/?utm_source=directory">Brackley Loss Assessors</a>
<a href="/members/morwen-claims/?utm_source=directory">Morwen Claims</a>
<a href="/member-directory/?pg=2">2</a></main></body></html>"""


def ipla_profile(name):
    return f"""<html><body><main><h1>{name}</h1><p>Claim types: Fire, Flood, Escape of Water</p>
<p>Call the IPLA helpline on 01733 741740 to speak to this Loss Assessor.</p>
<a href="https://www.feefo.com/en-GB/reviews/{name.lower().replace(' ', '-')}">Feefo</a></main>
<footer><a href="https://webshapedesign.co.uk/web-design/">Web design</a>
<a href="https://webshapesystems.co.uk/">web development</a></footer></body></html>"""


def test_ipla_strips_utm_and_guesses_website(ctx, monkeypatch):
    ipla = cfg_of("ipla")
    assert ipla["enabled"] and ipla["guess_website"]
    seen, asked, proof = [], [], []
    serve(ctx, {"/member-directory/": IPLA_LIST,
                "/members/brackley-loss-assessors/": ipla_profile("Brackley Loss Assessors"),
                "/members/morwen-claims/": ipla_profile("Morwen Claims")}, seen)
    monkeypatch.setattr(directories, "GUESS", lambda c, name, no, pc: asked.append(name) or (
        "https://www.brackleyloss.co.uk/" if name == "Brackley Loss Assessors" else None))
    monkeypatch.setattr(directories, "PROOF_GUESS", lambda c, name, rx: proof.append((name, rx)) or None)
    ctx.tunables.set(["directories"], [ipla], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert [ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids] == ["brackleyloss.co.uk"]
    assert firm(ctx, "brackleyloss.co.uk")["segment"] == "event_driven"
    assert asked == ["Brackley Loss Assessors", "Morwen Claims"]               # feefo / designer links ignored
    assert proof == [("Morwen Claims", ipla["guess_proof"])]                   # fallback only when the guess fails
    assert not any("utm_source" in u for u in seen if "/members/" in u)


# ---------------------------------------------------------------- TPO (sitemap -> profiles)
TPO_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.tpos.co.uk/business-search/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/harlow-cross-lettings-croydon/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/vennor-homes-wimbledon/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/pentyrch-estates-cardiff/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/ravelin-block-management-london/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/stalbridge-lettings-bromley/</loc></url>
</urlset>"""


def tpo_profile(name, no, addr, site, sectors):
    return f"""<html><body><header><a href="https://portal.tpos.co.uk/auth/login/">Sign in</a>
<a href="/business-search/">Find a business</a></header><main><a href="/business-search/?">Back to search results</a>
<h1>{name}</h1><p>This business is registered with our service.</p>
<dl><dt>Registered name</dt><dd>{name}</dd><dt>Company number</dt><dd>{no}</dd>
<dt>Address</dt><dd>{addr}</dd><dt>Website</dt><dd><a href="{site}">{site}</a></dd>
<dt>Sectors</dt><dd>{sectors}</dd></dl></main>
<footer><p>The Property Ombudsman, Milford House, 43-55 Milford Street, Salisbury, SP1 2BP</p>
<p>Residential Lettings code of practice</p><a href="https://www.facebook.com/PropertyOmbudsman/">Facebook</a>
</footer></body></html>"""


TPO_PAGES = {
    "/businesses-sitemap39.xml": TPO_SITEMAP,
    "/business-search/harlow-cross-lettings-croydon/": tpo_profile(
        "Harlow Cross Lettings Ltd", "9045757", "12 High Street, Croydon, CR0 1NA", "http://www.harlowcross.co.uk",
        "Residential Lettings"),
    "/business-search/vennor-homes-wimbledon/": tpo_profile(
        "Vennor Homes Ltd", "11223344", "3 The Broadway, London, SW19 1RH", "https://vennorhomes.co.uk",
        "Residential Sales"),                                                           # sales only: dropped
    "/business-search/ravelin-block-management-london/": tpo_profile(
        "Ravelin Block Management Ltd", "SC612345", "PO Box, Glasgow, G2 4JR", "https://ravelinbm.co.uk",
        "Residential Leasehold Management (block/estate management)"),                # outside our areas
    "/business-search/stalbridge-lettings-bromley/": tpo_profile(
        "Stalbridge Lettings Ltd", "08765432", "1 Market Sq, Bromley, BR1 1NA", "https://stalbridgelettings.co.uk",
        "Residential Sales, Residential Lettings"),
}


def test_tpo_sitemap_profiles_company_number_and_filters(ctx):
    tpo = cfg_of("tpo")
    assert tpo["enabled"] is True and tpo["sitemap"] and tpo["render"] is False         # step 23
    assert tpo["start_urls"][0].endswith("businesses-sitemap39.xml")              # newest members first
    assert tpo["start_urls"][-1] == "https://www.tpos.co.uk/businesses-sitemap.xml"
    seen = []
    serve(ctx, TPO_PAGES, seen)
    ctx.tunables.set(["directories"], [dict(tpo, start_urls=tpo["start_urls"][:1])], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {
        "harlowcross.co.uk", "stalbridgelettings.co.uk"}
    f = firm(ctx, "harlowcross.co.uk")
    assert (f["name"], f["company_no"], f["postcode"], f["source"]) == (
        "Harlow Cross Lettings Ltd", "09045757", "CR0 1NA", "directory:tpo")
    assert not any("cardiff" in u for u in seen)                                    # slug prefilter: never fetched
    assert not any("portal.tpos" in u or "facebook" in u for u in seen)


def test_dircheck_reads_select_options():
    html = """<form><select name="regions"><option value="">All</option><option value="31">London &amp; South East
    </option></select><select id="cats"><option value="7">Fire Risk Assessment</option></select></form>"""
    assert select_options(html) == [("regions", [("", "All"), ("31", "London & South East")]),
                                    ("cats", [("7", "Fire Risk Assessment")])]


# ---------------------------------------------------------------- IPLA fallback: full name + loss-assessor wording
def home(body):
    return f"<html><head><title>x</title><script>var a='loss assessors';</script></head><body>{body}</body></html>"


def test_proof_guess_needs_full_name_and_trade_words(ctx, monkeypatch):
    sites = {
        "harrisbalcombe.co.uk": home("<h1>Harris Balcombe</h1><p>Chartered loss assessors acting for policyholders"
                                     " after fire and escape of water.</p>"),
        "harrisbalcombe.com": home("<h1>Harris Balcombe</h1><p>Loss assessors.</p>"),
        "harris-balcombe.co.uk": home("<p>Welcome to harris-balcombe.co.uk: loss assessors.</p>"),   # domain only
        "pellowgrange.co.uk": home("<h1>Pellow Grange</h1><p>Family solicitors.</p>"),               # no trade words
        "kestonfield.co.uk": home("<p>This domain is for sale. Kestonfield loss assessors</p>"),     # parked
    }
    fetched = []

    def handler(req):
        fetched.append(str(req.url))
        host = req.url.host.removeprefix("www.")
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, html=sites[host]) if host in sites and req.url.path == "/" else httpx.Response(404)

    mock(ctx, handler)
    rx = cfg_of("ipla")["guess_proof"]
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in sites)
    assert directories._proof_guess(ctx, "Harris Balcombe LLP", rx) == "https://harrisbalcombe.co.uk/"
    monkeypatch.setattr(guess, "resolves", lambda h: h == "harris-balcombe.co.uk")
    assert directories._proof_guess(ctx, "Harris Balcombe LLP", rx) is None       # the domain text doesn't count
    monkeypatch.setattr(guess, "resolves", lambda h: h.removeprefix("www.") in sites)
    assert directories._proof_guess(ctx, "Pellow Grange", rx) is None              # names it, but not an assessor
    assert directories._proof_guess(ctx, "Kestonfield", rx) is None                # parked page
    assert directories._proof_guess(ctx, "A B", rx) is None                        # too short to look up
    assert not any("/contact" in u for u in fetched)                               # homepages only
