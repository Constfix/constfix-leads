"""LEAD3 16 Dec - the Claude web-search finder (research R1 round 10; Ray approved the spend 16 Dec 15:52-15:58 UK).
A fake Anthropic API (httpx.MockTransport): nothing leaves the machine."""
import json
from datetime import datetime

import httpx
import pytest

from leadbot.context import UK
from leadbot.finder import claude_search as C

RESULTS = [{"type": "web_search_result", "url": "https://www.alphablocks.co.uk/about", "title": "Alpha Blocks"},
           {"type": "web_search_result", "url": "https://betapm.co.uk/", "title": "Beta"},
           {"type": "web_search_result", "url": "https://www.rightmove.co.uk/agents/x", "title": "Agents"}]
ANSWER = {"firms": [
    {"name": "Alpha Blocks Ltd", "website": "https://alphablocks.co.uk", "email": "john@alphablocks.co.uk",
     "director": "John Smith", "phone": "020 8123 4567"},
    {"name": "Beta PM", "website": "betapm.co.uk"},
    {"name": "Invented Lettings Ltd", "website": "https://invented-lettings.co.uk"},     # not in the results
    {"name": "Rightmove", "website": "https://www.rightmove.co.uk/"},                   # a portal
]}


def api_response(answer=ANSWER, results=RESULTS, searches=3):
    return {"content": [
        {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "block management"}},
        {"type": "web_search_tool_result", "tool_use_id": "s1", "content": results},
        {"type": "text", "text": "Here you go: " + json.dumps(answer)}],
        "usage": {"input_tokens": 20000, "output_tokens": 600, "server_tool_use": {"web_search_requests": searches}}}


class FakeAPI:
    def __init__(self, status=200, body=None, text=None):
        self.calls, self.status, self.body, self.text = [], status, body, text

    def handler(self, req):
        assert req.url.host == "api.anthropic.com" and req.headers["x-api-key"] == "test-key"
        self.calls.append(json.loads(req.content))
        if self.status != 200:
            return httpx.Response(self.status, text=self.text or "error")
        return httpx.Response(200, json=self.body or api_response())

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


class Lim:
    """ctx.limits with finder.claude_search replaced (the real view is read-only)."""

    def __init__(self, base, over):
        self.base, self.over = base, over

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "claude_search"):
            return self.over if len(keys) == 2 else self.over.get(keys[2], default)
        if keys[:2] == ("finder", "keyword_bank") and type(self) is Lim:   # KEYWORDS: these tests pin the original
            return {} if len(keys) == 2 else default                    # 12 x 77 pairs (bank off)
        return self.base.get(*keys, default=default)


ON = {"enabled": True, "monthly_cap_usd": 17, "pilot_runs": 150, "pilot_min_form_capable_per_run": 0.3,
      "runs_per_day": 60}


@pytest.fixture
def on(ctx):
    ctx.limits = Lim(ctx.limits, dict(ON))
    ctx.settings.llm_key = "test-key"
    ctx.settings.llm_provider = "anthropic"
    ctx.now = lambda: datetime(2026, 12, 16, 12, 0, tzinfo=UK)
    return ctx


def test_limits_file_has_the_approved_stage_gate(ctx):
    s = C.settings(ctx.limits)
    # Ray 17 Dec 13:34 UK: $17 -> $600 a month; lead: gate 0.3 -> 0.15 (measured 0.255), 350 runs a day
    assert s["enabled"] is True and s["monthly_cap_usd"] == 600 and s["pilot_runs"] == 150
    assert s["pilot_min_form_capable_per_run"] == 0.15 and s["runs_per_day"] == 350


def test_request_asks_only_for_names_and_homepages(on):
    on.db.suppress("domain", "excludedclient.co.uk", "client", "seed")
    api = FakeAPI()
    on.limits.over["pilot_runs"] = 1
    C.tick(on, client=api.client())
    tool = api.calls[0]["tools"][0]
    assert tool["name"] == "web_search" and tool["max_uses"] == 3 and tool["type"].startswith("web_search_")
    assert tool["user_location"]["country"] == "GB" and tool["user_location"]["city"]
    assert {"rightmove.co.uk", "yell.com", "checkatrade.com", "facebook.com", "linkedin.com"} <= set(
        tool["blocked_domains"])
    # REVIEW1 B2: only the public directory list - never Ray's exclusion / client list
    assert tool["blocked_domains"] == C.BLOCKED
    sent = json.dumps(api.calls)
    ours = [r["value"] for r in on.db.all("SELECT value FROM suppression WHERE kind='domain'")
            if r["value"] not in C.BLOCKED]
    assert "excludedclient.co.uk" in ours and len(ours) > 30
    assert not [d for d in ours if f'"{d}"' in sent]
    body = api.calls[0]
    assert "allowed_domains" not in tool
    assert "Do not include people's names, emails or phone numbers" in body["system"]
    assert "Prefer limited companies (Ltd or LLP) that have their own website" in body["system"]
    assert body["model"] == C.MODEL


