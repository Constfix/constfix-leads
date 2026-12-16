"""Lead 16 Dec: the Claude website finder for register rows with no site (finder/claude_sites.py) - OFF by default
(limits finder.claude_sites.monthly_cap_usd 0), one web search per row, a candidate domain only from the search
tool's own result URLs, the finder's existing website proof decides (company number / in-area postcode; never the
model, never the name alone), its own spend line, a cap and per-hour pacing, a read-only measure. Fake API client."""
import json
from pathlib import Path

import pytest

from leadbot.finder import claude_sites as CS
from leadbot.finder import guess
from leadbot.llm import LLM

ROOT = Path(__file__).resolve().parents[1]


class FakeResp:
    def __init__(self, data, status=200):
        self.status_code, self._d, self.text = status, data, json.dumps(data)

    def json(self):
        return self._d


class FakeClient:
    """The Anthropic Messages API with the web search tool: result URLs per query word, the model's text answer."""
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def post(self, url, headers=None, json=None):
        self.calls.append(json)
        assert json["tools"] == [{"type": "web_search_20250305", "name": "web_search", "max_uses": 1}]
        user = json["messages"][0]["content"]
        for word, (urls, text) in self.answers.items():
            if word in user:
                return FakeResp({"content": [
                    {"type": "server_tool_use", "name": "web_search", "input": {"query": user}},
                    {"type": "web_search_tool_result", "content": [
                        {"type": "web_search_result", "url": u, "title": u, "encrypted_content": "x"} for u in urls]},
                    {"type": "text", "text": text}],
                    "usage": {"input_tokens": 2000, "output_tokens": 30, "server_tool_use": {"web_search_requests": 1}}})
        return FakeResp({"content": [{"type": "text", "text": "{\"domain\": null}"}],
                         "usage": {"input_tokens": 100, "output_tokens": 5, "server_tool_use": {"web_search_requests": 1}}})


class Never:
    def post(self, *a, **k):
        raise AssertionError("no API call while the finder is off")


@pytest.fixture
def rows(ctx):
    from leadbot.finder.agents import ensure_table as agents_table
    from leadbot.finder.ch_bulk import ensure_table as bulk_table
    agents_table(ctx)
    bulk_table(ctx)
    db = ctx.db
    add = ("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, incorporated, "
           "score, state, site) VALUES (?,?,?,?,?,?,?,?,?,?, 'done', NULL)")
    db.execute(add, ("11111111", "NAVARRO LETTINGS LTD", "navarro lettings", "68310", "core", "CR0 1AA", "CR",
                     "CROYDON", "2019-03-01", 5))
    db.execute(add, ("22222222", "HOLDEN PROPERTY MANAGEMENT LTD", "holden property management", "68320", "core",
                     "KT1 1AA", "KT", "KINGSTON UPON THAMES", "2025-01-10", 5))
    db.execute(add, ("33333333", "OPTIONSUN LTD", "optionsun", "68320", "core", "SE1 1AA", "SE", "LONDON",
                     "2025-01-10", 6))                                          # no sector word: never in T4 / T6
    db.execute(add, ("44444444", "4 ROSE HILL RTM COMPANY LTD", "4 rose hill rtm", "98000", "core", "N1 1AA", "N",
                     "LONDON", "2025-01-10", 6))                                # a block company: never
    db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id) VALUES ('quillbrook block management', "
               "'QUILLBROOK BLOCK MANAGEMENT', 78, 'done', NULL)")
    for i in range(3):                                   # its block companies, registered care of it at its office
        db.execute(add, (f"5555555{i}", f"{i} HIGH COURT RTM COMPANY LTD", f"{i} high court rtm", "98000", "core",
                         "KT1 2AB", "KT", "KINGSTON UPON THAMES", "2010-01-01", 1))
        db.execute("UPDATE ch_bulk SET care_of='C/O QUILLBROOK BLOCK MANAGEMENT' WHERE company_no=?", (f"5555555{i}",))
    return db


