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
- A firm that already had a form from us (or one of Ray's own December forms) gets the email only
  forms.big_manager_email_gap_days (14) after the last form - not forms.rotation_days (7 since 16 Dec); rotation forms
  stop for it (send_gate).
- firms.big_blocks holds the count; the dashboard shows how many big managers are in the email lane.

Repair-portal users (Ray, 16 Dec 03:34: "Fixflo leads also take over to emails; don't spam them with forms, send
them email like block managers"): a verified firm tagged with a repair portal in email.portal_users_to_email
(default fixflo, dwellant; firm_portals, agent 5) goes to the same email lane with the same rules and the same
email. The only wording change: a firm that is not a block manager (firm type not block / estate / RMC-RTM /
leasehold management, and fewer than BLOCK_FIRM_MIN block companies care of it) is asked about "the properties
you manage" instead of "the blocks you manage" (manages_blocks()).

Law, accountancy and company-secretarial firms (pro_firms.py; lead 16 Dec, R3 round 7: #3305 'Arcadia Law Ltd') act
for block companies - registered office, company secretary - and never manage the blocks: their block count is 0
(no big-manager email lane, no big_blocks), and they are never 'block managers' for the wording.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from .potential import site_signals
from .pro_firms import firm_reason as pro_reason

SWEEP_PER_RUN = 200
PRO_MARGIN = 100                    # extra rows read per sweep: law / accountancy firms are skipped, not counted
PORTALS_DEFAULT = ("fixflo", "dwellant")
BLOCK_FIRM_MIN = 3                  # block companies care of a firm that make it a block manager for the wording
BLOCK_TYPE = re.compile(r"block|\brmc\b|\brtm\b|estate manag|leasehold|freehold|service charge", re.I)
GENERIC_LOCAL = re.compile(r"^(info|enquir|hello|office|admin|contact|mail|lettings?|property|management|reception|"
                           r"accounts?|team|help|support|sales)", re.I)


EMAIL_GAP_DEFAULT = 14


def email_gap_days(ctx) -> int:
    """Days after the last form before a big manager / portal user we reached only by forms gets its first email
    (forms.big_manager_email_gap_days; lead 16 Dec: 14). Not forms.rotation_days: Ray set that to 7 on 16 Dec, which
    would have cold-emailed the firms he formed on 8-9 Dec the next morning."""
    try:
        fl = ctx.limits.get("forms", default={}) or {}
        v = fl.get("big_manager_email_gap_days") if isinstance(fl, Mapping) else None
        return int(v) if v is not None and int(v) > 0 else EMAIL_GAP_DEFAULT
    except (TypeError, ValueError):
        return EMAIL_GAP_DEFAULT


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


def ch_blocks(db, firm, by_name: bool = True) -> int:
    """Block companies registered care of the firm at Companies House (ch_agents), by STRICT proof only (lead 16 Dec:
    a name-only / 'exact name' / 'name + area' link may stay as a hint but never routes a firm to the email lane, picks
    the 'blocks' wording or raises its priority): a link the strict matcher made, or the matcher proving it now
    (finder/agent_relink.line_blocks: company number, or exact name + the agent's office / registered postcode).
    by_name is kept for old callers and no longer matches by name."""
    if not _table(db, "ch_agents"):
        return 0
    try:
        if pro_reason(db, firm):          # a solicitor / accountant / secretarial firm is their office, not their agent
            return 0
        from leadbot.finder.agent_relink import line_blocks
        return line_blocks(db, firm)
    except Exception:          # noqa: BLE001 - a stub firm / an older database: no proof, no blocks
        return 0


def block_count(db, firm, text: str = "") -> tuple[int, str]:
    """(blocks it manages, where the number came from). (0, '') for a law / accountancy / secretarial firm."""
    try:
        if pro_reason(db, firm):
            return 0, ""
    except Exception:          # noqa: BLE001 - a stub firm: judged on its numbers
        pass
    ch = ch_blocks(db, firm)
    site = site_signals(text or "")["blocks"] if text else 0
    if ch >= site and ch:
        return ch, f"{ch} block companies registered care of it at Companies House"
    if site:
        return site, f"says it manages ~{site} blocks on its own site"
    return 0, ""


def is_big(ctx, firm) -> bool:
    """big_blocks >= the threshold; a firm put in the email lane before big_blocks was recorded (big_blocks NULL - live
    16 Dec: CRAIG SHEEHAN 32, Aspire 64, Mylako 17 Companies House blocks) uses its own Companies House count."""
    try:
        n = firm["big_blocks"]
    except (KeyError, IndexError, TypeError):
        n = None
    try:
        if pro_reason(ctx.db, firm):
            return False
        if n is None:
            n = ch_blocks(ctx.db, firm, by_name=False)
        return int(n or 0) >= min_blocks(ctx)
    except (KeyError, IndexError, TypeError, ValueError):
        return False


def lane_portals(ctx) -> tuple[str, ...]:
    """Repair portals whose users go to the email lane (email.portal_users_to_email; [] switches it off)."""
    try:
        v = ctx.limits.get("email", "portal_users_to_email", default=None)
    except Exception:          # noqa: BLE001
        v = None
    return tuple(PORTALS_DEFAULT if v is None else (str(p).lower() for p in v))


def portal_of(ctx, firm) -> str | None:
    """The repair portal (fixflo / dwellant) the firm is tagged with, if its users go to the email lane."""
    want = lane_portals(ctx)
    if not want or not _table(ctx.db, "firm_portals"):
        return None
    try:
        fid = firm["id"]
    except (KeyError, IndexError, TypeError):
        return None
    have = {r["portal"] for r in ctx.db.all("SELECT portal FROM firm_portals WHERE firm_id=?", (fid,))}
    return next((p for p in want if p in have), None)


def lane(ctx, firm) -> str | None:
    """Why the firm belongs in the email lane: 'big' (20+ blocks), 'fixflo' / 'dwellant' (portal user), or None.
    Callers check firm['channel'] == 'email' themselves."""
    if is_big(ctx, firm):
        return "big"
    try:
        return portal_of(ctx, firm)
    except Exception:          # noqa: BLE001 - no portal table: not a portal user
        return None


def lane_label(which: str | None) -> str:
    return "big block manager" if which == "big" else f"{(which or '').capitalize()} user" if which else ""


def manages_blocks(ctx, firm) -> bool:
    """Block manager for the wording ("the blocks you manage"): block / estate / RMC-RTM / leasehold firm type, or
    BLOCK_FIRM_MIN+ block companies care of it (Companies House, or the count the checker stored). Never a law /
    accountancy / company-secretarial firm."""
    try:
        if pro_reason(ctx.db, firm):
            return False
    except Exception:          # noqa: BLE001
        pass
    try:
        if BLOCK_TYPE.search(firm["firm_type"] or ""):
            return True
    except (KeyError, IndexError, TypeError):
        pass
    try:
        stored = int(firm["big_blocks"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        stored = 0
    return max(stored, ch_blocks(ctx.db, firm)) >= BLOCK_FIRM_MIN


def own_domain(email: str, domain: str | None) -> bool:
    if not email or "@" not in email or not domain:
        return False
    host = email.rsplit("@", 1)[1].lower().strip(".")
    dom = domain.lower().removeprefix("www.").strip(".")
    return host == dom or host.endswith("." + dom)


def route(ctx, firm, text: str, channel: str, sendable: list, domain: str | None) -> tuple[str, int, str]:
    """(channel, blocks, why) for the checker: a big manager or a Fixflo / Dwellant user with an own-domain sendable
    address -> 'email'."""
    n, why = block_count(ctx.db, firm, text)
    if channel not in ("form", "assist", "ray") or not any(own_domain(c["email"], domain) for c in sendable):
        return channel, n, why
    if n >= min_blocks(ctx):
        return "email", n, f"big block manager ({why}): email instead of forms"
    try:
        portal = portal_of(ctx, firm)
    except Exception:          # noqa: BLE001
        portal = None
    if portal:
        return "email", n, f"uses {portal.capitalize()} (repair portal): email instead of forms"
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
        from leadbot.finder.agent_relink import ensure_link_col, flag_links, strict_sql
        ensure_link_col(db)                    # lead 16 Dec: only a STRICT link moves a firm to the email lane
        try:
            flag_links(ctx)                    # once: old links judged before anything reads link_how
        except Exception:                      # noqa: BLE001
            pass
        rows = db.all(
            f"SELECT f.*, a.blocks AS ch_n FROM firms f JOIN ch_agents a ON a.firm_id=f.id AND {strict_sql('a')} "
            "WHERE f.status IN ('verified','contacted') AND COALESCE(f.channel,'') IN ('form','assist','ray') "
            "AND a.blocks >= ? AND COALESCE(f.big_blocks, 0) < ? "
            "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN "
            "  ('bounce','ooo','autoack','newsletter')) ORDER BY a.blocks DESC LIMIT ?",
            (need, need, int(limit) + PRO_MARGIN))
    for f in rows:
        if pro_reason(db, f):              # their registered office / secretary, not their managing agent: left alone
            out["pro_firm"] = out.get("pro_firm", 0) + 1
            continue
        if out["looked"] >= limit:
            break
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
    want = lane_portals(ctx)
    if want and _table(db, "firm_portals") and out["looked"] < limit:        # Ray 03:34: Fixflo / Dwellant users too
        ph = ",".join("?" * len(want))
        rows = db.all(
            "SELECT f.*, MIN(p.portal) AS portal FROM firms f JOIN firm_portals p ON p.firm_id=f.id "
            f"WHERE p.portal IN ({ph}) AND f.status IN ('verified','contacted') "
            "AND COALESCE(f.channel,'') IN ('form','assist','ray') "
            "AND NOT EXISTS (SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN "
            "  ('bounce','ooo','autoack','newsletter')) "
            "AND NOT EXISTS (SELECT 1 FROM events e WHERE e.firm_id=f.id AND e.type='portal_user_no_address') "
            "GROUP BY f.id ORDER BY f.score DESC, f.id LIMIT ?", (*want, int(limit) - out["looked"]))
        for f in rows:
            out["looked"] += 1
            contacts = db.all("SELECT * FROM contacts WHERE firm_id=?", (f["id"],))
            ok = [c for c in contacts if own_domain(c["email"], f["domain"]) and contact_sendable(ctx, c)]
            if not ok:
                out["no_address"] += 1          # logged once so the sweep doesn't look at it every 30 minutes
                db.log_event("portal_user_no_address", f["id"], "checker", {"portal": f["portal"]})
                continue
            db.execute("UPDATE firms SET channel='email', updated_at=datetime('now') WHERE id=?", (f["id"],))
            db.log_event("portal_user_to_email", f["id"], "checker",
                         {"portal": f["portal"], "from": f["channel"], "address": ok[0]["email"].split("@")[0] + "@…"})
            out["moved"] += 1
            out["portal_moved"] = out.get("portal_moved", 0) + 1
    return out


def portal_lane_count(db, need: int = 20, portals=PORTALS_DEFAULT) -> int:
    """Fixflo / Dwellant users in the email lane that aren't big block managers (dashboard; no double count)."""
    try:
        if not _table(db, "firm_portals") or not portals:
            return 0
        ph = ",".join("?" * len(portals))
        return int(db.scalar(
            "SELECT COUNT(DISTINCT f.id) FROM firms f JOIN firm_portals p ON p.firm_id=f.id "
            f"WHERE p.portal IN ({ph}) AND f.channel='email' AND f.status IN ('verified','contacted') "
            "AND COALESCE(f.big_blocks,0) < ?", (*portals, int(need)), default=0) or 0)
    except Exception:          # noqa: BLE001
        return 0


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
