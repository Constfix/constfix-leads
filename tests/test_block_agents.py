"""IMP1 (16 Dec, Ray: "block managers give the most jobs"): Companies House 'care of' fields carry the address after the
managing agent's name, so the biggest agents (121, 110, 78 blocks live) were never found. Names are cleaned, name
variants merge, old messy rows go stale, lost big agents get one more lookup, and verified block managers rank first."""
import pytest

from leadbot.finder import agents, ch_bulk, guess
from leadbot.finder.store import Store
from tests.test_finder_leads import day, rmc  # noqa: F401  fixtures
from tests.test_finder_supply import Web, mock, page


@pytest.mark.parametrize("raw,clean", [
    ("NEIL DOUGLAS BLOCK MANAGEMENT LIMITED PORTLAND HOUSE", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED"),
    ("SEARS MORGAN PROPERTY MANAGEMENT LTD SUITE A5 KEBBELL HOUSE", "SEARS MORGAN PROPERTY MANAGEMENT LTD"),
    ("ASPIRE BLOCK AND ESTATE MANAGEMENT LIMITED THE WENTA BUSINESS CENTRE", "ASPIRE BLOCK AND ESTATE MANAGEMENT LIMITED"),
    ("JFM BLOCK & ESTATE MANAGEMENT MIDDLESEX HOUSE", "JFM BLOCK & ESTATE MANAGEMENT"),
    ("GATEWAY PROPERTY MANAGEMENT GATEWAY HOUSE", "GATEWAY PROPERTY MANAGEMENT"),
    ("SAFE PROPERTY MANAGEMENT OFFICE", "SAFE PROPERTY MANAGEMENT"),
    ("ANDREW PURNELL & CO REAR OFFICE", "ANDREW PURNELL & CO"),
    ("CHANEYS LIMITED ROOM", "CHANEYS LIMITED"),
    ("C/O BAXTER LAMBERT", "BAXTER LAMBERT"),
    ("WHITE & SONS REEVE HOUSE", "WHITE & SONS"),
    ("COMMON GROUND CHILTERN HOUSE", "COMMON GROUND"),
    ("PROPERTY MANAGEMENT SOLUTIONS", "PROPERTY MANAGEMENT SOLUTIONS"),     # nothing to cut
    ("BISHOP & SEWELL LLP", "BISHOP & SEWELL LLP"),
    ("HAUS BLOCK MANAGEMENT", "HAUS BLOCK MANAGEMENT"),
    ("FLAT", ""), ("C/O", ""),
])
def test_clean_label(raw, clean):
    assert agents.clean_label(raw) == clean


def test_accountants_ending_in_tax_are_not_agents():
    assert agents.NOT_AGENT.search("EXPERTAX LIMITED")


def test_name_variants_with_addresses_merge_into_one_agent(day):
    ctx = day
    for i in range(3):
        rmc(ctx, f"J{i}", f"{i} JAY COURT RTM LTD", "JFM BLOCK & ESTATE MANAGEMENT MIDDLESEX HOUSE")
    for i in range(2):
        rmc(ctx, f"K{i}", f"{i} KAY COURT RTM LTD", "JFM BLOCK AND ESTATE MANAGEMENT")
    agents.refresh(ctx, force=True)
    rows = {r["key"]: r for r in ctx.db.all("SELECT * FROM ch_agents WHERE state != 'stale'")}
    assert rows["jfm block estate management"]["blocks"] == 5          # '&' and 'AND', address dropped


def test_old_messy_rows_go_stale_and_the_clean_agent_is_queued(day):
    ctx = day
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state) VALUES ('axe block management thomas house', "
                   "'AXE BLOCK MANAGEMENT LTD THOMAS HOUSE', 78, 'done')")
    ctx.db.kv_set("ch_agent:axe block management thomas house", "1")            # the old failed lookup
    for i in range(4):
        rmc(ctx, f"X{i}", f"{i} AXE COURT RTM LTD", "AXE BLOCK MANAGEMENT LTD THOMAS HOUSE")
    agents.refresh(ctx, force=True)
    st = {r["key"]: r["state"] for r in ctx.db.all("SELECT key, state FROM ch_agents")}
    assert st["axe block management thomas house"] == "stale"
    assert st["axe block management"] == "new"
    assert [r["key"] for r in agents.queue(ctx, 10)] == ["axe block management"]
    assert all(r["state"] != "stale" for r in agents.top(ctx, 10))


