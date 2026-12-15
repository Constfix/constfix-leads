# Lead strategy: who to target, where to find them free, how to word it (15 Dec 2026, agent 6)

Ray's target (15 Dec 12:48): **form leads with no CAPTCHA**, 250+ a day, plus 50–70 emails from sales@. Nothing paid.
Facts we may use in messages: docs/MEMORY.md section 2 only. Corporate subscribers only (PECR). No scraping of search
engines, no logins, robots.txt respected, no CAPTCHA solving.

## 0. Top 5 changes, in order of impact

1. **Optimise on the real target.** Score keywords, sources and segments by *no-CAPTCHA forms submitted per search
   or source request*, not by "verified". The forms lane already records `captcha` per firm in `form_notes`, so the
   brain should use it (finding for whoever owns brain.py/keywords.py). Also add a cheap pre-check before Playwright:
   fetch the contact page HTML and look for `g-recaptcha`, `grecaptcha`, `recaptcha/api.js`, `hcaptcha`, `cf-turnstile`,
   `friendlycaptcha`. If any is found, send the firm to the email channel instead of the forms queue (finding for
   checker/forms owners).
2. **Put more weight on the firm types with the fewest CAPTCHAs** (measured, section 2): fire/H&S consultants and
   surveyors (finders), loss assessors (event-driven), and independent block/estate managers rather than sales-led
   estate agents. **Done in config/tunable.yaml v4.**
3. **Companies House bulk file instead of API paging plus paid search.** The free monthly CSV (470 MB) can be filtered
   offline by SIC code, postcode area and name, with the strict include/exclude lists in section 4. Then use the free
   domain guesser. Drop SIC 81100 from core: it returns competitors (cleaning, maintenance, plumbing).
4. **Community housing from free government data, mainly for email.** That means Charity Commission
   (Accommodation/housing, CIO or charitable company), the RSH provider list plus stock by local authority, the
   Co-operatives UK open data CSV, and council TMO pages. These are a very good fit and publish emails. Most have no
   general enquiry form, or only a residents' repair form, so they belong in the email channel.
5. **Live-check two high-fit member directories, then build them if robots allows:** TPI (about 380 managing-agent
   firms) and TPO find-a-member, which shows company name and number so the corporate check comes free. Propertymark
   is only usable through its static `/company/*.html` profile pages; never use its disallowed `?searchQuery=` URLs.

## 1. How the evidence was gathered

