"""Per-lead "job potential" (IMP2d, 16 Dec; Ray 02:58: "it's about the lead, not the category of lead").

Every verified firm gets a score 0-1 and its top reasons, judged on its OWN signals whatever its label:
  scale      how much property it manages or owns: blocks / homes / units it says it manages on its own site, and the
             residents' block companies (RMC/RTM) registered care of it at Companies House (ch_agents, agent 6)
  outsource  whether it hands repairs to outside contractors: a Fixflo / Dwellant repair portal (agent 5's tags),
             "approved contractors", "report a repair", maintenance-request pages; a firm that only talks about its
             own in-house maintenance team scores lower
  activity   agent 6's still-alive verdict (recent filings, dated news / listings, a named team ...)
  size       offices / branches it names, and the size of its last accounts at Companies House
  closeness  how near it is (the checker's London + about an hour closeness)
  engaged    its form already sent an automatic reply (the form works and reaches someone)
A law / accountancy / company-secretarial firm (pro_firms.py) gets no blocks: neither its site's count nor the block
companies care of it (lead 16 Dec, R3 round 7).
potential = 0.35 scale + 0.25 outsource + 0.15 activity + 0.10 size + 0.15 closeness (+0.05 engaged), 0..1.

Stored on firms.potential / firms.potential_why ("manages ~40 blocks · uses Fixflo for repairs · active: filed at
Companies House (Oct 2026)"). It decides nothing on its own: queue_factor() is the hook for the queue order (IMP1's
priority.py), and the dashboard shows the reasons. Nothing here fetches a web page: the checker passes the site it has
just read, and the backfill reads the page cache only.

Read-only report:  python -m leadbot.checker.potential --report [--top 25]   (allowlisted for live diagnostics)
"""
from __future__ import annotations

import argparse
import json
import math
import re

WEIGHTS = {"scale": 0.35, "outsource": 0.25, "activity": 0.15, "size": 0.10, "closeness": 0.15}
ENGAGED_BONUS = 0.05
BACKFILL_PER_RUN = 300
BLOCK_UNITS = 20                  # a managed block counts as about 20 homes when sizing a portfolio

_NUM = r"(\d{1,3}(?:,\d{3})+|\d{1,6})\s*\+?"
_MANAGE = r"(?:manag\w*|look(?:s|ing)? after|portfolio|under management|responsible for|oversee\w*|look after)"
BLOCKS_RE = re.compile(_NUM + r"\s+(?:residential\s+|managed\s+|private\s+)?(?:blocks?(?:\s+of\s+flats)?|developments?|"
                       r"estates|buildings|schemes)\b", re.I)
UNITS_RE = re.compile(_NUM + r"\s+(?:residential\s+|managed\s+|rental\s+|let\s+)?(?:units|homes|properties|apartments|"
                      r"flats|leaseholders?|households|tenancies|dwellings)\b", re.I)
NOT_A_PORTFOLIO = re.compile(r"(?i)\b(?:bed(?:room)?s?|for sale|to let|pcm|per month|£|sq\s?ft|minutes?|years?|miles?|"
                             r"reviews?|stars?|offices?|staff)\b")
OUTSOURCE_RE = re.compile(
    r"(?i)approved\s+(?:contractors?|suppliers?|trades(?:people|men)?)|contractor\s+(?:panel|list|network)|"
    r"(?:become|join)\s+(?:an?\s+|our\s+)?(?:approved\s+)?(?:contractor|supplier)|supplier\s+registration|"
    r"report\s+(?:a|your)\s+(?:repair|maintenance|defect|fault)|(?:maintenance|repair)\s+(?:request|reporting)|"
    r"repairs?\s+line|out[\s-]of[\s-]hours\s+(?:emergenc|repair)")
