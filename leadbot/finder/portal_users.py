"""Agents that use the Fixflo repair portal (agent 5, 16 Dec; Ray 00:15: "find all the leads that use Fixflo, those
will be strong leads"). An agent on Fixflo manages repairs actively and hands the jobs to outside contractors.

Daily, find lane (job 'portal_users'):
 1. Certificate Transparency: crt.sh's public JSON for %.fixflo.com (current certificates only), once a day through
    ctx.fetcher (robots.txt, honest user agent, cache); Cert Spotter's public API is the fallback when crt.sh can't be
    used. Every certificate name <agent>.fixflo.com is an agent's portal; Fixflo's own service names and test /
    staging names are dropped (portal_hosts.agent_sub).
    NOTE (checked 15 Dec through Cert Spotter): Fixflo serves agents' portals under a WILDCARD certificate
    (*.fixflo.com), so CT mostly lists Fixflo's own hosts (help, status, blog...) and few or no agents. Hence 2.
    16 Dec live (ENH2): crt.sh's robots.txt refuses our user agent (the ctlog feed too), so the daily read is Cert
    Spotter's first page; it found 0 agents on both runs. Full cross-check against the portals we know are real
    (read-only): python -m leadbot.finder.portal_ct --report
 2. Search (the finder's Brave key, free monthly share, at most SEARCH_PER_DAY queries a day): Fixflo tells tenants to
    find their agent's portal by searching "<agent> Fixflo", and portal pages are titled "<Agency> tenant repair
    reporting - Fixflo". `site:fixflo.com` queries list those portals with the agent's name in the title.
 3. New portals (at most PER_RUN a run, each once): ONE GET of the public landing page https://<agent>.fixflo.com/
    (no log-in, nothing submitted) for the agent's name (title / site name / logo text) and its own website (the
    logo or 'website' link). No link -> the usual free finder: Companies House name match (registered office
    postcode, company number), then the name -> domain guess (the homepage must name the firm).
 4. Area: a postcode in London + about an hour (finder.guess.OUR_AREAS) is required - the website's homepage first,
    else the registered office. Unknown or outside -> not added.
 5. Store.add (source 'portal:fixflo'; known domains / names and suppressed - client, partner, do-not-contact - names
    are never added) and the firm_portals tag (how 'ct' / 'search'); an agent we already have is only tagged.
The checker then runs every rule as usual (corporate only / PECR, do-not-contact, CAPTCHA, area, rotation). During
normal checks the checker also tags any firm whose own site links to or embeds a Fixflo or Dwellant portal
(checker/site.py -> portal_hosts.tag). Tagged firms go first in the forms queue (forms/submit.pick_firms).
We message them ONLY through the contact form on the agent's own website: the portal is the tenants' repair-reporting
system, never used (the checker, the live form check and the send gate all refuse a form on a portal host).

Read-only report (diagnostics allowlist):  python -m leadbot.finder.portal_users --report
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..db import norm_domain
from ..portal_hosts import agent_sub, portal_of, tag

PORTAL = "fixflo"
CRT_URL = "https://crt.sh/?q=%25.fixflo.com&output=json&exclude=expired"
CERTSPOTTER_URL = "https://api.certspotter.com/v1/issuances?domain=fixflo.com&include_subdomains=true&expand=dns_names"
QUERIES = ['site:fixflo.com "repair reporting"', 'site:fixflo.com "report a repair" London',
           'site:fixflo.com lettings', 'site:fixflo.com "block management"', 'site:fixflo.com estates',
           'site:fixflo.com "property management"', 'site:fixflo.com residential', 'site:fixflo.com homes']
SEARCH_PER_DAY = 2
PER_RUN = 30
RETRY_MAX = 3
SOURCE = f"portal:{PORTAL}"
FIRM_TYPE = "managing / letting agent (uses Fixflo)"
DOMAINS = {"fixflo": "fixflo.com", "dwellant": "dwellant.com"}        # ENH2: Dwellant portals resolve the same way
SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_subs (
  portal TEXT NOT NULL,
  sub TEXT NOT NULL,
  found_by TEXT NOT NULL,            -- ct | search
  title TEXT,                        -- (LEAD3: no longer filled from search results - Brave's terms)
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  looked_at TEXT,
  tries INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'new', -- new | added | tagged | skipped | retry
  name TEXT,
  website TEXT,
  firm_id INTEGER,
  why TEXT,
  PRIMARY KEY(portal, sub)
);
"""
NOISE = re.compile(
    r"(?i)\b(?:tenants?|residents?|leaseholders?|landlords?|owners?|customers?|occupiers?)?\s*(?:repairs?|maintenance|"
    r"issues?|faults?|property)\s*(?:and\s+maintenance\s+)?(?:reporting|portal|centre|center|requests?|system)\b|"
    r"\breport\s+(?:a|an)\s+(?:repair|issue|fault|problem|defect)\b|\bfixflo\b|\bwelcome\s+to\b|\blog\s*-?\s*in\b|"
    r"\bsign\s*-?\s*in\b|\blog\s*-?\s*on\b|\bdwellant\b|\bportal\b|\bpowered\s+by\b|\blogo\b|^\s*home\s*$")
