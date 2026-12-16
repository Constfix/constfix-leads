"""Deliverability monitor (Ray: "make bot always check if our email is going spam").

Placement tests (outreach_mail/placement.py) show where our test emails land. This module adds the reasons behind
it, once a day (07:15): constfix.co.uk's SPF, DKIM (google._domainkey), DMARC and MX records, and free public DNS
blocklists for our domain and the IPs that really sent our mail (read from the Received headers of our test emails in
the seed inbox, read-only). It never changes DNS: it reports plain-English fixes for Ray.

Results: kv 'deliverability_last' (JSON), an event per run, a ⚠️ Telegram alert only when something got worse,
report_line() for the daily report, and the dashboard's Deliverability card.

Blocklist answers that mean "this resolver may not ask" (e.g. Spamhaus 127.255.255.x, SURBL/URIBL 127.0.0.1) and
DNS errors count as UNKNOWN, never as clean.
"""
from __future__ import annotations

import ipaddress
import json
import re
from datetime import datetime, timedelta, timezone
from email.parser import BytesHeaderParser
from typing import Callable

import dns.exception
import dns.resolver

DOMAIN_DEFAULT = "constfix.co.uk"
KV_KEY = "deliverability_last"
GOOGLE_SPF = "_spf.google.com"
# Free public zones usable at low volume without registration. Spamhaus refuses public/big resolvers (answer
# 127.255.255.x): then the result is 'unknown'. Barracuda needs a registered resolver, so it isn't used.
IP_ZONES = ("zen.spamhaus.org", "bl.spamcop.net", "psbl.surriel.com")
DOMAIN_ZONES = ("dbl.spamhaus.org", "multi.surbl.org", "multi.uribl.com")
ZONE_NAMES = {"zen.spamhaus.org": "Spamhaus ZEN", "bl.spamcop.net": "SpamCop", "psbl.surriel.com": "PSBL",
              "dbl.spamhaus.org": "Spamhaus DBL", "multi.surbl.org": "SURBL", "multi.uribl.com": "URIBL"}
RANK = {"ok": 0, "unknown": 1, "warn": 2, "bad": 3}

Lookup = Callable[[str, str], "tuple[str, list[str]]"]   # (name, rtype) -> ("ok"|"nx"|"nodata"|"error", records)


# ------------------------------------------------------------------ DNS
def dns_lookup(name: str, rtype: str, *, lifetime: float = 6.0) -> tuple[str, list[str]]:
    try:
        ans = dns.resolver.resolve(name, rtype, lifetime=lifetime)
    except dns.resolver.NXDOMAIN:
        return "nx", []
    except dns.resolver.NoAnswer:
        return "nodata", []
    except (dns.exception.DNSException, OSError):
        return "error", []
    out = []
    for r in ans:
        if rtype == "TXT":
            out.append(b"".join(r.strings).decode("utf-8", "replace"))      # long TXT records come in pieces
        elif rtype == "MX":
            out.append(f"{r.preference} {str(r.exchange).rstrip('.').lower()}")
        else:
            out.append(r.to_text())
    return "ok", out


def _txt(lookup: Lookup, name: str) -> tuple[str, list[str]]:
    st, recs = lookup(name, "TXT")
    return st, [r.strip().strip('"') for r in recs]


# ------------------------------------------------------------------ SPF
def _spf_record(lookup: Lookup, domain: str) -> tuple[str, list[str]]:
    st, txts = _txt(lookup, domain)
    return st, [t for t in txts if t.lower().startswith("v=spf1")]