def test_run_keeps_only_websites_seen_in_the_results_and_nothing_else(on):
    api = FakeAPI()
    res = C.tick(on, client=api.client())
    assert res["runs"] >= 1 and len(api.calls) == res["runs"]
    firms = {f["domain"]: f for f in on.db.all("SELECT * FROM firms WHERE source='claude_ws'")}
    assert set(firms) == {"alphablocks.co.uk", "betapm.co.uk"}                 # invented + portal dropped
    # REVIEW1 B3: never the model's name - the domain, which the checker replaces (Companies House / own site)
    assert firms["alphablocks.co.uk"]["name"] == "alphablocks.co.uk" and firms["betapm.co.uk"]["name"] == "betapm.co.uk"
    assert "Alpha Blocks Ltd" not in json.dumps([dict(r) for r in on.db.all("SELECT * FROM firms")])
    ev = json.loads(on.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?",
                                 (firms["alphablocks.co.uk"]["id"],)))
    assert ev["name_placeholder"] is True
    assert firms["alphablocks.co.uk"]["website"] == "https://alphablocks.co.uk/"
    assert firms["alphablocks.co.uk"]["segment"] == "finders" and firms["alphablocks.co.uk"]["area"]   # leak detection first
    dump = json.dumps([dict(r) for t in ("firms", "events", "claude_ws_runs", "keywords", "spend")
                       for r in on.db.all(f"SELECT * FROM {t}")], default=str)
    for personal in ("john@", "John Smith", "8123 4567", "Beta PM"):
        assert personal not in dump                                          # never stored anywhere
    run = on.db.one("SELECT * FROM claude_ws_runs ORDER BY id LIMIT 1")
    assert (run["returned"], run["in_results"], run["not_in_results"], run["added"]) == (4, 3, 1, 2)
    assert run["stage"] == "pilot" and run["ok"] == 1


def test_spend_is_its_own_line_and_never_blocks_the_free_paid_data_budget(on):
    C.tick(on, client=FakeAPI().client())
    row = on.db.one("SELECT * FROM spend WHERE provider='anthropic_ws' ORDER BY id LIMIT 1")
    assert row["units"] == 3 and row["cost_usd"] == pytest.approx(0.03 + (20000 * 1 + 600 * 5) / 1e6)
    on.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('anthropic_ws', 1, 5.0, 'x')")
    assert on.budget.spent_usd() == 0.0                                      # Brave / Places free mode unaffected
    assert on.budget.can_spend("brave", 1)
    assert not on.db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider='llm'")   # nor the checker AI's cap


def test_hard_monthly_cap_stops_before_the_call(on):
    on.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('anthropic_ws', 1, 16.97, 'x')")
    api = FakeAPI()
    res = C.tick(on, client=api.client())
    assert api.calls == [] and res["runs"] == 0
    assert on.db.one("SELECT 1 FROM events WHERE type='claude_search_cap'")


def test_switch_off_or_zero_cap_means_no_call(on):
    api = FakeAPI()
    on.limits.over["enabled"] = False
    assert C.tick(on, client=api.client()) is None
    on.limits.over.update({"enabled": True, "monthly_cap_usd": 0})
    assert C.tick(on, client=api.client()) is None and api.calls == []


def test_web_search_not_enabled_is_logged_clearly_and_pauses_the_day(on):
    api = FakeAPI(status=400, text='{"type":"error","error":{"type":"invalid_request_error","message":"web search is '
                                    'not enabled for this organization"}}')
    C.tick(on, client=api.client())
    ev = json.loads(on.db.scalar("SELECT data FROM events WHERE type='claude_search_error'"))
    assert "web search is not enabled" in ev["why"] and "Claude Console" in ev["why"]
    assert on.db.kv_get("claude_search_paused") == "2026-12-16"
    assert not on.db.one("SELECT 1 FROM spend WHERE provider='anthropic_ws'")    # an error is not billed
    n = len(api.calls)
    assert C.tick(on, client=api.client()) is None and len(api.calls) == n      # paused for today


