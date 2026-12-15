"""Generic, config-driven, best-effort directory crawler (free source).

Each directory config: start URL templates (optionally per area), a regex for member/profile links on listing
pages, an optional scope selector ("tag", ".class", "#id" or "tag.class") limiting where links are read, a regex
for the "next page" link text, and how to spot the firm's own website on a profile page. Everything goes through
PoliteFetcher.get (robots.txt, honest user agent, per-host delay, cache). A directory that blocks us is skipped
for 30 days: no stealth, no proxies. Config can be overridden without code via tunables key 'directories'.

Directories that only show results after JavaScript runs use "render": True: pages are opened in headless
Chromium (render.Renderer: same robots.txt check and per-host delay, honest user agent, never solves a CAPTCHA).
"cards": a CSS selector for result cards that already show each firm's name and website link (no profile pages);
"card_name": selector for the name inside a card; "wait_for": selector to wait for after loading.

ALL CONFIGS BELOW NEED A LIVE CHECK: URLs and link patterns are best guesses written without network access.
Every built-in config is "enabled": False until it has been checked live; turn one on with enable(ctx, name)
(copies the built-in list into tunables 'directories' with that one enabled), and give tunables
sources.directories a weight above 0.
"""
from __future__ import annotations

import re
from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup

from ..db import norm_domain
from . import keywords
from .store import Store, site_blocked


def _renderer(ctx):
    from .render import Renderer
    return Renderer(ctx)


RENDERER = _renderer        # tests swap this for a fake

WEBSITE_TEXT = r"(?i)\bwebsite\b|visit (our |their )?site|\bwww\.|^https?://"
NEXT_TEXT = r"(?i)^\s*(next|next page|›|»|>)\s*$"

DIRECTORIES = [
    # Researched 15 Dec (agent 6, docs/DIRECTORY_CONFIGS.md). Every entry: LIVE CHECK NEEDED, enabled False.
    # TPI (ARMA + IRPM): server-rendered member cards with name, address, website link, phone. 169 in London,
    # 211 in the South East (15 Dec). No profile pages: use "cards". robots.txt: no Disallow lines.
    # LIVE CHECK: run deploy/dircheck.py on the London URL to confirm the card / name selectors below.
    {"name": "tpi", "enabled": False, "render": False, "segment": "core",
     "firm_type": "block / estate manager (TPI member)", "areas": None,
     "start_urls": ["https://www.tpi.org.uk/tpi-community/member-directory/?region=London&q=&services=&page=1",
                    "https://www.tpi.org.uk/tpi-community/member-directory/?region=South+East&q=&services=&page=1",
                    "https://www.tpi.org.uk/tpi-community/member-directory/?region=East+of+England&q=&services=&page=1"],
     "cards": "li.member, div.member, article.member, .member-card, .directory-item, .listing-item",
     "card_name": ".member-name, .name, .title, h2, h3, h4, strong",
     "profile": r"^$", "scope": None, "next": r"(?i)^\s*next\s*$"},
    # TPO find-a-member: results load with JavaScript (empty "Search results will appear here" placeholder).
    # Cards show company name AND company number (free corporate check). robots.txt: Allow / for general bots
    # (only AI-training bots blocked). LIVE CHECK: open the page in a browser, search a town, note the XHR
    # endpoint (likely /wp-json/... or admin-ajax.php) and its JSON shape; until then this stays off.
    {"name": "tpo", "enabled": False, "render": True, "segment": "core", "firm_type": "agent (TPO member)",
     "areas": "boroughs+towns", "start_urls": ["https://www.tpos.co.uk/find-a-member/?location={area}"],
     "profile": r"/(find-a-)?member/[\w-]+/?\d*", "scope": None, "wait_for": "a[href*='member']"},
    # Property Redress Scheme: single-lookup form, no list. Off for good.
    {"name": "prs", "enabled": False, "segment": "core", "firm_type": "agent (PRS member)", "areas": "boroughs+towns",
     "start_urls": ["https://www.theprs.co.uk/members/search?location={area}"],
     "profile": r"/members?/(details|view)?/?[\w-]+", "scope": None},
    {"name": "020", "enabled": False, "segment": "core", "firm_type": "property management (020.co.uk)",
     "areas": None, "start_urls": ["https://www.020.co.uk/property-management/", "https://www.020.co.uk/block-management/"],
     "profile": r"/(company|business|listing)/[\w-]+", "scope": None},
    # Propertymark: robots.txt DISALLOWS any URL with "?searchQuery=" (the location search) and /search.html?sortBy=.
    # The unfiltered listing shows 12 cards in HTML, the rest via a JS "Load more"; profiles /company/<slug>.html are
    # static (address, phone, website link whose text is the URL; email obfuscated). Without an allowed paginated
    # listing this yields almost nothing: keep off unless a live check finds an allowed endpoint. Never use searchQuery.
    {"name": "propertymark", "enabled": False, "render": False, "segment": "core",
     "firm_type": "letting agent (Propertymark member)", "areas": None,
     "start_urls": ["https://www.propertymark.co.uk/find-an-expert.html"],
     "profile": r"^/company/[\w-]+\.html$", "scope": None},
    # NALS is now safeagent (same scheme, renamed). Search (location, radius 10-500 mi, 25-100 results) loads with
    # JavaScript. LIVE CHECK: note the XHR endpoint and parameters; guess below is unverified.
    {"name": "safeagent", "enabled": False, "render": True, "segment": "core",
     "firm_type": "letting agent (safeagent member)", "areas": "boroughs+towns",
     "start_urls": ["https://safeagents.co.uk/find-an-agent/?location={area}&radius=10&results=100"],
     "profile": r"/(agent|member|firm)s?/[\w-]+", "scope": None},
    # RICS firms: results load with JavaScript; office pages (/office/<id>/<Name>) show no website link. Off.
    {"name": "rics", "enabled": False, "render": True, "segment": "finders",
     "firm_type": "RICS-regulated surveying firm", "areas": None,
     "start_urls": ["https://www.ricsfirms.com/search/London_25837/"],
     "profile": r"^/office/\d+/[\w-]+$", "scope": None},
]


