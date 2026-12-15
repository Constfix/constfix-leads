"""Cheap pre-check before the checker: does the firm have a plain contact form?

For firms waiting for the checker ('found'), fetch only /contact and /contact-us (robots.txt respected, short
timeouts, 8 sites side by side) and look for a <form> with a <textarea> and no CAPTCHA markup:
- plain form found:        check priority (firms.score) +0.3
- form with a CAPTCHA, or no form on either page: -0.3
Nothing else changes: the checker still decides. Each firm is pre-checked once (kv precheck:<id>).
Run it from the scheduler:  from .finder.precheck import precheck_job; precheck_job(ctx)
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from . import guess

PATHS = ("/contact", "/contact-us")
TIMEOUT_S = 5.0
FORM = re.compile(r"(?is)<form\b.*?</form>")


def classify(html: str) -> str | None:
    """'plain' (a form with a textarea, no CAPTCHA), 'captcha', 'none' (no such form), or None (page not HTML)."""
    if not html or "<" not in html:
        return None
    forms = [f for f in FORM.findall(html) if re.search(r"(?i)<textarea\b", f)]
    if not forms:
        return "none"
    page_captcha = bool(guess.CAPTCHA_HINT.search(html))
    if any(not guess.CAPTCHA_HINT.search(f) for f in forms) and not page_captcha:
        return "plain"
    return "captcha"


def probe(ctx, website: str) -> str:
    """'plain' | 'captcha' | 'none' | 'unknown' (couldn't fetch either page)."""
    from ..http import USER_AGENT
    p = urlparse(website if "://" in website else "https://" + website)
    base = f"{p.scheme or 'https'}://{p.netloc}"
    client = ctx.fetcher.client
    if not guess._robots_ok(client, base, USER_AGENT, TIMEOUT_S):
        return "unknown"
    seen = []
    for path in PATHS:
        page = guess._get(client, base + path, TIMEOUT_S)
        if page is None or page.status_code != 200:
            continue
        c = classify(page.text)
        if c == "plain":
            return "plain"
        if c:
            seen.append(c)
    if "captcha" in seen:
        return "captcha"
    return "none"                    # two cheap probes, no plain form (the checker may still find one elsewhere)


def precheck_job(ctx, limit: int = 64, workers: int = 8, budget_s: float = 120.0) -> dict:
    rows = ctx.db.all("SELECT f.id, f.website FROM firms f WHERE f.status='found' AND f.website IS NOT NULL "
                      "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key='precheck:'||f.id) "
                      "ORDER BY COALESCE(f.score, 0) DESC, f.id LIMIT ?", (limit,))
    out = {"firms": 0, "plain": 0, "captcha": 0, "none": 0, "unknown": 0}
    if not rows:
        return out
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(rows)))) as pool:
        res = list(pool.map(lambda r: "unknown" if time.monotonic() - t0 > budget_s else probe(ctx, r["website"]),
                            rows))
    for r, c in zip(rows, res):
        out["firms"] += 1
        out[c] += 1
        ctx.db.kv_set(f"precheck:{r['id']}", c)
        delta = 0.3 if c == "plain" else -0.3 if c in ("captcha", "none") else 0.0
        if delta:
            ctx.db.execute("UPDATE firms SET score=COALESCE(score, 0)+? WHERE id=? AND status='found'",
                           (delta, r["id"]))
    out["seconds"] = round(time.monotonic() - t0, 1)
    ctx.db.log_event("precheck_run", source="finder", data=out)
    return out