NOT_A_NAME = re.compile(r"(?i)^(?:home|report|repairs?|issues?|login|tenants?|residents?|landlords?|contractors?|"
                        r"page not found|not found|error|access denied|untitled)$")
WEBSITE_TEXT = re.compile(r"(?i)website|visit|back to|return to|www\.|^home$|main site")


def ensure_table(db) -> None:
    db.executescript(SCHEMA)


# ---------------------------------------------------------------- 1. Certificate Transparency
def ct_subdomains(text: str) -> list[str]:
    """Agents' portal names from crt.sh JSON ([{name_value, common_name}]) or Cert Spotter JSON ([{dns_names}]).
    Truncated or odd JSON is read by pattern instead (the names are what matter)."""
    names: list[str] = []
    try:
        data = json.loads(text or "[]")
        for e in data if isinstance(data, list) else []:
            if not isinstance(e, dict):
                continue
            names += str(e.get("name_value") or "").split("\n") + [str(e.get("common_name") or "")]
            names += [str(n) for n in (e.get("dns_names") or [])]
    except ValueError:
        flat = (text or "").replace("\\n", " ")
        names = re.findall(r"(?<![A-Za-z0-9-])((?:\*\.)?[A-Za-z0-9-]+\.fixflo\.com)\b", flat)
    out = {s for s in (agent_sub(n.strip().lower(), PORTAL) for n in names) if s}
    return sorted(out)


def fetch_ct(ctx) -> tuple[list[str], str]:
    """Once a day. -> (agent subdomains, which source answered / why none)."""
    day = ctx.now().date().isoformat()
    if ctx.db.kv_get("portal_ct_day") == day:
        return [], "already read today"
    ctx.db.kv_set("portal_ct_day", day)
    whys = []
    for label, url in (("crt.sh", CRT_URL), ("certspotter", CERTSPOTTER_URL)):
        try:
            page = ctx.fetcher.get(url)
        except Exception as e:                                   # noqa: BLE001 - never stops the run
            whys.append(f"{label}: {type(e).__name__}")
            continue
        if not page.ok:
            whys.append(f"{label}: {page.error or page.status}")
            continue
        return ct_subdomains(page.text), label
    ctx.db.log_event("source_error", source="portal_users", data={"ct": whys})
    return [], "; ".join(whys)


# ---------------------------------------------------------------- 2. search
def search_portals(ctx, store) -> list[tuple[str, str]]:
    """[(sub, None)] from up to SEARCH_PER_DAY site:fixflo.com queries (rotating), Brave's free share. LEAD3 (Brave's
    terms: results are transient pointers): only the portal address to visit is kept, never the result's title - the
    agent's name comes from the portal page itself (landing) and its own website."""
    from . import brave
    day = ctx.now().date().isoformat()
    if ctx.db.kv_get("portal_search_day") == day:
        return []
    cur = int(ctx.db.kv_get("portal_search_cursor", "0") or 0)
    out: list[tuple[str, str]] = []
    ran = 0
    for i in range(SEARCH_PER_DAY):
        q = QUERIES[(cur + i) % len(QUERIES)]
        results = brave.search(ctx, store, q, note="portal_users")
        if results is None:
            break
        ran += 1
        for r in results:
            sub = agent_sub(str(r.get("url") or ""), PORTAL)
            if sub:
                out.append((sub, None))
    # ENH2 16 Dec: the day counts only once a query really ran. Live: the day was marked before asking, Brave's daily
    # share was already used by the other finders at 21:20 / 01:21, so no portal search ever ran (spend: 0 rows).
    # The job runs every 4 h, so a later run gets its turn.
    if ran:
        ctx.db.kv_set("portal_search_day", day)
        ctx.db.kv_set("portal_search_cursor", str((cur + ran) % len(QUERIES)))
    else:
        ctx.db.kv_set("portal_search_waiting", day)
    return out


