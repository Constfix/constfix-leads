"""Who gets today's cold emails, in order, and why (ENH2, 16 Dec; read-only).

    python -m leadbot.outreach_mail.send_order --report [--n 40] [--left 20] [--no-mx]

Walks the email queue exactly as send_due does (sender.candidates: follow-ups, Ray's form firms after 30 days, then
big block managers + Fixflo / Dwellant users and new firms as ONE list by client_fit - closeness to Ray's paying
clients, outreach_mail/client_fit.py - then job potential x the checker's score), picks each
firm's address the way the lane does (contact rank + contact_sendable + the address rules' send-time checks, DNS MX
only), applies sales@'s generic-inbox share (email.sales_mailbox.max_generic_share of today's cap), and prints:
  - the first N that would be emailed, with the group, rank, job potential (and its reasons), blocks, portal, address;
  - firms skipped on the way (held address, generic share used up);
  - the best `left` firms NOT reached today (by the same rank), so Ray can see what waits;
  - near-duplicates among the first N (same name, domain twin, company number or phone).
Nothing is written (read-only database, no events, no kv).
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict


def _rank(f) -> float:
    pot = f["potential"] if f["potential"] is not None else 0.5
    base = f["check_score"] if f["check_score"] is not None else (f["score"] or 0)
    return round(float(pot) * min(float(base or 0), 1.0), 3)


def _group(ctx, ids_big: set, fid: int, kind: str) -> str:
    if kind == "followup":
        return "follow-up"
    return "big manager / Fixflo-Dwellant" if fid in ids_big else "new"


def report(ctx, n: int = 40, left: int = 20, mx: bool = True) -> str:
    from leadbot.checker.check import base_sendable
    from leadbot.checker.rules import place_names
    from leadbot.outreach_mail.address_rules import domain_of, no_retry_domains, send_hold, twin_key
    from leadbot.outreach_mail.common import contact_rank, sentlike
    from leadbot.outreach_mail.sender import _big_managers_due, candidates
    db = ctx.db
    queue = candidates(ctx, 3000)
    st = sentlike(ctx)
    from leadbot.outreach_mail.common import day_bounds, today
    big_ids = {r["id"] for r in _big_managers_due(ctx, st, day_bounds(today(ctx))[0], 3000)}
    try:
        places = place_names(ctx)
    except Exception:                                            # noqa: BLE001
        places = ()
    from leadbot.outreach_mail import client_fit as cf
    try:
        from leadbot.checker.big_managers import min_blocks
        big_min = min_blocks(ctx)
    except Exception:                                            # noqa: BLE001
        big_min = 20
    fit_facts = cf.facts(ctx, [fid for fid, _ in queue])

    def fit_of(fid):
        return cf.score(fit_facts[fid], big_min) if fid in fit_facts else (0.0, [])
    share = float(ctx.limits.get("email", "sales_mailbox", "max_generic_share", default=0.34) or 0.34)
    generic_room = int(n * share)
    nr = no_retry_domains(db)
    mx_cache: dict[str, bool | None] = {}

    def mx_of(d):
        if not mx:
            return True
        if d not in mx_cache:
            from leadbot.outreach_mail.address_rules import MX_LOOKUP
            mx_cache[d] = MX_LOOKUP(d)
        return mx_cache[d]

    picked, skipped, rest = [], defaultdict(list), []
    generic_used = 0
    for fid, kind in queue:
        f = db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None:
            continue
        cs = sorted(db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0", (fid,)),
                    key=lambda r: (contact_rank(r, places), r["id"]))
        c, why = None, None
        for x in cs:
            if not base_sendable(ctx, x):
                continue
            why = send_hold(ctx, x, f, mx=mx_of(domain_of(x["email"])), no_retry=nr)
            if why is None:
                c = x
                break
        row = {"f": f, "kind": kind, "c": c, "rank": _rank(f), "group": _group(ctx, big_ids, fid, kind),
               "fit": fit_of(fid)}
        if c is None:
            skipped["no address passes (" + re.sub(r"\(.*", "", why or "none sendable").strip() + ")"].append(row)
            continue
        if len(picked) >= n:
            rest.append(row)
            continue
        if c["is_generic"] and generic_used >= generic_room:
            skipped["generic inbox share used up today (tries again tomorrow)"].append(row)
            rest.append(row)
            continue
        generic_used += bool(c["is_generic"])
        picked.append(row)

    def line(i, r):
        f, c = r["f"], r["c"]
        portal = db.scalar("SELECT group_concat(portal) FROM firm_portals WHERE firm_id=?", (f["id"],)) \
            if db.one("SELECT 1 FROM sqlite_master WHERE name='firm_portals'") else None
        why = (f["potential_why"] or "")[:70] if "potential_why" in f.keys() else ""
        fit, parts = r["fit"]
        return (f"  {i:2}. #{f['id']} {(f['name'] or '')[:34]} ({f['domain']}) - {r['group']}; fit {fit:g}"
                f"{' (' + ', '.join(parts) + ')' if parts else ''}; rank {r['rank']} "
                f"(potential {f['potential'] if f['potential'] is not None else '?'}, checker "
                f"{round(f['check_score'] if f['check_score'] is not None else (f['score'] or 0), 2)})"
                + (f"; {f['big_blocks']} blocks" if f["big_blocks"] else "") + (f"; {portal}" if portal else "")
                + f"; to {c['email']}{' (general inbox)' if c['is_generic'] else ''}" + (f" | {why}" if why else ""))

    out = [f"Today's cold emails in send order (first {n}; generic-inbox share {generic_room}; read-only)"]
    out += [line(i + 1, r) for i, r in enumerate(picked)]
    firsts = [r["fit"][0] for r in picked if r["kind"] == "first"]
    if firsts:
        out.append(f"  client_fit of these first emails: average {sum(firsts) / len(firsts):.2f}, "
                   f"block / estate managers {sum(1 for r in picked if 'block / estate manager' in r['fit'][1])}")
    out.append("Skipped on the way:")
    for k, rs in sorted(skipped.items(), key=lambda kv: -len(kv[1])):
        out.append(f"  {len(rs):4}  {k}: " + ", ".join(f"#{r['f']['id']} {(r['f']['name'] or '')[:24]}" for r in rs[:6]))
    best_left = sorted(rest, key=lambda r: (-r["fit"][0], -r["rank"]))[:left]
    out.append(f"Best {left} NOT reached today (same order):")
    out += [line(i + 1, r) for i, r in enumerate(best_left)]
    dup = defaultdict(list)
    for r in picked:
        f = r["f"]
        dup[("domain", twin_key(f["domain"]))].append(f["id"])
        if f["company_no"]:
            dup[("company", f["company_no"])].append(f["id"])
        nm = re.sub(r"[^a-z]", "", re.sub(r"(?i)\b(ltd|limited|llp|the|and|property|properties|management|estates?|"
                                          r"lettings?|services|group)\b", "", f["name"] or "").lower())
        if len(nm) >= 5:
            dup[("name", nm)].append(f["id"])
        for ph in re.findall(r"\d{9,}", f["phones"] or ""):
            dup[("phone", ph)].append(f["id"])
    d = {k: v for k, v in dup.items() if len(set(v)) > 1}
    out.append("Near-duplicates among them: " + ("; ".join(f"{k[0]} {k[1]}: {sorted(set(v))}" for k, v in d.items())
                                                 if d else "none"))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.outreach_mail.send_order")
    ap.add_argument("--report", action="store_true", help="read-only (the default)")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--left", type=int, default=20)
    ap.add_argument("--no-mx", action="store_true")
    a = ap.parse_args(argv)
    from leadbot.outreach_mail.address_rules import _ro_ctx
    print(report(_ro_ctx(), n=min(max(a.n, 1), 200), left=min(max(a.left, 0), 50), mx=not a.no_mx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
