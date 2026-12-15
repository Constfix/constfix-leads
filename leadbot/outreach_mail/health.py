"""health_check: DNS (MX/SPF/DMARC/DKIM) and Spamhaus DBL per sending domain, bounce/complaint rates, mailbox
state changes, spam-placement results, traffic light per mailbox and the next send day's caps."""
from __future__ import annotations

import json
import os
from datetime import timedelta

from . import placement
from .caps import check_stop, daily_caps, is_warm, mailbox_row, preview_caps, window_totals
from .common import all_mailboxes, alert_once, bump, health_row, send_day, today

LIGHTS = ("green", "amber", "red")


def _lookup(name: str, rdtype: str) -> list[str] | None:
    """Record values; [] = no such record; None = could not tell (timeout, REFUSED, no dnspython)."""
    try:
        import dns.resolver
    except ImportError:
        return None
    r = dns.resolver.Resolver()
    r.lifetime = 6.0
    try:
        ans = r.resolve(name, rdtype)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except Exception:
        return None
    return [b"".join(rr.strings).decode("utf-8", "ignore") if rdtype == "TXT" else rr.to_text() for rr in ans]


def _dbl(domain: str) -> str:
    """Spamhaus DBL: clean | listed | unknown. Spamhaus refuses public resolvers (127.255.255.x / REFUSED)."""
    r = _lookup(f"{domain}.dbl.spamhaus.org", "A")
    if r is None or any(a.startswith("127.255.255.") for a in r):
        return "unknown"
    if not r:
        return "clean"
    return "listed" if any(a.startswith("127.0.1.") for a in r) else "unknown"


def check_domain(domain: str) -> dict:
    mx, txt, dmarc = _lookup(domain, "MX"), _lookup(domain, "TXT"), _lookup(f"_dmarc.{domain}", "TXT")
    sels = [s.strip() for s in os.environ.get("DKIM_SELECTORS", "default,google,mail,s1").split(",") if s.strip()]
    found, unknown = [], False
    for s in sels:
        r = _lookup(f"{s}._domainkey.{domain}", "TXT")
        unknown |= r is None
        if r and any("p=" in t for t in r):
            found.append(s)
    res = {"mx": None if mx is None else bool(mx),
           "spf": None if txt is None else any(t.lower().startswith("v=spf1") for t in txt),
           "dmarc": None if dmarc is None else any(t.lower().startswith("v=dmarc1") for t in dmarc),
           "dkim": True if found else (None if unknown else False), "dkim_selectors": found, "dbl": _dbl(domain)}
    res["auth_ok"] = not any(res[k] is False for k in ("mx", "spf", "dmarc"))   # only definite failures hold mail
    return res


def health_check(ctx) -> dict:
    day = today(ctx)
    caps_today = daily_caps(ctx)                       # applies halving / raises / restarts
    domains = {}
    for d in sorted({mb.address.split("@")[-1].lower() for mb in all_mailboxes(ctx)}):
        res = check_domain(d)
        res["checked"] = day.isoformat()
        ctx.db.kv_set(f"dns:{d}", json.dumps(res))
        domains[d] = res
        missing = [k.upper() for k in ("mx", "spf", "dmarc") if res[k] is False]
        if missing:
            alert_once(ctx, f"dns:{d}", f"Email health: {d} has no {', '.join(missing)}. Cold email from it is held.")
        if res["dbl"] == "listed":
            alert_once(ctx, f"dbl:{d}", f"Email health: {d} is on the Spamhaus domain blocklist.")
    seeds = placement.configured(ctx)
    boxes = {}
    for mb in all_mailboxes(ctx):
        dom = domains[mb.address.split("@")[-1].lower()]
        if dom["dbl"] == "listed" and not health_row(ctx, mb.address, day)["blocklisted"]:
            bump(ctx, mb.address, "blocklisted")
        check_stop(ctx, mb.address, day)
        r = mailbox_row(ctx, mb.address, mb.kind)
        w = window_totals(ctx, mb.address, day)
        rate = w["bounces"] / w["sent"] if w["sent"] else 0.0
        spam = placement.today_counts(ctx, mb.address) if seeds else None
        if r["state"] == "stopped" or dom["dbl"] == "listed" or not dom["auth_ok"] or (spam and spam["spam"]):
            light = "red"
        elif (r["state"] == "halved" or rate > 0.015 or dom["dkim"] is not True or not seeds
              or (spam and spam["missing"]) or health_row(ctx, mb.address, day)["bounces"]):
            light = "amber"
        else:
            light = "green"
        boxes[mb.address] = {"kind": mb.kind, "state": r["state"], "reason": r["reason"], "light": light,
                             "warm": is_warm(ctx, r, day), "cap_today": caps_today.get(mb.address, 0),
                             "sent_7d": w["sent"], "bounce_rate_7d": round(rate, 4), "complaints_7d": w["complaints"],
                             "placement_today": spam if seeds else "spam check not set up"}
    nxt = day + timedelta(days=1)
    while not send_day(ctx, nxt):
        nxt += timedelta(days=1)
    caps_next = preview_caps(ctx, nxt)
    overall = max([b["light"] for b in boxes.values()] + (["amber"] if not seeds else ["green"]), key=LIGHTS.index)
    return {"day": day.isoformat(), "overall": overall, "lights": {a: b["light"] for a, b in boxes.items()},
            "domains": domains, "mailboxes": boxes,
            "spam_check": "on" if seeds else "spam check not set up",
            "sales_cold_stopped": ctx.db.kv_get("sales_cold_stopped") == "1",
            "caps_tomorrow_day": nxt.isoformat(), "caps_tomorrow": caps_next,
            "caps_tomorrow_total": sum(caps_next.values())}
