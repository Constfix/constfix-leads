"""KEYWORDS 17 Dec - the wider keyword bank (finder/kwbank.py) for the AI firm search (finder/claude_search.py).
Live (diag kw-ev1/kw-ev2): 12 types x 77 places, 6 types skipped for good after ~94 runs - at 350 runs a day the
search would have run out within a day; the pilot gate would then have waited 24-72 h at 0.255 >= 0.15."""
import json
from datetime import datetime

import pytest

from leadbot.context import UK
from leadbot.finder import claude_search as C
from leadbot.finder import keywords, kwbank
from tests.test_lead3_claude_search import ON, Lim, api_response


class _Resp:
    status_code, text = 200, ""

    def json(self):
        return api_response()


class FakeClient:
    """No httpx.MockTransport needed (the local test shim has none): records the request bodies."""

    def __init__(self):
        self.calls = []

    def post(self, url, headers=None, json=None):
        assert url == C.API
        self.calls.append(json)
        return _Resp()

    def close(self):
        pass


class BankLim(Lim):
    def __init__(self, base, over, bank, sub=None):
        super().__init__(base, over)
        self.bank, self.sub = bank, sub

    def get(self, *keys, default=None):
        if keys[:2] == ("finder", "keyword_bank"):
            return self.bank if len(keys) == 2 else self.bank.get(keys[2], default)
        if keys == ("contact_rules", "subcontract_lane") and self.sub is not None:
            return self.sub
        return super().get(*keys, default=default)


@pytest.fixture
def on(ctx):
    ctx.limits = BankLim(ctx.limits, dict(ON), {"claude": True, "brave": False, "new_segments": False})
    ctx.settings.llm_key = "test-key"
    ctx.settings.llm_provider = "anthropic"
    ctx.now = lambda: datetime(2026, 12, 17, 12, 0, tzinfo=UK)
    return ctx


def _run(ctx, ftype, area, in_results, added, ts="2026-12-17 10:00:00", firm_ids=()):
    ctx.db.executescript(C.SCHEMA)
    kid = keywords.ensure(ctx, C.query_of(ftype, area), C.SOURCE, "finders", area)
    ctx.db.execute("UPDATE keywords SET runs=runs+1 WHERE id=?", (kid,))
    ctx.db.execute("INSERT INTO claude_ws_runs(ts, keyword_id, area, ftype, stage, ok, in_results, added, firm_ids) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (ts, kid, area, ftype, "pilot", 1, in_results, added,
                                                  json.dumps(list(firm_ids))))
    return kid


def test_limits_file_switches_the_bank_on_for_accepted_segments_only(ctx):
    s = kwbank.settings(ctx.limits)
    assert s["claude"] is True and s["brave"] is True and s["new_segments"] is False


def test_bank_off_keeps_the_old_pairs(ctx):
    class Off(Lim):
        def get(self, *keys, default=None):
            if keys[:2] == ("finder", "keyword_bank"):
                return {} if len(keys) == 2 else default
            return super().get(*keys, default=default)
    lim = Off(ctx.limits, dict(ON))
    assert C.all_types(lim) == C.TYPES and C.all_types(None) == C.TYPES
    assert len(C.pairs(ctx.tunables, lim)) == len(C.TYPES) * len(C.areas(ctx.tunables))


def test_bank_is_far_wider_and_only_in_segments_the_checker_accepts(on):
    types = C.all_types(on.limits)
    ps = C.pairs(on.tunables, on.limits, C.type_scores(on.db, on.limits))
    assert len(types) >= 40 and len(ps) >= 15000                 # was 12 x 77 = 924
    assert {t[3] for t in types} <= set(kwbank.accepted(on.limits))
    places = {a for a, _t in ps}
    assert "Clapham, London" in places and "Harpenden" in places and "Croydon" in places
    assert not any(a.lower() in {"croydon, london", "harrow, london"} for a in places)   # borough names not repeated
    assert len({C.query_of(t[0], a) for a, t in ps}) == len(ps)  # no query twice


def test_new_segments_only_behind_their_own_switch(on):
    assert not any(t[3].startswith("new:") for t in C.all_types(on.limits))
    on.limits.bank["new_segments"] = True
    got = {t[3] for t in C.all_types(on.limits)}
    assert "new:nursery" in got and "new:academy" in got
    assert not any(t[3] in ("new:fm", "new:subcontract") for t in kwbank.NEW_SEGMENT_TYPES)   # now the lane's own


