"""Agent 13 (15 Dec): the one-off re-run of the last 7 days' 'no verifiable fact' and 'not confirmed corporate (PECR)'
rejects through the new checks. Dry run by default; --apply puts them back to 'found'; once per RESCUE_VERSION at
startup (kv flag); each firm once; never 'retry later' / 'no key' rejects or firms in any other status."""
import pytest

from leadbot.checker import fixflags, rescue, rules
from leadbot.checker.check import NOT_CORPORATE


def add(ctx, name, reason, status="rejected", days_ago=1):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, source, status, reject_reason, checked_at) "
        "VALUES (?,?,?,?,?,datetime('now', ?))",
        (name, name.lower().replace(" ", "") + ".co.uk", "test", status, reason, f"-{days_ago} days"))


def status(ctx, fid):
    return ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,))


@pytest.fixture
def firms(ctx):
    return {
        "fact": add(ctx, "Fact Firm", "no verifiable fact", days_ago=2),
        "pecr": add(ctx, "Pecr Firm", NOT_CORPORATE, days_ago=1),
        "pecr2": add(ctx, "Pecr Two", NOT_CORPORATE + ": several Companies House matches", days_ago=3),
        "retry": add(ctx, "Retry Firm", NOT_CORPORATE + ": Companies House HTTP 500, retry later"),
        "nokey": add(ctx, "Nokey Firm", NOT_CORPORATE + ": no Companies House key"),
        "old": add(ctx, "Old Firm", "no verifiable fact", days_ago=10),
        "dnc": add(ctx, "Dnc Firm", "no verifiable fact", status="dnc"),
        "area": add(ctx, "Area Firm", "outside area (London and the towns within about an hour of it)"),
        "sole": add(ctx, "Sole Firm", "sole trader / ordinary partnership (PECR)"),
    }


def test_dry_run_counts_and_changes_nothing(ctx, firms):
    res = rescue.requeue(ctx)
    assert (res["fact"], res["pecr"], res["requeued"], res["apply"]) == (1, 2, 0, False)
    assert len(res["sample"]) == 3
    assert all(status(ctx, fid) == ("dnc" if k == "dnc" else "rejected") for k, fid in firms.items())
    assert not ctx.db.kv_get(f"rescue:{firms['fact']}")


def test_apply_requeues_only_the_two_kinds_once(ctx, firms):
    res = rescue.requeue(ctx, apply=True)
    assert res["requeued"] == 3
    assert {k for k, fid in firms.items() if status(ctx, fid) == "found"} == {"fact", "pecr", "pecr2"}
    assert status(ctx, firms["dnc"]) == "dnc" and status(ctx, firms["retry"]) == "rejected"
    assert ctx.db.kv_get(f"rescue:{firms['pecr']}") == rescue.RESCUE_VERSION
    assert ctx.db.kv_get(f"fact_nollm:{firms['fact']}") == "1"          # no AI spend on the re-run
    assert ctx.db.kv_get(f"fact_nollm:{firms['pecr']}") is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='rescue_requeued'") == 1
    # rejected again by the new checks: not put back a second time for the same version
    ctx.db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now') WHERE id IN (?,?,?)",
                   (firms["fact"], firms["pecr"], firms["pecr2"]))
    again = rescue.requeue(ctx, apply=True)
    assert again["requeued"] == 0 and again["already_done"] == 3


def test_days_window_and_limit(ctx, firms):
    assert rescue.requeue(ctx, days=14)["fact"] == 2
    assert rescue.requeue(ctx, apply=True, limit=1)["requeued"] == 1


def test_a_switched_off_part_is_left_alone(ctx, firms, monkeypatch):
    monkeypatch.setattr(rules, "fact_fallback_on", lambda c: False)
    res = rescue.requeue(ctx)
    assert (res["fact"], res["pecr"]) == (0, 2)
    monkeypatch.setitem(fixflags.ON, "legal_pages", False)
    res = rescue.requeue(ctx)
    assert (res["fact"], res["pecr"]) == (0, 0)


def test_startup_runs_once_per_version(ctx, firms, monkeypatch):
    first = rescue.startup(ctx)
    assert first["requeued"] == 3 and ctx.db.kv_get(rescue.KV_VERSION) == rescue.RESCUE_VERSION
    assert rescue.startup(ctx) is None                                    # same release, restarted: nothing
    monkeypatch.setattr(rescue, "RESCUE_VERSION", "2")                    # a later release that bumps it
    ctx.db.execute("UPDATE firms SET status='rejected', checked_at=datetime('now') WHERE id=?", (firms["pecr"],))
    assert rescue.startup(ctx)["requeued"] == 1


def test_firm_changed_meanwhile_is_left_alone(ctx, firms, monkeypatch):
    real = rescue.candidates

    def racing(c, days=7):
        out = real(c, days)
        ctx.db.execute("UPDATE firms SET status='dnc' WHERE id=?", (firms["fact"],))     # opt-out arrives meanwhile
        return out
    monkeypatch.setattr(rescue, "candidates", racing)
    res = rescue.requeue(ctx, apply=True)
    assert res["requeued"] == 2 and status(ctx, firms["fact"]) == "dnc"


def test_cli_dry_run(ctx, firms, capsys):
    rescue.main(["--days", "7"])
    out = capsys.readouterr().out
    assert '"fact": 1' in out and "dry run" in out
    assert status(ctx, firms["fact"]) == "rejected"


def test_startup_trickles_daily_no_fact_first(ctx, firms, monkeypatch):
    """15 Dec: a week of rejects can be ~17,000 firms - at most DAILY_LIMIT a day, no-fact firms first, and the
    version is only finished when nothing is left."""
    import datetime as dt
    monkeypatch.setattr(rescue, "DAILY_LIMIT", 2)
    day = [dt.datetime(2026, 12, 16, 3, 0)]
    monkeypatch.setattr(ctx, "now", lambda: day[0], raising=False)
    first = rescue.startup(ctx)
    assert first["requeued"] == 2 and first["fact"] == 1 and first["pecr"] == 1 and first["left"] == 1
    assert ctx.db.kv_get(rescue.KV_VERSION) != rescue.RESCUE_VERSION
    assert rescue.startup(ctx) is None                                    # same day (restart / nightly): nothing
    day[0] = dt.datetime(2026, 12, 17, 2, 30)
    second = rescue.startup(ctx)
    assert second["requeued"] == 1 and second["pecr"] == 1 and second["left"] == 0
    assert ctx.db.kv_get(rescue.KV_VERSION) == rescue.RESCUE_VERSION
    day[0] = dt.datetime(2026, 12, 18, 2, 30)
    assert rescue.startup(ctx) is None