def remember(db, sub: str | None, found_by: str, title: str | None = None, portal: str = PORTAL) -> bool:
    if not sub:
        return False
    cur = db.execute("INSERT OR IGNORE INTO portal_subs(portal, sub, found_by, title) VALUES (?,?,?,?)",
                     (portal, sub, found_by, title))
    if not cur.rowcount and title:
        db.execute("UPDATE portal_subs SET title=COALESCE(title, ?) WHERE portal=? AND sub=?", (title, portal, sub))
    return bool(cur.rowcount)


# ---------------------------------------------------------------- 3. the portal's landing page
def clean_name(text: str | None) -> str | None:
    """'Example Lettings Agency tenant repair reporting – Fixflo' -> 'Example Lettings Agency'."""
    for part in re.split(r"\s+[|–—:-]\s+|\s*[|–—]\s*", text or ""):
        s = NOISE.sub(" ", part)
        s = " ".join(s.split()).strip(" -–—|:,.")
        if len(re.sub(r"[^A-Za-z]", "", s)) >= 3 and not NOT_A_NAME.match(s):
            return s[:120]
    return None


def landing(html: str, base: str) -> dict:
    """{'name', 'website'} from a portal's public landing page."""
    from .store import site_blocked
    soup = BeautifulSoup(html or "", "lxml")
    cands = [soup.title.get_text(" ") if soup.title else ""]
    for m in soup.find_all("meta", attrs={"property": "og:site_name"}) + soup.find_all("meta",
                                                                                         attrs={"name": "application-name"}):
        cands.append(m.get("content") or "")
    cands += [img.get("alt") or "" for img in soup.find_all("img", alt=True)[:5]
              if re.search(r"(?i)logo|brand", " ".join([*(img.get("class") or []), img.get("id") or "",
                                                         img.get("src") or "", img.get("alt") or ""]))]
    cands += [h.get_text(" ") for h in soup.find_all(["h1", "h2"])[:2]]
    name = next((n for n in (clean_name(c) for c in cands) if n), None)
    best, ext = None, []
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"].strip())
        if not u.startswith(("http://", "https://")) or portal_of(u):
            continue
        d = norm_domain(u) or ""
        if site_blocked(d) or re.search(r"(?i)apple\.com|google\.com|cloudflare|cookiebot|onetrust|gov\.uk", d):
            continue
        if d not in [norm_domain(x) for x in ext]:
            ext.append(u)
        if best is None and (a.find("img") is not None or WEBSITE_TEXT.search(a.get_text(" ").strip())):
            best = u
    website = best or (ext[0] if len(ext) == 1 else None)
    return {"name": name, "website": website}


def _lookup_company(ctx, store, name: str) -> dict:
    """Companies House name match (free key): {'company_no', 'postcode'} for an active company, else {}."""
    if not ctx.settings.companies_house_key:
        return {}
    from .companies_house import _lookup
    try:
        it = _lookup(ctx, store, name) or {}
    except Exception:                                            # noqa: BLE001
        return {}
    if not it or (it.get("company_status") or "active") != "active":
        return {}
    return {"company_no": it.get("company_number"), "postcode": (it.get("address") or {}).get("postal_code")}


