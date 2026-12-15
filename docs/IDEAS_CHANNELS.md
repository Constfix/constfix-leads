# New lead channels: directories, contractor networks, inbound (agent 5, 15 Dec 2026)

Ray, 23:47: "look other ways for us to gather leads on the bot without us doing anything, like contacting business
listings via there if theres forms anything… keep upgrading… grab a lot of leads without me doing anything".

Rules used for every channel below (docs/MEMORY.md, BRIEF.md): free only; robots.txt and the site's terms are
respected; the bot never creates accounts, never types passwords / bank / tax / ID details, never ticks
declarations or accepts terms, never solves CAPTCHAs; a directory's own "message this business" box is never used
for supplier pitches (those boxes are for customers' service enquiries); a directory is only used to find a
firm's **own website**, and only where its terms don't forbid automated collection or marketing use.

## Ranked by expected leads (what was built is marked BUILT)

| # | Channel | Expected | Ray once | Bot does | Status |
|---|---|---|---|---|---|
| 1 | **Plentific provider marketplace** (free, "zero fees"; repairs jobs from big landlords and housing providers) | High: a stream of jobs, not one lead | Sign up once (account; ~15 min) | Queues the sign-up with copy-ready answers (`/registrations`) | BUILT (target `plentific`, kind portal) |
| 2 | **Fixflo Contractor Marketplace** (block managers' in-hours reactive repairs; London handyperson roll-out; fixed rate cards) | High: exactly ConstFix's niche | One email / call to Fixflo's network team | Reads Fixflo's page, follows any join link; queues it for Ray | BUILT (target `fixflo_marketplace`) |
| 3 | **Sedgwick Repair Solutions UK contractor network** (insurer property claims) | Med–High | Nothing if the form has no CAPTCHA / declaration | Fills and sends the "become a service provider" form (registration gate, proof) | BUILT (target `sedgwick_uk`) |
| 4 | **Home-emergency trade networks**: HomeServe UK, 24\|7 Home Rescue, CORGI HomePlan | Med (plumbing, drainage, electrics subcontract) | Only where a form wants an account / declaration | Same as 3 | BUILT (targets `homeserve_uk`, `homerescue247`, `corgi_homeplan`) |
| 5 | **London repairs main contractors' supply chains**: Mears, Wates, Ian Williams, Fortem, United Living, Osborne, Rydon, Mulalley, Equans; Davies claims supply chain | Med: subcontract voids / responsive repairs for councils and HAs | Portal sign-ups (most use Constructionline / own portals) | Finds each supplier page from the home page, classifies it, fills simple forms, queues portals | BUILT (targets, home-page link finding) |
| 6 | **Housing associations with open approved-contractor lists** (first: Co-op Homes, West London / Berkshire, uses Fixflo, "always looking for contractors") | Med per HA | Usually nothing | Registration + the HA also enters the normal forms lane as a buyer | BUILT (target `coop_homes`, buyer) |
| 7 | **ARHM member directory** (retirement housing managers: ~55 members, ~100,000 homes; profiles at root slugs) | Low–Med (30 named; London-relevant ones go through the checker) | Nothing | Directory crawl → each member's own website → forms lane | BUILT, **off until live check** (config `arhm`) |
| 8 | **ARCO members** (retirement community operators; one public page with website links) | Low (7 in London + 1 hour) | Nothing | Seeds the 7 websites into the finder once | BUILT (`finder/member_lists.py`) |
| 9 | **Inbound listings for ConstFix itself** (Google Business Profile, Bing Places, Apple Business Connect, Checkatrade free profile, CHAS / SafeContractor profile completeness) | Med over months (firms find ConstFix) | Each needs his sign-in once (list below) | Can check the public pages show the same name / phone / postcode (next build) | Documented |
| 10 | General consumer directories (Yell, Thomson Local, FreeIndex, Cylex, Hotfrog, Scoot, Brownbook, 192.com, Yelp) and property portals (Rightmove, Zoopla, OnTheMarket) | — | — | Nothing | **NO** (terms / robots / wrong audience, below) |

Not repeated here: public-sector portals and DPS/frameworks (Find a Tender, London Tenders Portal, Delta, L&Q,
Clarion, PfH, LHC, Constructionline, Achilles…) are in `leadbot/portals.py` (agent 10); member directories already
crawled (TPI = ARMA + IRPM, TPO, LCA, FIA, IPLA) are in `docs/DIRECTORY_CONFIGS.md` (agent 6); award winners in
`finder/awards.py` (agent 3).

## 1. Business directories and listings

Verdict per directory. "Harvest" = may the bot read the listing only to find the firm's own website?
"Message form" = may the bot use the directory's "contact this business" box for a supplier pitch?

| Directory | robots.txt (generic bots, read 15 Dec) | Terms | Harvest | Message form | Notes |
|---|---|---|---|---|---|
| Yell.com | Disallows `/search/`, `/ucs/` (search results), `/customerneeds/sendenquiry`; `/biz/` profiles not listed | Forbids any automated means (robots, scripts, spiders) to monitor or copy the site | **NO** | **NO** (robots disallows the enquiry path; consumer box) | Listings are mostly trades (our competitors) anyway |
| Thomson Local | robots.txt not reachable from here | Not checked; assume consumer directory terms | **NO** until terms are read | **NO** | Same audience problem as Yell |
| FreeIndex | Only `/admin/`, `/private/`, quote requests, business advice blocked | Forbids using the site to build or verify databases and bans FreeIndex data as a source for direct marketing | **NO** | **NO** (quote-request box is for customers) | Clear terms "no" |
| Cylex UK | Blocks search `/s?`, `/contactform`, `/api/`; company pages allowed | Terms page not reachable from here | **NO** until terms are read | **NO** (`/contactform` disallowed) | Independent check (Sept 2026) found ~1 in 5 limited-company listings no longer an active company: poor data |
| Hotfrog | Only `/search/ankh/` blocked for generic bots; **ClaudeBot blocked entirely**; datacenter IPs blocked per scraper vendors | Not read | **NO** | **NO** | Blocks AI and server traffic: don't go round it |
| Scoot | Not checked | Not checked | **NO** (consumer directory, same data as others) | **NO** | — |
| Brownbook | `Crawl-delay: 10`; `/businesses/` disallowed, `/business/<id>` allowed; `/business/emailme/` disallowed | Terms page not reachable | **NO** until terms are read | **NO** (robots disallows the email path) | — |
| 192.com business | Not checked | People-search service | **NO** | **NO** | Personal data heavy |
| Yelp UK | — | Forbids automated scraping or data extraction | **NO** | **NO** | — |
| Bing Places / Apple Maps | No public directory to crawl (map APIs have their own terms) | — | **NO** | **NO** | Inbound only (section 3) |
| Rightmove / Zoopla / OnTheMarket agent directories | — | All three forbid automated access / scraping | **NO** | **NO** (lead forms are for property enquiries) | Agents found here are already reached via TPO / Propertymark data |
| ARMA, IRPM (= TPI) | — | — | YES | n/a | Already ON (config `tpi`) |
| TPO | — | — | YES | n/a | Already ON (config `tpo`, sitemaps) |
| Propertymark | Disallows `?searchQuery=` | — | NO (no allowed listing) | n/a | Unchanged (agent 6) |
| safeagent (ex-NALS) | — | — | MAYBE (needs the XHR endpoint seen in a browser) | n/a | Unchanged (agent 6) |
| UKALA | — | — | NO | n/a | No public firm directory found |
| RICS Find a Surveyor / ricsfirms | — | — | NO (JavaScript; office pages show no website) | n/a | Unchanged |
| **ARHM** (Association of Retirement Housing Managers) | Not yet read by the server: the live check does it | Not yet read | **MAYBE → config `arhm`, off** | n/a | `/member-search/` lists ~30 members linking to profiles at root slugs (`/amplius`, `/Housing-21`, `/paramount-block-estate-management/`…) |
| **ARCO** (retirement community operators) | `Crawl-delay: 10`; only Drupal system paths blocked | — | YES (one page, read once; 7 seeds) | n/a | One page of 23 members with their website links; 7 are in London + 1 hour |
| UKAA / ASAP / BDMA | — | — | NO for now | n/a | No public member directory with websites found (UKAA ~310 members incl. suppliers; ASAP directory is for guests; BDMA none found) |

Why general directories score low even where allowed: they list trades (competitors) and consumer services;
managing agents, block managers and insurers that buy repairs are already covered by TPI / TPO / Companies House
bulk data. A directory "message this business" box reaches a consumer-enquiry inbox and is meant for customers,
so it is never used.

## 2. Contractor marketplaces and repair networks (registrations)

Fed into agent 7's `registrations` table by `leadbot/registrations/networks.py` (job `registrations_networks`,
find lane, every 12 hours; each target looked at again every 60 days, an unreachable one after 7). The existing
registrations lane does the rest (simple forms sent by the bot through the registration gate; portals,
documents and email requests prepared for Ray).

| Target | Join page | What joining needs | Bot or Ray |
|---|---|---|---|
| Plentific | plentific.com/providers/product/marketplace | Free provider account; vetting of qualifications | **Ray** (account) – answers prepared |
| Fixflo Contractor Marketplace | fixflo.com/features/contractor-marketplace (agent-facing page) | Fixflo vets contractors and sets rate cards; London in-hours handyperson roll-out | **Ray**: one email to Fixflo (the bot queues it) |
| Sedgwick Repair Solutions UK | sedgwick.com/en-gb/repair-solutions/managed-repair-network/ | Web form: contact, company, website, address, areas, work types, years, comments; no CAPTCHA or tick box visible in the page text | **Bot** (if the live page has no CAPTCHA / declaration) |
| HomeServe UK | homeserve.co.uk/about/become-a-tradesperson | Nationwide contractors from many trades | Bot if a simple form, else Ray |
| 24\|7 Home Rescue Network | 247homerescue.co.uk (join page) | Subcontract work for plumbers, electricians, drainage, tradespeople | Bot if a simple form |
| CORGI HomePlan Trade Network | corgihomeplan.co.uk/join-network/ | Eligibility check, then contact their team; mostly gas/boiler, also plumbing, drainage, electrics | Ray (likely needs Gas Safe for most work) |
| Co-op Homes (South) | coophomes.coop … /repairs-contractors/ | Approved contractors list, social-housing experience | Bot / Ray depending on the page |
| Mears, Wates, Ian Williams, Fortem, United Living, Osborne, Rydon, Mulalley, Equans | each home page → its supplier / supply-chain link | Mostly Constructionline (Fortem invites via Constructionline Bronze) or their own portal | Mostly **Ray** (portal); simple forms by the bot |
| Davies (claims supply chain) | davies-group.com/claims/uk-europe/supply-chain | No public join form found | Followed for a join link; else kept as info |
| AXA UK Surveying & Building Repair Network | applications closed 17 Oct 2025 (email the project team; then a PQQ) | — | Not added; re-check in 2027 |
| Allianz Building Contractors Network | broker page only | — | Not added |
| Crawford Contractor Connection, Rightio | — | — | **Never**: existing client / partner (importer NEVER_COLD_NAMES) |
| FM supply chains (Mitie, OCS, CBRE, Cushman & Wakefield, JLL) | Achilles / Avetta / Coupa style paid pre-qualification | Paid | Not added (free only) |
| Checkatrade, MyBuilder, Rated People, Bark, TrustATrader | consumer lead sites | Pay per lead / monthly fee (Checkatrade has a free review-only profile) | Not added (paid, consumer jobs) |

Safety in networks.py: a target's page must name the network before anything is stored (a lapsed or wrong domain
is never registered with); careers / jobs / login links are never followed; a network, marketplace or main
contractor gets a `firms` row with status `rejected` and reason "contractor network: registrations only (never a
sales lead)", so no cold lane contacts it; suppressed / never-cold names are skipped before anything is stored.

