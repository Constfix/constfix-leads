"""LEAD3 16 Dec - Brave's API terms forbid storing a database of Search Results. Lead decision: a result is a
transient pointer; the bot keeps only what the firm's own site and Companies House show. Names come from
og:site_name / the firm's own title / the Companies House match, never a result title (BACKLOG bug 'Property Agent in
London · Greater London Properties'); existing firms are renamed once."""
import hashlib
import json

import pytest

from leadbot.checker import check_firm
from leadbot.checker.check import NAME_RECHECK
from leadbot.finder import brave
from tests.test_fact_fallback import CONTACT_FORM, DOM, HOME, add, row, web  # noqa: F401  fixtures


# ---------------------------------------------------------------- names from the firm's own page
def test_name_from_page_prefers_og_site_name_then_own_title():
    og = '<html><head><title>Home | Whatever</title><meta property="og:site_name" content="Lyndhurst Blocks">'
    assert brave.name_from_page(og, "block management Croydon", "lyndhurst.co.uk") == "Lyndhurst Blocks"
    t = "<html><head><title>Block Management Croydon | Lyndhurst Property Managers</title></head></html>"
    assert brave.name_from_page(t, "block management Croydon", "lyndhurst.co.uk") == "Lyndhurst Property Managers"
    t2 = "<html><head><title>Property Agent in London · Greater London Properties</title></head></html>"
    assert brave.name_from_page(t2, "property agent London", "glp.co.uk") == "Greater London Properties"


@pytest.mark.parametrize("html", [None, "", "<html><head><title>HOME</title></head></html>",
                                  "<html><head><title>London EC2M</title></head></html>"])
def test_no_usable_own_name_gives_none(html):
    assert brave.name_from_page(html, "block management London", "x.co.uk") is None


class _Page:
    def __init__(self, text, ok=True):
        self.text, self.ok = text, ok


class _Fetcher:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url):
        self.asked.append(url)
        if url in self.pages:
            return _Page(self.pages[url])
        return _Page("", ok=False)


def test_own_name_reads_only_the_firms_homepage_else_domain(ctx):
    ctx.fetcher = _Fetcher({"https://acme.co.uk/": '<meta property="og:site_name" content="Acme Estates">'})
    assert brave.own_name(ctx, "https://acme.co.uk/", "q", "acme.co.uk") == "Acme Estates"
    assert brave.own_name(ctx, "https://zeta.co.uk/", "q", "zeta.co.uk") == "zeta.co.uk"
    assert ctx.fetcher.asked == ["https://acme.co.uk/", "https://zeta.co.uk/"]


def test_title_name_splits_on_middle_dot():
    assert brave.title_name("Property Agent in London · Greater London Properties", "property agent London",
                            "glp.co.uk") == "Greater London Properties"


# ---------------------------------------------------------------- the checker replaces a domain placeholder
def _no_ch_name(monkeypatch):
    from leadbot.checker import check
    real = check._corporate

    def f(*a, **k):
        out = real(*a, **k)
        out.pop("ch_name", None)
        return out
    monkeypatch.setattr(check, "_corporate", f)


def test_domain_placeholder_is_renamed_from_companies_house(ctx, web):
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name=DOM, source="brave")
    assert check_firm(ctx, fid) == "verified"
    assert row(ctx, fid)["name"] == "Quill Block Management Ltd"
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,))["data"])
    assert ev["renamed_from"]["why"] == "the firm's domain (a web-search placeholder)"


def test_domain_placeholder_with_nothing_better_is_not_sent(ctx, web, monkeypatch):
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name=DOM, source="brave")
    _no_ch_name(monkeypatch)
    assert check_firm(ctx, fid) == "rejected"
    assert row(ctx, fid)["reject_reason"] == NAME_RECHECK
    assert not ctx.db.all("SELECT 1 FROM messages WHERE firm_id=?", (fid,))


def test_domain_named_firms_from_other_sources_are_left_alone(ctx, web):
    web["sites"][DOM] = {"/": HOME, "/contact-us": CONTACT_FORM}
    fid = add(ctx, name=DOM, source="directory:tpi")
    assert check_firm(ctx, fid) == "verified" and row(ctx, fid)["name"] == DOM


