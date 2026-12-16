"""More Fixflo users (agent 5, 16 Dec; Ray 01:11 "many more Fixflo users"). Called from portal_users.run (job
'portal_users', find lane). Fixflo serves agents' portals under a wildcard certificate, so crt.sh finds almost none
(docs/IDEAS_CHANNELS.md §4); these sources replace it. None of them touches a Fixflo portal (the one landing-page read
per portal stays in portal_users.resolve), and none sends anything.

1. Common Crawl URL index (main one): index.commoncrawl.org CDX API, `url=*.fixflo.com&output=json&fl=url`, over the
   last CC_CRAWLS crawls. Distinct agents' subdomains (Fixflo's own hosts dropped: portal_hosts.agent_sub) go into
   portal_subs (found_by 'commoncrawl') -> portal page -> agent name -> own website, as before.
   Polite: ONE request at a time (ctx.fetcher: robots.txt, honest user agent, per-host delay, 14-day cache), at most
   CC_REQUESTS_PER_RUN a run, page cursor per crawl, each crawl read once (kv cc_done:<crawl>), and a 503 / 429 / 403
   stops Common Crawl for CC_BACKOFF_HOURS. Terms: Common Crawl's Terms of Use allow commercial use of the data;
   the CDX server is strictly rate-limited and blocks IPs that send too many requests.
2. Pages that link to Fixflo (Common Crawl only): for agents we already know (core firms, not yet tagged), one CDX
   lookup of the agent's own repair / maintenance / report pages in the newest crawl; when the index has a WARC record
   for one, ONE byte-range read of that record from data.commoncrawl.org confirms a link to *.fixflo.com (tag 'warc').
   The Wayback Machine is NOT used: archive.org's Terms of Use grant access to its collections "for scholarship and
   research purposes only", which lead generation is not.
3. Back-scan our own data, zero requests: every page already in the fetcher's cache (any firm, any status) is searched
   for links to a Fixflo / Dwellant portal; the firm on that page's domain is tagged ('cache'). Incremental by file time.
4. Tagged firms rejected ONLY for segment / firm type come back to the checker (requeue_tagged): a firm running a
   Fixflo portal manages repairs, so the checker accepts it as a core firm (checker/check.py). Firms rejected for
   PECR, do-not-contact, area, competitor or anything else stay out.
5. Job ads (off until Ray adds a free key on the settings page): Reed.co.uk Jobs API and Adzuna API, "Fixflo" in
   London ads. The employer uses Fixflo and is hiring; recruitment agencies are skipped. Employer -> own website
   -> area -> Store.add (source 'jobs:reed' / 'jobs:adzuna') + tag ('jobs').
6b. The agent's own repair page (ENH2, 16 Dec; repair_pages_step): for verified / contacted leads not tagged yet, the
   'Report a repair' / 'Maintenance' / 'Tenants' page linked from their own home page (one or two GETs on their own
   site, polite fetcher) - a link to, embed of or redirect to an agent's portal tags the firm ('repairpage').
6. Agencies that already send ConstFix jobs through Fixflo (no-reply@fixflo.com in the sales@ inbox, read by
   ray_sync) are existing clients: their name / reply-to domain go on the suppression list (never cold-pitched) and
   their portal is marked 'client' so it is never resolved into a lead (mark_client_from_fixflo_email).
"""
from __future__ import annotations

import gzip
import json
import re
from datetime import timedelta
from email.utils import parseaddr
from pathlib import Path

from ..db import norm_domain
from ..portal_hosts import agent_sub, portal_of, tag

