# Directory configs and finder targeting (15 Dec 2026, agent 6)

Everything here was researched from the workspace with WebSearch/WebFetch (text only: no JavaScript, no network
panel). A directory stays `enabled: False` in `leadbot/finder/directories.py` until checked on the server. **On
(15 Dec): `tpi` (step 21), `lca`, `fia`, `ipla` (step 22), `tpo` (step 23), `rics` (evening, guarded: A5).**

## Live check through the diagnostics channel (no SSH, no URL to type)

`python -m leadbot.tools.dircheck --source <name>` runs one config end to end, read-only (no firms, no "seen"
marks, no cursors, no name -> domain guess): its own start URLs, up to `--pages` (1-3) listing pages or sitemaps,
up to `--profiles` (0-20) profiles each in crawl order, one line per firm (name, postcode, company no, segment,
website, kept or why not) and a summary with kept per fetched page. `--calls` opens the first start URL in the
headless browser, clicks "Next" once and lists the XHR/fetch calls (endpoint hunting for JavaScript searches).
Allowed in `diag/requests/<id>.sh` (deploy/updater/core.py MODULES; names limited to the configs):

```
leadbot tools.dircheck --source rics --pages 1 --profiles 12
leadbot tools.dircheck --source ukala --calls
leadbot tools.dircheck --source safeagent --calls
leadbot tools.dircheck --source tpo --pages 1 --profiles 10
sql: SELECT source, COUNT(*) FROM firms WHERE source LIKE 'directory:%' GROUP BY source
sql: SELECT type, source, data, created_at FROM events WHERE type IN ('directory_structure','source_blocked') ORDER BY id DESC LIMIT 20
```

Per-source yield: every directory adds firms with source `directory:<name>`, so `leadbot finder.doctor` shows each
one on the "Form-ready yield (14 d) ... by directory" line (agent 3).

## Live check, one command per directory

```bash
cd /docker/constfix-leads
docker compose exec -T leadbot python -m leadbot.tools.dircheck "<listing url>"                 # suggests selectors
docker compose exec -T leadbot python -m leadbot.tools.dircheck "<listing url>" "<cards>" "<card_name>"  # shows name -> website
docker compose exec -T leadbot python -m leadbot.tools.dircheck --links "<url>"      # same-site links (filter IDs, profiles)
docker compose exec -T leadbot python -m leadbot.tools.dircheck --options "<url>"    # <select> option values (FIA filter IDs)
docker compose exec -T leadbot python -m leadbot.tools.dircheck --cards <config> "<listing url>"   # each card: kept or why not
docker compose exec -T leadbot python -m leadbot.tools.dircheck --profile <config> "<profile url>"  # name, website, postcode,
                                                                                     # company no, kept or why not
docker compose exec -T leadbot python -m leadbot.tools.dircheck --xhr "<url>" ["<input selector>" "<text>"]
                                                     # headless browser: the XHR/fetch calls a JavaScript search makes
```

Step 23 results (15 Dec): TPO profile exactly as expected (tpo enabled). LCA profile parse right (3active
dropped by the name filter, as intended). IPLA Harris Balcombe: no website (fixed below). FIA `--options`: no
`<select>` in the static HTML (the IDs come from JavaScript) -> replaced by the keyword search `q=risk+assessment`.

Next deploy, in this order (expected output in brackets):
1. `dircheck --profile ipla "https://lossassessors.org/members/harris-balcombe-llp/"`
   [website = harrisbalcombe.co.uk or .com IF that homepage shows "Harris Balcombe" and loss-assessor wording;
   otherwise "no website on profile; guess found none". Either way, paste the line. If it's still none, run
   `curl -sI https://harrisbalcombe.co.uk/ https://www.harrisbalcombe.com/` to see which domain is theirs.]
2. `dircheck --cards fia "https://www.fia.uk.com/memberDirectory/loadMore/?q=risk+assessment&regions=&businessCategories=&servicesProvided=&page=1"`
   [10 cards, all with SP205. Kept: London & South East / South East / East of England / UK Wide firms with
   a website link and a postcode in our areas (e.g. Anstey Horne & Co Ltd if its card has "Visit Website").
   Dropped: Midlands / South West firms (card_keep filter) and 5 Steps (CF40, postcode outside our areas).]
3. `dircheck --cards fia "...same URL...&page=12"` [0 cards: the keyword results end before page 12; pages 1-15
   are crawled.]
4. `dircheck --profile tpo "https://www.tpos.co.uk/business-search/london-block-management-ltd/"`
   [name, website, a London postcode, a company number; "kept" if its sectors include lettings / leasehold
   management.]
5. After one discovery run: `SELECT source, count(*) FROM firms WHERE source LIKE 'directory:%' GROUP BY source;`
   and `SELECT key, value FROM kv WHERE key LIKE 'dir_cursor:%' OR key LIKE 'dir_blocked:%';`
   [tpi / tpo / lca / fia / ipla rows growing; no dir_blocked keys.]
6. Optional: `dircheck --xhr "https://safeagents.co.uk/find-an-agent/" "<location input selector>" London` (A4).

## A. Directories