def spf_lookups(lookup: Lookup, record: str, depth: int = 0, seen: set | None = None) -> tuple[int, bool, bool]:
    """(DNS lookups the record costs, Google included somewhere, all nested records could be read)."""
    seen = seen if seen is not None else set()
    n, google, complete = 0, False, True
    for term in record.split()[1:]:
        mech = term.lstrip("+-~?").lower()
        name = None
        if mech.startswith("include:"):
            name = mech.split(":", 1)[1]
        elif mech.startswith("redirect="):
            name = mech.split("=", 1)[1]
        elif mech in ("a", "mx", "ptr") or re.match(r"(a|mx|ptr)[:/]", mech) or mech.startswith("exists:"):
            n += 1
            continue
        else:
            continue
        n += 1
        if name == GOOGLE_SPF:
            google = True
        if depth >= 9 or name in seen:
            continue
        seen.add(name)
        st, recs = _spf_record(lookup, name)
        if st == "error":
            complete = False
            continue
        if recs:
            sub, g, c = spf_lookups(lookup, recs[0], depth + 1, seen)
            n, google, complete = n + sub, google or g, complete and c
    return n, google, complete


def check_spf(lookup: Lookup, domain: str) -> dict:
    st, recs = _spf_record(lookup, domain)
    if st == "error":
        return {"status": "unknown", "note": "DNS didn't answer", "fix": ""}
    if not recs:
        return {"status": "bad", "note": "no SPF record",
                "fix": f"Add a TXT record on {domain}: v=spf1 include:_spf.google.com ~all"}
    if len(recs) > 1:
        return {"status": "bad", "note": f"{len(recs)} SPF records (receivers treat that as a failure)",
                "record": recs[0], "fix": f"Merge them into ONE TXT record on {domain} that starts with v=spf1."}
    rec = recs[0]
    lookups, google, complete = spf_lookups(lookup, rec)
    alls = [t for t in rec.split()[1:] if t.lstrip("+-~?").lower() == "all"]
    q = alls[-1][0] if alls and alls[-1][0] in "+-~?" else ("+" if alls else "")
    out = {"record": rec, "lookups": lookups, "google": google, "all": (q + "all") if alls else "(none)"}
    if q == "+":
        return {**out, "status": "bad", "note": "SPF ends with +all (anyone may send as us)",
                "fix": "Change +all to ~all in the SPF record."}
    if lookups > 10:
        return {**out, "status": "bad", "note": f"SPF needs {lookups} DNS lookups (limit 10: SPF fails)",
                "fix": "Remove includes for services you no longer use from the SPF record."}
    if not google:
        return {**out, "status": "bad", "note": "SPF doesn't include Google (sales@ sends through Google)",
                "fix": "Add include:_spf.google.com to the SPF record."}
    if q in ("?", ""):
        return {**out, "status": "warn", "note": "SPF doesn't end with ~all or -all",
                "fix": "End the SPF record with ~all."}
    note = f"OK, {lookups}/10 lookups, ends {q}all" + ("" if complete else " (some includes couldn't be read)")
    return {**out, "status": "ok", "note": note, "fix": ""}


# ------------------------------------------------------------------ DKIM / DMARC / MX
def check_dkim(lookup: Lookup, domain: str, selector: str = "google") -> dict:
    name = f"{selector}._domainkey.{domain}"
    st, txts = _txt(lookup, name)
    if st == "error":
        return {"status": "unknown", "selector": selector, "note": "DNS didn't answer", "fix": ""}
    keys = [t for t in txts if "p=" in t.replace(" ", "")]
    if not keys:
        return {"status": "bad", "selector": selector, "note": f"no DKIM key at {name}",
                "fix": "In Google Admin > Apps > Google Workspace > Gmail > Authenticate email: generate the key, "
                       f"add the TXT record it shows at {selector}._domainkey, then press Start authentication."}
    m = re.search(r"(?:^|;)\s*p=([^;]*)", keys[0])
    if m is not None and not m.group(1).strip():
        return {"status": "bad", "selector": selector, "note": "DKIM key is empty (revoked)",
                "fix": "Generate a new DKIM key in Google Admin and publish it."}
    return {"status": "ok", "selector": selector, "note": f"key published at {selector}._domainkey", "fix": ""}


