"""One Companies House rate limiter for the whole bot process (STARTUP1, 17 Dec 2026).

Companies House allows 600 requests per 5 minutes per key. Before this, every caller (the checker's company proof,
the finder's Companies House / ICO / RSH runs, officer look-ups ...) asked on its own, from several lane threads at
once. After a restart (six releases on 17 Dec) they all started together, Companies House answered HTTP 429 and 22
firms were rejected 'Companies House HTTP 429, retry later' in 50 minutes (each used one of its 3 retries and waited
6 hours).

Now:
  - every request to api.company-information.service.gov.uk made through the bot's fetcher client passes this
    limiter (httpx event hooks, installed by http.PoliteFetcher): at most SAFE requests in any WINDOW_S seconds,
    a little under Companies House's 600, shared by every thread;
  - a caller waits up to MAX_WAIT_S for a free slot; longer -> CHBusy (an httpx.TransportError) at once;
  - an HTTP 429 (or 'Retry-After') starts a back-off: no request at all until it ends (the window, 5 minutes, or
    what Retry-After says, at most 15 minutes); every request in the meantime -> CHBusy without being sent;
  - the checker treats 'Companies House busy' as 'not checked yet' (the firm goes back to the queue), never as a
    reject (checker.check.check_firm).
Nothing here changes a cap or the day's allowance (finder.ch_requests_per_day): it only spaces requests out.
"""
from __future__ import annotations

import collections
import threading
import time

import httpx

HOST = "api.company-information.service.gov.uk"
LIMIT = 600                 # Companies House: 600 requests per 5 minutes per key
WINDOW_S = 300.0
SAFE = 540                  # our ceiling inside one window (90% of LIMIT: other tools on the same key, clock skew)
MAX_WAIT_S = 20.0           # a caller waits at most this long for a free slot
MAX_BACKOFF_S = 900.0
BUSY = "Companies House busy (rate limit)"


class CHBusy(httpx.TransportError):
    """Companies House can't be asked right now (our limiter is full, or it answered 429): try later."""


class Limiter:
    def __init__(self, safe: int = SAFE, window: float = WINDOW_S, clock=time.monotonic, sleep=time.sleep):
        self.safe, self.window, self.clock, self.sleep = safe, window, clock, sleep
        self._sent: collections.deque[float] = collections.deque()
        self._until = 0.0
        self._lock = threading.Lock()
        self.stats = {"sent": 0, "waited": 0, "busy": 0, "backoffs": 0}

    def reset(self) -> None:
        with self._lock:
            self._sent.clear()
            self._until = 0.0
            self.stats = {"sent": 0, "waited": 0, "busy": 0, "backoffs": 0}

    def backing_off(self) -> float:
        """Seconds left of a 429 back-off (0 = none)."""
        return max(0.0, self._until - self.clock())

    def acquire(self, max_wait: float = MAX_WAIT_S) -> bool:
        """Take one slot. True = send now; False = don't send (back-off running, or no slot within max_wait)."""
        deadline = self.clock() + max(0.0, max_wait)
        waited = False
        while True:
            with self._lock:
                now = self.clock()
                if now < self._until:
                    self.stats["busy"] += 1
                    return False
                while self._sent and now - self._sent[0] >= self.window:
                    self._sent.popleft()
                if len(self._sent) < self.safe:
                    self._sent.append(now)
                    self.stats["sent"] += 1
                    self.stats["waited"] += waited
                    return True
                free_at = self._sent[0] + self.window
            if free_at > deadline:
                with self._lock:
                    self.stats["busy"] += 1
                return False
            waited = True
            self.sleep(max(0.01, free_at - self.clock()))

    def note_429(self, retry_after: str | float | None = None) -> float:
        """Companies House said 'too many requests': back off for Retry-After (if given) or the whole window."""
        try:
            secs = float(retry_after) if retry_after not in (None, "") else self.window
        except (TypeError, ValueError):
            secs = self.window
        secs = min(max(secs, 1.0), MAX_BACKOFF_S)
        with self._lock:
            self._until = max(self._until, self.clock() + secs)
            self.stats["backoffs"] += 1
        return secs


LIMITER = Limiter()


def is_ch(url) -> bool:
    try:
        return httpx.URL(str(url)).host == HOST
    except Exception:                                    # noqa: BLE001
        return False


def _on_request(request: httpx.Request) -> None:
    if request.url.host == HOST and not LIMITER.acquire():
        raise CHBusy(BUSY, request=request)


def _on_response(response: httpx.Response) -> None:
    if response.request.url.host == HOST and response.status_code == 429:
        LIMITER.note_429(response.headers.get("Retry-After"))


def install(client: httpx.Client) -> httpx.Client:
    """Add the limiter's hooks to an httpx client (once). Only Companies House requests are affected."""
    hooks = getattr(client, "event_hooks", None)
    if not isinstance(hooks, dict):          # a stand-in client (tests) without httpx's event hooks: leave it alone
        return client
    req, resp = list(hooks.get("request", [])), list(hooks.get("response", []))
    if _on_request not in req:
        req.append(_on_request)
    if _on_response not in resp:
        resp.append(_on_response)
    client.event_hooks = {**hooks, "request": req, "response": resp}
    return client


def busy_error(e) -> bool:
    """Is this error (or its text) Companies House saying / us knowing it is too busy right now?"""
    if isinstance(e, CHBusy):
        return True
    if isinstance(e, httpx.HTTPStatusError):
        return e.response is not None and e.response.status_code == 429
    return BUSY in str(e) or "Companies House HTTP 429" in str(e)
