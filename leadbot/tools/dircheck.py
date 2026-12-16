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
    python -m leadbot.tools.dircheck --source <config name> --anchors  # every link on the config's first listing
                                                         # page with its container path and whether it matches the
                                                         # profile pattern (to choose a 'scope'); read-only
    python -m leadbot.tools.dircheck --source <config name> [--pages 2] [--profiles 8] [--calls]
                                                         # the whole config end to end, as discovery would run it:
                                                         # up to --pages listing pages / sitemaps, then up to
                                                         # --profiles profiles from each (in crawl order), one line
                                                         # per firm (kept or why not) and a yield summary.
                                                         # --calls: open the first start URL in the headless browser,
                                                         # click "Next" once if there is one, and list the XHR/fetch
                                                         # calls (finds the endpoint behind a JavaScript search).
                                                         # Allowed through the diagnostics channel (no URL needed).

Fetches the page politely (robots.txt, honest user agent, per-host delay), finds the repeated element around each
external website link, and suggests "cards" / "card_name" selectors for leadbot/finder/directories.py. With selectors
given, it shows what the crawler would extract (name -> website) and the next-page link. Nothing is stored: no
firms, no 'seen' marks, no cursors; --source and --profile skip the name -> domain guess (it keeps a lookup cache).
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
    from leadbot.finder.directories import terms_off
    if terms_off(name):
        print(terms_off(name))
        return 2
    from leadbot.finder.directories import DIRECTORIES, clean_url, profile_details
    cfg = next((c for c in DIRECTORIES if c["name"] == name), None)
    if cfg is None:
        print("no directory config called", name)
        return 2
    page = ctx.fetcher.get(clean_url(url), use_cache=False)
    print(f"status {page.status} blocked={page.blocked} error={page.error} final={page.final_url}")
    if not page.ok:
        return 1
    d = profile_details(ctx, cfg, page.text, page.final_url, urlparse(page.final_url).netloc, guess=False)
    for k in ("name", "website", "postcode", "company_no", "segment", "services"):
        if k in ("name", "website", "postcode", "company_no") or d.get(k):
            print(f"  {k:10} {(d[k] or '')[:150] if isinstance(d[k], str) else d[k]}")
    print("  kept" if not d["why"] else f"  dropped: {d['why']}")
    return 0


def _config(ctx, name: str) -> tuple[dict | None, str]:
    """The config discovery would use (tunables 'directories' if set, else built-in) and where it came from."""
    from leadbot.finder.directories import DIRECTORIES
    in_use = ctx.tunables.get("directories", default=None)
    if in_use:
        cfg = next((c for c in in_use if c.get("name") == name), None)
        if cfg is not None:
            return cfg, "tunables 'directories'"
        built = next((c for c in DIRECTORIES if c["name"] == name), None)
        return built, ("built-in, BUT tunables 'directories' is set and doesn't list it: discovery won't run it"
                       if built else "")
    cfg = next((c for c in DIRECTORIES if c["name"] == name), None)
    return cfg, "built-in"


def _line(name: str, postcode, company_no, segment, website, verdict: str) -> str:
    return (f"  {(name or '?')[:40]:40} {postcode or '-':9} {company_no or '-':8} {(segment or '-')[:12]:12} "
            f"{(website or '-')[:40]:40} {verdict}")


