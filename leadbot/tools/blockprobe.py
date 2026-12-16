"""What did 'site unreachable or blocks bots (blocked)' really get? READ-ONLY probe (BACKLOG 16 Dec: 176 in 2 days,
125 of them Ray's own past form firms whose sites worked in his browser).

For a sample of firms the checker rejected that way, the home page is fetched ONCE with the checker's own client: the
same honest identity (ConstFixLeadBot user agent), robots.txt respected, the normal per-site delay, no cache, nothing
stored. Printed per firm: HTTP status, final address and redirect hops, server / CDN / firewall headers (names only),
page title, which of the checker's 'blocked' words matched, the firewall class (forms.blockinfo), time taken, and for
a network error its type and short message (TLS / DNS / timeout). When the stored address fails, the site's other
spelling (https / www) is tried once too - the same identity, only to see whether our stored ADDRESS is the cause.

Never: another user agent, a browser, a proxy, a challenge, or a second try at the same address.

    python -m leadbot.tools.blockprobe [--limit 25] [--days 3] [--agents]      (on the diagnostics allowlist)
    --agents: the firms rejected as unreachable that run 10+ block companies (ch_agents / firm type), any date
"""
from __future__ import annotations

import argparse
import re
import time
from collections import Counter
from urllib.parse import urlparse

import httpx

from ..http import BLOCK_MARKERS, MAX_BYTES

HEADERS = ("server", "cf-ray", "cf-mitigated", "x-sucuri-id", "x-litespeed-cache", "x-powered-by", "x-iinfo",
           "x-cdn", "via", "retry-after", "www-authenticate")
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def sample(ctx, limit: int, days: int, agents: bool) -> list:
    if agents:
        from ..finder.agents import ensure_table
        ensure_table(ctx)
        return ctx.db.all(
            "SELECT DISTINCT f.* FROM firms f LEFT JOIN ch_agents a ON a.firm_id=f.id WHERE f.status='rejected' AND "
            "f.reject_reason LIKE 'site unreachable or blocks bots%' AND (COALESCE(a.blocks,0) >= 10 OR "
            "CAST(COALESCE(substr(f.firm_type, instr(f.firm_type,'(')+1), '0') AS INTEGER) >= 10) "
            "ORDER BY f.id DESC LIMIT ?", (int(limit),))
    return ctx.db.all("SELECT * FROM firms WHERE status='rejected' AND reject_reason=? AND updated_at >= "
                      "datetime('now', ?) ORDER BY id DESC LIMIT ?",
                      ("site unreachable or blocks bots (blocked)", f"-{int(days)} days", int(limit)))


def _short(s: str, n: int = 90) -> str:
    return " ".join(str(s or "").split())[:n]


def fetch_once(ctx, url: str) -> dict:
    """One GET with the checker's own client. -> what came back (nothing stored)."""
    from ..forms import blockinfo
    f = ctx.fetcher
    out: dict = {"url": url}
    if not f.allowed(url):
        return {**out, "error": "robots.txt disallows"}
    host = urlparse(url).hostname or ""
    try:                                    # the server's address: many 'blocked' sites on ONE server would point at
        import socket                       # our own pace across that server (a shared-host rate limit)
        out["ip"] = socket.gethostbyname(host)
    except OSError:
        out["ip"] = None
    f._wait(urlparse(url).netloc)
    t = time.monotonic()
    try:
        with f.client.stream("GET", url) as r:
            chunks, size = [], 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    break
                chunks.append(chunk)
            body = b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")
            hops = [f"{h.status_code} {urlparse(str(h.url)).netloc}{urlparse(str(h.url)).path}"[:60] for h in r.history]
            hdr = {k: _short(r.headers.get(k), 40) for k in HEADERS if r.headers.get(k)}
            status, final = r.status_code, str(r.url)
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        return {**out, "error": type(e).__name__, "detail": _short(str(e), 120), "secs": round(time.monotonic() - t, 1)}
    low = body[:20000].lower()
    marks = [m for m in BLOCK_MARKERS if m in low]
    bi = blockinfo.describe(status, dict(hdr), body[:20000]) if status >= 400 else {}
    return {**out, "status": status, "final": final, "hops": hops, "headers": hdr, "bytes": len(body),
            "title": _short((TITLE.search(body[:20000]) or [None, ""])[1], 60), "markers": marks,
            "blocked_by_rule": status in (401, 403, 429) or (status != 200 and bool(marks)),
            "marker_only": status not in (401, 403, 429) and status != 200 and bool(marks),
            "class": bi.get("cls"), "note": bi.get("note"), "secs": round(time.monotonic() - t, 1)}


def other_spelling(url: str) -> str | None:
    """https and the other www spelling of the same site (our stored address may be the odd one out)."""
    p = urlparse(url)
    if not p.netloc:
        return None
    host = p.netloc[4:] if p.netloc.startswith("www.") else "www." + p.netloc
    return f"https://{host}/"


def probe(ctx, firms: list) -> list[dict]:
    rows = []
    for firm in firms:
        url = firm["website"] or (f"https://{firm['domain']}/" if firm["domain"] else None)
        if not url:
            continue
        r = fetch_once(ctx, url)
        if r.get("status") != 200:
            alt = other_spelling(r.get("final") or url)
            if alt and alt.rstrip("/") != url.rstrip("/"):
                a = fetch_once(ctx, alt)
                r["other_spelling"] = {k: a.get(k) for k in ("url", "status", "error", "class")}
        rows.append({"firm": firm["id"], "name": _short(firm["name"], 40), "source": firm["source"], **r})
    return rows


def summary(rows: list[dict]) -> str:
    st = Counter(str(r.get("status") or r.get("error")) for r in rows)
    cls = Counter(r.get("class") or ("ok" if r.get("status") == 200 else r.get("error") or "-") for r in rows)
    srv = Counter((r.get("headers") or {}).get("server", "-").split("/")[0].lower() for r in rows)
    fixed_by_spelling = sum(1 for r in rows if (r.get("other_spelling") or {}).get("status") == 200)
    shared = Counter(r.get("ip") for r in rows if r.get("ip") and r.get("status") != 200)
    shared = {ip: n for ip, n in shared.items() if n >= 2}
    return (f"{len(rows)} probed. status: {dict(st.most_common())}. class: {dict(cls.most_common())}. "
            f"server: {dict(srv.most_common(8))}. 'blocked' only because a non-403 page had a marker word: "
            f"{sum(1 for r in rows if r.get('marker_only'))}. 200 now: {sum(1 for r in rows if r.get('status') == 200)}. "
            f"other spelling answered 200: {fixed_by_spelling}. servers refusing 2+ of these sites: {shared}.")


def main(argv=None) -> int:
    import json

    from ..context import build_context
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.blockprobe")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--agents", action="store_true")
    a = ap.parse_args(argv)
    ctx = build_context()
    rows = probe(ctx, sample(ctx, min(max(a.limit, 1), 40), a.days, a.agents))
    print(summary(rows))
    for r in rows:
        print(json.dumps(r, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
