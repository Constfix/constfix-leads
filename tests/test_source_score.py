"""IMP1 (16 Dec): reply-weighted source scoring - funnel per source, shrunk weights, check-priority tilt, report."""
import pytest

from deploy.updater import core
from leadbot.finder import priority, source_score as ss


def firm(ctx, name, source, keyword=None, status="contacted", channel="form"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, keyword, status, channel) VALUES "
                         "(?, ?, ?, ?, ?, ?, ?)", (name, name.lower().replace(" ", "") + ".co.uk",
                                                   "https://x.co.uk/", source, keyword, status, channel))


def send(ctx, fid, accepted=True, status="sent"):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, proof_level, sent_at) VALUES "
                         "(?, 'form', 'first', 'hi', ?, ?, datetime('now'))",
                         (fid, status, "server" if accepted else "unconfirmed"))


def reply(ctx, fid, cat):
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?, 'sales', ?, "
                   "datetime('now'))", (fid, cat))


def build(ctx, per_source):
    """per_source: {source: (n_firms, n_accepted, n_human, n_acks, keyword)}"""
    for src, (n, acc, hum, acks, kw) in per_source.items():
        for i in range(n):
            fid = firm(ctx, f"{src.replace(':', ' ')} Firm {i}", src, kw)
            send(ctx, fid, accepted=i < acc)
            if i < hum:
                reply(ctx, fid, "interested" if i == 0 else "question")
            elif i < hum + acks:
                reply(ctx, fid, "autoack")


def test_funnel_counts_firms_per_group(ctx):
    build(ctx, {"ch_bulk": (10, 8, 1, 2, "bulk:68320 property management"), "directory:tpi": (5, 5, 2, 0, None)})
    fid = firm(ctx, "Not Yet Ltd", "ch_bulk", "bulk:68320 property management", status="found")
    f = ss.funnel(ctx)
    assert f["sic:68320"]["sent"] == 10 and f["sic:68320"]["accepted"] == 8 and f["sic:68320"]["human"] == 1
    assert f["sic:68320"]["acks"] == 2 and f["sic:68320"]["positive"] == 1 and f["sic:68320"]["found"] == 11
    assert f["dir:tpi"]["human"] == 2 and f["source:directories"]["sent"] == 5
    assert f["all"]["sent"] == 15 and f["all"]["human"] == 3
    assert fid


def test_no_weights_until_enough_person_replies(ctx):
    build(ctx, {"ch_bulk": (30, 30, 2, 0, None), "osm": (30, 30, 1, 0, None)})
    assert ss.weights(ss.funnel(ctx)) == {}
    assert ss.tilt(ctx, "ch_bulk") == 0.0


def test_weights_favour_sources_whose_firms_reply_and_stay_bounded(ctx):
    build(ctx, {"directory:tpi": (40, 40, 8, 0, None), "ch_bulk": (60, 60, 1, 5, None),
                "osm": (10, 10, 3, 0, None)})
    w = ss.weights(ss.funnel(ctx))
    assert w["dir:tpi"] > 1.0 > w["source:ch_bulk"]
    assert "source:osm" not in w                      # too few accepted sends for its own weight
    assert all(0.6 <= v <= 1.6 for v in w.values())
    # an auto-reply is not a person replying
    assert ss.funnel(ctx)["source:ch_bulk"]["human"] == 1


def test_found_priority_tilts_but_only_a_little(ctx):
    build(ctx, {"directory:tpi": (40, 40, 10, 0, None), "ch_bulk": (60, 60, 0, 0, None)})
    ctx.db.execute("DELETE FROM kv WHERE key='source_reply_weights'")
    good = ss.tilt(ctx, "directory:tpi")
    bad = ss.tilt(ctx, "ch_bulk")
    assert 0 < good <= ss.MAX_TILT and -ss.MAX_TILT <= bad < 0
    p_good = priority.found_priority(ctx, "directory:tpi", "core")
    p_bad = priority.found_priority(ctx, "ch_bulk", "core")
    assert p_good > p_bad


def test_weights_are_cached_for_an_hour(ctx, monkeypatch):
    build(ctx, {"directory:tpi": (40, 40, 10, 0, None), "ch_bulk": (60, 60, 0, 0, None)})
    first = ss.cached_weights(ctx)
    monkeypatch.setattr(ss, "funnel", lambda c, days=30: pytest.fail("recomputed inside the hour"))
    assert ss.cached_weights(ctx) == first


def test_report_lines_and_daily_line(ctx):
    assert ss.report_line(ctx) is None                 # nothing to say before any person replies
    build(ctx, {"directory:tpi": (40, 40, 8, 0, None), "ch_bulk": (60, 60, 1, 5, None)})
    lines = ss.report_lines(ctx)
    assert lines[1].startswith("ALL: ") and any(x.startswith("dir:tpi:") and "x" in x for x in lines)
    assert ss.report_line(ctx).startswith("🧭 Replies by source: tpi 8 of 40")


def test_report_cli_runs(ctx, monkeypatch, capsys):
    import leadbot.context as c
    monkeypatch.setattr(c, "build_context", lambda: ctx)
    ss.main(["--report", "--days", "7"])
    assert "found -> checked" in capsys.readouterr().out


def test_diagnostics_allowlist():
    cmds = core.parse_request("leadbot finder.source_score --report --days 30\n")
    assert cmds and cmds[0].kind == "module"
    for bad in ("leadbot finder.source_score --apply", "leadbot finder.source_score --days 999"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad + "\n")