def resolve(ctx, store, row) -> dict:
    """One portal -> the agent: added / tagged / skipped / retry, with why."""
    sub = row["sub"]
    portal = row["portal"] if row["portal"] in DOMAINS else PORTAL
    portal_url = f"https://{sub}.{DOMAINS[portal]}/"
    page = ctx.fetcher.get(portal_url)
    if page.blocked or (page.error or "").startswith("robots"):
        return {"status": "skipped", "why": "portal refuses us (robots / block)"}
    if not page.ok:
        return {"status": "retry", "why": f"portal page not loading ({page.error or page.status})"}
    info = landing(page.text, page.final_url or portal_url)
    # LEAD3: a title stored from a search result (found_by 'search', before Brave's terms were applied) is never used
    name = info["name"] or (clean_name(row["title"]) if row["found_by"] != "search" else None)
    if not name:
        return {"status": "skipped", "why": "no agent name on the portal page"}
    return resolve_agent(ctx, store, name, info["website"], source=f"portal:{portal}", keyword=portal_url,
                         tag_url=portal_url, how=row["found_by"], portal=portal)


def resolve_agent(ctx, store, name: str, website: str | None, *, source: str, keyword: str, tag_url: str | None,
                  how: str, portal: str = PORTAL) -> dict:
    """An agent known to use Fixflo -> its own website (given, else Companies House match + name guess) -> London +
    1 hour postcode -> Store.add + firm_portals tag (or just the tag for a firm we already have)."""
    from .directories import GUESS, first_postcode, in_our_areas, page_text
    from .store import homepage
    db = ctx.db
    company = _lookup_company(ctx, store, name)
    website = website or GUESS(ctx, name, company.get("company_no"), company.get("postcode"))
    if not website:
        return {"status": "skipped", "why": "agent's own website not found", "name": name}
    site = homepage(website)
    known = db.one("SELECT id FROM firms WHERE domain=?", (norm_domain(site),))
    if known:                                   # already ours: tag only (the checker / gate decide the rest)
        tag(db, known["id"], portal, tag_url, how)
        return {"status": "tagged", "name": name, "website": site, "firm_id": known["id"], "why": None}
    home = ctx.fetcher.get(site)
    postcode = first_postcode(page_text(home.text)) if home.ok else None
    postcode = postcode or company.get("postcode")
    area = in_our_areas(postcode)
    if not area:
        return {"status": "skipped", "name": name, "website": site,
                "why": f"outside London + 1 hour ({postcode})" if area is False else "no postcode to check the area"}
    fid = store.add(name=name, website=site, source=source, keyword=keyword, segment="core",
                    firm_type=FIRM_TYPE.replace("Fixflo", portal.capitalize()), postcode=postcode,
                    company_no=company.get("company_no"), hints={"portal": portal})
    if not fid:
        return {"status": "skipped", "why": "not added (suppressed or duplicate name)", "name": name, "website": site}
    tag(db, fid, portal, tag_url, how)
    return {"status": "added", "name": name, "website": site, "firm_id": fid, "why": None}


# ---------------------------------------------------------------- run
def run(ctx, max_n: int = PER_RUN) -> dict:
    from .store import Store
    db = ctx.db
    ensure_table(db)
    out = {"ct": 0, "ct_source": None, "search": 0, "new": 0, "looked": 0, "added": 0, "tagged": 0, "skipped": 0,
           "retry": 0}
    if ctx.paused:
        return out
    store = Store(ctx)
    subs, out["ct_source"] = fetch_ct(ctx)
    out["ct"] = len(subs)
    out["new"] += sum(remember(db, s, "ct") for s in subs)
    found = search_portals(ctx, store)
    out["search"] = len(found)
    out["new"] += sum(remember(db, s, "search", t) for s, t in found)
    from . import portal_sources as PS  # Ray 16 Dec 01:11: many more Fixflo users
    from .cc_files import (
        step as cc_files_step,  # ENH2: Common Crawl's published index files (off until checked)
    )
    for key, step in (("commoncrawl", PS.cc_subdomains_step), ("cache", PS.cache_backscan),
                      ("warc", PS.cc_confirm_sites), ("ccfiles", cc_files_step), ("repairpage", PS.repair_pages_step),
                      ("jobs", PS.jobs_step), ("requeue", PS.requeue_tagged)):
        try:
            out[key] = step(ctx, store) if key == "jobs" else step(ctx)
        except Exception as e:                                   # noqa: BLE001 - one source never stops the rest
            out[key] = {"error": type(e).__name__}
            db.log_event("source_error", source=f"portal_users:{key}", data={"error": type(e).__name__,
                                                                             "msg": str(e)[:200]})
    out["new"] += (out.get("commoncrawl") or {}).get("new", 0) + (out.get("ccfiles") or {}).get("new", 0)
    rows = db.all("SELECT * FROM portal_subs WHERE portal IN ('fixflo','dwellant') AND (status='new' OR "
                  "(status='retry' AND tries < ? AND looked_at <= datetime('now','-1 day'))) "
                  "ORDER BY status='retry', first_seen, sub LIMIT ?", (RETRY_MAX, int(max_n)))
    for row in rows:
        if ctx.paused or store.halt:
            break
        try:
            res = resolve(ctx, store, row)
        except Exception as e:                                   # noqa: BLE001 - one portal never stops the run
            res = {"status": "retry", "why": f"error {type(e).__name__}"}
        out["looked"] += 1
        out[res["status"]] = out.get(res["status"], 0) + 1
        db.execute("UPDATE portal_subs SET status=?, why=?, name=COALESCE(?, name), website=COALESCE(?, website), "
                   "firm_id=COALESCE(?, firm_id), looked_at=datetime('now'), tries=tries+1 WHERE portal=? AND sub=?",
                   (res["status"], res.get("why"), res.get("name"), res.get("website"), res.get("firm_id"),
                    row["portal"], row["sub"]))
    db.log_event("portal_users", source="finder", data=out)
    return out