# ---------------------------------------------------------------- SOURCES-ON: contractors that subcontract
def test_limits_file_has_the_subcontract_lane_on(ctx):
    assert kwbank.subcontract_on(ctx.limits) is True                     # Ray 17 Dec 14:26 UK 'yes target'
    assert "subcontract_partner" in kwbank.accepted(ctx.limits)


def test_subcontract_types_follow_the_lane_not_new_segments(on):
    from leadbot.checker import subcontract
    on.limits.sub = True
    got = {t[0]: t[3] for t in C.all_types(on.limits)}
    assert got["FM firms that subcontract"] == got["maintenance firms that subcontract"] == subcontract.SEGMENT
    assert not any(v.startswith("new:") for v in got.values())           # new_segments still off
    assert kwbank.prior("FM firms that subcontract") == 0.1
    on.limits.sub = False
    got = {t[0] for t in C.all_types(on.limits)}
    assert "FM firms that subcontract" not in got and "subcontract_partner" not in kwbank.accepted(on.limits)


def test_subcontract_types_are_ones_the_checkers_subcontract_rule_takes_in():
    # 'facilities management' / 'maintenance company / contractor / services' are competitor words: the checker's
    # subcontract judge decides them (at the competitor reject); the big FM groups are never leads
    import re
    from leadbot.checker import rules, subcontract
    for text in ("facilities management company", "building maintenance contractor", "maintenance services"):
        assert re.search(rules.COMPETITOR_RE, text), text
    assert subcontract.judge("Mitie Property Services", "", "facilities management").lead is False


def test_brave_subcontract_phrases_only_with_the_lane_and_only_boroughs_and_towns(on):
    segs = on.tunables.get("segments")
    rows = kwbank.brave_rows(on.tunables, segs, subcontract=False)
    assert not any(seg == "subcontract_partner" for _q, seg, _a, _w in rows)
    rows = kwbank.brave_rows(on.tunables, segs, subcontract=True)
    sub = [(q, a, w) for q, seg, a, w in rows if seg == "subcontract_partner"]
    boroughs, towns = on.tunables.get("areas", "boroughs"), on.tunables.get("areas", "towns")
    assert len(sub) == 2 * len(boroughs + towns) and {a for _q, a, _w in sub} == set(boroughs + towns)
    assert "maintenance contractor subcontractors Croydon" in {q for q, _a, _w in sub}
    assert "facilities management company Croydon" in {q for q, _a, _w in sub}
    lead = {q.split(" Croydon")[0]: w for q, _s, a, w in rows if a == "Croydon"}
    assert lead["facilities management company"] < lead["lettings and property management"]   # a small share


def test_brave_seeds_and_picks_subcontract_rows_only_while_the_lane_is_on(on):
    on.limits.bank["brave"] = True
    on.limits.sub = True
    kwbank.seed_brave(on)
    n = on.db.scalar("SELECT COUNT(*) FROM keywords WHERE source='brave' AND segment='subcontract_partner'")
    assert n > 0
    picked = keywords.pick(on, "brave", 100000, segments=("subcontract_partner",))
    assert picked and all(r["segment"] == "subcontract_partner" for r in picked)
    on.limits.sub = False                                                 # Ray turns the lane off: never searched
    assert keywords.pick(on, "brave", 100000, segments=("subcontract_partner",)) == []


def test_order_follows_measured_yield_and_spreads_types_over_places(on):
    sc = C.type_scores(on.db, on.limits)
    assert sc["EICR testing"] > sc["lettings & PM"] > sc["asbestos surveys"] > sc["block managers"]
    assert sc["serviced accommodation"] < 0.1 and sc["housing associations"] < 0.1
    ps = C.pairs(on.tunables, on.limits, sc)
    first_area = ps[0][0]
    head = [t[0] for a, t in ps if a == first_area][:3]
    assert head[0] == "EICR testing"                             # best type first in each place ...
    assert len({t[0] for _a, t in ps[:8]}) >= 5                  # ... and several types before the next place
    assert all(sc[t[0]] < 0.1 for _a, t in ps[-100:])             # the measured losers last