def _source(ctx, name: str, pages: int = 2, profiles: int = 8) -> int:
    """One directory config end to end, read-only: listing pages (or sitemaps) -> cards / profiles -> verdicts."""
    from leadbot.finder.directories import terms_off
    if terms_off(name):
        print(terms_off(name))
        return 2
    from leadbot.finder import directories as d
    pages, profiles = max(1, min(int(pages), 3)), max(0, min(int(profiles), 20))
    cfg, origin = _config(ctx, name)
    if cfg is None:
        from leadbot.finder.directories import DIRECTORIES
        print(f"no directory config called {name!r}; known: " + ", ".join(c["name"] for c in DIRECTORIES))
        return 2
    print(f"{name}: {'ON' if cfg.get('enabled', True) else 'off'} ({origin}); source tag directory:{name}; "
          f"segment {cfg.get('segment')}; {'sitemap' if cfg.get('sitemap') else 'cards' if cfg.get('cards') or cfg.get('card_heading') else 'profiles'}"
          f"{'; headless browser' if cfg.get('render') else ''}")
    blocked_until = ctx.db.kv_get(f"dir_blocked:{name}")
    if blocked_until:
        print(f"  dir_blocked until {blocked_until}")
    urls = d._start_urls(ctx, cfg)
    print(f"  {len(urls)} start URL(s); reading up to {pages} listing page(s), {profiles} profile(s) each")
    fetcher = d._Pages(ctx)
    why: Counter = Counter()
    n_pages = n_items = kept = with_no = 0
    seen_pages: set[str] = set()
    try:
        for start, _area in urls:
            nxt = start
            while nxt and n_pages < pages and nxt not in seen_pages:
                seen_pages.add(nxt)
                page = fetcher.get(cfg, nxt) if cfg.get("render") else ctx.fetcher.get(nxt, use_cache=False)
                n_pages += 1
                print(f"page {n_pages}: {nxt}\n  status {page.status} blocked={page.blocked} error={page.error} "
                      f"final={page.final_url} size={len(page.text or '')}")
                if not page.ok:
                    break
                links, _ = d.parse(page.text, page.final_url, cfg.get("scope"))
                host = urlparse(page.final_url).netloc
                if cfg.get("cards") or cfg.get("card_heading"):
                    got = d.cards_of(cfg, page)
                    print(f"  {len(got)} cards")
                    for c in got:
                        site, w = d.card_verdict(cfg, c, host)
                        n_items += 1
                        kept += not w
                        why[w or "kept"] += 1
                        print(_line(c["name"], c["postcode"], None, cfg.get("segment"), site, w or "kept"))
                else:
                    cands = d._profiles_of(ctx, cfg, page, links, host)
                    if cfg.get("sitemap"):
                        total = len(d.sitemap_urls(page.text))
                        first = sum(1 for _, _, s in cands if not s)
                        print(f"  sitemap: {total} URLs; {len(cands)} pass the slug filters ({first} name a place, "
                              f"{len(cands) - first} second pass); {sum(1 for u, _, _ in cands if d._seen_recently(ctx, cfg, u))}"
                              f" fetched in the last {d.SEEN_DAYS} days")
                    else:
                        print(f"  {len(cands)} profile links")
                    for prof, listed, second in cands[:profiles]:
                        pp = fetcher.get(cfg, prof) if cfg.get("render_profiles", cfg.get("render")) else \
                            ctx.fetcher.get(prof, use_cache=False)
                        n_items += 1
                        if not pp.ok:
                            why[f"status {pp.status}"] += 1
                            print(f"  {prof}  status {pp.status} blocked={pp.blocked} error={pp.error}")
                            continue
                        x = d.profile_details(ctx, cfg, pp.text, pp.final_url, host, listed, guess=False)
                        verdict = x["why"] or "kept"
                        kept += not x["why"]
                        with_no += bool(not x["why"] and x["company_no"])
                        why[verdict] += 1
                        print(_line(x["name"], x["postcode"], x["company_no"], x["segment"], x["website"],
                                    verdict + (" [2nd pass]" if second else "")))
                        if cfg.get("keep_section") and x["why"] in ("services not ours", None):
                            print("      services: " + ((x["services"] or "(empty)")[:140] if x["services"] is not None
                                                        else "(no services heading on the page)"))
                if cfg.get("sitemap"):
                    break
                all_links = d.parse(page.text, page.final_url)[0] if cfg.get("scope") else links
                nxt = next((u for u, t in all_links if re.search(cfg.get("next", NEXT_TEXT), t)), None)
            if n_pages >= pages:
                break
    finally:
        fetcher.close()
    card_mode = bool(cfg.get("cards") or cfg.get("card_heading"))
    fetched = n_pages + (0 if card_mode else n_items)
    summary = f"summary {name}: {n_pages} listing page(s), {n_items} firm(s) checked, {kept} kept"
    if with_no:
        summary += f" ({with_no} with a company number)"
    if fetched:
        summary += f"; {fetched} page fetch(es) -> {kept / fetched:.2f} kept per fetched page"
    print(summary)
    print("  why: " + (", ".join(f"{k} {v}" for k, v in why.most_common()) or "-"))
    return 0


NEXT_BUTTON = re.compile(r"(?i)^\s*(next|next page|next\s*>|›|»|>)\s*$")


def _calls(ctx, name: str) -> int:
    """Open the config's first start URL in the headless browser, click 'Next' once if there is one, and list the
    XHR/fetch calls the page made (method, status, type, URL, post data, start of a JSON reply)."""
    from leadbot.finder.directories import terms_off
    if terms_off(name):
        print(terms_off(name))
        return 2
    from leadbot.finder import directories as d
    cfg, origin = _config(ctx, name)
    if cfg is None:
        print("no directory config called", name)
        return 2
    url = d._start_urls(ctx, cfg)[0][0]
    print(f"{name} ({origin}): {url}")

    def click_next(page) -> None:
        for el in page.query_selector_all("a, button"):
            try:
                if NEXT_BUTTON.match(el.inner_text() or ""):
                    print(f"  clicking {el.inner_text().strip()!r}")
                    el.click(timeout=5_000)
                    page.wait_for_load_state("networkidle", timeout=15_000)
                    return
            except Exception as e:                  # a stale or hidden element: try the next one
                print(f"  click failed: {type(e).__name__}")
        print("  no 'Next' link or button found")

    return _xhr(ctx, url, None, None, action=click_next)


