"""Agent 10 (idea #3): new letting / block-management websites from Certificate Transparency (crt.sh).
Saved fixture only (tests/fixtures/ctlog); the network is never touched (conftest stubs ctlog._http_get)."""
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.context import UK
from leadbot.finder import ctlog as C

FIX = Path(__file__).parent / "fixtures" / "ctlog"


@pytest.fixture
def cctx(ctx, monkeypatch):
    ctx.now = lambda: datetime(2026, 12, 16, 3, 0, tzinfo=UK)
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(C, "_now_s", lambda: clock["t"])
    ctx.clock = clock
    live = C._cfg(ctx)                       # FIND1 16 Dec: the feed is OFF live; these tests exercise it switched on
    monkeypatch.setattr(C, "_cfg", lambda c: {**live, "enabled": True})
    return ctx


def rows():
    return json.loads((FIX / "lettings.json").read_text())


def serve(monkeypatch, answer):
    calls = []

    def get(ctx, url):
        calls.append(url)
        return answer() if callable(answer) else answer
    monkeypatch.setattr(C, "_http_get", get)
    return calls


def test_domains_from_crtsh_rows():
    d = C.domains(rows())
    assert set(d) == {"acme-lettings.co.uk", "bigcity-lettings.co.uk", "sunnyspain-holiday-lettings.co.uk",
                      "crownlettings.com", "wixsite.com", "thameslettings.london", "bestprop.co.uk"}
    assert d["acme-lettings.co.uk"] == {"first_seen": "2026-12-10", "cert_id": 9001}
    assert d["bigcity-lettings.co.uk"]["first_seen"] == "2025-06-01"      # earliest certificate, wildcard/mail. dropped
    for bad in ("*.x.co.uk", "info@x.co.uk", "lettings.example.de", "co.uk", "x", ""):
        assert C.registrable(bad) is None
    assert C.registrable("a.b.acme-lettings.co.uk") == "acme-lettings.co.uk"
    assert C.registrable("WWW.Thames-Lettings.London.") == "thames-lettings.london"


def test_keep_rules(cctx):
    from leadbot.finder.store import Store
    s = Store(cctx)
    cctx.db.execute("INSERT INTO firms(name, domain, website, source) VALUES ('Known', 'known-lettings.co.uk', "
                    "'https://known-lettings.co.uk/', 'test')")
    cctx.db.execute("INSERT INTO suppression(kind, value, reason, source) VALUES ('domain', 'stop-lettings.co.uk', 'dnc', 'test')")
    assert C.keep(cctx, s, "acme-lettings.co.uk", "lettings") is None
    assert C.keep(cctx, s, "crownlettings.com", "lettings") is None               # .com with a strong keyword
    assert C.keep(cctx, s, "acme-estates.com", "estates") == ".com without a strong keyword"
    assert C.keep(cctx, s, "bestprop.co.uk", "lettings") == "keyword not in the name"
    assert C.keep(cctx, s, "sunnyspain-holiday-lettings.co.uk", "lettings") == "blocklisted word"
    assert C.keep(cctx, s, "carshalton-lettings.co.uk", "lettings") is None      # 'car' only as a whole word
    assert C.keep(cctx, s, "known-lettings.co.uk", "lettings") == "already known, suppressed or blocked"
    assert C.keep(cctx, s, "stop-lettings.co.uk", "lettings") == "already known, suppressed or blocked"


