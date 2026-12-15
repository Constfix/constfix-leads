"""Agent 5 (Ray, 16 Dec 01:11: "many more Fixflo users"): Common Crawl index, WARC confirm, cache back-scan, requeue,
job ads, existing Fixflo clients from the sales@ inbox. Saved fixtures only (tests/fixtures/portal_sources)."""
import json
import os
import sys
from email.message import EmailMessage
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.finder import directories as D
from leadbot.finder import portal_sources as S
from leadbot.finder import portal_users as P
from leadbot.http import Page
from leadbot.portal_hosts import tag, tags_of

FIX = Path(__file__).parent / "fixtures" / "portal_sources"
CRAWL1 = "https://index.commoncrawl.org/CC-MAIN-2026-49-index"
BASE1 = f"{CRAWL1}?url=*.fixflo.com&output=json&fl=url"


class Router:
    """url -> (status, fixture file or text); unknown -> 404. Records every request."""

    def __init__(self, routes: dict):
        self.routes, self.calls = routes, []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        hit = self.routes.get(url)
        if hit is None:
            return Page(url, url, 404, "")
        status, body = hit
        text = (FIX / body).read_text() if (FIX / body).is_file() else body
        return Page(url, url, status, text, blocked=status in (403, 429))


def cc_routes(**extra):
    return {S.CC_COLLINFO: (200, "collinfo.json"), BASE1 + "&showNumPages=true": (200, "numpages.json"),
            BASE1 + "&page=0": (200, "page0.ndjson"), BASE1 + "&page=1": (200, "page1.ndjson"), **extra}


def test_common_crawl_reads_each_crawl_once_a_few_requests_at_a_time(ctx):
    ctx.fetcher = Router(cc_routes())
    out = S.cc_subdomains_step(ctx)
    assert out["requests"] == S.CC_REQUESTS_PER_RUN == 4          # collinfo, page count, page 0, page 1
    subs = {r["sub"]: r for r in ctx.db.all("SELECT * FROM portal_subs")}
    assert set(subs) == {"acmeestates", "kingsway", "riverside-lets"}           # Fixflo's own hosts dropped
    assert {r["found_by"] for r in subs.values()} == {"commoncrawl"} and out["new"] == 3
    assert ctx.db.kv_get("cc_done:CC-MAIN-2026-49")
    ctx.fetcher.calls.clear()
    out2 = S.cc_subdomains_step(ctx)                             # crawl 1 done, collinfo kept: older crawls next
    assert S.CC_COLLINFO not in ctx.fetcher.calls and not any("2026-49" in u for u in ctx.fetcher.calls)
    assert out2["requests"] == 4 and out2["crawls_done"] >= 4    # older crawls: 404 = no captures, done
    crawls = json.loads(ctx.db.kv_get("cc_collinfo"))["crawls"]
    assert len(crawls) == S.CC_CRAWLS                            # the newest 6 only


def test_common_crawl_backs_off_on_503(ctx):
    ctx.fetcher = Router(cc_routes(**{BASE1 + "&showNumPages=true": (503, "busy")}))
    S.cc_subdomains_step(ctx)
    assert S._backing_off(ctx)
    ctx.fetcher.calls.clear()
    assert S.cc_subdomains_step(ctx)["requests"] == 0 and ctx.fetcher.calls == []


def test_warc_record_confirms_a_fixflo_link_on_a_known_agents_repair_page(ctx, monkeypatch):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, score) "
                        "VALUES ('Oakwood Estates','oakwood.test','https://oakwood.test/','tpo','verified','core',0.6)")
    q = (f"{CRAWL1}?url=oakwood.test/*&output=json&fl=url,filename,offset,length,status&filter=status:200"
         f"&filter=url:{S.REPAIR_URL}&limit=3")
    ctx.fetcher = Router({S.CC_COLLINFO: (200, "collinfo.json"), q: (200, "site_cdx.ndjson")})
    reads = []
    monkeypatch.setattr(S, "WARC_GET", lambda c, rec: reads.append(rec) or (FIX / "warc_record.txt").read_text())
    out = S.cc_confirm_sites(ctx)
    assert out == {"firms": 1, "records": 1, "tagged": 1} and len(reads) == 1
    assert reads[0]["offset"] == "1234" and reads[0]["length"] == "5678"
    assert tags_of(ctx.db, fid) == {"fixflo": "warc"}
    assert S.cc_confirm_sites(ctx)["firms"] == 0                 # tagged / looked at: not again


def _cache_file(d: Path, name: str, url: str, text: str) -> None:
    (d / f"{name}.json").write_text(json.dumps({"url": url, "final_url": url, "status": 200, "text": text,
                                                "blocked": False, "error": None}))


