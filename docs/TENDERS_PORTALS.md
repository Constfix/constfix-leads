# Tenders and supplier portals: the second route to "approved contractor"

Agent 10, 15 Dec 2026. Researched with web search and page fetches on 15 Dec 2026. URLs marked ✅ were fetched that day.
The bot only **queues tasks** for Ray (Telegram queue, kind `portal` / `tender`). It never creates accounts, fills
applications or accepts terms (MEMORY: "Ask Ray before signing up to supplier portals, filling contractor
applications or accepting terms").

ConstFix facts used (docs/MEMORY.md): CHAS (CHAS-29025871) and SafeContractor (UP0952), both SSIP and valid to
01/04/2027; public liability £5m, employers' liability £10m, PI £100k; London + about an hour around it.

## First 5 things Ray should register for this week (in this order)

Times are estimates for a first registration; all five are free. Use the bot's copy-ready sheet for each (send
`/sheet <key>` in Telegram). Bank details, VAT number, UTR and passwords you type yourself.

| # | What | Why first | Time | Cost | `/sheet` key |
|---|---|---|---|---|---|
| 1 | **Find a Tender supplier registration (PPON)**: https://www.find-tender.service.gov.uk/ | Required since 1 Apr 2026 for public contracts of £30k+ inc VAT; every portal below may ask for the PPON | 20–30 min (GOV.UK One Login, then company details) | Free | `find_a_tender_cdp` |
| 2 | **London Tenders Portal (ProContract)**: https://procontract.due-north.com/register | One registration covers ~23 London boroughs; boroughs invite quotes under £100k from registered suppliers. Tick the CPV codes on the sheet for alerts | 20–30 min | Free | `london_tenders_portal` |
| 3 | **Southern Housing (MyTenders)**: https://southernhousing.mytenders.co.uk/ | London repairs & voids DPS you can join any time; CHAS meets their SSIP rule, our £5m PL and £10m EL meet theirs | 15–20 min to register; DPS questionnaire 1–2 h when invited | Free | `southern_housing_mytenders` |
| 4 | **L&Q supplier portal (In-Tend)**: https://in-tendhost.co.uk/lqsupplychainmanagement/aspx/Home | L&Q's disrepair and reactive repairs DPSs take new suppliers | 15–20 min | Free | `lq_supplier_portal` |
| 5 | **CCS Housing Maintenance & Repair DPS (RM6241)**: https://supplierregistration.cabinetoffice.gov.uk/dps/RM6241 | National marketplace for reactive/planned repairs and voids, open until Feb 2029; buyers shortlist from it without a full tender | 2–3 h (read the bid pack, then the online questionnaire) | Free | `ccs_rm6241` |

Next week: Delta eSourcing (Peabody, Newham), Procurement for Housing's repairs DPS, LHC's repairs DPS and the AXIS
subcontractor portal.

Before any of these: CHAS and SafeContractor are valid to 01/04/2027 and public liability to 04/07/2027. The bot
sends a Telegram reminder 60, 30 and 7 days before each expires.

## Top 20 worth Ray's time (best first)

