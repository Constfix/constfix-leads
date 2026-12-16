"""Agents' Fixflo / Dwellant portals from Common Crawl's PUBLISHED index files (ENH2, 16 Dec; coordinator-approved with
conditions; Ray: "Fixflo users are strong leads and go to email").

Why: Common Crawl's index SERVER (index.commoncrawl.org) refuses our user agent in its robots.txt (live 16 Dec: every
portal_users run backs off 'robots.txt disallows'). The same index is published as plain files on
data.commoncrawl.org. A portal name there (acme.fixflo.com, acme-secure.dwellant.com) is an agent that uses the portal.

Conditions (coordinator 16 Dec):
  - data.commoncrawl.org's robots.txt must allow our user agent: checked before EVERY request (Reader.get; a refusal
    stops the step at once), and printed by the read-only report;
  - Common Crawl's terms of use must allow automated reading: the report prints the terms' relevant passages for a
    person to read; the live step stays OFF (tunables finder.cc_files.enabled: false) until the lead switches it on.

How (only the small slices that hold *.fixflo.com / *.dwellant.com, never a whole file):
  1. newest crawl id (CC-MAIN-YYYY-WW): a crawl list page (data host index, commoncrawl.org 'latest crawl'), else a
     short probe of recent week numbers; a crawl counts only once its cluster.idx answers;
  2. cc-index/collections/<crawl>/indexes/cluster.idx (sorted by SURT key, one line per 3,000-line index block):
     binary search with byte-range reads of CHUNK bytes (~12 reads) for the lines covering 'com,fixflo,' /
     'com,dwellant,';
  3. only those index blocks (each its own gzip member in cdx-NNNNN.gz) are read by byte range; their keys with the
     prefix give the host names; Fixflo's / Dwellant's own hosts are dropped (portal_hosts.agent_sub);
  4. live step: each agent host -> portal_subs (found_by 'ccfiles') -> portal_users.resolve as for every portal: ONE GET
     of the PUBLIC landing page (agent's name / branding and own-website link; no log-in, no form, nothing sent, the
     portal is never used for a message) -> the agent's own website (link, else the free finder) -> London + ~1 hour
     postcode -> Store.add + tag -> the checker's usual rules (PECR, do-not-contact, area ...) -> email lane rules.
Polite: honest user agent, robots.txt, >= PACE_S between requests, at most MAX_REQUESTS a run, a byte cap on every
read (a server that ignores the Range header is never read whole), 429 / 503 stops for BACKOFF_H hours; each crawl is
read once per portal (kv ccf_done:<crawl>:<portal>), new crawls looked for once a week -> about one run a month.

Read-only report (diagnostics allowlist): python -m leadbot.finder.cc_files --report [--portal fixflo|dwellant|all]
    [--sample N] [--crawl CC-MAIN-YYYY-WW]
  terms passages, robots.txt answers, the crawl, distinct agent portal hosts per portal, how many we already know,
  and for a sample of the new ones: landing-page name -> own website -> postcode -> in our area? (no Companies House,
  no paid search, throw-away cache, database read-only, nothing stored).
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ..portal_hosts import agent_sub, host_of

DATA = "https://data.commoncrawl.org/"
TERMS_URL = "https://commoncrawl.org/terms-of-use"
CRAWL_LIST_URLS = ("https://data.commoncrawl.org/crawl-data/index.html", "https://commoncrawl.org/latest-crawl")
CRAWL_RE = re.compile(r"CC-MAIN-(20\d\d)-(\d\d)")
PREFIX = {"fixflo": "com,fixflo,", "dwellant": "com,dwellant,"}
DOMAIN = {"fixflo": "fixflo.com", "dwellant": "dwellant.com"}
CHUNK = 32_768
PACE_S = 1.5
MAX_REQUESTS = 80                 # live step, per run (one portal lookup is ~15-40 requests)
REPORT_REQUESTS = 120
MAX_BLOCKS = 30                   # index blocks per portal per crawl (each ~0.2-0.7 MB compressed)
BLOCK_MAX_BYTES = 4_000_000
PROBE_WEEKS = 20
BACKOFF_H = 12
TERMS_WORDS = re.compile(r"(?i)robot|spider|scrap|automat|bulk|download|commercial|crawled content|rate.?limit|"
                         r"excessive|burden|prohibit|not permitted|you may (?:not )?use|restrict|license|lawful")


def cluster_url(crawl: str) -> str:
    return f"{DATA}cc-index/collections/{crawl}/indexes/cluster.idx"


def shard_url(crawl: str, name: str) -> str:
    return f"{DATA}cc-index/collections/{crawl}/indexes/{name}"


# ---------------------------------------------------------------- polite byte-range reads
class Reader:
    """Byte-range reads from data.commoncrawl.org through the bot's own client: robots.txt before every request,
    honest user agent, at least `pace_s` between requests, a request cap, a byte cap per read."""

    def __init__(self, fetcher, max_requests: int = MAX_REQUESTS, pace_s: float | None = None, sleep=time.sleep,
                 clock=time.monotonic):
        self.f, self.left, self.sleep, self.clock = fetcher, int(max_requests), sleep, clock
        self.pace = PACE_S if pace_s is None else pace_s
        self.last: float | None = None
        self.requests = 0
        self.stopped: str | None = None          # robots / busy / cap / network: nothing more this run
        self.statuses: Counter = Counter()

    def get(self, url: str, start: int, end: int) -> tuple[int, bytes, str]:
        """(status, body, Content-Range) for bytes start..end (inclusive). Status 0 = not asked / stopped."""
        import httpx
        if self.stopped:
            return 0, b"", ""
        if self.left <= 0:
            self.stopped = "request cap reached"
            return 0, b"", ""
        if not self.f.allowed(url):
            self.stopped = "robots.txt disallows"
            return 0, b"", ""
        if self.last is not None and self.clock() - self.last < self.pace:
            self.sleep(self.pace - (self.clock() - self.last))
        self.left -= 1
        self.requests += 1
        want = end - start + 1
        try:
            with self.f.client.stream("GET", url, headers={"Range": f"bytes={start}-{end}"},
                                      timeout=httpx.Timeout(60.0)) as r:
                self.last = self.clock()
                self.statuses[r.status_code] += 1
                if r.status_code in (429, 503):
                    self.stopped = f"busy (HTTP {r.status_code})"
                    return r.status_code, b"", ""
                if r.status_code == 200:
                    self.stopped = "the server ignored the byte range (a whole file is never read)"
                    return r.status_code, b"", ""
                chunks, size = [], 0
                for c in r.iter_bytes():
                    size += len(c)
                    if size > want + 1024:
                        break
                    chunks.append(c)
                return r.status_code, b"".join(chunks)[:want], r.headers.get("content-range", "")
        except httpx.HTTPError as e:
            self.last = self.clock()
            self.stopped = f"network: {type(e).__name__}"
            return 0, b"", ""

    def size(self, url: str) -> int | None:
        """Total size of a file (from Content-Range), None when it isn't there (403 / 404) or not asked."""
        status, _body, cr = self.get(url, 0, 0)
        m = re.search(r"/(\d+)\s*$", cr or "")
        return int(m.group(1)) if status == 206 and m else None