INHOUSE_RE = re.compile(r"(?i)(?:our\s+(?:own\s+)?|in[\s-]house\s+)(?:maintenance|repairs?)\s+(?:team|department|staff)")
OFFICES_RE = re.compile(r"(?i)\b(\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
                        r"(?:local\s+|london\s+|high[\s-]street\s+)?(?:offices|branches)\b")
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "eleven": 11, "twelve": 12}
ACCOUNTS_SIZE = {"full": 0.9, "group": 1.0, "medium": 0.9, "small": 0.6, "total-exemption-full": 0.5,
                 "total-exemption-small": 0.45, "unaudited-abridged": 0.45, "audit-exemption-subsidiary": 0.6,
                 "micro-entity": 0.3, "dormant": 0.1}
PORTALS = {"fixflo": "uses Fixflo for repairs", "dwellant": "uses Dwellant for repairs"}


def _int(s: str) -> int:
    s = s.lower().replace(",", "")
    return int(s) if s.isdigit() else WORDS.get(s, 0)


def _counts(rx: re.Pattern, text: str, cap: int) -> int:
    """The largest plausible count matched by rx that sits next to a 'manage / portfolio' word."""
    best = 0
    for m in rx.finditer(text):
        n = _int(m.group(1))
        if n < 2 or n > cap or 1900 <= n <= 2100:
            continue
        around = text[max(0, m.start() - 70): m.end() + 70]
        if not re.search(_MANAGE, around, re.I) or NOT_A_PORTFOLIO.search(text[m.end(): m.end() + 12]):
            continue
        best = max(best, n)
    return best


def site_signals(text: str) -> dict:
    """What a firm's own pages say: managed blocks / homes, outside contractors or an in-house team, offices."""
    text = " ".join((text or "").split())
    offices = max((_int(m.group(1)) for m in OFFICES_RE.finditer(text)), default=0)
    return {"blocks": _counts(BLOCKS_RE, text, 5000), "units": _counts(UNITS_RE, text, 200000),
            "outsource": bool(OUTSOURCE_RE.search(text)), "inhouse": bool(INHOUSE_RE.search(text)),
            "offices": offices if 2 <= offices <= 60 else 0}


def _ch_blocks(db, firm_id) -> int:
    try:
        if not db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_agents'"):
            return 0
        from leadbot.finder.agent_relink import strict_link_blocks     # lead 16 Dec: strict links only
        return strict_link_blocks(db, firm_id)
    except Exception:          # noqa: BLE001 - an older database: no record, no points
        return 0


def _pro_firm(db, firm_id, ev: dict | None = None) -> bool:
    """A law / accountancy / company-secretarial firm (pro_firms.py): its site's 'N developments' and the block
    companies care of it are the RMCs it acts for, not blocks it manages."""
    try:
        from .pro_firms import pro_reason, sics_of
        f = db.one("SELECT id, name, firm_type, company_no FROM firms WHERE id=?", (firm_id,))
        if f is None:
            return False
        ch = ((ev or {}).get("activity") or {}).get("ch") or {}
        sics = [str(x) for x in (ch.get("sic") or [])] if isinstance(ch, dict) else []
        return bool(pro_reason(f["name"], (ev or {}).get("firm_type") or f["firm_type"], sics + sics_of(db, f)))
    except Exception:          # noqa: BLE001 - a stub / older database: judged on its numbers
        return False


def _portals(db, firm_id, site_portals: dict | None = None) -> list[str]:
    out = {p for p in (site_portals or {})}
    try:
        out |= {r["portal"] for r in db.all("SELECT portal FROM firm_portals WHERE firm_id=?", (firm_id,))}
    except Exception:          # noqa: BLE001 - no firm_portals table yet
        pass
    return sorted(p for p in out if p in PORTALS)


def _engaged(db, firm_id) -> bool:
    try:
        return db.one("SELECT 1 FROM replies WHERE firm_id=? AND category='autoack' LIMIT 1", (firm_id,)) is not None
    except Exception:          # noqa: BLE001
        return False


