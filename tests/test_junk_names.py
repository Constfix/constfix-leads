"""IMP6 (16 Dec): web-search firms named after their page title ('London EC2M', 'Brentwood Brentwood', 'HOME') are
renamed to their Companies House name or og:site_name before anything is sent; with neither they are rejected for a
re-check. Live examples from the server (diag 20261216-0350-imp6-a)."""
import json

import pytest

from leadbot.checker import check_firm, names
from leadbot.checker.check import NAME_RECHECK
from tests.test_fact_fallback import CONTACT_FORM, DOM, HOME, add, row, web  # noqa: F401  fixtures

PLACES = ["Brentwood", "Hammersmith and Fulham", "Kensington and Chelsea", "Chelmsford", "Croydon"]


@pytest.mark.parametrize("name", [
    "London EC2M", "Brentwood Brentwood", "Clerk to the Trustees", "HOME", "Managing agent", "Essex",
    "2 Year Guarantee", "Design, Install, Tiles, Online", "N1 7BJ", "Contact Us", "Property Management",
    "Lawson Rutter Estate Agents in Fulham, Hammersmith & West Kensington",
    "Ideal Serviced Accommodation In Brentwood For Contractors",
    "Bathroom Showroom London, Fulham, Wandsworth, Battersea", "Johns&Co: London Estate Agents",
    "Secretary to the Board", "Estate Agents in Croydon",
])
def test_page_titles_are_junk(name):
    assert names.junk_name(name, PLACES)


@pytest.mark.parametrize("name", [
    "Brentwood Lettings", "LMV Properties", "Leaders", "EC Residential", "AJ Premier Property", "Comfy Workers",
    "A Dandy Wren", "2ManageProperty", "ART-M Block Management", "Acorn Estate Management", "Fraser Bond",
    "Kinleigh Folkard & Hayward", "Chestertons", "Croydon Estates", "Quill Block Management",
    "London Residential Property Management Company Ltd", "Prime Location Lettings", "Pickwick Estates",
])
def test_real_names_are_kept(name):
    assert names.junk_name(name, PLACES) is None


@pytest.mark.parametrize("raw, nice", [
    ("FRASER BOND LIMITED", "Fraser Bond Limited"), ("LMV PROPERTIES LTD", "LMV Properties Ltd"),
    ("EC RESIDENTIAL LTD", "EC Residential Ltd"), ("SMITH & SONS (LONDON) LLP", "Smith & Sons (London) LLP"),
    ("ASH AND BOW MANAGEMENT LTD", "Ash and Bow Management Ltd"), ("Already Mixed Ltd", "Already Mixed Ltd"),
])
def test_companies_house_names_are_tidied(raw, nice):
    assert names.tidy_ch_name(raw) == nice


def test_better_name_prefers_companies_house_then_a_real_site_name():
    assert names.better_name("PICKWICK ESTATES LTD", "Pickwick") == ("Pickwick Estates Ltd", "companies_house")
    assert names.better_name(None, "Pickwick Estates") == ("Pickwick Estates", "og:site_name")
    assert names.better_name(None, "Home") is None            # og:site_name that is itself a page title
    assert names.better_name(None, "") is None


TITLE_HOME = HOME.replace("<title>Quill Block Management | Block management</title>", "<title>London EC2M</title>")


def test_junk_brave_name_is_renamed_from_companies_house(ctx, web):
    web["sites"][DOM] = {"/": TITLE_HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name="London EC2M", source="brave")
    assert check_firm(ctx, fid) == "verified"
    f = row(ctx, fid)
    assert f["name"] == "Quill Block Management Ltd"
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,))["data"])
    assert ev["renamed_from"] == {"name": "London EC2M", "why": "a postcode, not a name",
                                  "to": "Quill Block Management Ltd", "source": "companies_house"}


def test_junk_name_without_registered_name_uses_og_site_name(ctx, web, monkeypatch):
    from leadbot.checker import check
    page = TITLE_HOME.replace("</head>", '<meta property="og:site_name" content="Quill Blocks"></head>')
    web["sites"][DOM] = {"/": page, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name="Brentwood Brentwood", source="brave")
    real = check._corporate

    def no_ch_name(*a, **k):
        out = real(*a, **k)
        out.pop("ch_name", None)
        return out
    monkeypatch.setattr(check, "_corporate", no_ch_name)
    assert check_firm(ctx, fid) == "verified"
    assert row(ctx, fid)["name"] == "Quill Blocks"