def test_paced_over_the_uk_day():
    assert C.paced_allowance(datetime(2026, 12, 16, 0, 10, tzinfo=UK), 60, 0) == 1
    assert C.paced_allowance(datetime(2026, 12, 16, 12, 0, tzinfo=UK), 60, 0) == 31
    assert C.paced_allowance(datetime(2026, 12, 16, 12, 0, tzinfo=UK), 60, 31) == 0
    assert C.paced_allowance(datetime(2026, 12, 16, 23, 59, tzinfo=UK), 60, 0) == 60


def test_ticks_are_small_and_paced(on):
    on.now = lambda: datetime(2026, 12, 16, 0, 30, tzinfo=UK)                # 00:30: 2 of the day's 60 so far
    api = FakeAPI()
    C.tick(on, client=api.client())
    C.tick(on, client=api.client())
    assert len(api.calls) == 2
    on.now = lambda: datetime(2026, 12, 16, 18, 0, tzinfo=UK)
    C.tick(on, client=api.client())
    assert len(api.calls) == 2 + C.RUNS_PER_TICK                             # never more than a few per tick


def test_order_winner_types_first_in_the_commuter_ring(on):
    ps = C.pairs(on.tunables)
    towns = list(on.tunables.get("areas", "towns"))
    winners = {t[0] for t in C.TYPES if t[4] == 0}
    assert {"leak detection", "EICR testing", "fire door inspection", "fire risk assessors", "asbestos surveys",
            "serviced accommodation", "housing associations"} == winners
    n0 = len(towns) * len(winners)
    assert all(a in towns and t[0] in winners for a, t in ps[:n0])          # winners x commuter towns first
    assert ps[0][0] == towns[0]
    assert all(t[0] in winners and a not in towns and a not in C.INNER for a, t in ps[n0:n0 + 5])   # then outer
    last = [t[0] for _a, t in ps[-50:]]
    assert set(last) <= {"block managers", "RMC/RTM agents"}                 # known firms: last
    assert all(a in C.INNER for a, _t in ps[-len(C.INNER):])


def _run(on, ftype, area, in_results, added, days_ago=0):
    on.db.executescript(C.SCHEMA)
    from leadbot.finder import keywords
    kid = keywords.ensure(on, C.query_of(ftype, area), C.SOURCE, "finders", area)
    on.db.execute("UPDATE keywords SET runs=runs+1 WHERE id=?", (kid,))
    ts = f"2026-12-{16 - days_ago:02d} 10:00:00" if days_ago < 16 else "2026-11-01 10:00:00"
    on.db.execute("INSERT INTO claude_ws_runs(ts, keyword_id, area, ftype, stage, ok, in_results, added) "
                  "VALUES (?,?,?,?,?,?,?,?)", (ts, kid, area, ftype, "pilot", 1, in_results, added))


def test_a_type_whose_last_two_runs_were_mostly_known_is_skipped(on):
    towns = list(on.tunables.get("areas", "towns"))
    _run(on, "leak detection", towns[0], 10, 1)                    # 90% known
    _run(on, "leak detection", towns[1], 10, 0)                    # 100% known
    assert C.saturated_types(on.db) == {"leak detection"}
    picked = C.next_pairs(on, 20)
    assert picked and not any(t[0] == "leak detection" for _a, t, _k in picked)
    assert on.db.one("SELECT 1 FROM events WHERE type='claude_search_skip'")
    _run(on, "EICR testing", towns[0], 10, 1)
    _run(on, "EICR testing", towns[1], 10, 5)                      # 50% known: still runs
    assert "EICR testing" not in C.saturated_types(on.db)


def test_reruns_after_30_days_never_for_pairs_that_were_mostly_known(on):
    towns = list(on.tunables.get("areas", "towns"))
    for a, t in C.pairs(on.tunables):                                # every pair has run (40 days ago)
        from leadbot.finder import keywords
        kid = keywords.ensure(on, C.query_of(t[0], a), C.SOURCE, t[3], a)
        on.db.execute("UPDATE keywords SET runs=1 WHERE id=?", (kid,))
    on.db.executescript(C.SCHEMA)
    _run(on, "EICR testing", towns[2], 10, 6, days_ago=40)          # 40% known -> may run again
    _run(on, "fire door inspection", towns[2], 10, 1, days_ago=40)  # 90% known -> never again
    _run(on, "asbestos surveys", towns[3], 10, 6, days_ago=3)       # too recent
    got = [(a, t[0]) for a, t, _k in C.next_pairs(on, 50)]
    assert got == [(towns[2], "EICR testing")]