def test_cache_backscan_tags_with_zero_requests_and_requeues_segment_rejects_only(ctx, tmp_path):
    ins = "INSERT INTO firms(name, domain, website, source, status, reject_reason, score) VALUES (?,?,?,?,?,?,?)"
    seg = ctx.db.insert(ins, ("Riverside Lets", "riverside.test", "https://riverside.test/", "osm", "rejected",
                              "no target segment fit (site doesn't show a target type)", 0.3))
    far = ctx.db.insert(ins, ("Northern Lets", "northern.test", "https://northern.test/", "osm", "rejected",
                              "outside area (London and the towns within about an hour of it)", 0.3))
    pecr = ctx.db.insert(ins, ("Sole Lets", "sole.test", "https://sole.test/", "osm", "rejected",
                               "sole trader / ordinary partnership (PECR)", 0.3))
    link = '<a href="https://{0}.fixflo.com/Issue/Create">Report a repair</a>'
    _cache_file(tmp_path, "a", "https://riverside.test/tenants/", link.format("riverside"))
    _cache_file(tmp_path, "b", "https://www.northern.test/", link.format("northern"))
    _cache_file(tmp_path, "c", "https://sole.test/contact", link.format("sole"))
    _cache_file(tmp_path, "d", "https://riverside.fixflo.com/", "<a href='https://riverside.fixflo.com/x'>x</a>")
    _cache_file(tmp_path, "e", "https://other.test/", "<p>We like fixflo.com</p>")
    ctx.fetcher = Router({})
    out = S.cache_backscan(ctx, tmp_path)
    assert ctx.fetcher.calls == [] and out["files"] == 5 and out["tagged"] == 3
    assert tags_of(ctx.db, seg) == {"fixflo": "cache"} and tags_of(ctx.db, far) == {"fixflo": "cache"}
    assert S.cache_backscan(ctx, tmp_path)["files"] == 0          # incremental by file time
    assert S.requeue_tagged(ctx) == {"requeued": 1}
    st = {r["id"]: (r["status"], r["score"]) for r in ctx.db.all("SELECT id, status, score FROM firms")}
    assert st[seg] == ("found", 0.85)                             # back to the checker, near the front
    assert st[far][0] == "rejected" and st[pecr][0] == "rejected"  # area / PECR stay out
    assert S.requeue_tagged(ctx) == {"requeued": 0}               # once


def test_job_ads_off_without_keys_and_hint_in_registrations(ctx):
    from leadbot.registrations.telegram import registrations_text
    assert S.job_employers(ctx) == []
    text = registrations_text(ctx)
    assert "reed.co.uk/developers/jobseeker" in text and "developer.adzuna.com" in text


def test_job_ads_employers_found_recruiters_skipped(ctx, monkeypatch):
    monkeypatch.setattr(ctx.settings, "reed_key", "k1")
    monkeypatch.setattr(ctx.settings, "adzuna_app_id", "id")
    monkeypatch.setattr(ctx.settings, "adzuna_app_key", "k2")
    calls = []

    def fake(c, url, params, auth=None):
        calls.append((url, params.get("keywords") or params.get("what"), auth))
        return json.loads((FIX / ("reed.json" if "reed" in url else "adzuna.json")).read_text())
    monkeypatch.setattr(S, "JOBS_GET", fake)
    monkeypatch.setattr(D, "GUESS", lambda c, name, no, pc: {"Kingsway Residential Ltd": "https://kingsway.test",
                                                              "Oak Lettings": "https://oaklets.test"}.get(name))
    monkeypatch.setattr(P, "_lookup_company", lambda c, s, name: {})
    homes = {"https://kingsway.test/": "<p>Kingsway Residential, 3 Long Lane, London SE1 4PG</p>",
             "https://oaklets.test/": "<p>Oak Lettings, 9 High St, Croydon CR0 1NX</p>"}
    ctx.fetcher = type("F", (), {"get": lambda self, u, use_cache=True: Page(u, u, 200, homes[u]) if u in homes
                                 else Page(u, u, 404, "")})()
    from leadbot.finder.store import Store
    out = S.jobs_step(ctx, Store(ctx))
    assert {c[1] for c in calls} == {"fixflo"} and calls[0][2] == ("k1", "")
    assert (out["employers"], out["added"]) == (2, 2)             # recruiter and duplicate skipped
    rows = {r["domain"]: r["source"] for r in ctx.db.all("SELECT * FROM firms WHERE source LIKE 'jobs:%'")}
    assert rows == {"kingsway.test": "jobs:reed", "oaklets.test": "jobs:adzuna"}
    fid = ctx.db.scalar("SELECT id FROM firms WHERE domain='kingsway.test'")
    assert tags_of(ctx.db, fid) == {"fixflo": "jobs"}
    assert S.jobs_step(ctx, Store(ctx))["employers"] == 0         # once a day