def check_dmarc(lookup: Lookup, domain: str) -> dict:
    st, txts = _txt(lookup, f"_dmarc.{domain}")
    if st == "error":
        return {"status": "unknown", "note": "DNS didn't answer", "fix": ""}
    recs = [t for t in txts if t.replace(" ", "").lower().startswith("v=dmarc1")]
    if not recs:
        return {"status": "warn", "note": "no DMARC record",
                "fix": f"Add a TXT record at _dmarc.{domain}: v=DMARC1; p=none; rua=mailto:sales@{domain}"}
    if len(recs) > 1:
        return {"status": "bad", "note": "more than one DMARC record (receivers ignore both)",
                "fix": f"Keep only one TXT record at _dmarc.{domain}."}
    tags = dict(kv.split("=", 1) for kv in (p.strip() for p in recs[0].split(";")) if "=" in kv)
    tags = {k.strip().lower(): v.strip() for k, v in tags.items()}
    policy = tags.get("p", "").lower()
    out = {"record": recs[0], "policy": policy or "(missing)", "reports": bool(tags.get("rua"))}
    if policy not in ("none", "quarantine", "reject"):
        return {**out, "status": "bad", "note": "DMARC record has no valid p= policy",
                "fix": "Set p=none (or quarantine) in the DMARC record."}
    note = {"none": "policy none (monitoring only)", "quarantine": "policy quarantine",
            "reject": "policy reject"}[policy]
    return {**out, "status": "ok", "note": note, "fix": ""}


def check_mx(lookup: Lookup, domain: str) -> dict:
    st, recs = lookup(domain, "MX")
    if st == "error":
        return {"status": "unknown", "note": "DNS didn't answer", "fix": ""}
    hosts = [r.split()[-1] for r in recs]
    if not hosts:
        return {"status": "bad", "note": "no MX records: replies can't reach us",
                "fix": f"Restore Google's MX record for {domain} (smtp.google.com, priority 1)."}
    google = any(h.endswith(("google.com", "googlemail.com")) for h in hosts)
    return {"status": "ok", "hosts": hosts[:5], "google": google,
            "note": "Google" if google else ", ".join(hosts[:2]), "fix": ""}