CC_COLLINFO = "https://index.commoncrawl.org/collinfo.json"
CC_DATA = "https://data.commoncrawl.org/"
CC_CRAWLS = 6
CC_REQUESTS_PER_RUN = 4
CC_BACKOFF_HOURS = 6
CC_WARC_PER_RUN = 6
WARC_MAX_BYTES = 2_000_000
REPAIR_URL = r".*(repair|maintenance|report|fixflo).*"
CACHE_FILES_PER_RUN = 20000
REQUEUE = re.compile(r"^(?:no target segment fit|not a firm type that hires contractors)")
REED_URL = "https://www.reed.co.uk/api/1.0/search"
ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/gb/search/1"
RECRUITER = re.compile(r"(?i)recruit|staffing|personnel|resourcing|\btalent\b|\bselection\b|\bexecutive search\b|"
                       r"\bcareers?\b|\bappointments\b|\bemployment\b|\bjobs?\b|\bhays\b|\breed\b|\bpertemps\b|"
                       r"\bmichael page\b|\bpage group\b|\bhudson shribman\b|\bmacdonald & company\b")
CLIENT_REASON = "existing client: sends ConstFix jobs via Fixflo (sales@ inbox)"
LINK = re.compile(r"""(?i)(?:href|src|action)\s*=\s*["']?(https?://[^"'\s<>]+)""")
PORTAL_URL = re.compile(r"(?i)https?://([a-z0-9][a-z0-9-]*)\.fixflo\.com\b[^\s\"'<>]*")


def _now_iso(ctx) -> str:
    return ctx.now().replace(microsecond=0).isoformat()


def portal_links(html: str | None) -> dict[str, str]:
    """{portal: first link} for links (href / src / action) to a Fixflo or Dwellant host in a page's HTML."""
    out: dict[str, str] = {}
    for m in LINK.finditer(html or ""):
        url = m.group(1)
        name = portal_of(url)
        if name and name not in out:
            out[name] = url[:300]
    return out


# ---------------------------------------------------------------- Common Crawl: politeness
def _backing_off(ctx) -> bool:
    until = ctx.db.kv_get("cc_backoff_until")
    return bool(until) and until > _now_iso(ctx)


def _backoff(ctx, why: str) -> None:
    until = (ctx.now() + timedelta(hours=CC_BACKOFF_HOURS)).replace(microsecond=0).isoformat()
    ctx.db.kv_set("cc_backoff_until", until)
    ctx.db.log_event("source_backoff", source="portal_users:commoncrawl", data={"why": why, "until": until})


def _cc_get(ctx, url: str, budget: dict):
    """One Common Crawl index request (or None: no budget left / backing off / refused). 404 = no captures."""
    if budget["left"] <= 0 or _backing_off(ctx):
        return None
    budget["left"] -= 1
    page = ctx.fetcher.get(url)
    if (page.error or "").startswith("robots"):
        _backoff(ctx, "robots.txt disallows")
        return None
    if page.blocked or page.status in (403, 429, 502, 503, 504):
        _backoff(ctx, f"HTTP {page.status}")
        return None
    return page


