"""ENH2 (16 Dec, coordinator-approved with conditions): agents' Fixflo / Dwellant portals from Common Crawl's PUBLISHED
index files (data.commoncrawl.org), not the index server that refuses us. Byte ranges only: cluster.idx binary search ->
the few index blocks for *.fixflo.com / *.dwellant.com -> agents' portal hosts. Off until the lead switches it on.
In-memory fake files; no network."""
import gzip
import importlib.util
import sys
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.finder import cc_files as C
from leadbot.finder import portal_users as P
from leadbot.finder.store import Store
from leadbot.http import Page
from leadbot.portal_hosts import tag, tags_of

CRAWL = "CC-MAIN-2026-47"
OLDER = "CC-MAIN-2026-43"
HOSTS = ["com,dwellant,boydens-secure)/account/logon", "com,dwellant,newagent-secure)/", "com,dwellant,secure)/",
         "com,dwellant)/", "com,fixflo)/", "com,fixflo,acmeestates)/", "com,fixflo,acmeestates)/auth/homeissuecreate",
         "com,fixflo,help)/articles", "com,fixflo,kingsway)/", "com,fixflo,riverside-lets)/issuereport/createissue",
         "com,fixflo,www)/pricing", "com,fixflogroup)/", "com,gamma)/"]


def build_index(per_block: int = 3):
    """-> (cluster.idx bytes, cdx-00000.gz bytes): sorted cdx lines, gzip member per block, one cluster line per block."""
    keys = sorted([f"com,aaa{i:03d})/" for i in range(60)] + HOSTS + [f"com,zzz{i:03d})/" for i in range(60)])
    lines = [f'{k} 20261101000000 {{"url": "https://x/", "status": "200"}}' for k in keys]
    shard, cluster, off = b"", [], 0
    for i in range(0, len(lines), per_block):
        block = gzip.compress(("\n".join(lines[i:i + per_block]) + "\n").encode())
        cluster.append(f"{lines[i].split(' {')[0]}\tcdx-00000.gz\t{off}\t{len(block)}\t{i // per_block + 1}")
        shard += block
        off += len(block)
    return ("\n".join(cluster) + "\n").encode(), shard


class Resp:
    def __init__(self, status, body, headers):
        self.status_code, self._body, self.headers = status, body, headers

    def iter_bytes(self):
        for i in range(0, len(self._body), 1000):
            yield self._body[i:i + 1000]


class Client:
    def __init__(self, files: dict, busy: tuple = (), ignore_range: bool = False, robots: dict | None = None):
        self.files, self.busy, self.ignore_range, self.robots = files, busy, ignore_range, robots or {}
        self.calls = []

    @contextmanager
    def stream(self, method, url, headers=None, timeout=None):
        rng = (headers or {}).get("Range")
        self.calls.append((url, rng))
        if any(url.startswith(b) for b in self.busy):
            yield Resp(503, b"slow down", {})
            return
        body = self.files.get(url)
        if body is None:
            yield Resp(403, b"<Error>AccessDenied</Error>", {})          # S3: a missing key looks like this
            return
        if self.ignore_range or not rng:
            yield Resp(200, body, {})
            return
        a, b = (int(x) for x in rng.split("=")[1].split("-"))
        yield Resp(206, body[a:b + 1], {"content-range": f"bytes {a}-{min(b, len(body) - 1)}/{len(body)}"})

    def get(self, url, timeout=None):                                   # robots.txt only
        base = "/".join(url.split("/")[:3])
        txt = self.robots.get(base)
        return type("R", (), {"status_code": 404 if txt is None else 200, "text": txt or ""})()


class Fetcher:
    def __init__(self, client, pages=None, disallow: tuple = ()):
        self.client, self.pages, self.disallow, self.gets = client, pages or {}, disallow, []

    def allowed(self, url):
        return not any(url.startswith(d) for d in self.disallow)

    def get(self, url, use_cache=True):
        self.gets.append(url)
        if not self.allowed(url):
            return Page(url, url, 0, "", error="robots.txt disallows")
        body = self.pages.get(url)
        return Page(url, url, 200, body) if body is not None else Page(url, url, 404, "")


@pytest.fixture
def files(monkeypatch):
    monkeypatch.setattr(C, "CHUNK", 256)                  # tiny reads: the binary search really runs
    cluster, shard = build_index()
    return {C.cluster_url(CRAWL): cluster, C.shard_url(CRAWL, "cdx-00000.gz"): shard,
            C.cluster_url(OLDER): cluster, C.shard_url(OLDER, "cdx-00000.gz"): shard}


def reader(client, **kw):
    return C.Reader(Fetcher(client, **kw), sleep=lambda s: None)