def _pilot(on, runs, fc):
    """runs pilot runs 30 h ago; fc of their firms form-capable."""
    on.db.executescript(C.SCHEMA)
    for i in range(runs):
        fid = on.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES (?,?,?,?,?,?)",
                           (f"F{i}", f"f{i}.co.uk", f"https://f{i}.co.uk/", "claude_ws",
                            "verified" if i < fc else "rejected", "form" if i < fc else None))
        on.db.execute("INSERT INTO claude_ws_runs(ts, area, ftype, stage, ok, firm_ids) VALUES (?,?,?,?,?,?)",
                      ("2026-12-15 06:00:00", "Croydon", "block managers", "pilot", 1, json.dumps([fid])))


def test_pilot_gate_goes_on_at_the_threshold(on):
    on.limits.over["pilot_runs"] = 10
    _pilot(on, 10, 3)
    on.now = lambda: datetime(2026, 12, 15, 20, 0, tzinfo=UK)                # 14 h after: already at the
    assert C.stage(on, C.settings(on.limits)) == "go"                       # threshold -> go at once (KEYWORDS)
    gate = json.loads(on.db.kv_get("claude_search_gate"))
    assert gate["decision"] == "go" and gate["per_run"] == 0.3
    api = FakeAPI()
    assert C.tick(on, client=api.client())["stage"] == "go" and api.calls


def test_pilot_gate_stops_below_and_says_why(on):
    on.limits.over["pilot_runs"] = 10
    _pilot(on, 10, 2)
    assert C.stage(on, C.settings(on.limits)) == "stopped"
    ev = json.loads(on.db.scalar("SELECT data FROM events WHERE type='claude_search_gate'"))
    assert ev["decision"] == "stop" and "2 form-capable firms from 10 pilot runs = 0.2 per run < 0.3" in ev["why"]
    api = FakeAPI()
    assert C.tick(on, client=api.client()) is None and api.calls == []


def test_pilot_runs_stop_at_pilot_size_until_the_gate(on):
    on.limits.over["pilot_runs"] = 2
    api = FakeAPI()
    C.tick(on, client=api.client())
    assert len(api.calls) == 2
    assert C.tick(on, client=api.client()) is None and len(api.calls) == 2   # waits for the checker's result


def test_known_and_excluded_firms_are_not_added(on):
    on.db.suppress("domain", "betapm.co.uk", "client", "seed")
    on.db.execute("INSERT INTO firms(name, domain, website, source, status) VALUES "
                  "('Alpha', 'alphablocks.co.uk', 'https://alphablocks.co.uk/', 'brave', 'contacted')")
    on.limits.over["pilot_runs"] = 1
    C.tick(on, client=FakeAPI().client())
    assert not on.db.all("SELECT 1 FROM firms WHERE source='claude_ws'")


def test_the_checker_replaces_claude_ws_domain_names(ctx):
    from leadbot.checker import names
    assert "claude_ws" in names.PLACEHOLDER_SOURCES


def test_shared_platform_sub_sites_need_their_own_host_in_the_results():
    p = {"urls": ["https://other.wixsite.com/site", "https://www.acme.co.uk/x"],
         "firms": [("A", "https://acme.wixsite.com/home"), ("B", "https://other.wixsite.com/"),
                   ("C", "https://acme.co.uk")]}
    kept, dropped = C.guard(p)
    assert [s for _n, s in kept] == ["https://other.wixsite.com/", "https://acme.co.uk/"] and dropped == 1


def test_a_run_that_may_have_been_billed_counts_toward_the_cap(on):
    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)
    C.tick(on, client=httpx.Client(transport=httpx.MockTransport(timeout)))
    row = on.db.one("SELECT * FROM spend WHERE provider='anthropic_ws'")
    assert row["cost_usd"] == C.RUN_COST_EST and "estimated" in row["note"]
    assert json.loads(on.db.scalar("SELECT data FROM events WHERE type='claude_search_error'"))["billed"] == "estimated"

    def refused(req):
        raise httpx.ConnectError("down", request=req)
    n = on.db.scalar("SELECT COUNT(*) FROM spend")
    C.tick(on, client=httpx.Client(transport=httpx.MockTransport(refused)))
    assert on.db.scalar("SELECT COUNT(*) FROM spend") == n                    # never reached Anthropic: not billed

    def garbled(req):
        return httpx.Response(200, text="<html>oops")
    C.tick(on, client=httpx.Client(transport=httpx.MockTransport(garbled)))
    assert on.db.scalar("SELECT COUNT(*) FROM spend") == n + 1