def test_junk_name_with_nothing_better_is_not_sent(ctx, web, monkeypatch):
    from leadbot.checker import check
    web["sites"][DOM] = {"/": TITLE_HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name="HOME", source="brave")
    real = check._corporate

    def no_ch_name(*a, **k):
        out = real(*a, **k)
        out.pop("ch_name", None)
        return out
    monkeypatch.setattr(check, "_corporate", no_ch_name)
    assert check_firm(ctx, fid) == "rejected"
    f = row(ctx, fid)
    assert f["reject_reason"] == NAME_RECHECK and f["name"] == "HOME"
    assert not ctx.db.all("SELECT 1 FROM messages WHERE firm_id=?", (fid,))


def test_good_names_and_other_sources_are_left_alone(ctx, web):
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name="Quill Block Management", source="brave")
    assert check_firm(ctx, fid) == "verified" and row(ctx, fid)["name"] == "Quill Block Management"
    # a directory or Companies House firm keeps the name it came with, even an odd one
    ctx.db.execute("UPDATE firms SET name='Essex', source='directory:tpi', status='found' WHERE id=?", (fid,))
    assert check_firm(ctx, fid) == "verified" and row(ctx, fid)["name"] == "Essex"


def test_sweep_renames_or_sends_back_old_junk_names(ctx):
    ce = json.dumps({"quote": "x", "url": "u", "companies_house": "FRASER BOND LIMITED"})
    ins = "INSERT INTO firms(name, domain, website, source, status, corporate_evidence) VALUES (?,?,?,?,?,?)"
    a = ctx.db.insert(ins, ("London EC2M", "fraserbond.com", "https://fraserbond.com/", "brave", "verified", ce))
    b = ctx.db.insert(ins, ("HOME", "pickwickestates.co.uk", "https://pickwickestates.co.uk/", "brave", "verified",
                            json.dumps({"quote": "Pickwick Estates Ltd", "url": "u"})))
    c = ctx.db.insert(ins, ("Essex", "x-essex.co.uk", "https://x-essex.co.uk/", "brave", "contacted", None))
    d = ctx.db.insert(ins, ("LMV Properties", "lmv.co.uk", "https://lmv.co.uk/", "brave", "verified", None))
    e = ctx.db.insert(ins, ("Essex", "dir.co.uk", "https://dir.co.uk/", "directory:tpi", "verified", None))
    dry = names.sweep(ctx, apply=False)
    assert (dry["renamed"], dry["recheck"], dry["kept"]) == (1, 1, 1)
    assert row(ctx, a)["name"] == "London EC2M" and row(ctx, b)["status"] == "verified"     # dry run: no change
    names.sweep(ctx)
    assert row(ctx, a)["name"] == "Fraser Bond Limited" and row(ctx, a)["status"] == "verified"
    assert row(ctx, b)["status"] == "found" and row(ctx, b)["name"] == "HOME"
    assert row(ctx, c)["status"] == "contacted" and row(ctx, c)["name"] == "Essex"          # already messaged
    assert row(ctx, d)["name"] == "LMV Properties" and row(ctx, e)["name"] == "Essex"
    kinds = {r["type"] for r in ctx.db.all("SELECT type FROM events WHERE firm_id IN (?,?)", (a, b))}
    assert {"renamed", "name_recheck"} <= kinds


def test_sweep_takes_the_name_the_checker_confirmed_from_its_verified_event(ctx):
    """LEAD3 16 Dec (diag lead3-r-8): live, firms.corporate_evidence is empty for every web-search firm; the checker's
    Companies House name is in its 'verified' event. #43 'London EC2M' (fraserbond.com) was contacted under it."""
    ins = "INSERT INTO firms(name, domain, website, source, status, corporate_evidence) VALUES (?,?,?,?,?,?)"
    a = ctx.db.insert(ins, ("London EC2M", "fraserbond.com", "https://fraserbond.com/", "brave", "contacted", None))
    b = ctx.db.insert(ins, ("HOME", "pickwickestates.co.uk", "https://pickwickestates.co.uk/", "brave", "verified",
                            None))
    ctx.db.log_event("verified", a, "checker", {"corporate_evidence": {"companies_house": "FRASER BOND LIMITED"}})
    ctx.db.log_event("verified", b, "checker", {"corporate_evidence": {"companies_house": "PICKWICK ESTATES LTD"}})
    assert names.ch_name_checked(ctx.db, a) == "FRASER BOND LIMITED"
    res = names.sweep(ctx)
    assert (res["renamed"], res["recheck"], res["kept"]) == (2, 0, 0)
    assert row(ctx, a)["name"] == "Fraser Bond Limited" and row(ctx, a)["status"] == "contacted"
    assert row(ctx, b)["name"] == "Pickwick Estates Ltd" and row(ctx, b)["status"] == "verified"