class _Links(HTMLParser):
    """Collect (href, text) of <a> tags (optionally only inside a scope element) and the first <h1> text."""

    def __init__(self, scope: str | None):
        super().__init__(convert_charrefs=True)
        m = re.fullmatch(r"([a-z0-9]*)(?:([.#])([\w-]+))?", scope or "")
        self.s_tag, self.s_kind, self.s_val = (m.group(1), m.group(2), m.group(3)) if scope and m else ("", "", "")
        self.depth = 0 if scope else 1          # >0 means inside scope
        self.scope_tag = None
        self.links: list[tuple[str, str]] = []
        self.h1 = ""
        self._a: list | None = None
        self._in_h1 = False

    def _matches(self, tag, attrs) -> bool:
        a = dict(attrs)
        if self.s_tag and tag != self.s_tag:
            return False
        if self.s_kind == ".":
            return self.s_val in (a.get("class") or "").split()
        if self.s_kind == "#":
            return a.get("id") == self.s_val
        return bool(self.s_tag)

    def handle_starttag(self, tag, attrs):
        if self.scope_tag is None and self.depth == 0 and self._matches(tag, attrs):
            self.scope_tag, self.depth = tag, 1
        elif self.scope_tag == tag and self.depth > 0:
            self.depth += 1
        if tag == "a" and self.depth > 0:
            self._a = [dict(attrs).get("href") or "", ""]
        if tag == "h1" and not self.h1:
            self._in_h1 = True

    def handle_endtag(self, tag):
        if tag == "a" and self._a is not None:
            self.links.append((self._a[0], " ".join(self._a[1].split())))
            self._a = None
        if tag == "h1":
            self._in_h1 = False
        if self.scope_tag == tag and self.depth > 0:
            self.depth -= 1
            if self.depth == 0:
                self.scope_tag = "done"        # first matching element only

    def handle_data(self, data):
        if self._a is not None:
            self._a[1] += data
        if self._in_h1:
            self.h1 += data


