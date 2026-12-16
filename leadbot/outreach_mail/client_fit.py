"""How close a firm is to Ray's paying clients - the email lane's first order key (BLOCKB P1, research R2 round 2 Q1).

Ray's own cold emails worked for one profile: small independent block / estate managers (GPPM, Barosa, XL Property,
Mayfords ... 47 of 762 recipients wrote back). The email queue was ordered by job potential x the checker's score,
with Fixflo / Dwellant users and big managers always first - two of tomorrow's first five had checker scores 0.0 and
0.34, and only 1 of the day's 20 was a block manager. client_fit(f), about -3 .. 6, from data the bot already holds:

  +2    block / estate manager: its firm type (never the SIC default label '... (SIC 68320)') says block / RMC / RTM /
        leasehold / estate management / managing agent; or 3+ residents' block companies care of it (ch_agents); or
        big_blocks >= 3; or its potential reasons name blocks / developments / block companies
  +1    repair route: 'repair reporting / approved contractors' on its site, or a Fixflo / Dwellant portal
  +1    incorporated 2015-2022 (Ray's clients: 2018-21); +0.5 if 2023 or later; 0 older / unknown
  +0.5  SIC 68320 on its Companies House record (bulk table or the keyword it was found by)
  +0.5  a redress-scheme member source (TPO, TPI, Property Redress Scheme)
  +1    Ray's big group: big_blocks >= email.big_manager_min_blocks, or a Fixflo / Dwellant user
  -2    a firm type that is not property-side at all (probate solicitor, EPC assessor ...); an empty type is neutral
  -1    the checker's own score under 0.3
A law, accountancy or company-secretarial firm (checker/pro_firms.py: its name / type words, or SIC 69101 / 69102 /
69201 / 69202 / 82990 + secretarial words) never gets the block-manager +2 or the big-group point from block counts
(lead 16 Dec, R3 round 7: #3305 'Arcadia Law Ltd' at fit 3 as 'managing agent', 'manages ~9 blocks/developments');
it keeps the rest of its fit.
Ordering only: the same groups, gates, caps, wording and Ray's one-third general-inbox share.
"""
from __future__ import annotations

import json
import re

from leadbot.checker.pro_firms import pro_reason

BLOCK_TYPE = re.compile(r"(?i)block|\brmc\b|\brtm\b|leasehold|estate manag|^\s*managing agent")
SIC_LABEL = re.compile(r"\(SIC \d{5}\)\s*$")
PROPERTY_SIDE = re.compile(r"(?i)letting|propert|block|estate|managing|housing|rmc|leasehold|hmo|tmo|residents|"
                           r"almshouse|co-?op")
BLOCKS_WHY = re.compile(r"(?i)blocks/developments|block companies")
REPAIR_WHY = re.compile(r"(?i)repair reporting|approved contractors")
REDRESS_SOURCES = ("directory:tpo", "directory:tpi", "directory:prs", "member_search:prs")
SIC_KEYWORD = re.compile(r"(?:sic|bulk):68320\b")
PORTALS = ("fixflo", "dwellant")


def _year(s: str | None) -> int | None:
    m = re.search(r"(\d{4})-\d{2}-\d{2}|\d{1,2}/\d{1,2}/(\d{4})", s or "")
    return int(m.group(1) or m.group(2)) if m else None


def _table(db, name: str) -> bool:
    return db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)) is not None


