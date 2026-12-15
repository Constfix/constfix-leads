# Ideas: better leads, more work won (agent 8, research round 1, 15 Dec 2026)

Scope: free, legal sources and signals that a firm needs a repairs contractor **now**, ways to rank leads by value,
and message / follow-up changes that genuinely raise replies. Builds on docs/LEAD_STRATEGY.md (sources already
in use: Companies House API + bulk file, TPI, TPO, OSM, Contracts Finder / Find a Tender, directories) and does not
repeat it. Rules kept: free only; robots.txt and terms respected; PECR (email only to corporate subscribers); no
personal data of private individuals; no CAPTCHA solving; no spam-filter tricks; facts from docs/MEMORY.md only;
£120 + VAT is the only price.

## Ranked list

| # | Idea | Impact | Effort | Risk | Source | How the bot uses it | What Ray never has to do |
|---|---|---|---|---|---|---|---|
| 1 | **Managing-agent size and "new block" signal from the bulk file we already load** | High | Low | Low | Companies House Free Company Data Product (already in `ch_bulk`, SIC 98000 rows keep the care-of name) | Count RMC/RTM companies registered *care of* each agent = blocks they run; count those incorporated in the last 120 days = agents taking on blocks now. Rank agents; add missing agents to the finder first. Prototype: `python -m leadbot.tools.agent_size` | Pick which agents matter. The bot ranks them. |
| 2 | **Management takeovers**: an RMC/RTM whose registered office moved from agent A to agent B | High | Low–Med | Low | Same bulk file, diff of two monthly snapshots (`care_of` before/after); optional Companies House Streaming API for same-day changes (free key, separate registration) | Agent B just won a block and usually needs local contractors in the first weeks; agent A lost one (ignore). Push B to the front of the form/email queue with a "new block" flag. | Spot takeovers. Ray's Manhattan Apartments e-mail (Adeline took over from IPM) is exactly this pattern. |
| 3 | **Reply-driven targeting loop + a real email follow-up step** | High | Med | Low | Our own data: `leadbot/reply_rates.py` (replies by channel and day), events, firms.segment/source | Weekly: reply rate per segment × source × message angle; shift volume toward what gets replies (bounded, e.g. ×0.5–×2). Email: one follow-up with a *different angle* 4–5 working days later, one last short nudge ~10 days later, then stop (forms already rotate every 14 days). | Decide what works. The numbers decide. |
| 4 | **New RTM/RMC and new property-management companies, daily** | Med–High | Low | Low | Companies House API `advanced-search/companies` with `incorporated_from`, `sic_codes` (free key we already have) | Daily: SIC 98000 incorporations in London postcodes → their care-of agent (as #1); SIC 68320/68310 new firms → website guess → checker. New firms have no contractor list yet. | Watch Companies House. |
| 5 | **Main contractors that just won repairs contracts → subcontractor registration** | Med–High | Med | Low | Contracts Finder / Find a Tender *award* notices (already polled for tenders; awards carry supplier name + Companies House number) | Responsive repairs / voids / planned maintenance awards in London → winning contractor → their supply-chain / subcontractor page → agent 7's registration filler. Peabody even advertised for DLO support "during peak high demand". | Find who won what. |
| 6 | **Weather-triggered note** (storm, heavy rain, snow/ice) to firms already in rotation | Med | Low | Low–Med | Met Office severe-weather RSS, London & South East region (free; terms of use apply: link to Met Office content, no splash pages) | When an amber/yellow wind/rain/ice warning covers London: same day, a short note to insurers / loss adjusters / block managers we already contacted ("roof and leak make-safe crews on call this weekend, £120 + VAT call-out"). Max once per firm per month; counts toward rotation. | Remember to email when a storm comes. |
| 7 | **Hiring signals**: agents advertising for property / block managers or maintenance coordinators in London | Med | Low–Med | Low | Reed Jobseeker API (free key; returns employer name + id) and Adzuna API (free app id/key) | Employer = growing or overloaded agent → priority boost + guess website → checker. Skip recruitment agencies (employer name or 'recruit'). Never contact job posters as people. | Read job boards. |
| 8 | **London Tenders Portal (ProContract) — one-time registration + alerts** | Med | Low (Ray: ~10 min once) | Low | London Tenders Portal used by ~19 boroughs; Merton says sub-£100k work is quoted from registered suppliers; Royal Greenwich onboards approved suppliers from it | Agent 7 pre-fills the registration; alerts land in sales@; the tenders job parses alert e-mails into the queue. | Search each borough's site. |
| 9 | **Lead value score** (one number per firm, used everywhere) | Med | Low | Low | Our data + #1/#2/#7 | score = segment reply rate (measured) × size (blocks care-of, staff/branches if known) × London distance × channel ease (no-CAPTCHA form > email > CAPTCHA) × fresh signal (takeover / new RTM / award / hiring: ×1.5–×3, decays over 60 days). Queue order = score. | Prioritise by hand. |
| 10 | **Planning London Datahub**: applications for roof / window / external repair works at residential blocks | Med | Med–High | Med | GLA Planning London Datahub (API; access request via the London Datastore) | Applicant or agent *company* on block works → lead + strong fact. Companies only; skip individuals. Needs access approval first. | — |
| 11 | **HM Land Registry UK companies that own property (ex-CCOD)** | Low–Med | Med | Med | Free with an account and the data licence; read the licence on marketing use before building | Corporate freeholders of London flats ("X Freehold Ltd") → their care-of agent (as #1). Overlaps #1; only worth it if the licence clearly allows this use. | — |
| 12 | **BSR register of high-rise residential buildings** | Low | — | — | Public search by postcode only (no bulk download) | Not a lead source at scale. Could confirm a known block is high-rise (fire-door / fire-stopping angle) one postcode at a time. | — |
| — | Building Safety Remediation monthly data | — | — | — | Aggregated statistics only, not building-level | **No** (no named buildings or owners). | — |

## Message and follow-up ideas (no tricks, facts only)

- **One fact, one offer, one question.** Keep the verified fact about *them* first, then one ConstFix line that fits
  their segment (block managers: leaks/fire doors/communal repairs; insurers/loss adjusters: escape-of-water make-safe
  and reinstatement with photo reports; fire risk assessors: FRA remedials with photo evidence), then one easy
  question ("Can we be added to your approved contractor list?"). The capability statement already has the wording.
- **Signal-specific openers** (only from public data, never anything that sounds like tracking a person):
  "If you're taking on new blocks this winter…" for #1/#2/#4; "Storm X is due this weekend…" for #6; "Following
  your repairs contract award…" for #5 (to the main contractor only).
- **Follow-ups**: industry data from 7.5M B2B emails (Belkins 2026) shows the first email has the best per-step reply
  rate but follow-ups bring 58.6% of all replies; a follow-up that adds a *different angle* beats a "just checking in".
  Plan: email day 0 → day 4–5 different angle → day 10–12 short last note → stop. Never more than 3 touches; any
  opt-out ends it. Forms keep the 14-day rotation.
- **Measure, don't guess**: tag each message with its angle (fact type, offer line, question) so #3 can learn which
  combination wins per segment.

## Top 5 build plans

### 1. Agent size + new blocks (bulk file) — prototype done
- Built: `leadbot/tools/agent_size.py` (read-only ranking; merges care-of spellings; skips accountants / company
  secretaries / virtual offices; shows whether the agent is already in `firms`) + `tests/test_agent_size.py`.
- Next (owner: finder, agent 3): `finder/priority.py` uses `blocks` and `new_blocks` per agent as a score factor;
  `finder/ch_bulk.py` adds agents that are not yet firms as name-only seeds for the website guesser (care-of rows are
  already "c/o agent" leads today, this only orders them).
- Tests: ranking order, variant merging, accountants skipped, area filter (done); priority factor bounded.
- Server: `docker compose exec -T leadbot python -m leadbot.tools.agent_size --area london --top 40`

### 2. Takeover detector (monthly snapshot diff)
- `finder/ch_bulk.py`: on upsert of a 98000 row, if `care_of` changed, keep `prev_care_of` + `care_changed_on`
  (new nullable columns via the db.py migration pattern).
- New `finder/signals.py`: `takeovers(db, days=60)` → [(agent, block company, from_agent, date)]; writes a
  `signal` event and multiplies the agent firm's score ×2 for 60 days; Telegram weekly digest line "3 agents took
  on new blocks: …".
- Later (optional): Companies House Streaming API (`stream.companieshouse.gov.uk`, companies stream) for same-day
  registered-office changes on 98000 companies — needs a separate stream key.
- Tests: two fake snapshots → one takeover; unchanged rows → none; agent firm boosted; boost decays.

### 3. Reply-driven loop + email follow-up step
- New `leadbot/learn.py` (weekly job): per segment/source/angle reply rates from `reply_rates` + events; writes
  bounded weights into tunables (`segments.<x>.weight`, `sources.<x>.weight`), never below a floor so nothing
  starves; Monday digest shows the changes.
- `outreach_mail/sender.py` / `writer.py` (owners: agents 1/5): `followup` kinds at +4–5 and +10–12 working days,
  different angle text, same gate (opt-outs, replies, Ray's 30-day rule, bounces), max 3 touches.
- Tests: weights move with fake replies and stay bounded; follow-ups never sent after a reply/opt-out/bounce.

### 4. Daily new incorporations
- New `finder/new_companies.py`: Companies House `advanced-search/companies?incorporated_from=…&sic_codes=98000,
  68320,68310&location=London` (+ commuter towns), paged within the free rate limit; 98000 → care-of agent (needs one
  profile call for the registered office), others → `store.add` → website guess → checker.
- Job: daily 06:45. Tests with recorded JSON fixtures.

### 5. Award notices → subcontractor registrations
- `finder/tenders.py` already reads OCDS releases; add `awards(…)` for `tag=award` releases with repairs CPVs
  (50700000, 45453000, 45261900, 45421000…) in London: supplier name + Companies House number + value.
- Big suppliers (not councils) → look for "supply chain / subcontractor / become a supplier" pages → agent 7's
  registration queue (kind 'subcontractor'), never a cold sales form to a council.
- Tests: fixture award notice → one supplier → one registration candidate; councils/HA buyers excluded.

## Sources
- Companies House Streaming API: https://developer-specs.company-information.service.gov.uk/streaming-api/guides/overview
- Companies House advanced company search (incorporated_from, sic_codes): https://developer-specs.company-information.service.gov.uk/companies-house-public-data-api/reference/search/advanced-company-search
- Contracts Finder award example (Peabody DLO peak-demand support): https://www.contractsfinder.service.gov.uk/Notice/755be53d-893a-403a-bce3-760d367b5904
- Contracts Finder award example (supplier + Companies House number): https://www.contractsfinder.service.gov.uk/Notice/00528793-ea1d-4d37-b6c4-48e2ff291f0b
- London Tenders Portal used by 18 other boroughs; sub-£100k quotes from registered suppliers (Merton): https://www.merton.gov.uk/business-and-consumers/procurement/current-contracts-tenders-procurement
- Royal Greenwich approved suppliers via the London Tenders Portal: https://www.royalgreenwich.gov.uk/a_to_z/service/25/approved_suppliers
- Met Office RSS feeds (London & South East warnings; terms of use): https://weather.metoffice.gov.uk/guides/rss
- Reed Jobseeker API (employer name/id in results): https://reed.co.uk/developers/Jobseeker
- Adzuna API: https://developer.adzuna.com/overview
- Planning London Datahub (API, access request): https://www.london.gov.uk/what-we-do/planning/digital-planning-0/planning-london-datahub
- HM Land Registry UK companies that own property (free under licence, account needed): https://www.gov.uk/government/publications/land-registry-data/public-data
- BSR high-rise register (search by postcode): https://gov.uk/guidance/find-a-high-rise-residential-building
- Building Safety Remediation data (aggregate only): https://www.gov.uk/government/collections/building-safety-remediation
- B2B follow-up benchmark (follow-ups = 58.6% of replies, 7.5M emails): https://belkins.io/blog/sales-follow-up-statistics