## 3. Inbound: firms contacting ConstFix (free)

What Ray does once (each needs his own sign-in or a verification code the bot must never handle):

1. **Google Business Profile**: create / claim "ConstFix Ltd", category "Building maintenance" / "Property
   maintenance", service area London + Home Counties, phone 020 3290 8568, website, hours; verify (video or
   postcard). Biggest single inbound source for "repairs near me" searches by managing agents' staff.
2. **Bing Places for Business**: sign in and *import from Google Business Profile* (one click after 1).
3. **Apple Business Connect**: sign in with an Apple ID, claim the place card, same details.
4. **CHAS and SafeContractor profiles** (already members, valid to 01/04/2027): log in once and make sure
   services, trades and service areas are filled in, because buyers search these directories for approved
   contractors. Ask SafeContractor to reissue the certificate with the right company number (12550743).
5. **Checkatrade free profile** (£0, reviews only; Fixflo agents can request Checkatrade quotes): optional.
6. Free listings on Yell / FreeIndex / Cylex / Hotfrog / Thomson Local: optional, mainly to keep name /
   address / phone identical everywhere (helps Google ranking). Each needs an account, so Ray's job if wanted.

What the bot can maintain without Ray (next build, small): a weekly **listing check** that fetches each public
listing page Ray gives it once and reports when the name, phone or postcode differs from
`config/company_profile.yaml` (office 71-75 Shelton Street, WC2H 9JQ; sales line 020 3290 8568; never info@ or
020 8144 8113). It never logs in or edits a listing.

