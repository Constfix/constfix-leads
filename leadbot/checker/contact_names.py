"""Stored contacts re-checked nightly with the role-word rule (B4, 16 Dec; R2 round 5).

Live: #335 Mylako's only address valuations@mylako.com was stored with first name 'Valuations', so it ranked as a
named person and a repairs pitch was due to go into a valuations inbox. Today a first name is stored only when it is a
real person's (checker/check._store -> rules.person_first_name), but rows stored before keep theirs.

Nightly (job 'contact_names'): every stored first name is judged again with rules.person_first_name. One that is a
role / department / place word ('Valuations', 'Sales', 'Newhomes', 'Tottenham') is MOVED to contacts.first_name_was
and first_name is cleared - never deleted, the old value stays on the row and in the event 'contact_name_cleared';
`--undo` puts every moved name back. Whether an address is a valuations / sales / new-homes / careers / accounts
inbox is decided at send time (outreach_mail/address_rules: held; common.contact_rank: last), so nothing else is
stored for that.

Read-only report: python -m leadbot.checker.contact_names --report [--examples 20]
"""
from __future__ import annotations

import argparse
import sys

from . import rules

EVENT = "contact_name_cleared"


def ensure_column(db) -> None:
    if "first_name_was" not in {r["name"] for r in db.all("PRAGMA table_info(contacts)")}:
        db.execute("ALTER TABLE contacts ADD COLUMN first_name_was TEXT")   # a role word once stored as a first name


def bad_names(db, places=()) -> list:
    """Contacts whose stored first name is not a real person's: [(row, why)]."""
    out = []
    for c in db.all("SELECT id, firm_id, email, first_name FROM contacts WHERE first_name IS NOT NULL "
                    "AND TRIM(first_name) != ''"):
        if not rules.person_first_name(c["first_name"], c["email"], places):
            out.append(c)
    return out


def recheck(ctx) -> dict:
    """Move role / department / place words out of contacts.first_name (to first_name_was). Never deletes."""
    ensure_column(ctx.db)
    places = rules.place_names(ctx)
    rows = bad_names(ctx.db, places)
    with ctx.db.transaction():
        for c in rows:
            ctx.db.execute("UPDATE contacts SET first_name_was=first_name, first_name=NULL WHERE id=? "
                           "AND first_name=?", (c["id"], c["first_name"]))
            ctx.db.log_event(EVENT, c["firm_id"], "checker", {"contact_id": c["id"], "email": c["email"],
                                                             "was": c["first_name"]})
    out = {"cleared": len(rows)}
    if rows:
        ctx.db.log_event("contact_names_run", data=out)
    return out


def undo(ctx) -> int:
    """Put every moved name back (first_name_was -> first_name)."""
    ensure_column(ctx.db)
    cur = ctx.db.execute("UPDATE contacts SET first_name=first_name_was, first_name_was=NULL "
                         "WHERE first_name_was IS NOT NULL AND (first_name IS NULL OR first_name='')")
    return cur.rowcount or 0


def wrong_department_only(db) -> list:
    """Verified / contacted firms whose every live address is a valuations / sales / new-homes / careers / accounts
    inbox: held from cold email until a general or management address is found."""
    firms: dict[int, list] = {}
    for c in db.all("SELECT c.firm_id, c.email, f.name FROM contacts c JOIN firms f ON f.id=c.firm_id "
                    "WHERE c.dead=0 AND f.status IN ('verified','contacted')"):
        firms.setdefault(c["firm_id"], []).append((c["email"], c["name"]))
    return [(fid, cs[0][1], [e for e, _ in cs]) for fid, cs in sorted(firms.items())
            if cs and all(rules.wrong_department(e) for e, _ in cs)]


def report(db, places=(), examples: int = 20) -> str:
    bad = bad_names(db, places)
    lines = [f"Stored first names that are not a person's (cleared tonight, kept in first_name_was): {len(bad)}"]
    for c in bad[:examples]:
        lines.append(f"  #{c['firm_id']} {c['email']}: '{c['first_name']}'")
    try:
        moved = db.scalar("SELECT COUNT(*) FROM contacts WHERE first_name_was IS NOT NULL", default=0)
        lines.append(f"Already moved aside (first_name_was): {moved}")
    except Exception:                                            # noqa: BLE001 - column not made yet
        lines.append("Already moved aside (first_name_was): 0 (not run yet)")
    only = wrong_department_only(db)
    lines.append(f"Firms whose only addresses are valuations / sales / new-homes / careers / accounts inboxes (held "
                 f"from cold email): {len(only)}")
    for fid, name, emails in only[:examples]:
        lines.append(f"  #{fid} {(name or '')[:40]}: {', '.join(emails)[:120]}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.contact_names",
                                 description="Role words stored as first names (read-only report).")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--examples", type=int, default=20)
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    print(report(db, examples=max(1, min(a.examples, 60))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