def test_measured_rate_replaces_the_prior(on):
    on.db.executescript(C.SCHEMA)
    for i in range(10):                                          # serviced accommodation: 10 runs, 2 form-capable each
        ids = []
        for j in range(2):
            ids.append(on.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) "
                                    "VALUES (?,?,?,?,?,?)", (f"S{i}{j}", f"s{i}{j}.co.uk", f"https://s{i}{j}.co.uk/",
                                                             "claude_ws", "verified", "form")))
        _run(on, "serviced accommodation", f"Town{i}", 10, 9, firm_ids=ids)
    sc = C.type_scores(on.db, on.limits)
    assert sc["serviced accommodation"] == pytest.approx((20 + 0.0 * 5) / 15, abs=1e-3)
    assert sc["serviced accommodation"] > sc["EICR testing"]


def test_type_skip_ends_after_seven_days(on):
    towns = list(on.tunables.get("areas", "towns"))
    _run(on, "leak detection", towns[0], 10, 1, ts="2026-12-01 10:00:00")
    _run(on, "leak detection", towns[1], 10, 0, ts="2026-12-02 10:00:00")
    assert C.saturated_types(on.db) == {"leak detection"}         # read-only view: no date given
    assert C.saturated_types(on.db, on.now()) == set()           # 15 days ago: runs again (live: skipped for good)
    _run(on, "leak detection", towns[2], 10, 1, ts="2026-12-16 10:00:00")
    _run(on, "leak detection", towns[3], 10, 0, ts="2026-12-17 09:00:00")
    assert C.saturated_types(on.db, on.now()) == {"leak detection"}


def test_bank_skip_is_per_band(on):
    towns = list(on.tunables.get("areas", "towns"))
    _run(on, "EICR testing", towns[0], 10, 1)
    _run(on, "EICR testing", towns[1], 10, 0)
    band_of = {a: b for a, b in C.areas(on.tunables, on.limits)}
    assert C.saturated_types(on.db, on.now(), band_of) == {("EICR testing", 0)}
    picked = C.next_pairs(on, 400)
    assert not any(t[0] == "EICR testing" and band_of[a] == 0 for a, t, _k in picked)
    assert any(t[0] == "EICR testing" and band_of[a] != 0 for a, t, _k in picked)


def test_a_search_that_already_ran_in_other_words_is_never_paid_again(on):
    towns = list(on.tunables.get("areas", "towns"))
    kid = keywords.ensure(on, f"EICR testing company {towns[0]}", "brave", "finders", towns[0])
    on.db.execute("UPDATE keywords SET runs=1 WHERE id=?", (kid,))
    assert kwbank.norm_key(f"EICR testing in {towns[0]}") == kwbank.norm_key(f"EICR testing company {towns[0]}")
    got = [C.query_of(t[0], a) for a, t, _k in C.next_pairs(on, 50)]
    assert f"EICR testing in {towns[0]}" not in got and f"EICR testing in {towns[1]}" in got
    assert on.db.one("SELECT 1 FROM events WHERE type='claude_search_dedup'")


def test_neighbourhood_runs_search_from_london_and_store_the_place(on):
    api = FakeClient()
    on.db.executescript(C.SCHEMA)
    for a, t in C.pairs(on.tunables, on.limits, C.type_scores(on.db, on.limits)):   # every non-bank place has run
        if not a.endswith(", London"):
            k = keywords.ensure(on, C.query_of(t[0], a), C.SOURCE, t[3], a)
            on.db.execute("UPDATE keywords SET runs=1 WHERE id=?", (k,))
    on.limits.over["pilot_runs"] = 1
    C.tick(on, client=api)
    body = api.calls[0]
    assert body["tools"][0]["user_location"]["city"] == "London"
    assert ", London" in body["messages"][0]["content"]
    row = on.db.one("SELECT area, ftype FROM claude_ws_runs ORDER BY id DESC LIMIT 1")
    assert row["area"].endswith(", London")