def _rec(on):
    def record(units, usd, note):
        on.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('anthropic_ws', ?, ?, ?)",
                      (units, usd, note))
    return record


def test_report_is_read_only_and_probe_stores_no_firm_but_records_its_cost(on):
    C.tick(on, client=FakeAPI().client())
    before = {t: on.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in ("firms", "claude_ws_runs", "events")}
    spent0 = C.spent_month(on.db, datetime(2026, 12, 16, 12, 0, tzinfo=UK))
    text = "\n".join(C.report_lines(on.db, on.limits, datetime(2026, 12, 16, 12, 0, tzinfo=UK)))
    assert "Claude web-search finder" in text and "new firms added 2" in text
    api = FakeAPI()
    out = "\n".join(C.probe(on.db, on.limits, on.tunables, "test-key", 2, client=api.client(),
                            now=datetime(2026, 12, 16, 12, 0, tzinfo=UK), record=_rec(on)))
    assert len(api.calls) == 2 and "NOT in results" in out and "invented-lettings.co.uk" in out
    assert "already known" in out and "john@" not in out and "EMAIL/PHONE IN THE MODEL'S NAME" not in out
    assert {t: on.db.scalar(f"SELECT COUNT(*) FROM {t}") for t in before} == before      # no firm, no run row
    probes = on.db.all("SELECT * FROM spend WHERE provider='anthropic_ws' AND note LIKE 'probe:%'")
    assert len(probes) == 2                                                   # REVIEW1 B4: counted toward the cap
    assert C.spent_month(on.db, datetime(2026, 12, 16, 12, 0, tzinfo=UK)) == pytest.approx(
        spent0 + 2 * C.cost_of(C.parse(api_response())))


def test_probe_refuses_without_room_or_a_way_to_record(on):
    api = FakeAPI()
    assert C.probe(on.db, on.limits, on.tunables, "test-key", 3, client=api.client())[0].startswith(
        "refused: the probe's cost could not be recorded")
    on.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('anthropic_ws', 1, 16.9, 'x')")
    out = C.probe(on.db, on.limits, on.tunables, "test-key", 3, client=api.client(), record=_rec(on))
    assert out[0].startswith("refused") and "no room" in out[0]
    out = C.probe(on.db, on.limits, on.tunables, "test-key", 2, client=api.client(), record=_rec(on))
    assert out[0].startswith("refused")                                       # 16.9 + 2 x 0.06 > 17
    out = C.probe(on.db, on.limits, on.tunables, "test-key", 1, client=api.client(), record=_rec(on))
    assert len(api.calls) == 1                                                # one run, then the cap is re-checked
    on.limits.over["monthly_cap_usd"] = 0
    assert C.probe(on.db, on.limits, on.tunables, "test-key", 3, record=_rec(on))[0].startswith("refused")
    assert api.calls and len(api.calls) == 1


def test_wired_into_the_jobs_source_score_and_diag(ctx):
    from deploy.updater import core
    from leadbot import main
    from leadbot.finder import priority
    assert any(j.name == "claude_search" for j in main.jobs(ctx))
    assert core.parse_request("leadbot finder.claude_search --probe --n 3")
    assert core.parse_request("leadbot finder.claude_search --report")
    assert priority.SOURCE_BASE["claude_ws"] > 0
    with pytest.raises(SystemExit):
        C.main([])


def test_other_api_errors_stop_the_tick_and_pause_after_five_a_day(on):
    api = FakeAPI(status=500, text="overloaded")
    for _ in range(C.ERRORS_PER_DAY):
        C.tick(on, client=api.client())
    assert len(api.calls) == C.ERRORS_PER_DAY                                 # one failed call per tick
    assert on.db.kv_get("claude_search_paused") == "2026-12-16"
    assert C.tick(on, client=api.client()) is None and len(api.calls) == C.ERRORS_PER_DAY
    assert not on.db.one("SELECT 1 FROM spend WHERE provider='anthropic_ws'")


def test_model_and_tool_version_can_follow_an_api_change_from_limits(on):
    on.limits.over.update({"model": "claude-haiku-9", "tool_type": "web_search_20991231", "pilot_runs": 1})
    api = FakeAPI()
    C.tick(on, client=api.client())
    assert api.calls[0]["model"] == "claude-haiku-9" and api.calls[0]["tools"][0]["type"] == "web_search_20991231"
