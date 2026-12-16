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
"card_heading": e.g. "h3" when cards have no stable class names (each heading = one firm; its card is the largest
ancestor holding no other such heading, or the heading plus its following siblings).

Filters (all optional; a regex, or a list of regexes that must all match):
  "name_keep" / "name_skip": firm name (listing link text before a profile is fetched, then the profile heading);
  "card_keep": the whole card text; "profile_keep": the profile text (inside "text_scope", e.g. "main");
  "our_areas": True drops a firm whose postcode is known and outside London + ~1 hour (guess.OUR_AREAS).
"agent_hints": True (cards): a member whose name (or its legal / 't/a' trading part) is a Companies House managing
agent (ch_agents, clean_label keys) gets that agent's block counts as hints and the agent row is linked to the firm.
Profile extras: "profile_postcode" (first postcode in the profile text), "profile_company_no" ("Company number:
12345678"), "guess_website" (profile shows no website: free name -> domain guess, guess.guess_website).
"sitemap": True means the start URLs are XML sitemaps; their <loc> URLs matching "profile" are the profiles.
"slug_areas": "boroughs+towns" keeps only profile URLs whose last path part names one of those areas or a London
district (a cheap prefilter before fetching thousands of profiles). "slug_extra" (one regex, or a list in priority
order) lets slugs without a place in as a capped second pass ("slug_extra_per_run"); "slug_max" caps offices of one
firm (same slug) per sitemap.
Profile sections (RICS, 15 Dec): "keep_section" = heading regex; profile_keep / "profile_segments" are matched
against the text under that heading only (site menus repeat every service name). "profile_segments":
[[regex, segment, firm_type], ...], first match sets the firm's segment; no match drops the profile.
"profile_postcode": "meta" reads <meta property="business:contact_data:postal_code"> (country_name must be the UK),
falling back to the "address_section" heading; "need_postcode" drops profiles with no UK postcode.
A profile whose page shape isn't recognised (no h1, no keep_section and no postcode) is not marked as seen, and
three in one run stop that directory for the run (event 'directory_structure'), so a changed template can't burn
the page budget or hide profiles for SEEN_DAYS.
Profiles already fetched are remembered for SEEN_DAYS, and a listing cut short by the page cap is resumed next run
(no 14-day cooldown until it has been read to the end).

ALL CONFIGS BELOW NEED A LIVE CHECK: URLs and link patterns are best guesses written without network access.
Every built-in config is "enabled": False until it has been checked live (exception: rics, read through WebFetch
and guarded by the page-structure checks above; `python -m leadbot.tools.dircheck --source <name>` is the live
check, also allowed through the updater's diagnostics channel); turn one on with enable(ctx, name)
(copies the built-in list into tunables 'directories' with that one enabled), and give tunables
sources.directories a weight above 0.
"""
from __future__ import annotations

import html as htmlmod
import re
from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote_plus, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from ..db import norm_domain
from . import keywords
from .store import Store, site_blocked


def _renderer(ctx):
    from .render import Renderer
    return Renderer(ctx)


RENDERER = _renderer        # tests swap this for a fake


def _guess(ctx, name: str, company_no: str | None, postcode: str | None) -> str | None:
    from .guess import guess_website
    return guess_website(ctx, name, company_no, postcode)


GUESS = _guess              # tests swap this for a fake


def _proof_guess(ctx, name: str, proof: str) -> str | None:
    """Fallback when guess.guess_website wants a company number / postcode the directory doesn't show (two-surname
    names like 'Harris Balcombe LLP'). Tries guess.candidates() (harrisbalcombe.co.uk, .com, harris-balcombe.co.uk
    ...); a homepage counts only if it names the firm in full, as words, with the domain text removed, AND matches
    `proof` (the trade's own words, e.g. 'loss assessor'). Parked / for-sale pages never count. Fetched through
    PoliteFetcher (robots.txt, honest user agent, per-host delay, cache); at most 3 domains that resolve."""
    from concurrent.futures import ThreadPoolExecutor

    from . import guess
    from .store import homepage
    clean = " ".join(re.sub(r"[^a-z0-9 ]", " ", guess.LEGAL.sub(" ", name).lower().replace("&", " and ")).split())
    if len(clean.replace(" ", "")) < 6:
        return None
    cands = [d for d in guess.candidates(name) if not site_blocked(d)]
    hosts = [h for d in cands for h in (d, "www." + d)]
    if not hosts:
        return None
    with ThreadPoolExecutor(max_workers=min(10, len(hosts))) as pool:
        ok = dict(zip(hosts, pool.map(guess.resolves, hosts)))
    for d in [d for d in cands if ok.get(d) or ok.get("www." + d)][:3]:
        host = d if ok.get(d) else "www." + d
        page = ctx.fetcher.get(f"https://{host}/")
        if not page.ok:
            page = ctx.fetcher.get(f"http://{host}/")
        if not page.ok or site_blocked(norm_domain(page.final_url) or ""):
            continue
        text = page_text(page.text).lower()
        for dom in {d, host, norm_domain(page.final_url) or d}:
            text = text.replace(dom, " ")
        if guess.PARKED.search(text[:3000]):
            continue
        words = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", text.replace("&", " and ")).split()) + " "
        if f" {clean} " in words and re.search(proof, text):
            return homepage(page.final_url)
    return None


PROOF_GUESS = _proof_guess  # tests swap this for a fake
SEEN_DAYS = 60              # a profile fetched in the last 60 days is not fetched again
NOSEC_ALL = 12              # this many offices in a run, none with the services heading: the template changed

WEBSITE_TEXT = r"(?i)\bwebsite\b|visit (our |their )?site|\bwww\.|^https?://"
NEXT_TEXT = r"(?i)^\s*(next|next page|›|»|>)\s*$"

DIRECTORIES = [
    # Researched 15 Dec (agent 6, docs/DIRECTORY_CONFIGS.md). Every entry: LIVE CHECK NEEDED, enabled False.
    # TPI (ARMA + IRPM): server-rendered member cards with name, address, website link, phone. 169 in London,
    # 211 in the South East (15 Dec). No profile pages: use "cards". robots.txt: no Disallow lines.
    # LIVE CHECK: run deploy/dircheck.py on the London URL to confirm the card / name selectors below.
    {"name": "tpi", "enabled": True, "render": False, "segment": "core",
     "firm_type": "block / estate manager (TPI member)", "areas": None,
     # LIVE CHECKED 15 Dec (step 21, dircheck on the London page): 200, not blocked, 19 cards a page,
     # card 'div.member-listing.member-listing__company-member', name 'div.member-listing__member-name',
     # address 'div.member-listing__member-address', website = the external link in the card, emails are
     # Cloudflare-protected (ignored), next page = link text "Next" (...&page=N#page-listing).
     # East of England uses the same page template; firms outside London + ~1 hour are rejected by the checker.
     "start_urls": ["https://www.tpi.org.uk/tpi-community/member-directory/?region=London&q=&services=&page=1",
                    "https://www.tpi.org.uk/tpi-community/member-directory/?region=South+East&q=&services=&page=1",
                    "https://www.tpi.org.uk/tpi-community/member-directory/?region=East+of+England&q=&services=&page=1"],
     "cards": "div.member-listing.member-listing__company-member",
     "card_name": "div.member-listing__member-name",
     "card_address": "div.member-listing__member-address",
     # IMP6 16 Dec: 28 of the first 72 TPI firms were rejected 'outside area' after a full site check (the 'South
     # East' / 'East of England' / even 'London' regions list members in SO, PO, CB, NN, DH, NE ...); all 28 had a
     # card postcode outside guess.OUR_AREAS, so the card's postcode now drops them before any site fetch.
     # Live 16 Dec (diag 20261216-imp6-f): the London region (169 members) gave 3 new firms - every one of the 55
     # London members with a website on pages 1-3 was already in Ray's contact history (8 Dec forms / Oct-Dec
     # emails), so Store.add skips them. TPI's terms (16 Dec) restrict only contract customers' Jobs Portal and the
     # logged-in Employer Portal (/my-tpi/), which this never opens: public listing pages only, "Next" links only,
     # member emails (Cloudflare-protected) and TPI's own forms never used.
     "our_areas": True,
     # IMP6 16 Dec: a member that is also a Companies House managing agent (ch_agents) carries its block count.
     "agent_hints": True,
     "profile": r"^$", "scope": None, "next": r"(?i)^\s*next\s*$"},
    # TPO (15 Dec, agent 6): the search page (/business-search/, old /find-a-member) is JavaScript, and the WordPress
    # REST index has NO businesses route (only the business-sector taxonomy), so there is no JSON endpoint to call.
    # But every member has a server-rendered profile /business-search/<slug>/ (registered name, company number,
    # address with postcode, website link, phone, sectors e.g. "Residential Sales, Commercial Sales"), and the Yoast
    # sitemaps list them all: businesses-sitemap.xml .. businesses-sitemap39.xml (~1,000 each; newest last, so
    # crawled newest first). robots.txt: Allow / for general bots (AI-training bots only are blocked).
    # ~39k profiles is far too many to fetch, so "slug_areas" keeps only slugs naming a London borough/district or
    # a town within ~1 hour (e.g. open-house-kingston-upon-thames, london-block-management-ltd), then the profile
    # must show lettings / leasehold (block) management and a postcode in our areas. Company number goes to
    # store.add (dedupe + the checker's corporate check). LIVE CHECKED 15 Dec (step 23): dircheck --profile tpo on
    # springbok-properties-ltd gave Springbok Properties Ltd / http://www.springbokproperties.co.uk / M32 0RS /
    # 09045757 / dropped: profile_keep (sales only), exactly as expected -> enabled.
    # OFF 16 Dec 2026 (lead, R1 round 13): TPO's copyright notice forbids copying, downloading or storing its
    # content for other purposes without prior written permission. Back on only with TPO's written yes.
    {"name": "tpo", "enabled": False, "render": False, "segment": "core", "firm_type": "agent (TPO member)",
     "areas": None, "sitemap": True,
     "start_urls": ["https://www.tpos.co.uk/businesses-sitemap.xml" if n == 1 else
                    f"https://www.tpos.co.uk/businesses-sitemap{n}.xml" for n in range(39, 0, -1)],
     "profile": r"^/business-search/[\w-]+/?$", "slug_areas": "boroughs+towns", "scope": None,
     # Second pass (15 Dec, agent 6): most London managing agents' slugs carry no place name (sample of sitemap39:
     # only 2 of 290 slugs named a place; spot check of 8 'property-management' slugs found 4 in our areas -
     # Newington W1H, Opus KT12, White Dome TW9, Averys SW3 - none with a place in the slug). So slugs with
     # management / lettings / block / residential words are fetched too, AFTER the place-name ones, at most
     # slug_extra_per_run per sitemap per run (shared daily directory page budget), and still kept only when the
     # profile shows lettings / leasehold management and a postcode in our areas.
     "slug_extra": r"(?:^|-)(block|management|managing|lettings?|lets|residential|pm)(?:-|$)",
     "slug_extra_skip": r"(?:^|-)(auctions?|relocation|surveys?|surveying|surveyors|consultan(?:ts|cy)|powered-by-exp"
                        r"|exp|yopa|ewemove|jackson-stops|commercial|new-homes|investment|international|student)(?:-|$)",
     "slug_extra_per_run": 15,
     "text_scope": "main", "profile_keep": r"(?i)lettings|leasehold management|block management|estate management"
                                           r"|property management",
     "profile_postcode": True, "profile_company_no": True, "our_areas": True},
    # Property Redress Scheme: single-lookup form, no list. Off for good.
    # SOURCE1 16 Dec (diag 20261216-src1-a): theprs.co.uk now sends every address (robots.txt too) to the home page of
    # propertyredress.co.uk (Webflow), which states ~20,000 members. The member search is read by
    # leadbot/finder/member_search.py (register 'prs', off until its probe + terms are read); this config only points
    # tools.sitepolicy / tools.dircheck --calls at the new site's agent finder.
    {"name": "prs", "enabled": False, "segment": "core", "firm_type": "agent (PRS member)", "areas": None,
     "start_urls": ["https://www.propertyredress.co.uk/agent-finder"],
     "profile": r"/members?/(details|view)?/?[\w-]+", "scope": None},
    {"name": "020", "enabled": False, "segment": "core", "firm_type": "property management (020.co.uk)",
     "areas": None, "start_urls": ["https://www.020.co.uk/property-management/", "https://www.020.co.uk/block-management/"],
     "profile": r"/(company|business|listing)/[\w-]+", "scope": None},
    # Propertymark: robots.txt DISALLOWS any URL with "?searchQuery=" (the location search) and /search.html?sortBy=.
    # The unfiltered listing shows 12 cards in HTML, the rest via a JS "Load more"; profiles /company/<slug>.html are
    # static (address, phone, website link whose text is the URL; email obfuscated). Without an allowed paginated
    # listing this yields almost nothing: keep off unless a live check finds an allowed endpoint. Never use searchQuery.
    # ENH2 16 Dec: server check (read-only): leadbot tools.sitepolicy --source propertymark (robots rules + verdicts,
    # terms passages, listing as served, page-2 check, sitemaps). NB the bot read '/*?searchQuery=' as allowed until
    # leadbot/robots.py (Python 3.12's robotparser ignores '*'); it never ran with this config on, so nothing was read.
    {"name": "propertymark", "enabled": False, "render": False, "segment": "core",
     "firm_type": "letting agent (Propertymark member)", "areas": None,
     "start_urls": ["https://www.propertymark.co.uk/find-an-expert.html"],
     "profile": r"^/company/[\w-]+\.html$", "scope": None},
    # NALS is now safeagent (same scheme, renamed). Search (location, radius 10-500 mi, 25-100 results) loads with
    # JavaScript. 15 Dec (agent 6): no agents sitemap (only post/page/goods/category/tag/author), no indexed
    # profile pages, /wp-json/ refuses outside callers. The endpoint can only be seen in a browser: run
    # `python -m leadbot.tools.dircheck --xhr "https://safeagents.co.uk/find-an-agent/" "<search box selector>" London`
    # on the server and paste the JSON/XHR lines. Off until then.
    # IMP6 16 Dec: replaced by leadbot/finder/safeagent.py (the locator's JSON, no browser); keep this one off.
    {"name": "safeagent", "enabled": False, "render": True, "segment": "core",
     "firm_type": "letting agent (safeagent member)", "areas": "boroughs+towns",
     "start_urls": ["https://safeagents.co.uk/find-an-agent/?location={area}&radius=10&results=100"],
     "profile": r"/(agent|member|firm)s?/[\w-]+", "scope": None},
    # ---- Finder / event-driven registers (researched 15 Dec, agent 6; docs/DIRECTORY_CONFIGS.md section C) ----
    # Legionella Control Association (legionellacontrolassociation.co.uk). LIVE CHECKED 15 Dec (step 22): listing
    # 200 at https://www.legionellacontrolassociation.co.uk/directory/ (www), alphabetical links to /company/<slug>/.
    # Profile (seen 15 Dec, 3active Limited): h1 = name, "Contact Details" with address + postcode, phone,
    # Cloudflare email, website link whose text is the URL (the only other external link is LCA's own LinkedIn in
    # the footer), services, "Regions covered" (London, South East, Eastern Region ...). Many members are
    # water-treatment chemical / cooling tower / lab firms: keep consultancies and risk assessors by name, and
    # only firms whose profile lists London, the South East or the Eastern Region.
    {"name": "lca", "enabled": True, "render": False, "segment": "finders",
     "firm_type": "legionella / water hygiene risk assessor (LCA member)", "areas": None,
     "start_urls": ["https://www.legionellacontrolassociation.co.uk/directory/"],
     "profile": r"^/company/[\w-]+/?$", "scope": None,
     "name_keep": r"(?i)consult|complian|\brisks?\b|safety|assess|hygiene|environmental|legionella"
                  r"|water management|survey|health",
     "name_skip": r"(?i)chemical|cooling|heating|laborator|\blabs?\b|analytical|utilit|boiler|pumps?\b|filtration"
                  r"|manufactur|distribut|supplies|cleaning",
     "profile_keep": r"(?i)\blondon\b|south east|eastern region", "profile_postcode": True},
    # Fire Industry Association: 1,428 members, mostly alarm/extinguisher firms; "Fire Risk Assessment" specialism
    # (88) and region "London & South East" (460). LIVE CHECKED 15 Dec (step 22): page 200, "Show more" ->
    # /memberDirectory/loadMore/?q=&regions=&businessCategories=&servicesProvided=&page=N. The region / category
    # IDs are not in the static HTML (step 23: dircheck --options printed no <select>; filled by JavaScript), and
    # label values (regions=London+%26+South+East, businessCategories=Fire+Risk+Assessment) return an empty
    # fragment. But the keyword q works (15 Dec): q=risk+assessment returns SP205 risk assessors (page 1: Fire
    # Assessment Services UK, Fire Safety Assessments, ... Anstey Horne; page 6 still 10 SP205 cards; page 12
    # empty; page 0 = page 1). So pages 1-15 replace the 145 unfiltered ones; the region stays a card-text filter.
    # A fragment (seen 15 Dec) is 10 cards, each a <h3> name then Regions, Services,
    # Accreditations (e.g. "BAFE SP205-Life Safety Risk Assessment"), address with postcode, phone, "Email us"
    # (mailto) and sometimes "Visit Website". No stable class names were visible, so cards are found by heading.
    # Kept: region London & South East / South East / East of England / UK Wide, AND a risk-assessment sign
    # (SP205, "risk", consultancy); postcode must be in our areas when shown. In-house teams of universities,
    # councils, NHS bodies etc. hold SP205 too (e.g. UCL): skipped by name.
    {"name": "fia", "enabled": True, "render": False, "segment": "finders",
     "firm_type": "fire risk assessment company (FIA member)", "areas": None,
     "start_urls": [f"https://www.fia.uk.com/memberDirectory/loadMore/?q=risk+assessment&regions="
                    f"&businessCategories=&servicesProvided=&page={n}" for n in range(1, 16)],
     "card_heading": "h3", "profile": r"^$", "scope": None, "next": r"(?!)",
     "card_keep": [r"(?i)london|south east|east of england|uk wide", r"(?i)SP205|\brisk\b|consultan"],
     "name_skip": r"(?i)universit|college|council|\bnhs\b|hospital|police|fire (and|&) rescue|borough",
     "our_areas": True},
    # Institute of Public Loss Assessors (lossassessors.org). LIVE CHECKED 15 Dec (step 22): /member-directory/ 200,
    # profile links /members/<slug>/?utm_source=directory (the utm parameter is stripped). Profiles (seen 15 Dec:
    # Morgan Clark, Harris Balcombe LLP) show NO firm website, phone or address, only the IPLA helpline; the only
    # external links are Feefo reviews and the web designer's footer links (ignored: none is labelled as a website).
    # So the website comes from the free name -> domain guess (homepage must name the firm), else nothing is stored.
    # Step 23: Harris Balcombe LLP -> "guess found none". guess.candidates() does try harrisbalcombe.co.uk / .com
    # (LLP is stripped), but guess.needs_proof() treats a two-word name without agent words as too plain, so
    # names_firm() wants the company number or postcode on the homepage, and IPLA profiles show neither. Fallback
    # ("guess_proof"): the homepage must name the firm in full as words (domain text removed) AND use loss-assessor
    # wording. Both together are specific enough for surname firms.
    {"name": "ipla", "enabled": True, "render": False, "segment": "event_driven",
     "firm_type": "public loss assessor (IPLA member)", "areas": None,
     "start_urls": ["https://lossassessors.org/member-directory/"],
     "profile": r"^/members?/[\w-]+/?$", "scope": None, "guess_website": True,
     "guess_proof": r"(?i)loss assess|public loss|claims? assess|policy ?holders?|\bIPLA\b|lossassessors\.org"},
    # ATaC (asbestos testing & consultancy, ~70 member firms): static county pages
    # /asbestos-industry-directory/asbestos-testing-consultancy-specialist-<county>; entries show name, address,
    # email; website only via some 'More about us' pages. Small; LIVE CHECK the London/Kent/Surrey pages.
    # BUG1 16 Dec (sitepolicy, diag 20261216-bug1-dir4): robots.txt allows the county pages, but ATaC's terms (3.5) say
    # no part of the site's materials may be used for commercial purposes without a licence from ATaC: OFF for good
    # unless Ray gets that licence. (The London page also shows no profile links as served.)
    {"name": "atac", "enabled": False, "render": False, "segment": "finders",
     "firm_type": "asbestos surveying consultancy (ATaC member)", "areas": None,
     "start_urls": [f"https://www.atac.org.uk/asbestos-industry-directory/asbestos-testing-consultancy-specialist-{c}"
                    for c in ("london", "greater-london", "kent", "surrey", "essex", "hertfordshire", "berkshire",
                              "buckinghamshire", "bedfordshire", "east-sussex", "west-sussex")],
     "profile": r"^/asbestos-industry-directory/(?!asbestos-testing-consultancy-specialist-)[\w-]+/?$",
     "scope": None},
    # ARHM (Association of Retirement Housing Managers; ~55 members, ~100,000 retirement homes). Agent 5, 15 Dec
    # (docs/IDEAS_CHANNELS.md): /member-search/ lists members as plain links to profiles at ROOT slugs, e.g.
    # /amplius, /Housing-21, /paramount-block-estate-management/ (mixed case, optional trailing slash); /tag/<Region>/
    # links are filters. Many members are London / South East managers (Paramount Block & Estate Management,
    # Grange, Remus, Premier Estates, Peabody, Catalyst...). Clients and partners (Rendall & Rittner, FirstPort's
    # existing contacts) are dropped by the store's suppression check. LIVE CHECK NEEDED: robots.txt, whether the
    # list is in the HTML without JavaScript, and that a profile shows a website link:
    #   python -m leadbot.tools.dircheck --links https://www.arhm.org/member-search/
    #   python -m leadbot.tools.dircheck --profile arhm https://www.arhm.org/Housing-21
    {"name": "arhm", "enabled": False, "render": False, "segment": "core",
     "firm_type": "retirement housing manager (ARHM member)", "areas": None,
     "start_urls": ["https://www.arhm.org/member-search/"],
     "profile": r"^/(?!(?:tag|category|member-search|members?|news|events?|about|contact|privacy|cookies?|terms|"
                r"wp-[\w-]*|login|log-in|join|membership|resources|code-of-practice|search|page|feed|author|"
                r"training|careers|jobs|sitemap)(?:[/-]|$))[A-Za-z0-9][A-Za-z0-9-]{2,}/?$",
     "name_skip": r"(?i)^\s*(home|about|contact|news|events?|members?|join|login|search|read more|more|"
                  r"partner organisations|sector news|publications|forming a residents association|"
                  r"leasehold information sheets|annual conference|how to join|useful contacts|complaints)\s*$",
     # BUG1 16 Dec (live dircheck + sitepolicy, diag 20261216-bug1-dir4): the member list shares the page with ~10 site
     # menu links (Publications, How to Join ...); a member's page has the h1 'Member Details' and a website link, so
     # the name comes from the listing link and only pages with that heading count (9 of the first 11 member links kept).
     # STAYS OFF: ARHM's terms of use allow downloading / printing for personal, non-commercial use only and prohibit
     # any other use without ARHM's prior written permission - lead generation needs that permission (NEEDS RAY).
     "name_from_listing": True, "profile_keep": r"(?i)\bmember details\b",
     "scope": None, "next": r"(?!)"},
    # RICS Find a Surveyor (ricsfirms.com; agent 6, 15 Dec evening, WebFetch). The search pages
    # (/search/London_25837/, /commercial/property-management/estate-block-management/?search=true) fill their
    # results with JavaScript, but robots.txt has no Disallow lines and the sitemap index lists /sitemap/offices/:
    # one urlset of ~9,300 office pages /office/<6-digit id>/<Firm-Name> (1.2 MB, no lastmod; the same firm often
    # has several offices). An office page (seen: /office/763860/Pure-Block-Management-Limited) is server-rendered:
    # h1 = firm name; headings "Type of surveyor", "Works for", "Surveying services" (e.g. Block management,
    # Service charges, Property management, Residential property, Real estate management), "Business type", ...,
    # "Address"; a link with text "Website" to the firm's site (other external links are rics.org and social
    # networks, all site_blocked); phone behind "Reveal number"; <meta property="business:contact_data:postal_code"
    # content="HU1 1XE."> and country_name "United Kingdom". No company number.
    # Slugs carry no place, so: place-name slugs first (rare), then slugs with management words (core), then
    # surveyor words (finders: surveyors are ~0% CAPTCHA, docs/LEAD_STRATEGY.md), capped per run; foreign, valuation,
    # QS, land/rural and big-name slugs are never fetched. Kept: services section names block / property / estate
    # management (segment core) or building-surveying work (segment finders), UK postcode in our areas, a website
    # (link, else the free name -> domain guess). In a 770-URL slice of the sitemap ~14% of slugs had management
    # words. LIVE CHECK after deploy: `leadbot tools.dircheck --source rics --pages 1 --profiles 12`.
    # OFF 16 Dec 2026 (lead, R1 round 13): ricsfirms.com's terms (the rics.org terms) ban text/data mining, web
    # scraping and bots. Firms already found stay (nothing deleted); the directory is never read again.
    {"name": "rics", "enabled": False, "render": False, "segment": "core",
     "firm_type": "RICS-regulated firm", "areas": None, "sitemap": True,
     "start_urls": ["https://www.ricsfirms.com/sitemap/offices/"],
     "profile": r"^/office/\d+/[^/]+$", "scope": None, "slug_areas": "boroughs+towns",
     "slug_extra": [(r"(?:^|-)(block|blocks|management|managing|estates?|leasehold|lettings?|residential|property"
                     r"|properties)(?:-|$)"),
                    r"(?:^|-)(building|surveyors?|surveying|surveys|chartered|party-wall|dilapidations?)(?:-|$)"],
     "slug_extra_skip": r"(?:^|-)(international|global|pty|sdn|bhd|gmbh|llc|inc|limitada|ltda|pvt|pte|sarl|srl|bv"
                        r"|sa|ag|valuations?|valuers?|valuation|quantity|qs|costs?|auctions?|auctioneers?"
                        r"|agricultural|rural|farms?|land|minerals?|planning|appraisals?|china|india|dubai|hong|kong"
                        r"|singapore|malaysia|australia|canada|ireland|dublin|cyprus|uae|qatar|saudi|nigeria|ghana"
                        r"|kenya|brazil|knight-frank|savills|jll|cbre|cushman|colliers|bnp|deloitte|capita|jacobs"
                        r"|aecom|arcadis|gleeds|avison|allsop|strutt|bidwells|connells|countrywide|e-surv)(?:-|$)",
     "slug_extra_per_run": 12, "slug_max": 2,
     "keep_section": r"(?i)^\s*surveying services\s*:?\s*$",
     "profile_segments": [
         [(r"(?i)block management|service charges?|property management|estate management|lettings? management"
           r"|residential lettings|leasehold management|management of (?:residential )?blocks?"),
          "core", "block / property manager (RICS-regulated firm)"],
         [(r"(?i)building surveying|building surveys?|dilapidations?|party walls?|defects?\b|condition surveys?"
           r"|planned (?:preventa?tive )?maintenance|reinstatement cost|contract administration|project management"
           r"|building pathology|\bdamp\b|structural surveys?|home ?buyer|level [23]\b|schedules? of condition"
           r"|fire safety|health (?:and|&) safety|insurance (?:claims|reinstatement)|building consultancy"),
          "finders", "building surveyor (RICS-regulated firm)"]],
     "profile_postcode": "meta", "address_section": r"(?i)^\s*address\s*:?\s*$", "need_postcode": True,
     "our_areas": True, "guess_website": True,
     "name_skip": r"(?i)\b(knight frank|savills|jll|jones lang|cbre|cushman|colliers|bnp paribas|deloitte|capita"
                  r"|jacobs|aecom|arcadis|gleeds|rider levett|turner (?:&|and) townsend|avison young|lambert smith"
                  r"|allsop|strutt|carter jonas|bidwells|montagu evans|gerald eve|connells|countrywide|e\.?surv)\b"},
    # UKALA "Find a UKALA agent" (agent 6, 15 Dec evening, WebFetch): https://www.ukala.org.uk/agent-search/
    # ukala-agent-directory/ shows the first 10 agents A-Z in the HTML (name, address with postcode, website link
    # when the agent has one, "Show on map"); pages 2.. and the Agent / Location search come from JavaScript (page
    # links are href="#"; /page/2/, ?pg=2 and ?location=London all return page 1). robots.txt disallows /agent/
    # (per-agent pages) and /wp-admin (so no admin-ajax calls from us). Off: page 1 alone is 10 firms. LIVE CHECK:
    # `leadbot tools.dircheck --source ukala --calls` lists the calls the page makes when "Next" is clicked; if the
    # paging is a plain GET on an allowed path, put that URL (with its page number) in start_urls and turn it on.
    {"name": "ukala", "enabled": False, "render": False, "segment": "core",
     "firm_type": "letting / managing agent (UKALA member)", "areas": None,
     "start_urls": ["https://www.ukala.org.uk/agent-search/ukala-agent-directory/"],
     "card_heading": "h3", "profile": r"^$", "scope": None, "next": r"(?!)", "our_areas": True},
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


def fix_typo_host(u: str) -> str:
    """Members type their own website into the directory: 'https://www.deaconassetmanagement.co,uk' (live TPI card,
    16 Dec) -> '...co.uk'. Only a comma or a space in the host is fixed; anything else is left alone."""
    p = urlparse(u)
    host = p.netloc
    if not re.search(r"[, ]", host):
        return u
    host = re.sub(r"\s+", "", host).replace(",", ".")
    host = re.sub(r"\.{2,}", ".", host)
    return urlunparse(p._replace(netloc=host))


def own_website(links: list[tuple[str, str]], directory_host: str) -> str | None:
    """The firm's own site on a profile page: an external link, preferring ones labelled as the website."""
    links = [(fix_typo_host(u), t) for u, t in links]
    ext = [(u, t) for u, t in links if urlparse(u).scheme in ("http", "https")
           and norm_domain(u) != norm_domain(directory_host) and not site_blocked(norm_domain(u))]
    for u, t in ext:
        if re.search(WEBSITE_TEXT, t):
            return u
    return ext[0][0] if len(ext) == 1 else None      # a lone external link is safe enough; several are not


# Never read, whatever the tunables say (16 Dec 2026, R1 round 13): TPO's copyright notice forbids copying,
# downloading or storing its content without written permission; the RICS terms ban text/data mining, scraping and
# bots. Firms already found stay. Back only with the owner's written permission (a code change, not a setting).
TERMS_OFF = frozenset({"tpo", "rics"})
TERMS_OFF_WHY = "its site terms forbid reading it this way (16 Dec 2026) - never read"


def terms_off(name: str) -> str | None:
    """Why a directory may never be read, or None."""
    return f"{name}: {TERMS_OFF_WHY}" if name in TERMS_OFF else None


def configs(ctx) -> list[dict]:
    """Directory configs in use: tunables 'directories' if set, else the built-ins; only enabled ones, never one
    whose terms forbid it (TERMS_OFF) even if a tunables copy still says enabled."""
    return [c for c in (ctx.tunables.get("directories", default=None) or DIRECTORIES)
            if c.get("enabled", True) and c.get("name") not in TERMS_OFF]


def enable(ctx, name: str, on: bool = True) -> bool:
    """Turn one directory on/off after a live check (keeps the others as they are). Never on for TERMS_OFF."""
    if on and name in TERMS_OFF:
        return False
    cur = ctx.tunables.get("directories", default=None) or [dict(c) for c in DIRECTORIES]
    hit = False
    for c in cur:
        if c["name"] == name:
            c["enabled"], hit = on, True
    if hit:
        ctx.tunables.set(["directories"], cur, f"directory {name} {'on' if on else 'off'}")
    return hit


POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)


def postcode_of(text: str | None) -> str | None:
    """Last UK postcode in an address, normalised: '... London, W1D2HZ' -> 'W1D 2HZ'. The inward code is always the
    last 3 characters (digit + 2 letters), so postcodes typed without a space still split correctly."""
    m = None
    for m in POSTCODE.finditer(text or ""):
        pass
    if not m:
        return None
    raw = (m.group(1) + m.group(2)).upper()
    return f"{raw[:-3]} {raw[-3:]}"


def first_postcode(text: str | None) -> str | None:
    """First UK postcode in a profile's text (the firm's address comes before the directory's own footer)."""
    m = POSTCODE.search(text or "")
    return postcode_of(m.group(0)) if m else None


COMPANY_NO = re.compile(r"(?i)company\s+(?:registration\s+)?(?:number|no\.?)\s*:?\s*((?:SC|NI|OC|SO|NC|R0)?\d{6,8})\b")


def company_no_of(text: str | None) -> str | None:
    """'Company number: 9045757' -> '09045757' (Companies House numbers are 8 characters)."""
    m = COMPANY_NO.search(text or "")
    return m.group(1).upper().zfill(8) if m else None


def in_our_areas(postcode: str | None) -> bool | None:
    """True/False for a known postcode (London + ~1 hour, guess.OUR_AREAS); None when there is no postcode."""
    from .guess import OUR_AREAS
    m = re.match(r"([A-Z]{1,2})\d", (postcode or "").upper())
    return (m.group(1) in OUR_AREAS) if m else None


TRACKING = re.compile(r"(?i)^(utm_\w+|fbclid|gclid|mc_cid|mc_eid)$")


def clean_url(u: str) -> str:
    """Drop tracking parameters (utm_*, fbclid ...) and the #fragment:
    /members/x/?utm_source=directory -> /members/x/."""
    p = urlparse(u)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
    return urlunparse(p._replace(query=urlencode(q), fragment=""))


def rx_ok(rx, text: str | None) -> bool:
    """rx: None (no filter), one regex, or a list of regexes that must all match."""
    if not rx:
        return True
    return all(re.search(r, text or "") for r in ([rx] if isinstance(rx, str) else rx))


def name_ok(cfg: dict, name: str | None) -> bool:
    if not name:
        return True                     # unknown yet (e.g. a logo link): decide on the profile heading
    return rx_ok(cfg.get("name_keep"), name) and not (cfg.get("name_skip") and re.search(cfg["name_skip"], name))


def page_text(html: str, scope: str | None = None) -> str:
    """Visible text of a page (inside `scope` when that element exists), scripts and styles removed."""
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    el = (soup.select_one(scope) if scope else None) or soup.body or soup
    return " ".join(el.get_text(" ").split())


HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
LABEL_TAGS = ("dt", "th", "strong", "b", "label", "p", "span", "div")


def section_text(html: str, heading: str) -> str | None:
    """Text under the first heading (after the page's h1, so site menus above it don't count) whose text matches
    `heading`, up to the next heading. Headings are h1-h6; if none matches, a short label element (dt, strong, p,
    div ...) whose whole text matches, ended by the next element of the same tag and class. None when there is no
    such heading (the page template isn't the one the config was written for)."""
    from bs4 import Comment, NavigableString
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    h1 = soup.find("h1")
    pool = h1.find_all_next(True) if h1 is not None else soup.find_all(True)

    def own(el) -> str:
        return " ".join(el.get_text(" ").split())

    head = next((el for el in pool if el.name in HEADING_TAGS and len(own(el)) <= 80 and re.search(heading, own(el))),
                None)
    label = False
    if head is None:
        head = next((el for el in pool if el.name in LABEL_TAGS and len(own(el)) <= 60
                     and re.search(heading, own(el))), None)
        label = True
    if head is None:
        return None
    parts: list[str] = []
    for el in head.next_elements:
        if isinstance(el, Comment):
            continue
        if isinstance(el, NavigableString):
            if head not in el.parents:
                parts.append(str(el))
            continue
        if el.name in HEADING_TAGS or (label and el.name == head.name and el.get("class") == head.get("class")
                                       and head not in el.parents):
            break
    return " ".join(" ".join(parts).split())


def meta_content(html: str, prop: str) -> str | None:
    """<meta property="..." content="..."> (or name="...")."""
    soup = BeautifulSoup(html or "", "lxml")
    m = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    v = (m.get("content") or "").strip() if m else ""
    return v or None


UK_COUNTRY = re.compile(r"(?i)united kingdom|great britain|^\s*(uk|gb|england|scotland|wales|northern ireland)\s*$")


def _a_links(els, base: str) -> list[tuple[str, str]]:
    out = []
    for el in els:
        if not hasattr(el, "find_all"):
            continue
        for a in ([el] if el.name == "a" else []) + el.find_all("a"):
            h = a.get("href")
            if h and not h.startswith(("#", "mailto:", "tel:", "javascript:")):
                out.append((urljoin(base, h), " ".join(a.get_text(" ").split())))
    return out


def heading_cards(html: str, base: str, heading: str = "h3") -> list[dict]:
    """Cards without stable class names: every <heading> is one firm. Its card is the largest ancestor holding no
    other <heading>; when the headings are siblings, the heading plus the elements after it up to the next one."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    for h in soup.find_all(heading):
        card = h
        while (card.parent is not None and card.parent.name not in ("body", "html", "[document]")
               and len(card.parent.find_all(heading)) == 1):
            card = card.parent
        parts = [card]
        if card is h:
            for sib in h.next_siblings:
                if getattr(sib, "name", None) == heading or (hasattr(sib, "find") and sib.find(heading)):
                    break
                parts.append(sib)
        text = " ".join(" ".join(p.get_text(" ") if hasattr(p, "get_text") else str(p) for p in parts).split())
        name = " ".join(h.get_text(" ").split())
        if name:
            out.append({"name": name, "links": _a_links(parts, base), "address": None, "postcode": postcode_of(text),
                        "text": text})
    return out


LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.IGNORECASE)


def sitemap_urls(xml: str) -> list[str]:
    return [htmlmod.unescape(u) for u in LOC.findall(xml or "")]


# London districts that are not borough names but often appear in agents' names / URL slugs.
LONDON_PLACES = ["london", "wimbledon", "clapham", "fulham", "chelsea", "kensington", "putney", "streatham", "brixton",
                 "balham", "battersea", "hampstead", "highgate", "holborn", "mayfair", "marylebone", "shoreditch",
                 "stratford", "ealing", "acton", "chiswick", "wembley", "finchley", "muswell", "dulwich", "peckham",
                 "greenwich", "woolwich", "sidcup", "bexleyheath", "orpington", "purley", "romford", "ilford",
                 "walthamstow", "leyton", "edgware", "stanmore", "pinner", "ruislip", "uxbridge", "feltham",
                 "twickenham", "teddington", "surbiton", "morden", "mitcham", "tooting", "wandsworth", "hammersmith",
                 "notting", "bayswater", "paddington", "pimlico", "canary", "docklands", "hackney", "islington",
                 "camberwell", "blackheath", "beckenham", "chingford", "barnes", "richmond", "kingston", "croydon"]
SLUG_STOP = {"upon", "thames", "city", "north", "south", "east", "west", "great", "royal", "green", "heath", "and",
             "the", "hempstead", "garden", "common", "forest", "bishop", "tower", "hamlets", "wells"}


def slug_words(ctx, areas: str) -> set[str]:
    """Slug pieces that place a firm in our area: whole area slugs ('kingston-upon-thames') and their distinctive
    words of 5+ letters ('dagenham'), plus LONDON_PLACES."""
    names: list[str] = []
    for part in areas.split("+"):
        names += ctx.tunables.get("areas", part, default=[]) or []
    out = set(LONDON_PLACES)
    for n in names:
        s = re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")
        out.add(s)
        out |= {w for w in s.split("-") if len(w) >= 5 and w not in SLUG_STOP}
    return out


def slug_ok(url: str, words: set[str]) -> bool:
    parts = [p for p in urlparse(url).path.lower().split("/") if p]
    seg = f"-{parts[-1]}-" if parts else ""
    return any(f"-{w}-" in seg for w in words)


def card_details(html: str, base: str, selector: str, name_sel: str | None = None,
                 address_sel: str | None = None) -> list[dict]:
    """Like cards(), plus the address text and postcode when the card shows one: [{name, links, address, postcode}]."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    for card in soup.select(selector):
        el = card.select_one(name_sel) if name_sel else card.find(["h1", "h2", "h3", "h4", "strong"])
        name = " ".join((el.get_text(" ") if el else "").split())
        links = [(urljoin(base, a.get("href")), " ".join(a.get_text(" ").split())) for a in card.find_all("a")
                 if a.get("href") and not a["href"].startswith(("#", "mailto:", "tel:", "javascript:"))]
        ad = card.select_one(address_sel) if address_sel else None
        address = " ".join(ad.get_text(" ").split()) if ad else None
        if name:
            out.append({"name": name, "links": links, "address": address, "postcode": postcode_of(address),
                        "text": " ".join(card.get_text(" ").split())})
    return out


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
    import math
    from . import quota                     # ENH1: proven poor directories go last, run less often, take less
    ids: list[int] = []
    cfgs = configs(ctx)
    fac = {c["name"]: quota.factor(ctx, "dir:" + c["name"]) for c in cfgs}
    for cfg in sorted(cfgs, key=lambda c: -fac[c["name"]]):          # stable: same order among equals
        name = cfg["name"]
        blocked_until = ctx.db.kv_get(f"dir_blocked:{name}")
        if blocked_until and blocked_until > ctx.now().date().isoformat():
            continue
        if fac[name] < 1.0 and not quota.low_due(ctx, "dir:" + name):
            continue
        dir_cap = len(ids) + (max_new - len(ids) if fac[name] >= 1.0 else
                              max(1, math.ceil((max_new - len(ids)) * fac[name])))
        urls = _start_urls(ctx, cfg)
        cur_key = f"dir_cursor:{name}"
        cursor = int(ctx.db.kv_get(cur_key, "0") or 0) % max(len(urls), 1)
        while cursor < len(urls) and len(ids) < min(max_new, dir_cap) and not store.halt:
            url, area = urls[cursor]
            kw_id = keywords.ensure(ctx, url, f"directory:{name}", cfg.get("segment"), area)
            if ctx.db.one("SELECT 1 FROM keywords WHERE id=? AND (retired=1 OR last_run >= datetime('now', ?))",
                          (kw_id, f"-{keywords.COOLDOWN_DAYS} days")):
                cursor += 1         # retired, or crawled in the last 14 days (pages are cached that long anyway)
                continue
            got, blocked, complete = _crawl_listing(ctx, store, cfg, url, area, min(max_new, dir_cap) - len(ids),
                                                    pages)
            ids += got
            if blocked:
                keywords.mark_run(ctx, kw_id, len(got))
                until = (ctx.now() + timedelta(days=30)).date().isoformat()
                ctx.db.kv_set(f"dir_blocked:{name}", until)
                ctx.db.log_event("source_blocked", source=f"directory:{name}", data={"url": url, "until": until})
                break
            if not complete:
                # Cut short by the page cap / max_new: stay on this listing (no cooldown yet); profiles already
                # fetched are skipped next time, so the next run carries on where this one stopped.
                ctx.db.execute("UPDATE keywords SET found=found+? WHERE id=?", (len(got), kw_id))
                break
            keywords.mark_run(ctx, kw_id, len(got))
            cursor += 1
            if not store.can("directory_pages"):
                break
        ctx.db.kv_set(cur_key, str(cursor % max(len(urls), 1)))
        if not store.can("directory_pages") or len(ids) >= max_new:
            break
    return ids


def cards_of(cfg: dict, page) -> list[dict]:
    if cfg.get("card_heading"):
        return heading_cards(page.text, page.final_url, cfg["card_heading"])
    return card_details(page.text, page.final_url, cfg["cards"], cfg.get("card_name"), cfg.get("card_address"))


def card_verdict(cfg: dict, c: dict, host: str) -> tuple[str | None, str | None]:
    """(website, why not) for one card under this config's filters; why is None when the card is kept."""
    if not name_ok(cfg, c["name"]):
        return None, "name filter"
    if not rx_ok(cfg.get("card_keep"), c.get("text")):
        return None, "card_keep filter"
    if cfg.get("our_areas") and in_our_areas(c["postcode"]) is False:
        return None, "postcode outside our areas"
    site = own_website(c["links"], host)
    return (site, None) if site else (None, "no website link")


TRADING_AS = re.compile(r"(?i)\s+(?:t/a|trading as)\s+")


def agent_match(ctx, name: str | None):
    """IMP6 16 Dec: the ch_agents row (block companies registered care of a managing agent, labels cleaned with IMP1's
    agents.clean_label) whose key is this member's name, or None. 'M J Staples Property Management (Horsham) Ltd t/a
    Deacon Asset Management' tries the name, the legal name and the trading name; a name too plain to tell two firms
    apart (Store.norm_name: 'HPS', 'Property Management Ltd') never matches. Read-only."""
    from . import agents
    if not name:
        return None
    agents.ensure_table(ctx)
    for part in [name, *TRADING_AS.split(name)]:
        label = agents.clean_label(part)
        if not Store.norm_name(label):
            continue
        row = ctx.db.one("SELECT * FROM ch_agents WHERE key=? AND state != 'stale'", (agents.akey(label),))
        if row:
            return row
    return None


def _agent_hints(agent) -> dict | None:
    """Block count / new blocks / takeover as Store.add hints (priority.found_priority), None for no agent."""
    from .agents import hints_of
    return hints_of(agent) if agent is not None else None


def agent_strict(ctx, agent, name: str | None, postcode: str | None) -> str | None:
    """BLOCKLINE (lead 16 Dec): the strict rule that proves this member IS the agent (exact name + the agent's office /
    registered postcode), else None. A name match alone stays a hint: the link is kept, but its block count never
    raises the firm's priority or routes it (agent_relink.STRICT_HOWS)."""
    if agent is None:
        return None
    try:
        from .agent_relink import strict_how_for
        for part in [name, *TRADING_AS.split(name or "")]:      # its name, legal name or trading name, exactly
            how = strict_how_for(ctx.db, {"name": part, "postcode": postcode, "company_no": None}, agent["key"])
            if how:
                return how
    except Exception:          # noqa: BLE001 - unprovable: a hint only
        pass
    return None


def _link_agent(ctx, agent, fid: int, strict: str | None = None) -> None:
    """The agent's firm is now known: link it (don't look it up again); link_how says whether the link is proved
    (block counts, boosts, email lane) or a name hint only."""
    from .agent_relink import ensure_link_col
    ensure_link_col(ctx.db)
    ctx.db.execute("UPDATE ch_agents SET firm_id=?, link_how=?, state='done', done_at=COALESCE(done_at, "
                   "datetime('now')) WHERE key=? AND firm_id IS NULL",
                   (fid, f"{strict} (directory)" if strict else "directory: name", agent["key"]))


def _seen_key(cfg: dict, url: str) -> str:
    return f"dir_seen:{cfg['name']}:{url}"


def _seen_recently(ctx, cfg: dict, url: str) -> bool:
    d = ctx.db.kv_get(_seen_key(cfg, url))
    return bool(d) and d >= (ctx.now().date() - timedelta(days=SEEN_DAYS)).isoformat()


def profile_details(ctx, cfg: dict, html: str, final_url: str, host: str, listed_name: str | None = None,
                    guess: bool = True) -> dict:
    """What a profile page gives: name, website, postcode, company number, segment / firm type, and whether the
    filters keep it ('why' says why not; 'structure_ok' False = the page shape wasn't recognised). Used by the
    crawler and by dircheck --profile / --source (guess=False there: no name -> domain lookups)."""
    plinks, h1 = parse(html, final_url, cfg.get("profile_scope"))
    # "name_from_listing" (ARHM): every profile's h1 is the same label ('Member Details'); the listing link names it
    first = (listed_name or h1) if cfg.get("name_from_listing") else (h1 or listed_name)
    name = " ".join((first or "").split())
    text = page_text(html, cfg.get("text_scope"))
    out = {"name": name, "website": own_website(plinks, host), "postcode": None, "company_no": None, "why": None,
           "segment": cfg.get("segment"), "firm_type": cfg.get("firm_type"), "structure_ok": True, "services": None}
    keep_text = text
    if cfg.get("keep_section"):
        sec = out["services"] = section_text(html, cfg["keep_section"])        # None: no such heading on the page
        keep_text = sec or ""
    country = None
    if cfg.get("profile_postcode") == "meta":
        out["postcode"] = postcode_of(meta_content(html, "business:contact_data:postal_code"))
        country = meta_content(html, "business:contact_data:country_name")
        if not out["postcode"] and cfg.get("address_section"):
            out["postcode"] = first_postcode(section_text(html, cfg["address_section"]))
    elif cfg.get("profile_postcode"):
        out["postcode"] = first_postcode(text)
    if cfg.get("profile_company_no"):
        out["company_no"] = company_no_of(text)
    if cfg.get("keep_section") and (not h1 or (sec is None and not out["postcode"] and not country)):
        out["structure_ok"] = False
    # BUG1 16 Dec: the office template's own postcode + country tags are there (many RICS offices list no services)
    out["template_ok"] = bool(cfg.get("profile_postcode") == "meta" and h1 and country and
                              postcode_of(meta_content(html, "business:contact_data:postal_code")))
    seg = None
    if cfg.get("profile_segments"):
        seg = next(((s, ft) for rx, s, ft in cfg["profile_segments"] if re.search(rx, keep_text)), None)
        if seg:
            out["segment"], out["firm_type"] = seg
    if not name_ok(cfg, name):
        out["why"] = "name filter"
    elif not out["structure_ok"]:
        out["why"] = "page structure not recognised (no h1, services heading or postcode)"
    elif country and not UK_COUNTRY.search(country):
        out["why"] = f"outside the UK ({country})"
    elif not rx_ok(cfg.get("profile_keep"), keep_text):
        out["why"] = "profile_keep filter"
    elif cfg.get("profile_segments") and not seg:
        out["why"] = "services not ours"
    elif cfg.get("need_postcode") and not out["postcode"]:
        out["why"] = "no UK postcode"
    elif cfg.get("our_areas") and in_our_areas(out["postcode"]) is False:
        out["why"] = "postcode outside our areas"
    elif not out["website"] and cfg.get("guess_website") and name and not guess:
        out["why"] = "no website on profile (name -> domain guess not run here)"
    elif not out["website"] and cfg.get("guess_website") and name:
        out["website"] = GUESS(ctx, name, out["company_no"], out["postcode"])
        if not out["website"] and cfg.get("guess_proof"):
            out["website"] = PROOF_GUESS(ctx, name, cfg["guess_proof"])
        if not out["website"]:
            out["why"] = "no website on profile; guess found none"
    elif not out["website"]:
        out["why"] = "no website on profile"
    return out


def _profiles_of(ctx, cfg: dict, page, links: list[tuple[str, str]], host: str) -> list[tuple[str, str, bool]]:
    """[(profile url, name from the listing link text or '')], tracking parameters stripped, filtered by name/slug."""
    if cfg.get("sitemap"):
        found = [(u, "") for u in sitemap_urls(page.text)]
    else:
        found = links
    best: dict[str, str] = {}
    for u, t in found:
        p = urlparse(u)
        if (p.netloc or host) != host or not re.search(cfg["profile"], p.path):
            continue
        u = clean_url(urljoin(page.final_url, u))
        if len(t) > len(best.get(u, "")):
            best[u] = t
        else:
            best.setdefault(u, t)
    words = slug_words(ctx, cfg["slug_areas"]) if cfg.get("slug_areas") else None
    first, extra = [], []
    per_slug: dict[str, int] = {}
    cap = int(cfg.get("slug_max", 0) or 0)
    for u, t in best.items():
        if not name_ok(cfg, t):
            continue
        if cap:
            slug = _slug(u)
            per_slug[slug] = per_slug.get(slug, 0) + 1
            if per_slug[slug] > cap:
                continue            # the same firm's 3rd, 4th ... office: same website, not worth a fetch
        if words is None or slug_ok(u, words):
            first.append((u, t, False))
        else:
            rank = slug_extra_rank(cfg, u)
            if rank is not None:
                extra.append((rank, u, t))
    extra.sort(key=lambda r: r[0])             # stable: sitemap order within one priority
    return first + [(u, t, True) for _, u, t in extra]


def _slug(url: str) -> str:
    parts = [p for p in urlparse(url).path.lower().split("/") if p]
    return parts[-1] if parts else ""


def slug_extra_rank(cfg: dict, url: str) -> int | None:
    """Second pass: index of the first "slug_extra" regex the slug matches (a list is in priority order), None when
    none matches or a skip word is there. No place name needed."""
    pats = cfg.get("slug_extra")
    if not pats:
        return None
    slug = _slug(url)
    if cfg.get("slug_extra_skip") and re.search(cfg["slug_extra_skip"], slug):
        return None
    return next((i for i, p in enumerate([pats] if isinstance(pats, str) else pats) if re.search(p, slug)), None)


def slug_extra_ok(cfg: dict, url: str) -> bool:
    """Second pass: a slug with a management / lettings word (and none of the skip words), no place name needed."""
    return slug_extra_rank(cfg, url) is not None


def _crawl_listing(ctx, store: Store, cfg: dict, url: str, area: str | None, max_new: int,
                   pages: _Pages | None = None) -> tuple[list[int], bool, bool]:
    """Listing page (+ next pages) -> profile pages (or result cards) -> firm websites.
    Returns (new ids, blocked, complete); complete is False when the page cap or max_new cut the listing short."""
    pages = pages or _Pages(ctx)
    ids: list[int] = []
    seen_pages: set[str] = set()
    src = f"directory:{cfg['name']}"
    next_url: str | None = url
    while next_url and next_url not in seen_pages:
        if len(ids) >= max_new or store.halt or not store.take("directory_pages", consumer=f"dir:{cfg['name']}"):
            return ids, False, False
        seen_pages.add(next_url)
        page = pages.get(cfg, next_url)
        if page.blocked:
            return ids, True, False
        if not page.ok:
            break
        links, _ = parse(page.text, page.final_url, cfg.get("scope"))
        host = urlparse(page.final_url).netloc
        if cfg.get("cards") or cfg.get("card_heading"):
            for c in cards_of(cfg, page):
                if len(ids) >= max_new:
                    return ids, False, False
                site, why = card_verdict(cfg, c, host)
                if why:
                    continue
                agent = agent_match(ctx, c["name"]) if cfg.get("agent_hints") else None
                strict = agent_strict(ctx, agent, c["name"], c["postcode"])    # only a proved agent's blocks
                fid = store.add(name=c["name"], website=site, source=src, keyword=url, segment=cfg.get("segment"),
                                firm_type=cfg.get("firm_type"), area=area, postcode=c["postcode"],
                                hints=_agent_hints(agent) if strict else None)   # raise its priority
                if fid:
                    ids.append(fid)
                    if agent is not None:
                        _link_agent(ctx, agent, fid, strict)
        else:
            extra_cap, extra_n, odd, parsed = int(cfg.get("slug_extra_per_run", 0) or 0), 0, 0, 0
            nosec: list[str] = []
            bare: list[str] = []
            for prof, listed, second in _profiles_of(ctx, cfg, page, links, host):
                if _seen_recently(ctx, cfg, prof):
                    continue
                if second:
                    if extra_n >= extra_cap:
                        return ids, False, False     # second-pass cap reached: carry on with this sitemap next run
                    extra_n += 1
                if len(ids) >= max_new or store.halt or not store.take("directory_pages", consumer=f"dir:{cfg['name']}"):
                    return ids, False, False
                pp = pages.get(cfg, prof) if cfg.get("render_profiles", cfg.get("render")) else ctx.fetcher.get(prof)
                if pp.blocked:
                    return ids, True, False
                d = profile_details(ctx, cfg, pp.text, pp.final_url, host, listed) if pp.ok else None
                if d is not None and not d["structure_ok"]:
                    # Not the page shape this config was written for: don't hide it for SEEN_DAYS, and stop after
                    # three so a changed template can't eat the shared page budget.
                    odd += 1
                    if odd >= 3:
                        ctx.db.log_event("directory_structure", source=src, data={"url": prof})
                        return ids, False, False
                    continue
                ctx.db.kv_set(_seen_key(cfg, prof), ctx.now().date().isoformat())
                if d is not None and cfg.get("keep_section"):
                    parsed += 1
                    if d["services"] is None:
                        nosec.append(prof)
                        if not d.get("template_ok"):
                            bare.append(prof)
                        # BUG1 16 Dec (live: RICS re-read the same 5 offices every 2 minutes, 'no services heading',
                        # and never got further): an office whose page still carries the template's postcode +
                        # country tags just lists no services - seen, 'services not ours'. The template has changed
                        # when such pages lack those tags too, or when not one of NOSEC_ALL offices has the heading.
                        if (len(bare) >= 5 and len(bare) >= 0.8 * parsed) or \
                                (parsed >= NOSEC_ALL and len(nosec) == parsed):
                            # Nearly every office lacks the services heading: the template changed, not the
                            # offices. Un-hide them (a fixed config sees them again) and stop for this run.
                            for u in nosec:
                                ctx.db.kv_set(_seen_key(cfg, u), None)
                            ctx.db.log_event("directory_structure", source=src,
                                             data={"url": prof, "why": "no services heading"})
                            return ids, False, False
                if d is None or d["why"] or not d["website"]:
                    continue
                fid = store.add(name=d["name"] or norm_domain(d["website"]), website=d["website"], source=src,
                                keyword=url, segment=d["segment"], firm_type=d["firm_type"], area=area,
                                postcode=d["postcode"], company_no=d["company_no"])
                if fid:
                    ids.append(fid)
        if cfg.get("sitemap"):
            break
        all_links = parse(page.text, page.final_url)[0] if cfg.get("scope") else links
        next_url = next((u for u, t in all_links if re.search(cfg.get("next", NEXT_TEXT), t)), None)
    return ids, False, True
