"""Contractors that just won repairs / maintenance contracts (agent 8's idea #5, docs/IDEAS_LEADS.md).

Contracts Finder and Find a Tender publish award notices in the same free OCDS APIs the tender job reads
(tenders._ocds, used read-only here). An award for repairs / voids / maintenance work in London and the counties
around it names the winning supplier, often with its Companies House number. A main contractor that just won such
work needs subcontractors for it: each new winner goes into the award_winners table (agent 7's registration finder
can read it: winners()) and, when the free website finder finds its site, into firms (source 'award') for the
checker. Councils, NHS bodies, universities and other public bodies named as suppliers are left out.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from . import guess, tenders
from .store import Store, name_tokens, norm_company_no

MAX_PAGES = 5
LOOKBACK_DAYS = 14
PUBLIC = re.compile(r"(?i)\b(council|borough|authority|nhs|university|college|school|academy|police|government|"
                    r"ministry|department for|homes england|fire and rescue|county|city of)\b")
SCHEMA = """
CREATE TABLE IF NOT EXISTS award_winners (
  key TEXT PRIMARY KEY,          -- company number, else name tokens
  name TEXT NOT NULL,
  company_no TEXT,
  postcode TEXT,
  title TEXT,                    -- the contract won (latest)
  buyer TEXT,
  value REAL,
  awarded_on TEXT,
  notice_url TEXT,
  source TEXT,
  firm_id INTEGER,
  site TEXT,
  wins INTEGER NOT NULL DEFAULT 1,
  added_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def _company_no(party: dict) -> str | None:
    ids = [party.get("identifier") or {}] + list(party.get("additionalIdentifiers") or [])
    for i in ids:
        if (i.get("scheme") or "").upper() in ("GB-COH", "COH"):
            return norm_company_no(i.get("id"))
    m = re.match(r"(?i)GB-COH-([A-Z0-9]+)", party.get("id") or "")
    return norm_company_no(m.group(1)) if m else None


def _cpvs(rel: dict) -> list[str]:
    t = rel.get("tender") or {}
    out = [((t.get("classification") or {}).get("id") or "")]
    out += [((it.get("classification") or {}).get("id") or "") for it in t.get("items") or []]
    return [c for c in out if c]


def winners_of(rel: dict, source: str = "") -> list[dict]:
    """Award release -> [{name, company_no, postcode, title, buyer, value, awarded_on, url}] (our kind of work only)."""
    t = rel.get("tender") or {}
    awards = rel.get("awards") or []
    if not awards:
        return []
    text = " ".join([t.get("title") or "", t.get("description") or ""] +
                    [(a.get("title") or "") + " " + (a.get("description") or "") for a in awards])
    if not tenders.WORK.search(text) or tenders.NOT_OURS.search(t.get("title") or ""):
        return []
    cpv = _cpvs(rel)
    if cpv and all(c.startswith(tenders.CPV_EXCLUDE) for c in cpv):
        return []
    parties = {p.get("id"): p for p in rel.get("parties") or []}
    blob = json.dumps({k: rel.get(k) for k in ("tender", "buyer", "parties")})
    local_work = bool(tenders.REGION.search(blob) or tenders.POSTCODE.search(blob))
    buyer = (rel.get("buyer") or {}).get("name") or ""
    out, seen = [], set()
    for a in awards:
        if (a.get("status") or "active") not in ("active", "pending", ""):
            continue
        for s in a.get("suppliers") or []:
            p = {**(parties.get(s.get("id")) or {}), **{k: v for k, v in s.items() if v}}
            name = (p.get("name") or "").strip()
            if not name or PUBLIC.search(name) or name in seen:
                continue
            addr = p.get("address") or {}
            pc = (addr.get("postalCode") or "").strip().upper()
            area = re.match(r"^([A-Z]{1,2})\d", pc)
            if not (local_work or (area and area.group(1) in guess.OUR_AREAS)):
                continue
            seen.add(name)
            out.append({"name": name, "company_no": _company_no(p), "postcode": pc or None,
                        "title": (a.get("title") or t.get("title") or "")[:200], "buyer": buyer[:120],
                        "value": (a.get("value") or {}).get("amount"), "awarded_on": (a.get("date") or "")[:10],
                        "url": _link(rel, source), "source": source, "ocid": rel.get("ocid")})
    return out


def _link(rel: dict, source: str) -> str | None:
    try:
        return (tenders._cf_link if source == "contracts_finder" else tenders._fts_link)(rel)
    except Exception:
        return None


def _queries(since: str) -> list[tuple[str, str, dict]]:
    return [("contracts_finder", tenders.CF_URL, {"publishedFrom": since, "stages": "award", "limit": 100}),
            ("find_a_tender", tenders.FTS_URL, {"updatedFrom": since, "stages": "award", "limit": 100})]


def run(ctx, store: Store | None = None) -> dict:
    """Read new award notices, keep the winners, look their websites up, add them to firms."""
    out = {"releases": 0, "winners": 0, "new": 0, "firms": 0}
    if ctx.paused:
        return out
    ensure_table(ctx)
    now = ctx.now()
    since = ctx.db.kv_get("awards_since") or (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    failed: set = set()
    fresh: list[dict] = []
    for source, url, params in _queries(since):
        for rel in tenders._ocds(ctx, url, params, source, max_pages=MAX_PAGES, failed=failed):
            out["releases"] += 1
            for w in winners_of(rel, source):
                out["winners"] += 1
                key = w["company_no"] or " ".join(name_tokens(w["name"]))
                if not key:
                    continue
                known = ctx.db.one("SELECT 1 FROM award_winners WHERE key=?", (key,))
                ctx.db.execute(
                    "INSERT INTO award_winners(key, name, company_no, postcode, title, buyer, value, awarded_on, "
                    "notice_url, source) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                    "title=excluded.title, buyer=excluded.buyer, value=excluded.value, awarded_on=excluded.awarded_on, "
                    "notice_url=excluded.notice_url, wins=wins+1",
                    (key, w["name"], w["company_no"], w["postcode"], w["title"], w["buyer"], w["value"],
                     w["awarded_on"], w.get("url"), source))
                if not known:
                    fresh.append(w)
    if not failed:
        ctx.db.kv_set("awards_since", now.strftime("%Y-%m-%dT%H:%M:%S"))
    out["new"] = len(fresh)
    store = store or Store(ctx)
    todo = [w for w in fresh if not (w["company_no"] and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?",
                                                                     (w["company_no"],)))
            and not store.name_blocked(w["name"])]
    results = guess.guess_many(ctx, [(w["name"], w["company_no"], w["postcode"]) for w in todo], workers=8) \
        if todo else []
    for w, g in zip(todo, results):
        if not g.site or (g.hints or {}).get("captcha"):
            continue
        key = w["company_no"] or " ".join(name_tokens(w["name"]))
        fid = store.add(name=w["name"], website=g.site, source="award", keyword=f"award:{w['source']}",
                        segment="core", firm_type=f"main contractor (won: {w['title'][:60]})",
                        postcode=w["postcode"], company_no=w["company_no"],
                        hints={**(g.hints or {}), "award": w["title"][:80]})
        ctx.db.execute("UPDATE award_winners SET site=?, firm_id=? WHERE key=?", (g.site, fid, key))
        if fid:
            out["firms"] += 1
            ctx.db.log_event("lead_signal", fid, "awards", {"kind": "award", "title": w["title"][:120],
                                                            "buyer": w["buyer"], "value": w["value"]})
    ctx.db.kv_set("awards_last", json.dumps({"at": now.isoformat(), **out}))
    ctx.db.log_event("awards_run", source="awards", data=out)
    return out


def winners(ctx, days: int = 60) -> list:
    """Recent contract winners (for agent 7's registration finder: their supply-chain pages)."""
    ensure_table(ctx)
    return ctx.db.all("SELECT * FROM award_winners WHERE added_at >= datetime('now', ?) ORDER BY added_at DESC",
                      (f"-{days} days",))
