"""Read-only: may the bot read a member directory's public listing? (ENH2, 16 Dec; coordinator: a directory source is
built ONLY if robots.txt allows its public listing pages and the site's terms don't forbid automated reading / reuse.)

    python -m leadbot.tools.sitepolicy --source propertymark [--sitemaps 6]

For one directory config (leadbot/finder/directories.py), from the server, nothing stored:
  1. robots.txt: its rules as written, and ALLOWED / DISALLOWED for our user agent for the config's start URLs, the
     listing's own pagination / 'load more' / search URLs found in the page (listed, never requested unless allowed
     and plain pagination), and profile pages;
  2. terms: the site's own terms / legal pages linked from the listing or its home page (polite GETs) - passages about
     automated access, scraping, crawling, data mining, extraction, reuse, copying, commercial use - for a person to read;
  3. the listing as served (static HTML: no JavaScript run, nothing clicked, nothing typed): results count, profile
     links, cards with a postcode -> in London + ~1 hour? already known to us (by name) or new; whether an ALLOWED
     page 2 really shows other members (at most two GETs);
  4. sitemaps named in robots.txt: how many profile pages they list (another allowed way to list members);
  5. verdict: ALLOWED ROUTE (which) with an estimate of in-area members and new ones, or STOP (why).
Polite fetcher with a throw-away cache (robots.txt, honest user agent, per-host delay); database opened read-only.
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from ..robots import Robots

TERMS_LINK = re.compile(r"(?i)\bterms\b|conditions|legal|website use|acceptable use|disclaimer|copyright")
TERMS_WORDS = re.compile(r"(?i)robot|spider|scrap|crawl|automat|data.?min|harvest|extract|re-?use|reproduc|copy|"
                         r"commercial|database|systematic|bulk|download|without (?:our )?(?:prior )?(?:written )?"
                         r"permission|prohibit|not permitted")
FORBID = re.compile(r"(?i)(?:not|prohibit\w*|forbid\w*|without (?:our )?(?:prior )?(?:written )?(?:consent|permission))"
                    r"[^.]{0,160}(?:robot|spider|scrap\w*|crawl\w*|automat\w*|data.?min\w*|harvest\w*|extract\w*|"
                    r"systematic\w*)|(?:robot|spider|scrap\w*|crawl\w*|automat\w*|data.?min\w*|harvest\w*|extract\w*|"
                    r"systematic\w*)[^.]{0,160}(?:not permitted|prohibited|forbidden|without (?:our )?(?:prior )?"
                    r"(?:written )?(?:consent|permission))")
URLISH = re.compile(r"""["'](/[^"'\s<>{}]{2,200}|https?://[^"'\s<>{}]{4,200})["']""")
LISTING_HINT = re.compile(r"(?i)search|load|more|page|result|member|expert|find|ajax|api|json|list|director")
LOCATION_PARAM = re.compile(r"(?i)search|query|location|postcode|town|city|area|region|county|lat|lng|near|q$")
PAGE_PARAM = re.compile(r"(?i)^(?:page|pg|p|start|offset|from|skip|pageno|pagenumber|currentpage)$")
RESULTS = re.compile(r"(?i)([\d,]{2,9})\s+(?:result|member|expert|agent|firm|compan)")
NEXT_OR_MORE = re.compile(r"(?i)^\s*(?:next|next page|load more|show more|more results|›|»|>|\d{1,3})\s*$")