def cc_lines(text: str | None) -> list[dict]:
    """CDX NDJSON lines -> dicts (a cut last line is skipped)."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def cc_crawls(ctx, budget: dict) -> list[dict]:
    """The newest CC_CRAWLS crawls [{'id', 'cdx-api'}], newest first (collinfo.json, re-read once a week)."""
    raw = ctx.db.kv_get("cc_collinfo")
    if raw:
        data = json.loads(raw)
        if data.get("day", "") >= (ctx.now().date() - timedelta(days=7)).isoformat():
            return data["crawls"]
    page = _cc_get(ctx, CC_COLLINFO, budget)
    if page is None or not page.ok:
        return json.loads(raw)["crawls"] if raw else []
    try:
        crawls = [c for c in json.loads(page.text) if c.get("id") and c.get("cdx-api")][:CC_CRAWLS]
    except ValueError:
        return []
    ctx.db.kv_set("cc_collinfo", json.dumps({"day": ctx.now().date().isoformat(),
                                             "crawls": [{"id": c["id"], "cdx-api": c["cdx-api"]} for c in crawls]}))
    return [{"id": c["id"], "cdx-api": c["cdx-api"]} for c in crawls]


def cc_subdomains_step(ctx) -> dict:
    """Read the *.fixflo.com captures of each recent crawl once, a few pages a run. -> counts."""
    from .portal_users import ensure_table, remember
    ensure_table(ctx.db)
    out = {"requests": 0, "subs": 0, "new": 0, "crawls_done": 0}
    budget = {"left": CC_REQUESTS_PER_RUN}
    for crawl in cc_crawls(ctx, budget):
        cid, api = crawl["id"], crawl["cdx-api"]
        if ctx.db.kv_get(f"cc_done:{cid}"):
            out["crawls_done"] += 1
            continue
        base = f"{api}?url=*.fixflo.com&output=json&fl=url"
        pages = ctx.db.kv_get(f"cc_pages:{cid}")
        if pages is None:
            page = _cc_get(ctx, base + "&showNumPages=true", budget)
            if page is None:
                break
            if page.status == 404:
                pages = 0
            else:
                try:
                    pages = int(json.loads(page.text).get("pages", 0))
                except (ValueError, AttributeError):
                    pages = 1
            ctx.db.kv_set(f"cc_pages:{cid}", str(pages))
        pages = int(pages)
        cur = int(ctx.db.kv_get(f"cc_cursor:{cid}", "0") or 0)
        while cur < pages:
            page = _cc_get(ctx, f"{base}&page={cur}", budget)
            if page is None:
                break
            if page.ok or page.status == 404:
                subs = {s for s in (agent_sub(str(r.get("url") or "")) for r in cc_lines(page.text)) if s}
                out["subs"] += len(subs)
                out["new"] += sum(remember(ctx.db, s, "commoncrawl") for s in sorted(subs))
            cur += 1
            ctx.db.kv_set(f"cc_cursor:{cid}", str(cur))
        if cur >= pages:
            ctx.db.kv_set(f"cc_done:{cid}", ctx.now().date().isoformat())
            out["crawls_done"] += 1
        if budget["left"] <= 0 or _backing_off(ctx):
            break
    out["requests"] = CC_REQUESTS_PER_RUN - budget["left"]
    return out


# ---------------------------------------------------------------- Common Crawl: confirm a link on an agent's own page
def _warc_get(ctx, rec: dict) -> str | None:
    """ONE byte-range read of a WARC record from data.commoncrawl.org -> the record as text (None on any problem)."""
    try:
        offset, length = int(rec["offset"]), int(rec["length"])
    except (KeyError, TypeError, ValueError):
        return None
    if length <= 0 or length > WARC_MAX_BYTES or not rec.get("filename"):
        return None
    r = ctx.fetcher.client.get(CC_DATA + str(rec["filename"]).lstrip("/"),
                               headers={"Range": f"bytes={offset}-{offset + length - 1}"}, timeout=30)
    if r.status_code in (403, 429, 503):
        _backoff(ctx, f"data HTTP {r.status_code}")
        return None
    if r.status_code not in (200, 206):
        return None
    try:
        return gzip.decompress(r.content).decode("utf-8", "replace")
    except (OSError, EOFError):
        return None


WARC_GET = _warc_get        # tests swap this for a fake


def cc_confirm_sites(ctx) -> dict:
    """Known core firms (not tagged yet): does the newest crawl hold one of their repair / maintenance / report
    pages, and does it link to a Fixflo portal? At most CC_WARC_PER_RUN firms a run, each once per 90 days."""
    out = {"firms": 0, "records": 0, "tagged": 0}
    if _backing_off(ctx):
        return out
    budget = {"left": CC_WARC_PER_RUN + 1}
    crawls = cc_crawls(ctx, budget)
    if not crawls:
        return out
    api = crawls[0]["cdx-api"]
    since = (ctx.now().date() - timedelta(days=90)).isoformat()
    firms = ctx.db.all(
        "SELECT f.id, f.domain FROM firms f WHERE f.domain IS NOT NULL AND f.status NOT IN ('dnc','excluded') "
        "AND (f.segment='core' OR f.firm_type LIKE '%agent%' OR f.firm_type LIKE '%manag%' OR f.firm_type LIKE '%letting%' "
        "     OR f.reject_reason LIKE 'no target segment fit%' OR f.reject_reason LIKE 'not a firm type%') "
        "AND (f.status IN ('verified','contacted','found') OR f.reject_reason LIKE 'no target segment fit%' "
        "     OR f.reject_reason LIKE 'not a firm type%') "
        "AND NOT EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id) "
        "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='cc_warc:'||f.id AND kv.value >= ?) "
        "ORDER BY f.status='verified' DESC, f.score DESC, f.id LIMIT ?", (since, CC_WARC_PER_RUN))
    for f in firms:
        q = (f"{api}?url={f['domain']}/*&output=json&fl=url,filename,offset,length,status&filter=status:200"
             f"&filter=url:{REPAIR_URL}&limit=3")
        page = _cc_get(ctx, q, budget)
        if page is None:
            break
        ctx.db.kv_set(f"cc_warc:{f['id']}", ctx.now().date().isoformat())
        out["firms"] += 1
        for rec in cc_lines(page.text if page.ok else "")[:2]:
            text = WARC_GET(ctx, rec)
            if text is None:
                continue
            out["records"] += 1
            links = portal_links(text)
            if "fixflo" in links:
                tag(ctx.db, f["id"], "fixflo", links["fixflo"], "warc")
                out["tagged"] += 1
                break
        if _backing_off(ctx):
            break
    return out


# ---------------------------------------------------------------- the agent's own repair page (ENH2, 16 Dec)
# Agents put their Fixflo / Dwellant link on a 'Report a repair' / 'Maintenance' / 'Tenants' page more often than on
# the home, contact and about pages the checker reads (live 16 Dec: the cache back-scan found 66 tagged firms in
# 13,109 cached pages; the Common Crawl look-up of those pages is refused by index.commoncrawl.org's robots.txt).
# So for leads we already have (verified / contacted, not tagged), ONE look at that page on the firm's OWN site:
# the home page (usually in the cache already), its best 'report a repair / maintenance / tenants' link (same site),
# at most RP_PAGES pages; a link to, embed of or redirect to an agent's portal tags the firm ('repairpage'). The
# polite fetcher as everywhere (robots.txt, honest user agent, per-host delay, cache); GET only, no form touched, no
# log-in; the portal itself is never used. Each firm once per RP_DAYS days; at most RP_PER_RUN firms a run.
# Switch: tunables finder.portal_repair_pages {enabled, per_run}.
RP_PER_RUN = 40
RP_DAYS = 90
RP_PAGES = 2
RP_SECONDS = 300
REPAIR_RANKS = (
    re.compile(r"(?i)report(?:ing)?[\s_/-]*(?:an?[\s_-]*)?(?:repair|fault|issue|maintenance|problem|defect)|"
               r"repairs?[\s_-]*(?:request|reporting|report)|maintenance[\s_-]*(?:request|report|reporting)|"
               r"fault[\s_-]*report"),
    re.compile(r"(?i)(?:^|[^a-z])(?:repairs?|maintenance)(?:[^a-z]|$)"),
    re.compile(r"(?i)(?:^|[^a-z])(?:tenants?|residents?|leaseholders?)(?:[\s_-]*(?:area|portal|zone|hub|centre|center|"
               r"info|information|services?|login|page))?(?:[^a-z]|$)|for[\s_-]*tenants"))
NOT_REPAIR = re.compile(r"(?i)\.(?:pdf|docx?|xlsx?|jpe?g|png|gif|zip)$|/(?:wp-content|wp-json|feed|tag|category)/|"
                        r"^mailto:|^tel:|careers?|vacanc|jobs?\b|blog|news")
RAW_PORTAL = re.compile(r"(?i)https?://([a-z0-9][a-z0-9-]*\.(?:fixflo|dwellant)\.com)\b[^\s\"'<>\\]*")


def repair_links(html: str | None, base: str, domains: set[str]) -> list[str]:
    """Same-site links to the firm's own repair / maintenance / tenants pages, best first."""
    from urllib.parse import urljoin, urlparse

    from bs4 import BeautifulSoup

    from ..checker.site import _same_site
    found: dict[str, int] = {}
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        href = a["href"].strip()
        url = urljoin(base, href).split("#")[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or p.path in ("", "/") or not _same_site(url, domains) \
                or NOT_REPAIR.search(href) or NOT_REPAIR.search(p.path):
            continue
        label = f"{p.path} {a.get_text(' ')}"
        rank = next((i for i, rx in enumerate(REPAIR_RANKS) if rx.search(label)), None)
        if rank is not None and (url not in found or rank < found[url]):
            found[url] = rank
    return sorted(found, key=lambda u: (found[u], len(u)))


def portal_mentions(html: str | None) -> dict[str, str]:
    """{portal: link} for an AGENT'S portal (acme.fixflo.com, acme-secure.dwellant.com) linked (href / src / action)
    or written in a script (an embedded widget). Fixflo's / Dwellant's own sites (www, help, blog...) don't count."""
    out: dict[str, str] = {}
    for url in [m.group(1) for m in LINK.finditer(html or "")] + [m.group(0) for m in RAW_PORTAL.finditer(html or "")]:
        name = portal_of(url)
        if name and name not in out and agent_sub(url, name):
            out[name] = url[:300]
    return out


def _rp_cfg(ctx) -> dict:
    try:
        return ctx.tunables.get("finder", "portal_repair_pages", default={}) or {}
    except Exception:                                            # noqa: BLE001
        return {}


def repair_pages_step(ctx, now_s=None) -> dict:
    """Known leads (verified / contacted, not tagged): does their own repair page link to Fixflo / Dwellant?"""
    import time as _time

    from ..checker.site import _same_site
    cfg = _rp_cfg(ctx)
    out = {"firms": 0, "pages": 0, "tagged": 0}
    if not cfg.get("enabled", True):          # ('enabled', not 'on': YAML reads a bare on as True)
        return {**out, "off": True}
    clock = now_s or _time.monotonic
    t0 = clock()
    since = (ctx.now().date() - timedelta(days=RP_DAYS)).isoformat()
    firms = ctx.db.all(
        "SELECT f.id, f.domain, f.website FROM firms f WHERE f.domain IS NOT NULL AND f.domain != '' "
        "AND f.status IN ('verified','contacted') "
        "AND NOT EXISTS (SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id) "
        "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='portal_rp:'||f.id AND kv.value >= ?) "
        "ORDER BY COALESCE(f.segment,'')='core' DESC, f.status='verified' DESC, COALESCE(f.score,0) DESC, f.id LIMIT ?",
        (since, int(cfg.get("per_run", RP_PER_RUN))))
    for f in firms:
        if ctx.paused or clock() - t0 > RP_SECONDS:
            break
        ctx.db.kv_set(f"portal_rp:{f['id']}", ctx.now().date().isoformat())
        out["firms"] += 1
        start = f["website"] if str(f["website"] or "").startswith("http") else f"https://{f['domain']}/"
        home = ctx.fetcher.get(start)
        if not home.ok:
            continue
        found = portal_mentions(home.text)
        doms = {f["domain"], norm_domain(home.final_url or start) or f["domain"]}
        for url in ([] if found else repair_links(home.text, home.final_url or start, doms)[:RP_PAGES]):
            page = ctx.fetcher.get(url)
            out["pages"] += 1
            if portal_of(page.final_url or "") and agent_sub(page.final_url, portal_of(page.final_url)):
                found = {portal_of(page.final_url): page.final_url[:300]}      # their link goes straight there
            elif page.ok and _same_site(page.final_url or url, doms):          # their own page, not where it went
                found = portal_mentions(page.text)
            if found:
                break
        for name, link in found.items():
            if tag(ctx.db, f["id"], name, link, "repairpage"):
                out["tagged"] += 1
                out[name] = out.get(name, 0) + 1
                ctx.db.log_event("portal_tagged", f["id"], "finder", {"portal": name, "how": "repairpage",
                                                                       "url": link[:200]})
    return out


# ---------------------------------------------------------------- our own cache (zero requests)
def cache_backscan(ctx, cache_dir: str | Path | None = None, max_files: int = CACHE_FILES_PER_RUN) -> dict:
    """Pages already fetched (the fetcher's cache), searched for portal links; the firm on that domain is tagged."""
    from .store import registrable
    out = {"files": 0, "links": 0, "tagged": 0}
    d = Path(cache_dir or getattr(ctx.fetcher, "cache_dir", "") or "")
    if not str(d) or not d.is_dir():
        return out
    since = float(ctx.db.kv_get("portal_cache_mtime", "0") or 0)
    files = sorted((p for p in d.glob("*.json") if p.stat().st_mtime > since), key=lambda p: p.stat().st_mtime)
    newest = since
    for p in files[:max_files]:
        out["files"] += 1
        newest = max(newest, p.stat().st_mtime)
        try:
            page = json.loads(p.read_text())
        except (ValueError, OSError):
            continue
        text = page.get("text") or ""
        if "fixflo.com" not in text and "dwellant.com" not in text:
            continue
        url = page.get("final_url") or page.get("url") or ""
        if portal_of(url):
            continue                                     # a portal page itself (our own landing-page read)
        links = portal_links(text)
        if not links:
            continue
        out["links"] += 1
        doms = {x for u in (url, page.get("url") or "") for x in (norm_domain(u), registrable(norm_domain(u) or ""))
                if x}
        rows = ctx.db.all(f"SELECT id FROM firms WHERE domain IN ({','.join('?' * len(doms))})", tuple(doms)) \
            if doms else []
        for r in rows:
            for name, link in links.items():
                out["tagged"] += tag(ctx.db, r["id"], name, link, "cache")
    ctx.db.kv_set("portal_cache_mtime", repr(newest))
    return out


def requeue_tagged(ctx, limit: int = 200) -> dict:
    """Tagged firms rejected ONLY for segment / firm type go back to the checker, near the front (score 0.85)."""
    out = {"requeued": 0}
    rows = ctx.db.all("SELECT f.id, f.reject_reason FROM firms f WHERE f.status='rejected' AND EXISTS "
                      "(SELECT 1 FROM firm_portals p WHERE p.firm_id=f.id AND p.portal='fixflo') LIMIT ?", (limit,))
    for r in rows:
        if not REQUEUE.match(r["reject_reason"] or "") or ctx.db.kv_get(f"portal_requeued:{r['id']}"):
            continue
        cur = ctx.db.execute("UPDATE firms SET status='found', reject_reason=NULL, score=MAX(COALESCE(score,0), 0.85), "
                             "updated_at=datetime('now') WHERE id=? AND status='rejected'", (r["id"],))
        if cur.rowcount:
            ctx.db.kv_set(f"portal_requeued:{r['id']}", ctx.now().date().isoformat())
            ctx.db.log_event("portal_requeued", r["id"], "finder", {"was": r["reject_reason"]})
            out["requeued"] += 1
    return out


# ---------------------------------------------------------------- job ads (off until a free key is set)
def _jobs_get(ctx, url: str, params: dict, auth=None) -> dict | None:
    r = ctx.fetcher.client.get(url, params=params, auth=auth, timeout=30)
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="portal_users:jobs", data={"status": r.status_code, "url": url[:60]})
        return None
    return r.json()


