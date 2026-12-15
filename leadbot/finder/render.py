"""Headless Chromium for directory pages that only show results after JavaScript runs (Playwright sync API).

Honest: the bot's own user agent, no stealth, no proxies. robots.txt is checked (through PoliteFetcher) before
every page, with the same per-host delay as plain fetches. A challenge / CAPTCHA page counts as blocked: we
leave, we never solve it. Use from one thread, open -> get ... -> close (directories.discover does this).
"""
from __future__ import annotations

import os
import time
from urllib.parse import urlparse

from ..http import BLOCK_MARKERS, USER_AGENT, Page

CHALLENGE = ("just a moment", "attention required", "verify you are human", "are you a robot", "security check",
             "ddos-guard", "pardon our interruption", "bot verification")


class Renderer:
    def __init__(self, ctx, delay: float | None = None, timeout_ms: int = 20_000):
        self.ctx = ctx
        self.delay = max(3.0, ctx.fetcher.per_host_delay) if delay is None else delay
        self.timeout_ms = timeout_ms
        self._pw = self._browser = self._page = None
        self._last: dict[str, float] = {}
        self.pages = 0

    def _start(self) -> None:
        from playwright.sync_api import sync_playwright
        kw: dict = {"headless": True}
        if os.environ.get("CHROME_PATH"):
            kw["executable_path"] = os.environ["CHROME_PATH"]
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(**kw)
        context = self._browser.new_context(user_agent=USER_AGENT, locale="en-GB", viewport={"width": 1280,
                                                                                             "height": 900})
        self._page = context.new_page()

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None and time.monotonic() - last < self.delay:
            time.sleep(self.delay - (time.monotonic() - last))
        self._last[host] = time.monotonic()

    def get(self, url: str, wait_for: str | None = None) -> Page:
        if not self.ctx.fetcher.allowed(url):
            return Page(url, url, 0, "", error="robots.txt disallows")
        self._wait(urlparse(url).netloc)
        try:
            if self._page is None:
                self._start()
            resp = self._page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            try:
                if wait_for:
                    self._page.wait_for_selector(wait_for, timeout=self.timeout_ms)
                else:
                    self._page.wait_for_load_state("networkidle", timeout=8_000)
            except Exception:
                pass                    # show what has loaded so far
            html, final = self._page.content(), self._page.url
            status = resp.status if resp else 0
            title = (self._page.title() or "").lower()
        except Exception as e:
            return Page(url, url, 0, "", error=type(e).__name__)
        self.pages += 1
        low = html[:20000].lower()
        blocked = (status in (401, 403, 429) or any(c in title for c in CHALLENGE)
                   or (status != 200 and any(m in low for m in BLOCK_MARKERS)))
        return Page(url, final, status, html, blocked=blocked)

    def close(self) -> None:
        for closer in (lambda: self._browser and self._browser.close(), lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:
                pass
        self._pw = self._browser = self._page = None
