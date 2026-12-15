"""Read-only: rank managing agents by how many block companies (RMC / RTM, SIC 98000) are registered care of them.

Every residents' management company and right-to-manage company has a registered office, and most use their managing
agent's office ("c/o Acme Block Management, ..."). The Companies House bulk file the finder already loads (table
ch_bulk, rows with sic 98000 keep the care-of name) therefore tells us, for free, roughly how many blocks each agent
runs, and which agents picked up NEW blocks lately (RTM/RMC companies incorporated in the last N days, care of them).

Bigger agents = more repair work; agents with new blocks = they are looking for contractors now. The output is a
ranking only: it changes nothing, contacts nobody and holds no personal data (company names only).

    python -m leadbot.tools.agent_size [--top 40] [--new-days 120] [--area london] [--db PATH]
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

RMC = "98000"
_SUFFIX = re.compile(r"\b(?:ltd|limited|llp|plc|the|company|co)\b")
_NOT_AGENT = re.compile(r"(?i)\b(?:accountants?|accountancy|solicitors?|llp\s+solicitors|chartered accountants|"
                        r"secretarial|company secretar|formations?|registered office services|virtual office)\b")


def norm(name: str | None) -> str:
    s = re.sub(r"[^a-z0-9& ]+", " ", (name or "").lower()).replace("&", " and ")
    return " ".join(_SUFFIX.sub(" ", s).split())


def _firm_index(db) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        rows = db.all("SELECT id, name, domain, status, channel FROM firms")
    except Exception:
        return out
    for r in rows:
        k = norm(r["name"])
        if k and (k not in out or (r["status"] or "") in ("contacted", "verified", "replied")):
            out[k] = {"id": r["id"], "domain": r["domain"], "status": r["status"], "channel": r["channel"]}
    return out


def rank(db, *, today: date | None = None, new_days: int = 120, area: str | None = None, top: int = 40) -> list[dict]:
    """[{agent, blocks, new_blocks, latest, areas, firm}] sorted by new blocks, then total blocks."""
    today = today or date.today()
    since = (today - timedelta(days=new_days)).isoformat()
    sql = "SELECT care_of, area, incorporated FROM ch_bulk WHERE sic=? AND care_of IS NOT NULL AND care_of != ''"
    params: list = [RMC]
    if area:
        sql += " AND lower(COALESCE(area,'')) LIKE ?"
        params.append(f"%{area.lower()}%")
    agg: dict[str, dict] = defaultdict(lambda: {"names": defaultdict(int), "blocks": 0, "new": 0, "latest": "",
                                                "areas": defaultdict(int)})
    for r in db.all(sql, params):
        name = (r["care_of"] or "").strip()
        if not name or _NOT_AGENT.search(name):
            continue
        k = norm(name)
        if not k:
            continue
        a = agg[k]
        a["names"][name] += 1
        a["blocks"] += 1
        inc = (r["incorporated"] or "")[:10]
        if inc >= since:
            a["new"] += 1
        a["latest"] = max(a["latest"], inc)
        if r["area"]:
            a["areas"][r["area"]] += 1
    firms = _firm_index(db)
    out = []
    for k, a in agg.items():
        label = max(a["names"].items(), key=lambda kv: kv[1])[0]
        out.append({"agent": label, "key": k, "blocks": a["blocks"], "new_blocks": a["new"], "latest": a["latest"],
                    "areas": [x for x, _ in sorted(a["areas"].items(), key=lambda kv: -kv[1])[:3]],
                    "firm": firms.get(k)})
    out.sort(key=lambda x: (-x["new_blocks"], -x["blocks"], x["agent"]))
    return out[:top]


def render(rows: list[dict], new_days: int) -> str:
    if not rows:
        return "No block companies with a care-of name in ch_bulk yet (has the bulk file been loaded?)."
    lines = [f"MANAGING AGENTS BY BLOCKS (RMC/RTM companies care of them) · new = incorporated in the last {new_days} days",
             f"{'new':>4} {'blocks':>6}  agent  [areas]  -> in our list?"]
    for r in rows:
        f = r["firm"]
        where = f"{f['status']}/{f['channel']} {f['domain'] or ''}".strip() if f else "NOT in firms yet"
        lines.append(f"{r['new_blocks']:>4} {r['blocks']:>6}  {r['agent'][:48]}  [{', '.join(r['areas'])}]  -> {where}")
    missing = sum(1 for r in rows if not r["firm"])
    lines.append(f"{missing} of {len(rows)} agents here are not in the firms table yet (add them first: biggest, newest)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.agent_size",
                                 description="Read-only: managing agents ranked by the block companies care of them.")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--new-days", type=int, default=120)
    ap.add_argument("--area", help="only rows whose area contains this text (e.g. london)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    print(render(rank(db, new_days=a.new_days, area=a.area, top=a.top), a.new_days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