def test_binary_search_reads_only_the_slices_for_the_portal_hosts(files):
    client = Client(files)
    r = reader(client)
    fix = C.lookup(r, CRAWL, "fixflo")
    assert C.agent_hosts(fix["hosts"], "fixflo") == ["acmeestates.fixflo.com", "kingsway.fixflo.com",
                                                      "riverside-lets.fixflo.com"]
    assert set(fix["hosts"]) >= {"help.fixflo.com", "www.fixflo.com"} and "fixflo.com" not in fix["hosts"]
    assert fix["hosts"]["acmeestates.fixflo.com"] == 2 and not fix["error"] and fix["blocks_read"] <= 4
    dw = C.lookup(r, CRAWL, "dwellant")
    assert C.agent_hosts(dw["hosts"], "dwellant") == ["boydens-secure.dwellant.com", "newagent-secure.dwellant.com"]
    assert all(rng for _u, rng in client.calls)                        # every read is a byte range
    size = len(files[C.cluster_url(CRAWL)])
    read = sum(int(rng.split("-")[1]) - int(rng.split("=")[1].split("-")[0]) + 1 for u, rng in client.calls
               if u.endswith("cluster.idx"))
    assert read < size * 1.5 and r.requests < 40                       # a few small reads, not the whole file


def test_reader_stops_on_robots_busy_and_a_server_that_ignores_ranges(files):
    r = reader(Client(files), disallow=("https://data.commoncrawl.org/",))
    assert C.lookup(r, CRAWL, "fixflo")["error"] == "robots.txt disallows" and r.requests == 0
    r = reader(Client(files, busy=("https://data.commoncrawl.org/",)))
    assert C.lookup(r, CRAWL, "fixflo")["error"].startswith("busy") and r.requests == 1
    c = Client(files, ignore_range=True)
    r = reader(c)
    assert C.lookup(r, CRAWL, "fixflo")["error"].startswith("the server ignored the byte range") and r.requests == 1


def test_newest_crawl_from_a_list_page_or_by_probing(files):
    page = {C.CRAWL_LIST_URLS[0]: f"<a>CC-MAIN-2026-51/</a> <a>{CRAWL}/</a> <a>{OLDER}/</a>"}
    r = reader(Client(files), pages=page)
    assert C.newest_crawl(r, r.f, date(2026, 12, 16)) == (CRAWL, f"listed on {C.CRAWL_LIST_URLS[0]}")
    r = reader(Client(files))                                          # no list page: recent weeks probed
    cid, how = C.newest_crawl(r, r.f, date(2026, 12, 16))
    assert cid == CRAWL and how.startswith("found by probing") and r.requests == 51 - 47 + 1


def test_live_step_off_by_default_then_reads_each_crawl_once(ctx, files, monkeypatch):
    client = Client(files)
    ctx.fetcher = Fetcher(client, pages={C.CRAWL_LIST_URLS[0]: f"{CRAWL}"})
    assert C.step(ctx) == {"off": True} and client.calls == []           # tunables finder.cc_files.enabled: false
    monkeypatch.setattr(C, "_cfg", lambda c: {"enabled": True})
    monkeypatch.setattr(C, "PACE_S", 0)
    out = C.step(ctx)
    assert out["crawl"] == CRAWL and out["new"] == 5 and out["fixflo"]["hosts"] == 3
    rows = {(r["portal"], r["sub"]): r["found_by"] for r in ctx.db.all("SELECT * FROM portal_subs")}
    assert rows == {("fixflo", "acmeestates"): "ccfiles", ("fixflo", "kingsway"): "ccfiles",
                    ("fixflo", "riverside-lets"): "ccfiles", ("dwellant", "boydens-secure"): "ccfiles",
                    ("dwellant", "newagent-secure"): "ccfiles"}
    client.calls.clear()
    assert C.step(ctx)["new"] == 0 and client.calls == []                # crawl read: nothing until a new one


def test_dwellant_portal_resolves_like_a_fixflo_one(ctx, monkeypatch):
    landing = ('<html><head><title>Log On - Newagent Estates</title></head><body><img class="logo" alt="Newagent '
               'Estates" src="/logo.png"><a href="https://www.newagent.test/">Back to our website</a></body></html>')
    ctx.fetcher = Fetcher(Client({}), pages={"https://newagent-secure.dwellant.com/": landing,
                                             "https://www.newagent.test/": "<p>Newagent Estates, 1 High St, London "
                                                                            "SE1 1AA</p>"})
    monkeypatch.setattr(P, "_lookup_company", lambda c, s, name: {})
    P.ensure_table(ctx.db)
    assert P.remember(ctx.db, "newagent-secure", "ccfiles", portal="dwellant")
    row = ctx.db.one("SELECT * FROM portal_subs WHERE sub='newagent-secure'")
    res = P.resolve(ctx, Store(ctx), row)
    assert res["status"] == "added" and res["name"] == "Newagent Estates"
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (res["firm_id"],))
    assert f["source"] == "portal:dwellant" and "Dwellant" in f["firm_type"]
    assert tags_of(ctx.db, res["firm_id"]) == {"dwellant": "ccfiles"}
    assert ctx.fetcher.gets[0] == "https://newagent-secure.dwellant.com/"   # the public landing page, one GET


