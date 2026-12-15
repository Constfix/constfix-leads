"""Saved shapes of the live directory checks (15 Dec, steps 22-29) and the TPO second pass.
Firm names/places/postcodes are as seen live (step 29 dircheck output and spot checks of public pages); markup is a
faithful simplification of the page shape. Websites are placeholders so nothing here can be contacted."""
from leadbot.finder import directories
from leadbot.finder.directories import card_verdict, heading_cards, profile_details, slug_extra_ok
from leadbot.finder.store import Store
from tests.test_directory_registers import cfg_of, fia_card, serve, tpo_profile
from tests.test_finder import firm

SP205 = "BAFE SP205-Life Safety Risk Assessment"


def verdicts(cards):
    host = "www.fia.uk.com"
    return {c["name"]: (card_verdict(cfg_of("fia"), c, host)[1] or "kept") for c in cards}


# ---------------------------------------------------------------- FIA: live pages (q=risk assessment)
def page(rows):
    return "<div>" + "".join(fia_card(i, n, reg, "Consultancy", SP205, addr, f"fia-{i}.example", web)
                             for i, (n, reg, addr, web) in enumerate(rows)) + "</div>"


FIA_LIVE_P1 = page([                       # step 29 (14:42): 10 cards, 1 kept
    ("Fire Assessment Services UK Ltd", "Midlands", "Solihull, B90 2BJ", True),
    ("Fire Safety Assessments Ltd", "East of England", "Norwich, NR4 6UA", True),
    ("Martin Fire Risk Management Ltd", "Midlands", "Northampton, NN3 3ET", True),
    ("Millhaven Fire Risk Management Ltd", "Midlands", "Birmingham, B30 2QH", True),
    ("RM Risk Management Ltd", "Midlands", "Birmingham, B1 1BD", True),
    ("UK Risk Limited", "Midlands", "Burton, DE15 9TU", True),
    ("Wyvern Risk Management Ltd", "South West", "", True),
    ("CSAR Fire Ltd", "South West", "Yeovil, BA22 8RN", True),
    ("5 Steps Fire Safety Consultants", "Wales", "Porth, CF40 2RR", True),
    ("Anstey Horne & Co Ltd", "London & South East", "London, EC1Y 4UP", True),
])
FIA_LIVE_P2 = page([                       # WebFetch 15 Dec: region + postcode per card
    ("Arden Fire Health and Safety Limited", "Midlands", "Coventry, CV3 1HU", True),
    ("Ashby Fire Safety Services", "UK Wide", "Stevenage, SG1 6GX", True),
    ("Aventum Fire Limited", "London & South East", "London, EC1V 2NX", True),
    ("Benfield Fire Safety Ltd", "London & South East", "Chandler's Ford, SO53 3DA", True),
    ("Clear Safety Services Ltd", "London & South East", "Sandwich, CT13 9FF", True),
    ("Delva Patman Redler LLP T/A DPR", "London & South East", "London, EC3V 9DF", False),
    ("Fire Safety Partnership Ltd", "South West", "", True),
    ("FRSNI Ltd", "Northern Ireland", "Bangor, BT20 4LE", True),
    ("GF Fire Solutions Ltd", "London & South East", "Carshalton, SM5 4LQ", True),
    ("Imperium Fire Consultancy Ltd", "Midlands", "Northampton, NN2 6LX", True),
])
FIA_LIVE_P8 = page([
    ("MetroSRM", "London & South East,UK Wide", "London, SE1 8HP", True),
    ("Millwood Servicing Ltd", "London & South East,UK Wide", "Wallington, SM6 7AH", True),
    ("Mitie Security Ltd", "Midlands,UK Wide", "Derby, DE72 3SS", True),
    ("South East Fire Protection Ltd", "London & South East", "Horsham, RH13 6PT", True),
    ("ACT Fire Consultancy Ltd", "Scotland", "Glasgow, G2 1RW", True),
    ("Ahead Start Consulting", "London & South East", "Sheerness, ME12 4EN", True),
    ("Block Property Management Ltd", "North West", "Bury, BL9 0DZ", False),
])


