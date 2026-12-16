"""Lead 16 Dec (one-off): the 20 live 'name_only' links of 3+ block agents get ONE strict re-check - the postcodes the
checker already read on the firm's own site (stored, free), else the firm's own site read once (polite crawler): the
agent's office / registered postcode, or the agent's own company number. Proved -> a strict link (the line, the email
lane and the boost may use it); not proved -> nothing changes."""
import json

import httpx
import pytest

from leadbot.finder import agent_relink as R
from leadbot.finder import agents, ch_bulk
from tests.test_finder_supply import mock


def blocks(ctx, care_of, n, postcode, prefix):
    ch_bulk.ensure_table(ctx)
    for i in range(n):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, care_of, state) "
                       "VALUES (?,?,?,?,?,?,?,?)", (f"{prefix}{i:05d}", f"{i} {prefix} COURT RTM LTD", f"{i} court",
                                                    "98000", "core", postcode, care_of, "done"))


def linked(ctx, label, blocks_n, name, domain, how="name_only", postcode="E1 1AA", company_no=None):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, postcode, company_no) VALUES "
                        "(?,?,?,'test','verified',?,?)", (name, domain, f"https://{domain}/", postcode, company_no))
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id, link_how) VALUES (?,?,?,?,?,?)",
                   (agents.akey(label), label, blocks_n, "done", fid, how))
    return fid


def how(ctx, label):
    return ctx.db.scalar("SELECT link_how FROM ch_agents WHERE key=?", (agents.akey(label),))


SITES = {"birchblocks.test": "<html><head><title>Birch Block Management</title></head><body><h1>Birch Block "
                             "Management</h1><p>Our office: 5 High Street, London SE2 2BB</p></body></html>",
         "cedarblocks.test": "<html><head><title>Cedar Block Management</title></head><body><h1>Cedar Block "
                             "Management</h1><p>Office: 9 Low Road, London N9 9ZZ. Company no. 07123456</p></body></html>",
         "elmblocks.test": "<html><head><title>Elm Block Management</title></head><body><h1>Elm</h1><p>Registered in "
                           "England, company number 08111222. London NW1 1AA</p></body></html>"}


@pytest.fixture
def world(ctx):
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        page = SITES.get(req.url.host)
        return httpx.Response(200, html=page) if page and req.url.path in ("", "/") else httpx.Response(404)
    mock(ctx, handler)
    # A: proved by what the checker already read (stored) - no fetch
    blocks(ctx, "ACME BLOCK MANAGEMENT LTD", 6, "SE1 1AA", "AC")
    a = linked(ctx, "ACME BLOCK MANAGEMENT LTD", 6, "Acme Block Management Ltd", "acmeblocks.test")
    ctx.db.log_event("verified", a, "checker", {"postcodes": ["E1 1AA"], "postcodes_more": ["SE1 1AA"]})
    # B: proved by reading its own site (the office postcode is on it)
    blocks(ctx, "BIRCH BLOCK MANAGEMENT", 5, "SE2 2BB", "BI")
    linked(ctx, "BIRCH BLOCK MANAGEMENT", 5, "Birch Block Management", "birchblocks.test")
    # C: its site shows another postcode and number: not proved, nothing changes
    blocks(ctx, "CEDAR BLOCK MANAGEMENT", 4, "W5 5AA", "CE")
    linked(ctx, "CEDAR BLOCK MANAGEMENT", 4, "Cedar Block Management", "cedarblocks.test")
    # D: the agent's own company number on its site (the firm has no number of its own yet)
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, state) VALUES "
                   "('08111222', 'ELM BLOCK MANAGEMENT LTD', 'elm block management', '68320', 'core', 'HA1 1AA', 'done')")
    blocks(ctx, "ELM BLOCK MANAGEMENT LTD", 3, "HA1 1AA", "EL")
    linked(ctx, "ELM BLOCK MANAGEMENT LTD", 3, "Elm Block Management", "elmblocks.test")
    # untouched: a 2-block name link, a strict link, an 'unproved' link
    blocks(ctx, "FIR LETTINGS", 2, "SE1 1AA", "FI")
    linked(ctx, "FIR LETTINGS", 2, "Fir Lettings", "fir.test")
    linked(ctx, "GORSE BLOCK MANAGEMENT", 9, "Gorse Block Management", "gorse.test", how="company number (check)")
    linked(ctx, "HAZEL ESTATES", 9, "Hazel Estates", "hazel.test", how="unproved")
    return ctx, seen


