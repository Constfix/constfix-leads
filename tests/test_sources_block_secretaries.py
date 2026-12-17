"""SOURCES 17 Dec: the managing agent at shared block-company offices, from Companies House corporate secretaries /
directors. OFF by default; companies only (a natural person's officer item is never read or stored); accountants,
formation agents, other block companies and public bodies are not agents; inside the daily Companies House allowance;
the dry run stores nothing, leaves the allowance counter alone and prints domains only."""
import json
from pathlib import Path

import yaml

from deploy.updater import core
from leadbot.finder import block_secretaries as B
from leadbot.finder import rmc_self


class Lim:
    def __init__(self, base, over):
        self.base, self.over = base, over

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "block_secretaries"):
            return self.over
        return self.base.get(*keys, default=default)


PERSON = {"name": "SMITH, Jane Anne", "officer_role": "director", "date_of_birth": {"month": 3, "year": 1970},
          "nationality": "British", "address": {"postal_code": "N1 1AA", "premises": "Flat 2"}}


def corp(name, no, role="corporate-secretary", pc="SE1 7PB", resigned=None, idtype="uk-limited-company"):
    it = {"name": name, "officer_role": role, "identification": {"registration_number": no,
                                                                  "identification_type": idtype},
          "address": {"postal_code": pc, "address_line_1": "1 High Street"}}
    if resigned:
        it["resigned_on"] = resigned
    return it


ANSWERS = {
    "10000001": {"items": [PERSON, corp("ACME BLOCK MANAGEMENT LIMITED", "01234567")]},
    "10000002": {"items": [PERSON, corp("SMITH & CO ACCOUNTANTS LIMITED", "02222222")]},
    "10000003": {"items": [PERSON, corp("KINGS COURT MANAGEMENT COMPANY LIMITED", "03333333", role="corporate-director")]},
    "10000004": {"items": [PERSON]},
    "10000005": {"items": [corp("OLD AGENT LIMITED", "04444444", resigned="2020-01-01"),
                           corp("QUICK FORMATIONS LIMITED", "05555555", role="corporate-nominee-secretary")]},
    "10000006": {"items": [corp("CAPITAL ESTATES LTD", "6666666")]},
}


def seed(ctx):
    rmc_self.ensure_table(ctx)
    rows = [("10000001", "SE1 7PB", "shared", "2024-01-01"), ("10000011", "SE1 7PB", "shared", "2010-01-01"),
            ("10000021", "SE1 7PB", "shared", "2009-01-01"),
            ("10000002", "N1 1AA", "shared", "2020-01-01"), ("10000012", "N1 1AA", "shared", "2019-01-01"),
            ("10000022", "N1 1AA", "shared", "2018-01-01"),
            ("10000003", "W1 1AA", "shared", "2020-01-01"), ("10000013", "W1 1AA", "shared", "2019-01-01"),
            ("10000023", "W1 1AA", "shared", "2018-01-01"),
            ("10000006", "E1 6AN", "shared", "2021-01-01"), ("10000016", "E1 6AN", "shared", "2011-01-01"),
            ("10000026", "E1 6AN", "shared", "2012-01-01"), ("10000036", "E1 6AN", "shared", "2013-01-01"),
            ("10000009", "CR0 1AA", "block", "2020-01-01")]
    for no, pc, office, inc in rows:
        ctx.db.execute("INSERT INTO rmc_self(company_no, name, postcode, office, incorporated) VALUES (?,?,?,?,?)",
                       (no, f"BLOCK {no} MANAGEMENT LIMITED", pc, office, inc))


def fake_get(calls):
    def get(ctx, no):
        calls.append(no)
        return ANSWERS.get(no, {"items": []})
    return get


def test_only_current_uk_corporate_officers_are_read_never_a_person():
    got = B.corporate_officers({"items": [PERSON, corp("ACME BLOCK MANAGEMENT LIMITED", "1234567"),
                                          corp("GONE LTD", "02000000", resigned="2019-05-05"),
                                          corp("FOREIGN SA", "X1", idtype="non-eea")]})
    assert got == [{"name": "ACME BLOCK MANAGEMENT LIMITED", "company_no": "01234567", "postcode": "SE1 7PB",
                    "role": "corporate-secretary"}]
    assert "SMITH" not in json.dumps(got) and "1970" not in json.dumps(got)


def test_accountants_formation_agents_block_companies_and_public_bodies_are_not_agents():
    assert B.why_not_agent("ACME BLOCK MANAGEMENT LIMITED") is None
    assert B.why_not_agent("CAPITAL ESTATES LTD") is None
    assert "accountant" in B.why_not_agent("SMITH & CO ACCOUNTANTS LIMITED")
    assert "accountant" in B.why_not_agent("ABC COMPANY SECRETARIAL SERVICES LTD")
    assert "block company" in B.why_not_agent("KINGS COURT MANAGEMENT COMPANY LIMITED")
    assert "public body" in B.why_not_agent("LONDON BOROUGH OF HACKNEY")