## 4. Agents that use a repair portal (Fixflo, Dwellant) - Ray, 16 Dec 00:15

"Find all the leads that use Fixflo, those will be strong leads": an agent on Fixflo manages repairs actively and
hands the jobs to outside contractors. Built: `leadbot/portal_hosts.py` (confirmed portal hosts, tag helper) and
`leadbot/finder/portal_users.py` (job `portal_users`, find lane, daily).

- **Confirmed from real pages (nothing guessed):** Fixflo's own help page tells tenants to report through "your
  property manager's own Fixflo site", found by searching the agent's name + Fixflo; portal pages are titled
  "<Agency> tenant repair reporting – Fixflo" (agents' portals: `<agent>.fixflo.com`). Dwellant (Codwellers.com
  Ltd) gives each managing agent a branded resident portal on dwellant.com and sends works orders to the agents'
  contractors through it.
- **Certificate Transparency** (crt.sh JSON, Cert Spotter as fallback; once a day): a check through Cert Spotter on
  15 Dec showed Fixflo serves portals under a **wildcard certificate** (`*.fixflo.com`): CT lists Fixflo's own
  hosts (help, contractor-help, landlord-help, status, blog, letflo, info, sales, api-docs, wwwtest,
  arthur-staging) and few or no agents. Kept (cheap, filters Fixflo's own names), but expect little from it.
- **Search** (the finder's Brave key, free share, 2 queries a day, rotating `site:fixflo.com ...` queries): lists
  agents' portals with the agent's name in the result title. This and the checker's site links are the main sources.
- **Each portal**: one GET of the public landing page (no log-in, nothing submitted) for the agent's name and its own
  website (logo / website link); else Companies House name match + the free name -> domain guess. Added only with a
  postcode in London + about an hour (homepage first, else the registered office). Source `portal:fixflo`.
- **Checker**: any firm whose own site links to or embeds a Fixflo / Dwellant portal is tagged (`firm_portals`, how
  `site`). Tagged firms go first in the forms queue.
- **Never the portal**: it is the tenants' repair-reporting system. A form that posts to a portal host counts as a
  residents' repair form in the checker, the live form check refuses it ("fixflo" / "dwellant" in the form), and the
  send gate refuses any form_url on a portal host. Agents are contacted only through their own website's form, with
  every normal rule (corporate only, do-not-contact, area, rotation, no CAPTCHA forms).
- Read-only report: `leadbot finder.portal_users --report` (diagnostics allowlist); `--sources` adds live counts
  per source.

### 4b. More Fixflo users (Ray, 16 Dec 01:11) - `leadbot/finder/portal_sources.py`

| Source | What it gives | Requests | Terms (read 16 Dec) | Status |
|---|---|---|---|---|
| **Common Crawl URL index** (index.commoncrawl.org CDX, `url=*.fixflo.com&output=json&fl=url`, newest 6 crawls) | agents' portal subdomains seen by Common Crawl's crawler -> the same portal -> name -> own website flow | 1 at a time, at most 4 a run (job every 4 h), page cursor per crawl, each crawl read once, 14-day fetcher cache; 503 / 429 / 403 -> Common Crawl paused 6 h | Common Crawl's Terms of Use: commercial use of the data is not excluded (Common Crawl team, developer list); no abusive use; the CDX server is strictly rate-limited and may block an IP that sends too many requests | BUILT, on |
| **Agents' own repair pages in Common Crawl** (CDX `url=<agent domain>/*`, filter repair / maintenance / report URLs, newest crawl) | for agents we already know: the WARC record of their repair page; one byte-range read from data.commoncrawl.org confirms a link to `*.fixflo.com` | 1 CDX look-up + at most 2 record reads per firm, 6 firms a run, each firm once per 90 days | same as above | BUILT, on |
| **Our own fetch cache** (every page already fetched, any firm, any status) | firms whose pages link to / embed a Fixflo or Dwellant portal | **none** (incremental by file time) | n/a | BUILT, on |
| **Requeue** | tagged firms rejected ONLY for "no target segment fit" / "not a firm type that hires contractors" go back to the checker (score 0.85); the checker now counts a Fixflo portal as proof of a core firm. PECR, do-not-contact, area, competitor, group-owned rejects stay out | none | n/a | BUILT, on |
| **Job ads**: Reed.co.uk Jobs API, Adzuna API ("Fixflo", London) | employers using Fixflo who are hiring (recruitment agencies skipped) -> own website -> area -> lead + tag | 1 request per API a day | official APIs with free keys | BUILT, **off until Ray adds a key** (settings page: REED_API_KEY; ADZUNA_APP_ID + ADZUNA_APP_KEY). `/registrations` tells him where to get them |
| **Existing clients**: Fixflo job notifications in the sales@ inbox (ray_sync) | agency name (From name without "via Fixflo"), reply-to domain and portal -> suppression "existing client", portal marked `client` (never resolved into a lead) | none (read-only inbox; one back-fill over the last 2 years, then new mail) | n/a | BUILT, on. info@ is not connected to the bot, so only sales@ is read |
| Wayback Machine CDX (web.archive.org) | would also list subdomains | — | archive.org's Terms of Use grant access to the collections "for scholarship and research purposes only"; lead generation is commercial | **NOT USED** |

## Live checks the server still needs (commands for the coordinator)

- ARHM: `python -m leadbot.tools.dircheck https://www.arhm.org/member-search/` then
  `python -m leadbot.tools.dircheck --profile arhm https://www.arhm.org/Housing-21` → if profiles show a website
  link and robots.txt allows, `directories.enable(ctx, "arhm")` (or /directory on arhm).
- Networks: first run of job `registrations_networks` → `/registrations` shows each target's kind; check the
  Sedgwick row is `form` and the Plentific row is `portal`.

## Sources (read 15 Dec 2026)

- Yell robots.txt; Yell terms (quoted on UK Business Forums); FreeIndex terms (terms.htm); Cylex, Hotfrog,
  Brownbook robots.txt; Yelp terms (ConductAtlas record); Whito Cylex / Companies House check (Sept 2026).
- Plentific providers marketplace page; Fixflo help centre (Contractor Marketplace, in-hours reactive handyperson);
  Sedgwick UK managed repair network page and form; HomeServe UK become-a-tradesperson; 24|7 Home Rescue network
  page; CORGI HomePlan join-network; Co-op Homes repairs contractors page; AXA UK BRN press release (24 Sep 2025);
  Constructionline × Fortem page; Davies supply chain page.
- ARCO members page and robots.txt; ARHM home and member-search pages; HousingCare ARHM pages (55 members,
  100,000 homes).
