"""Claude website finder for register rows with no website (lead 16 Dec; Ray's Anthropic API budget, ~$600/month).

OFF by default: limits finder.claude_sites.monthly_cap_usd is 0 -> nothing runs, nothing is spent. A cap above 0 turns
it on; it then never spends past the cap (its own budget line in `spend`, provider 'anthropic_ws_sites' - not the AI
cap, not the paid-data budget) and never runs more than finder.claude_sites.per_hour rows an hour.

Per row, ONE web search through the Anthropic API (llm.web_search, max_uses 1): '"exact company name" post town' plus
a sector word when the name has none. The model may name the domain it thinks is the company's own, but nothing it
says is trusted:
  - a candidate domain is kept only if it appears in the search tool's own result URLs (the model's pick first, then
    the other result domains in the order the search gave them; directories, social media, registers and blocked
    sites never count), at most MAX_CANDIDATES;
  - each candidate goes through the finder's existing website proof (guess.guess: robots.txt, time box, parked pages
    ignored) and counts only with hard proof - the company number on the site, or the registered / office postcode
    (in our area) with the name's words, or a current officer's postcode with the name ('officer_postcode'); LEAD3's
    strict full-name-domain proof ('slug') counts once it is in guess.py. The full name alone never proves a site.
  - a proved site goes to Store.add (source 'claude_sites') -> the normal checker, with all its rules, decides.
Each row is tried once (table claude_sites: query, candidates, outcome, cost).

Order (research R1 round 8, section 2): T1 Companies House managing agents with 3+ block companies and no site (biggest
first) - T2 ICO register rows done without a site ('no site names the firm', 'time box') - T3 SIC 68310 no-site rows,
then young (2024-26) 68209 - T4 68320 with a sector word and score >= 4, young first, outer London / near ring before
inner - T5 the finders codes (74909, 70229, 71xxx, 74902) - T6 the rest of 68320 with a sector word, then young 68201.
Never 98000 rows (block companies, not firms; their agents are T1) and never names without a sector word in T4 / T6.

Read-only measure (found / proved rates per tier, cost, backlog; allowlisted for live diagnostics):
    python -m leadbot.finder.claude_sites --measure [--days 30]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from ..db import norm_domain
from . import companies_house as chm
from .store import Store, name_tokens, norm_company_no, registrable, site_blocked

PROVIDER = "anthropic_ws_sites"
SOURCE = "claude_sites"
MAX_CANDIDATES = 3
PER_HOUR_DEFAULT = 30
PER_RUN_MAX = 20
EST_ROW_USD = 0.02          # a search ($0.01) + tokens, rounded up: a row starts only if this still fits the cap
STRICT_PROOFS = ("company_no", "postcode", "officer_postcode", "slug")
SECTOR = re.compile(r"(?i)letting|block|management|managing|estates?\b|propert|residential|living|homes\b")
SECTOR_WORD = {"68320": "property management", "68310": "estate agents", "68209": "lettings", "68201": "lettings",
               "agent": "block management"}
NOT_SITES = ("facebook.", "linkedin.", "instagram.", "twitter.", "x.com", "youtube.", "tiktok.", "pinterest.",
             "yell.com", "rightmove.", "zoopla.", "onthemarket.", "google.", "bing.", "yahoo.", "wikipedia.",
             "companieshouse", "company-information", "endole.", "opencorporates.", "companycheck.", "bizdb.",
             "companiesintheuk.", "find-and-update", "checkatrade.", "trustpilot.", "allagents.", "propertymark.",
             "tpos.co.uk", "theprs.co.uk", "gov.uk", "192.com", "cylex", "thomsonlocal.", "scoot.", "freeindex.",
             "bark.com", "houzz.", "glassdoor.", "indeed.", "dnb.com", "zoominfo.", "pomanda.", "northdata.",
             "companysearchesmadesimple.", "ukbusinessforums.", "streetcheck.", "getthedata.")
SCHEMA = """
CREATE TABLE IF NOT EXISTS claude_sites (
  key TEXT PRIMARY KEY,            -- agent:<key> | ico:<ref> | bulk:<company number>
  tier TEXT,
  name TEXT,
  query TEXT,
  results INTEGER,                 -- result URLs the search returned
  candidates TEXT,                 -- json: domains kept (in the result URLs), in the order tried
  picked TEXT,                     -- the model's pick (only used if it is in the result URLs)
  site TEXT,
  proof TEXT,
  firm_id INTEGER,
  outcome TEXT,                    -- no results | no candidate | not proved | added | known / duplicate | error ...
  cost_usd REAL,
  at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS claude_sites_at ON claude_sites(at);
"""


def ensure_table(db) -> None:
    db.executescript(SCHEMA)


def _cfg(ctx) -> dict:
    try:
        fin = ctx.limits.get("finder", default={}) or {}
        c = fin.get("claude_sites") if hasattr(fin, "get") else None
        return dict(c) if c else {}
    except Exception:                                    # noqa: BLE001
        return {}


def cap_usd(ctx) -> float:
    try:
        return max(0.0, float(_cfg(ctx).get("monthly_cap_usd", 0) or 0))
    except (TypeError, ValueError):
        return 0.0


def per_hour(ctx) -> int:
    try:
        return max(0, int(_cfg(ctx).get("per_hour", PER_HOUR_DEFAULT)))
    except (TypeError, ValueError):
        return PER_HOUR_DEFAULT


def enabled(ctx) -> bool:
    """On only with a monthly cap above 0 and the Anthropic API configured."""
    llm = getattr(ctx, "llm", None)
    return cap_usd(ctx) > 0 and bool(llm is not None and getattr(llm, "available", False)
                                     and getattr(llm, "provider", None) == "anthropic")


def _month_start() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-01 00:00:00")


def spent_usd(db) -> float:
    return float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND ts>=?", (PROVIDER, _month_start()),
                           0.0) or 0.0)


def rows_last_hour(db) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    return int(db.scalar("SELECT COUNT(*) FROM claude_sites WHERE at>=? AND outcome NOT LIKE 'skipped%'", (since,), 0)
               or 0)


def room(ctx) -> int:
    """Rows this run may still take: pacing (per hour) and the money left under the cap."""
    if not enabled(ctx):
        return 0
    ensure_table(ctx.db)
    left_usd = cap_usd(ctx) - spent_usd(ctx.db)
    by_money = int(left_usd // EST_ROW_USD) if left_usd > 0 else 0
    return max(0, min(PER_RUN_MAX, per_hour(ctx) - rows_last_hour(ctx.db), by_money))


# ---------------------------------------------------------------- the rows, best first (R1 round 8 section 2)
def _tried(key_sql: str, table: bool = True) -> str:
    """Not tried yet (table=False: no claude_sites table yet - the read-only measure never creates it)."""
    return f"NOT EXISTS (SELECT 1 FROM claude_sites t WHERE t.key = {key_sql})" if table else "1=1"


def _has(db, table: str) -> bool:
    return bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)))


def _bulk_sql(where: str, order: str, table: bool = True) -> str:
    return ("SELECT company_no, name, postcode, post_town, sic, segment, incorporated, area, score FROM ch_bulk "
            f"WHERE state='done' AND COALESCE(site,'')='' AND COALESCE(skipped,'')='' AND sic != '{chm.RMC}' "
            f"AND {where} AND {_tried("'bulk:' || company_no", table)} "
            "AND NOT EXISTS (SELECT 1 FROM firms f WHERE f.company_no = ch_bulk.company_no) "
            f"ORDER BY {order}")


INNER = ("EC", "WC", "E", "N", "NW", "SE", "SW", "W")
_YOUNG = "substr(CASE WHEN incorporated LIKE '__/__/____' THEN substr(incorporated,7,4) ELSE incorporated END,1,4)"
_SECT = "(" + " OR ".join(f"upper(name) LIKE '%{w}%'" for w in
                           ("LETTING", "BLOCK", "MANAGEMENT", "ESTATES", "PROPERT", "RESIDENTIAL", "LIVING",
                            "HOMES")) + ")"
_OUTER_FIRST = "(CASE WHEN area IN (" + ",".join(f"'{a}'" for a in INNER) + ") THEN 1 ELSE 0 END)"
BULK_TIERS = (
    ("T3 68310", "sic='68310'", "score DESC, company_no"),
    ("T3 68209 young", f"sic='68209' AND {_YOUNG} >= '2024'", "score DESC, company_no"),
    ("T4 68320 sector >=4", f"sic='68320' AND {_SECT} AND COALESCE(score,0) >= 4",
     f"({_YOUNG} >= '2024') DESC, {_OUTER_FIRST}, score DESC, company_no"),
    ("T5 finders", "(sic IN ('74909','70229','74902') OR sic LIKE '711%' OR sic LIKE '712%')",
     "score DESC, company_no"),
    ("T6 68320 sector", f"sic='68320' AND {_SECT} AND COALESCE(score,0) < 4",
     f"({_YOUNG} >= '2024') DESC, {_OUTER_FIRST}, score DESC, company_no"),
    ("T6 68201 young", f"sic='68201' AND {_YOUNG} >= '2024'", "score DESC, company_no"),
)


def _agent_rows(db, limit: int) -> list[dict]:
    if not _has(db, "ch_agents"):
        return []
    cols = {r["name"] for r in db.all("PRAGMA table_info(ch_agents)")}
    merged = "AND COALESCE(merged_into,'')='' " if "merged_into" in cols else ""
    out = []
    for a in db.all("SELECT key, label, blocks FROM ch_agents WHERE state='done' AND firm_id IS NULL "
                    f"AND COALESCE(site,'')='' AND blocks >= 3 {merged}AND {_tried("'agent:' || key")} "
                    "ORDER BY blocks DESC, key LIMIT ?", (limit * 3,)):
        try:
            from .agent_relink import not_agent
            if not_agent(a["label"] or ""):
                continue
        except Exception:                                # noqa: BLE001
            pass
        own = db.one("SELECT company_no, postcode, post_town FROM ch_bulk WHERE name_norm=? AND sic != ? "
                     "ORDER BY company_no LIMIT 1", (a["key"], chm.RMC)) if _has(db, "ch_bulk") else None
        pc, town = (own["postcode"], own["post_town"]) if own else (None, None)
        if not pc and _has(db, "ch_bulk"):            # the office where its block companies are registered care of it
            first = a["key"].split()[0]
            from .agents import akey, clean_label
            for r in db.all("SELECT care_of, postcode, post_town FROM ch_bulk WHERE sic=? AND care_of LIKE ? "
                            "AND COALESCE(postcode,'') != '' LIMIT 400", (chm.RMC, f"%{first}%")):
                if akey(clean_label(r["care_of"])) == a["key"]:
                    pc, town = r["postcode"], r["post_town"]
                    break
        out.append({"key": f"agent:{a['key']}", "tier": "T1 agents", "name": a["label"],
                    "company_no": own["company_no"] if own else None, "postcode": pc, "town": town, "sic": "agent",
                    "segment": "core", "ftype": f"managing agent ({a['blocks']} block companies care of it)",
                    "agent_key": a["key"]})
        if len(out) >= limit:
            break
    return out


def _ico_rows(db, limit: int) -> list[dict]:
    if not _has(db, "ico_orgs"):
        return []
    rows = db.all("SELECT ref, name, company_no, postcode FROM ico_orgs WHERE state='done' AND firm_id IS NULL AND "
                  "(result LIKE 'no website found (no site names the firm%' OR result LIKE 'no website found (time box%') "
                  f"AND {_tried("'ico:' || ref")} ORDER BY ref LIMIT ?", (limit,))
    out = []
    for r in rows:
        town = None
        if r["company_no"] and _has(db, "ch_bulk"):
            b = db.one("SELECT post_town FROM ch_bulk WHERE company_no=?", (norm_company_no(r["company_no"]),))
            town = b["post_town"] if b else None
        out.append({"key": f"ico:{r['ref']}", "tier": "T2 ICO", "name": r["name"], "company_no": r["company_no"],
                    "postcode": r["postcode"], "town": town or (r["postcode"] or "").split(" ")[0] or None,
                    "sic": None, "segment": None, "ftype": None, "ico_ref": r["ref"]})
    return out


def next_rows(ctx, limit: int) -> list[dict]:
    """Up to `limit` rows not tried yet, best tier first."""
    db = ctx.db
    ensure_table(db)
    out = _agent_rows(db, limit)
    if len(out) < limit:
        out += _ico_rows(db, limit - len(out))
    if len(out) < limit and _has(db, "ch_bulk"):
        from .guess import relevance
        for tier, where, order in BULK_TIERS:
            for r in db.all(_bulk_sql(where, order) + " LIMIT ?", ((limit - len(out)) * 4,)):
                if relevance(r["name"], r["sic"])[0] <= 0:
                    continue                             # SPVs, residents' companies, other trades: never a lead
                out.append({"key": f"bulk:{r['company_no']}", "tier": tier, "name": r["name"],
                            "company_no": r["company_no"], "postcode": r["postcode"], "town": r["post_town"],
                            "sic": r["sic"], "segment": r["segment"],
                            "ftype": chm.SIC.get(r["segment"], {}).get(r["sic"]) if r["segment"] else None})
                if len(out) >= limit:
                    return out
    return out[:limit]


# ---------------------------------------------------------------- one row
def query_for(row: dict) -> str:
    """'"exact company name" post town' (+ a sector word when the name has none)."""
    name = re.sub(r"\s+", " ", (row.get("name") or "").strip())
    q = f'"{name}"'
    if row.get("town"):
        q += f" {str(row['town']).title()}"
    if not SECTOR.search(name):
        word = SECTOR_WORD.get(str(row.get("sic") or ""), "property")
        q += f" {word}"
    return q


SYSTEM = ("You look up the official website of a UK company. Use the web search tool once, with the query given. "
          "Then answer with JSON only: {\"domain\": \"the company's own website domain, exactly as it appears in the "
          "search results\"} or {\"domain\": null}. Never give a domain that is not in the search results. "
          "Directories, social media, Companies House, review sites and other companies' websites are not its website.")


def _dom(url: str) -> str | None:
    host = (urlparse(url if "://" in (url or "") else f"https://{url or ''}").hostname or "").lower()
    host = host.removeprefix("www.")
    return registrable(host) if host and "." in host else None


def candidates(results: list[dict], picked: str | None) -> list[str]:
    """Domains from the search tool's result URLs only: the model's pick first if it is one of them, then the others
    in result order. Directories / social / registers / blocked sites never count."""
    doms: list[str] = []
    for r in results:
        d = _dom(r.get("url") or "")
        if not d or d in doms or site_blocked(d) or any(x in (urlparse(r.get("url") or "").hostname or "")
                                                        for x in NOT_SITES):
            continue
        doms.append(d)
    pick = _dom(picked or "") if picked else None
    if pick and pick in doms:
        doms.remove(pick)
        doms.insert(0, pick)
    return doms[:MAX_CANDIDATES]


def _in_area(pc: str | None) -> bool:
    from .guess import OUR_AREAS
    m = re.match(r"^\s*([A-Z]{1,2})\d", (pc or "").upper())
    return bool(m and m.group(1) in OUR_AREAS)


def prove(ctx, row: dict, cands: list[str]):
    """The first candidate the existing website proof ties to this company with hard proof -> guess.Guess or None."""
    from ..http import USER_AGENT
    from . import guess
    client = ctx.fetcher.client
    officers = None
    try:
        ob = guess.OfficerBudget(ctx)
        if ob.room and row.get("company_no"):
            officers = (lambda no=row["company_no"]: ob.postcodes(no))
    except Exception:                                    # noqa: BLE001 - officer proof is extra
        ob = None
    try:
        for d in cands:
            g = guess.guess(client, USER_AGENT, row["name"], row.get("company_no"), row.get("postcode"),
                            candidates_for=(lambda _n, d=d: [d]), officer_postcodes=officers)
            if not g.site or g.proof not in STRICT_PROOFS:
                continue
            if g.proof in ("postcode", "officer_postcode") and not _in_area(row.get("postcode")):
                continue                                 # proof by a postcode outside our area: not enough here
            if (g.hints or {}).get("captcha") or guess.trades_elsewhere(g.hints):
                continue
            return g
    finally:
        if ob is not None:
            try:
                ob.save()
            except Exception:                            # noqa: BLE001
                pass
    return None


def _record(db, row: dict, **kw) -> None:
    cols = {"key": row["key"], "tier": row["tier"], "name": row["name"], **kw}
    db.execute(f"INSERT OR REPLACE INTO claude_sites({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
               list(cols.values()))


def look_up(ctx, store: Store, row: dict) -> str:
    """One row: one search, candidates from the result URLs, the existing proof, Store.add. -> outcome."""
    from ..llm import web_search
    q = query_for(row)
    try:
        res = web_search(ctx.llm, SYSTEM, f"Company: {row['name']}\nTown: {row.get('town') or '-'}\n"
                                          f"Search query: {q}", spend_provider=PROVIDER, max_uses=1,
                         purpose=f"claude_sites {row['tier']}")
    except Exception as e:                               # noqa: BLE001 - one failed call: the row is tried later
        ctx.db.log_event("claude_sites_error", source=SOURCE, data={"key": row["key"], "error": str(e)[:120]})
        return "error"
    picked = None
    try:
        from ..llm import first_json_object
        obj = first_json_object(res["text"] or "")
        picked = (json.loads(obj).get("domain") or None) if obj else None
    except Exception:                                    # noqa: BLE001 - the pick is only an ordering hint
        picked = None
    cands = candidates(res["results"], str(picked) if picked else None)
    base = {"query": q, "results": len(res["results"]), "candidates": json.dumps(cands),
            "picked": str(picked)[:120] if picked else None, "cost_usd": round(res["cost_usd"], 5)}
    if not res["results"]:
        _record(ctx.db, row, **base, outcome="no results")
        return "no results"
    if not cands:
        _record(ctx.db, row, **base, outcome="no candidate")
        return "no candidate"
    g = prove(ctx, row, cands)
    if g is None:
        _record(ctx.db, row, **base, outcome="not proved")
        return "not proved"
    fid = store.add(name=row["name"], website=g.site, source=SOURCE, keyword=f"ws:{row['tier']}",
                    segment=row.get("segment"), firm_type=row.get("ftype"), area=row.get("town"),
                    postcode=row.get("postcode"), company_no=row.get("company_no"), hints=g.hints,
                    evidence={"proof": g.proof, "how": f"web search + {g.reason}", "query": q})
    site = g.site
    if row["key"].startswith("bulk:"):
        ctx.db.execute("UPDATE ch_bulk SET site=? WHERE company_no=?", (site, row["company_no"]))
    elif row.get("agent_key"):
        ctx.db.execute("UPDATE ch_agents SET site=?, firm_id=COALESCE(firm_id, ?) WHERE key=?",
                       (site, fid, row["agent_key"]))
    elif row.get("ico_ref") and fid:
        ctx.db.execute("UPDATE ico_orgs SET firm_id=? WHERE ref=? AND firm_id IS NULL", (fid, row["ico_ref"]))
    outcome = "added" if fid else "known / duplicate"
    _record(ctx.db, row, **base, site=site, proof=g.proof, firm_id=fid, outcome=outcome)
    return outcome


def run(ctx, store: Store | None = None) -> dict:
    """One paced run (job claude_sites). Off (cap 0 / no Anthropic key): returns at once, nothing spent."""
    n = room(ctx)
    out = {"rows": 0}
    if n <= 0 or getattr(ctx, "paused", False):
        return out
    store = store or Store(ctx)
    for row in next_rows(ctx, n):
        if room(ctx) <= 0:
            break
        res = look_up(ctx, store, row)
        out["rows"] += 1
        out[res] = out.get(res, 0) + 1
    if out["rows"]:
        ctx.db.log_event("claude_sites_run", source=SOURCE, data=out)
    return out


# ---------------------------------------------------------------- read-only measure
def measure(ctx, days: int = 30) -> list[str]:
    """Read-only: nothing is created or changed (no table yet -> nothing tried)."""
    db = ctx.db
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    lines = [f"Claude website finder: {'ON' if enabled(ctx) else 'OFF'} (cap ${cap_usd(ctx):.2f}/month, "
             f"{per_hour(ctx)} rows/hour); spent this month ${spent_usd(db):.2f} (provider {PROVIDER})",
             f"Last {days} days, by tier: tried / a candidate in the results (found) / proved / added / cost / per proved"]
    have = _has(db, "claude_sites")
    rows = db.all("SELECT tier, COUNT(*) n, SUM(outcome NOT IN ('no results','no candidate','error')) found, "
                  "SUM(site IS NOT NULL) proved, SUM(outcome='added') added, SUM(cost_usd) usd FROM claude_sites "
                  "WHERE at>=? GROUP BY tier ORDER BY tier", (since,)) if have else []
    tot = {"n": 0, "found": 0, "proved": 0, "added": 0, "usd": 0.0}
    for r in rows:
        n, found, proved = r["n"] or 0, r["found"] or 0, r["proved"] or 0
        usd = float(r["usd"] or 0)
        for k, v in (("n", n), ("found", found), ("proved", proved), ("added", r["added"] or 0), ("usd", usd)):
            tot[k] += v
        lines.append(f"  {r['tier']:<22} {n:>5} / {found:>5} ({_pct(found, n)}) / {proved:>4} ({_pct(proved, n)}) / "
                     f"{r['added'] or 0:>4} / ${usd:.2f} / {('$%.2f' % (usd / proved)) if proved else '-'}")
    lines.append(f"  {'all':<22} {tot['n']:>5} / {tot['found']:>5} ({_pct(tot['found'], tot['n'])}) / "
                 f"{tot['proved']:>4} ({_pct(tot['proved'], tot['n'])}) / {tot['added']:>4} / ${tot['usd']:.2f} / "
                 f"{('$%.2f' % (tot['usd'] / tot['proved'])) if tot['proved'] else '-'}")
    for o in (db.all("SELECT outcome, COUNT(*) n FROM claude_sites WHERE at>=? GROUP BY outcome ORDER BY n DESC",
                     (since,)) if have else []):
        lines.append(f"  outcome {o['outcome']}: {o['n']}")
    lines.append("Backlog (rows not tried yet, best first):")
    lines += [f"  {t}: {n}" for t, n in backlog(ctx).items()]
    return lines


def backlog(ctx) -> dict[str, int]:
    db = ctx.db
    have = _has(db, "claude_sites")
    out: dict[str, int] = {}
    if _has(db, "ch_agents"):
        cols = {r["name"] for r in db.all("PRAGMA table_info(ch_agents)")}
        merged = "AND COALESCE(merged_into,'')='' " if "merged_into" in cols else ""
        out["T1 agents"] = int(db.scalar(
            "SELECT COUNT(*) FROM ch_agents WHERE state='done' AND firm_id IS NULL AND COALESCE(site,'')='' AND "
            f"blocks >= 3 {merged}AND {_tried("'agent:' || key", have)}", (), 0) or 0)
    if _has(db, "ico_orgs"):
        out["T2 ICO"] = int(db.scalar(
            "SELECT COUNT(*) FROM ico_orgs WHERE state='done' AND firm_id IS NULL AND (result LIKE "
            "'no website found (no site names the firm%' OR result LIKE 'no website found (time box%') AND "
            f"{_tried("'ico:' || ref", have)}", (), 0) or 0)
    if _has(db, "ch_bulk"):
        for tier, where, order in BULK_TIERS:
            sql = _bulk_sql(where, order, have)
            out[tier] = int(db.scalar(f"SELECT COUNT(*) FROM ({sql})", (), 0) or 0)
    return out


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Claude website finder (read-only measure)")
    ap.add_argument("--measure", action="store_true", help="found / proved rates, cost and backlog (read-only)")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    print("\n".join(measure(ctx, a.days)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
