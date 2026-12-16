"""LEAD3 16 Dec (research R1 round 6): Brave search templates by measured yield, trial phrases, paced daily share.

Live: 60 keyword runs gave ~0.4 form-capable firms per query; 'block management company', 'managing agents for flats',
'leasehold management company', 'almshouse charity', 'legionella' and the sellers' templates gave 0, while leak
detection (5.0 / query), EICR (3.0), fire door inspection, fire risk assessment, asbestos and serviced accommodation
(1.0) won. The whole daily free share (~58) went between 00:00 and 01:00 UTC.
Old code: keywords.seed() only INSERTed rows, so a changed template weight never reached the existing rows."""
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from leadbot.budget import Budget
from leadbot.finder import keywords

TUN = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "tunable.yaml").read_text())


def _setup(ctx, weights, trial=None):
    ctx.tunables.set(["seed_keywords"], {"core": ["block management company {area}"],
                                         "finders": ["EICR testing company {area}"]}, "test")
    ctx.tunables.set(["seed_keywords_trial"], trial or {}, "test")
    ctx.tunables.set(["keyword_weights"], weights, "test")
    ctx.tunables.set(["areas"], {"boroughs": ["Barnet", "Camden"], "towns": ["Luton"]}, "test")


def _w(ctx, q):
    return ctx.db.scalar("SELECT weight FROM keywords WHERE query=? AND source='brave'", (q,))


def test_a_changed_template_weight_reaches_existing_rows(ctx):
    _setup(ctx, {"block management company {area}": 1.3, "EICR testing company {area}": 0.5})
    keywords.seed(ctx)
    assert _w(ctx, "block management company Barnet") == 1.3 * 1.0
    ctx.db.execute("UPDATE keywords SET weight=weight*1.25 WHERE query='EICR testing company Luton'")   # the brain
    _setup(ctx, {"block management company {area}": 0.0, "EICR testing company {area}": 1.5})
    keywords.seed(ctx)
    assert _w(ctx, "block management company Barnet") == 0                  # old: still 1.3 (INSERT OR IGNORE)
    assert abs(_w(ctx, "EICR testing company Barnet") - 0.7 * 1.5) < 1e-9   # finders 0.7 x the new 1.5
    assert abs(_w(ctx, "EICR testing company Luton") - 0.7 * 0.5 * 1.25 * 3) < 1e-9   # the brain's x1.25 kept
    picked = {r["query"] for r in keywords.pick(ctx, "brave", 50)}
    assert not any(q.startswith("block management company") for q in picked)
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='keyword_weights_applied'"))
    assert ["block management company {area}", 1.3, 0.0] in ev["templates"]
    _setup(ctx, {"block management company {area}": 1.1, "EICR testing company {area}": 1.5})
    keywords.seed(ctx)
    assert _w(ctx, "block management company Barnet") == 1.1                # back on from 0: segment x template