def parse(html: str, base: str, scope: str | None = None) -> tuple[list[tuple[str, str]], str]:
    p = _Links(scope)
    p.feed(html)
    return [(urljoin(base, h), t) for h, t in p.links if h and not h.startswith(("#", "mailto:", "tel:",
                                                                                   "javascript:"))], p.h1.strip()


def own_website(links: list[tuple[str, str]], directory_host: str) -> str | None:
    """The firm's own site on a profile page: an external link, preferring ones labelled as the website."""
    ext = [(u, t) for u, t in links if urlparse(u).scheme in ("http", "https")
           and norm_domain(u) != norm_domain(directory_host) and not site_blocked(norm_domain(u))]
    for u, t in ext:
        if re.search(WEBSITE_TEXT, t):
            return u
    return ext[0][0] if len(ext) == 1 else None      # a lone external link is safe enough; several are not


def configs(ctx) -> list[dict]:
    """Directory configs in use: tunables 'directories' if set, else the built-ins; only enabled ones."""
    return [c for c in (ctx.tunables.get("directories", default=None) or DIRECTORIES) if c.get("enabled", True)]


def enable(ctx, name: str, on: bool = True) -> bool:
    """Turn one directory on/off after a live check (keeps the others as they are)."""
    cur = ctx.tunables.get("directories", default=None) or [dict(c) for c in DIRECTORIES]
    hit = False
    for c in cur:
        if c["name"] == name:
            c["enabled"], hit = on, True
    if hit:
        ctx.tunables.set(["directories"], cur, f"directory {name} {'on' if on else 'off'}")
    return hit