def test_run_reads_one_keyword_remembers_and_hands_a_batch_to_the_finder(cctx, monkeypatch):
    calls = serve(monkeypatch, (200, (FIX / "lettings.json").read_text(), None))
    out = C.run(cctx)
    assert out["fetched"] and out["keyword"] == "lettings" and len(calls) == 1
    assert "crt.sh/?q=%25lettings%25&output=json" in calls[0]
    assert (out["kept"], out["added"]) == (4, 4)          # acme, bigcity, crownlettings.com, thameslettings.london
    firms = {r["domain"]: r for r in cctx.db.all("SELECT * FROM firms WHERE source='ctlog'")}
    assert set(firms) == {"acme-lettings.co.uk", "bigcity-lettings.co.uk", "crownlettings.com",
                          "thameslettings.london"}
    assert all(f["status"] == "found" and f["website"] == f"https://{f['domain']}/" for f in firms.values())
    assert firms["acme-lettings.co.uk"]["name"] == "Acme Lettings"
    # a certificate first seen in the last 30 days counts as a new firm: checked a little earlier
    assert firms["acme-lettings.co.uk"]["score"] > firms["crownlettings.com"]["score"]
    ev = json.loads(cctx.db.scalar("SELECT data FROM events WHERE type='found' AND firm_id=?",
                                   (firms["acme-lettings.co.uk"]["id"],)))
    assert ev["name_placeholder"] is True
    st = {r["domain"]: r["status"] for r in cctx.db.all("SELECT domain, status FROM ctlog_domains")}
    assert st["sunnyspain-holiday-lettings.co.uk"] == "skipped" and st["wixsite.com"] == "skipped"
    assert cctx.db.kv_get(C.CURSOR) == "1" and cctx.db.kv_get(C.MAXID + "lettings") == "9001"


def test_only_new_certificates_and_no_duplicates(cctx, monkeypatch):
    serve(monkeypatch, (200, (FIX / "lettings.json").read_text(), None))
    C.run(cctx)
    cctx.db.kv_set(C.CURSOR, "0")                          # same keyword again
    cctx.clock["t"] += 3 * 3600
    out = C.run(cctx)
    assert out["fetched"] and out["new_certs"] == 0 and out["added"] == 0
    assert cctx.db.scalar("SELECT COUNT(*) FROM firms WHERE source='ctlog'") == 4


def test_batches_never_flood_the_checker(cctx, monkeypatch):
    serve(monkeypatch, (200, (FIX / "lettings.json").read_text(), None))
    out = C.run(cctx, add=1)
    assert out["kept"] == 4 and out["added"] == 1 and C.pending(cctx.db) == 3
    assert C.add_pending(cctx, 2)["added"] == 2 and C.pending(cctx.db) == 1


def test_polite_spacing_one_request_per_two_minutes(cctx, monkeypatch):
    calls = serve(monkeypatch, (200, "[]", None))
    assert C.run(cctx)["fetched"]
    out = C.run(cctx)                                     # straight away: not allowed
    assert not out["fetched"] and out["why"] == "last request under 2 minutes ago" and len(calls) == 1
    cctx.clock["t"] += 121
    assert C.run(cctx)["fetched"] and len(calls) == 2


@pytest.mark.parametrize("answer", [(502, "", None), (429, "", None), (0, "", "ReadTimeout"), (200, "<html>busy", None)])
def test_crtsh_down_or_slow_backs_off_quietly(cctx, monkeypatch, answer):
    serve(monkeypatch, answer)
    out = C.run(cctx)                                     # never raises
    assert not out["fetched"] and out["why"].startswith("crt.sh unavailable")
    assert cctx.db.scalar("SELECT COUNT(*) FROM firms WHERE source='ctlog'") == 0
    b = json.loads(cctx.db.kv_get(C.BACKOFF))
    assert b["seconds"] == 3600 and C.backoff_left(cctx) == 3600
    assert cctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error' AND source='ctlog'") == 1
    assert cctx.db.kv_get(C.CURSOR) is None              # the same keyword is tried again later
    cctx.clock["t"] += 3601
    C.run(cctx)
    assert json.loads(cctx.db.kv_get(C.BACKOFF))["seconds"] == 7200          # doubles
    serve(monkeypatch, (200, "[]", None))
    cctx.clock["t"] += 7201
    assert C.run(cctx)["fetched"] and cctx.db.kv_get(C.BACKOFF) is None       # a good answer resets it


def test_backoff_is_capped(cctx, monkeypatch):
    serve(monkeypatch, (503, "", None))
    for _ in range(8):
        C.run(cctx)
        cctx.clock["t"] += 13 * 3600
    assert json.loads(cctx.db.kv_get(C.BACKOFF))["seconds"] == C.BACKOFF_MAX_S