def test_trial_phrases_outer_areas_only_and_judged_after_three_runs(ctx):
    t_good, t_bad = '"block management" "service charge" {area}', '"freehold management" "{area}"'
    _setup(ctx, {}, {"core": [t_good, t_bad]})
    keywords.seed(ctx)
    rows = ctx.db.all("SELECT * FROM keywords WHERE query LIKE '\"%' ORDER BY query")
    assert {r["area"] for r in rows} == {"Barnet", "Luton"}                 # Camden is central London: left out
    assert {r["source"] for r in rows} == {"brave"}
    assert '"freehold management" "Luton"' in {r["query"] for r in rows}
    assert keywords.firm_type_of('"block management" "service charge" Luton', "Luton") == \
        "block management service charge"
    assert keywords.trial_review(ctx) == []                                 # no runs yet
    ctx.db.execute("UPDATE keywords SET runs=2, verified=1 WHERE query LIKE '\"block management\"%'")   # 4 runs, 2
    ctx.db.execute("UPDATE keywords SET runs=1, verified=0 WHERE query LIKE '\"freehold%'")              # 2 runs
    assert keywords.trial_review(ctx) == []                                 # 2 runs: not judged yet
    ctx.db.execute("UPDATE keywords SET runs=2 WHERE query LIKE '\"freehold%'")                          # 4 runs, 0
    ctx.db.execute("INSERT INTO firms(name, domain, website, source, keyword, status) VALUES "
                   "('X', 'x-example.co.uk', 'https://x-example.co.uk/', 'brave', ?, 'checking')",
                   ('"freehold management" "Luton"',))
    assert keywords.trial_review(ctx) == []                                 # a firm still in the checker: wait
    ctx.db.execute("UPDATE firms SET status='rejected'")
    assert keywords.trial_review(ctx) == [t_bad]
    assert _w(ctx, '"freehold management" "Luton"') == 0 and _w(ctx, '"block management" "service charge" Luton') > 0
    kept = [json.loads(r["data"]) for r in ctx.db.all("SELECT data FROM events WHERE type='keyword_trial'")]
    assert {(k["template"], k["kept"]) for k in kept} == {(t_good, True), (t_bad, False)}
    assert keywords.trial_review(ctx) == []                                 # each template judged once


def test_v18_file_switches_off_dead_templates_and_raises_winners():
    w = TUN["keyword_weights"]
    for t in ("block management company {area}", "managing agents for flats {area}",
              "leasehold management company {area}", "almshouse charity {area}", "legionella risk assessment {area}",
              "bathroom supplier {area}", "fire door supplier {area}"):
        assert w[t] == 0.0, t
    for t, was in (("leak detection specialists {area}", 1.0), ("EICR testing company {area}", 0.5),
                   ("fire door inspection {area}", 0.6), ("fire risk assessment company {area}", 1.2),
                   ("asbestos surveyors {area}", 0.8)):
        assert w[t] > was, t
    assert len(TUN["seed_keywords_trial"]["core"]) == 6 and TUN["version"] >= 18


def test_daily_free_share_is_paced_over_the_day(ctx, monkeypatch):
    b = Budget(ctx.db, ctx.limits)
    today = datetime.now(timezone.utc)
    share = b.free_share_today("brave")
    seen = {}
    for hour in (0, 3, 4, 12, 20, 23):
        monkeypatch.setattr(Budget, "_now", staticmethod(lambda h=hour: today.replace(hour=h, minute=30)))
        seen[hour] = b.paced_share("brave")
    assert seen[0] == seen[3] == -(-share // 6) and seen[4] == -(-share * 2 // 6) and seen[23] == share
    monkeypatch.setattr(Budget, "_now", staticmethod(lambda: today.replace(hour=0, minute=30)))
    n = 0
    while b.can_spend("brave") and n < 1000:
        b.record("brave")
        n += 1
    assert n == seen[0] < share                                            # old: the whole share at 00:30
    monkeypatch.setattr(Budget, "_now", staticmethod(lambda: today.replace(hour=5, minute=0)))
    assert b.can_spend("brave")                                            # the next block opens
    assert b.paced_share("places") == b.free_share_today("places")         # only Brave is paced


def test_first_run_after_release_applies_the_new_weights_to_old_rows(ctx):
    """Live: the rows were made with the v16 weights and no record of them exists yet."""
    _setup(ctx, {"block management company {area}": 1.3, "EICR testing company {area}": 0.5})
    keywords.seed(ctx)
    ctx.db.execute("DELETE FROM kv WHERE key='keyword_weights_applied'")     # (test set-up: the pre-release state)
    _setup(ctx, {"block management company {area}": 0.0, "EICR testing company {area}": 1.5})
    keywords.seed(ctx)
    assert _w(ctx, "block management company Luton") == 0
    assert abs(_w(ctx, "EICR testing company Luton") - 0.7 * 1.5) < 1e-9