JOBS_GET = _jobs_get        # tests swap this for a fake


def job_keys(ctx) -> dict:
    s = ctx.settings
    return {"reed": bool(getattr(s, "reed_key", None)),
            "adzuna": bool(getattr(s, "adzuna_app_id", None) and getattr(s, "adzuna_app_key", None))}


def job_employers(ctx) -> list[tuple[str, str, str]]:
    """[(employer name, 'reed'|'adzuna', ad url)] from London ads that mention Fixflo, once a day; no key = []."""
    keys = job_keys(ctx)
    day = ctx.now().date().isoformat()
    if not any(keys.values()) or ctx.db.kv_get("portal_jobs_day") == day:
        return []
    ctx.db.kv_set("portal_jobs_day", day)
    s, out = ctx.settings, []
    if keys["reed"]:
        data = JOBS_GET(ctx, REED_URL, {"keywords": "fixflo", "locationName": "London", "distanceFromLocation": 40,
                                        "resultsToTake": 100}, (s.reed_key, "")) or {}
        out += [(str(r.get("employerName") or ""), "reed", str(r.get("jobUrl") or "")) for r in data.get("results") or []]
    if keys["adzuna"]:
        data = JOBS_GET(ctx, ADZUNA_URL, {"app_id": s.adzuna_app_id, "app_key": s.adzuna_app_key, "what": "fixflo",
                                          "where": "London", "results_per_page": 50,
                                          "content-type": "application/json"}) or {}
        out += [(str((r.get("company") or {}).get("display_name") or ""), "adzuna", str(r.get("redirect_url") or ""))
                for r in data.get("results") or []]
    seen, keep = set(), []
    for name, src, url in out:
        key = re.sub(r"[^a-z0-9]", "", name.lower())
        if len(key) < 3 or key in seen or RECRUITER.search(name):
            continue
        seen.add(key)
        keep.append((name.strip()[:120], src, url[:300]))
    return keep


