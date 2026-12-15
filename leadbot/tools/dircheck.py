"""Live check for a directory config (run on the server, read-only):

    python -m leadbot.tools.dircheck "<listing url>" [cards selector] [card_name selector]
    python -m leadbot.tools.dircheck --links "<url>"     # same-site links with a query string or a profile-like path
                                                         # (shows filter IDs such as ?businessCategories=12)
    python -m leadbot.tools.dircheck --options "<url>"   # every <select>: name, then value = label per option
                                                         # (filter IDs that are form options, not links: FIA)
    python -m leadbot.tools.dircheck --profile <config name> "<profile url>"
                                                         # what that directory config takes from one profile page:
                                                         # name, website, postcode, company no, kept or why not
    python -m leadbot.tools.dircheck --cards <config name> "<listing url>"
                                                         # that config's cards on one page: name, postcode,
                                                         # website, kept or why not (FIA, TPI)
    python -m leadbot.tools.dircheck --xhr "<url>" ["<input selector>" "<text>"]
                                                         # headless browser (robots.txt checked, honest user agent):
                                                         # optionally type <text> into the search box and press
                                                         # Enter, then list the XHR/fetch calls the page made, with
                                                         # status, content type and the start of each JSON reply

Fetches the page politely (robots.txt, honest user agent, per-host delay), finds the repeated element around each
external website link, and suggests "cards" / "card_name" selectors for leadbot/finder/directories.py. With selectors
given, it shows what the crawler would extract (name -> website) and the next-page link. Nothing is stored.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from leadbot.db import norm_domain
from leadbot.finder.directories import NEXT_TEXT, cards, own_website, parse
from leadbot.finder.store import site_blocked


def _sel(el) -> str:
    cls = [c for c in (el.get("class") or []) if not re.search(r"\d{3,}", c)]
    return el.name + ("." + ".".join(cls[:2]) if cls else "")


def external_links(soup, base: str) -> list:
    host = norm_domain(base)
    out = []
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"])
        d = norm_domain(u)
        if urlparse(u).scheme in ("http", "https") and d and d != host and not site_blocked(d):
            out.append(a)
    return out


def suggest(html: str, base: str, top: int = 3) -> list[tuple[str, int]]:
    """Candidate card selectors: ancestors that repeat once per external link. [(selector, count)]"""
    soup = BeautifulSoup(html or "", "lxml")
    links = external_links(soup, base)
    counts: Counter = Counter()
    for a in links:
        el = a
        for _ in range(6):
            el = el.parent
            if el is None or el.name in ("body", "html", "[document]"):
                break
            counts[_sel(el)] += 1
    n = len(links)
    good = [(s, c) for s, c in counts.items() if c >= max(3, n // 2) and not s.startswith(("ul", "ol", "main", "section"))]
    # prefer the deepest repeated wrapper: one card per link, so count close to the number of links
    good.sort(key=lambda sc: (abs(sc[1] - n), -len(sc[0])))
    return good[:top]


def first_card_children(html: str, selector: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html or "", "lxml")
    card = soup.select_one(selector)
    if card is None:
        return []
    out = []
    for el in card.find_all(True):
        t = " ".join(el.get_text(" ").split())
        if t and len(t) < 120 and el.name not in ("ul", "ol", "li", "a") and not el.find(True):
            out.append((_sel(el), t))
    return out[:8]


def site_links(html: str, base: str, limit: int = 80) -> list[tuple[str, str]]:
    """Same-site links that carry a query string or look like a profile: [(url, text)]."""
    host = norm_domain(base)
    links, _ = parse(html, base)
    out = []
    for u, t in links:
        pu = urlparse(u)
        if norm_domain(u) == host and (pu.query or re.search(r"/(company|member|members|office|firm|profile)s?/", pu.path)):
            out.append((u, t))
    return list(dict.fromkeys(out))[:limit]


def select_options(html: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(select name or id, [(option value, label)])] for every <select> on the page."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    for s in soup.find_all("select"):
        opts = [(o.get("value", ""), " ".join(o.get_text(" ").split())) for o in s.find_all("option")]
        out.append((s.get("name") or s.get("id") or "?", opts))
    return out


def _profile(ctx, name: str, url: str) -> int:
    from leadbot.finder.directories import DIRECTORIES, clean_url, profile_details
    cfg = next((c for c in DIRECTORIES if c["name"] == name), None)
    if cfg is None:
        print("no directory config called", name)
        return 2
    page = ctx.fetcher.get(clean_url(url), use_cache=False)
    print(f"status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
    if not page.ok:
        return 1
    d = profile_details(ctx, cfg, page.text, page.final_url, urlparse(page.final_url).netloc)
    for k in ("name", "website", "postcode", "company_no"):
        print(f"  {k:10} {d[k]}")
    print("  kept" if not d["why"] else f"  dropped: {d['why']}")
    return 0


def _cards(ctx, name: str, url: str) -> int:
    from leadbot.finder.directories import DIRECTORIES, card_verdict, cards_of
    cfg = next((c for c in DIRECTORIES if c["name"] == name), None)
    if cfg is None or not (cfg.get("cards") or cfg.get("card_heading")):
        print("no card-style directory config called", name)
        return 2
    page = ctx.fetcher.get(url, use_cache=False)
    print(f"status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
    if not page.ok:
        return 1
    got = cards_of(cfg, page)
    host = urlparse(page.final_url).netloc
    print(f"{len(got)} cards, {sum(1 for c in got if not card_verdict(cfg, c, host)[1])} kept")
    for c in got:
        site, why = card_verdict(cfg, c, host)
        print(f"  {c['name'][:44]:44} {c['postcode'] or '-':9} {site or '-':38} {why or 'kept'}")
    return 0


def _xhr(ctx, url: str, selector: str | None, text: str | None) -> int:
    from leadbot.finder.render import Renderer
    r = Renderer(ctx)
    calls: list[tuple] = []

    def on_response(resp):
        req = resp.request
        if req.resource_type not in ("xhr", "fetch"):
            return
        ctype = resp.headers.get("content-type", "")
        body = ""
        if "json" in ctype:
            try:
                body = resp.text()[:300]
            except Exception:
                body = "(unreadable)"
        calls.append((req.method, resp.status, ctype.split(";")[0], req.url, (req.post_data or "")[:200], body))

    try:
        r._start()
        r._page.on("response", on_response)
        page = r.get(url)
        print(f"status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
        if page.ok and selector and text:
            r._page.fill(selector, text)
            r._page.keyboard.press("Enter")
            try:
                r._page.wait_for_load_state("networkidle", timeout=15_000)
            except Exception:
                pass
        for method, status, ctype, u, post, body in calls:
            print(f"  {method} {status} {ctype} {u}")
            if post:
                print(f"      post: {post}")
            if body:
                print(f"      json: {body}")
        if not calls:
            print("  no XHR/fetch calls seen")
    finally:
        r.close()
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    mode = argv[0] if argv[0].startswith("--") else ""
    show_links = mode == "--links"
    if mode:
        argv = argv[1:]
    from leadbot.context import build_context
    ctx = build_context()
    if mode == "--profile":
        return _profile(ctx, argv[0], argv[1])
    if mode == "--cards":
        return _cards(ctx, argv[0], argv[1])
    if mode == "--xhr":
        return _xhr(ctx, argv[0], argv[1] if len(argv) > 2 else None, argv[2] if len(argv) > 2 else None)
    url = argv[0]
    page = ctx.fetcher.get(url, use_cache=False)
    print(f"status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
    if not page.ok:
        return 1
    soup = BeautifulSoup(page.text, "lxml")
    if mode == "--options":
        for name, opts in select_options(page.text):
            print(f"select {name}:")
            for v, label in opts:
                print(f"    {v!r:>12} = {label}")
        return 0
    if show_links:
        for u, t in site_links(page.text, page.final_url):
            print(f"  {t[:40]:40} {u}")
        return 0
    print("external website links on page:", len(external_links(soup, page.final_url)))
    for sel, c in suggest(page.text, page.final_url):
        print(f"  cards candidate: {sel!r} x{c}")
        for s, t in first_card_children(page.text, sel)[:6]:
            print(f"      {s:30} {t[:80]}")
    links, _ = parse(page.text, page.final_url)
    nxt = next((u for u, t in links if re.search(NEXT_TEXT, t) or re.fullmatch(r"(?i)\s*next\s*", t)), None)
    print("next page link:", nxt)
    if len(argv) >= 2:
        host = urlparse(page.final_url).netloc
        got = cards(page.text, page.final_url, argv[1], argv[2] if len(argv) > 2 else None)
        print(f"with cards={argv[1]!r} card_name={argv[2] if len(argv) > 2 else None!r}: {len(got)} cards")
        for name, cl in got[:8]:
            print(f"   {name[:50]:50} -> {own_website(cl, host)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