| # | Portal / DPS | Cost | Who buys through it | Why it's worth it |
|---|---|---|---|---|
| 1 | **Find a Tender: supplier registration (PPON)** ✅ https://www.find-tender.service.gov.uk/ | Free | Every UK public buyer | Since 1 Apr 2026 public contracts of £30k+ inc VAT need it; NHG and others ask for the PPON. 15 minutes with GOV.UK One Login. |
| 2 | **London Tenders Portal (ProContract)** ✅ https://procontract.due-north.com/register | Free | ~23 London boroughs (Bexley, Brent, Bromley, City, Croydon, Ealing, Enfield, Greenwich, Hackney, H&F, Haringey, Harrow, Hounslow, Islington, Kingston, Lewisham, Merton, Redbridge, Richmond, Southwark, Sutton, Tower Hamlets, Waltham Forest) | Boroughs invite quotes under £100k from registered suppliers (Merton says so). Haringey is procuring repairs subcontracts for its in-house service in 2026. Pick repairs/maintenance categories for alerts. |
| 3 | **CCS Housing Maintenance & Repair DPS (RM6241)** ✅ https://supplierregistration.cabinetoffice.gov.uk/dps/RM6241 | Free | Councils, HAs, public bodies UK-wide | Open to new suppliers until 23 Feb 2029; reactive + planned repairs and voids; buyers shortlist from it without a full tender. |
| 4 | **Procurement for Housing: Responsive Repairs, Voids & Associated Works DPS** https://procurementforhousing.co.uk/become-a-supplier/ (In-Tend: https://in-tendhost.co.uk/procurementforhousing/aspx/) | Free | PfH's 900+ social landlord members | Lots: General Repairs & Joinery, Plumbing & Heating, Electrical, Specialist Works. A new DPS notice (OCID ocds-h6vhtk-07790c) had a corrigendum on 23 Sep 2026. |
| 5 | **LHC Repairs & Maintenance DPS** https://www.in-tendhost.co.uk/lhc/aspx/Home | Free | LHC clients in London & SE (councils, HAs, schools) | Set up 2025 for repair, disrepair and maintenance to building fabric, with London lots. |
| 6 | **Southern Housing (MyTenders)** ✅ https://southernhousing.mytenders.co.uk/ | Free | Southern Housing (big London stock) | London responsive repairs & voids run through a DPS contractors can join any time. Needs SSIP (CHAS counts ✓), PL £2m ✓, EL £10m ✓; PI £2m on some contracts (ConstFix has £100k, so check each). |
| 7 | **L&Q supplier portal (In-Tend)** ✅ https://in-tendhost.co.uk/lqsupplychainmanagement/aspx/Home | Free | L&Q (95,000 homes) | DPSs for disrepair and reactive repairs that new suppliers can join. |
| 8 | **Delta eSourcing** ✅ https://www.delta-esourcing.com/delta/signup.html?userType=supplier | Free | Peabody, Newham, Metropolitan Thames Valley, 500+ public bodies | Peabody's "become a supplier" page sends you here; Peabody checks via SafeContractor (✓) for work over £30k. |
| 9 | **AXIS / Local Supply Chain** https://app.localsupplychain.co.uk/signin/lsc | Free (premium optional) | AXIS (big London responsive repairs contractor) and other main contractors | Main contractors subcontract London trades/voids to local firms registered here; CHAS partners with LSC. |
| 10 | **Clarion e-sourcing (Atamis)** ✅ https://atamis-clarionhousing.my.site.com/s/Welcome | Free (Achilles preferred, not required) | Clarion | All Clarion tenders are notified through it. |
| 11 | **FirstPort approved contractors** https://www.firstport.co.uk/about-us/contractors-suppliers/ | Free (needs SafeContractor ✓) | FirstPort-managed blocks | National block manager keeping an approved local contractor list. (FirstPort is excluded from cold outreach as a chain; applying to its contractor list is a different, Ray-led route.) |
| 12 | **Wandle Supply Chain Partners (Trades) open framework** ✅ https://www.find-tender.service.gov.uk/Notice/071605-2025 | Free | Wandle HA (south London) | SME lots for responsive repairs, voids/disrepair, damp & mould. First window closed 17 Dec 2025; it can re-open yearly, so watch for the notice. |
| 13 | **Sutton Housing Partnership supply chain** https://www.find-tender.service.gov.uk/Notice/059919-2025 | Free | SHP (7,500 homes) | Building a responsive repairs/voids supply chain next to its in-house team. |
| 14 | **Haringey Repairs Service subcontracts** (via #2) | Free | LB Haringey | Cabinet approved procurement of repairs subcontracts (Mar 2026). |
| 15 | **L&Q Aftercare/Disrepair/Reactive Repairs DPS** (via #7) | Free | L&Q new-build estates | "Admitted suppliers" can re-apply any time. |
| 16 | **Newham supplier registration (Fusion) + Delta** (via #8) | Free | LB Newham | Newham runs its frameworks/DPS on Delta. |
| 17 | **Contracts Finder email alerts** https://www.contractsfinder.service.gov.uk/ | Free | Below-threshold public contracts | The bot already reads it every morning; an alert is a free safety net. |
| 18 | **Stotles alerts to sales@** | Free tier | Public buyers | Already read by the bot (read-only). |
| 19 | **Constructionline** https://www.constructionline.co.uk/ | Paid | Many councils, HAs, main contractors | Some pre-qualifications ask for Gold. Ray to decide; CHAS + SafeContractor already cover SSIP. |
| 20 | **Achilles** https://my.achilles.com/join-community?communitycode=ANT | Paid | Clarion and other big buyers | Only if Clarion work looks worth it. |

Priority-1 items (1–9) are what the bot queues first (6 per month, then the rest).

## Registration sheet (copy-ready answers for each portal)

Every portal task in Ray's queue ends with "Copy-ready answers: send /sheet <key>". The sheet is built by
`portals.registration_sheet(ctx, key)` from docs/MEMORY.md facts only, and also saved in kv `portal_sheet:<key>`
for the dashboard. It has:
- **Company:** name, number 12550743, registered office, the Liverpool office (only if a form asks), website,
  director, H&S contact.
- **Contact for portals:** Ray, sales@constfix.co.uk, 020 3290 8568.
- **What we do:** services, areas ("London and the towns within about an hour of it"; never M25 or Home Counties),
  team size, waste carrier number, 12-month warranty, the clients that may be named.
- **Accreditations:** CHAS (standard) CHAS-29025871 and SafeContractor UP0952, valid to 01/04/2027. The sheet warns
  "renewal due soon" 60 days before and "EXPIRED" after that date.
- **Insurance:** PL £5m (to 04/07/2027), EL £10m (Zurich), PI £100k.
- **CPV codes to tick:** 11 codes covering repairs and maintenance, refurbishment, plumbing, electrical, roofing,
  joinery, painting, plastering, floor/wall covering and masonry.
- **Descriptions:** a 50-word and a 150-word company description (facts only; they pass the same forbidden-phrase
  rules as outgoing messages).
- **"YOU FILL IN YOURSELF: bank details, VAT number, UTR, passwords and any sign-in codes."** These are never on the
  sheet.
- **Size:** under 4,000 characters, so it fits one Telegram message.

## Tender keywords for core ConstFix work

Void property works (void works, void refurbishment, void repairs, empty homes/property), housing disrepair (works,
claims, cases) and damp and mould ("damp & mould", "damp/mould", "mould remediation", "condensation and mould",
"damp proofing") all count as strong repairs work: they pass the work check even under generic CPV codes and rank
higher.

## What the tenders job now looks for

- **Sources:** Contracts Finder OCDS search and Find a Tender OCDS release packages (both free, `stages=tender`),
  plus Stotles alert emails in sales@ (read-only).
- **Work:**
  - CPV codes for repair/maintenance of building installations (507…), building completion trades (4545…,
    45421, 45442, 45410, 45430, 45441), plumbing/heating (4533…), electrical (4531…), roofing (45261),
    refurbishment of run-down buildings (45262690) and fire-prevention installation (45343);
  - or the generic 50000000/45000000 codes when the text says repairs/voids/minor works on homes or buildings;
  - never lifts, vehicles, IT, roads, cleaning, consultancy or design.
- **Where:** London and the counties around it (ITL/NUTS UKI, UKH2, UKH3, UKJ1, UKJ2, UKJ4; London and commuter
  postcodes). England-wide DPS/open frameworks also count, because London is in them.
- **Size:**
  - up to £1m: any;
  - over £1m: only if it's a DPS, dynamic market, open framework or approved list (join and get invited to
    quotes), or split into 2+ SME-friendly lots;
  - over £25m: only the join-any-time kinds.
- **Time:** at least 5 working days before it closes. Working days skip England & Wales bank holidays: the gov.uk
  feed (https://www.gov.uk/bank-holidays.json) is fetched at most monthly and cached, merged with a built-in
  2026–2027 list for when it can't be reached.
- **Fit with ConstFix (docs/MEMORY.md).** Each tender's whole text (description, lots, selection criteria) is
  checked against what ConstFix can show. A requirement only counts as a blocker when the same sentence says
  must/required/minimum; "desirable" or "preferred" makes it a check.
  - **Blockers:**
    - professional indemnity above £100k, public liability above £5m, employers' liability above £10m;
    - Constructionline (any level);
    - CHAS Elite / Premium Plus / Common Assessment Standard (we have standard CHAS);
    - Gas Safe, NICEIC/NAPIT, ISO 9001/14001/45001, PAS 2030/2035/TrustMark/MCS;
    - third-party fire door certification (BM TRADA, FIRAS, IFC, Q-Mark);
    - Achilles, Cyber Essentials;
    - an asbestos licence;
    - gas/boiler work in the title;
    - FD90/FD120.
  - **Checks:** a turnover figure asked for; accreditations mentioned but not required.
  - **Pluses:** insurance levels we meet; SSIP/CHAS/SafeContractor asked for.
  - The queue text starts with "✅ No blockers found (…)" or "⚠️ Blockers: …", and tenders with no blockers are
    queued first.
- **Ranking:**
  - buyer type (housing association / council 3, school or academy / NHS 2, university / other public 1);
  - join-any-time route +3;
  - responsive repairs / voids / disrepair / damp & mould / minor works +2;
  - SME-friendly +1, repair CPV +1, value £500k or less +1, local +1;
  - up to 10 a run are queued, best first;
  - the same tender on both sites is queued once.
- **Queue item (plain English):** "Buyer: London Borough of Hackney (council) · Closes Wed 20 Jan 2027 (26 working
  days left) · About £250k · SME-friendly · Work: responsive repairs, voids. Open the link, register on the
  buyer's portal if asked (usually free) and decide by Fri 15 Jan 2027. [Contracts Finder]"
- **Links (checked live 15 Dec):**
  - Contracts Finder: the notice page is `tender.documents[documentType=tenderNotice].url`, or the release id without its `-NNNNNN` suffix. The ocid's GUID is a different id, so the old link was wrong.
  - Find a Tender: `/Notice/<release id nnnnnn-yyyy>`, falling back to `/procurement/<ocid>`.

- **Monday digest:** `weekly_digest(ctx)` lists open tenders in Ray's queue, no-blocker ones first, how many close
  by Friday, and each one's working days left. It uses cached bank holidays only, with no network call.

## Notes

- PfH's new DPS page doesn't say whether applications are open right now; the task asks Ray to check on the PfH
  page.
- Nothing here costs money unless Ray chooses a paid accreditation (19, 20).

## Heads-ups: pipeline, early engagement and planned procurement notices

Besides open tenders, the daily job also reads both sites' `stages=planning` feeds: Procurement Act pipeline (UK1),
preliminary market engagement (UK2) and planned procurement (UK3) notices, and Contracts Finder 'future
opportunity' notices. Both APIs publish them with `tag: ["planning"]`, `tender.status: "planned"` (or "planning")
and `tender.communication.futureNoticeDate` = when the tender is expected (checked live 15 Dec 2026).

- Same rules as tenders (repairs work, London area, value bands, fit check). Value comes from the planning budget
  when the notice has none.
- Queue text starts `📅 Coming up (planned procurement | early market engagement): opens on <date>` (or 'opening
  date not given yet'), says when they ask for expressions of interest now, and tells Ray to register on the buyer's
  portal now so he's ready.
- Kept from 7 days before up to 12 months after today; a heads-up whose opening date passed more than 7 days ago is
  dropped (the tender notice itself takes over and is queued separately, so Ray hears both times).
- Open tenders rank first; at most 4 heads-ups a run. The Monday digest marks them 📅 with 'opens <date>' and counts
  them as 'coming up'.

## Server commands

- One-off tender sweep (read-only): `docker compose exec -T leadbot python -m leadbot.finder.tenders sweep --days 30 --top 15`
  (same as `python -m leadbot.finder.tender_sweep`).
  Add `--queue` to also put the results in Ray's Telegram queue (never twice).
- Expiry watch: `portals.expiry_watch(ctx)` runs every morning (job `doc_expiry`, 07:25; a daily check is needed to hit
  the exact 60/30/7-day marks). It sends a reminder 60, 30 and 7 days before, and once when
  a document has expired. If the bot was off, it sends only the most urgent missed reminder. After a renewal, store
  the new date with `portals.set_expiry(ctx, "chas" | "safecontractor" | "public_liability", date)`.