- **Ray's own form run, 8–10 Dec (`data/seed/forms_used.csv`, 1,330 firms)** is the only trustworthy CAPTCHA data. The
  9 Dec batch logged **no** CAPTCHAs at all (its agent didn't record them), so CAPTCHA rates below use **8 + 10 Dec
  only** (763 firms with a site). "Straight through" rates use all three days.
- WebFetch only returns page **text**, so it cannot see invisible reCAPTCHA v3 or script tags. Spot check:
  aspectpropertymanagement.co.uk was logged "Captcha" on 8 Dec, but WebFetch saw only a honeypot field. Live CAPTCHA
  checks must therefore use the bot's own Playwright inspection, or the raw-HTML marker check in change 1.

## 2. Measured: CAPTCHA and straight-through rates by firm type (classified by firm name)

| Type (by name) | Firms (8+10 Dec) | CAPTCHA, % of forms | No usable form | Straight through, all 3 days |
|---|---|---|---|---|
| Estate agent / "property" company | 259 | **30%** | 21% | 34% of 348 |
| Unclear name | 316 | 27% | 27% | 44% of 524 |
| Block / leasehold / managing agent | 105 | **23%** | 26% | 40% of 182 |
| Lettings | 32 | 21% | 9% | 26% of 34 (many tick boxes) |
| Insurance / loss | 30 | 18% | 27% | 50% of 42 |
| Housing association / charity / co-op / TMO | 15 | (2 of 4 forms) | **73%** | 41% of 102 |
| Fire / safety / H&S | 59 (all days) | **~2%** (1 of 56) | 5% | **86%** of 59 |
| Surveyors | 25 (all days) | **0%** | 24% | 48% of 25 |

Reading it:
- **Sales-led estate agents are the CAPTCHA-heaviest.** Their sites are mostly built on estate-agency platforms
  (Reapit/Agency Pilot, Homeflow, Starberry, Expert Agent, Alto/Vebra, Spectre and similar), which ship with reCAPTCHA.
  Small independents on WordPress (Contact Form 7, WPForms, Elementor) are far cleaner; many use only a honeypot field.
- **Block and estate managers** are the best clients and only moderately CAPTCHA'd. Prefer small and medium
  independents.
- **Finders** (fire risk / H&S consultants, surveyors) are almost CAPTCHA-free and proven partners (Hazard Free Safety,
  London Fire Risk and Doors, Bakers Fire Safety).
- **Community housing** rarely has a general form (73% had none, or only a residents' repair form). Email them instead.

## 3. Client types ranked for "no-CAPTCHA forms" (fit × form likelihood × volume)

1. **Independent block and estate managing agents** (incl. RMC/RTM agents). They run approved-contractor lists and
   onboard by supplier form (insurance, RAMS, SafeContractor/CHAS, all of which we have). Proven: Urang, Crabtree, IPM,
   Rendall & Rittner, Mayfords, Petty Son & Prestwich, XL Property. CAPTCHA about 23% measured. London plus 1 hour:
   several hundred firms (TPI alone has about 380 managing-agent firms nationally, managing 58,000 blocks).
2. **Fire risk assessors, fire safety and H&S consultancies** (finders; two-way referrals). Their inspections turn up
   remedial work: fire doors FD30/FD30S/FD60/FD60S, fire stopping, damp, leaks. About 2% CAPTCHA, 86% straight through.
   Hundreds in London and the South East.
3. **Building surveyors, damp and leak specialists, EICR testers, drainage CCTV, asbestos surveyors** (finders). 0%
   CAPTCHA measured (small sample), about half straight through. Large pool; many are sole traders, so the checker's
   corporate rule matters.
4. **Letting agents with a management department** (independents, not chains). Repairs on managed lets; they keep
   contractor lists. 21–30% CAPTCHA (portal-built sites). The biggest pool (thousands in London), so the platform filter
   in change 1 is what makes them pay off.
5. **Loss assessors, independent loss adjusters, claims management firms** (event-driven). Escape-of-water make-safe and
   reinstatement. About 18% CAPTCHA, 50% straight through. Small pool.
6. **Small housing associations, almshouse charities, housing co-ops, TMOs, CLTs.** Excellent fit (they commission
   repairs directly, many outside big frameworks; St Pancras Almshouses is warm), but they mostly lack forms, so
   **email**. About 289 housing co-ops in London (London Federation of Housing Co-ops figure); TMOs and small registered providers and almshouse
   charities in London and the South East number in the low hundreds (estimate).
7. **Serviced-accommodation / HMO / co-living operators.** Medium fit. Many are sole traders, and booking-engine sites
   tend to be CAPTCHA'd (estimate). Keep at low weight.
8. **PBSA and build-to-rent operators, large housing associations, national facilities managers, insurer repair
   networks.** They procure through supplier portals and frameworks (Delta eSourcing, Atamis, In-Tend, ProContract,
   Contractor Connection). **Not cold-form targets:** Ray registers on the portals.
9. **Don't fit:** sales-only estate agents, the big chains and groups (already excluded), developers and housebuilders,
   councils' large repairs contracts, care homes, schools (their forms go to admissions and parents), churches and
   dioceses (frameworks), individual landlords and Airbnb hosts (individuals: PECR).

## 4. Companies House: SIC codes and name filters (ready to paste for the finder owner)

```yaml
companies_house:
  core:
    "68320": {firm_type: "property / block management (SIC 68320)"}       # management of real estate on a fee basis
    "68310": {firm_type: "letting / estate agent (SIC 68310)",              # only with a management or lettings word
              require_name: "letting|lettings|lets\\b|property management|block|estate management|residential|managing"}
    "68201": {firm_type: "housing association (SIC 68201)"}                 # renting/operating HA real estate -> email
    "98000": {firm_type: "RMC/RTM -> care-of managing agent", care_of_only: true}
  finders:
    "74909": {firm_type: "consultancy (SIC 74909)",
              require_name: "fire|safety|risk|compliance|h ?& ?s|health and safety|asbestos|damp|survey"}
    "71200": {firm_type: "testing / inspection (SIC 71200)",
              require_name: "fire|safety|asbestos|eicr|electrical testing|inspection|damp|leak|drain|survey"}
    "71129": {firm_type: "surveying / engineering (SIC 71129)",
              require_name: "survey|building consultan"}
  event_driven:
    "66210": {firm_type: "loss adjuster / assessor (SIC 66210)",
              require_name: "loss|adjust|assess|claims"}
  operators:
    "55900": {firm_type: "accommodation operator (SIC 55900)",
              require_name: "serviced|apartment|aparthotel|student|co-?living|living\\b"}
    "68209": {firm_type: "letting operator (SIC 68209)",
              require_name: "serviced|apartment|co-?living|hmo|student|lettings|living\\b"}
  # removed: "81100" combined facilities support - returned cleaning/maintenance/plumbing competitors on 15 Dec
exclude_name: >-
  ^\d|\bno\.? ?\d|\(\d|holdings?|investments?|investors?|nominees?|capital|ventures|freeholds?|\bspv\b|
  developments?|developers?|construction|builders?|building services|contract(?:s|ors|ing)|maintenance|repairs?|
  handyman|plumb|heating|gas\b|roof|decorat|electrical(?! testing)|cleaning|cleaners|janitorial|security|
  care\b|nursing|recruit|staffing|catering|logistics|transport|removals|print|beauty|dog|pet\b|
  residents?|tenants? association|\brtm\b|right to manage|(?:road|street|court|house|mansions|gardens|close|lodge|
  place|terrace|avenue|square|wharf|quay) (?:\(.*\) )?(?:management|residents|freehold|rtm)
# 'properties' alone = landlord SPV: skip unless the name also has a letting/management word
properties_needs: "letting|lettings|management|managing|estates?\\b"
locations: all 33 boroughs + the towns in config/tunable.yaml areas.towns (registered-office locality or postcode area)
```

Bulk route (no API paging, no Brave): <https://download.companieshouse.gov.uk/en_output.html> is the "Free Company Data
Product", a monthly snapshot of all live companies. It comes as one 470 MB ZIP or 7 parts of about 70 MB, CSV, and
includes SIC codes and registered office. Filter by SIC, postcode prefix (E, EC, N, NW, SE, SW, W, WC, plus the
commuter towns' areas) and the name rules, then run the free domain guesser.

## 5. Sources: free, lawful, bulk-friendly

| Source | URL | Gives | Access | Verdict |
|---|---|---|---|---|
| Companies House API (in use) | api.company-information.service.gov.uk | name, number, SIC, office | free key | **GOOD** |
| Companies House Free Company Data Product | download.companieshouse.gov.uk/en_output.html | all live companies, SIC, address | monthly CSV, free | **GOOD** (build next) |
| Charity Commission full register | register-of-charities.charitycommission.gov.uk/register/full-register-download | name, **type** (CIO / Charitable company / Trust / Other), **web, email, phone**, company no.; classification 107 "Accommodation/housing"; area of operation | daily JSON/TXT extract, no reuse restrictions stated on the page | **GOOD** (build next). Corporate types only; never use the trustee table |
| RSH registered providers list | gov.uk/government/publications/registered-providers-of-social-housing | name, reg. number, non-profit/profit, corporate form | monthly, static HTML "accessible version" + XLSX | **GOOD** (names only; needs website finder) |
| RSH stock by local authority | gov.uk/government/statistics/registered-provider-social-housing-stock-and-rents-in-england-2025-to-2026 | which providers own stock in each LA, and how much | Excel look-up tool | **GOOD** to keep small providers with London/SE stock |
| Co-operatives UK open data | uk.coop/resources/open-data | co-ops incl. Housing sector, postcodes, reg numbers | CSV, ODC-by licence | **GOOD** |
| Council TMO pages | e.g. lambeth.gov.uk/housing/council-tenants/get-involved/tenant-management-organisations-tmos (11 TMOs with email + website); Southwark, Hackney (9), Islington, Royal Greenwich (2) | name, address, email, website | static pages | **GOOD** (small hand-curated seed list, ~60–80 London TMOs) |
| Contracts Finder / Find a Tender OCDS APIs (in use) | contractsfinder.service.gov.uk/Published/Notices/OCDS/Search ; find-tender.service.gov.uk/api/1.0/ | buyers of small repairs contracts | free, no key, OGL | **GOOD** (keywords below) |
| TPI member directory (ARMA + IRPM) | tpi.org.uk/tpi-community/member-directory/ | about 380 managing-agent firms | robots.txt allows all; map UI, probably JS | **MAYBE** (live-check for a JSON endpoint; highest-fit list) |
| TPO find-a-member | tpos.co.uk/find-a-member | company name **and number**, address | results load dynamically; robots allows general crawlers (blocks AI-training bots) | **MAYBE** (live-check the XHR endpoint) |
| Propertymark find-an-expert | propertymark.co.uk/find-an-expert.html | 12,952 members; profile pages `/company/*.html` show address, **website**, phone (email obfuscated) | first 12 cards static, "Load more" by JS; robots disallows `?searchQuery=` and `/search.html?sortBy=`; sitemap has no profiles | **MAYBE** (live-check the load-more endpoint; heavy on portal-built sites) |
| Flat Living "Find an ARMA member" (2024) | flat-living-mag.foleon.com/flm/march-2024-flat-living-magazine/find-arma-member | regional names (London N/E/S/W) | static, dated | **MAYBE** (seed names into website finder) |
| Co-operatives UK directory pages | uk.coop/directory (Housing: 783) | name, address, profile | static HTML | **MAYBE** (use the CSV first) |
| CLT Network map | communitylandtrusts.org.uk/about-clts/find-a-community-land-trust | CLT website, postcode | map (probably JS) | **MAYBE** (few in London) |
| ASAP serviced-apartment members | staywithconfidence.com | operators | unknown | **MAYBE** (low weight) |
| HMO licence registers | e.g. Camden on data.gov.uk; RBKC/Greenwich PDFs | managing agent names | Camden: "not intended for marketing purposes"; others: personal data | **NO** |
| Almshouse Association | almshouses.org | no public member list | n/a | **NO** (use Charity Commission) |
| CCH / London Federation of Housing Co-ops | cch.coop | no public list | n/a | **NO** (use RSH + Co-ops UK) |
| Unipol landlord directory | unipol.org.uk/landlords/profile | JS; city filter has no London | n/a | **NO** |
| ARL (ex-UKAA) BTR members, PBSA operator lists | n/a | big corporates on portals | n/a | **NO** (portals via Ray) |
| Property Redress agent finder | propertyredress.co.uk/agent-finder | single-lookup form | n/a | **NO** |
| OSCR Scottish register | oscr.org.uk | terms forbid direct marketing; outside our area | n/a | **NO** |
| Rightmove / Zoopla agent lists | n/a | terms forbid | already blocked | **NO** |

**Tender keywords** (Contracts Finder / Find a Tender; London + South East; value up to about £250k): "responsive
repairs", "reactive repairs", "reactive maintenance", "void works", "voids", "minor works", "fire door", "fire stopping",
"damp and mould", "roof repairs", "gutter", "drainage", "planned maintenance", "measured term", "dynamic purchasing
system repairs", "out of hours repairs", "estate maintenance". Small buyers (TMOs, small housing associations, almshouse
charities, academy trusts) become **email** prospects. A London responsive-repairs award won by a main contractor is a
**supply-chain portal** lead for Ray, not a cold form.

### 5a. Ten more free sources for small London block managers / letting agents (researched 15 Dec, agent 6)

The aim is small independent firms that are likely to have a plain form. Every source was checked for robots.txt
and terms, and whether it lists firms rather than individuals. **No new source earns GOOD.** The GOOD sources for
this niche are the ones already running:
- the **TPO businesses sitemap → profiles** (directory `tpo`, on 15 Dec: company number, postcode, website,
  sectors);
- the **TPI member directory** (`tpi`);
- **Companies House** SIC 68320 / 68310 with London postcodes and name words (agent 3);
- **OSM** `office=estate_agent` (agent 3).

The cheapest next gain is widening the TPO slug filter (docs/DIRECTORY_CONFIGS.md A2), not a new source.

| # | Source | What it gives | robots / terms / data | Verdict |
|---|---|---|---|---|
| 1 | **FreeIndex** London categories (`freeindex.co.uk/london-letting_agents.htm`, plus property-management categories) | Small independents that list themselves (24 under "London letting agents"); profile pages | robots.txt allows category and profile pages for general bots (blocks /admin/, /private/, quote requests, /business-advice/). **Terms not found from here**: read freeindex.co.uk's terms before any use | **MAYBE** (small; terms first) |
| 2 | **rentright.co.uk** borough lists (`/agents/greater_london_<borough>/…`) | Letting agents per borough: name, address, phone | robots.txt allows /agents/. Pages didn't load from here, so it's unknown whether entries link to the firm's own site. Listings look portal-fed (more agency platforms, ~30% CAPTCHA). Terms unchecked | **MAYBE** (live-check `dircheck --links`, then terms) |
| 3 | **020.co.uk** London letting-agent / property-management pages | Small London firms, with the firm's domain shown in the listing text | Not reachable from here (DIRECTORY_CONFIGS A8); config `020` exists, off. robots / terms unchecked | **MAYBE** (live-check on the server) |
| 4 | **First-tier Tribunal (Property Chamber) London decisions** on GOV.UK (`assets.publishing.service.gov.uk/...` PDFs) | Service-charge decisions name the **managing-agent firm** of London blocks (e.g. "Respondent's managing agent") | Public decisions; PDFs need text extraction; firm names only → free website guess. **Never mention the case in a message**; leave out individuals (applicants are people) | **MAYBE** (low priority: effort vs yield) |
| 5 | Borough **property-licence public registers** (Camden open data, Barnet CSV, RBKC / Greenwich / Newham PDFs) | Licence holder and **managing agent** name + address | Housing Act 2004 s.232 transparency registers. Barnet's says "**not intended for marketing purposes**" (Camden likewise, §5); mostly landlords' personal data; Ealing only by appointment / paid | **NO** (reconfirmed) |
| 6 | Council **Gold Standard / landlord charter** registers (Southwark, Wandsworth, H&F) | Charter members | Southwark: 16 entries, about ¾ individuals, no websites | **NO** |
| 7 | **London Landlord Accreditation Scheme (LLAS)** / Mayor's **London Rental Standard** | Accredited landlords / agents | No public list of accredited agents: councils point to checking a named landlord. The LRS sign-up list (307 firms) is a 2015 programme, not a live register | **NO** |
| 8 | **Client-money-protection** member lists (Client Money Protect, Money Shield, UKALA CMP) | Letting agents holding client money | Client Money Protect's members page has **no list** (member portal only); Money Shield's search didn't load from here; at best single lookups | **NO** |
| 9 | **Yell** | Business listings | robots.txt disallows `/ucs/` (the search URLs) and `/search/`; Yell's terms prohibit automated means to monitor or copy the site | **NO** |
| 10 | **London Chamber of Commerce** member directory | Member companies by category | Directory states third-party use of its data for any commercial purpose is prohibited | **NO** |
| – | **GLA Rogue Landlord & Agent Checker** | Prosecuted / fined / expelled landlords and agents (all 33 London authorities feed it) | Not a lead source. Possible **exclusion / flag** input for Ray to decide (contacting prosecuted agents is a reputational risk) | **NO** as a source |
| – | Rightmove / Zoopla / OnTheMarket agent lists | ~3,800 London letting agents | Terms forbid (already in §5) | **NO** |

## 6. Keywords (config/tunable.yaml v4)

- Brave's free share is about 30 searches a day, so templates are fewer and sharper, and worded the way **small
  independents describe themselves** on their own sites ("block management company", "managing agents for flats",
  "leasehold management company", "RTM company managing agent", "estate management company"). Portal-style phrases
  ("estate agents", "letting agents near me") are left out because they surface CAPTCHA-heavy platform sites.
- `keyword_weights` boosts block/leasehold templates (1.2–1.3) and fire/H&S finders (1.0–1.2), and damps
  "lettings and property management" (0.7) and "fully managed lettings" (0.6).
- Finders weight 0.4 → 0.7; event-driven 0.3 → 0.4; operators 0.3 → 0.2; sellers stays 0.
- 22 commuter towns added, all within about an hour of London by train. That keeps more Companies House pages free,
  without spending Brave searches.
- Paid sources (places, hunter) keep their weights, but only run if a key is set; in free mode none is.

## 7. Message angles per segment (facts from MEMORY section 2 only)

- **Block / estate managers, RMC/RTM agents:**
  - The ask: a place on their approved contractor list.
  - What we do: London and the towns within about an hour of it, mainly blocks of flats.
  - Terms: £120 + VAT call-out (attend, investigate, find the problem, prepare a quote); same price every day,
    including evenings, weekends and bank holidays; every job quoted before work starts.
  - Credentials: SafeContractor and CHAS; £5m public liability and £10m employers' liability; 12-month warranty.
  - Clients we may name: Urang, Crabtree, IPM, Rendall & Rittner.
- **Letting agents (management):** the same, framed around managed lets: leaks, electrics, damp and mould repairs,
  locks, voids, every job quoted. Do **not** offer the 10% commission cold (Ray agrees it only when asked).
- **Small housing associations, almshouses, co-ops, TMOs, CLTs:** plain and short.
  - What we do: responsive repairs, voids, damp and mould repairs, fire doors FD30/FD60, roofs and gutters.
  - Assurances: every job quoted before work starts; 12-month warranty; SafeContractor and CHAS; registered waste
    carrier.
  - Never claim Awaab's Law compliance or "certified inspections".
- **Fire risk / H&S consultants, surveyors (finders):** two-way referrals.
  - What we offer: when their inspections turn up remedial work (fire doors FD30/FD30S/FD60/FD60S with closers,
    seals and strips; fire stopping; damp; leaks), we quote and carry it out.
  - Never claim third-party fire door certification (FIRAS, Q-Mark, BlueSky, BM TRADA).
- **Loss assessors / adjusters / claims firms:**
  - What we do: escape-of-water make-safe, leak detection and reinstatement; 24/7, attending as fast as we can.
  - Never promise an arrival time.
- **Trade partners / FM firms (only if a segment is added later):** we can attend under a partner's brand (white-label,
  as agreed with AWJ Construction).

## 8. Findings for other owners (not changed here)

- **finder (agent 3):**
  - SIC map and name filters as in section 4; drop 81100 from core.
  - Bulk CH file; Charity Commission / RSH / Co-ops UK / TMO importers (email channel).
  - Live-check TPI and TPO endpoints.
- **checker / forms (agents 1–2):**
  - Raw-HTML CAPTCHA marker pre-check before Playwright.
  - Estate-agency platform fingerprints (reapit, homeflow, starberry, expertagent, vebra/alto, spectre, agentaccount,
    rezi) → treat the forms channel as unlikely and prefer email.
  - Classify residents' repair-report forms as unusable (already a flag).
- **brain / keywords:** rank keywords and sources by *no-CAPTCHA forms sent per unit of effort*. A source or keyword
  whose forms are over 40% CAPTCHA'd after 20 tries should be down-weighted automatically.