### A1. TPI (The Property Institute: ARMA + IRPM). **GOOD: LIVE CHECKED 15 Dec (step 21) and ENABLED**
- **What:** residential managing agents (block and estate managers). These are core targets; about 23% CAPTCHA by
  firm type in Ray's run.
- **URLs (server-rendered, no JavaScript needed):**
  - `https://www.tpi.org.uk/tpi-community/member-directory/?region=London&q=&services=&page=1`: **169 members**
  - `...?region=South+East&q=&services=&page=1`: **211 members**
  - `...?region=East+of+England&q=&services=&page=1`: count not checked
- **Regions offered:** All, London, Scotland, South West, South East, Wales, East of England, West Midlands, East
  Midlands, Yorkshire (value "Yorkshire"), North West, North East. There is also a Companies/Individuals toggle
  (`?Individual`); use companies only.
- **Pagination:** page links "1 2 3 4 … Next". The Next href is
  `...?region=London&q=&services=&page=N#page-listing`. The crawler's default `next` regex matches the text "Next".
- **One result (as seen 15 Dec):**
  1. a logo image;
  2. the firm name as plain text (not a heading);
  3. the address line;
  4. a list with the website link (text like `www.brunsfield.co.uk`, href `https://…`), a `tel:` link and a
     Cloudflare-protected email link;
  5. an "Ombudsman" heading with TPO or PRS;
  6. sometimes an "Associate Member" heading.

  There are **no profile pages** and no company number. Examples: Brunsfield Ltd (W1D 2HZ, brunsfield.co.uk); Bunn &
  Co (London) Ltd (SW1V 2LL, bunnandco.com); Cadmus Property (W2 5EU, cadmusproperty.co.uk); ART-M Block Management
  Limited (N10 1NH, art-mbm.com).
- **Page text oddity:** the page also says "Please wait while we search… / We encountered an error", which is
  template text. The cards are in the HTML anyway.
- **robots.txt:** one `User-agent: *` group with no Disallow lines. Sitemaps: tpi.org.uk/sitemap and
  buildingsafetyhub.org.uk/sitemap.
- **Live check 15 Dec 13:20:** 200, not blocked, 19 cards a page.
  - card: `div.member-listing.member-listing__company-member`
  - name: `div.member-listing__member-name`
  - address: `div.member-listing__member-address`. The crawler now keeps the postcode (`card_address`).
  - Emails are Cloudflare-protected and ignored. The next page is the link text "Next".
  - The config is **enabled** for London, South East and East of England; it runs once `sources.directories` > 0.
  - Real members already on Ray's exclude or contacted lists (e.g. Brunsfield) are skipped by the store. Expected yield: roughly 400+ managing agents across London, the South East and East (estimate; some are
  chains already on the exclude lists).
- **Filters seen, parameter names unknown:** "Consider smaller blocks", "Act in Right to Manage situations",
  "Consider collective enfranchisement work", etc. Not needed.

### A2. TPO: **GOOD via sitemap + profile pages: ON (config `tpo`, profile live-checked step 23)**
Endpoint research (15 Dec, agent 6):
- The search (`/business-search/`, formerly `/find-a-member`) is JavaScript. The WordPress REST index
  (`/wp-json/`) has **no businesses route**. Its namespaces are oembed, jwt-auth, redirection, simple-history,
  yoast, duplicate-post, wp-mail-smtp, wp/v2, site-health, block-editor and abilities. Under wp/v2 the only TPO
  route is the `business-sector` / `sectors` taxonomy. So there is no public JSON endpoint to call, and we
  don't guess admin-ajax actions.
- **Every member has a server-rendered profile `/business-search/<slug>/`.** Seen 15 Dec on
  springbok-properties-ltd: registered name, **company number** (09045757), address with postcode, **website
  link** (text = the URL), phone, email, sectors (e.g. "Residential Sales, Commercial Sales"), and "This business
  is registered with our service".
- **The Yoast sitemaps list every profile**: `businesses-sitemap.xml`, `businesses-sitemap2.xml` …
  `businesses-sitemap39.xml`, about 1,000 URLs each (about 39k). Newest is last (sitemap39 lastmod 15 Dec), so the
  config crawls 39 → 1, newest members first. robots.txt: `Allow: /`.
- About 39k profiles is far too many to fetch (300 directory pages/day). Prefilter on the slug: keep only slugs
  naming a London borough, a town within about an hour (tunables `areas`) or a London district
  (`LONDON_PLACES`: wimbledon, clapham, …). Many slugs carry a place (`open-house-kingston-upon-thames`,
  `ewemove-guildford`, `london-block-management-ltd`). Then the profile must show lettings / leasehold (block) /
  property management in `<main>`, and its postcode must be in our areas.
- The company number goes to `store.add(company_no=…)`: dedupe, plus the checker's corporate check (PECR).
- ~~Slugs without a place are skipped~~ → **second pass added 15 Dec (restarted agent 6)**, see below.

**Second pass (slugs without a place name), measured 15 Dec:**
- Sample: 290 slugs from `businesses-sitemap39.xml` (newest members). The place-name pass keeps only **2**
  (0.7%: `belvoir-sutton-coldfield`, `luton-estate-and-lettings-ltd`).
