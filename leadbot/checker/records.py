"""Segment from official records (agent 6, idea #5 in docs/IDEAS_ROUND3.md).

The checker rejects a firm "no target segment fit" when its own pages don't show a target type. Small agents' sites
are often thin, but some firms are a target type on an official record:
- block companies (residents' management / RTM, SIC 98000) registered care of the firm at Companies House: the firm
  manages blocks (finder/agents.py keeps the count in ch_agents) -> core;
- the firm's company in our Companies House bulk table with SIC 68320 (management of real estate on a fee or contract
  basis) -> core. (UK SIC 2007 has no 68322; 68320 is the only fee-basis management code.);
- a member of The Property Institute (directory:tpi; all block / estate managers) -> core;
- a member of The Property Ombudsman (directory:tpo) whose listing name says management / lettings / block -> core
  (TPO also lists sales-only estate agents, so the listing must say it);
- a Fire Industry Association member (directory:fia) -> finders.
record_segment() is used only when the site itself says nothing; every other check still runs after it (firm types
that never hire contractors such as sales-only agents, competitor, chain / group, large landlord, area, PECR,
do-not-contact, CAPTCHA).

sweep(): past "no target segment fit" rejects that have such a record go back to the checker ONCE per firm (kv
segrec:<id>), with the segment and firm type from the record. Nightly from job_hygiene (at most DAILY a night),
or by hand:  python -m leadbot.checker.records [--apply] [--limit N]   (no --apply = dry run, nothing changed)
"""
from __future__ import annotations

import argparse
import re
import sys

from ..finder.store import Store, name_tokens

SEGMENT_REJECT = "no target segment fit (site doesn't show a target type)"
MGMT_SIC = {"68320"}
TPO_WORDS = re.compile(r"(?i)\b(block|management|managing|lettings?|lets|residential|leasehold|estate management)\b")
DAILY = 500


def _get(firm, key):
    try:
        return firm[key]
    except (KeyError, IndexError, TypeError):
        return getattr(firm, key, None)


def _table(db, name: str) -> bool:
    return db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)) is not None


def enabled(ctx) -> bool:
    from . import fixflags
    return bool(fixflags.ON.get("segment_record", True))


def record_segment(ctx, firm) -> tuple[str, str, str] | None:
    """(segment, firm_type, why) from an official record, or None."""
    db = ctx.db
    source = (_get(firm, "source") or "")
    name = _get(firm, "name") or ""
    fid = _get(firm, "id")
    if source == "directory:tpi":
        return "core", "block / estate manager (TPI member)", "member of The Property Institute"
    if source == "directory:fia":
        return "finders", "fire risk assessment company (FIA member)", "member of the Fire Industry Association"
    if source == "directory:tpo" and (TPO_WORDS.search(name) or TPO_WORDS.search(_get(firm, "keyword") or "")):
        return "core", "letting / managing agent (TPO member)", "Property Ombudsman member with a management name"
    distinct = Store.norm_name(name) is not None          # plain names ('J Smith Ltd') are shared by many firms
    if _table(db, "ch_agents"):
        row = db.one("SELECT label, blocks FROM ch_agents WHERE firm_id=? AND blocks>0", (fid,)) if fid else None
        if row is None and distinct:
            row = db.one("SELECT label, blocks FROM ch_agents WHERE key=? AND blocks>0",
                         (" ".join(name_tokens(name)),))
        if row is not None:
            n = int(row["blocks"])
            return ("core", "managing agent (block companies registered care of it)",
                    f"{n} block compan{'y' if n == 1 else 'ies'} registered care of it at Companies House")
    if _table(db, "ch_bulk"):
        no = (_get(firm, "company_no") or "").strip().upper()
        row = None
        if no:
            row = db.one("SELECT sic, name FROM ch_bulk WHERE company_no=?", (no,))
        elif distinct:
            pc = (_get(firm, "postcode") or "").upper()
            area = re.match(r"^\s*([A-Z]{1,2})\d", pc)
            q = "SELECT sic, name FROM ch_bulk WHERE name_norm=?" + (" AND area=?" if area else "")
            row = db.one(q + " LIMIT 1", (" ".join(name_tokens(name)), *( [area.group(1)] if area else [])))
        if row is not None and row["sic"] in MGMT_SIC:
            return ("core", "property / block management (SIC 68320)",
                    f"Companies House: {row['name']} is registered as SIC {row['sic']} (property management)")
    return None


def candidates(ctx, limit: int | None = None) -> list[dict]:
    db = ctx.db
    rows = db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason=? ORDER BY COALESCE(score,0) DESC, id",
                  (SEGMENT_REJECT,))
    done = {r["key"] for r in db.all("SELECT key FROM kv WHERE key LIKE 'segrec:%'")}
    out = []
    for r in rows:
        if f"segrec:{r['id']}" in done:
            continue
        rec = record_segment(ctx, r)
        if rec:
            out.append({"id": r["id"], "name": r["name"], "domain": r["domain"], "segment": rec[0],
                        "firm_type": rec[1], "why": rec[2]})
            if limit is not None and len(out) >= limit:
                break
    return out


def sweep(ctx, apply: bool = False, limit: int | None = DAILY) -> dict:
    """Past segment rejects with an official record -> back to 'found' (once per firm), segment from the record."""
    if not enabled(ctx):
        return {"enabled": False}
    todo = candidates(ctx, limit)
    out = {"apply": apply, "found": len(todo), "requeued": 0,
           "sample": [f"{c['name']} ({c['domain']}): {c['why']}" for c in todo[:10]]}
    if not apply:
        return out
    for c in todo:
        cur = ctx.db.execute(
            "UPDATE firms SET status='found', segment=?, firm_type=?, updated_at=datetime('now') "
            "WHERE id=? AND status='rejected' AND reject_reason=?", (c["segment"], c["firm_type"], c["id"],
                                                                      SEGMENT_REJECT))
        ctx.db.kv_set(f"segrec:{c['id']}", "1")
        if cur.rowcount:
            out["requeued"] += 1
            ctx.db.log_event("segment_record_requeued", c["id"], "checker", {"why": c["why"], "segment": c["segment"]})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.records",
                                 description="Past 'no target segment fit' rejects that an official record shows are a "
                                             "target type. Dry run unless --apply.")
    ap.add_argument("--apply", action="store_true", help="put them back to the checker (once per firm)")
    ap.add_argument("--limit", type=int, default=None, help="at most this many firms")
    a = ap.parse_args(argv)
    from ..context import build_context
    res = sweep(build_context(), apply=a.apply, limit=a.limit)
    print(f"{'Requeued' if a.apply else 'Would requeue'}: {res.get('requeued') if a.apply else res.get('found')} "
          f"firm(s) rejected 'no target segment fit' that an official record shows are a target type")
    for s in res.get("sample", []):
        print("  " + s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