def _on(monkeypatch, ctx, answers, cap=5.0, per_hour=30):
    monkeypatch.setattr(CS, "_cfg", lambda c: {"monthly_cap_usd": cap, "per_hour": per_hour})
    client = FakeClient(answers)
    monkeypatch.setattr(ctx, "llm", LLM("anthropic", "test-key", "claude-haiku-5-5", db=ctx.db, client=client),
                        raising=False)
    return client


def _fake_proof(monkeypatch, proofs):
    """guess.guess stand-in: {domain: proof}; records every domain the finder asked to prove."""
    asked = []

    def fake(client, ua, name, company_no=None, postcode=None, candidates_for=None, **kw):
        d = candidates_for(name)[0]
        asked.append(d)
        pf = proofs.get(d)
        return guess.Guess(f"https://{d}/" if pf else None, 1, 0.1, "names the firm" if pf else "no site", {}, pf)
    monkeypatch.setattr(guess, "guess", fake)
    return asked


def test_off_by_default_nothing_runs_or_is_spent(ctx, rows, monkeypatch):
    from leadbot.limits import Limits
    lim = Limits(ROOT / "config" / "limits.yaml")
    assert lim.get("finder", "claude_sites", "monthly_cap_usd") == 0
    monkeypatch.setattr(ctx, "llm", LLM("anthropic", "k", "claude-haiku-5-5", db=ctx.db, client=Never()), raising=False)
    assert CS.cap_usd(ctx) == 0 and not CS.enabled(ctx) and CS.room(ctx) == 0
    assert CS.run(ctx) == {"rows": 0}
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend") == 0
    from leadbot import main as M
    job = next(j for j in M.jobs(ctx) if j.name == "claude_sites")
    assert not job.due(ctx)                                     # the job is not even due while the cap is 0


def test_only_result_urls_count_and_the_site_proof_decides(ctx, rows, monkeypatch):
    client = _on(monkeypatch, ctx, {
        "QUILLBROOK BLOCK": (["https://find-and-update.company-information.service.gov.uk/company/0999",
                       "https://www.facebook.com/quillbrookblocks", "https://www.quillbrookblocks.co.uk/contact-us",
                       "https://www.allagents.co.uk/quillbrook"], '{"domain": "quillbrook-blocks.com"}'),   # model's pick not a result
        "NAVARRO": (["https://navarrolettings.co.uk/", "https://www.rightmove.co.uk/navarro"],
                    '{"domain": "navarrolettings.co.uk"}'),
        "HOLDEN": (["https://holdenpm.co.uk/about"], '{"domain": "holdenpm.co.uk"}')})
    asked = _fake_proof(monkeypatch, {"quillbrookblocks.co.uk": "postcode", "navarrolettings.co.uk": "company_no",
                                      "holdenpm.co.uk": "name"})                  # the name alone never proves
    out = CS.run(ctx)
    assert out == {"rows": 3, "added": 2, "not proved": 1}
    assert asked == ["quillbrookblocks.co.uk", "navarrolettings.co.uk", "holdenpm.co.uk"]   # never quillbrook-blocks.com
    db = ctx.db
    firms = {r["name"]: r for r in db.all("SELECT * FROM firms WHERE source='claude_sites'")}
    assert set(firms) == {"QUILLBROOK BLOCK MANAGEMENT", "NAVARRO LETTINGS LTD"}
    assert firms["NAVARRO LETTINGS LTD"]["company_no"] == "11111111" and firms["NAVARRO LETTINGS LTD"]["status"] == "found"
    assert db.scalar("SELECT site FROM ch_bulk WHERE company_no='11111111'") == "https://navarrolettings.co.uk/"
    assert db.scalar("SELECT site FROM ch_agents WHERE key='quillbrook block management'") == "https://quillbrookblocks.co.uk/"
    got = {r["key"]: r for r in db.all("SELECT * FROM claude_sites")}
    assert got["bulk:22222222"]["outcome"] == "not proved" and got["bulk:22222222"]["site"] is None
    assert json.loads(got["agent:quillbrook block management"]["candidates"]) == ["quillbrookblocks.co.uk"]
    # one search per row, Ray's own spend line (not the AI cap, not the paid-data budget)
    assert len(client.calls) == 3
    spend = db.all("SELECT provider, cost_usd FROM spend")
    assert {r["provider"] for r in spend} == {"anthropic_ws_sites"} and all(0.01 <= r["cost_usd"] < 0.02 for r in spend)
    from leadbot.budget import Budget
    assert Budget(db, ctx.limits).spent_usd() == 0
    assert CS.run(ctx)["rows"] == 0                                 # each row once; nothing else in the tiers


