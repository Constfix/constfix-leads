"""Which live-chat widgets do the firms WITHOUT a usable form have? (R3 live-chat card 1, 16 Dec) - READ-ONLY.

    python -m leadbot.tools.chatprobe --report [--examples 5]        (on the diagnostics allowlist)

From the bot's own page cache only (pages the checker already fetched in the last 14 days): no network, no browser,
nothing written; the database is opened read-only. Firms:
  - status verified / contacted / replied, grouped by channel (email, none, form for comparison, ...);
  - rejected 'no usable form without CAPTCHA, no email ...' (never the ones whose site says 'no sales approaches').
Pages: the firm's website (http/https, www or not, '/', '/contact', '/contact-us') and the pages of its last checker
'verified' / 'rejected' event. Each provider is counted once per firm (forms/chat.py PROVIDERS, the same table the
forms lane's chat guard uses).

It prints: firms by group x provider; the offline-form-capable total (Tawk, LiveChat, Zendesk classic, Olark, Jivo,
Smartsupp - an offline 'leave a message' form exists; Tidio shown apart: its offline form can be answered by a bot);
how many cached pages also show offline-message words in the HTML; how many pages load Google Tag Manager (a widget
may hide there: the counts are a floor); cache misses; a few example domains per provider.
No chat lane exists: one would be built (OFF) only if this finds ~60+ suitable firms.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from ..forms import chat as CH
from .cohort_platforms import cached_html, candidate_urls

GTM = "googletagmanager.com/gtm.js"
OFFLINE_WORDS = ("leave a message", "leave us a message", "we're offline", "we are offline", "we're away",
                 "offline message", "send us a message and we")
GROUPS_SQL = ("SELECT id, domain, website, channel, status FROM firms WHERE domain IS NOT NULL AND "
              "(status IN ('verified','contacted','replied') OR (status='rejected' AND reject_reason LIKE "
              "'no usable form without CAPTCHA, no email%' AND reject_reason NOT LIKE '%no sales approaches%'))")


def _group(r) -> str:
    if r["status"] == "rejected":
        return "rejected_no_form"
    return f"{r['channel'] or 'no channel'}"


def _pages(db, fid: int) -> list[str]:
    try:
        r = db.one("SELECT data FROM events WHERE firm_id=? AND source='checker' AND type IN ('verified','rejected') "
                   "ORDER BY id DESC LIMIT 1", (fid,))
        pages = (json.loads(r["data"] or "{}") if r else {}).get("pages") or []
    except Exception:                                            # noqa: BLE001
        return []
    return [u for u in pages if isinstance(u, str)][:8]


def probe(db, cache_dir: Path, examples: int = 5) -> dict:
    by = defaultdict(Counter)
    firms = Counter()
    misses = Counter()
    offline_words = Counter()
    gtm = Counter()
    ex: dict[str, list[str]] = defaultdict(list)
    for r in db.all(GROUPS_SQL):
        g = _group(r)
        firms[g] += 1
        urls = candidate_urls(r["domain"], r["website"], *_pages(db, r["id"]))
        html = cached_html(cache_dir, urls, limit_pages=6)
        if not html:
            misses[g] += 1
            continue
        found = CH.providers_in(html)
        if GTM in html:
            gtm[g] += 1
        for k in found:
            by[g][k] += 1
            if len(ex[k]) < examples:
                ex[k].append(r["domain"])
        low = html.lower()
        if found and any(w in low for w in OFFLINE_WORDS):
            offline_words[g] += 1
    return {"firms": firms, "by": by, "misses": misses, "offline_words": offline_words, "gtm": gtm, "examples": ex}


def render(res: dict) -> str:
    label = {k: lab for k, lab, _r, _o in CH.PROVIDERS}
    out = ["Live-chat widgets on firms without a usable form - from the page cache only (no network, nothing written)"]
    non_form = [g for g in res["firms"] if g != "form"]
    for g in sorted(res["firms"], key=lambda x: (x == "form", -res["firms"][x], x)):
        n, miss = res["firms"][g], res["misses"][g]
        c = res["by"][g]
        cap = sum(v for k, v in c.items() if k in CH.OFFLINE_CAPABLE)
        out.append(f"\n{g}: {n} firms ({miss} with no cached page; GTM on {res['gtm'][g]}) - offline-form-capable "
                   f"{cap}, Tidio {c.get('tidio', 0)}, offline-message words in the HTML {res['offline_words'][g]}")
        for k, v in c.most_common():
            out.append(f"   {label.get(k, k)}: {v}")
    total_cap = sum(v for g in non_form for k, v in res["by"][g].items() if k in CH.OFFLINE_CAPABLE)
    total_tidio = sum(res["by"][g].get("tidio", 0) for g in non_form)
    out.append(f"\nOffline-form-capable firms without a usable form (Tawk, LiveChat, Zendesk classic, Olark, Jivo, "
               f"Smartsupp): {total_cap} (+ Tidio {total_tidio}, apart). A chat lane is worth building only at ~60+.")
    if res["examples"]:
        out.append("Examples:")
        for k, doms in sorted(res["examples"].items()):
            out.append(f"   {label.get(k, k)}: {', '.join(doms)}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.chatprobe",
                                 description="Read-only: live-chat widgets on firms without a usable form (page cache).")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--examples", type=int, default=5)
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    print(render(probe(db, Path(st.cache_dir), max(1, min(50, a.examples)))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