def _path(el, depth: int = 4) -> str:
    """'div#members > ul.list > li' - the element's nearest ancestors, for choosing a scope selector."""
    out = []
    while el is not None and el.name not in (None, "[document]", "html", "body") and len(out) < depth:
        ident = f"#{el.get('id')}" if el.get("id") and not re.search(r"\d{3,}", el.get("id")) else ""
        out.append(_sel(el) + ident)
        el = el.parent
    return " > ".join(reversed(out))


def anchors(html: str, base: str, profile_rx: str | None, limit: int = 120) -> list[str]:
    """BUG1 16 Dec: every link on the page with its container path, whether it matches the config's profile pattern,
    and the most common containers of the matching links - to choose a 'scope' (ARHM read menu pages as members)
    or see why a page gives no profile links (ATaC). Read-only."""
    soup = BeautifulSoup(html or "", "lxml")
    host = norm_domain(base)
    rows, prof_paths = [], Counter()
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        pu = urlparse(u)
        if pu.scheme not in ("http", "https"):
            continue
        same = norm_domain(u) == host
        hit = bool(same and profile_rx and re.search(profile_rx, pu.path))
        where = _path(a.parent)
        if hit:
            prof_paths[where] += 1
        rows.append(f"  {'P' if hit else ' '} {'site' if same else 'ext '} {' '.join(a.get_text(' ').split())[:34]:34} "
                    f"{(pu.path + ('?' + pu.query if pu.query else ''))[:60] if same else u[:60]:60} [{where}]")
    blocks = Counter(_path(el, 3) for el in soup.find_all(["li", "div", "article", "tr", "p"])
                     if re.search(r"(?i)@|\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b|\btel\b|\bphone\b", el.get_text(" "))
                     and not el.find(["li", "div", "article", "tr"]))
    out = [f"{len(rows)} links; matching the profile pattern {sum(prof_paths.values())}"]
    out += [f"  profile links under [{p}]: {c}" for p, c in prof_paths.most_common(6)]
    out += [f"  blocks with an email / postcode / phone: [{p}] x{c}" for p, c in blocks.most_common(5)]
    return out + rows[:limit]


def _anchors(ctx, name: str) -> int:
    from leadbot.finder.directories import terms_off
    if terms_off(name):
        print(terms_off(name))
        return 2
    from leadbot.finder import directories as d
    cfg, origin = _config(ctx, name)
    if cfg is None:
        print("no directory config called", name)
        return 2
    url = d._start_urls(ctx, cfg)[0][0]
    page = ctx.fetcher.get(url, use_cache=False)
    print(f"{name} ({origin}): {url}\nstatus {page.status} blocked={page.blocked} error={page.error} "
          f"final={page.final_url}")
    if not page.ok:
        return 1
    print("\n".join(anchors(page.text, page.final_url, cfg.get("profile"))))
    for sel, c in suggest(page.text, page.final_url):
        print(f"  cards candidate: {sel!r} x{c}")
    return 0


def _cards(ctx, name: str, url: str) -> int:
    from leadbot.finder.directories import terms_off
    if terms_off(name):
        print(terms_off(name))
        return 2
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


def _xhr(ctx, url: str, selector: str | None, text: str | None, action=None) -> int:
    from leadbot.finder.directories import RENDERER
    r = RENDERER(ctx)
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
        if page.ok and action is not None:
            action(r._page)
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
    if "--source" in argv:
        import argparse
        p = argparse.ArgumentParser(prog="python -m leadbot.tools.dircheck")
        p.add_argument("--source", required=True)
        p.add_argument("--pages", type=int, default=2)
        p.add_argument("--profiles", type=int, default=8)
        p.add_argument("--calls", action="store_true")
        p.add_argument("--anchors", action="store_true")
        a = p.parse_args(argv)
        from leadbot.finder.directories import terms_off
        if terms_off(a.source):                       # REVIEW1 S5: every --source mode, before anything is built
            print(terms_off(a.source))
            return 2
        from leadbot.context import build_context
        ctx = build_context()
        if a.anchors:
            return _anchors(ctx, a.source)
        return _calls(ctx, a.source) if a.calls else _source(ctx, a.source, a.pages, a.profiles)
    mode = argv[0] if argv[0].startswith("--") else ""
    show_links = mode == "--links"
    if mode not in ("", "--links", "--options", "--profile", "--cards", "--xhr"):
        print(f"unknown option {mode}\n{__doc__}")
        return 2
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