def test_off_by_default_in_limits_and_does_nothing(ctx):
    live = yaml.safe_load(Path("config/limits.yaml").read_text())["finder"]["block_secretaries"]
    assert live["enabled"] is False and live["calls_per_day"] <= 400
    calls = []
    B.GET, old = fake_get(calls), B.GET
    try:
        assert B.enabled(ctx) is False and B.run(ctx) == {"enabled": False} and calls == []
        assert B.pending(ctx) is False
    finally:
        B.GET = old


def test_switched_on_it_names_agents_biggest_office_first_and_adds_them(ctx, monkeypatch):
    seed(ctx)
    calls, looked = [], []
    monkeypatch.setattr(B, "GET", fake_get(calls))
    monkeypatch.setattr(B, "LOOK", lambda c, name, no, pc: looked.append((name, no, pc)) or
                        {"ACME BLOCK MANAGEMENT LIMITED": "https://www.acmeblock.co.uk/"}.get(name))
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    ctx.limits = Lim(ctx.limits, {"enabled": True})
    out = B.run(ctx)
    assert calls[0] == "10000006"                     # the biggest shared office (4 block companies) first
    assert "10000009" not in calls                    # 'block' offices are not probed
    assert out["probe"]["offices"] == 4 and out["probe"]["named"] == 2
    # one call where the newest block company named the agent; two where it did not
    assert sorted(calls) == ["10000001", "10000002", "10000003", "10000006", "10000022", "10000023"]   # newest, oldest
    assert sorted(n for n, _, _ in looked) == ["ACME BLOCK MANAGEMENT LIMITED", "CAPITAL ESTATES LTD"]
    assert ("ACME BLOCK MANAGEMENT LIMITED", "01234567", "SE1 7PB") in looked
    f = ctx.db.one("SELECT * FROM firms WHERE source='block_secretary'")
    assert (f["name"], f["domain"], f["segment"], f["company_no"]) == ("ACME BLOCK MANAGEMENT LIMITED",
                                                                       "acmeblock.co.uk", "core", "01234567")
    stored = json.dumps([dict(r) for r in ctx.db.all("SELECT * FROM block_secretaries")] +
                        [dict(r) for r in ctx.db.all("SELECT * FROM block_secretary_offices")])
    assert "SMITH" not in stored and "Jane" not in stored and "Flat 2" not in stored   # no person, ever
    day = ctx.now().date()
    assert int(ctx.db.kv_get(f"finder_used:ch_requests:block_secretary:{day}")) == 6
    assert int(ctx.db.kv_get(f"finder_used:ch_requests:{day}")) >= 6
    calls.clear()
    B.run(ctx)
    assert calls == []                                # every office probed once


def test_the_daily_allowance_stops_the_calls(ctx, monkeypatch):
    seed(ctx)
    calls = []
    monkeypatch.setattr(B, "GET", fake_get(calls))
    monkeypatch.setattr(B, "LOOK", lambda *a: None)
    monkeypatch.setattr(ctx.settings, "companies_house_key", "k", raising=False)
    ctx.limits = Lim(ctx.limits, {"enabled": True, "calls_per_day": 2})
    B.run(ctx)
    assert len(calls) == 2
    day = ctx.now().date()
    ctx.db.kv_set(f"finder_used:ch_requests:block_secretary:{day}", "0")
    ctx.db.kv_set(f"finder_used:ch_requests:{day}", "8000")          # discovery used the day's allowance
    B.run(ctx)
    assert len(calls) == 2


def test_the_dry_run_extrapolates_prints_domains_only_and_stores_nothing(ctx):
    seed(ctx)
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, status, company_no) VALUES "
                   "('Capital Estates Ltd', 'capitalestates.co.uk', 'https://capitalestates.co.uk/', 'ch_bulk', "
                   "'verified', '06666666')")
    calls, lines = [], []
    res = B.measure(ctx, out=lines.append, offices=4, get=fake_get(calls),
                    look=lambda c, name, no, pc: "https://www.acmeblock.co.uk/" if "ACME" in name else None)
    text = "\n".join(lines)
    assert res["offices"] == 4 and res["candidates"] == 2 and res["new"] == 1 and res["sites"] == 1
    assert "already ours: 1 (already a firm (same company number) 1); NEW: 1" in text
    assert "EXPECTED (all 4 shared offices" in text and lines[-1].strip() == "acmeblock.co.uk"
    assert "ACME" not in text.split("sample")[1]                      # domains only in the sample
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='block_secretaries'") is None
    assert ctx.db.kv_get(f"finder_used:ch_requests:{ctx.now().date()}") in (None, "", "0")


def test_allowlist_and_job(ctx):
    cmds = core.parse_request("leadbot finder.block_secretaries --report --offices 60\n")
    assert cmds[0].args == ["finder.block_secretaries", "--report", "--offices", "60"]
    from leadbot.main import jobs
    j = {x.name: x for x in jobs(ctx)}["block_secretaries"]
    assert j.lane == "find" and j.when(ctx) is False