# ------------------------------------------------------------------ blocklists
def _code(zone: str, ip: str) -> str:
    """'listed' | 'unknown' for an A answer from a blocklist zone."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    o = ip.split(".")
    if not ip.startswith("127."):
        return "unknown"
    if zone.endswith("spamhaus.org"):
        if o[1] == "255" and o[2] == "255":
            return "unknown"                         # 127.255.255.252/254/255: refused, public resolver, typo
        if zone.startswith("zen.") and o[2] == "0" and 2 <= int(o[3]) <= 11:
            return "listed"
        if zone.startswith("dbl.") and o[2] == "1" and 2 <= int(o[3]) <= 199:
            return "listed"
        return "unknown"
    if zone in ("multi.surbl.org", "multi.uribl.com"):
        if str(a) == "127.0.0.1":
            return "unknown"                         # query refused / blocked resolver
        return "listed" if o[2] == "0" and int(o[3]) > 1 else "unknown"
    return "listed" if str(a) == "127.0.0.2" else "unknown"   # SpamCop, PSBL


def blocklist_query(lookup: Lookup, zone: str, target: str) -> dict:
    try:
        ip = ipaddress.ip_address(target)
        name = ".".join(reversed(str(ip).split("."))) + "." + zone if ip.version == 4 else None
    except ValueError:
        name = f"{target}.{zone}"
    if name is None:
        return {"zone": zone, "name": ZONE_NAMES.get(zone, zone), "target": target, "result": "unknown",
                "note": "IPv6 not checked"}
    st, recs = lookup(name, "A")
    if st in ("nx", "nodata"):
        result = "clean"
    elif st == "ok" and recs:
        codes = [_code(zone, r) for r in recs]
        result = "listed" if "listed" in codes else "unknown"
    else:
        result = "unknown"
    return {"zone": zone, "name": ZONE_NAMES.get(zone, zone), "target": target, "result": result,
            "answer": ",".join(recs[:2]) if st == "ok" else st}


# ------------------------------------------------------------------ sending IPs (from our test emails)
def received_ips(header_blocks: list[bytes]) -> list[str]:
    """The public IPv4 that handed each message to the receiving server: first [a.b.c.d] in the topmost Received
    headers that is a global address."""
    out: list[str] = []
    for raw in header_blocks:
        msg = BytesHeaderParser().parsebytes(raw)
        for rec in msg.get_all("Received") or []:
            hit = None
            for cand in re.findall(r"\[(\d{1,3}(?:\.\d{1,3}){3})\]", rec):
                try:
                    if ipaddress.ip_address(cand).is_global:
                        hit = cand
                        break
                except ValueError:
                    continue
            if hit:
                if hit not in out:
                    out.append(hit)
                break
    return out


def sending_ips(ctx, days: int = 7, limit: int = 5) -> list[str]:
    """Read-only look at our recent test emails in the seed inbox(es): which IPs really sent sales@ mail."""
    from .outreach_mail.common import imap_close, imap_open
    sender = (ctx.settings.sales_mailbox.address if ctx.settings.sales_mailbox else f"sales@{_domain(ctx)}")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    blocks: list[bytes] = []
    for seed in list(getattr(ctx.settings, "seed_inboxes", None) or [])[:2]:
        M = None
        try:
            M = imap_open(seed)
            for folder in ("INBOX", "[Gmail]/Spam", "[Google Mail]/Spam", "Junk"):
                try:
                    typ, _ = M.select(f'"{folder}"', readonly=True)
                except Exception:
                    continue
                if typ != "OK":
                    continue
                typ, data = M.search(None, "FROM", f'"{sender}"', "SINCE", since)
                ids = (data[0].split() if typ == "OK" and data and data[0] else [])[-limit:]
                for i in ids:
                    typ, msg = M.fetch(i, "(BODY.PEEK[HEADER.FIELDS (RECEIVED)])")
                    if typ == "OK" and msg and isinstance(msg[0], tuple):
                        blocks.append(msg[0][1])
                if len(blocks) >= limit:
                    break
        except Exception as e:      # the check carries on with the domain checks
            ctx.db.log_event("deliverability_imap_error", source=seed.address, data={"error": type(e).__name__})
        finally:
            if M is not None:
                imap_close(M)
    return received_ips(blocks)[:4]


# ------------------------------------------------------------------ the check
def _domain(ctx) -> str:
    addr = ctx.limits.get("identity", "reply_to", default=None) or ""
    return addr.split("@", 1)[1].lower() if "@" in addr else DOMAIN_DEFAULT


def run_check(lookup: Lookup, domain: str, ips: list[str]) -> dict:
    res = {"domain": domain, "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
           "spf": check_spf(lookup, domain), "dkim": check_dkim(lookup, domain, "google"),
           "dmarc": check_dmarc(lookup, domain), "mx": check_mx(lookup, domain), "ips": ips}
    bl = [blocklist_query(lookup, z, domain) for z in DOMAIN_ZONES]
    bl += [blocklist_query(lookup, z, ip) for ip in ips for z in IP_ZONES]
    res["blocklists"] = bl
    res["problems"] = problems(res)
    worst = max([res[k]["status"] for k in ("spf", "dkim", "dmarc", "mx")] +
                (["bad"] if any(b["result"] == "listed" for b in bl) else []), key=lambda s: RANK.get(s, 1))
    res["overall"] = worst
    return res


def problems(res: dict) -> list[dict]:
    """Things wrong right now (bad/warn checks and listings), each with a stable key and a plain-English fix."""
    out = []
    labels = {"spf": "SPF", "dkim": "DKIM", "dmarc": "DMARC", "mx": "MX"}
    for k, label in labels.items():
        c = res[k]
        if c["status"] in ("bad", "warn"):
            out.append({"key": f"{k}:{c['status']}:{c['note']}", "severity": c["status"],
                        "text": f"{label}: {c['note']}", "fix": c.get("fix", "")})
    for b in res["blocklists"]:
        if b["result"] == "listed":
            what = "our domain" if not re.match(r"\d", b["target"]) else f"sending IP {b['target']}"
            fix = ("Look it up on the list's website and follow its removal steps; pause cold sending until it's "
                   "cleared." if what == "our domain" else
                   "This is a Google sending server: Google handles it. If it repeats, tell me and we'll slow down.")
            out.append({"key": f"bl:{b['zone']}:{b['target']}", "severity": "bad",
                        "text": f"{b['name']} lists {what}", "fix": fix})
    return out


def _pkey(p: dict) -> str:
    """'spf' / 'dkim' / 'dmarc' / 'mx' for DNS checks; the full 'bl:<zone>:<target>' for a listing."""
    return p["key"] if p["key"].startswith("bl:") else p["key"].split(":", 1)[0]


def worse(prev: dict | None, cur: dict) -> list[dict]:
    """New problems since the last run: a new listing, or a DNS check that went ok->warn/bad or warn->bad."""
    before = {_pkey(p): p["severity"] for p in (prev or {}).get("problems", [])}
    return [p for p in cur["problems"] if RANK[p["severity"]] > RANK.get(before.get(_pkey(p), "ok"), 0)]


def alert_text(new: list[dict], res: dict) -> str:
    lines = ["⚠️ Email deliverability got worse for " + res["domain"] + ":"]
    for p in new:
        lines.append(f"• {p['text']}")
        if p.get("fix"):
            lines.append(f"  Fix: {p['fix']}")
    lines.append("(DNS changes are made where constfix.co.uk's DNS is managed; I can't change DNS myself.)")
    return "\n".join(lines)


def run_daily(ctx, lookup: Lookup = dns_lookup, ips: list[str] | None = None) -> dict:
    """The 07:15 job. Safe to run any time (e.g. from a /mailcheck command)."""
    if ips is None:
        try:
            ips = sending_ips(ctx)
        except Exception:
            ips = []
    res = run_check(lookup, _domain(ctx), ips)
    try:
        prev = json.loads(ctx.db.kv_get(KV_KEY) or "null")
    except ValueError:
        prev = None
    new = worse(prev, res)
    ctx.db.kv_set(KV_KEY, json.dumps(res))
    ctx.db.log_event("deliverability_check", source=res["domain"],
                     data={"overall": res["overall"], "problems": [p["key"] for p in res["problems"]],
                           "unknown": sum(1 for b in res["blocklists"] if b["result"] == "unknown")})
    if new:
        ctx.notifier.alert(alert_text(new, res), kind="spam_stop")
    return res


# ------------------------------------------------------------------ report hook
def placement_14d(db) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")
    counts = {r[0] or "pending": r[1] for r in db.all(
        "SELECT result, COUNT(*) FROM placement_tests WHERE sent_at>=? GROUP BY result", (since,))}
    return counts


def report_line(ctx) -> str:
    """One line for the daily report."""
    try:
        res = json.loads(ctx.db.kv_get(KV_KEY) or "null")
    except ValueError:
        res = None
    p = placement_14d(ctx.db)
    tests = f"spam checks 14d: {p.get('inbox', 0)} inbox / {p.get('spam', 0)} spam"
    if not res:
        return f"📬 Deliverability: DNS check not run yet · {tests}"
    tick = {"ok": "✓", "warn": "⚠", "bad": "✗", "unknown": "?"}
    dns_part = " ".join(f"{k.upper()} {tick.get(res[k]['status'], '?')}" for k in ("spf", "dkim", "dmarc"))
    listed = [b for b in res["blocklists"] if b["result"] == "listed"]
    unknown = sum(1 for b in res["blocklists"] if b["result"] == "unknown")
    bl = (f"blocklists: {len(listed)} LISTED" if listed else "blocklists: clean") + \
        (f" ({unknown} unknown)" if unknown else "")
    return f"📬 Deliverability: {dns_part} · {bl} · {tests}"
