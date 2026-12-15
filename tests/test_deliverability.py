"""Deliverability monitor: SPF/DKIM/DMARC/MX, blocklists (unknown never counts as clean), alerts only when worse."""
import json
from datetime import datetime

from leadbot import deliverability as dv
from leadbot.webapp import data as wdata
from leadbot.webapp.data import UK

D = "constfix.co.uk"
GOOD = {
    (D, "TXT"): ["v=spf1 include:_spf.google.com ~all", "google-site-verification=abc"],
    ("_spf.google.com", "TXT"): ["v=spf1 include:_netblocks.google.com include:_netblocks2.google.com "
                                "include:_netblocks3.google.com ~all"],
    ("_netblocks.google.com", "TXT"): ["v=spf1 ip4:35.190.247.0/24 ~all"],
    ("_netblocks2.google.com", "TXT"): ["v=spf1 ip6:2001:4860:4000::/36 ~all"],
    ("_netblocks3.google.com", "TXT"): ["v=spf1 ip4:172.217.0.0/19 ~all"],
    (f"google._domainkey.{D}", "TXT"): ["v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA"],
    (f"_dmarc.{D}", "TXT"): ["v=DMARC1; p=none; rua=mailto:dmarc@constfix.co.uk"],
    (D, "MX"): ["1 smtp.google.com"],
}


def fake(table, errors=()):
    def lookup(name, rtype):
        if name in errors:
            return "error", []
        if (name, rtype) in table:
            v = table[(name, rtype)]
            return ("ok", v) if v else ("nodata", [])
        return "nx", []
    return lookup


def test_good_domain_all_ok():
    res = dv.run_check(fake(GOOD), D, ["209.85.220.41"])
    assert [res[k]["status"] for k in ("spf", "dkim", "dmarc", "mx")] == ["ok"] * 4
    assert res["spf"]["lookups"] == 4 and res["spf"]["google"] and res["spf"]["all"] == "~all"
    assert res["dmarc"]["policy"] == "none" and res["mx"]["google"]
    assert all(b["result"] == "clean" for b in res["blocklists"]) and len(res["blocklists"]) == 6
    assert res["overall"] == "ok" and res["problems"] == []


def test_spf_problems():
    for rec, why in (("v=spf1 include:mailgun.org ~all", "doesn't include Google"),
                     ("v=spf1 include:_spf.google.com +all", "+all"),
                     ("v=spf1 include:_spf.google.com", "doesn't end with")):
        t = {**GOOD, (D, "TXT"): [rec]}
        r = dv.check_spf(fake(t), D)
        assert why in r["note"] and r["fix"], rec
    assert dv.check_spf(fake({**GOOD, (D, "TXT"): ["v=spf1 -all", "v=spf1 ~all"]}), D)["status"] == "bad"
    assert dv.check_spf(fake({**GOOD, (D, "TXT"): []}), D)["note"] == "no SPF record"
    many = " ".join(f"include:s{i}.example.com" for i in range(10))
    t = {**GOOD, (D, "TXT"): [f"v=spf1 include:_spf.google.com {many} ~all"]}
    r = dv.check_spf(fake(t), D)
    assert r["status"] == "bad" and r["lookups"] > 10
    assert dv.check_spf(fake(GOOD, errors={D}), D)["status"] == "unknown"     # DNS trouble is not a pass


def test_dkim_dmarc_mx_problems():
    assert dv.check_dkim(fake({**GOOD, (f"google._domainkey.{D}", "TXT"): []}), D)["status"] == "bad"
    assert "revoked" in dv.check_dkim(fake({**GOOD, (f"google._domainkey.{D}", "TXT"): ["v=DKIM1; p="]}), D)["note"]
    r = dv.check_dmarc(fake({**GOOD, (f"_dmarc.{D}", "TXT"): []}), D)
    assert r["status"] == "warn" and "_dmarc" in r["fix"]
    assert dv.check_dmarc(fake({**GOOD, (f"_dmarc.{D}", "TXT"): ["v=DMARC1; p=reject"]}), D)["policy"] == "reject"
    assert dv.check_dmarc(fake({**GOOD, (f"_dmarc.{D}", "TXT"): ["v=DMARC1; rua=mailto:x@y"]}), D)["status"] == "bad"
    assert dv.check_mx(fake({**GOOD, (D, "MX"): []}), D)["status"] == "bad"