def test_fia_live_page1_keeps_only_anstey_horne():
    v = verdicts(heading_cards(FIA_LIVE_P1, "https://www.fia.uk.com/memberDirectory/loadMore/?page=1", "h3"))
    assert [n for n, why in v.items() if why == "kept"] == ["Anstey Horne & Co Ltd"]
    assert v["Fire Safety Assessments Ltd"] == "postcode outside our areas"          # East of England but Norwich
    assert v["5 Steps Fire Safety Consultants"] == "card_keep filter"
    assert v["Fire Assessment Services UK Ltd"] == v["Wyvern Risk Management Ltd"] == "card_keep filter"


def test_fia_region_text_and_postcode_are_both_needed():
    """Region text alone would let in Southampton (SO53) and Kent-coast (CT13) firms outside our hour; postcode
    alone would let in a Midlands-labelled firm registered in our area. Live pages 2 and 8: about 3-4 of 10 kept."""
    v2 = verdicts(heading_cards(FIA_LIVE_P2, "https://www.fia.uk.com/", "h3"))
    assert {n for n, why in v2.items() if why == "kept"} == {
        "Ashby Fire Safety Services", "Aventum Fire Limited", "GF Fire Solutions Ltd"}
    assert v2["Benfield Fire Safety Ltd"] == v2["Clear Safety Services Ltd"] == "postcode outside our areas"
    assert v2["Delva Patman Redler LLP T/A DPR"] == "no website link"
    assert v2["Arden Fire Health and Safety Limited"] == "card_keep filter"
    v8 = verdicts(heading_cards(FIA_LIVE_P8, "https://www.fia.uk.com/", "h3"))
    assert {n for n, why in v8.items() if why == "kept"} == {
        "MetroSRM", "Millwood Servicing Ltd", "South East Fire Protection Ltd", "Ahead Start Consulting"}
    assert v8["Mitie Security Ltd"] == "postcode outside our areas"                    # 'UK Wide' but Derby


def test_fia_pages_stop_where_the_live_listing_ends():
    fia = cfg_of("fia")
    assert len(fia["start_urls"]) == 15 and fia["start_urls"][-1].endswith("page=15")   # live: page 12+ empty
    assert heading_cards("", "https://www.fia.uk.com/", "h3") == []


# ---------------------------------------------------------------- TPO: live profile (step 29)
def test_tpo_live_profile_london_block_management_kept(ctx):
    html = tpo_profile("London Block Management Ltd", "06881672", "Upper Street, London, N1 9PD",
                       "http://www.blockmanagement.example", "Residential Leasehold Management - Option A, "
                       "Residential Lettings")
    d = profile_details(ctx, cfg_of("tpo"), html, "https://www.tpos.co.uk/business-search/london-block-management-ltd/",
                        "www.tpos.co.uk")
    assert (d["name"], d["website"], d["postcode"], d["company_no"], d["why"]) == (
        "London Block Management Ltd", "http://www.blockmanagement.example", "N1 9PD", "06881672", None)


def test_tpo_live_profile_option_a_wording_counts_as_leasehold_management(ctx):
    """Live TPO profiles list 'Residential Leasehold Management - Option A' (e.g. Opus, Averys)."""
    html = tpo_profile("Opus Block Management Ltd", "17620937", "456 The Heart, Walton-on-Thames, KT12 1GE",
                       "https://www.opusblock.example", "Residential Leasehold Management - Option A, Freehold/Open Space")
    d = profile_details(ctx, cfg_of("tpo"), html, "https://www.tpos.co.uk/business-search/opus-block-management/",
                        "www.tpos.co.uk")
    assert d["why"] is None and d["postcode"] == "KT12 1GE"


