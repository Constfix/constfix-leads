"""TPI member directory: config live-checked 15 Dec (step 21). Saved copy of the live HTML shape, with made-up
firms (real TPI members such as Brunsfield are on Ray's exclude / contacted lists and are rightly skipped)."""
import httpx

from leadbot.finder import directories
from leadbot.finder.directories import card_details, postcode_of
from leadbot.finder.store import Store
from tests.test_finder import firm, mock

CARD = """<div class="member-listing member-listing__company-member">
  <div class="member-listing__logo"><img src="/media/logos/{i}.png" alt=""></div>
  <div class="member-listing__member-name">{name}</div>
  <div class="member-listing__member-address">{addr}</div>
  <ul class="member-listing__links">
    <li><a href="https://www.{dom}/" target="_blank">www.{dom}</a></li>
    <li><a href="tel:02000000{i}">020 0000 00{i}</a></li>
    <li><a href="/cdn-cgi/l/email-protection#a1b2c3"><span class="__cf_email__" data-cfemail="a1b2c3">[email&#160;protected]</span></a></li>
  </ul>
  <h3>Ombudsman</h3><p>TPO</p>
</div>"""


def page(cards, next_page=None):
    nav = ('<nav class="pagination"><a href="?region=London&q=&services=&page=1#page-listing">1</a>'
           f'<a href="?region=London&q=&services=&page={next_page}#page-listing">{next_page}</a>'
           f'<a href="?region=London&q=&services=&page={next_page}#page-listing">Next</a></nav>' if next_page else "")
    return ('<html><body><header><a href="https://www.linkedin.com/company/tpi">LinkedIn</a></header>'
            '<main><p>Please wait while we search the Members Directory</p><p>We encountered an error.</p>'
            '<p>169 members found in London</p>' + "".join(cards) + nav + '</main></body></html>')


P1 = page([CARD.format(i=1, name="Thamesbank Block Management Ltd", dom="thamesbankbm.co.uk",
                       addr="13 Loudwwater Close, Delta Way, Sunbury on Thames, TW66DD"),
           CARD.format(i=2, name="Orchardgate Estates", dom="orchardgate-estates.com",
                       addr="13a Building Two, 190 New North Road, Canonbury Yard, London, N1 7BJ")], next_page=2)
P2 = page([CARD.format(i=3, name="Kestrelwood Property Management", dom="kestrelwoodpm.co.uk",
                       addr="Frameworks, 3rd Floor, 129 Oxford Street, London, W1D 2HZ")])


def test_tpi_config_is_live_checked_and_enabled():
    tpi = next(c for c in directories.DIRECTORIES if c["name"] == "tpi")
    assert tpi["enabled"] is True and tpi["render"] is False
    assert tpi["cards"] == "div.member-listing.member-listing__company-member"
    assert tpi["card_name"] == "div.member-listing__member-name"
    assert any("region=South+East" in u for u in tpi["start_urls"])
    # Live-checked directories are on (TPI step 21; LCA, FIA, IPLA step 22; TPO step 23), plus RICS (15 Dec evening:
    # office pages read via WebFetch; structure guards stop it if the live template differs).
    assert [c["name"] for c in directories.DIRECTORIES if c.get("enabled")] == ["tpi", "tpo", "lca", "fia", "ipla",
                                                                                 "rics"]


def test_tpi_cards_name_website_postcode():
    base = "https://www.tpi.org.uk/tpi-community/member-directory/?region=London&q=&services=&page=1"
    tpi = next(c for c in directories.DIRECTORIES if c["name"] == "tpi")
    got = card_details(P1, base, tpi["cards"], tpi["card_name"], tpi["card_address"])
    assert [(c["name"], directories.own_website(c["links"], "www.tpi.org.uk"), c["postcode"]) for c in got] == [
        ("Thamesbank Block Management Ltd", "https://www.thamesbankbm.co.uk/", "TW6 6DD"),
        ("Orchardgate Estates", "https://www.orchardgate-estates.com/", "N1 7BJ")]
    assert postcode_of("No postcode") is None


def test_tpi_crawl_follows_next_and_stores_firms(ctx):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\n")
        if req.url.path == "/tpi-community/member-directory/":
            return httpx.Response(200, html=P2 if req.url.params.get("page") == "2" else P1)
        return httpx.Response(404)

    mock(ctx, handler)
    tpi = next(c for c in directories.DIRECTORIES if c["name"] == "tpi")
    ctx.tunables.set(["directories"], [dict(tpi, start_urls=tpi["start_urls"][:1])], "test")
    ids = directories.discover(ctx, Store(ctx), 10)
    assert {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids} == {
        "thamesbankbm.co.uk", "orchardgate-estates.com", "kestrelwoodpm.co.uk"}
    f = firm(ctx, "kestrelwoodpm.co.uk")
    assert (f["name"], f["source"], f["postcode"], f["segment"]) == (
        "Kestrelwood Property Management", "directory:tpi", "W1D 2HZ", "core")
    assert any("page=2" in u for u in seen)                                     # followed "Next"
    assert not any("cdn-cgi" in u or "linkedin" in u for u in seen)             # no email/social fetches


def test_excluded_tpi_member_is_skipped(ctx):
    store = Store(ctx)
    assert store.add(name="Brunsfield Ltd", website="https://www.brunsfield.co.uk/", source="directory:tpi") is None