# ---------------------------------------------------------------- robots
def robots(client, base: str) -> tuple[object | None, str, list[str]]:
    """(parser or None = no robots.txt, status words, rule lines as written)."""
    try:
        r = client.get(base + "/robots.txt", timeout=30)
    except Exception as e:                                       # noqa: BLE001
        return None, f"not readable ({type(e).__name__}) -> treated as allowed", []
    if r.status_code != 200:
        return None, f"no robots.txt (HTTP {r.status_code}) -> allowed", []
    rp = Robots()
    rp.parse(r.text.splitlines())
    rules = [ln.strip() for ln in r.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    return rp, "read", rules


def allowed(rp, url: str) -> bool:
    from ..http import USER_AGENT
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


# ---------------------------------------------------------------- page analysis (pure)
def listing_candidates(html: str, base: str) -> list[tuple[str, str]]:
    """[(kind, absolute url)] the listing itself points at: pagination links, 'load more' data attributes, GET search
    forms (one example URL), URL-like strings in inline scripts that look like a listing / search endpoint."""
    host = urlparse(base).netloc
    soup = BeautifulSoup(html or "", "lxml")
    out: list[tuple[str, str]] = []

    def add(kind: str, u: str) -> None:
        u = urljoin(base, u.strip())
        if urlparse(u).scheme in ("http", "https") and urlparse(u).netloc == host and (kind, u) not in out:
            out.append((kind, u))
    for a in soup.find_all("a", href=True):
        q = parse_qs(urlparse(urljoin(base, a["href"])).query)
        if NEXT_OR_MORE.match(a.get_text(" ")) or any(PAGE_PARAM.match(k) for k in q):
            if not a["href"].startswith(("#", "javascript:")):
                add("pagination", a["href"])
    for el in soup.find_all(True):
        for k, v in el.attrs.items():
            if isinstance(v, str) and (k.startswith("data-") or k in ("hx-get", "hx-post", "ng-href")) \
                    and re.match(r"^(?:/|https?://)", v.strip()) and LISTING_HINT.search(v + " " + k):
                add(f"{el.name}[{k}]", v)
    for f in soup.find_all("form"):
        if (f.get("method") or "get").lower() != "get":
            continue
        names = [i.get("name") for i in f.find_all(["input", "select"]) if i.get("name")]
        if names:
            add("search form", (f.get("action") or base) + "?" + "&".join(f"{n}=London" for n in names[:4]))
    for s in soup.find_all("script"):
        if s.get("src"):
            continue
        for m in URLISH.finditer(s.string or s.get_text() or ""):
            u = m.group(1)
            if LISTING_HINT.search(u) and not re.search(r"\.(?:js|css|png|jpe?g|svg|gif|woff2?)(?:\?|$)", u):
                add("script", u)
    return out[:40]


def profile_links(html: str, base: str, rx: str | None) -> list[str]:
    if not rx:
        return []
    host = urlparse(base).netloc
    out = []
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        p = urlparse(u)
        if p.netloc == host and re.search(rx, p.path) and u not in out:
            out.append(u)
    return out


def card_rows(html: str, base: str, rx: str | None) -> list[dict]:
    """Each profile link with the nearest surrounding block that names a postcode: {name, postcode, url}."""
    from ..finder.directories import first_postcode
    if not rx:
        return []
    host = urlparse(base).netloc
    rows, seen = [], set()
    for a in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        if urlparse(u).netloc != host or not re.search(rx, urlparse(u).path) or u in seen:
            continue
        seen.add(u)
        el, pc = a, None
        for _ in range(6):
            el = el.parent
            if el is None:
                break
            pc = first_postcode(" ".join(el.get_text(" ").split()))
            if pc:
                break
        head = el.find(["h2", "h3", "h4", "strong"]) if el is not None else None
        text = " ".join(a.get_text(" ").split())
        if (not text or re.search(r"(?i)^(?:view|see|more|details|profile|read more)\b", text)) and head is not None:
            text = " ".join(head.get_text(" ").split())
        name = text[:80]
        rows.append({"name": name, "postcode": pc, "url": u})
    return rows


def terms_passages(html: str) -> tuple[list[str], list[str]]:
    """(passages worth reading, passages that look like they forbid automated access)."""
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        t.decompose()
    text = " ".join(soup.get_text(" ").split())
    sents = [s.strip() for s in re.split(r"(?<=[.;:])\s+(?=[A-Z(0-9])", text)]
    keep = list(dict.fromkeys(s for s in sents if TERMS_WORDS.search(s)))
    return keep, [s for s in keep if FORBID.search(s)]


# ---------------------------------------------------------------- the report
def report(db, name: str, fetcher=None, sitemaps: int = 6) -> str:
    from ..finder.directories import DIRECTORIES, in_our_areas, sitemap_urls
    from ..finder.store import Store
    from ..finder.directories import terms_off
    if terms_off(name):
        return terms_off(name)
    cfg = next((c for c in DIRECTORIES if c["name"] == name), None)
    if cfg is None:
        return f"no directory config called {name}"
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="sitepolicy_")))
    start = cfg["start_urls"][0].replace("{area}", "London")
    p = urlparse(start)
    base = f"{p.scheme}://{p.netloc}"
    lines = [f"{name}: may the bot read its public listing? (read-only, nothing stored)", f"  start URL: {start}"]

    rp, rstatus, rules = robots(fetcher.client, base)
    lines.append(f"robots.txt ({base}/robots.txt): {rstatus}")
    lines += [f"    {r[:160]}" for r in rules[:40]] + (["    ..."] if len(rules) > 40 else [])
    start_ok = allowed(rp, start)
    lines.append(f"  start URL: {'ALLOWED' if start_ok else 'DISALLOWED'}")

    page = fetcher.get(start) if start_ok else None
    html = page.text if page is not None and page.ok else ""
    if page is not None and not page.ok:
        lines.append(f"  listing page not readable: {page.error or page.block_why or page.status}")

    # terms: links on the listing (else the home page) whose text says terms / legal
    terms_src = html
    if not re.search(TERMS_LINK, html or ""):
        home = fetcher.get(base + "/")
        terms_src = home.text if home.ok else ""
    links = []
    for a in BeautifulSoup(terms_src or "", "lxml").find_all("a", href=True):
        u = urljoin(base + "/", a["href"]).split("#")[0]
        if urlparse(u).netloc == p.netloc and TERMS_LINK.search(a.get_text(" ") + " " + urlparse(u).path) \
                and not re.search(r"(?i)cookie|privacy|complain|accessib", a.get_text(" ") + u) and u not in links:
            links.append(u)
    forbid_any, read_any = [], False
    lines.append(f"Terms: {len(links)} terms / legal page(s) linked" + (f" ({', '.join(links[:4])})" if links else ""))
    for u in links[:4]:
        if not allowed(rp, u):
            lines.append(f"  {u}: DISALLOWED by robots.txt (not read)")
            continue
        t = fetcher.get(u)
        if not t.ok:
            lines.append(f"  {u}: not readable ({t.error or t.block_why or t.status})")
            continue
        read_any = True
        keep, forbid = terms_passages(t.text)
        forbid_any += forbid
        lines.append(f"  {u}: {len(keep)} passages on automated use / reuse, {len(forbid)} that look like a ban")
        lines += [f"    {'!! ' if s in forbid else '> '}{s[:300]}" for s in keep[:10]]

    # the listing as served
    total = RESULTS.search(BeautifulSoup(html or "", "lxml").get_text(" ")) if html else None
    total_n = int(total.group(1).replace(",", "")) if total else None
    profiles = profile_links(html, page.final_url if page else start, cfg.get("profile"))
    rows = card_rows(html, page.final_url if page else start, cfg.get("profile"))
    cands = listing_candidates(html, page.final_url if page else start) if html else []
    lines.append(f"Listing as served (no JavaScript): results stated {total_n if total_n is not None else '?'}, "
                 f"{len(profiles)} profile links, {sum(1 for r in rows if r['postcode'])} with a postcode")
    loc_allowed, page_routes = [], []
    for kind, u in cands:
        ok = allowed(rp, u)
        q = parse_qs(urlparse(u).query)
        is_loc = any(LOCATION_PARAM.search(k) for k in q)
        is_page = any(PAGE_PARAM.match(k) for k in q) or kind == "pagination"
        lines.append(f"  {kind}: {u[:150]} -> {'ALLOWED' if ok else 'DISALLOWED'}"
                     + (" (location search)" if is_loc else " (pagination)" if is_page else ""))
        if ok and is_loc:
            loc_allowed.append(u)
        if ok and is_page and not is_loc:
            page_routes.append(u)
    probe = start + ("&" if "?" in start else "?") + "page=2"
    if allowed(rp, probe) and probe not in page_routes and html:
        page_routes.append(probe)
    paginates = None
    for u in page_routes[:1]:
        two = fetcher.get(u)
        other = set(profile_links(two.text if two.ok else "", two.final_url or u, cfg.get("profile")))
        paginates = bool(other - set(profiles)) if two.ok else False
        lines.append(f"  page 2 check ({u[:120]}): " + (f"{len(other)} profile links, {len(other - set(profiles))} not "
                     f"on page 1 -> {'REAL PAGINATION' if paginates else 'same members (ignored)'}" if two.ok else
                     f"not readable ({two.error or two.block_why or two.status})"))
    if not page_routes:
        lines.append("  page 2 check: no allowed pagination URL")

    # sample: cards -> area -> known
    known = set()
    try:
        known = {Store.norm_name(r["name"]) for r in db.all("SELECT name FROM firms WHERE name IS NOT NULL")} - {None}
    except Exception:                                            # noqa: BLE001 - no firms table (tests)
        pass
    in_area = [r for r in rows if r["postcode"] and in_our_areas(r["postcode"])]
    new = [r for r in in_area if Store.norm_name(r["name"]) not in known]
    if rows:
        lines.append(f"  cards on page 1: {len(rows)}; postcode {sum(1 for r in rows if r['postcode'])}; in London + ~1 h "
                     f"{len(in_area)}; of those new to us (by name) {len(new)}")
        lines += [f"    {r['name'][:40]:40} {r['postcode'] or '-':9} "
                  f"{'IN AREA' if r in in_area else 'outside' if r['postcode'] else 'no postcode'}"
                  f"{' new' if r in new else ''}" for r in rows[:15]]

    # sitemaps named in robots.txt
    sm_profiles = 0
    sms = [r.split(":", 1)[1].strip() for r in rules if r.lower().startswith("sitemap:")]
    lines.append(f"Sitemaps in robots.txt: {len(sms)}")
    todo, done = list(sms), 0
    while todo and done < max(0, sitemaps):
        u = todo.pop(0)
        if not allowed(rp, u):
            lines.append(f"  {u}: DISALLOWED")
            continue
        sm = fetcher.get(u)
        done += 1
        locs = sitemap_urls(sm.text) if sm.ok else []
        child = [x for x in locs if re.search(r"\.xml(?:\.gz)?$", x)]
        prof = [x for x in locs if cfg.get("profile") and re.search(cfg["profile"], urlparse(x).path)]
        sm_profiles += len(prof)
        todo += [c for c in child if c not in todo]
        lines.append(f"  {u}: {len(locs)} URLs, {len(child)} child sitemaps, {len(prof)} profile pages"
                     + ("" if sm.ok else f" (not readable: {sm.error or sm.status})"))
    profile_ok = bool(profiles) and allowed(rp, profiles[0])

    # verdict
    lines.append("Verdict")
    lines.append("  location search (the listing's own area filter): "
                 + (f"ALLOWED ({loc_allowed[0][:120]})" if loc_allowed else "none allowed"))
    lines.append("  pagination of the full list: " + ("ALLOWED and real" if paginates else
                                                       "allowed but shows the same members" if paginates is False else
                                                       "none allowed"))
    lines.append(f"  profile pages: {'ALLOWED' if profile_ok else 'not allowed / none seen'}; in sitemaps: {sm_profiles}")
    lines.append("  terms: " + ("not found / not read - a person must read them before anything is built" if not read_any
                                else f"{len(forbid_any)} passage(s) look like a ban on automated access (marked !!)"
                                if forbid_any else "read; no passage banning automated access found (a person "
                                                   "still reads the passages above)"))
    route = ("location search" if loc_allowed else "full-list pagination" if paginates else
             "profile sitemap" if sm_profiles and profile_ok else None)
    if not start_ok:
        lines.append("  => STOP: robots.txt refuses the listing page itself.")
    elif forbid_any:
        lines.append("  => STOP: the terms look like they forbid automated reading (see !! passages).")
    elif route is None:
        lines.append(f"  => STOP: no allowed way to list members past the first page ({len(profiles)} profiles as "
                     f"served); nothing to build.")
    else:
        share = len(in_area) / max(1, sum(1 for r in rows if r["postcode"]))
        new_share = len(new) / max(1, len(in_area))
        est = f"; estimate ~{round((total_n or 0) * share)} in-area members, ~{round((total_n or 0) * share * new_share)}" \
              f" new to us (page-1 shares {share:.0%} / {new_share:.0%})" if total_n and rows else ""
        lines.append(f"  => ALLOWED ROUTE: {route}{est}. Build only after a person has read the terms passages.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from ..finder.directories import DIRECTORIES
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.sitepolicy",
                                 description="Read-only: robots.txt, terms and listing check for a directory config.")
    ap.add_argument("--source", required=True, choices=[c["name"] for c in DIRECTORIES])
    ap.add_argument("--sitemaps", type=int, default=6, help="sitemap files read at most (default 6, max 10)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(Path(a.db) if a.db else load_settings().db_path)
    print(report(db, a.source, sitemaps=min(max(a.sitemaps, 0), 10)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