def score(db, firm_id, text: str, ev: dict | None = None, site_portals: dict | None = None) -> tuple[float, list[str]]:
    """(potential 0..1, reasons best first) from the firm's page text, its check evidence and stored records."""
    ev = ev or {}
    s = site_signals(text)
    parts, reasons = {}, []
    # scale
    ch_blocks = _ch_blocks(db, firm_id)
    if (ch_blocks or s["blocks"]) and _pro_firm(db, firm_id, ev):    # lead 16 Dec (R3 round 7, 'Arcadia Law Ltd'):
        ch_blocks, s["blocks"] = 0, 0                                # a law / accountancy firm manages no blocks
    units = max(s["units"], s["blocks"] * BLOCK_UNITS, ch_blocks * BLOCK_UNITS)
    parts["scale"] = min(1.0, math.log10(units) / 3.3) if units >= 2 else 0.3
    if ch_blocks >= 2:
        reasons.append((parts["scale"] + 0.1, f"{ch_blocks} residents' block companies registered care of it"))
    if s["blocks"] >= 2:
        reasons.append((parts["scale"], f"manages ~{s['blocks']:,} blocks/developments"))
    elif s["units"] >= 2:
        reasons.append((parts["scale"], f"manages ~{s['units']:,} homes/units"))
    # outsource
    ports = _portals(db, firm_id, site_portals)
    if ports:
        parts["outsource"] = 1.0
        reasons.append((1.05, PORTALS[ports[0]]))
    elif s["outsource"]:
        parts["outsource"] = 0.75
        reasons.append((0.7, "repair reporting / approved contractors on its site"))
    elif s["inhouse"]:
        parts["outsource"] = 0.4
        reasons.append((0.2, "mentions its own maintenance team"))
    else:
        parts["outsource"] = 0.5
    # activity (agent 6)
    act = ev.get("activity") or {}
    parts["activity"] = float(act.get("factor", 1.0 if act.get("signs") else 0.7))
    if act.get("signs"):
        reasons.append((0.5, "active: " + str(act["signs"][0])))
    elif act.get("reason"):
        reasons.append((0.1, str(act["reason"])[:70]))
    # size
    acct = str(((act.get("ch") or {}) if isinstance(act.get("ch"), dict) else {}).get("last_accounts_type") or
               ev.get("last_accounts_type") or "").lower()
    size = ACCOUNTS_SIZE.get(acct, 0.4)
    if s["offices"] >= 2:
        size = max(size, 0.7 if s["offices"] < 5 else 0.9)
        reasons.append((0.4 + s["offices"] / 50, f"{s['offices']} offices/branches"))
    if acct in ("full", "group", "medium"):
        reasons.append((0.45, f"{acct} accounts at Companies House"))
    parts["size"] = size
    # closeness
    try:
        parts["closeness"] = float(ev.get("closeness")) if ev.get("closeness") is not None else 0.7
    except (TypeError, ValueError):
        parts["closeness"] = 0.7
    p = sum(WEIGHTS[k] * max(0.0, min(1.0, parts[k])) for k in WEIGHTS)
    if _engaged(db, firm_id):
        p += ENGAGED_BONUS
        reasons.append((0.3, "its form sent an automatic reply"))
    reasons.sort(key=lambda r: -r[0])
    return round(max(0.0, min(1.0, p)), 3), [r for _, r in reasons[:3]]


def queue_factor(potential) -> float:
    """Multiplier for queue ordering (IMP1's priority.py): 0.7 (weak lead) .. 1.3 (strong); 1.0 when not scored."""
    try:
        return 0.7 + 0.6 * max(0.0, min(1.0, float(potential)))
    except (TypeError, ValueError):
        return 1.0


def ensure_columns(db) -> None:
    have = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    if "potential" not in have:
        db.execute("ALTER TABLE firms ADD COLUMN potential REAL")
    if "potential_why" not in have:
        db.execute("ALTER TABLE firms ADD COLUMN potential_why TEXT")