def test_big_lost_agents_get_one_more_lookup(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = None
    for i in range(6):
        rmc(ctx, f"L{i}", f"{i} LORN COURT RTM LTD", "LORNHAM ESTATES LTD")      # clean label, lookup failed before
    for i in range(2):
        rmc(ctx, f"M{i}", f"{i} MINI COURT RTM LTD", "MINI ESTATES LTD")          # small: no retry
    agents.refresh(ctx, force=True)
    ctx.db.execute("UPDATE ch_agents SET state='done'")
    ctx.db.kv_set("ch_agent:lornham estates", "1")
    ctx.db.kv_set("ch_agent:mini estates", "1")
    web = Web({"lornhamestates.co.uk": (200, page("<h1>Lornham Estates - block management</h1>"), 0)})
    monkeypatch.setattr(guess, "resolves", web.resolves)
    mock(ctx, web.handler)
    ctx.db.kv_set("ch_bulk_job_at", ctx.now().isoformat())
    ids = agents.discover(ctx, Store(ctx), 10)
    doms = {ctx.db.scalar("SELECT domain FROM firms WHERE id=?", (i,)) for i in ids}
    assert "lornhamestates.co.uk" in doms
    assert ctx.db.kv_get("ch_agent_retry:lornham estates") == "done"
    assert ctx.db.kv_get("ch_agent_retry:mini estates") is None
    assert agents.reopen_lost(ctx) == 0                                        # never a second retry


def test_reopened_agent_survives_a_new_days_refresh(day):
    ctx = day
    for i in range(6):
        rmc(ctx, f"L{i}", f"{i} LORN COURT RTM LTD", "LORNHAM LTD")
    agents.refresh(ctx, force=True)
    ctx.db.execute("UPDATE ch_agents SET state='done'")
    ctx.db.kv_set("ch_agent:lornham", "1")
    assert agents.reopen_lost(ctx) == 1
    agents.refresh(ctx, force=True)
    assert ctx.db.scalar("SELECT state FROM ch_agents WHERE key='lornham'") == "new"


def test_bulk_rmc_rows_use_the_clean_agent_name(day, monkeypatch):
    ctx = day
    ctx.settings.companies_house_key = None
    rmc(ctx, "P0", "1 PEAR COURT RTM LTD", "PEMBROKE PROPERTY MANAGEMENT FOUNDATION HOUSE")
    rec = ch_bulk._agent_record(ctx, Store(ctx), {"care_of": "PEMBROKE PROPERTY MANAGEMENT FOUNDATION HOUSE",
                                                  "post_town": "London"})
    assert rec["name"] == "PEMBROKE PROPERTY MANAGEMENT"


# ---------------------------------------------------------------- block managers first in the forms queue
def test_block_manager_factor(ctx):
    from leadbot.checker import rules
    ev = {}
    assert rules.block_manager_factor(ctx, "core", "block manager", None, "", ev) == 1.4 and ev["block_manager"]
    assert rules.block_manager_factor(ctx, "core", None, None, "Acme | Block & Estate Management in Hackney") == 1.4
    assert rules.block_manager_factor(ctx, "core", "letting agent", "managing agent (12 block companies care of it)",
                                      "Acme Lettings") == 1.4                    # found behind block companies
    assert rules.block_manager_factor(ctx, "core", "letting agent that manages property", None, "Acme Lettings") == 1.0
    assert rules.block_manager_factor(ctx, "finders", "block manager", None, "") == 1.0   # only core by default
    assert rules.block_manager_factor(ctx, None, "block manager", None, "") == 1.0


def test_verified_block_manager_outscores_an_equal_letting_agent(ctx):
    from tests.test_fact_fallback import CONTACT_FORM, DOM, HOME, add, row, web  # noqa: F401
    import httpx, sys
    from leadbot.checker import apis, check_firm
    from leadbot.http import PoliteFetcher
    CH = {"company_name": "QUILL BLOCK MANAGEMENT LTD", "company_number": "07654321", "company_status": "active",
          "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"}}
    LET = HOME.replace("Block management for leaseholders", "Lettings and property management for landlords") \
              .replace("Block management and RTM managing agent.", "Lettings and property management.") \
              .replace("| Block management", "| Lettings").replace("Quill Block Management", "Quill Lettings")
    sites = {"quillblocks.co.uk": {"/": HOME, "/contact-us": CONTACT_FORM},
             "quillletting.co.uk": {"/": LET, "/contact-us": CONTACT_FORM}}

    def handler(req):
        host, path = req.url.host, req.url.path
        if host == "api.company-information.service.gov.uk":
            return httpx.Response(200, json=CH) if path.startswith("/company/") else httpx.Response(200, json={"items": []})
        pages = sites.get(host.removeprefix("www."), {})
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")
    import tempfile, pathlib
    ctx.fetcher = PoliteFetcher(pathlib.Path(tempfile.mkdtemp()) / "cache", per_host_delay=0,
                                client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    ctx.settings.companies_house_key = "chkey"
    ctx.settings.millionverifier_key = None
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(apis, "mx_lookup", lambda d: True)
    mp.setitem(sys.modules, "leadbot.forms", None)
    try:
        a = add(ctx)
        b = ctx.db.insert("INSERT INTO firms(name, domain, website, source) VALUES ('Quill Lettings', "
                          "'quillletting.co.uk', 'https://quillletting.co.uk/', 'test')")
        assert check_firm(ctx, a) == "verified" and check_firm(ctx, b) == "verified"
        sa, sb = row(ctx, a)["score"], row(ctx, b)["score"]
        assert sa > sb and abs(sa / sb - 1.4) < 0.02, (sa, sb)
    finally:
        mp.undo()