def test_robots_no_is_respected_without_backoff(cctx, monkeypatch):
    serve(monkeypatch, (0, "", "robots.txt disallows"))
    out = C.run(cctx)
    assert not out["fetched"] and cctx.db.kv_get(C.BACKOFF) is None


def test_switch_off(cctx, monkeypatch):
    calls = serve(monkeypatch, (200, "[]", None))
    monkeypatch.setattr(C, "_cfg", lambda c: {"on": False})
    assert C.run(cctx)["keyword"] is None and calls == []


def test_read_only_report(cctx, monkeypatch, tmp_path):
    assert "none yet" in C.report(RODB(cctx.settings.db_path))            # before the table exists
    serve(monkeypatch, (200, (FIX / "lettings.json").read_text(), None))
    C.run(cctx)
    text = C.report(RODB(cctx.settings.db_path))
    assert "added 4" in text and "lettings 7/4" in text and "Added firms now: found 4" in text
    assert "blocklisted word 1" in text


def test_job_scheduled_and_preimported():
    from leadbot import main
    src = Path(main.__file__).read_text()
    assert 'Job("ctlog", job_ctlog, every=timedelta(hours=6), lane="find")' in src
    assert '"finder.ctlog"' in src and '"finder.rewatch"' in src


def test_diagnostics_allowlist():
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_ctlog", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_ctlog"] = core
    spec.loader.exec_module(core)
    cmds = core.parse_request("leadbot finder.ctlog --report\nleadbot finder.rewatch --report")
    assert [c.args for c in cmds] == [["finder.ctlog", "--report"], ["finder.rewatch", "--report"]]
    for bad in ("leadbot finder.ctlog --apply", "leadbot finder.ctlog run", "leadbot finder.rewatch --db /x"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)


# ---------------------------------------------------------------- FIND1 16 Dec: switched off cleanly
def test_live_config_switches_the_feed_off(ctx, monkeypatch):
    """crt.sh's robots.txt refuses our user agent, so the feed never read anything: OFF live ('enabled: false'), and
    neither the 6-hour job nor the supply autopilot makes a request, logs a run or hands anything to the finder."""
    calls = serve(monkeypatch, (200, "[]", None))
    assert C.on(ctx) is False
    assert C.run(ctx) == {"keyword": None, "fetched": False, "why": None} and calls == []
    assert not ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='ctlog_run'", default=0)
    from leadbot import supply as S
    monkeypatch.setattr(C, "run", lambda *a, **k: calls.append("run") or {"added": 5})
    assert "ctlog_added" not in S.extra_sources(ctx, 2) and "run" not in calls
    assert not any("certificate logs" in line for line in S.extra_sources_preview(ctx, 2))


@pytest.mark.parametrize("cfg, want", [
    ({"enabled": False}, False), ({"enabled": True}, True),
    ({"enabled": False, "on": True}, False),          # 'enabled' wins over the older key
    ({"on": False}, False), ({"on": True}, True),     # the older quoted "on" key still works
    ({True: False}, False), ({True: True}, True),     # a bare YAML on: key (read as the boolean True) works too
    ({}, False),                                      # nothing set: off (crt.sh refuses us)
])
def test_switch_keys(ctx, monkeypatch, cfg, want):
    monkeypatch.setattr(C, "_cfg", lambda c: cfg)
    assert C.on(ctx) is want


def test_a_live_v10_copy_is_switched_off_by_the_file(tmp_path):
    """Live (diag 20261216-fnd1-d, 10:18 UTC): the bot's own tunables copy is v10 with ctlog {"on": true}; the file's
    higher version replaces it, so the feed really stops."""
    from types import SimpleNamespace
    from leadbot.db import DB
    from leadbot.limits import Tunables
    db = DB(tmp_path / "t.sqlite3")
    db.execute("INSERT INTO tunables(key, value, updated_at, reason) VALUES('all', ?, datetime('now'), 'v10')",
               (json.dumps({"version": 10, "finder": {"ctlog": {"on": True, "add_per_run": 60}}}),))
    tun = Tunables(db, Path(__file__).resolve().parents[1] / "config" / "tunable.yaml")
    assert int(tun.get("version")) >= 11
    assert C.on(SimpleNamespace(tunables=tun)) is False
