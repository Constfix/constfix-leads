"""Polite web fetcher: honest user agent, robots.txt, per-host delay, disk cache, size cap.

If a site blocks us (403/429/captcha page), we skip it. No stealth, no proxies, no retries to dodge blocks.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from .robots import Robots  # ENH2: RFC 9309 rules ('*', '$', longest match), also on Python 3.12

# Honest bot identity. The contact part comes from the environment (set on the server).
USER_AGENT = "ConstFixLeadBot/1.0 (+{})".format(os.environ.get("LEADBOT_UA_CONTACT", "constfix.co.uk"))
MAX_BYTES = 2_000_000
BLOCK_MARKERS = ("cf-chl", "captcha", "are you a robot", "access denied", "verify you are human")
# BACKLOG 16 Dec ('site unreachable or blocks bots (blocked)' x237): on a page that is NOT a refusal (404, 500, 503...)
# only a challenge / refusal page's own words make it 'blocked'. The word 'captcha' alone is on every page of many
# sites (a reCAPTCHA script in the footer): a 404 or 500 with it is that HTTP error, not a site turning bots away.
STRONG_MARKERS = ("cf-chl", "challenge-platform", "are you a robot", "verify you are human", "access denied",
                  "just a moment")


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    text: str            # raw HTML/text
    blocked: bool = False
    error: str | None = None
    block_why: str | None = None     # 'HTTP 403' | 'HTTP 429' | 'HTTP 401' | 'challenge page' (16 Dec)

    @property
    def ok(self) -> bool:
        return self.status == 200 and not self.blocked and self.error is None


class PoliteFetcher:
    def __init__(self, cache_dir: Path, per_host_delay: float = 3.0, cache_days: int = 14,
                 client: httpx.Client | None = None):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.per_host_delay = per_host_delay
        self.cache_seconds = cache_days * 86400
        self._last: dict[str, float] = {}
        self._robots: dict[str, Robots | None] = {}
        self.client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-GB,en;q=0.8"},
            follow_redirects=True, timeout=20.0,
        )
        from . import ch_rate             # STARTUP1: one shared Companies House rate limiter for every caller
        ch_rate.install(self.client)

    # ---------- robots ----------
    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp: Robots | None = Robots()
            try:
                r = self.client.get(base + "/robots.txt")
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                else:
                    rp = None   # no robots.txt = allowed
            except (httpx.HTTPError, httpx.InvalidURL):
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    # ---------- fetch ----------
    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.per_host_delay:
                time.sleep(self.per_host_delay - gap)
        self._last[host] = time.monotonic()

    def get(self, url: str, use_cache: bool = True) -> Page:
        cp = self._cache_path(url)
        if use_cache and cp.exists() and time.time() - cp.stat().st_mtime < self.cache_seconds:
            return Page(**json.loads(cp.read_text()))
        if not self.allowed(url):
            return Page(url, url, 0, "", error="robots.txt disallows")
        host = urlparse(url).netloc
        self._wait(host)
        try:
            with self.client.stream("GET", url) as r:
                chunks, size = [], 0
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
                text = raw.decode(r.encoding or "utf-8", errors="replace")
                status, final = r.status_code, str(r.url)
        except (httpx.HTTPError, httpx.InvalidURL) as e:     # InvalidURL: a malformed redirect (ENH1 16 Dec)
            return Page(url, url, 0, "", error=type(e).__name__)
        low = text[:20000].lower()
        why = f"HTTP {status}" if status in (401, 403, 429) else \
            "challenge page" if status != 200 and any(m in low for m in STRONG_MARKERS) else None
        page = Page(url, final, status, text, blocked=why is not None, block_why=why)
        if page.ok:
            cp.write_text(json.dumps(page.__dict__))
        return page

    def get_json(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
                 auth: Any = None) -> Any:
        """For official APIs (no robots check, no cache)."""
        r = self.client.get(url, params=params, headers=headers, auth=auth)
        r.raise_for_status()
        return r.json()


def absolute(base: str, href: str) -> str:
    return urljoin(base, href)