def _fixflo_email() -> EmailMessage:
    m = EmailMessage()
    m["From"] = "Acme Estates via Fixflo <no-reply@fixflo.com>"
    m["Reply-To"] = "maintenance@acmeestates.co.uk"
    m["To"] = "sales@constfix.co.uk"
    m["Subject"] = "New job: leak in flat 4"
    m.set_content("A new job has been assigned to you.")
    m.add_alternative('<p>A new job: <a href="https://acmeestates.fixflo.com/Job/Details/123">view job</a></p>',
                      subtype="html")
    return m


def test_agencies_sending_jobs_via_fixflo_are_existing_clients(ctx):
    from leadbot.checker import rules
    out = S.mark_client_from_fixflo_email(ctx.db, _fixflo_email())
    assert out == {"names": ["Acme Estates"], "domains": ["acmeestates.co.uk"], "portals": ["acmeestates"]}
    assert rules.suppressed_name(ctx.db, "Acme Estates Ltd") and rules.suppressed_domain(ctx.db, "acmeestates.co.uk")
    assert ctx.db.one("SELECT status FROM portal_subs WHERE sub='acmeestates'")["status"] == "client"
    # the portal is never resolved into a lead, even when Common Crawl lists it later
    assert P.remember(ctx.db, "acmeestates", "commoncrawl") is False
    assert not ctx.db.all("SELECT * FROM portal_subs WHERE status='new'")


def test_ray_sync_inbox_routes_fixflo_notifications_to_the_client_mark(ctx):
    from leadbot import ray_sync
    out = {"messages": 0, "own": 0, "bot_thread": 0, "bounce": 0, "human": 0, "rows": 0, "stop": 0, "complaint": 0,
           "suppressed": []}
    ray_sync._inbox_message(ctx, _fixflo_email().as_bytes(), {"constfix.co.uk"}, set(), "2026-12-16", out)
    assert out["fixflo_client"] == 1 and out["human"] == 0 and out["rows"] == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM suppression WHERE source='fixflo_jobs'") == 2


def test_sources_report_read_only(ctx, tmp_path):
    ctx.fetcher = Router(cc_routes())
    S.cc_subdomains_step(ctx)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                        "('X Lets','x.test','https://x.test/','osm','verified')")
    tag(ctx.db, fid, "fixflo", "https://x.fixflo.com/", "cache")
    text = "\n".join(S.sources_report(RODB(ctx.db.path)))
    assert "portals commoncrawl: new 3" in text and "tagged via cache: 1" in text
    assert "crawls read 1 (CC-MAIN-2026-49)" in text
    empty = tmp_path / "e.db"
    import sqlite3
    sqlite3.connect(empty).execute("CREATE TABLE kv (key TEXT, value TEXT)")
    assert "Per source" in "\n".join(S.sources_report(RODB(empty)))


def test_allowlist_accepts_report_sources():
    import importlib.util
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.portal_users --report --sources\n")[0].args == \
        ["finder.portal_users", "--report", "--sources"]


def test_wayback_machine_is_not_used():
    src = (Path(S.__file__)).read_text()
    assert "web.archive.org" not in src and "archive.org/cdx" not in src


# ---------------------------------------------------------------- checker: a firm on Fixflo counts as a core firm
from tests.test_checker import add_firm, firm, web  # noqa: E402,F401
from tests.test_false_rejects import ch_item, run as check_run, site_pages  # noqa: E402


def test_checker_accepts_a_firm_running_a_fixflo_portal_as_core(ctx, web):
    about = "<h2>About</h2><p>Founded in 1998 by two friends who still run it today from Hackney.</p>"
    body = "<h1>Welcome to {0}</h1><p>Friendly and independent since 1998.</p>"
    for name, no, extra in (("Pinecroft", "08555555", ""),
                            ("Elmcroft", "08555556", "<a href='https://elmcroft.fixflo.com/Issue/Create'>Report a repair</a>")):
        web["sites"][f"{name.lower()}.co.uk"] = site_pages(
            name, body.format(name) + extra, f"<p>{name} Ltd. Company No. {no}. London E8 1AA</p>", about=about)
        web["ch"][no] = ch_item(f"{name.upper()} LIMITED", no)
    plain = add_firm(ctx, "Pinecroft", "pinecroft.co.uk")
    st, f = check_run(ctx, web, plain, None)
    assert st == "rejected" and f["reject_reason"].startswith("no target segment fit")
    onff = add_firm(ctx, "Elmcroft", "elmcroft.co.uk")
    st, f = check_run(ctx, web, onff, None)
    assert tags_of(ctx.db, onff) == {"fixflo": "site"}
    assert f["segment"] == "core" and (st == "verified" or "segment" not in (f["reject_reason"] or "")), \
        (st, f["reject_reason"])
