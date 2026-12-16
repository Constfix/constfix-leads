"""Why websites' firewalls turn our forms away (Ray 16 Dec 04:30: "firewall turns the bot around - check why and how
we can stop this"). Read-only: nothing is sent, changed or deleted.

Each refused form (HTTP 403 / 406 / 429 or a firewall page after Send) is put in the class blockinfo.py gave it,
read back from the message's network note (proof_net) or its reason:
  waf_rule     their content filter matched our WORDS (ModSecurity 'Not Acceptable', Wordfence 'unsafe operation')
               -> the honest fix is wording: one resend in plain words (reword.py, wording.plain)
  server_rule  a plain 403 from their server (LiteSpeed / Apache / nginx default page): a content rule or a bot rule,
               can't be told apart from outside -> also one plain-words resend; then Ray's list
  bot_block    the site blocks automated visitors (Cloudflare challenge / 1020, Imunify360, Sucuri bad bot,
               Wordfence 'access limited', 429). Their choice: we only count them. Getting past it would mean
               disguising the bot (IP, user agent, fingerprint, fake timing) or solving a challenge - never done.
  site_config  their own setup refuses everyone (WordPress REST locked, stale page nonce, form address gone)
  unclear      a refusal with no detail recorded
and the plain-words resends are followed up: queued, resent, accepted, refused again, still waiting.

    python -m leadbot.forms.firewall_report --days 2      (on the diagnostics allowlist)
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

CLASSES = ("waf_rule", "server_rule", "bot_block", "site_config", "unclear")
WORDS = {"waf_rule": "their filter matched our words", "server_rule": "plain 403 from their server",
         "bot_block": "they block automated visitors (we only count these)", "site_config": "their own site setup",
         "unclear": "no detail recorded"}

REFUSED = re.compile(r"\b(?:HTTP\s+)?(?:403|406|429)\b|firewall|not\s+acceptable|access\s+denied|too\s+many\s+requests|"
                     r"rest_cookie_invalid_nonce|rest_(?:forbidden|cannot_access|login_required)", re.I)
BOT = re.compile(r"Cloudflare\s+\d+:\s*(?:bot\s+challenge|firewall\s+rule\s+1020|blocked)|Imunify|Sucuri[^;]*(?:bad\s+bot|"
                 r"blocked\s+because|access\s+denied)|Wordfence\s+\d+:\s*access\s+limited|rate\s+limit|HTTP\s+429|\b429\b|"
                 r"too\s+many\s+requests|bot\s+(?:challenge|protection)|are\s+you\s+(?:a\s+)?human|verify\s+you", re.I)
WAF = re.compile(r"ModSecurity|Wordfence\s+\d+:\s*firewall\s+rule|Sucuri\s+firewall|\b406\b|not\s+acceptable|"
                 r"potentially\s+unsafe|matched\s+the\s+request", re.I)
SERVER_NOTE = re.compile(r"server\s+rule|plain\s+403", re.I)          # blockinfo's own words for server_rule
SERVER = re.compile(r"server\s+rule|plain\s+403|LiteSpeed\s+403|\b403\s+forbidden|\b(?:apache|nginx|litespeed)\s+403", re.I)
CONFIG = re.compile(r"WordPress\s+REST|rest_cookie_invalid_nonce|rest_(?:forbidden|cannot_access|login_required|no_route)|"
                    r"form\s+address\s+not\s+found", re.I)


def refusal_class(reason: str | None, net: str | None) -> str | None:
    """The class of one refused form, or None when the form wasn't refused by a firewall / server rule."""
    text = f"{net or ''} | {reason or ''}"
    if not REFUSED.search(text):
        return None
    for cls, rx in (("bot_block", BOT), ("site_config", CONFIG), ("server_rule", SERVER_NOTE), ("waf_rule", WAF),
                    ("server_rule", SERVER)):
        if rx.search(net or ""):
            return cls
    for cls, rx in (("bot_block", BOT), ("site_config", CONFIG), ("waf_rule", WAF), ("server_rule", SERVER)):
        if rx.search(reason or ""):
            return cls
    return "unclear"


