"""B6 (16 Dec): research R3 round 3 cards A + C. Card A (finder/value.py, OFF until tunables finder.value.enabled):
a source's value per shared budget unit = form-ready per unit x kind mix x positives per 100 accepted per kind;
weights 0.5-2.0 around the median, shares with a 10% floor, only for the shared budgets (CH API allowance, directory
pages, find-lane order); CH bulk always x1.0. Card C: checker priority (rmc_self 0.45, agent_relink 0.55, +0.1 for
2+ block companies, +0.05 finders), source_score weights from the priors before 10 positives (0.8-1.25), and the
forms queue by client_fit + kind factor when more is ready than an hour of sending (behind the same switch)."""
import importlib.util
import sys
from pathlib import Path

import pytest

from leadbot.finder import priority as PR
from leadbot.finder import source_score as SS
from leadbot.finder import value as V
from leadbot.finder.store import Store


def firm(ctx, name, source, firm_type, segment="core", status="verified", channel="form", score=0.5, kw=None):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, keyword, status, channel, firm_type, segment, "
                         "score, is_corporate, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,datetime('now'))",
                         (name, f"{name}.co.uk", f"https://{name}.co.uk/", source, kw, status, channel, firm_type,
                          segment, score))


def two_directories(ctx, n=40):
    for i in range(n):
        firm(ctx, f"blocky{i}", "directory:blocky", "Block management")
        firm(ctx, f"letty{i}", "directory:letty", "Letting agent")


def switch_on(monkeypatch):
    monkeypatch.setattr(V, "enabled", lambda ctx: True)


def test_kind_classifier_matches_the_research_rules():
    assert V.kind_of("Block & estate management", "core") == "block"
    assert V.kind_of("Lettings and property management (SIC 68320)", "core") == "letting"   # never the SIC label
    assert V.kind_of("Residential property management (SIC 68320)", "core", ch_blocks=3) == "block"
    assert V.kind_of("Housing association", "core") == "housing"
    assert V.kind_of("Fire risk assessor", "finders") == "finder"
    assert V.kind_of("Property management", "core") == "prop_mgmt" and V.kind_of("Insurance broker", "x") == "other"


def test_priors_only_a_block_heavy_source_is_worth_more_than_a_letting_heavy_one(ctx):
    two_directories(ctx)
    t = V.table(ctx, "directory_pages")
    b, l = t["dir:blocky"], t["dir:letty"]
    assert b["e_p100"] == pytest.approx(2.5, abs=0.01) and l["e_p100"] == pytest.approx(0.3, abs=0.01)
    assert b["weight"] > 1.0 > l["weight"] and 0.5 <= l["weight"] and b["weight"] <= 2.0
    assert b["share"] > l["share"] >= 0.10 and sum(r["share"] for r in t.values()) == pytest.approx(1.0, abs=0.01)


def test_a_source_needs_30_form_ready_firms_before_its_weight_moves(ctx):
    two_directories(ctx, n=20)
    t = V.table(ctx, "directory_pages")
    assert t["dir:blocky"]["weight"] == 1.0 and t["dir:letty"]["weight"] == 1.0


def test_measured_positives_move_the_rate_for_their_kind(ctx):
    before = V.kind_rates(ctx)["letting"]["p"]
    for i in range(10):
        fid = firm(ctx, f"lettyp{i}", "directory:letty", "Letting agent", status="contacted")
        mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level) VALUES "
                            "(?,?,?,?,?,datetime('now'),'server')", (fid, "form", "first", "x", "sent"))
        ctx.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, from_addr, subject, snippet, category, "
                      "received_at) VALUES (?,?,?,?,?,?,?,datetime('now'))",
                      (fid, mid, "sales@constfix.co.uk", f"jo@lettyp{i}.co.uk", "Re: repairs",
                       "Yes please send your rates, we have a job", "interested"))
    after = V.kind_rates(ctx)["letting"]
    assert after["accepted"] == 10 and after["positive"] == 10 and after["p"] > before * 5


