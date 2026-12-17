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
- a school on the Department for Education's register (source 'schools', finder/schools.py: an open independent
  school, or an academy when that switch is on, whose website the register itself gives) -> operators.
record_segment() is used only when the site itself says nothing; every other check still runs after it (firm types
that never hire contractors such as sales-only agents, competitor, chain / group, large landlord, area, PECR,
do-not-contact, CAPTCHA).

sweep(): past "no target segment fit" rejects that have such a record go back to the checker ONCE per firm (kv
segrec:<id>), with the segment and firm type from the record. Nightly from job_hygiene (at most DAILY a night),
or by hand:  python -m leadbot.checker.records [--apply] [--limit N]   (no --apply = dry run, nothing changed)
"""
from __future__ import annotations

import json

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


NAME_HINT_TYPE = "property firm (a same-name agent runs block companies)"


def _agent_proved(db, firm, row) -> bool:
    """The ch_agents row is this firm by STRICT proof: a strict link (link_how), or agent_relink's matcher proving it
    now (company number, exact name + the agent's office / registered postcode)."""
    try:
        from leadbot.finder.agent_relink import is_strict_how, strict_how_for
        fid = _get(firm, "id")
        if fid and row["firm_id"] == fid and is_strict_how(row["link_how"] if "link_how" in row.keys() else None):
            return True
        return strict_how_for(db, firm, row["key"]) is not None
    except Exception:          # noqa: BLE001 - unprovable: a hint
        return False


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
    if source == "schools":                  # SOURCES 17 Dec: the register's own website for an open school
        ft = _get(firm, "firm_type") or "independent school (DfE register)"
        return "operators", ft, "on the Department for Education's register of schools (Get Information about Schools)"
    if source == "directory:tpo" and (TPO_WORDS.search(name) or TPO_WORDS.search(_get(firm, "keyword") or "")):
        return "core", "letting / managing agent (TPO member)", "Property Ombudsman member with a management name"
    distinct = Store.norm_name(name) is not None          # plain names ('J Smith Ltd') are shared by many firms
    if _table(db, "ch_agents"):
        row = db.one("SELECT * FROM ch_agents WHERE firm_id=? AND blocks>0", (fid,)) if fid else None
        if row is None and distinct:
            row = db.one("SELECT * FROM ch_agents WHERE key=? AND blocks>0", (" ".join(name_tokens(name)),))
        if row is not None:
            n = int(row["blocks"])
            noun = f"{n} block compan{'y' if n == 1 else 'ies'}"
            if _agent_proved(db, firm, row):
                return ("core", "managing agent (block companies registered care of it)",
                        f"{noun} registered care of it at Companies House")
            # lead 16 Dec: a name-only match stays a hint (the segment), but its firm type never earns the
            # block-manager priority boost (rules.BLOCK_MANAGER matches 'managing agent')
            return ("core", NAME_HINT_TYPE, f"{noun} registered care of a same-name agent at Companies House "
                                            "(name only: a hint, no block-manager boost)")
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
            return ("core", SIC_LABEL,
                    f"Companies House: {row['name']} is registered as SIC {row['sic']} (property management)")
    return None


# BLOCKB R8 (research R2 round 3, live 16 Dec): ~90 firms were verified ONLY on this label - their own site showed no
# target type - among them Thames Water Property Services, BooBoo Plant Hire, serviced-office and parking firms,
# ~55 of them in the next week's email lane. The SIC code alone no longer makes a firm a target: the checker goes on
# to the landlord rule and the AI segment instead; the send gate refuses a firm verified that way; and those firms are
# checked once more (requeue_sic_only). The other records (TPI / FIA / TPO membership, block companies care of it)
# still decide.
SIC_LABEL = "property / block management (SIC 68320)"
SIC_ONLY_KV = "sic_only:"


def sic_only(rec) -> bool:
    """A record_segment() answer that is only the SIC code."""
    return bool(rec) and rec[1] == SIC_LABEL


def verified_on_sic_only(db, firm_id: int) -> str | None:
    """The firm's latest 'verified' event says its segment came from the SIC record alone -> that record, else None."""
    r = db.one("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC LIMIT 1", (firm_id,))
    try:
        d = json.loads(r["data"] or "{}") if r else {}
    except ValueError:
        return None
    rec = str(d.get("segment_record") or "")
    if d.get("segment_from") == "record" and rec.startswith("Companies House:") and "SIC" in rec:
        return rec
    return None


def requeue_sic_only(ctx, limit: int = 100) -> int:
    """Verified firms nobody has engaged with, verified on the SIC record alone: back to the checker once ('found',
    kv sic_only:<id>, event sic_only_recheck with what it was). The checker judges them by their own site and the AI
    segment; nothing is deleted."""
    from .activity import _NOT_ENGAGED
    db = ctx.db
    n = 0
    for f in db.all(f"SELECT f.id, f.segment, f.firm_type, f.channel, f.score FROM firms f WHERE f.status='verified' "
                    f"AND f.firm_type=? AND {_NOT_ENGAGED} AND NOT EXISTS (SELECT 1 FROM kv k WHERE "
                    f"k.key='{SIC_ONLY_KV}'||f.id) ORDER BY f.id", (SIC_LABEL,)):
        if n >= limit:
            break
        rec = verified_on_sic_only(db, f["id"])
        db.kv_set(f"{SIC_ONLY_KV}{f['id']}", "checked" if rec else "not sic-only")
        if not rec:
            continue
        cur = db.execute("UPDATE firms SET status='found', updated_at=datetime('now') WHERE id=? AND status='verified'",
                         (f["id"],))
        if cur.rowcount:
            db.log_event("sic_only_recheck", f["id"], "checker",
                         {"was": {"segment": f["segment"], "firm_type": f["firm_type"], "channel": f["channel"],
                                  "score": f["score"]}, "record": rec[:160]})
            n += 1
    return n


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
        if rec and not sic_only(rec):                    # BLOCKB R8: the SIC code alone is not a target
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
