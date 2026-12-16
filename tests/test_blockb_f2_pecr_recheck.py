"""BLOCKB F2 (research R1 round 3): 68 of the last 400 'not confirmed corporate (PECR)' rejects pass the corporate
check now, but the loosened-rule re-check covered only rejects before 15 Dec 18:44 (the 740 live ones are all later).
Every PECR reject before this release goes back to the checker ONCE (existing caps: 40 a run, 400 a day), except
the sources that had 0 of 90 pass (Ray's past form firms, SafeAgent) and the 'retry later' ones."""
from datetime import datetime, timedelta, timezone

from leadbot import supply as S
from tests.test_supply import add, at

PECR = "not confirmed corporate (PECR)"


def _entry():
    return next(e for e in S.LOOSENED if e["name"] == "pecr_all_16dec")


def test_pecr_rejects_after_the_old_cutoff_go_back_once(ctx):
    ctx.now = lambda: at(9)
    bulk = add(ctx, "bulkco", reason=PECR, checked_at="2026-12-16 03:00:00", score=0.8)
    ch = add(ctx, "chco", reason=PECR + ": several Companies House matches", checked_at="2026-12-15 21:00:00",
             source="companies_house", score=0.5)
    brave = add(ctx, "braveco", reason=PECR, checked_at="2026-12-16 01:00:00", source="brave", score=0.3)
    past = add(ctx, "pastform", reason=PECR, checked_at="2026-12-16 02:00:00", source="forms_used")
    safe = add(ctx, "safeag", reason=PECR, checked_at="2026-12-16 02:00:00", source="directory:safeagent")
    later = add(ctx, "chdown", reason=PECR + ": Companies House HTTP 500, retry later",
                checked_at="2026-12-16 02:00:00")
    seg = add(ctx, "segonly", reason="no target segment fit", checked_at="2026-12-16 02:00:00")
    assert [r["id"] for r in S.loosened_candidates(ctx, _entry(), 50)] == [bulk, ch, brave]   # old code: none
    assert S.recheck_loosened(ctx, limit=50) == 3
    st = {r["id"]: r["status"] for r in ctx.db.all("SELECT id, status FROM firms")}
    assert [st[i] for i in (bulk, ch, brave)] == ["found"] * 3
    assert [st[i] for i in (past, safe, later, seg)] == ["rejected"] * 4
    assert ctx.db.kv_get(f"supply_recheck:{bulk}") == "pecr_all_16dec"
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id IN (?,?,?)", (bulk, ch, brave))   # checker: no again
    assert S.recheck_loosened(ctx, limit=50) == 0                                                # once per firm


def test_a_firm_another_entry_already_rechecked_is_not_taken_again(ctx):
    ctx.now = lambda: at(9)
    old = add(ctx, "oldpecr", reason=PECR, checked_at="2026-12-15 11:00:00")      # before 18:44: the 15 Dec entry
    assert S.recheck_loosened(ctx, limit=50) == 1
    assert ctx.db.kv_get(f"supply_recheck:{old}") == "false_rejects_15dec"
    ctx.db.execute("UPDATE firms SET status='rejected' WHERE id=?", (old,))
    assert S.recheck_loosened(ctx, limit=50) == 0


def test_rejects_after_the_release_are_left_to_the_new_rules(ctx):
    ctx.now = lambda: at(9)
    S.recheck_loosened(ctx, limit=50)                                              # first run: the release time
    since = S.loosened_since(ctx, _entry())
    new = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    assert new > since
    add(ctx, "fresh", reason=PECR, checked_at=new)
    assert S.loosened_candidates(ctx, _entry(), 50) == []