# ---------------------------------------------------------------- read-only report
def report(db) -> str:
    """Plain-words summary from a read-only connection (tables may not exist yet)."""
    lines = ["Agents using a repair portal (Fixflo / Dwellant)"]
    try:
        rows = db.all("SELECT status, COUNT(*) n FROM portal_subs GROUP BY status ORDER BY n DESC")
        by = {r["status"]: r["n"] for r in rows}
        found = db.all("SELECT found_by, COUNT(*) n FROM portal_subs GROUP BY found_by")
        lines.append(f"Fixflo portals found: {sum(by.values())} ("
                     + ", ".join(f"{r['found_by']} {r['n']}" for r in found) + ")" if by else
                     "Fixflo portals found: none yet (job portal_users runs daily)")
        if by:
            lines.append("  " + " · ".join(f"{k} {v}" for k, v in by.items()))
        whys = db.all("SELECT why, COUNT(*) n FROM portal_subs WHERE why IS NOT NULL GROUP BY why ORDER BY n DESC "
                      "LIMIT 5")
        for r in whys:
            lines.append(f"  skipped/retry: {r['why']} ({r['n']})")
    except Exception:                                            # noqa: BLE001 - table not created yet
        lines.append("Fixflo portals found: none yet (job portal_users has not run)")
    try:
        tags = db.all("SELECT portal, how, COUNT(*) n FROM firm_portals GROUP BY portal, how ORDER BY n DESC")
        lines.append("Tagged firms: " + (", ".join(f"{r['portal']} via {r['how']} {r['n']}" for r in tags) or "none"))
        st = db.all("SELECT f.status, COUNT(*) n FROM firm_portals p JOIN firms f ON f.id=p.firm_id "
                    "GROUP BY f.status ORDER BY n DESC")
        if st:
            lines.append("  by status: " + " · ".join(f"{r['status']} {r['n']}" for r in st))
        sent = db.scalar("SELECT COUNT(DISTINCT m.firm_id) FROM messages m JOIN firm_portals p ON p.firm_id=m.firm_id "
                         "WHERE m.channel='form' AND m.status='sent' AND m.sent_at >= datetime('now','-30 days')",
                         default=0)
        lines.append(f"  forms sent to tagged firms (30 days): {sent}")
        recent = db.all("SELECT f.name, f.domain, p.portal, p.how FROM firm_portals p JOIN firms f ON f.id=p.firm_id "
                        "ORDER BY p.seen_at DESC LIMIT 8")
        for r in recent:
            lines.append(f"  {r['name']} ({r['domain']}): {r['portal']}, {r['how']}")
    except Exception:                                            # noqa: BLE001
        lines.append("Tagged firms: none yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.portal_users",
                                 description="Read-only: agents found through repair portals (Fixflo / Dwellant).")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--sources", action="store_true", help="also live counts per source (read-only)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    from .portal_sources import sources_report
    path = Path(a.db) if a.db else load_settings().db_path
    db = RODB(path)
    print(report(db) + ("\n" + "\n".join(sources_report(db)) if a.sources else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