# ---------------------------------------------------------------- crawl id
def crawl_ids(text: str | None) -> list[str]:
    """CC-MAIN-YYYY-WW ids in a page, newest first."""
    ids = {f"CC-MAIN-{y}-{w}" for y, w in CRAWL_RE.findall(text or "")}
    return sorted(ids, reverse=True)


def newest_crawl(reader: Reader, fetcher, today: date) -> tuple[str | None, str]:
    """-> (crawl id whose cluster.idx answers, how it was found)."""
    tried = []
    for url in CRAWL_LIST_URLS:
        page = fetcher.get(url, use_cache=False)
        if not page.ok:
            tried.append(f"{url.split('/')[2]}: {page.error or page.block_why or page.status}")
            continue
        for cid in crawl_ids(page.text)[:3]:
            if reader.size(cluster_url(cid)):
                return cid, f"listed on {url}"
            if reader.stopped:
                return None, reader.stopped
        tried.append(f"{url.split('/')[2]}: no published index among its crawl ids")
    year, week = today.isocalendar()[0], today.isocalendar()[1]
    for _ in range(PROBE_WEEKS):                 # recent week numbers, newest first (crawls come every 4-8 weeks)
        cid = f"CC-MAIN-{year}-{week:02d}"
        if reader.size(cluster_url(cid)):
            return cid, "found by probing recent weeks (" + "; ".join(tried) + ")"
        if reader.stopped:
            return None, reader.stopped
        week -= 1
        if week < 1:
            year, week = year - 1, 52
    return None, "no crawl found (" + "; ".join(tried + [f"{PROBE_WEEKS} weeks probed"]) + ")"