- Slugs with a management / lettings word (`block|management|managing|letting(s)|lets|residential|pm`, minus
  auctions, relocation, surveyors, consultants, eXp/Yopa/EweMove/Jackson-Stops franchises, commercial, new homes,
  investment, international, student): **42 of 290 (14%)**.
- Spot check of 8 of those profiles: **4 in our areas, all with a website and lettings / leasehold management**
  (Newington Property Management W1H 1SN, Opus Block Management KT12 1GE, White Dome Property Management TW9 1DJ,
  Averys Property Management SW3 6RD), 4 outside (Plymouth PL4 (also no website), Hull HU1, York YO1, Ipswich IP5).
  None of the four in-area firms has a place in its slug, so the place pass alone never finds them.
- Rough yield: 39k × 14% ≈ 5,500 profiles to fetch, ~50% in our areas → **~2,500 extra form-capable London-area
  managing / letting agents** over time (the newest sitemap may not be typical; treat as an order of magnitude).
- Config: `slug_extra`, `slug_extra_skip`, `slug_extra_per_run: 15`. Place-name slugs are fetched first, then at
  most 15 second-pass profiles per sitemap per run; the sitemap is then left "incomplete" so the next run carries
  on (profiles fetched in the last 60 days are skipped). Filters on the profile are unchanged (lettings /
  leasehold / block / property management + postcode in our areas + website).