# ---------------------------------------------------------------- TPO second pass (slugs without a place name)
def test_slug_extra_picks_management_words_not_sales_or_auctions():
    tpo = cfg_of("tpo")
    yes = ["white-dome-property-management", "opus-block-management", "gordon-lettings", "mulberry-pm",
           "gro-residential-management", "plym-lets", "kimmitt-lettings-management"]
    no = ["andrew-granger-co", "adams-jones-estate-agents", "town-country-property-auctions-bristol-west-of-england",
          "kpa-relocation-services", "nicola-powers-exp", "cheffins-4", "pentyrch-estates-cardiff",
          "mansell-mctaggart-haywards-heath-ltd", "host-student-limited"]
    url = "https://www.tpos.co.uk/business-search/{}/".format
    assert [s for s in yes + no if slug_extra_ok(tpo, url(s))] == yes


SECOND_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.tpos.co.uk/business-search/white-dome-property-management/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/gro-residential-management/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/averys-property-management/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/stalbridge-lettings-bromley/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/andrew-granger-co/</loc></url>
<url><loc>https://www.tpos.co.uk/business-search/huntons-auctions/</loc></url>
</urlset>"""
SECOND_PAGES = {
    "/businesses-sitemap39.xml": SECOND_SITEMAP,
    "/business-search/white-dome-property-management/": tpo_profile(
        "White Dome Property Management", "11909152", "25 The Quadrant, Richmond, TW9 1DJ",
        "https://www.whitedome.example", "Residential Sales, Residential Lettings, Residential Leasehold Management"),
    "/business-search/gro-residential-management/": tpo_profile(
        "Gro Residential Management Limited", "13088795", "11-12 Nelson Street, Hull, HU1 1XE",
        "https://www.gro-residential.example", "Residential Lettings"),                  # outside our areas
    "/business-search/averys-property-management/": tpo_profile(
        "Averys Property Management", "03579814", "81 Fulham Road, London, SW3 6RD",
        "https://www.averys.example", "Residential Leasehold Management - Option A"),
    "/business-search/stalbridge-lettings-bromley/": tpo_profile(
        "Stalbridge Lettings Ltd", "08765432", "1 Market Sq, Bromley, BR1 1NA", "https://stalbridgelettings.example",
        "Residential Lettings"),
}


def run_tpo(ctx, seen, cap):
    tpo = cfg_of("tpo", slug_extra_per_run=cap)
    ctx.tunables.set(["directories"], [dict(tpo, start_urls=tpo["start_urls"][:1])], "test")
    return directories.discover(ctx, Store(ctx), 10)


def test_tpo_second_pass_after_place_slugs_capped_and_resumed(ctx):
    seen = []
    serve(ctx, SECOND_PAGES, seen)
    ids = run_tpo(ctx, seen, cap=2)
    prof = [u.split("/business-search/")[1].strip("/") for u in seen if "/business-search/" in u]
    assert prof[0] == "stalbridge-lettings-bromley"                       # place-name slug first
    assert prof[1:] == ["white-dome-property-management", "gro-residential-management"]   # then 2 extras (cap)
    assert {firm(ctx, d)["source"] for d in ("stalbridgelettings.example", "whitedome.example")} == {"directory:tpo"}
    assert len(ids) == 2                                                  # Hull dropped: outside our areas
    assert not any(s in u for u in seen for s in ("andrew-granger-co", "huntons-auctions"))   # never fetched
    # next run carries on with the same sitemap (not cooled down) and fetches the third extra only
    seen.clear()
    ids2 = run_tpo(ctx, seen, cap=2)
    prof2 = [u.split("/business-search/")[1].strip("/") for u in seen if "/business-search/" in u]
    assert prof2 == ["averys-property-management"]
    assert [ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids2] == ["averys.example"]
    assert firm(ctx, "averys.example")["company_no"] == "03579814"