def store(ctx, firm_id, site=None, ev: dict | None = None) -> tuple[float, list[str]] | None:
    """Score a firm just verified by the checker (the site it read) and save it. Never raises."""
    try:
        ensure_columns(ctx.db)
        text = (getattr(site, "text", "") or "") + " " + (getattr(site, "strong", "") or "")
        p, why = score(ctx.db, firm_id, text, ev, getattr(site, "portals", None))
        ctx.db.execute("UPDATE firms SET potential=?, potential_why=? WHERE id=?", (p, " · ".join(why), firm_id))
        return p, why
    except Exception:          # noqa: BLE001 - a score must never stop a check
        return None


def _cached_text(ctx, urls: list[str]) -> str:
    """Visible text of pages already in the fetcher's cache (no network)."""
    fetcher = getattr(ctx, "fetcher", None)
    if fetcher is None or not hasattr(fetcher, "_cache_path"):
        return ""
    out = []
    from bs4 import BeautifulSoup
    for u in urls[:6]:
        try:
            cp = fetcher._cache_path(u)
            if not cp.exists():
                continue
            html = json.loads(cp.read_text()).get("text") or ""
            out.append(BeautifulSoup(html, "lxml").get_text(" ", strip=True)[:60000])
        except Exception:      # noqa: BLE001 - a broken cache file is skipped
            continue
    return "\n".join(out)


def backfill(ctx, limit: int = BACKFILL_PER_RUN) -> dict:
    """Score verified / contacted firms that have no score yet, from their last check evidence and the page cache."""
    db = ctx.db
    ensure_columns(db)
    done = 0
    rows = db.all("SELECT id FROM firms WHERE status IN ('verified','contacted') AND potential IS NULL "
                  "ORDER BY id DESC LIMIT ?", (int(limit),))
    for r in rows:
        ev = {}
        try:
            e = db.one("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC LIMIT 1",
                       (r["id"],))
            ev = json.loads(e["data"]) if e and e["data"] else {}
        except Exception:      # noqa: BLE001
            ev = {}
        text = _cached_text(ctx, list(ev.get("pages") or []))
        p, why = score(db, r["id"], text, ev)
        db.execute("UPDATE firms SET potential=?, potential_why=? WHERE id=?", (p, " · ".join(why), r["id"]))
        done += 1
    return {"scored": done}


def report(ctx, top: int = 25) -> str:
    """Read-only (no schema change, nothing written)."""
    db = ctx.db
    if "potential" not in {r["name"] for r in db.all("PRAGMA table_info(firms)")}:
        return "Job potential: not scored yet (this version adds firms.potential on its first start)"
    rows = db.all("SELECT name, segment, firm_type, potential, potential_why, status FROM firms "
                  "WHERE status IN ('verified','contacted') AND potential IS NOT NULL ORDER BY potential DESC LIMIT ?",
                  (int(top),))
    n = db.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('verified','contacted') AND potential IS NOT NULL", (), 0)
    todo = db.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('verified','contacted') AND potential IS NULL", (), 0)
    bands = db.all("SELECT CASE WHEN potential>=0.7 THEN 'strong (0.7+)' WHEN potential>=0.5 THEN 'good (0.5-0.7)' "
                   "ELSE 'weak (<0.5)' END AS band, COUNT(*) AS n FROM firms WHERE status IN ('verified','contacted') "
                   "AND potential IS NOT NULL GROUP BY band ORDER BY band")
    lines = [f"Job potential: {n} leads scored, {todo} still to score",
             "  " + " · ".join(f"{b['band']}: {b['n']}" for b in bands), "", "Best leads:"]
    for r in rows:
        lines.append(f"  {r['potential']:.2f}  {r['name'][:40]:40}  [{r['firm_type'] or r['segment'] or '?'}]  "
                     f"{r['potential_why'] or ''}")
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Per-lead job potential (read-only report)")
    ap.add_argument("--report", action="store_true", help="print the best leads and their reasons (default)")
    ap.add_argument("--top", type=int, default=25)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), top=max(1, min(a.top, 100))))


if __name__ == "__main__":
    main()