# ---------------------------------------------------------------- the index slice for one host prefix
def _key(line: str) -> str:
    return line.split("\t", 1)[0].split(" ", 1)[0]


def _end_of(prefix: str) -> str:
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)            # 'com,fixflo,' -> 'com,fixflo-'


def find_blocks(reader: Reader, crawl: str, prefix: str) -> tuple[list[tuple[str, int, int]], str | None]:
    """cluster.idx lines whose index block can hold keys starting with `prefix` -> [(cdx file, offset, length)]."""
    url = cluster_url(crawl)
    size = reader.size(url)
    if not size:
        return [], reader.stopped or "cluster.idx not found"
    end_key = _end_of(prefix)

    def lines_at(pos: int) -> list[str]:
        status, body, _ = reader.get(url, pos, min(size, pos + CHUNK) - 1)
        if status != 206:
            return []
        parts = body.decode("utf-8", "replace").split("\n")
        if pos > 0:
            parts = parts[1:]                                # a cut line at the front
        if pos + CHUNK < size:
            parts = parts[:-1]                               # and at the back
        return [p for p in parts if p.strip()]

    lo, hi = 0, size
    while hi - lo > CHUNK and not reader.stopped:
        mid = (lo + hi) // 2
        got = lines_at(mid)
        if not got or _key(got[0]) >= prefix:
            hi = mid
        else:
            lo = mid
    if reader.stopped:
        return [], reader.stopped
    before, hits, pos, carry, first = None, [], lo, "", True
    while pos < size and not reader.stopped:
        status, body, _ = reader.get(url, pos, min(size, pos + CHUNK) - 1)
        if status != 206:
            break
        text = carry + body.decode("utf-8", "replace")
        if first and lo > 0:
            text = text.split("\n", 1)[1] if "\n" in text else ""
        first = False
        pos += CHUNK
        parts = text.split("\n")
        carry = parts.pop() if pos < size else ""
        done = False
        for line in (p for p in parts if p.strip()):
            k = _key(line)
            if k < prefix:
                before = line
            elif k < end_key:
                hits.append(line)
            else:
                done = True
                break
        if done:
            break
    out = []
    for line in ([before] if before else []) + hits:
        f = line.split("\t")
        try:
            out.append((f[1], int(f[2]), int(f[3])))
        except (IndexError, ValueError):
            continue
    return out, (reader.stopped if reader.stopped else None)


def host_from_key(key: str) -> str | None:
    """SURT 'com,fixflo,acme)/auth/x' -> 'acme.fixflo.com'."""
    head = key.split(")", 1)[0].split(":", 1)[0]
    parts = [p for p in head.split(",") if p]
    return ".".join(reversed(parts)).lower() if len(parts) >= 2 else None


def block_hosts(text: str, prefix: str) -> Counter:
    """Captures per host in one index block (lines 'surt timestamp {json}')."""
    out: Counter = Counter()
    for line in (text or "").splitlines():
        if not line.startswith(prefix):
            continue
        h = host_from_key(line.split(" ", 1)[0])
        if not h:
            try:
                h = host_of(json.loads(line.split(" ", 2)[2]).get("url"))
            except (IndexError, ValueError, AttributeError):
                continue
        if h:
            out[h] += 1
    return out


