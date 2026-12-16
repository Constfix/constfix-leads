"""TPI member directory: config live-checked 15 Dec (step 21). Saved copy of the live HTML shape, with made-up
firms (real TPI members such as Brunsfield are on Ray's exclude / contacted lists and are rightly skipped)."""
import httpx

from leadbot.finder import agents, directories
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


def test_tpi_drops_cards_outside_our_areas_and_fixes_comma_typos(ctx):
    """IMP6 16 Dec: 28 of the first 72 TPI firms were rejected 'outside area' after a full site check; one member's
    website was typed 'deaconassetmanagement.co,uk' (ConnectError)."""
    tpi = next(c for c in directories.DIRECTORIES if c["name"] == "tpi")
    assert tpi["our_areas"] is True
    far = page([CARD.format(i=4, name="Seaside Block Management", dom="seasidebm.co.uk",
                            addr="1 Marine Parade, Brighton, BN2 1AA"),
                CARD.format(i=5, name="Kentish Estates", dom="kentishestates.co.uk",
                            addr="2 High Street, Sevenoaks, TN13 1AA"),
                CARD.replace("https://www.{dom}/", "https://www.deaconassetmanagement.co,uk").format(
                    i=6, name="Deacon Asset Management", dom="x", addr="Horsham, RH12 1AA")])
    host = "www.tpi.org.uk"
    got = {c["name"]: directories.card_verdict(tpi, c, host)
           for c in card_details(far, "https://www.tpi.org.uk/x", tpi["cards"], tpi["card_name"], tpi["card_address"])}
    assert got["Seaside Block Management"] == (None, "postcode outside our areas")
    assert got["Kentish Estates"] == ("https://www.kentishestates.co.uk/", None)
    assert got["Deacon Asset Management"] == ("https://www.deaconassetmanagement.co.uk", None)
    # Live, the typo hid that Ray already sent this firm a form on 9 Dec (forms_used); fixed, the store skips it.
    assert Store(ctx).add(name="Deacon Asset Management", website=got["Deacon Asset Management"][0],
                          source="directory:tpi") is None
    assert directories.fix_typo_host("https://www.ok-site.co.uk/a,b") == "https://www.ok-site.co.uk/a,b"


def _agent(ctx, key, label, blocks, state="new", **extra):
    agents.ensure_table(ctx)
    cols = {"key": key, "label": label, "blocks": blocks, "state": state, **extra}
    ctx.db.execute(f"INSERT INTO ch_agents({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                   tuple(cols.values()))


def test_agent_match_uses_clean_label_keys_and_trading_names(ctx):
    _agent(ctx, "ravensmoor block management", "RAVENSMOOR BLOCK MANAGEMENT LTD", 78)
    _agent(ctx, "corvale asset management", "CORVALE ASSET MANAGEMENT", 12)
    _agent(ctx, "hps", "HPS", 1)
    _agent(ctx, "old messy estates thomas house", "OLD MESSY ESTATES LTD THOMAS HOUSE", 40, state="stale")
    m = directories.agent_match
    assert m(ctx, "Ravensmoor Block Management Limited")["blocks"] == 78
    assert m(ctx, "M J Stapleford Property Management (Horsham) Ltd t/a Corvale Asset Management")["blocks"] == 12
    assert m(ctx, "Corvale Asset Management Trading As Corvale")["blocks"] == 12          # legal part first
    assert m(ctx, "HPS") is None                                   # too plain to tell two firms apart
    assert m(ctx, "Old Messy Estates Thomas House") is None        # stale (uncleaned) agent rows never match
    assert m(ctx, "Kestrelwood Property Management") is None and m(ctx, "") is None


def test_tpi_member_that_is_a_ch_agent_carries_its_block_count(ctx):
    """IMP6 16 Dec (Ray: more block managers from industry bodies): a TPI member that Companies House shows as the
    managing agent of block companies is checked sooner (found priority) and linked to its ch_agents row, so the
    verified-agent boost applies. The checker still decides PECR / area / do-not-contact as for any firm."""
    _agent(ctx, "ravensmoor block management", "RAVENSMOOR BLOCK MANAGEMENT LTD", 78, new_blocks=2)
    _agent(ctx, "corvale asset management", "CORVALE ASSET MANAGEMENT", 12)
    _agent(ctx, "hps", "HPS", 1)
    from leadbot.finder import ch_bulk                  # BLOCKLINE (lead 16 Dec): Ravensmoor's block companies are
    ch_bulk.ensure_table(ctx)                           # registered care of it at the card's postcode = strict proof
    for i in range(3):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, care_of, state) VALUES "
                       "(?, ?, ?, '98000', 'core', 'SW1V 1PX', 'RAVENSMOOR BLOCK MANAGEMENT LTD', 'done')",
                       (f"RV{i:06d}", f"{i} RAVEN COURT RTM LTD", f"{i} raven court rtm"))
    listing = page([CARD.format(i=1, name="Ravensmoor Block Management Limited", dom="ravensmoorbm.co.uk",
                                addr="Fenwick House, 2 Example Square, London, SW1V 1PX"),
                    CARD.format(i=2, name="M J Stapleford Property Management (Horsham) Ltd t/a Corvale Asset Management",
                                dom="corvaleam.co.uk", addr="Horsham, RH12 1AA"),
                    CARD.format(i=3, name="HPS", dom="hpsexample.co.uk", addr="London, N1 7BJ"),
                    CARD.format(i=4, name="Kestrelwood Property Management", dom="kestrelwoodpm.co.uk",
                                addr="129 Oxford Street, London, W1D 2HZ")])

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\n")
        if req.url.path == "/tpi-community/member-directory/":
            return httpx.Response(200, html=listing)
        return httpx.Response(404)

    mock(ctx, handler)
    tpi = next(c for c in directories.DIRECTORIES if c["name"] == "tpi")
    assert tpi["agent_hints"] is True
    ctx.tunables.set(["directories"], [dict(tpi, start_urls=tpi["start_urls"][:1])], "test")
    directories.discover(ctx, Store(ctx), 10)
    score = {d: firm(ctx, d)["score"] for d in ("ravensmoorbm.co.uk", "corvaleam.co.uk", "hpsexample.co.uk",
                                                "kestrelwoodpm.co.uk")}
    assert score["ravensmoorbm.co.uk"] > score["corvaleam.co.uk"]
    # lead 16 Dec: Corvale matches by its trading NAME only (no office postcode / number): linked as a hint, but its
    # 12 block companies never raise its priority (old: > kestrelwood)
    assert score["corvaleam.co.uk"] == score["kestrelwoodpm.co.uk"] == score["hpsexample.co.uk"]
    linked = {r["key"]: (r["firm_id"], r["state"]) for r in ctx.db.all("SELECT key, firm_id, state FROM ch_agents")}
    assert linked["ravensmoor block management"] == (firm(ctx, "ravensmoorbm.co.uk")["id"], "done")
    assert linked["corvale asset management"] == (firm(ctx, "corvaleam.co.uk")["id"], "done")
    assert linked["hps"] == (None, "new")
    how = {r["key"]: r["link_how"] for r in ctx.db.all("SELECT key, link_how FROM ch_agents")}
    assert how["ravensmoor block management"] == "name + office postcode (directory)"
    assert how["corvale asset management"] == "directory: name"
    f = firm(ctx, "corvaleam.co.uk")
    assert (f["source"], f["firm_type"]) == ("directory:tpi", "block / estate manager (TPI member)")   # unchanged
    found = ctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?", (firm(ctx, "ravensmoorbm.co.uk")["id"],))
    assert '"blocks": 78' in found and '"new_blocks": 2' in found