def _since(now: datetime, days: float) -> str:
    return (now.astimezone(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def report(query, since: str, top: int = 5) -> dict:
    """query(sql, params) -> rows (mapping-like). Refusals since `since` (UTC 'YYYY-MM-DD HH:MM:SS')."""
    rows = query("SELECT m.id, m.firm_id, m.status, m.blocked_reason, m.proof_net, m.created_at, f.domain "
                 "FROM messages m LEFT JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' "
                 "AND m.status IN ('failed','blocked') AND m.created_at >= ?", (since,))
    by = Counter()
    sites: dict[str, Counter] = defaultdict(Counter)
    examples: dict[str, list] = defaultdict(list)
    refused_firms: dict[int, str] = {}
    for r in rows:
        cls = refusal_class(r["blocked_reason"], r["proof_net"])
        if cls is None:
            continue
        by[cls] += 1
        sites[cls][r["domain"] or "?"] += 1
        if len(examples[cls]) < 3:
            examples[cls].append({"message": r["id"], "site": r["domain"],
                                  "note": (r["proof_net"] or r["blocked_reason"] or "")[:100]})
        refused_firms.setdefault(r["firm_id"], cls)
    plain = {"queued": 0, "resent": 0, "accepted": 0, "refused_again": 0, "other_failure": 0, "waiting": 0}
    for kv in query("SELECT key, value FROM kv WHERE key LIKE 'form_plain_retry:%'", ()):
        try:
            fid = int(kv["key"].split(":", 1)[1])
        except ValueError:
            continue
        day = (kv["value"] or "")[:10]
        if not day or day < since[:10]:
            continue
        plain["queued"] += 1
        after = query("SELECT status, blocked_reason, proof_net FROM messages WHERE firm_id=? AND channel='form' "
                      "AND status IN ('sent','failed','sending') AND created_at >= ? ORDER BY id DESC LIMIT 1",
                      (fid, day))
        if not after:
            plain["waiting"] += 1
            continue
        a = after[0]
        plain["resent"] += 1
        if a["status"] in ("sent", "sending"):
            plain["accepted"] += 1
        elif refusal_class(a["blocked_reason"], a["proof_net"]):
            plain["refused_again"] += 1
        else:
            plain["other_failure"] += 1
    return {"since": since, "total": sum(by.values()), "by_class": {c: by.get(c, 0) for c in CLASSES},
            "top_sites": {c: sites[c].most_common(top) for c in CLASSES if sites[c]},
            "examples": {c: examples[c] for c in CLASSES if examples[c]}, "plain_resend": plain}


def card_line(rep: dict) -> str:
    """One plain line for the 'What's stopping forms' card."""
    if not rep or not rep.get("total"):
        return ""
    b = rep["by_class"]
    parts = [f"{b[c]} {WORDS[c].split(' (')[0]}" for c in CLASSES if b.get(c)]
    p = rep.get("plain_resend") or {}
    tail = ""
    if p.get("queued"):
        tail = (f" · plain-words resends: {p['resent']} of {p['queued']} done, {p['accepted']} accepted, "
                f"{p['refused_again']} refused again")
    return f"Firewall refusals: " + ", ".join(parts) + tail


def from_ctx(ctx, days: float = 2) -> dict:
    return report(lambda sql, p: ctx.db.all(sql, p), _since(ctx.now(), days))


def main(argv=None) -> int:
    import argparse
    import json

    from ..context import build_context
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.firewall_report")
    ap.add_argument("--days", type=float, default=2)
    a = ap.parse_args(argv)
    ctx = build_context()
    rep = from_ctx(ctx, a.days)
    print(card_line(rep) or "no firewall refusals in that time")
    print(json.dumps(rep, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