def facts(ctx, ids: list[int]) -> dict[int, dict]:
    """The stored facts client_fit reads, for many firms at once (a handful of queries, not one per firm)."""
    db = ctx.db
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    out: dict[int, dict] = {}
    cols = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    pick = ["id", "firm_type", "source", "keyword", "company_no", "check_score", "score"] + \
        [c for c in ("name", "potential_why", "big_blocks") if c in cols]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ",".join("?" * len(part))
        for r in db.all(f"SELECT {', '.join(pick)} FROM firms WHERE id IN ({q})", part):
            out[r["id"]] = {k: r[k] for k in pick} | {"ch_blocks": 0, "portals": set(), "year": None, "sic68320": False,
                                                      "sics": []}
        if _table(db, "ch_agents") and "link_how" in {c["name"] for c in db.all("PRAGMA table_info(ch_agents)")}:
            from leadbot.finder.agent_relink import strict_sql          # lead 16 Dec: strict links only
            for r in db.all(f"SELECT firm_id, MAX(blocks) b FROM ch_agents a WHERE firm_id IN ({q}) AND "
                            f"{strict_sql('a')} GROUP BY firm_id", part):
                if r["firm_id"] in out:
                    out[r["firm_id"]]["ch_blocks"] = int(r["b"] or 0)
        if _table(db, "firm_portals"):
            for r in db.all(f"SELECT firm_id, portal FROM firm_portals WHERE firm_id IN ({q})", part):
                if r["firm_id"] in out:
                    out[r["firm_id"]]["portals"].add(str(r["portal"]).lower())
        for r in db.all(f"SELECT e.firm_id, e.data FROM events e JOIN (SELECT firm_id, MAX(id) mid FROM events WHERE "
                        f"type='verified' AND firm_id IN ({q}) GROUP BY firm_id) v ON v.mid=e.id", part):
            try:
                ch = ((json.loads(r["data"] or "{}").get("activity") or {}).get("ch") or {})
                out[r["firm_id"]]["year"] = _year(ch.get("created")) if isinstance(ch, dict) else None
                if isinstance(ch, dict) and isinstance(ch.get("sic"), list):
                    out[r["firm_id"]]["sics"] += [str(x) for x in ch["sic"] if x]
            except (ValueError, AttributeError):
                pass
    if _table(db, "ch_bulk"):
        nos = {f["company_no"]: fid for fid, f in out.items() if f.get("company_no")}
        keys = list(nos)
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            for r in db.all(f"SELECT company_no, sic, incorporated FROM ch_bulk WHERE company_no IN "
                            f"({','.join('?' * len(part))})", part):
                f = out[nos[r["company_no"]]]
                f["sic68320"] = f["sic68320"] or r["sic"] == "68320"
                if r["sic"]:
                    f["sics"].append(str(r["sic"]))
                if f["year"] is None:
                    f["year"] = _year(r["incorporated"])
    for f in out.values():
        f["sic68320"] = f["sic68320"] or bool(SIC_KEYWORD.search(f.get("keyword") or ""))
    return out


def score(f: dict, big_min: int = 20) -> tuple[float, list[str]]:
    """(client_fit, the parts that counted) for one firm's facts (see facts())."""
    parts: list[tuple[float, str]] = []
    ftype = (f.get("firm_type") or "").strip()
    why = f.get("potential_why") or ""
    big = int(f.get("big_blocks") or 0)
    portal = bool(set(f.get("portals") or ()) & set(PORTALS))
    pro = pro_reason(f.get("name"), ftype, f.get("sics"))       # law / accountancy / secretarial: no block credit
    if pro:
        big = 0
        parts.append((0, f"not a block manager ({pro})"))
    elif ((ftype and BLOCK_TYPE.search(ftype) and not SIC_LABEL.search(ftype)) or int(f.get("ch_blocks") or 0) >= 3
            or big >= 3 or BLOCKS_WHY.search(why)):
        parts.append((2, "block / estate manager"))
    if REPAIR_WHY.search(why) or portal:
        parts.append((1, "repair route"))
    y = f.get("year")
    if y and 2015 <= y <= 2022:
        parts.append((1, f"incorporated {y}"))
    elif y and y >= 2023:
        parts.append((0.5, f"incorporated {y}"))
    if f.get("sic68320"):
        parts.append((0.5, "SIC 68320"))
    if (f.get("source") or "") in REDRESS_SOURCES:
        parts.append((0.5, "redress scheme member"))
    if big >= big_min or portal:
        parts.append((1, "Ray's big group"))
    if ftype and not PROPERTY_SIDE.search(ftype):
        parts.append((-2, "not a property firm type"))
    base = f.get("check_score") if f.get("check_score") is not None else f.get("score")
    if float(base or 0) < 0.3:
        parts.append((-1, "weak check"))
    return round(sum(p for p, _ in parts), 2), [w for _, w in parts]


def email_rank(f: dict, potential: float | None) -> float:
    base = f.get("check_score") if f.get("check_score") is not None else f.get("score")
    pot = 0.5 if potential is None else float(potential)
    return round(pot * min(float(base or 0), 1.0), 4)


def order(ctx, ids: list[int]) -> list[int]:
    """ids sorted by client_fit, then the old EMAIL_RANK (job potential x checker score), then id."""
    try:
        from leadbot.checker.big_managers import min_blocks
        big_min = min_blocks(ctx)
    except Exception:                                    # noqa: BLE001
        big_min = 20
    fx = facts(ctx, ids)
    pot = {r["id"]: r["potential"] for r in _potentials(ctx, ids)}
    key = {i: (score(fx[i], big_min)[0], email_rank(fx[i], pot.get(i))) for i in ids if i in fx}
    return sorted((i for i in ids if i in key), key=lambda i: (-key[i][0], -key[i][1], i))


def _potentials(ctx, ids: list[int]) -> list:
    if "potential" not in {r["name"] for r in ctx.db.all("PRAGMA table_info(firms)")}:
        return []
    out = []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out += ctx.db.all(f"SELECT id, potential FROM firms WHERE id IN ({','.join('?' * len(part))})", part)
    return out