def test_shares_keep_a_10_percent_floor_and_weights_stay_clamped():
    s = V.shares_of({"a": 2.0, "b": 0.5, "c": 0.5, "d": 0.5, "e": 0.5, "f": 0.5, "g": 0.5, "h": 0.5})
    assert min(s.values()) >= 0.0999 and sum(s.values()) == pytest.approx(1.0, abs=0.001)
    s2 = V.shares_of({"a": 100.0, "b": 1.0, "c": 1.0})
    assert s2["b"] == s2["c"] == 0.1 and s2["a"] == pytest.approx(0.8)


def test_ch_bulk_is_never_split(ctx, monkeypatch):
    switch_on(monkeypatch)
    assert "source:ch_bulk" in V.NEVER and V.share_cap(ctx, "ch_requests", "source:ch_bulk", 8000) is None


def test_switched_off_the_store_spends_exactly_as_before(ctx):
    st = Store(ctx)
    st.daily["directory_pages"], st.caps["directory_pages"] = 10, 10
    took = sum(st.take("directory_pages", consumer="dir:letty") for _ in range(12))
    assert took == 10                                                  # only the old day / run caps
    assert ctx.db.kv_get(f"finder_used:directory_pages:dir:letty:{ctx.now().date()}") == "10"   # measured per source


def test_switched_on_a_source_gets_its_share_of_the_day_and_others_keep_theirs(ctx, monkeypatch):
    switch_on(monkeypatch)
    monkeypatch.setattr(V, "cached_shares", lambda c, b: {"dir:letty": 0.2, "dir:blocky": 0.8})
    st = Store(ctx)
    st.daily["directory_pages"], st.caps["directory_pages"] = 100, 100
    took_l = sum(st.take("directory_pages", consumer="dir:letty") for _ in range(30))
    took_b = sum(st.take("directory_pages", consumer="dir:blocky") for _ in range(30))
    assert took_l == 20 and took_b == 30
    assert st.take("directory_pages", consumer="dir:unknown")          # a source the split doesn't cover: as before


def test_discovery_and_the_register_jobs_name_their_consumer():
    root = Path(__file__).resolve().parent.parent / "leadbot" / "finder"
    assert 'store.consumer = "source:" + source' in (root / "__init__.py").read_text()
    for mod, grp in (("ico", "source:ico"), ("rsh", "source:rsh"), ("rmc_self", "source:rmc_self")):
        assert f'store.consumer = "{grp}"' in (root / f"{mod}.py").read_text()
    assert (root / "directories.py").read_text().count('consumer=f"dir:{cfg[\'name\']}"') == 2


def test_find_lane_order_only_when_on(ctx, monkeypatch):
    class J:
        def __init__(self, name):
            self.name, self.lane = name, "find"
    jobs = [J("supply"), J("rsh"), J("ico"), J("discovery")]
    assert [j.name for j in V.order_jobs(ctx, jobs)] == ["supply", "rsh", "ico", "discovery"]       # off: as before
    switch_on(monkeypatch)
    monkeypatch.setattr(V, "cached_weights", lambda c: {"source:ico": 1.8, "source:rsh": 0.6})
    assert [j.name for j in V.order_jobs(ctx, jobs)] == ["supply", "ico", "discovery", "rsh"]


def test_report_runs_read_only(ctx):
    two_directories(ctx)
    from leadbot.audit import RODB
    from leadbot.tools.forms_rate import RoCtx
    text = "\n".join(V.report_lines(RoCtx(RODB(ctx.settings.db_path), ctx.limits, ctx.settings)))
    assert "OFF (finder.value.enabled: false)" in text and "dir:blocky" in text and "Budget ch_requests" in text


def test_report_is_on_the_diag_allowlist():
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_b6value", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b6value"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot finder.value --report\n")] == [["finder.value", "--report"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.value --apply")