def cards(html: str, base: str, selector: str, name_sel: str | None = None) -> list[tuple[str, list[tuple[str, str]]]]:
    """Result cards that show each firm's name and links: [(name, [(url, text)])]."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    for card in soup.select(selector):
        el = card.select_one(name_sel) if name_sel else card.find(["h1", "h2", "h3", "h4", "strong"])
        name = " ".join((el.get_text(" ") if el else "").split())
        links = [(urljoin(base, a.get("href")), " ".join(a.get_text(" ").split())) for a in card.find_all("a")
                 if a.get("href") and not a["href"].startswith(("#", "mailto:", "tel:", "javascript:"))]
        if name:
            out.append((name, links))
    return out


def _start_urls(ctx, cfg: dict) -> list[tuple[str, str | None]]:
    areas: list[str | None] = [None]
    if cfg.get("areas"):
        areas = []
        for part in cfg["areas"].split("+"):
            areas += ctx.tunables.get("areas", part, default=[]) or []
    return [(t.replace("{area}", quote_plus(a)) if a else t, a) for t in cfg["start_urls"] for a in areas]


class _Pages:
    """Plain fetch or headless render, per directory config; the browser is opened only if needed."""

    def __init__(self, ctx):
        self.ctx, self.r = ctx, None

    def get(self, cfg: dict, url: str):
        if not cfg.get("render"):
            return self.ctx.fetcher.get(url)
        if self.r is None:
            self.r = RENDERER(self.ctx)
        return self.r.get(url, wait_for=cfg.get("wait_for"))

    def close(self):
        if self.r is not None:
            self.r.close()


def discover(ctx, store: Store, max_new: int) -> list[int]:
    pages = _Pages(ctx)
    try:
        return _discover(ctx, store, max_new, pages)
    finally:
        pages.close()


def _discover(ctx, store: Store, max_new: int, pages: _Pages) -> list[int]:
    ids: list[int] = []
    for cfg in configs(ctx):
        name = cfg["name"]
        blocked_until = ctx.db.kv_get(f"dir_blocked:{name}")
        if blocked_until and blocked_until > ctx.now().date().isoformat():
            continue
        urls = _start_urls(ctx, cfg)
        cur_key = f"dir_cursor:{name}"
        cursor = int(ctx.db.kv_get(cur_key, "0") or 0) % max(len(urls), 1)
        while cursor < len(urls) and len(ids) < max_new and not store.halt:
            url, area = urls[cursor]
            kw_id = keywords.ensure(ctx, url, f"directory:{name}", cfg.get("segment"), area)
            if ctx.db.one("SELECT 1 FROM keywords WHERE id=? AND (retired=1 OR last_run >= datetime('now', ?))",
                          (kw_id, f"-{keywords.COOLDOWN_DAYS} days")):
                cursor += 1         # retired, or crawled in the last 14 days (pages are cached that long anyway)
                continue
            got, blocked = _crawl_listing(ctx, store, cfg, url, area, max_new - len(ids), pages)
            ids += got
            keywords.mark_run(ctx, kw_id, len(got))
            if blocked:
                until = (ctx.now() + timedelta(days=30)).date().isoformat()
                ctx.db.kv_set(f"dir_blocked:{name}", until)
                ctx.db.log_event("source_blocked", source=f"directory:{name}", data={"url": url, "until": until})
                break
            cursor += 1             # always move on, even if the page cap cut this listing short
            if not store.can("directory_pages"):
                break
        ctx.db.kv_set(cur_key, str(cursor % max(len(urls), 1)))
        if not store.can("directory_pages") or len(ids) >= max_new:
            break
    return ids


def _crawl_listing(ctx, store: Store, cfg: dict, url: str, area: str | None, max_new: int,
                   pages: _Pages | None = None) -> tuple[list[int], bool]:
    """Listing page (+ next pages) -> profile pages (or result cards) -> firm websites. Returns (new ids, blocked)."""
    pages = pages or _Pages(ctx)
    ids: list[int] = []
    seen_pages: set[str] = set()
    next_url: str | None = url
    while next_url and next_url not in seen_pages and len(ids) < max_new:
        seen_pages.add(next_url)
        if store.halt or not store.take("directory_pages"):
            break
        page = pages.get(cfg, next_url)
        if page.blocked:
            return ids, True
        if not page.ok:
            break
        links, _ = parse(page.text, page.final_url, cfg.get("scope"))
        host = urlparse(page.final_url).netloc
        if cfg.get("cards"):
            for name, clinks in cards(page.text, page.final_url, cfg["cards"], cfg.get("card_name")):
                if len(ids) >= max_new:
                    break
                site = own_website(clinks, host)
                if not site:
                    continue
                fid = store.add(name=name, website=site, source=f"directory:{cfg['name']}", keyword=url,
                                segment=cfg.get("segment"), firm_type=cfg.get("firm_type"), area=area)
                if fid:
                    ids.append(fid)
        profiles = list(dict.fromkeys(u for u, _ in links
                                      if urlparse(u).netloc == host and re.search(cfg["profile"], urlparse(u).path)))
        for prof in ([] if cfg.get("cards") else profiles):
            if len(ids) >= max_new or store.halt or not store.take("directory_pages"):
                break
            pp = pages.get(cfg, prof) if cfg.get("render_profiles", cfg.get("render")) else ctx.fetcher.get(prof)
            if pp.blocked:
                return ids, True
            if not pp.ok:
                continue
            plinks, h1 = parse(pp.text, pp.final_url, cfg.get("profile_scope"))
            site = own_website(plinks, host)
            if not site:
                continue
            fid = store.add(name=h1 or norm_domain(site), website=site, source=f"directory:{cfg['name']}",
                            keyword=url, segment=cfg.get("segment"), firm_type=cfg.get("firm_type"), area=area)
            if fid:
                ids.append(fid)
        all_links = parse(page.text, page.final_url)[0] if cfg.get("scope") else links
        next_url = next((u for u, t in all_links if re.search(cfg.get("next", NEXT_TEXT), t)), None)
    return ids, False