def test_blocklist_answers():
    ip = "209.85.220.41"
    rev = "41.220.85.209"
    cases = [
        ({(f"{rev}.zen.spamhaus.org", "A"): ["127.0.0.2"]}, "zen.spamhaus.org", ip, "listed"),
        ({(f"{rev}.zen.spamhaus.org", "A"): ["127.255.255.254"]}, "zen.spamhaus.org", ip, "unknown"),  # public resolver
        ({(f"{rev}.zen.spamhaus.org", "A"): ["127.255.255.252"]}, "zen.spamhaus.org", ip, "unknown"),
        ({(f"{rev}.bl.spamcop.net", "A"): ["127.0.0.2"]}, "bl.spamcop.net", ip, "listed"),
        ({}, "bl.spamcop.net", ip, "clean"),
        ({(f"{D}.dbl.spamhaus.org", "A"): ["127.0.1.2"]}, "dbl.spamhaus.org", D, "listed"),
        ({(f"{D}.dbl.spamhaus.org", "A"): ["127.0.1.255"]}, "dbl.spamhaus.org", D, "unknown"),
        ({(f"{D}.multi.surbl.org", "A"): ["127.0.0.1"]}, "multi.surbl.org", D, "unknown"),          # blocked resolver
        ({(f"{D}.multi.surbl.org", "A"): ["127.0.0.8"]}, "multi.surbl.org", D, "listed"),
        ({(f"{D}.multi.uribl.com", "A"): ["127.0.0.1"]}, "multi.uribl.com", D, "unknown"),          # refused
        ({(f"{D}.multi.uribl.com", "A"): ["127.0.0.2"]}, "multi.uribl.com", D, "listed"),
    ]
    for table, zone, target, want in cases:
        assert dv.blocklist_query(fake(table), zone, target)["result"] == want, (zone, table)
    assert dv.blocklist_query(fake({}, errors={f"{rev}.psbl.surriel.com"}), "psbl.surriel.com", ip)["result"] == "unknown"
    assert dv.blocklist_query(fake({}), "zen.spamhaus.org", "2a00:1450::1")["result"] == "unknown"


def test_received_ips():
    hdr = (b"Received: by 2002:a05:6a10:8f0e:b0:5d1:1234:5678 with SMTP id x; Tue, 15 Dec 2026 11:58:05 -0800\r\n"
           b"Received: from mail-sor-f41.google.com (mail-sor-f41.google.com. [209.85.220.41])\r\n"
           b"        by mx.google.com with SMTPS id y for <adzopank@gmail.com>; Tue, 15 Dec 2026 11:58:04 -0800\r\n"
           b"Received: from [10.0.0.5] (host [192.168.1.20]) by smtp.gmail.com; Tue, 15 Dec 2026 11:58:03 -0800\r\n\r\n")
    assert dv.received_ips([hdr, hdr]) == ["209.85.220.41"]
    assert dv.received_ips([b"Received: from x ([10.1.2.3]) by y\r\n\r\n"]) == []


def test_alert_only_when_worse(ctx):
    sent = []
    ctx.notifier.alert = lambda text, **kw: sent.append(text)
    dv.run_daily(ctx, lookup=fake(GOOD), ips=["209.85.220.41"])
    assert sent == [] and json.loads(ctx.db.kv_get(dv.KV_KEY))["overall"] == "ok"
    no_dmarc = {**GOOD, (f"_dmarc.{D}", "TXT"): []}
    dv.run_daily(ctx, lookup=fake(no_dmarc), ips=[])
    assert len(sent) == 1 and "DMARC: no DMARC record" in sent[0] and "Fix:" in sent[0]
    dv.run_daily(ctx, lookup=fake(no_dmarc), ips=[])
    assert len(sent) == 1                                                       # same problem: no repeat
    listed = {**no_dmarc, ("41.220.85.209.bl.spamcop.net", "A"): ["127.0.0.2"]}
    dv.run_daily(ctx, lookup=fake(listed), ips=["209.85.220.41"])
    assert len(sent) == 2 and "SpamCop lists sending IP 209.85.220.41" in sent[1] and "DMARC" not in sent[1]
    dv.run_daily(ctx, lookup=fake(GOOD), ips=["209.85.220.41"])               # all fixed: nothing sent
    assert len(sent) == 2
    unknown = {**GOOD}
    dv.run_daily(ctx, lookup=fake(unknown, errors={f"_dmarc.{D}", D}), ips=[])  # DNS trouble: no alarm, no "clean"
    assert len(sent) == 2
    last = json.loads(ctx.db.kv_get(dv.KV_KEY))
    assert last["spf"]["status"] == "unknown" and last["dmarc"]["status"] == "unknown"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='deliverability_check'") == 6


def test_report_line_and_dashboard(ctx):
    assert dv.report_line(ctx).startswith("📬 Deliverability: DNS check not run yet")
    tbl = {**GOOD, (f"{D}.multi.uribl.com", "A"): ["127.0.0.1"]}
    dv.run_daily(ctx, lookup=fake(tbl), ips=["209.85.220.41"])
    ctx.db.insert("INSERT INTO placement_tests(mailbox, seed, token, sent_at, result) VALUES "
                  "('sales@constfix.co.uk','adzopank@gmail.com','CF1', datetime('now','-1 hour'),'inbox')")
    line = dv.report_line(ctx)
    assert line == "📬 Deliverability: SPF ✓ DKIM ✓ DMARC ✓ · blocklists: clean (1 unknown) · spam checks 14d: 1 inbox / 0 spam"
    now = datetime.now(UK)
    d = wdata.deliverability(wdata.connect_ro(ctx.settings.db_path), {}, now, True)
    assert [c["status"] for c in d["checks"]] == ["ok"] * 4 and d["inbox_14d"] == 1 and len(d["days"]) == 14
    assert {b["result"] for b in d["blocklists"]} == {"clean", "unknown"}
    assert "adzopank" not in json.dumps(d)
