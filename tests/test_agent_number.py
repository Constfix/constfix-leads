"""ENH1 (16 Dec): a managing agent found through Companies House block companies comes with a company number; it proves
the firm is a company (PECR) only when the match is solid - ACTIVE company, its number or exact name on the site,
nothing naming another entity. Evidence 'ch_agent_number'. Offline (fake site + Companies House)."""
import pytest

from leadbot.checker import check_firm, fixflags, namepostcode as ndp
from leadbot.checker.check import NOT_CORPORATE
from tests.test_namepostcode import ARCHMARK, CH_NO, DOM, event, home, row, site, web  # noqa: F401  (web: fixture)

PROFILE = {"company_name": "ARCHMARK ABODES LTD", "company_number": CH_NO, "company_status": "active", "type": "ltd",
           "registered_office_address": {"postal_code": "DA1 1AA"}}           # registered at the accountant


def agent(ctx, ft="managing agent (40 block companies care of it)", **kw):
    cols = {"name": "ARCHMARK ABODES LTD", "domain": DOM, "website": f"https://{DOM}/", "source": "ch_bulk",
            "company_no": CH_NO, "firm_type": ft, "postcode": "DA1 1AA", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


@pytest.fixture
def ch(web):
    web["search"] = [{**ARCHMARK, "address": {"postal_code": "DA1 1AA"}}]
    web["ch"][CH_NO] = PROFILE
    return web


def test_agent_with_its_exact_name_on_the_site(ctx, ch):
    site(ch)
    fid = agent(ctx)
    assert check_firm(ctx, fid) == "verified"
    ev = event(ctx, fid, "verified")
    assert ev["corporate_via"] == "ch_agent_number"
    e = ev["corporate_evidence"]
    assert (e["proof"], e["company_no"], e["agent_blocks"]) == ("ch_agent_number", CH_NO, 40)
    assert "archmarkabodes" in e["name"]
    assert row(ctx, fid)["company_no"] == CH_NO


@pytest.mark.parametrize("status", ["dissolved", "liquidation"])
def test_company_not_active(ctx, ch, status):
    ch["ch"][CH_NO] = {**PROFILE, "company_status": status}
    site(ch)
    fid = agent(ctx)
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


def test_site_name_is_not_the_company(ctx, ch):
    dom = "acme-lettings-example.co.uk"
    ch["sites"][dom] = {"/": home(title="Acme Lettings | Block managers in Southwark"), "/about-us": "<p>x</p>",
                        "/contact-us": "<p>y</p>"}
    fid = agent(ctx, domain=dom, website=f"https://{dom}/")
    assert check_firm(ctx, fid) == "rejected"
    assert event(ctx, fid, "rejected")["ch_agent"].startswith("the site's own name is not exactly")


def test_another_entity_on_the_site(ctx, ch):
    site(ch, footer="Archmark Abodes is a trading name of Archmark Holdings Limited.")
    fid = agent(ctx)
    assert check_firm(ctx, fid) == "rejected"


def test_not_an_agent_gets_no_shortcut(ctx, ch):
    site(ch)
    fid = agent(ctx, ft=None, source="companies_house")
    assert check_firm(ctx, fid) == "rejected" and row(ctx, fid)["reject_reason"].startswith(NOT_CORPORATE)


def test_switch_off(ctx, ch, monkeypatch):
    monkeypatch.setitem(fixflags.ON, "ch_agent_number", False)
    site(ch)
    assert check_firm(ctx, agent(ctx)) == "rejected"


def test_number_on_the_site_is_the_strongest_sign(ctx, ch):
    from leadbot.checker.site import crawl
    ch["sites"][DOM] = {"/": home(title="AB Homes | Block managers", footer=f"Company no. {CH_NO}"),
                        "/about-us": "<p>x</p>", "/contact-us": "<p>y</p>"}
    s = crawl(ctx.fetcher, f"https://{DOM}/", DOM, name="AB Homes")
    v = ndp.agent_decide(ctx, {"id": None, "company_no": CH_NO, "firm_type": "managing agent (3 block companies care "
                               "of it)", "domain": DOM}, s)
    assert v.ok and v.evidence["name"] == "its company number is on the site"


def test_gap_lookup_brings_the_company_number(ctx):
    from leadbot.finder import ch_bulk, gap
    from leadbot.finder.store import Store
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, state) VALUES "
                   "('09999999', 'NEIL DOUGLAS BLOCK MANAGEMENT LIMITED', 'neil douglas block management', '68320', "
                   "'core', 'E1 1AA', 'done')")
    co = gap.agent_company(ctx, Store(ctx), "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED")
    assert (co["no"], co["postcode"]) == ("09999999", "E1 1AA")


def test_linked_agent_without_a_number_gets_it_from_the_register(ctx, ch):
    """Live: HAMILTON CHASE (56 blocks) came in from another source with no number; ch_agents links it."""
    from leadbot.finder import agents, ch_bulk
    site(ch)
    fid = agent(ctx, ft=None, source="forms_used", company_no=None, postcode=None)
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id) VALUES ('archmark abodes', "
                   "'ARCHMARK ABODES', 56, 'done', ?)", (fid,))
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, state) VALUES "
                   "(?, 'ARCHMARK ABODES LTD', 'archmark abodes', '68320', 'core', 'DA1 1AA', 'done')", (CH_NO,))
    assert check_firm(ctx, fid) == "verified"
    assert event(ctx, fid, "verified")["corporate_evidence"]["agent_blocks"] == 56


def test_agents_report_read_only(ctx, ch, monkeypatch):
    import argparse
    from leadbot.checker import apis
    monkeypatch.setitem(fixflags.ON, "ch_agent_number", False)
    monkeypatch.setitem(fixflags.ON, "name_domain_postcode", False)
    site(ch)
    fid = agent(ctx)
    assert check_firm(ctx, fid) == "rejected"
    monkeypatch.setitem(fixflags.ON, "ch_agent_number", True)
    monkeypatch.setattr(apis, "ch_profile", lambda c, no: apis._record(PROFILE))
    out = ndp.report(argparse.Namespace(days=7, n=100, ch_max=50, examples=5, agents=True,
                                        db=str(ctx.settings.db_path), cache=str(ctx.fetcher.cache_dir)))
    assert "1 are block-company managing agents. PASS 'ch_agent_number': 1" in out and "40 block companies" in out
    assert row(ctx, fid)["status"] == "rejected"
