# Directory configs and finder targeting (15 Dec 2026, agent 6)

Everything here was researched from the workspace with WebSearch/WebFetch (text only: no JavaScript, no network
panel). **Every directory below is LIVE CHECK NEEDED** and stays `enabled: False` in
`leadbot/finder/directories.py` until checked on the server.

## Live check, one command per directory

```bash
cd /docker/constfix-leads
docker compose exec -T leadbot python -m leadbot.tools.dircheck "<listing url>"                 # suggests selectors
docker compose exec -T leadbot python -m leadbot.tools.dircheck "<listing url>" "<cards>" "<card_name>"  # shows name -> website
```

`leadbot/tools/dircheck.py` is read-only. It fetches through PoliteFetcher (robots.txt, honest user agent,
per-host delay), finds the element that repeats once per external website link, prints the text inside the first
card, and shows the next-page link. Once the output looks right:

1. Put the selectors into the config.
2. Run `directories.enable(ctx, "<name>")`.
3. Set tunables `sources.directories` above 0.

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

### A2. TPO find-a-member: **MAYBE (needs the XHR endpoint)**
- `https://www.tpos.co.uk/find-a-member`: the results area says "Search results will appear here" and is filled by
  JavaScript. The page's design system shows a card format of: trading name, address, **"Company name and number:
  … Limited 09876543"**, and "Status: Full Member". That would be a free PECR corporate check.
- **robots.txt:** `Allow: /` for general crawlers. AI-training bots (GPTBot, ClaudeBot, CCBot…) are disallowed. We
  are a lookup crawler (ConstFixLeadBot), not a trainer. Content-Signal: search=yes, ai-train=no.
- **Size:** 38,880 members (CTSI Approved Code page), sales and lettings, many of them sole traders.
- **Live check:** in a real browser, search a town and note the request in the network panel (probably a WordPress
  `/wp-json/...` route or `admin-ajax.php`), its parameters and its JSON fields. Then either set `render: True` with
  the right URL and `cards`, or ask agent 3 for a small JSON adapter. Until then it stays off.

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
- The old `nals` config was replaced by `safeagent` (a guessed URL, disabled). Live check as for TPO.

### A5. RICS firm finder: **NO**
- Location pages `https://www.ricsfirms.com/search/<Town>_<id>/` (e.g. London_25837, Croydon_135, Guildford_188)
  load their results with JavaScript.
- Office pages `/office/<6-digit id>/<Firm-Name>` (a child sitemap `/sitemap/offices/` lists thousands) show the name,
  address, "RICS Regulated Firm" and phone behind "Reveal number", but **no website link**.
- robots.txt: no Disallow lines.
- The config stays off. Surveyors come in through Companies House and Brave instead (section B).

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

| Register | Verdict | URL / pattern | Shape | Fields | Notes |
|---|---|---|---|---|---|
| **Legionella Control Association** | **GOOD** (config `lca`, off until live-checked) | `legionellacontrolassociation.co.uk/directory/` → profiles `/company/<slug>/` (old domain legionellacontrol.org.uk redirects; old `/search/?r=5&p=N` region pages are gone) | one alphabetical page, static links | name; profile: address, email, website (to confirm) | Water-hygiene assessors flag plumbing work. Filters (region, category "Legionella Risk Assessment Services") exist; parameter names not visible yet |
| **Fire Industry Association** | **GOOD** (config `fia`, needs filter IDs) | `fia.uk.com/membership/member-directory.html`; more via `/memberDirectory/loadMore/?q=&regions=&businessCategories=&servicesProvided=&page=N` | static HTML fragment, 10 cards a page | name, regions, services, accreditations (e.g. BAFE SP205), address, phone, Cloudflare email, sometimes "Visit Website" | 1,428 members, **88 Fire Risk Assessment**, 460 London & South East. Most members are alarm/extinguisher firms. robots.txt allows it. Run `dircheck --links` to read the IDs |
| **Institute of Public Loss Assessors** | **GOOD** (config `ipla`, off) | `lossassessors.org/member-directory/` (+ members sitemap) | WordPress; probably static profile links | profile: credentials, contact details, specialisms | robots.txt allows (blocks /search/, /tag/…). Filters: claim type (Escape of Water, Fire, Flood…) × location (London, Home Counties, S.E.) |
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
| RICS firms | NO | (A5) | – | – | – |

Live check order: `fia` (`dircheck --links` for the IDs, then `dircheck` on a loadMore page for the card selector),
then `lca` and `ipla` (`dircheck --links` on the listing, then `dircheck` on one profile page), then `atac`.