def test_one_strict_recheck_promotes_only_the_proved(world):
    ctx, seen = world
    out = R.recheck_name_links(ctx)
    assert out == {"looked": 4, "proved": 3, "not_proved": 1, "fetched": 3}
    assert how(ctx, "ACME BLOCK MANAGEMENT LTD") == "name + office postcode (site re-check)"
    assert how(ctx, "BIRCH BLOCK MANAGEMENT") == "name + office postcode (site re-check)"
    assert how(ctx, "ELM BLOCK MANAGEMENT LTD") in ("company number (site re-check)",
                                                     "name + registered postcode (site re-check)")
    assert how(ctx, "CEDAR BLOCK MANAGEMENT") == "name_only"                           # not proved: unchanged
    assert (how(ctx, "FIR LETTINGS"), how(ctx, "GORSE BLOCK MANAGEMENT"), how(ctx, "HAZEL ESTATES")) == (
        "name_only", "company number (check)", "unproved")                             # never looked at
    assert "acmeblocks.test" not in seen and "fir.test" not in seen and "gorse.test" not in seen
    ev = [json.loads(r["data"]) for r in ctx.db.all("SELECT data FROM events WHERE type='agent_link_rechecked'")]
    assert {e["from"] for e in ev} == {"the checker's site read", "its own site"}
    assert R.recheck_name_links(ctx) == {"looked": 0, "proved": 0, "not_proved": 0, "fetched": 0}    # once
    assert ctx.db.kv_get("link_recheck:v1:cedar block management").startswith("not proved")


def test_proved_links_now_route_and_give_the_line(world):
    ctx, _ = world
    from leadbot.checker import big_managers as bm
    fid = ctx.db.scalar("SELECT id FROM firms WHERE domain='birchblocks.test'")
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert bm.ch_blocks(ctx.db, firm) == 0                                     # name only: no count, no line
    R.recheck_name_links(ctx)
    assert bm.ch_blocks(ctx.db, firm) == 5 and R.line_blocks(ctx.db, firm) == 5


def test_the_job_runs_it_and_the_report_shows_it(world):
    import inspect
    from leadbot import main
    assert "recheck_name_links(ctx)" in inspect.getsource(main.job_big_managers)
    ctx, _ = world
    R.recheck_name_links(ctx)
    text = "\n".join(R.report_lines(ctx.db, 5))
    assert "name-only links re-checked once:" in text and "not proved (link stays a name hint) 1" in text


# ---------------------------------------------------------------- then ONE Companies House search (lead 16 Dec)
def rec(name, no, status="active", typ="ltd"):
    return {"number": no, "name": name, "type": typ, "status": status, "postcode": "N1 1AA"}