# ---------------------------------------------------------------- card C
def test_checker_priority_for_block_sources_and_finders(ctx):
    ctx.db.kv_set("found_priority_yields", '{"at": "9999", "y": {}}')
    assert PR.SOURCE_BASE["rmc_self"] == 0.45 and PR.SOURCE_BASE["agent_relink"] == 0.55
    one = PR.found_priority(ctx, "agent_relink", "core", {"blocks": 1})
    two = PR.found_priority(ctx, "agent_relink", "core", {"blocks": 2})
    assert two - one >= 0.1                                            # +0.1 for 2+ block companies (+ the log bonus)
    seg = {"finders": 0.7, "core": 0.7}
    ctx.tunables.get = (lambda *k, default=None: {"weight": seg[k[1]]} if k and k[0] == "segments" else default)
    assert PR.found_priority(ctx, "brave", "finders", {}) - PR.found_priority(ctx, "brave", "core", {}) == \
        pytest.approx(0.05, abs=0.001)


def test_source_weights_come_from_the_priors_before_10_positives():
    f = {"all": {**SS._blank(), "accepted": 100, "positive": 2}, "dir:blocky": {**SS._blank(), "accepted": 50}}
    assert SS.weights(f) == {}                                        # without priors: as before
    assert SS.weights(f, priors={"dir:blocky": 1.25, "all": 1.0}) == {"dir:blocky": 1.25}


def test_prior_weights_are_clamped(ctx):
    two_directories(ctx)
    w = V.prior_weights(ctx, ["dir:blocky", "dir:letty"])
    assert w["dir:blocky"] == 1.25 and w["dir:letty"] == 0.8


def test_forms_queue_by_client_fit_and_kind_only_when_on_and_longer_than_an_hour(ctx, monkeypatch):
    from leadbot.forms import submit as S
    from leadbot import supply
    lets = [firm(ctx, f"qlet{i}", "test", "Letting agent", score=0.8) for i in range(3)]
    blk = firm(ctx, "qblock", "test", "Block management", score=0.6)
    fnd = firm(ctx, "qfire", "test", "Fire risk assessor", segment="finders", score=0.7)
    old = [r["id"] for r in S.pick_firms(ctx, 2)]
    assert old == lets[:2]                                            # off: score order, as before
    switch_on(monkeypatch)
    monkeypatch.setattr(supply, "lane_pace", lambda c: 100.0)
    assert [r["id"] for r in S.pick_firms(ctx, 2)] == old             # on, but less than an hour ready: as before
    monkeypatch.setattr(supply, "lane_pace", lambda c: 3.0)
    got = [r["id"] for r in S.pick_firms(ctx, 2)]
    assert got[0] == blk and fnd not in got[:1]                       # block manager first (client_fit +2)
    assert set(got) <= set(lets) | {blk, fnd}


# ---------------------------------------------------------------- card A item 2: Brave's free share by template
def _kw(ctx, query, area, segment):
    return ctx.db.insert("INSERT INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,1.0)",
                         (query, segment, area, "brave"))


def test_brave_templates_weighted_by_kind_only_when_on(ctx, monkeypatch):
    from leadbot.finder import keywords as K
    _kw(ctx, "leak detection Hackney", "Hackney", "finders")
    _kw(ctx, "letting agents Hackney", "Hackney", "core")
    assert V.brave_weights(ctx) == {}                                  # off: nothing
    before = [r["query"] for r in K.pick(ctx, "brave", 50)]
    t = V.brave_table(ctx)
    assert t["leak detection"] > 1.0 > t["letting agents"]            # finder 1.2 vs letting 0.3 per 100 (priors)
    switch_on(monkeypatch)
    assert V.brave_weights(ctx)["leak detection"] == t["leak detection"]
    monkeypatch.setattr(V, "brave_weights", lambda c: {"letting agents": 1e-9})
    after = [r["query"] for r in K.pick(ctx, "brave", 50)]
    assert after[-1] == "letting agents Hackney" and sorted(after) == sorted(before)
    monkeypatch.setattr(V, "brave_weights", lambda c: {})
    assert [r["query"] for r in K.pick(ctx, "brave", 50)] == before    # no weights: exactly the old order