def test_pilot_at_the_threshold_goes_on_without_the_wait(on):
    on.limits.over["pilot_runs"] = 4
    on.db.executescript(C.SCHEMA)
    ids = [on.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES (?,?,?,?,?,?)",
                        (f"G{i}", f"g{i}.co.uk", f"https://g{i}.co.uk/", "claude_ws", "verified", "form"))
           for i in range(2)]
    for i in range(4):
        on.db.execute("INSERT INTO claude_ws_runs(ts, area, ftype, stage, ok, firm_ids) VALUES (?,?,?,?,?,?)",
                      ("2026-12-17 11:00:00", "Croydon", "EICR testing", "pilot", 1, json.dumps(ids[i:i + 1])))
    assert C.stage(on, C.settings(on.limits)) == "go"            # 0.5 >= 0.3 one hour after: no 24 h wait
    on.db.execute("DELETE FROM kv WHERE key='claude_search_gate'")
    on.db.execute("UPDATE firms SET status='found', channel=NULL")
    assert C.stage(on, C.settings(on.limits)) == "wait"          # below: still waits for the checker


def test_ticks_can_reach_rays_350_runs_a_day():
    assert C.runs_per_tick({"runs_per_day": 60}) == C.RUNS_PER_TICK          # small days: as before
    assert C.runs_per_tick({"runs_per_day": 350}) * 72 >= 350 + 72           # 288 a day was the old ceiling
    assert C.runs_per_tick({"runs_per_day": 350}) == 6


# ---------------------------------------------------------------- Brave rows
def test_brave_rows_cover_neighbourhoods_and_skip_repeats(on):
    on.limits.bank["brave"] = True
    towns = list(on.tunables.get("areas", "towns"))
    k = keywords.ensure(on, f"leak detection specialists {towns[0]}", "brave", "finders", towns[0])
    on.db.execute("UPDATE keywords SET runs=1 WHERE id=?", (k,))
    added = kwbank.seed_brave(on)
    assert added > 5000
    qs = {r["query"] for r in on.db.all("SELECT query FROM keywords WHERE source='brave'")}
    assert "leak detection company Clapham, London" in qs and "EICR testing company Harpenden" in qs
    assert f"leak detection company {towns[0]}" not in qs                 # same words already ran: no repeat
    assert not any(r["segment"] not in kwbank.ACCEPTED for r in
                   on.db.all("SELECT DISTINCT segment FROM keywords WHERE source='brave' AND query LIKE '%, London'"))
    assert kwbank.seed_brave(on) == 0                                       # once per bank


def test_brave_bank_off_adds_nothing(on):
    on.limits.bank["brave"] = False
    assert kwbank.seed_brave(on) == 0
    assert not on.db.one("SELECT 1 FROM keywords WHERE query LIKE '%, London'")


def test_brave_weights_favour_the_measured_winners(on):
    segs = on.tunables.get("segments")
    rows = kwbank.brave_rows(on.tunables, segs)
    w = {q.split(" Clapham")[0]: wt for q, _s, a, wt in rows if a == "Clapham, London"}
    assert w["leak detection company"] > w["EICR testing company"] > w["party wall surveyor"]
    assert min(kwbank.BRAVE_PHRASES, key=lambda x: x[2])[2] >= kwbank.BRAVE_MIN_PRIOR


def test_brave_pick_draws_templates_that_find_form_firms(on):
    on.limits.bank["brave"] = True
    for i, a in enumerate(["Barnet", "Bexley", "Brent", "Bromley"]):        # one template found 3 form firms a search
        on.db.execute("INSERT INTO keywords(query, segment, area, source, weight, runs, verified, last_run) "
                      "VALUES (?,?,?,?,?,?,?,datetime('now','-30 days'))",
                      (f"good phrase {a}", "finders", a, "brave", 1.0, 1, 3))
        on.db.execute("INSERT INTO keywords(query, segment, area, source, weight, runs, verified, last_run) "
                      "VALUES (?,?,?,?,?,?,?,datetime('now','-30 days'))",
                      (f"dead phrase {a}", "finders", a, "brave", 1.0, 1, 0))
    for a in ["Camden", "Croydon", "Ealing", "Enfield", "Harrow", "Hounslow"]:   # never run yet, same weight
        for t in ("good phrase", "dead phrase"):
            on.db.execute("INSERT INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)",
                          (f"{t} {a}", "finders", a, "brave", 1.0))
    f = kwbank.brave_factors(on.db)
    assert f["good phrase {area}"] > 2 and f["dead phrase {area}"] < 1
    got = [r["query"] for r in keywords.pick(on, "brave", 400) if r["query"].startswith(("good", "dead"))
           and r["runs"] == 0]
    first = got[:6]
    assert sum(q.startswith("good") for q in first) >= 4