@pytest.fixture
def searched(ctx, monkeypatch):
    from leadbot.checker import apis
    ctx.settings.companies_house_key = "test-key"
    calls = []
    answers = {"ALFRED PROPERTY MANAGEMENT": [rec("ALFRED PROPERTY MANAGEMENT LIMITED", "07111111"),
                                             rec("ALFRED PROPERTY SERVICES LTD", "07000009")],
               "AVERYS PROPERTY MANAGEMENT": [rec("AVERYS PROPERTY MANAGEMENT LTD", "07999999")],
               "PINEFLAT": [rec("PINEFLAT LIMITED", "07333333", status="dissolved")]}

    def fake_search(c, name):
        calls.append(name)
        return answers.get(name, [])
    monkeypatch.setattr(apis, "ch_search", fake_search)
    for label, no in (("ALFRED PROPERTY MANAGEMENT", "7111111"), ("AVERYS PROPERTY MANAGEMENT", "07222222"),
                      ("PINEFLAT", "07333333"), ("CADMUS PROPERTY", None), ("HONEYDELL BLOCK MANAGEMENT", "07444444")):
        linked(ctx, label, 5, label.title(), label.lower().replace(" ", "") + ".test", company_no=no)
        if label != "HONEYDELL BLOCK MANAGEMENT":                       # Honeydell: site re-check not done yet
            ctx.db.kv_set(R.RECHECK_KEY + agents.akey(label), "not proved (link stays a name hint)")
    return ctx, calls


def test_one_search_and_the_company_number_rule_decides(searched):
    ctx, calls = searched
    day = ctx.now().date()
    out = R.recheck_by_company_search(ctx)
    assert out == {"looked": 4, "searched": 3, "proved": 1, "not_proved": 2, "no_number": 1}
    assert sorted(calls) == ["ALFRED PROPERTY MANAGEMENT", "AVERYS PROPERTY MANAGEMENT", "PINEFLAT"]   # Cadmus: no
    assert how(ctx, "ALFRED PROPERTY MANAGEMENT") == "company number (CH search)"      # its number, written short
    assert how(ctx, "AVERYS PROPERTY MANAGEMENT") == "name_only"                       # another company's number
    assert how(ctx, "PINEFLAT") == "name_only"                                         # dissolved: no proof
    assert how(ctx, "CADMUS PROPERTY") == how(ctx, "HONEYDELL BLOCK MANAGEMENT") == "name_only"
    kv = {k: ctx.db.kv_get(R.CH_RECHECK_KEY + k) for k in ("averys property management", "cadmus property",
                                                         "honeydell block management")}
    assert kv == {"averys property management": "not proved: the firm's number is another company's",
                  "cadmus property": "no proved company number for the firm (no call)",
                  "honeydell block management": None}
    assert ctx.db.kv_get(f"finder_used:ch_requests:{day}") == "3"                     # the shared day allowance
    assert ctx.db.kv_get(f"finder_used:ch_requests:link_recheck:{day}") == "3"        # under its own label
    assert R.recheck_by_company_search(ctx)["looked"] == 0 and len(calls) == 3        # once per link
    from leadbot.checker import big_managers as bm
    fid = ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key='alfred property management'")
    assert bm.ch_blocks(ctx.db, ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))) == 5    # now routes / line


def test_day_cap_and_the_shared_total(searched):
    ctx, calls = searched
    day = ctx.now().date()
    ctx.db.kv_set(f"finder_used:ch_requests:link_recheck:{day}", str(R.CH_RECHECK_PER_DAY))     # its 20 used
    out = R.recheck_by_company_search(ctx)
    assert out["searched"] == 0 and out["allowance"] == "used up today" and calls == []
    assert ctx.db.kv_get(R.CH_RECHECK_KEY + "alfred property management") is None              # tomorrow
    ctx.db.kv_set(f"finder_used:ch_requests:link_recheck:{day}", "0")
    ctx.db.kv_set(f"finder_used:ch_requests:{day}", "8000")                                     # the day's total
    assert R.recheck_by_company_search(ctx)["searched"] == 0 and calls == []
    assert R.CH_RECHECK_PER_DAY == 20


def test_no_key_no_call(searched):
    ctx, calls = searched
    ctx.settings.companies_house_key = None
    assert R.recheck_by_company_search(ctx)["looked"] == 0 and calls == []


def test_the_job_runs_the_search_after_the_site_recheck():
    import inspect
    from leadbot import main
    src = inspect.getsource(main.job_big_managers)
    assert src.index("recheck_name_links(ctx)") < src.index("recheck_by_company_search(ctx)")