def jobs_step(ctx, store) -> dict:
    from .portal_users import resolve_agent
    out = {"keys": job_keys(ctx), "employers": 0, "added": 0, "tagged": 0, "skipped": 0}
    for name, src, url in job_employers(ctx):
        k = f"portal_job_emp:{re.sub(r'[^a-z0-9]', '', name.lower())}"
        if ctx.db.kv_get(k):
            continue
        ctx.db.kv_set(k, ctx.now().date().isoformat())
        out["employers"] += 1
        res = resolve_agent(ctx, store, name, None, source=f"jobs:{src}", keyword=url or src, tag_url=url, how="jobs")
        out[res["status"]] = out.get(res["status"], 0) + 1
    return out


# ---------------------------------------------------------------- existing clients (sales@ inbox, via ray_sync)
def _parts_text(msg) -> str:
    out = []
    for part in msg.walk():
        if part.get_content_maintype() != "text":
            continue
        try:
            raw = part.get_payload(decode=True) or b""
            out.append(raw.decode(part.get_content_charset() or "utf-8", "ignore"))
        except Exception:                                        # noqa: BLE001
            continue
    return "\n".join(out)[:200000]


def mark_client_from_fixflo_email(db, msg, own_domains: set[str] | None = None) -> dict:
    """A Fixflo notification (job / works order) in sales@ means that agency already sends ConstFix work: its name
    (From display name without 'via Fixflo'), its reply-to domain and its portal are marked as an existing client, so
    it is never cold-pitched or resolved into a lead. Nothing is stored about the email itself."""
    from ..checker.rules import FREEMAIL
    from .portal_users import PORTAL, ensure_table
    own = own_domains or {"constfix.co.uk"}
    out = {"names": [], "domains": [], "portals": []}
    display = parseaddr(str(msg.get("From", "")))[0]
    name = re.sub(r"(?i)\bvia\s+fixflo\b|\bfixflo\b|\bno[\s-]?reply\b|\bnotifications?\b|\bon behalf of\b", " ",
                  display or "")
    name = " ".join(name.split()).strip(" -–|:,.()")
    if len(re.sub(r"[^A-Za-z]", "", name)) >= 4 and not re.match(r"(?i)^(?:team|support|admin|info|mail|system)$", name):
        db.suppress("name", name, CLIENT_REASON, "fixflo_jobs")
        out["names"].append(name)
    reply = parseaddr(str(msg.get("Reply-To", "")))[1].lower()
    dom = norm_domain(reply) if "@" in reply else None
    if dom and not portal_of(dom) and dom not in FREEMAIL and dom not in own:
        db.suppress("domain", dom, CLIENT_REASON, "fixflo_jobs")
        out["domains"].append(dom)
    ensure_table(db)
    for m in PORTAL_URL.finditer(_parts_text(msg)):
        sub = agent_sub(m.group(0))
        if not sub or sub in out["portals"]:
            continue
        out["portals"].append(sub)
        row = db.one("SELECT firm_id FROM portal_subs WHERE portal=? AND sub=?", (PORTAL, sub))
        if row and row["firm_id"]:
            f = db.one("SELECT domain FROM firms WHERE id=?", (row["firm_id"],))
            if f and f["domain"]:
                db.suppress("domain", f["domain"], CLIENT_REASON, "fixflo_jobs")
        db.execute("INSERT INTO portal_subs(portal, sub, found_by, status, why) VALUES (?,?,'client','client',?) "
                   "ON CONFLICT(portal, sub) DO UPDATE SET status='client', why=excluded.why",
                   (PORTAL, sub, CLIENT_REASON))
    return out


