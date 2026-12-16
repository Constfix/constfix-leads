"""ENH1 (16 Dec): finder time goes where leads come from. A source with under 5% form leads over 50+ firms checked
(live 7 days: directory:lca 100 checked -> 4 form leads) runs less; it is measured again every week and can earn its
quota back. Also: a malformed redirect no longer kills a whole Companies House run. Offline."""
import json
from datetime import timedelta

import httpx
import pytest

from leadbot.finder import directories, quota


def firms(ctx, source, checked, form, keyword=None):
    base = ctx.db.scalar("SELECT COUNT(*) FROM firms", default=0)
    for i in range(base, base + checked):
        is_form = i - base < form
        ctx.db.insert("INSERT INTO firms(name, domain, website, source, keyword, status, channel) VALUES (?,?,?,?,?,?,?)",
                      (f"{source} {i}", f"{source.replace(':', '-')}-{i}.co.uk", "https://x/", source, keyword,
                       "verified" if is_form else "rejected", "form" if is_form else None))


@pytest.fixture
def data(ctx):
    firms(ctx, "directory:lca", 100, 4)          # 4%: low
    firms(ctx, "directory:tpo", 60, 6)           # 10%: ok
    firms(ctx, "brave", 30, 0)                   # too few to judge
    return ctx


def test_low_yield_directory_gets_a_lower_quota(data):
    ctx = data
    r = quota.review(ctx, force=True)
    assert r["factors"] == {"dir:lca": 0.25}
    assert quota.factor(ctx, "dir:lca") == 0.25 and quota.factor(ctx, "dir:tpo") == 1.0
    assert quota.factor(ctx, "source:brave") == 1.0                     # 30 checked: not judged yet
    assert quota.factor(ctx, "source:directories") == 1.0               # all directories together: 16/160 = 10%
    lines = "\n".join(quota.report_lines(ctx))
    assert "dir:lca" in lines and "LOW x0.25" in lines and "too few to judge" in lines


def test_weekly_remeasure_can_give_the_quota_back(data, monkeypatch):
    ctx = data
    quota.review(ctx, force=True)
    firms(ctx, "directory:lca", 100, 30)          # the directory improves
    assert quota.factor(ctx, "dir:lca") == 0.25   # still last week's decision
    later = ctx.now() + timedelta(days=8)
    monkeypatch.setattr(ctx, "now", lambda: later)
    assert quota.factor(ctx, "dir:lca") == 1.0
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='yield_quota' ORDER BY id DESC")["data"])
    assert ev["back"] == ["dir:lca"]


def test_switch_off(data):
    ctx = data
    ctx.tunables.set(["finder", "yield_quota"], {"enabled": False}, "test")
    assert quota.factor(ctx, "dir:lca") == 1.0
    ctx.tunables.set(["finder", "yield_quota"], {True: True, "min_yield": 0.02}, "test (YAML 'on:' key)")
    assert quota.review(ctx, force=True)["factors"] == {}


def test_low_directory_runs_last_less_often_and_takes_less(data, monkeypatch):
    ctx = data
    quota.review(ctx, force=True)
    cfgs = [{"name": "lca", "enabled": True}, {"name": "tpo", "enabled": True}]
    monkeypatch.setattr(directories, "configs", lambda c: cfgs)
    monkeypatch.setattr(directories, "_start_urls", lambda c, cfg: [(f"https://{cfg['name']}.example/list", None)])
    calls = []

    def crawl(c, store, cfg, url, area, max_new, pages):
        calls.append((cfg["name"], max_new))
        return list(range(1000 + len(calls) * 100, 1000 + len(calls) * 100 + max_new)), False, False
    monkeypatch.setattr(directories, "_crawl_listing", crawl)

    class S:
        halt = False

        def can(self, kind):
            return True
    first = directories._discover(ctx, S(), 40, None)
    assert calls[0] == ("tpo", 40) and len(first) == 40            # the better directory first; run already full
    calls.clear()
    monkeypatch.setattr(directories, "_crawl_listing",
                        lambda c, store, cfg, url, area, max_new, pages: (calls.append((cfg["name"], max_new)) or
                                                                          ([] if cfg["name"] == "tpo" else
                                                                           list(range(max_new))), False, False))
    got = directories._discover(ctx, S(), 40, None)
    assert ("lca", 10) in calls and len(got) == 10                 # a quarter of what's left
    calls.clear()
    directories._discover(ctx, S(), 40, None)
    assert not any(n == "lca" for n, _ in calls)                   # at most once every 6 hours


def test_malformed_redirect_no_longer_kills_a_run(tmp_path):
    from leadbot.finder import guess
    from leadbot.http import PoliteFetcher

    def handler(req):
        if req.url.path == "/":
            return httpx.Response(301, headers={"Location": "https:index.html"})
        return httpx.Response(404)
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    assert guess._get(client, "https://odd-redirect.co.uk/", 5) is None
    page = PoliteFetcher(tmp_path, per_host_delay=0, client=client).get("https://odd-redirect.co.uk/")
    assert not page.ok and page.error == "InvalidURL"


def test_one_bad_lookup_doesnt_stop_the_others(ctx, monkeypatch):
    from leadbot.finder import guess

    def fake(client, ua, name, no, pc, alt_names=(), cache=None, **kw):     # (BUG1: wide-shape options)
        if name == "Bad":
            raise httpx.InvalidURL("For absolute URLs, path must be empty or begin with '/'")
        return guess.Guess(f"https://{name.lower()}.co.uk/", 1, 0.1, "names the firm")
    monkeypatch.setattr(guess, "guess", fake)
    out = guess.guess_many(ctx, [("Good", None, None), ("Bad", None, None), ("Fine", None, None)], workers=2)
    assert [g.site for g in out] == ["https://good.co.uk/", None, "https://fine.co.uk/"]
    assert out[1].reason == "lookup error (InvalidURL)"


def test_allowlisted_read_only_report():
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("upd_core5", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core5"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.quota --report --days 7\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.quota --apply\n")