def test_tier_order_agents_then_68310_then_68320_never_block_companies(ctx, rows, monkeypatch):
    _on(monkeypatch, ctx, {})
    order = [(r["tier"], r["name"]) for r in CS.next_rows(ctx, 10)]
    assert order == [("T1 agents", "QUILLBROOK BLOCK MANAGEMENT"), ("T3 68310", "NAVARRO LETTINGS LTD"),
                     ("T4 68320 sector >=4", "HOLDEN PROPERTY MANAGEMENT LTD")]


def test_cap_and_hourly_pacing(ctx, rows, monkeypatch):
    _on(monkeypatch, ctx, {}, cap=0.03)
    _fake_proof(monkeypatch, {})
    assert CS.run(ctx)["rows"] == 1                                # $0.03 cap: one row's estimate is left after it
    assert CS.room(ctx) == 0
    ctx.db.execute("DELETE FROM claude_sites")                     # (test only) start over with pacing alone
    ctx.db.execute("DELETE FROM spend")
    _on(monkeypatch, ctx, {}, cap=50, per_hour=2)
    assert CS.run(ctx)["rows"] == 2 and CS.run(ctx)["rows"] == 0


def test_query_is_the_exact_name_and_town_plus_a_sector_word_when_missing():
    assert CS.query_for({"name": "NAVARRO LETTINGS LTD", "town": "CROYDON", "sic": "68310"}) == \
        '"NAVARRO LETTINGS LTD" Croydon'
    assert CS.query_for({"name": "OPTIONSUN LTD", "town": "LONDON", "sic": "68320"}) == \
        '"OPTIONSUN LTD" London property management'


def test_candidates_come_only_from_result_urls():
    res = [{"url": "https://www.endole.co.uk/x"}, {"url": "https://www.linkedin.com/company/x"},
           {"url": "https://shop.example.co.uk/a"}, {"url": "https://www.acmeblocks.co.uk/"},
           {"url": "https://acme-lettings.com/contact"}, {"url": "https://www.acmeblocks.co.uk/about"}]
    assert CS.candidates(res, "acme-lettings.com") == ["acme-lettings.com", "example.co.uk", "acmeblocks.co.uk"]
    assert CS.candidates(res, "made-up.co.uk") == ["example.co.uk", "acmeblocks.co.uk", "acme-lettings.com"]
    assert CS.candidates([], "acme.co.uk") == []


def test_measure_is_read_only_and_reports_rates(ctx, rows, monkeypatch):
    lines = CS.measure(ctx)
    assert lines[0].startswith("Claude website finder: OFF")
    assert not ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='claude_sites'")          # created nothing
    assert any("T1 agents: 1" in x for x in lines) and any("T3 68310: 1" in x for x in lines)
    _on(monkeypatch, ctx, {"NAVARRO": (["https://navarrolettings.co.uk/"], "{}")})
    _fake_proof(monkeypatch, {"navarrolettings.co.uk": "company_no"})
    CS.run(ctx)
    text = "\n".join(CS.measure(ctx))
    assert "T3 68310" in text and "outcome added: 1" in text and "ON" in text.splitlines()[0]


@pytest.mark.parametrize("line", ["anthropic_ws", "anthropic_lines", "anthropic_ws_sites"])
def test_claude_finder_spend_never_stops_brave_free_share(ctx, line):
    """Review B6: with budget.default_monthly_usd 0, a paid-data total above 0 refuses every provider for the month.
    Both Claude finders' spend lines are their own - Brave's free share stays usable."""
    from leadbot.budget import OWN_LINES, Budget
    b = Budget(ctx.db, ctx.limits)
    assert line in OWN_LINES
    ok_before = b.can_spend("brave")
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, 1, 3.5, 'test')", (line,))
    assert b.spent_usd() == 0 and b.can_spend("brave") == ok_before