# ---------------------------------------------------------------- read-only per-source counts
def sources_report(db) -> list[str]:
    lines = ["Per source (live counts)"]

    def q(sql, params=(), default=0):
        try:
            return db.scalar(sql, params, default=default)
        except Exception:                                        # noqa: BLE001 - table not created yet
            return default

    def rows(sql, params=()):
        try:
            return db.all(sql, params)
        except Exception:                                        # noqa: BLE001
            return []
    for r in rows("SELECT found_by, status, COUNT(*) n FROM portal_subs GROUP BY found_by, status "
                  "ORDER BY found_by, n DESC"):
        lines.append(f"  portals {r['found_by']}: {r['status']} {r['n']}")
    for r in rows("SELECT how, COUNT(*) n FROM firm_portals GROUP BY how ORDER BY n DESC"):
        lines.append(f"  tagged via {r['how']}: {r['n']}")
    done = rows("SELECT key, value FROM kv WHERE key LIKE 'cc_done:%' ORDER BY key DESC")
    cursors = rows("SELECT key, value FROM kv WHERE key LIKE 'cc_cursor:%' ORDER BY key DESC LIMIT 6")
    lines.append(f"  Common Crawl: crawls read {len(done)}" + (" (" + ", ".join(r['key'][8:] for r in done[:6]) + ")"
                                                              if done else ""))
    for r in cursors:
        pages = q("SELECT value FROM kv WHERE key=?", ("cc_pages:" + r["key"][10:],), "?")
        lines.append(f"    {r['key'][10:]}: page {r['value']} of {pages}")
    until = q("SELECT value FROM kv WHERE key='cc_backoff_until'", default=None)
    if until:
        lines.append(f"  Common Crawl backing off until {until}")
    ccf = q("SELECT value FROM kv WHERE key='ccf_crawl'", default=None)
    ccf_done = [r["key"][9:] for r in rows("SELECT key FROM kv WHERE key LIKE 'ccf_done:%' ORDER BY key DESC LIMIT 4")]
    lines.append("  Common Crawl index files: " + (f"crawl {json.loads(ccf).get('crawl')}" if ccf else
                                                   "not run (finder.cc_files switched off until checked)")
                 + (f"; read {', '.join(ccf_done)}" if ccf_done else ""))
    rp = q("SELECT COUNT(*) FROM kv WHERE key LIKE 'portal_rp:%'")
    lines.append(f"  own repair pages looked at: {rp} firms")
    warc = q("SELECT COUNT(*) FROM kv WHERE key LIKE 'cc_warc:%'")
    mtime = q("SELECT value FROM kv WHERE key='portal_cache_mtime'", default="never")
    requeued = q("SELECT COUNT(*) FROM kv WHERE key LIKE 'portal_requeued:%'")
    jobs_day = q("SELECT value FROM kv WHERE key='portal_jobs_day'", default="never")
    employers = q("SELECT COUNT(*) FROM kv WHERE key LIKE 'portal_job_emp:%'")
    clients = q("SELECT COUNT(*) FROM suppression WHERE source='fixflo_jobs'")
    lines.append(f"  WARC look-ups done: {warc}")
    lines.append(f"  cache back-scan up to file time {mtime}")
    lines.append(f"  requeued (rejected for segment only): {requeued}")
    lines.append(f"  job ads: last read {jobs_day}, employers seen {employers}")
    lines.append(f"  existing clients marked from Fixflo emails: {clients}")
    return lines