TERMS = ("<html><body><h1>Terms of Use</h1><p>You may use the Crawled Content for any lawful purpose. "
         "You agree not to burden our servers with excessive requests. Contact us with questions.</p></body></html>")


def test_report_prints_terms_robots_counts_and_area_sample(ctx, files):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES "
                        "('Acme','acme.test','https://acme.test/','tpo','verified')")
    tag(ctx.db, fid, "fixflo", "https://acmeestates.fixflo.com/", "cache")
    pages = {C.TERMS_URL: TERMS, C.CRAWL_LIST_URLS[0]: CRAWL,
             "https://kingsway.fixflo.com/": '<title>Kingsway Residential tenant repair reporting - Fixflo</title>'
                                            '<a href="https://kingswayres.test/"><img alt="logo"></a>',
             "https://kingswayres.test/": "<p>Kingsway Residential Ltd, London NW1 2AB</p>",
             "https://riverside-lets.fixflo.com/": "<title>Riverside Lets - Fixflo</title>"}
    client = Client(files, robots={"https://data.commoncrawl.org": "User-agent: *\nAllow: /\n"})
    text = C.report(RODB(ctx.db.path), ["fixflo"], sample=5, fetcher=Fetcher(client, pages=pages),
                    today=date(2026, 12, 16), sleep=lambda s: None)
    assert "You may use the Crawled Content for any lawful purpose." in text
    assert "> You agree not to burden our servers with excessive requests." in text
    assert "https://index.commoncrawl.org: no robots.txt (HTTP 404)" in text
    assert "https://data.commoncrawl.org: ALLOWED cc-index/collections/" in text
    assert f"Crawl: {CRAWL} (listed on" in text
    assert "3 agents' portals; already known 1 of our 1; NEW 2" in text
    assert "kingsway.fixflo.com: Kingsway Residential - kingswayres.test NW1 2AB IN AREA" in text
    assert "riverside-lets.fixflo.com: Riverside Lets - no website link on the portal page" in text
    assert "estimate: at least ~1 of the 2 new Fixflo agents in our area (sample share 50%; 100% of those" in text


def test_report_stops_when_the_data_host_refuses(ctx, files):
    client = Client(files, robots={"https://data.commoncrawl.org": "User-agent: *\nDisallow: /\n"})
    text = C.report(RODB(ctx.db.path), ["fixflo"], fetcher=Fetcher(client, pages={C.TERMS_URL: TERMS}),
                    sleep=lambda s: None)
    assert "STOP: data.commoncrawl.org's robots.txt refuses" in text
    assert not any("cluster.idx" in u for u, _r in client.calls)


def test_allowlist_has_the_report():
    upd = Path(__file__).resolve().parents[1] / "deploy" / "updater"
    sys.path.insert(0, str(upd))
    core = sys.modules.get("core")
    if core is None or not hasattr(core, "parse_request"):
        spec = importlib.util.spec_from_file_location("core", upd / "core.py")
        core = importlib.util.module_from_spec(spec)
        sys.modules["core"] = core
        spec.loader.exec_module(core)
    line = f"leadbot finder.cc_files --report --portal all --sample 20 --crawl {CRAWL}\n"
    assert core.parse_request(line)[0].args == ["finder.cc_files", "--report", "--portal", "all", "--sample", "20",
                                                "--crawl", CRAWL]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot finder.cc_files --crawl ../../etc\n")


@pytest.mark.parametrize("chunk,per_block", [(64, 1), (100, 2), (256, 7), (4096, 3), (128, 50)])
def test_slices_found_whatever_the_read_size_and_block_size(monkeypatch, chunk, per_block):
    monkeypatch.setattr(C, "CHUNK", chunk)
    cluster, shard = build_index(per_block)
    files = {C.cluster_url(CRAWL): cluster, C.shard_url(CRAWL, "cdx-00000.gz"): shard}
    r = reader(Client(files), )
    r.left = 500
    assert C.agent_hosts(C.lookup(r, CRAWL, "fixflo")["hosts"], "fixflo") == [
        "acmeestates.fixflo.com", "kingsway.fixflo.com", "riverside-lets.fixflo.com"]
    assert C.agent_hosts(C.lookup(r, CRAWL, "dwellant")["hosts"], "dwellant") == [
        "boydens-secure.dwellant.com", "newagent-secure.dwellant.com"]
    assert C.host_from_key("com,fixflo,acme:443)/x") == "acme.fixflo.com"