def lookup(reader: Reader, crawl: str, portal: str) -> dict:
    """{'blocks', 'blocks_read', 'captures', 'hosts': Counter, 'capped', 'error'} for one portal in one crawl."""
    prefix = PREFIX[portal]
    blocks, err = find_blocks(reader, crawl, prefix)
    out = {"blocks": len(blocks), "blocks_read": 0, "captures": 0, "hosts": Counter(),
           "capped": len(blocks) > MAX_BLOCKS, "error": err}
    for name, off, length in blocks[:MAX_BLOCKS]:
        if length <= 0 or length > BLOCK_MAX_BYTES:
            continue
        status, body, _ = reader.get(shard_url(crawl, name), off, off + length - 1)
        if status != 206:
            out["error"] = reader.stopped or f"index block HTTP {status}"
            break
        try:
            text = gzip.decompress(body).decode("utf-8", "replace")
        except (OSError, EOFError):
            continue
        out["blocks_read"] += 1
        got = block_hosts(text, prefix)
        out["hosts"].update(got)
        out["captures"] += sum(got.values())
    return out


def agent_hosts(hosts, portal: str) -> list[str]:
    return sorted(h for h in hosts if h.endswith("." + DOMAIN[portal]) and agent_sub(h, portal))


# ---------------------------------------------------------------- live step (OFF until the lead switches it on)
def _cfg(ctx) -> dict:
    try:
        return ctx.tunables.get("finder", "cc_files", default={}) or {}
    except Exception:                                            # noqa: BLE001
        return {}


def step(ctx) -> dict:
    """Part of job portal_users: the newest crawl's agent portal hosts -> portal_subs (found_by 'ccfiles')."""
    from .portal_users import ensure_table, remember
    cfg = _cfg(ctx)
    if not cfg.get("enabled", False):
        return {"off": True}
    db = ctx.db
    now = ctx.now()
    if (db.kv_get("ccf_backoff_until") or "") > now.isoformat():
        return {"backing_off": db.kv_get("ccf_backoff_until")}
    ensure_table(db)
    reader = Reader(ctx.fetcher, max_requests=int(cfg.get("max_requests", MAX_REQUESTS)))
    out = {"crawl": None, "requests": 0, "hosts": 0, "new": 0}
    raw = db.kv_get("ccf_crawl")
    known = json.loads(raw) if raw else {}
    if known.get("day", "") >= (now.date() - timedelta(days=7)).isoformat() and known.get("crawl"):
        crawl = known["crawl"]
    else:
        crawl, how = newest_crawl(reader, ctx.fetcher, now.date())
        if crawl:
            db.kv_set("ccf_crawl", json.dumps({"day": now.date().isoformat(), "crawl": crawl, "how": how[:200]}))
        else:
            out["why"] = how
    out["crawl"] = crawl
    for portal in (PREFIX if crawl else ()):
        if db.kv_get(f"ccf_done:{crawl}:{portal}"):
            continue
        res = lookup(reader, crawl, portal)
        if res["error"] and not res["blocks_read"]:
            out[portal] = {"error": res["error"]}
            break
        hosts = agent_hosts(res["hosts"], portal)
        new = sum(remember(db, agent_sub(h, portal), "ccfiles", portal=portal) for h in hosts)
        out["hosts"] += len(hosts)
        out["new"] += new
        out[portal] = {"hosts": len(hosts), "new": new, "blocks_read": res["blocks_read"], "capped": res["capped"]}
        if not res["error"]:
            db.kv_set(f"ccf_done:{crawl}:{portal}", now.date().isoformat())
    out["requests"] = reader.requests
    if reader.stopped and reader.stopped.startswith(("busy", "network", "robots")):
        until = (now + timedelta(hours=BACKOFF_H)).replace(microsecond=0).isoformat()
        db.kv_set("ccf_backoff_until", until)
        db.log_event("source_backoff", source="portal_users:ccfiles", data={"why": reader.stopped, "until": until})
    return out