- **Limit: the shared directory page budget** (store `directory_pages`: 30 per run, 300 per day across TPI, TPO,
  LCA, FIA, IPLA). At ~150 TPO profiles/day the second pass takes about 5 weeks; raising
  `directory_pages_per_day` (agent 3's finder settings) to 600 would halve that. TPO is one host at 3 s between
  requests, so 300 extra fetches is ~15 minutes of polite crawling a day.
- Live TPO profiles label block management as **"Residential Leasehold Management - Option A"**; `profile_keep`
  matches it ("leasehold management"), tested.

Earlier notes:
- `https://www.tpos.co.uk/find-a-member`: the results area says "Search results will appear here" and is filled by
  JavaScript. The page's design system shows a card format of: trading name, address, **"Company name and number:
  … Limited 09876543"**, and "Status: Full Member". That would be a free PECR corporate check.
- **robots.txt:** `Allow: /` for general crawlers. AI-training bots (GPTBot, ClaudeBot, CCBot…) are disallowed. We
  are a lookup crawler (ConstFixLeadBot), not a trainer. Content-Signal: search=yes, ai-train=no.
- **Size:** 38,880 members (CTSI Approved Code page), sales and lettings, many of them sole traders.
- (Superseded: the sitemap + profile route above needs no JSON endpoint.)

### A3. Propertymark find-an-expert: **NO for location search; MAYBE only via an allowed endpoint**
- `https://www.propertymark.co.uk/find-an-expert.html`: "Displaying 12,952 result(s)". The first 12 cards are in the
  HTML; the rest come from a JavaScript "Load more".
- **robots.txt disallows** any URL containing `?searchQuery=` (that is the location search) and
  `/search.html?sortBy=`. **Never use them.**
- Profile pages **`/company/<slug>.html`** are static. They show the name heading, address with postcode, phone,
  services, and **the website as a plain link whose text is the URL** (e.g. `/company/hamptons-18.html` →
  `http://www.greene.co.uk/`). There is no company number and the email is obfuscated.
- Profiles are **not in the sitemap**, so there is no allowed way to list them by area.
- Ignore `/branch_member/*.html`: those are individual people (personal data).
- Kept as a disabled config. It only becomes useful if a live check finds an allowed, paginated listing endpoint.
- Many members' sites run on estate-agency platforms that come with reCAPTCHA (about 30% CAPTCHA), so it's low
  priority even then.

### A4. NALS → **safeagent** (same scheme, renamed): **MAYBE (needs the XHR endpoint)**
- `https://safeagents.co.uk/find-an-agent`: fields are "Your location", "Search radius" (10/25/50/100/200/500 mi),
  "Results" (25/50/75/100) and "Schemes" (Any / Client Money Protection). The results load with JavaScript and
  parameter names aren't visible.
- The old `nals` config was replaced by `safeagent` (a guessed URL, disabled).
- **Endpoint research (15 Dec, agent 6): not findable from here.**
  - The sitemap index has only post, page, goods, category, post_tag, goods_category and author sitemaps. There
    is no agents/firms sitemap and no indexed agent profile pages.
  - `/wp-json/` refuses outside callers.
  - robots.txt: `Allow: /` for general bots (AI-training bots blocked; Content-Signal search=yes,
    ai-train=no).
  - The search probably calls the MySafeagent portal or a third-party API.
  - **Live check:** `dircheck --xhr "https://safeagents.co.uk/find-an-agent/" "<location input selector>"
    London` lists the calls the page makes.
  - If one is a plain GET returning JSON with firm name + website, and robots.txt on that host allows it, a
    "json" fetch mode is about 40 lines (GET with params, paging, field paths). Otherwise safeagent stays off.

### A5. RICS Find a Surveyor: **GOOD via the offices sitemap: ON (config `rics`, 15 Dec evening)**
- Search pages (`/search/London_25837/`, `/commercial/property-management/estate-block-management/?search=true`)
  fill their results with JavaScript: no firm links in the HTML.
- robots.txt is `User-agent: *` + a sitemap, no Disallow lines. `/sitemap.xml` is an index of `/sitemap/`,
  `/sitemap/offices/`, `/sitemap/surveyors/`, `/sitemap/locations/`. **`/sitemap/offices/`** is one urlset of
  ~9,300 office pages `/office/<6-digit id>/<Firm-Name>` (1.2 MB; no lastmod; one firm can have many offices,
  e.g. RES Property Surveyors x15).
- **Office pages are server-rendered** (seen: /office/763860/Pure-Block-Management-Limited, an Estate & Block
  Management firm): h1 name; headings Type of surveyor / Works for / **Surveying services** (Block management,
  Service charges, Property management, Residential property, Real estate management) / Business type /
  Partners and Directors / RICS Personnel / Contact / RICS Regulated Firm / Address; **a link with text "Website"**
  (pureblockmanagement.co.uk); phone behind "Reveal number"; `<meta property="business:contact_data:postal_code"
  content="HU1 1XE.">` and `country_name` "United Kingdom"; no company number. (My earlier "no website link" note
  was wrong for this office; offices without one go to the free name -> domain guess.)
- Slugs carry no place. In a 770-URL slice ~14% of slugs had management words (Denhurst Management, South East
  Leasehold, K and M Property Management, Julian Dyer Lettings and Management ...); most others are surveyors.
- Config: place-name slugs first; then management words (core), then surveyor words (finders: surveyors were 0%
  CAPTCHA in Ray's run), at most 12 second-pass offices per run and 2 offices per firm slug; foreign (Pty, GmbH,
  Dubai ...), valuation, QS, land/rural and big-name slugs are never fetched. On the office: the "Surveying
  services" section (not the site menu, which lists every service) decides the segment: block / property / estate
  management -> core, building surveying / dilapidations / party wall / defects / condition surveys / PPM /
  project management -> finders, anything else (valuation only) dropped. UK postcode in our areas required.
- Guards (because this one wasn't live-checked before going on): a page with no h1, no services heading and no
  postcode isn't marked seen and 3 such stop rics for the run; if 5+ offices and 80%+ of those parsed in a run
  have no services heading, they're un-hidden and rics stops for the run. Both log event `directory_structure`.
- Rough yield: ~1,300 management-word offices + ~4,000 surveyor-word offices to read over time; maybe a quarter
  in London + 1 hour with a website -> several hundred form-capable firms (estimate). Measure it with the doctor's
  "by directory" yield line.
- **Live check after deploy:** `leadbot tools.dircheck --source rics --pages 1 --profiles 12`. Expect lines with
  a London-area postcode, segment core/finders and a website marked "kept", and "services: ..." under each. If
  every line says "(no services heading on the page)" or "page structure not recognised", fix `keep_section`.

### A6. Flat Living "Find an ARMA member": **NO**
- The Foleon page now redirects to the November 2026 issue and has no member lists. ARMA has merged into TPI, so A1
  replaces it.

### A7. CLT Network map: **NO for the crawler**
- `https://communitylandtrusts.org.uk/about-clts/find-a-community-land-trust` embeds a Google My Maps iframe
  (`mid=1Q18ivsiVYPYNhgZKWsaos0ELCti-xyWD`). The data isn't in the page text.
- There are only a handful of London CLTs. Add them by hand to a seed list instead (e.g. London CLT,
  londonclt.org); they are email targets anyway.

### A8. PRS agent finder / 020.co.uk: **NO** (unchanged)
- PRS is a single-lookup form. 020.co.uk wasn't reachable (15 Dec).

### A9. UKALA "Find a UKALA agent": **MAYBE (config `ukala`, off; needs the paging call)**
- `https://www.ukala.org.uk/agent-search/ukala-agent-directory/`: the first 10 agents A-Z are in the HTML (name,
  address with postcode, website link when they have one, "Show on map"); about half have a website. Pages 1-9 +
  "Next>" are `href="#"` (JavaScript); `/page/2/`, `?pg=2` and `?location=London&distance=20` all return page 1.
- robots.txt: `Allow: /`, **`Disallow: /agent/`** (the per-agent pages) and `/wp-admin` (so no admin-ajax calls
  from us), sitemap /sitemap.xml.
- Live check: `leadbot tools.dircheck --source ukala --calls` (clicks "Next>" in the headless browser and lists
  the call). If it's a plain GET on an allowed path (not /wp-admin/, not /agent/), put that URL with its page
  number in `start_urls` (cards stay `card_heading`; check the heading tag with `--source ukala`) and turn it on.

### A10. Not used, and why (15 Dec evening)
- Propertymark: unchanged (A3): location search disallowed, no profile sitemap.
- safeagent: unchanged (A4); `leadbot tools.dircheck --source safeagent --calls` now shows the search's calls
  without typing a selector (it opens `?location=<area>` and clicks "Next" if there is one).
- Zoopla / Rightmove agent lists: portals (agent 5's area, and their terms forbid scraping).

## B. Lowest-CAPTCHA segments: phrasing, Companies House codes, name rules, angles

Evidence (Ray's 8–10 Dec run, docs/LEAD_STRATEGY.md §2):

| Segment | CAPTCHA, % of forms | Straight through |
|---|---|---|
| Fire / H&S consultants | about 2% | 86% |
| Surveyors | 0% | 48% |
| Insurance / loss | about 18% | 50% |

### B1. Search phrasing (now in config/tunable.yaml v6, `seed_keywords` + `keyword_weights`)

| Template | Weight | Why |
|---|---|---|
| fire risk assessors {area} | 1.3 | consultancies; find fire door / compartmentation defects, rarely fix them |
| fire risk assessment company {area} | 1.2 | same |
| fire safety consultants {area} | 1.1 | same, plus fire engineers |
| health and safety consultants {area} | 1.0 | building H&S audits for managing agents |
| chartered building surveyors {area} | 1.0 | condition surveys, Section 20 specs |
| leak detection specialists {area} | 1.0 | trace leaks, often don't reinstate; MEMORY lists "leak-detection-only firms" |
| legionella risk assessment {area} | 0.9 | water-hygiene assessors flag plumbing work (new) |
| damp surveyors {area} | 0.9 | damp and mould findings |
| asbestos surveyors {area} | 0.8 | pre-refurbishment surveys; we don't do removal |
| CCTV drain survey {area} | 0.6 | many drainage firms also repair (competitors) |
| fire door inspection {area} | 0.6 | many inspectors also do remedials (competitors) |
| EICR testing company {area} | 0.5 | usually electricians (competitors for electrics) |
| loss assessors {area} | 1.1 | act for policyholders after escape of water and fire |
| loss adjusters {area} | 1.0 | act for insurers; independents appoint contractors |
| insurance claims assessors {area} | 0.9 | same |
| block of flats insurance broker {area} | 0.6 | claims teams for blocks; lower fit |

### B2. Companies House: SIC codes and name rules (ready to paste into `finder/companies_house.py` + `finder/guess.py`)

`guess.relevance()` currently rejects "engineering", "drainage", "electric…", "maintenance" for every code. That is
right for core, but finders need their own include/exclude rules. A finder name **must** match `FINDER_WORDS` and
must **not** match `FINDER_EXCLUDE` (tested on sample names, all correct).

```python
# companies_house.py SIC map additions
"finders": {"74909": "fire / H&S / surveying consultancy (SIC 74909)", "70229": "H&S consultancy (SIC 70229)",
            "71122": "fire / building engineering consultancy (SIC 71122)",
            "71129": "surveying / engineering consultancy (SIC 71129)", "71200": "testing / inspection (SIC 71200)",
            "74901": "environmental / asbestos consultancy (SIC 74901)", "74902": "building / quantity surveyor (SIC 74902)"},
"event_driven": {"66210": "loss adjuster / assessor (SIC 66210)", "66290": "claims management (SIC 66290)",
                 "66220": "insurance broker (SIC 66220)"},

# guess.py
FINDER_CODES = {"74909", "70229", "71122", "71129", "71200", "74901", "74902"}
LOSS_CODES = {"66210", "66220", "66290"}
FINDER_WORDS = re.compile(r"(?i)\b(fire (?:risk|safety|engineer\w*|consult\w*)|fire door (?:inspect\w*|survey\w*)|"
    r"health (?:and|&) safety|h ?& ?s\b|safety (?:consult\w*|solutions|management|services)|risk assess\w*|"
    r"asbestos (?:survey\w*|consult\w*|management)|legionella|water hygiene|damp (?:survey\w*|specialist\w*|consult\w*)|"
    r"leak detection|building survey\w*|chartered surveyors?|building consultan\w*|surveyors?|"
    r"drain(?:age)? survey\w*|cctv survey\w*)\b")
FINDER_EXCLUDE = re.compile(r"(?i)\b(install\w*|contractors?|contracting|maintenance|fire protection|passive fire|"
    r"sprinkler\w*|alarms?|extinguisher\w*|security|training|academy|recruit\w*|removals?|remediation|abatement|"
    r"stripping|plumb\w*|heating|electrical (?:services|contractors?|installations?)|builders?|construction|roofing|"
    r"cleaning|land surveyors?|topograph\w*|measured building|marine|yacht|insurance)\b")
LOSS_WORDS = re.compile(r"(?i)\b(loss (?:adjust\w*|assess\w*)|claims? (?:management|consult\w*|assess\w*|services|solutions)|"
    r"insurance (?:claims|assess\w*)|public loss|chartered loss|block (?:insurance|of flats)|"
    r"property (?:owners )?insurance|landlord insurance|commercial insurance|insurance brokers?)\b")
LOSS_EXCLUDE = re.compile(r"(?i)\b(life|health insurance|pet|motor|cars?|van|taxi|fleet|travel|mortgages?|pensions?|"
    r"wealth|financial (?:advice|planning|services)|personal injury|accident|legal|solicitors?|ppi|medical|dental|marine)\b")

def relevance(name, code=None):            # at the top, before OTHER_TRADE
    n = " ".join(LEGAL.sub(" ", name or "").split())
    if code in FINDER_CODES:
        return (2, "finder") if FINDER_WORDS.search(n) and not FINDER_EXCLUDE.search(n) else (0, "not a finder name")
    if code in LOSS_CODES:
        return (2, "loss/claims") if LOSS_WORDS.search(n) and not LOSS_EXCLUDE.search(n) else (0, "not a loss/claims name")
    ...  # existing rules unchanged
```

Tested names:
- **Pass:** London Fire Risk Assessments; Safe House Fire Safety Consultants; Acme Health & Safety Consultancy;
  Quantum Asbestos Surveys; Aqua Legionella Risk Assessments; Southern Leak Detection; Smith Chartered Surveyors LLP;
  North London Building Surveyors; Damp Survey Specialists; City Fire Engineering Consultants; Pro Fire Door
  Inspections; London Loss Assessors; Crown Loss Adjusters; Property Claims Management; Alpha Insurance Brokers.
- **Rejected:** ABC Fire Protection; XYZ Fire Alarms & Security; Sprinkler Installations UK; Asbestos Removals
  (London); Safety Training Academy; Bright Electrical Contractors; Precision Land Surveyors; Fire Extinguisher
  Services; Measured Building Surveys; Smith Motor Insurance Brokers; Life & Pensions Advice; Personal Injury Claims;
  Pet Insurance Co.
- **Known miss:** names like "Hazard Free Safety" (just "safety"). The Brave keywords still find those.

SIC 74909 and 70229 are huge codes, so the name rule must run **before** any DNS or website work (it does in
`_prepare_company`). The free bulk file (LEAD_STRATEGY §4) is the cheapest way through them.

### B3. Angles (facts only: docs/MEMORY.md §2). Never claim FIRAS, Q-Mark, BlueSky, BM TRADA or other third-party fire door certification, Awaab's Law compliance or "certified inspections"; never promise arrival times; no prices beyond the £120 + VAT call-out; no commission offers.

- **Fire risk assessors / fire safety consultants (two-way referrals):**
  - When their assessments find defects, we carry out the remedial work: fire doors FD30, FD30S, FD60, FD60S
    (closers, seals, strips) and fire stopping.
  - Every job is quoted before work starts; SafeContractor and CHAS.
  - We already work two ways with fire risk assessors. Don't name these partners in messages: only Urang, Crabtree,
    IPM and Rendall & Rittner may be named.
  - Ask: "Would you be open to referring remedial work both ways?"
  - Subject idea: "Remedial works after your fire risk assessments".
- **H&S consultants:**
  - Their building audits often list repairs: doors and locks, electrics, leaks, damp, drainage and gutters. We quote
    and do them across London and the towns within about an hour.
  - Ask: two-way referrals.
- **Building / damp surveyors:**
  - When their surveys or Section 20 specifications need a contractor, we quote: damp and mould, roofs, masonry and
    repointing, leaks, plastering and decorating.
  - 12-month warranty on every job.
  - Ask: add us to the contractors they recommend.
- **Leak detection firms:**
  - Once they've traced a leak, we handle escape-of-water make-safe and reinstatement (plastering, decorating,
    flooring, tiling), quoted before work starts.
  - Ask: "Would you be open to passing reinstatement work to us?" Don't promise to pass leak-tracing work back:
    we do leak detection ourselves.
- **Legionella / water hygiene assessors:**
  - When their risk assessments flag plumbing work, we carry it out (plumbing is one of our trades).
  - Ask: two-way referrals.
- **Asbestos surveyors:**
  - After their surveys, we carry out the repairs and refurbishment (voids, kitchens, bathrooms, decorating). We do
    **not** remove asbestos.
  - Ask: two-way referrals.
- **Loss assessors / loss adjusters / claims firms (reinstatement angle):**
  - Escape-of-water make-safe, leak detection and reinstatement, damp and mould; 24/7, attending as fast as we can
    depending on where our workers are.
  - The £120 + VAT call-out covers attending, investigating and preparing a quote; every job is quoted before work
    starts.
  - £5m public liability and £10m employers' liability; 12-month warranty.
  - Ask: "Could we be added to your list of repair contractors?"
- **Block insurance brokers:** the same facts as loss firms, framed around their clients' claims. Ask to be a contractor
  their claims team can suggest. Low weight.

The writer's existing `two_way_referrals` and `reinstatement` angle texts already fit these facts. The
segment-specific openers above are suggestions for the writer's owner.


## C. Registers for the lowest-CAPTCHA segments (researched 15 Dec)

**FIA live results (15 Dec, step 29 + WebFetch of pages 2, 8, 15), q=risk+assessment:**
- Page 1: 10 cards, 1 kept (Anstey Horne & Co Ltd, EC1Y 4UP); Midlands / South West / Wales cards dropped by
  `card_keep`, Fire Safety Assessments (East of England, Norwich NR4) by postcode.
- Page 2: 3 of 10 would be kept (Aventum Fire EC1V, GF Fire Solutions SM5, Ashby Fire Safety "UK Wide" SG1);
  Benfield (SO53) and Clear Safety (CT13) say "London & South East" but are outside our hour → postcode drops them;
  DPR has no website link. Page 8: 4 of 10 (MetroSRM SE1, Millwood SM6, South East Fire Protection RH13, Ahead
  Start ME12); Mitie "UK Wide" Derby DE72 dropped by postcode. Page 15: empty (listing ends ~page 11).
- **Decision: keep both filters.** Region text alone would admit Southampton / Kent-coast firms ("London & South
  East" covers the whole South East); postcode alone would keep a Midlands-labelled card registered in our area.
  Expect ~25-35 FIA firms in total. Tests: `tests/test_directory_live_checks.py`.

| Register | Verdict | URL / pattern | Shape | Fields | Notes |
|---|---|---|---|---|---|
| **Legionella Control Association** | **GOOD: ON** (config `lca`, live-checked step 22) | `www.legionellacontrolassociation.co.uk/directory/` → profiles `/company/<slug>/` | one alphabetical page, static links | profile: h1 name, address + postcode, phone, Cloudflare email, website link (text = URL), services, "Regions covered" | Many members are chemical / cooling-tower / lab firms. Name keep: consult, compliance, risk, safety, assess, hygiene, environmental, legionella, water management, survey, health. Name skip: chemical, cooling, heating, laborator(y), labs, analytical, utilities, boiler, pumps, filtration, manufacturing, distribution, supplies, cleaning. Profile must list London / South East / Eastern Region. Postcode from the profile |
| **Fire Industry Association** | **GOOD: ON** (config `fia`, step 22) | `/memberDirectory/loadMore/?q=risk+assessment&regions=&businessCategories=&servicesProvided=&page=1..15`. The region/category IDs are filled in by JavaScript (step 23: no `<select>` in the HTML), and label values return nothing. The keyword `q` does filter: SP205 risk assessors only; page 6 still full, page 12 empty, page 0 = page 1 | HTML fragment, 10 cards a page, each a `<h3>` name with no stable class names (cards found by heading) | name, regions, services, accreditations (e.g. BAFE SP205), address, phone, "Email us", sometimes "Visit Website" | Card text must show a region (London & South East / South East / East of England / UK Wide) **and** a risk-assessment sign (SP205, "risk assess", consultancy). Postcode must be in our areas when shown. Universities, councils, NHS bodies and similar in-house teams are skipped by name |
| **Institute of Public Loss Assessors** | **GOOD: ON** (config `ipla`, step 22) | `lossassessors.org/member-directory/` → `/members/<slug>/?utm_source=directory` (utm stripped) | WordPress, static profile links | profile: h1 name, claim types, named assessors. **No firm website, phone or address**: enquiries go via the IPLA helpline (seen on Morgan Clark and Harris Balcombe LLP) | The website comes from the free name → domain guess (`guess.guess_website`; the homepage must name the firm), else nothing is stored. Step 23: Harris Balcombe LLP found none. `candidates()` does try harrisbalcombe.co.uk/.com (LLP stripped), but `needs_proof()` makes a two-word name without agent words need a company number or postcode on the homepage, and IPLA shows neither. Fallback `guess_proof`: the homepage names the firm in full as words (domain text removed) **and** uses loss-assessor wording (loss assess, public loss, claims assess, policyholders, IPLA). Feefo and the web designer's footer links are ignored |
| ATaC (asbestos testing & consultancy) | MAYBE (config `atac`, off) | `atac.org.uk/asbestos-industry-directory/asbestos-testing-consultancy-specialist-<county>` | static county pages | name, address, email; website only on some "More about us" pages | About 70 firms nationally, so small. robots.txt allows (blocks only /umbraco/, /bin/) |
| BAFE SP205 register | MAYBE | `bafe.my.salesforce-sites.com/wb/wbCompanySearch` | Salesforce Visualforce form (postbacks) | name, BAFE reg no, region, service | 311 SP205 organisations nationally (24 Nov 2026). The crawler can't drive a postback form; FIA entries already show SP205 |
| FPA member directory | MAYBE (low) | `thefpa.co.uk/membership/member-directory?page=N` | paginated, 516 results | name + industry only, no website | Names only, so they'd need the website finder. Mixed (individuals, housing associations, contractors) |
| CABE "Find a building engineer" | MAYBE | via cbuilde.com (sign-up page `cbuilde.com/FBE_signup`) | unknown | "company details and professional services" | Directory URL not found from the workspace |
| IFE Fire Risk Assessors Register | NO | `ife.org.uk/Fire-Risk-Assessors-Register` | interactive map | **individuals** | Personal register, not firms |
| FRACS (Warrington Certification) | NO | – | – | – | **Withdrawn 31 Dec 2024**; NSI took over temporarily, moving firms to BAFE SP205 |
| IFSM TFRAR / NFRAR | NO | `nfrar.co.uk` | search by name, ID or town | **individuals** | – |
| IOSH / OSHCR | NO | – | – | individuals | No public company directory |
| CIOB | NO | – | – | chartered building *companies* | Builders = competitors |
| Property Care Association | NO (for now) | `property-care.org` find a specialist | – | – | Our fetcher was refused even robots.txt. Members are mostly damp-proofing **contractors** (competitors); only "Independent/Freelance Surveyor" members are finders. Re-check robots for our user agent on the server before any use |
| UKATA | NO | – | – | training providers | Not surveyors |
| ARCA | NO | – | – | asbestos **removal** contractors | Neither finders nor buyers |
| CILA | NO | – | – | – | No public firm directory ("contact info@cila.co.uk to verify membership") |
| RICS firms | ON (guarded) | (A5) | – | – | – |

Live check status: `fia`, `lca` and `ipla` listings checked (step 22) and on; LCA profile and TPO profile checked
(step 23). Still to run: the IPLA profile again (fallback guess), `dircheck --cards fia` on page 1, then `atac`.

Crawler behaviour that matters for these registers (15 Dec):
- **Seen profiles.** A profile fetched in the last 60 days is not fetched again (`SEEN_DAYS`).
- **Resuming.** A listing cut short by the page cap (30 a run) or by max_new is resumed next run. The 14-day
  cooldown only starts once the listing has been read to the end. Before this, LCA's single alphabetical page
  would have given about 29 profiles every 14 days.

## D. ICO register of data protection fee payers (agent 6, 16 Dec; idea #8 in docs/IDEAS_ROUND3.md)

- **Where:** https://ico.org.uk/about-the-ico/what-we-do/register-of-fee-payers/download-the-register/ (the bot reads
  this page and follows its dataset link; tunable `finder.ico_dataset_url` overrides the link).
- **Terms (read 16 Dec):** the dataset is updated daily and "made available under the terms of the ICO's copyright
  and re-use statement". It is re-usable under the Open Government Licence (v3.0 allows commercial re-use with
  attribution), but "the licence does not apply to personal data in the dataset", and anyone processing personal
  data in it must meet their UK GDPR / DPA duties. The download page states no ban on marketing use. The ICO's
  separate copyright and re-use statement page was not read from here (the workspace can't reach it); worth a look
  before relying on the source long term.
- **What we keep:** companies only. A row is stored only when the organisation name ends in Ltd / Limited / LLP / PLC /
  CIC, it isn't a public authority, its postcode area is ours (London + about an hour), a property word is in the name
  or a trading name, and the name passes the bulk-file rules (guess.relevance). Sole traders and individuals are
  dropped while reading and never written. Only these columns are read: registration reference, organisation name,
  organisation postcode, payment tier, start date, trading names, public-authority flag; contact / DPO / person
  columns are never mapped.
- **Then:** our own Companies House bulk table (same name) or one exact-name Companies House search -> active company
  -> the free website finder -> Store.add(source='ico') -> the normal checker (PECR, area, segment, do-not-contact,
  CAPTCHA). ICO trading names are never used as corporate evidence (that would widen Ray's rule; not built).
- **Attribution:** "Contains public sector information licensed under the Open Government Licence v3.0 (ICO register
  of fee payers)."
- **Live check:** `leadbot finder.ico --report` (diagnostics channel, read-only). Switch: tunables `finder.ico`.

## F. Open-data register files (BLOCKB, 16 Dec; both OFF until the lead reads the read-only measure)

- **Charity Commission register extract** (`leadbot/finder/charities.py`, tunables `finder.charities`): housing
  charities (classification 107) that are bodies corporate (CIOs, charitable companies), in our area, with a website
  and income >= GBP 50k. Only the `charity` and `charity_classification` files; the trustee file is never read; no
  address lines, email, phone or person data. **Attribution:** "Contains public sector information licensed under
  the Open Government Licence v3.0 (Charity Commission for England and Wales, register of charities)."
- **Co-operatives UK open data** (`leadbot/finder/coops.py`, tunables `finder.coops`): housing co-ops that are bodies
  corporate (registered societies, companies), in our area, with a website. Licence: Open Data Commons Attribution
  License (ODC-by v1.0). **Attribution:** "Contains data from Co-operatives UK (open data, ODC-by v1.0)."
- **CQC care directory** (`leadbot/finder/cqc.py`, tunables `finder.cqc`): independent care-home operators (care home,
  not NHS / council, ownership Organisation, a Companies House number, 1-9 homes, our area, own website). Never the
  registered manager / nominated individual or any person column. **Acknowledgement (CQC asks for it):** "This service
  uses CQC information (Care Quality Commission, Open Government Licence v3.0)."
- Column names are config in all three (the data guides could not be read from the build workspace):
  `leadbot finder.charities --measure` / `leadbot finder.coops --measure` print the real header first.

## E. Segment from official records (agent 6, 16 Dec; idea #5)

A firm whose site shows no target type is still a target when an official record says so: block companies registered
care of it (ch_agents), its company at SIC 68320 in our bulk table, TPI or FIA membership, or a TPO listing with a
management name. Every other check still runs. Past "no target segment fit" rejects with such a record go back to the
checker once per firm (nightly, at most 500 a night). Dry run: `leadbot checker.records` (diagnostics channel).
Switch: `leadbot/checker/fixflags.py` "segment_record".
