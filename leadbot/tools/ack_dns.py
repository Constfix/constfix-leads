"""Could the sites we sent forms to even get an automatic reply through to us? A read-only DNS look (INV2, 15 Dec).

    python -m leadbot.tools.ack_dns [--days 2] [--limit 200]

A form's "thanks, we got your message" email is sent by the firm's website (often PHP mail on shared hosting, or a
form plugin's SMTP). If the firm's own domain publishes DMARC p=reject (or quarantine) and the website's mail isn't
covered by its SPF/DKIM, Google refuses (or quarantines) that email before it reaches sales@ - nobody sees it, not
even in Spam. This tool looks up, for every firm we sent a form to in the last --days days:
  - their DMARC policy (none / quarantine / reject / no record) and whether they publish SPF and MX
  - whether an acknowledgement (proof 'email') came back
and prints the ack rate per DMARC policy. If strict-policy sites ack as often as relaxed ones, DNS rejection is not
why acks are rare; if strict sites never ack, it is part of it (then Ray's Google Admin Email Log Search will show
the refused messages).

Only reads: database opened read-only, DNS lookups only. Nothing is sent, written or stored.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter, defaultdict

from leadbot.deliverability import Lookup, _spf_record, check_dmarc, dns_lookup


def classify(lookup: Lookup, domain: str) -> dict:
    d = check_dmarc(lookup, domain)
    policy = d.get("policy") if d.get("status") == "ok" else ("no record" if d.get("note") == "no DMARC record"
                                                               else "unknown")
    spf_st, spf = _spf_record(lookup, domain)
    mx_st, mx = lookup(domain, "MX")
    return {"domain": domain, "dmarc": policy or "unknown", "spf": bool(spf), "spf_record": (spf or [""])[0][:120],
            "mx": bool(mx), "dns_error": "error" in (spf_st, mx_st) or d.get("status") == "unknown"}


def rows(con: sqlite3.Connection, days: int, limit: int) -> list[dict]:
    q = ("SELECT f.domain, MAX(CASE WHEN m.proof_level='email' THEN 1 ELSE 0 END) AS acked, "
         "MAX(COALESCE(m.proof_level,'')) AS level, COUNT(*) AS forms FROM messages m JOIN firms f ON f.id=m.firm_id "
         "WHERE m.channel='form' AND m.status='sent' AND m.sent_at >= datetime('now', ?) AND f.domain IS NOT NULL "
         "GROUP BY f.domain ORDER BY MAX(m.sent_at) DESC LIMIT ?")
    return [dict(r) for r in con.execute(q, (f"-{int(days)} days", int(limit)))]


def report(found: list[dict], lookup: Lookup = dns_lookup) -> list[str]:
    by = defaultdict(lambda: [0, 0])
    detail = []
    flags = Counter()
    for r in found:
        c = classify(lookup, r["domain"])
        key = c["dmarc"]
        by[key][0] += 1
        by[key][1] += int(r["acked"])
        flags["no SPF"] += not c["spf"]
        flags["no MX"] += not c["mx"]
        flags["DNS error"] += c["dns_error"]
        detail.append(f"  {r['domain'][:40]:40} DMARC {c['dmarc']:<10} SPF {'yes' if c['spf'] else 'NO ':<3} "
                      f"MX {'yes' if c['mx'] else 'NO ':<3} {'ACK ✉️' if r['acked'] else '-'}")
    out = [f"Form sites checked: {len(found)}", "Ack rate by the site's own DMARC policy:"]
    for pol in ("reject", "quarantine", "none", "no record", "unknown"):
        if pol in by:
            n, a = by[pol]
            out.append(f"  {pol:<10} {n:>4} sites, {a:>3} sent an ack ({(100 * a / n) if n else 0:.0f}%)")
    out.append("Other: " + ", ".join(f"{k} {v}" for k, v in flags.items()))
    strict = by["reject"][0] + by["quarantine"][0]
    out.append(f"Sites whose unauthenticated website mail Google may refuse/quarantine (DMARC reject/quarantine): "
               f"{strict} of {len(found)}")
    return out + ["Per site:"] + detail


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, default=2)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    path = a.db
    if not path:
        from leadbot.config import load_settings
        path = load_settings().db_path
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        found = rows(con, max(1, min(a.days, 14)), max(1, min(a.limit, 300)))
    finally:
        con.close()
    print("\n".join(report(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