# ---------------------------------------------------------------- read-only report
def terms_lines(fetcher) -> list[str]:
    from bs4 import BeautifulSoup
    page = fetcher.get(TERMS_URL)
    out = [f"Common Crawl terms of use ({TERMS_URL}): "
           + ("read" if page.ok else f"NOT READ ({page.error or page.block_why or page.status})")]
    if page.ok:
        soup = BeautifulSoup(page.text, "lxml")
        for t in soup(["script", "style", "noscript", "nav", "footer", "header"]):
            t.decompose()
        text = " ".join(soup.get_text(" ").split())
        sents = [s.strip() for s in re.split(r"(?<=[.;:])\s+(?=[A-Z(])", text) if TERMS_WORDS.search(s)]
        none = "  (no passage on automated use / downloads / commercial use found)"
        out += [f"  > {s[:300]}" for s in list(dict.fromkeys(sents))[:12]] or [none]
        out.append("  -> a person reads these passages and decides; the live step stays off until then")
    return out


def robots_lines(fetcher) -> tuple[bool, list[str]]:
    """(data host allows the index files to our user agent, lines)."""
    import urllib.robotparser

    from ..http import USER_AGENT
    out, ok = ["robots.txt (our user agent)"], True
    for base, paths in (("https://data.commoncrawl.org", [cluster_url("CC-MAIN-2026-01"),
                                                          shard_url("CC-MAIN-2026-01", "cdx-00000.gz")]),
                        ("https://commoncrawl.org", [TERMS_URL, CRAWL_LIST_URLS[1]]),
                        ("https://index.commoncrawl.org", ["https://index.commoncrawl.org/collinfo.json"])):
        try:
            r = fetcher.client.get(base + "/robots.txt", timeout=30)
            status, body = r.status_code, r.text
        except Exception as e:                                   # noqa: BLE001
            status, body = 0, ""
            out.append(f"  {base}: robots.txt not readable ({type(e).__name__}) -> treated as allowed")
        if status == 200:
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(body.splitlines())
            verdicts = {p: rp.can_fetch(USER_AGENT, p) for p in paths}
            rules = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")][:6]
            out.append(f"  {base}: " + ", ".join(f"{'ALLOWED' if v else 'DISALLOWED'} {p.split('/', 3)[3]}"
                                                 for p, v in verdicts.items()) + f"  [{' | '.join(rules)[:200]}]")
            if base.startswith("https://data.") and not all(verdicts.values()):
                ok = False
        elif status:
            out.append(f"  {base}: no robots.txt (HTTP {status}) -> allowed")
    return ok, out


def sample_area(fetcher, db, hosts: list[str]) -> tuple[Counter, list[str]]:
    """New portal hosts -> landing page name / website -> postcode -> area (read-only, no guessing, no paid search)."""
    from ..db import norm_domain
    from .directories import first_postcode, in_our_areas, page_text
    from .portal_users import landing
    from .store import homepage
    c: Counter = Counter()
    rows = []
    for h in hosts:
        page = fetcher.get(f"https://{h}/")
        if not page.ok:
            c["portal page not loading"] += 1
            rows.append(f"    {h}: portal page not loading ({page.error or page.block_why or page.status})")
            continue
        info = landing(page.text, page.final_url or f"https://{h}/")
        name = info["name"]
        if not info["website"]:
            c["no website link (finder would look it up)"] += 1
            rows.append(f"    {h}: {name or '(no name)'} - no website link on the portal page")
            continue
        site = homepage(info["website"])
        dom = norm_domain(site)
        if dom and db.one("SELECT 1 FROM firms WHERE domain=?", (dom,)):
            c["already a firm of ours"] += 1
            rows.append(f"    {h}: {name or '(no name)'} - {dom}: already a firm of ours")
            continue
        home = fetcher.get(site)
        pc = first_postcode(page_text(home.text)) if home.ok else None
        area = in_our_areas(pc)
        c["in our area" if area else "outside our area" if area is False else "no postcode on the home page"] += 1
        rows.append(f"    {h}: {name or '(no name)'} - {dom} {pc or '-'} "
                    f"{'IN AREA' if area else 'outside' if area is False else 'area unknown'}")
    return c, rows