# ---------------------------------------------------------------- one-off rename of firms already found
def _cache(tmp_path, url, html):
    (tmp_path / (hashlib.sha256(url.encode()).hexdigest() + ".json")).write_text(
        json.dumps({"url": url, "final_url": url, "status": 200, "text": html}))


def _firm(ctx, name, dom, status, evidence=None, source="brave"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, keyword, status, corporate_evidence) "
                         "VALUES (?,?,?,?,?,?,?)", (name, dom, f"https://{dom}/", source, "property agent London",
                                                    status, json.dumps(evidence) if evidence else None))


@pytest.fixture
def swept(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(type(ctx.settings), "cache_dir", property(lambda self: tmp_path), raising=False)
    _cache(tmp_path, "https://own.co.uk/", '<meta property="og:site_name" content="Own Name Lettings">')
    ids = {
        "ch": _firm(ctx, "Property Agent in London · Greater London Properties", "glp.co.uk", "contacted",
                    {"companies_house": "GREATER LONDON PROPERTIES LIMITED"}),
        "own": _firm(ctx, "Lettings in Fulham | Own", "own.co.uk", "found"),
        "found": _firm(ctx, "Some Result Title", "bare.co.uk", "found"),
        "rejected": _firm(ctx, "Another Result Title", "rej.co.uk", "rejected"),
        "verified": _firm(ctx, "Verified Result Title", "ver.co.uk", "verified"),
        "contacted": _firm(ctx, "Contacted Result Title", "con.co.uk", "contacted"),
        "checked": _firm(ctx, "London EC2M", "fraserbond.com", "contacted"),     # live #43: CH name in its event
        "same": _firm(ctx, "same.co.uk", "same.co.uk", "found"),
        "places": _firm(ctx, "Places Title", "pl.co.uk", "found", source="places"),
    }
    ctx.db.log_event("verified", ids["checked"], "checker",
                     {"corporate_evidence": {"companies_house": "FRASER BOND LIMITED", "match": "name"}})
    return ids


def test_report_is_read_only_and_names_the_changes(ctx, swept):
    before = [dict(r) for r in ctx.db.all("SELECT * FROM firms ORDER BY id")]
    lines = brave.report_lines(ctx.db, ctx.settings.cache_dir)
    assert [dict(r) for r in ctx.db.all("SELECT * FROM firms ORDER BY id")] == before
    text = "\n".join(lines)
    assert "Firms found by web search: 8" in text and "not run yet" in text
    assert "Greater London Properties Ltd" in text or "Greater London Properties Limited" in text
    assert "Some Result Title" not in text                     # only new names are listed


def test_sweep_renames_once_and_keeps_no_result_title(ctx, swept):
    ids = swept
    res = brave.rename_sweep(ctx)
    assert res["looked"] == 8
    assert (res["rename"], res["placeholder"], res["recheck"], res["keep"]) == (3, 2, 1, 1)
    name = {k: row(ctx, i)["name"] for k, i in ids.items()}
    assert name["ch"] == "Greater London Properties Limited"         # Companies House match (any status)
    assert name["own"] == "Own Name Lettings"                         # its own home page (crawl cache)
    assert name["found"] == "bare.co.uk" and name["rejected"] == "rej.co.uk"   # domain placeholder
    assert name["verified"] == "ver.co.uk" and row(ctx, ids["verified"])["status"] == "found"   # back to the checker
    assert name["contacted"] == "Contacted Result Title"              # already messaged: kept, listed for the lead
    assert name["places"] == "Places Title"                           # other sources untouched
    assert name["checked"] == "Fraser Bond Limited"                   # the name the checker confirmed
    ev = json.dumps([dict(r) for r in ctx.db.all("SELECT * FROM events")], default=str)
    for old in ("Property Agent in London", "Lettings in Fulham", "Some Result Title", "Another Result Title",
                "Verified Result Title"):
        assert old not in ev
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='renamed' AND source='brave'") == 6
    assert brave.rename_sweep(ctx) is None                            # once only
    assert "ran " in "\n".join(brave.report_lines(ctx.db, ctx.settings.cache_dir))


def test_sweep_job_and_report_are_wired(ctx):
    from deploy.updater import core
    from leadbot import main
    assert any(j.name == "brave_names" for j in main.jobs(ctx))
    assert core.parse_request("leadbot finder.brave --report")
    with pytest.raises(SystemExit):
        brave.main([])                                               # never runs without --report
