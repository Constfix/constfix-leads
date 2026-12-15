"""Big block managers go to the email lane (Ray, 16 Dec 03:12-03:14).

Ray: "the ones controlling that many blocks, take them over to email instead, with a professional email with a good
signature ... automatically send them emails ... send emails to them from 8am till 12pm and wait for next day and keep
going like this; such leads need emails."

- A verified firm that manages at least email.big_manager_min_blocks (20) blocks is routed to the EMAIL lane instead
  of contact forms, when it has a sendable address on its own domain (published on its own site, working MX, not
  suppressed, corporate only - the usual contact rules). Without such an address it stays a form lead.
- Block count = the larger of: residents' / RTM block companies registered care of it at Companies House
  (finder/agents.py keeps them in ch_agents) and the blocks it says it manages on its own site (checker/potential.py).
  Homes / units alone don't count.
- Firms already in the queue are moved by sweep() (job 'big_managers', every 30 min, at most SWEEP_PER_RUN a run).
- A firm that already had a form from us (or one of Ray's own December forms) gets the email only when the 14-day
  form rotation would have given it the next form (forms.rotation_days); rotation forms stop for it (send_gate).
- firms.big_blocks holds the count; the dashboard shows how many big managers are in the email lane.
"""
from __future__ import annotations

import re

from .potential import site_signals

SWEEP_PER_RUN = 200
GENERIC_LOCAL = re.compile(r"^(info|enquir|hello|office|admin|contact|mail|lettings?|property|management|reception|"
                           r"accounts?|team|help|support|sales)", re.I)


def min_blocks(ctx) -> int:
    try:
        return int(ctx.limits.get("email", "big_manager_min_blocks", default=20) or 20)
    except Exception:          # noqa: BLE001 - an old config: the default
        return 20


def ensure_columns(db) -> None:
    have = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    if "big_blocks" not in have:
        db.execute("ALTER TABLE firms ADD COLUMN big_blocks INTEGER")


def _table(db, name: str) -> bool:
    return bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def ch_blocks(db, firm) -> int:
    """Block companies registered care of the firm at Companies House (ch_agents), by firm id, else by name key."""
    if not _table(db, "ch_agents"):
        return 0
    try:
        fid = firm["id"]
    except (KeyError, IndexError, TypeError):
        fid = None
    best = 0
    if fid:
        r = db.one("SELECT MAX(blocks) AS b FROM ch_agents WHERE firm_id=?", (fid,))
        best = int((r["b"] if r else 0) or 0)
    if not best:
        try:
            from leadbot.finder.store import Store, name_tokens
            name = firm["name"] or ""
            if Store.norm_name(name) is not None:            # plain names ('J Smith Ltd') are shared by many firms
                r = db.one("SELECT MAX(blocks) AS b FROM ch_agents WHERE key=?", (" ".join(name_tokens(name)),))
                best = int((r["b"] if r else 0) or 0)
        except Exception:          # noqa: BLE001 - no name index: firm id only
            pass
    return best


def block_count(db, firm, text: str = "") -> tuple[int, str]:
    """(blocks it manages, where the number came from)."""
    ch = ch_blocks(db, firm)
    site = site_signals(text or "")["blocks"] if text else 0
    if ch >= site and ch:
        return ch, f"{ch} block companies registered care of it at Companies House"
    if site:
        return site, f"says it manages ~{site} blocks on its own site"
    return 0, ""


def is_big(ctx, firm) -> bool:
    try:
        return int(firm["big_blocks"] or 0) >= min_blocks(ctx)
    except (KeyError, IndexError, TypeError, ValueError):
        return False


def own_domain(email: str, domain: str | None) -> bool:
    if not email or "@" not in email or not domain:
        return False
    host = email.rsplit("@", 1)[1].lower().strip(".")
    dom = domain.lower().removeprefix("www.").strip(".")
    return host == dom or host.endswith("." + dom)


def route(ctx, firm, text: str, channel: str, sendable: list, domain: str | None) -> tuple[str, int, str]:
    """(channel, blocks, why) for the checker: a big manager with an own-domain sendable address -> 'email'."""
    n, why = block_count(ctx.db, firm, text)
    if n >= min_blocks(ctx) and channel in ("form", "assist", "ray") and \
            any(own_domain(c["email"], domain) for c in sendable):
        return "email", n, f"big block manager ({why}): email instead of forms"
    return channel, n, why


def sweep(ctx, limit: int = SWEEP_PER_RUN) -> dict:
    """Move verified / contacted form-lane firms that manage >= min_blocks blocks to the email lane (when they have a
    sendable own-domain address), and record big_blocks. Never touches firms that replied, Ray's outcomes or DNC."""
    from . import contact_sendable
    db = ctx.db
    ensure_columns(db)
    need = min_blocks(ctx)
    out = {"looked": 0, "moved": 0, "no_address": 0}
    if not _table(db, "ch_agents"):
        rows = []
    else:
        rows = db.all(
            "SELECT f.*, a.blocks AS ch_n FROM firms f JOIN ch_agents a ON a.firm_id=f.id "
            "WHERE f.status IN ('verified','contacted') AND COALESCE(f.channel,'') IN ('form','assist','ray') "
            "AND a.blocks >= ? AND COALESCE(f.big_blocks, 0) < ? "
            "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN "
            "  ('bounce','ooo','autoack','newsletter')) ORDER BY a.blocks DESC LIMIT ?", (need, need, int(limit)))
    for f in rows:
        out["looked"] += 1
        n = int(f["ch_n"] or 0)
        contacts = db.all("SELECT * FROM contacts WHERE firm_id=?", (f["id"],))
        ok = [c for c in contacts if own_domain(c["email"], f["domain"]) and contact_sendable(ctx, c)]
        db.execute("UPDATE firms SET big_blocks=? WHERE id=?", (n, f["id"]))
        if not ok:
            out["no_address"] += 1
            continue
        db.execute("UPDATE firms SET channel='email', updated_at=datetime('now') WHERE id=?", (f["id"],))
        db.log_event("big_manager_to_email", f["id"], "checker",
                     {"blocks": n, "from": f["channel"], "address": ok[0]["email"].split("@")[0] + "@…"})
        out["moved"] += 1
    return out


def lane_count(db, need: int = 20) -> int:
    """Big block managers currently in the email lane (dashboard)."""
    try:
        have = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
        if "big_blocks" not in have:
            return 0
        return int(db.scalar("SELECT COUNT(*) FROM firms WHERE channel='email' AND status IN ('verified','contacted') "
                             "AND COALESCE(big_blocks,0) >= ?", (int(need),), default=0) or 0)
    except Exception:          # noqa: BLE001
        return 0


def main(argv=None) -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Big block managers -> email lane (read-only report by default).")
    ap.add_argument("--report", action="store_true")
    ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    ensure_columns(ctx.db)
    need = min_blocks(ctx)
    rows = ctx.db.all("SELECT name, domain, channel, status, big_blocks FROM firms WHERE COALESCE(big_blocks,0) >= ? "
                      "ORDER BY big_blocks DESC LIMIT 40", (need,))
    print(f"Big block managers (>= {need} blocks): {len(rows)} shown; in the email lane: {lane_count(ctx.db, need)}")
    for r in rows:
        print(f"  {r['big_blocks']:>4}  {r['channel'] or '-':6} {r['status']:10} {r['name']} ({r['domain']})")


if __name__ == "__main__":
    main()