def report(db, portals: list[str], sample: int = 15, crawl: str | None = None, fetcher=None,
           today: date | None = None, sleep=time.sleep) -> str:
    from .portal_ct import known_hosts
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="cc_files_")))
    lines = ["Common Crawl published index files: agents' Fixflo / Dwellant portals (read-only, nothing stored)"]
    lines += terms_lines(fetcher)
    ok, rl = robots_lines(fetcher)
    lines += rl
    if not ok:
        lines.append("STOP: data.commoncrawl.org's robots.txt refuses our user agent - the index files are not read.")
        return "\n".join(lines)
    reader = Reader(fetcher, max_requests=REPORT_REQUESTS, sleep=sleep)
    if crawl:
        how = "given"
        if not reader.size(cluster_url(crawl)):
            lines.append(f"Crawl {crawl}: cluster.idx not found ({reader.stopped or dict(reader.statuses)})")
            return "\n".join(lines)
    else:
        crawl, how = newest_crawl(reader, fetcher, today or datetime.now(timezone.utc).date())
    lines.append(f"Crawl: {crawl or 'none'} ({how})")
    if not crawl:
        lines.append(f"  answers: {dict(reader.statuses)}")
        return "\n".join(lines)
    left = max(0, sample)
    for p in portals:
        res = lookup(reader, crawl, p)
        hosts = agent_hosts(res["hosts"], p)
        known = known_hosts(db, p)
        new = [h for h in hosts if h not in known]
        own = sorted(h for h in res["hosts"] if h not in hosts)
        lines.append(f"{p.capitalize()}: {res['blocks']} index blocks ({res['blocks_read']} read"
                     + (f", capped at {MAX_BLOCKS}" if res["capped"] else "") + f"), {res['captures']} captures, "
                     f"{len(res['hosts'])} hosts -> {len(hosts)} agents' portals; already known {len(hosts) - len(new)}"
                     f" of our {len(known)}; NEW {len(new)}" + (f"; stopped: {res['error']}" if res["error"] else ""))
        lines.append(f"  own / service hosts: {len(own)}" + (f" ({', '.join(own[:12])})" if own else ""))
        lines.append("  new examples: " + (", ".join(new[:25]) or "none"))
        if new and left:
            step_n = max(1, len(new) // min(left, len(new)))       # spread over the list, not just 'a...'
            picks = new[::step_n][:left]
            left -= len(picks)
            c, rows = sample_area(fetcher, db, picks)
            share = c["in our area"] / max(1, sum(c.values()))
            lines.append(f"  sample of {len(picks)} new: " + " · ".join(f"{k} {v}" for k, v in c.most_common()))
            lines += rows
            told = c["in our area"] + c["outside our area"]
            lines.append(f"  estimate: at least ~{round(share * len(new))} of the {len(new)} new {p.capitalize()} agents "
                         f"in our area (sample share {share:.0%}"
                         + (f"; {c['in our area'] / told:.0%} of those whose area could be told" if told else "")
                         + "; the finder also looks up the ones with no website link)")
    lines.append(f"Requests to data.commoncrawl.org: {reader.requests} ({dict(reader.statuses)})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.cc_files",
                                 description="Read-only: agents' portals in Common Crawl's published index files.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--portal", choices=("fixflo", "dwellant", "all"), default="all")
    ap.add_argument("--sample", type=int, default=15, help="new portals looked up for the area estimate (max 40)")
    ap.add_argument("--crawl", help="CC-MAIN-YYYY-WW (default: the newest published)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    if a.crawl and not re.fullmatch(r"CC-MAIN-20\d\d-\d\d", a.crawl):
        ap.error("--crawl must look like CC-MAIN-2025-47")
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(Path(a.db) if a.db else load_settings().db_path)
    print(report(db, list(PREFIX) if a.portal == "all" else [a.portal], sample=min(max(a.sample, 0), 40),
                 crawl=a.crawl))
    return 0


if __name__ == "__main__":
    sys.exit(main())
