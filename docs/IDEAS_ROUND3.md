# Lead ideas, round 3 (agent 13, 15 Dec 2026)

Ray, 23:48: "think of more ideas to do with the bot all automated" and "keep upgrading and enhancing this to grab a
lot of leads without me doing anything".

I read these first: docs/IDEAS_LEADS.md (round 1), docs/IDEAS_LEADS_2.md (round 2, branch agent8),
docs/IDEAS_AUTOMATION.md, docs/LEAD_STRATEGY.md and docs/DIRECTORY_CONFIGS.md (sources already judged), and the code
at 5f225cc. Nothing below repeats them. Where an idea is close to an earlier one, the entry says what is different.
Everything here is a proposal: no code was changed.

## 0. Where the leads get stuck

- **The pool is the limit, not the sender.** Ray's rule is one form to a firm every two weeks. At 500 forms a day,
  that needs a pool of about **7,000 firms with a plain (no-CAPTCHA) form** (500 × 14). Today there are **174**.
- **The checker is idle** (0 firms waiting), and only about **9%** of the firms it checks end up form-ready.
- **Rejects in the last 6 hours:**
  - not confirmed corporate: 429
  - no target segment fit: 353
  - no verifiable fact: 186
  - blocked: 160
- **The order of the checks matters.** `check_firm` runs segment → area → corporate → fact → form.
  - The 186 "no verifiable fact" firms had already passed the segment, area and PECR checks. They are good firms,
    dropped only because the AI found no sentence to quote.
  - The 429 corporate rejects had already passed the segment and area checks.
- **How the ideas are ranked:**
  1. form-ready firms added to the pool;
  2. lead quality;
  3. effort.

  There are three groups:
  - **rescue:** good firms we already found and then dropped;
  - **new supply:** sources that come with the website already known;
  - **autopilot and quality.**

**Hard limits, kept by every idea:**
- **CAPTCHA:** no CAPTCHA solving or bypass. A form with a CAPTCHA still goes only to Ray's assist queue.
- **Spam filters:** no evasion. If a site's spam filter says no, the bot stops. It never retries with changes.
- **Never typed into any site:** bank details, UTR, passwords or ID numbers.
- **Replies:** the bot never replies to leads. Ray's AI does that.
- **PECR:** corporate subscribers only. Individuals and sole traders are never stored or contacted.
- **Cost:** free sources only.
- **What a message may say:**
  - £120 + VAT is the only price;
  - facts come only from docs/MEMORY.md;
  - nothing impersonates anyone.
- **Sites:** robots.txt and site terms are respected.
- **Never used for outreach:** info@ and 020 8144 8113.

Effort: **S** = under a day for one agent; **M** = 1–3 days; **L** = more. All numbers marked "estimate" are guesses
to be checked against the live database before building.

**Built (agent 13, 15 Dec, branch agent13, not deployed):**
- **#1 fact fallback.** `checker/check.py` verifies a firm that passed fit, area and PECR but has no quotable fact,
  if it has a plain form or a sendable email. It sets `firms.fact_fallback=1`.
  - The writer uses the same wordings without the firm's sentence, labelled `<label>-nf`, and marks
    `messages.fact_fallback=1`.
  - The gate lets these firms past the fact-quote rule, and only these.
  - `reply_rates` compares reply rates with and without the firm's own fact.
  - The switch is `contact_rules.fact_fallback` in config/limits.yaml.
  - `recheck.refact_bad_facts` now clears a bad fact to the fallback instead of rejecting the firm.
- **#2 legal pages.** `checker/legal.py` and `site.fetch_legal` read at most 3 privacy / terms / complaints / legal /
  cookie pages, with the same politeness limits. Ray's rule stays the same, and the company found must also be tied
  to the firm. The switch is `fixflags.ON["legal_pages"]`.
- **Re-run of recent rejects.** `python -m leadbot.checker.rescue [--days 7] [--apply]`, dry run by default. It runs
  once at startup for each `RESCUE_VERSION` (kv `rescue_requeue_version`).
- **Tests:** `tests/test_fact_fallback.py`, `tests/test_legal_pages.py`, `tests/test_rescue.py`.

## 1. All 21 ideas at a glance

| Rank | Idea | Group | What it should add (estimate) | Effort | Risk |
|---|---|---|---|---|---|
| **1** | Fact fallback: a good firm with no quotable fact still gets a form | rescue | +35–55 form firms per 6 h while the backlog lasts, plus a one-off sweep of all past "no fact" rejects | S | Low |
| **2** | Legal-page PECR proof: read the privacy / terms / complaints pages before "not confirmed corporate" | rescue | ~140 of the 429 per 6 h pass PECR → +20–30 form firms per 6 h | S–M | Low |
| **3** | Certificate Transparency feed: every live site with "lettings", "block management"… in its domain, website included | new supply | backfill of a few thousand UK domains → a few hundred form firms; then 5–15 fresh domains a day | M | Low |
| **4** | Supply autopilot: a 24-hour forecast against the 7,000 pool, pulling levers in a fixed order | autopilot | every lever used before a day falls short; one line for Ray | M | Low |
| **5** | Segment from the register when the site is just thin | rescue | 10–25% of the 353 per 6 h back in → +5–15 form firms per 6 h | S | Low |
| **6** | Delivery scoreboard per form builder: act on the site's own answer (mail broken, spam-refused, silent) | quality | 50–100 of 500 daily sends moved from dead forms to live ones | M | Low |
| **7** | Re-watch: CAPTCHA and no-form firms looked at again after 60 days | rescue | 10–30 form firms a week; fewer CAPTCHA tasks for Ray | S | Low |
| **8** | ICO register of fee payers: corporate property firms, size tier, new registrations | new supply | 2,000–6,000 corporate firms in our area → 100–300 form firms | M | Low |
| 9 | Companies House officers stream: an agent made secretary of a block company = a block just taken on | new supply / timing | dozens of signals a week, each with a company number | M | Low |
| 10 | Repair-platform signal (Fixflo, Dwellant, Plentific links on the firm's site) | quality | better fit on 10–20% of core firms | S | Low |
| 11 | Job-district clustering from info@ work orders ("we're already working in SE15") | quality | higher reply rate on about a fifth of sends | M | Low–Med (privacy) |
| 12 | Calendar lines: month-by-month service lines per segment | quality | more replies (measured against a control) | S | Low |
| 13 | Accreditation match: firms whose own pages require CHAS / SafeContractor / £5m PL | quality | small volume, higher acceptance | S | Low |
| 14 | New-build completions (HMLR Price Paid) → the block's management company → its agent | timing | tens of new London blocks a month | M | Low |
| 15 | Environment Agency flood warnings → event-driven firms and block managers in the warned areas first | timing | a few dozen well-timed sends per event | S–M | Med (tone) |
| 16 | Dormant / dying company filter before website guessing | quality | no new leads; fewer wasted guesses and dead forms | S | None |
| 17 | Branch rotation for small multi-branch firms (a different inbox each round) | quality | same volume; more firms actually see it | M | Med |
| 18 | Directory new-member diff (TPO, TPI) → fresh firms first | new supply | 5–20 a week | S | None |
| 19 | Reply lookalikes: firms that look like the ones that said yes go first | quality | more good replies per 100 sends once there are ≥20 | M | Low |
| 20 | Failing contractors' clients (Companies House insolvency stream) | timing | a handful a month, high intent | M | Med (tone) |
| 21 | Review signal through Brave snippets only (no scraping) | quality | small | S | Med (ToS if done wrong) |

## 2. The ideas

Each entry says what the idea does, what it should give, its effort and risk, what Ray never has to do, and how to
build it. The top 8 have full build plans in section 3.

### 1. Fact fallback (rescue)

- **What it does.** Today, when the AI can't find one quotable sentence on the site, the firm is rejected "no
  verifiable fact". That happens even after it has passed the segment, area and PECR checks.
  - New behaviour: the checker checks the form anyway. If the firm has a plain form (or a sendable corporate email),
    it is verified with no fact.
  - It then gets a "no-fact" wording that opens with the client names already allowed (Urang, Crabtree, IPM,
    Rendall & Rittner) and the segment line.
  - Rotation sends already work without a fact (check.py lines 160–163). When `fact_text` is empty, the writer
    simply leaves the "I saw that…" sentence out.
- **Expected.** 186 firms were dropped for this alone in 6 hours (estimate: 20–30% of them have a plain form). That
  gives 35–55 new form firms per 6 hours while the backlog lasts, plus a one-off sweep of every past reject with
  this reason.
- **Effort.** S.
- **Risk.**
  - PECR: unchanged.
  - Reputation: the message is a little more generic. Its replies are counted apart (`*-nofact` variants), and the
    brain can switch it off with a weight of 0.
- **Ray never has to:** do anything.
- **Sketch.** One switch in check.py, variant labels in writer.py, a sweep in recheck.py (section 3).

### 2. Legal-page PECR proof (rescue)

- **What it does.** Before rejecting "not confirmed corporate (PECR)", fetch up to 2 more pages from the firm's own
  site and run the existing proof on them. These are pages whose links say privacy, terms, cookies, complaints,
  legal, client money protection or redress.
  - The existing proof is one of: the company number; a "… Ltd" legal line that matches the name; a registered
    postcode that is not a virtual office.
  - Letting and managing agents have to publish a complaints procedure and their redress and CMP membership. A
    privacy notice has to name the data controller. So the legal company is very often on one of these pages, while
    the crawl today reads only the home, contact and about pages (`MAX_PAGES = 7`).
- **Ray's rule stays exactly as it is:** the proof is still on the firm's own site, and there must still be exactly
  one active company at Companies House.
- **Expected** (estimate):
  - If a third of the 429 have the legal name on such a page, about 140 per 6 hours pass PECR.
  - At the form rate of in-target firms (estimate 15–20%), that is +20–30 form firms per 6 hours.
- **Effort.** S–M.
- **Risk.** Low: at most 2 extra polite fetches, and robots.txt is respected.
- **Ray never has to:** do anything.
- **Sketch.** `site.crawl_legal()`, a retry inside `_corporate`, and a sweep of past rejects (section 3).

### 3. Certificate Transparency feed (new supply, website included)

- **What it does.** Every HTTPS certificate is published in public Certificate Transparency logs, and free
  certificates renew about every 90 days. So a search of the logs for domain names containing "lettings",
  "blockmanagement", "propertymanagement", "estatemanagement", "managingagents", "residentialmanagement" and
  similar lists nearly every live site with those words.
  - The website is already known: no guessing and no Brave quota.
  - A certificate for a domain never seen before is a brand-new firm. Its new contact form usually has no CAPTCHA yet
    (sites add one after the spam starts).
  - Source: crt.sh, a free public search over the logs (JSON output).
- **Expected** (estimate):
  - A one-off backfill of a few thousand UK domains. Many are outside our area, and the checker drops those.
  - At today's 9%, that is a few hundred form firms.
  - After that, about 5–15 fresh London-area domains a day.
- **Effort.** M.
- **Risk.**
  - Low: the logs are public, and only domains are kept (no personal data).
  - crt.sh is a free community service, so the bot runs one query at a time, a few minutes apart, cached, and backs
    off on errors.
- **Ray never has to:** do anything.
- **Sketch.** A new `finder/ctlog.py` and a 6-hourly job (section 3).

### 4. Supply autopilot (autopilot)

- **What it does.** Every hour the bot forecasts whether tomorrow is covered.
  - The demand: sends needed in the next 24 hours.
  - The supply: form-ready firms now, plus rotation sends due in 24 hours, plus new form firms expected from what is
    already in the pipe.
  - It also tracks the gap between the pool and 7,000.
  - When it is short, it pulls levers in a fixed order, one step an hour, each inside config/limits.yaml:
    1. run the rescue sweeps (#1, #2, #5, #7) now;
    2. take more bulk-file rows and website guesses per run;
    3. increase the CT and ICO batch sizes;
    4. raise the finders and event-driven weights up to a ceiling;
    5. move to the next ring of towns, all within about an hour of London.
  - When there is a surplus for 2 days, it steps back down.
  - It never touches the 550 cap, the 45-second spacing, the 14-day rotation, the CAPTCHA rules or any quality gate.
  - It builds on `pipeline.supply_hours()` and `topup_need()`, which today only size discovery.
- **Expected.** No firms of its own. What it does give:
  - every lever is used before a day falls short;
  - one line in the 18:00 report and a "Supply" card in the Mini App, for example "pool 1,240 / 7,000; tomorrow
    covered 64%; levers 1–3 on";
  - an alert only if cover is below 50% two days running with every lever at its maximum.
- **Effort.** M.
- **Risk.** Low (it changes tunables only, the same way the brain does).
- **Ray never has to:** decide when to push harder, or read supply numbers.

### 5. Segment from the register (rescue)

- **What it does.** Today a firm is rejected "no target segment fit" when its own pages don't show a target type.
  Small sites are often just thin. Some firms are in a segment by an official record:
  - an agent with at least 1 residents' or RTM company registered "care of" it (finder/agents.py);
  - a TPI member (all block managers);
  - a TPO profile that lists residential management;
  - an FIA member (finders).

  For these, the segment comes from the record when the site says nothing. Every other reject stays: competitor,
  chain, large landlord, sales-only.
- **Expected** (estimate): 10–25% of the 353 per 6 hours have such a record, which gives 35–90 firms back and +5–15
  form firms per 6 hours.
- **Effort.** S.
- **Risk.** Low. This check is about fit, not the law, and the record is strong evidence of fit.
- **Ray never has to:** do anything.

### 6. Delivery scoreboard per form builder (quality)

- **What it does.** This answers Ray's worry ("45 forms and not one automated message").
  - `forms/proof.py` already reads the site's own answer to every send: confirmed, refused or silent, including CF7
    `spam` and `mail_failed`. Nothing acts on it yet.
  - The scoreboard: per form builder per week (CF7, WPForms, Gravity, Elementor, FluentForm, Ninja, HubSpot, Wix,
    Squarespace, custom), count:
    - sent;
    - confirmed by the site;
    - refused by the site;
    - silent;
    - auto-reply received (`reply_rates.is_site_notice`);
    - real reply.
  - The actions:
    - (a) **`mail_failed`** (the site's own email is broken, so they never get it): move the firm to email if it
      publishes a corporate address that passes `send_gate`, otherwise park it.
    - (b) **The site's spam filter refused it:** that wording is never sent to that firm again. After two
      refusals the firm is parked. There is never a retry with tweaks.
    - (c) **Rotation:** resends go first to forms that confirmed delivery. A silent form gets one more try, then it is
      parked.
    - (d) **Builders:** after at least 30 sends, a small priority bonus for builders that confirm well and a small
      minus for the worst.
- **Expected** (estimate): if 10–20% of sends go to forms that can't deliver, 50–100 of every 500 daily sends move to
  forms that do. Ray gets a weekly line such as "CF7 93% confirmed, Wix 41%".
- **Effort.** M.
- **Risk.** Low. It reduces sends to refusing sites.
- **Ray never has to:** wonder whether forms arrive, or check proofs by hand.

### 7. Re-watch CAPTCHA and no-form firms (rescue)

- **What it does.** Sites change: a new theme, a new form plugin, the CAPTCHA switched off.
  - Each day a capped batch (300) of firms gets a cheap static look at the stored form URL and /contact, like
    `finder/precheck.py`. These are firms set aside 60 or more days ago for a CAPTCHA, "no usable form" or the assist
    channel.
  - If the CAPTCHA is gone or a plain form has appeared, the firm goes back to the checker with a bonus.
  - If a form waiting in Ray's CAPTCHA queue no longer has a CAPTCHA, the bot takes it.
  - Sites that said no (403, blocked) are never retried. That rule is unchanged.
- **Expected** (estimate): 3–6% of that pool changes every two months. That is 10–30 form firms a week, and fewer
  CAPTCHA tasks for Ray.
- **Effort.** S.
- **Risk.** Low.
- **Ray never has to:** solve CAPTCHAs that have gone.

### 8. ICO register of fee payers (new supply)

- **What it does.** The ICO publishes its register of data protection fee payers as a free dataset.
  - It is updated daily and lists over a million organisations.
  - It can be re-used under the Open Government Licence, except the personal data in it.
  - Every letting and managing agent handles tenants' data, so it should be on the register.
  - The bot keeps only corporate entries (Ltd, LLP, PLC, CIC) with postcodes in our areas and property words in the
    name or trading names. Individuals and sole traders are never kept.
  - Uses:
    - (a) firms not yet in the database go to the free website finder;
    - (b) the fee tier is a size hint for priority;
    - (c) registrations in the last 30 days are new businesses, so they go first;
    - (d) the register ties trading names to a legal name at an address. This could be extra PECR evidence, but only
      if the coordinator approves widening Ray's rule. It sits behind a switch that is off by default.
- **Expected** (estimate): 2,000–6,000 corporate property firms in our area. A share of them are new to us. After
  website finding and checking, 100–300 form firms one-off, then a trickle.
- **Effort.** M.
- **Risk.**
  - PECR: low (corporate entries only).
  - Licence: OGL.
  - Personal data: never read into the database.
- **Ray never has to:** do anything. No key is needed.

### 9. Companies House officers stream: agents taking on blocks (new supply and timing)

- **What it does.** Companies House streams officer appointments live (free streaming key from the same developer
  account as the REST key).
  - When a company, not a person, is appointed secretary of a residents' or RTM company we know (SIC 98000 in our
    areas, from the bulk file), that company is almost always the managing agent. It has just taken on a block.
  - The stream also carries the agent's own company number, which is Companies House proof of corporate status.
  - The agent gets a priority bump and a "taking on new blocks" angle. Unknown agents become new firms.
- **Different from round 1:** round 1 compares "care of" addresses in the monthly bulk file. This is live, catches
  agents that are secretary without a c/o address, and comes with the company number.
- **Expected** (estimate): dozens of appointments a week in London. Most are agents we already know (better timing),
  and some are new.
- **Effort.** M.
- **Risk.** Low. Appointments of people are ignored and never stored.
- **Ray never has to:** do anything. The streaming key is created once by whoever holds the Companies House developer
  login.
- **Sketch.**
  - New `finder/ch_stream.py`: a job every 10 minutes connects from the last saved timepoint, reads until it has
    caught up, then disconnects.
  - It filters to `corporate-secretary` / `corporate-director` appointments on company numbers in the RMC set.
  - It upserts the agent (source `ch_officers`) and updates `agents.py` block counts.
  - Tests: fixture stream lines; only corporate officers kept; timepoint resumes; a broken connection is retried
    with backoff.

### 10. Repair-platform signal (quality)

- **What it does.** While the checker reads a firm's site, it notes links to repair-reporting platforms: a
  `*.fixflo.com` portal, Dwellant, Plentific, Arthur Online.
  - A firm with a public "report a repair" portal manages property and sends repair jobs out to contractors. That is
    the best possible fit, so it goes first.
  - MEMORY already records jobs via Fixflo (Reactik), and IDEAS_AUTOMATION notes Dwellant work orders arriving at
    info@. If the coordinator adds the line to MEMORY §2, the message can say "we already take jobs through
    Fixflo/Dwellant". Until then the signal is used for priority only.
  - Optional discovery: 2 Brave searches a week for public Fixflo portal pages, each of which names an agent.
- **Expected** (estimate): better fit on 10–20% of core firms.
- **Effort.** S.
- **Risk.** Low: public links only, never a login.
- **Ray never has to:** do anything.
- **Sketch.**
  - A regex in `checker/site.py` over the links already collected, stored in `form_notes.platforms`.
  - +0.2 in `finder/priority.py`.
  - Tests on fixture pages.

### 11. Job-district clustering (quality)

- **What it does.** From new work orders that reach info@ through known job platforms and known client senders, the
  bot keeps only the postcode district (e.g. SE15) and the date. It drops everything else at once.
  - Firms whose office, or whose care-of blocks, are in a district where ConstFix worked in the last 30 days move up
    the queue.
  - The message may say "we're already working in SE15 this month". That is true and live, but it needs the
    coordinator to allow it as a dynamic fact in `facts.py`.
  - The message never names the client, the address or the job.
- **Expected** (estimate): a higher reply rate on about a fifth of sends, and jobs closer together for the team.
- **Effort.** M.
- **Risk.**
  - Privacy: residents' addresses are never stored, only the district.
  - The bot reads info@ read-only and never sends from it.
- **Ray never has to:** do anything if the info@ app password from the client guard (IDEAS_AUTOMATION #6) exists.
  Otherwise it is a one-time setting.
- **Sketch.**
  - `ray_sync`-style read-only IMAP pass with a postcode regex over platform mail only.
  - kv `job_districts:<district>` = last date.
  - A priority bump and an optional writer line.
  - Tests: no full address or name is stored; the district expires after 30 days; client senders are never targeted.

### 12. Calendar lines (quality)

- **What it does.** A small month-by-month library of lines per segment, every line from MEMORY §2 services:
  - Dec–Feb: burst pipes, leaks and escape-of-water make-safe at any hour, at the same £120 + VAT call-out.
  - Mar–Apr: roofs and gutters after the winter.
  - Sep–Nov: gutters, drainage and roofs before the winter.
  - Jan, Apr, Jul and Oct, for block managers and fire risk assessors: "after your quarterly fire door checks", fire
    door repairs FD30/FD30S/FD60/FD60S.
  - A third of sends stay non-seasonal as a control, and the brain judges the lines by replies.
- **Different from round 1:** round 1's note fired on a Met Office warning. This is a fixed calendar, and round 2
  changed style, not content.
- **Effort.** S.
- **Risk.** Low. It never claims certification, Awaab's Law compliance or arrival times, and `facts.check_text`
  blocks those anyway.
- **Ray never has to:** remember the seasons.
- **Sketch.**
  - `config/tunable.yaml` `calendar_lines: {month: {segment: [lines]}}`.
  - `writer.form_first` appends one line when space allows.
  - Tests: each line passes `facts.check_text`; the control share is kept; the word limit holds.

### 13. Accreditation match (quality)

- **What it does.** Some firms' own pages say their contractors must hold CHAS or SafeContractor, be "accredited",
  or carry £5m public liability. ConstFix has all of these: CHAS-29025871 and SafeContractor UP0952 to 01/04/2027,
  £5m public liability and £10m employers' liability.
  - A regex over the pages the checker already reads gives a priority bump.
  - The credentials sentence moves to the front of the message.
- **Expected.** Small volume, higher acceptance.
- **Effort.** S.
- **Risk.** None new (the facts are already in MEMORY).
- **Sketch.** A regex in `rules.py`, `form_notes.accreditation_match`, and an option in the writer to order the
  credentials first. Tests on fixture texts.

### 14. New-build completions (HMLR Price Paid) (timing)

- **What it does.** HM Land Registry's monthly Price Paid file (free, Open Government Licence) marks new-build sales,
  with postcode, building name and flat.
  - A run of new-build flat sales in one building means a newly finished block. Within months it gets a management
    company and a managing agent.
  - The bot matches the building to a residents' management company in the bulk file (the name contains the building
    words, or the company is registered at that postcode), then to its care-of agent.
  - That agent gets priority and the line "if you're taking on newly built blocks".
  - Buyers are individuals: never contacted, never stored.
- **Expected** (estimate): tens of new London blocks a month. They mostly lead to bigger agents, so volume is small
  but intent is high.
- **Effort.** M.
- **Risk.** Low (OGL attribution).
- **Sketch.**
  - `finder/newbuild.py`: a monthly job groups by (postcode, building) where type = flat, new = Y, and there are 6
    or more sales in 6 months.
  - It matches against the ch_bulk RMC rows.
  - Tests: grouping; personal fields never persisted; matching rules.

### 15. Environment Agency flood warnings (timing)

- **What it does.** The Environment Agency's flood-monitoring API is free, needs no key, is under the Open Government
  Licence, and lists live flood alerts and warnings with their areas.
  - When a Flood Warning or Severe Flood Warning covers one of our boroughs or towns, for 72 hours:
    - event-driven firms (loss adjusters, claims firms, restoration) and block managers in those areas go to the
      front of the form queue, with the escape-of-water and flood make-safe and reinstatement line;
    - discovery runs the event-driven keywords for those towns.
- **Different from round 1:** round 1 sent a note to firms already in rotation on a Met Office warning. This targets
  by flood area and changes queue order and discovery.
- **Expected.** Rare in central London. Most warnings are on the Thames, Lee, Colne and Medway towns in our ring. A
  few dozen well-timed sends per event.
- **Effort.** S–M.
- **Risk.**
  - Reputation: the message never mentions damage or people affected. The wording is "if you need make-safe or
    reinstatement this week".
  - Attribution: "This uses Environment Agency flood and river level data from the real-time data API (Beta)".
- **Sketch.**
  - `finder/flood.py` polls `/flood-monitoring/id/floods?min-severity=2` every 30 minutes.
  - It matches the warning's county/area to the tunable areas.
  - It writes kv `flood_boost:<area>` with an expiry, read by the form queue order.
  - Tests: severity filter, expiry, no boost outside our areas.

### 16. Dormant and dying company filter (quality)

- **What it does.** Before website guessing, skip companies that are clearly not buying repairs:
  - the bulk file marks them dormant (account category DORMANT);
  - their status is "proposal to strike off";
  - their accounts are more than 3 months overdue.
- **Expected.** No new leads. It saves guesses and checker time, and fewer forms go to dead firms.
- **Effort.** S.
- **Risk.** None.
- **Sketch.** Extra columns read in `ch_bulk` and one condition in `ch_bulk.keep`. Test fixture rows.

### 17. Branch rotation for small multi-branch firms (quality)

- **What it does.** A firm with 2–4 branches, each with its own form, gets one form every 14 days, as now. Each round
  goes to the next branch's form: head office first, then branches in our area.
  - Never two branches inside 14 days.
  - An opt-out from any branch covers the whole firm.
  - At most 4 branches.
  - Chains stay deprioritised, as in round 2.
- **Expected.** The same volume, but each round reaches a different inbox and person (Ray: "sometimes they don't
  see"), so more replies from small multi-branch firms.
- **Effort.** M.
- **Risk.** Medium if overdone. The caps above keep it to one message per firm per 14 days.
- **Sketch.**
  - `form_notes.branches[]` from the crawl (each branch's contact page).
  - `hygiene.rotation_candidates` picks the next branch.
  - Tests: spacing per firm; an opt-out covers all branches.

### 18. Directory new-member diff (new supply)

- **What it does.** The bot already reads the TPO and TPI directories. It keeps last week's member set and flags
  members that appear for the first time: a new firm, or one that has just joined a redress scheme (required for
  letting and managing agents). Those firms go first in the checker.
- **Expected** (estimate): 5–20 a week of fresh firms with fresh supplier needs.
- **Effort.** S.
- **Risk.** None new (same directories, same terms).
- **Sketch.** kv `dir_members:<name>` set; a FRESH bonus in `finder/priority.py`; a test for the diff.

### 19. Reply lookalikes (quality)

- **What it does.** When Ray's AI marks a reply as interested or approved, the bot builds a profile of that firm. The
  bot only reads the label, never replies.
  - The profile: segment, firm type, size (blocks, ICO tier), borough, source, form builder, repair-platform link.
  - Unchecked firms that look the same move up.
  - It is a nearest-neighbour score, rebuilt weekly.
- **Different from IDEAS_AUTOMATION #5:** that judges sources, variants and segments. This scores single firms by
  likeness.
- **Expected.** It needs at least 20 good replies to mean anything. After that, more good replies per 100 sends.
- **Effort.** M.
- **Risk.** Low.
- **Sketch.**
  - `leadbot/lookalike.py`: feature vector, cosine score, capped at +0.3 in `found_priority`.
  - Tests: the score is bounded; with fewer than 20 positives the score is 0.

### 20. Failing contractors' clients (timing)

- **What it does.** The same free streaming key carries insolvency cases. When a repairs or maintenance contractor
  in our area (SIC 43xxx/81xxx) goes into liquidation or administration:
  - the bot reads its public "clients" or "case studies" page once, if the site is still up and robots allows it;
  - managing agents named there get a priority bump for 60 days.
  - Messages never mention the other contractor.
- **Expected.** A handful a month. Each one is an agent that has just lost a contractor.
- **Effort.** M (shares the stream code with #9).
- **Risk.** Medium for tone, kept low by never mentioning it.

### 21. Review signal through Brave only (quality)

- **What it does.** For top-priority core firms only, the bot runs one Brave search per firm, at most 5 a day from
  the existing share.
  - If the snippets mention slow repairs or maintenance complaints, the firm gets a small bump.
  - The bot never scrapes Google, Trustpilot or AllAgents pages (their terms forbid it), and a message never mentions
    reviews.
- **Expected.** Small. While supply is short, the Brave share is better spent on website finding, so this comes last.
- **Effort.** S.
- **Risk.** ToS stays low only with these limits. Reputation risk would be high if a message ever mentioned reviews,
  which none does.

## 3. Top 8: build plans

Every one of these:
- sits behind a tunable switch (`config/tunable.yaml`, version bump);
- logs an event per action;
- adds one line to the weekly report (`job_weekly_report`) and to the Mini App (`webapp/cards.py`);
- never changes `config/limits.yaml`.

After each, run the existing safety suites: `test_golive_safety`, `test_no_replies_to_leads`, `test_livewatch`,
`test_rotation`.

### Plan 1: fact fallback

**Modules**
- `leadbot/checker/check.py`:
  - When `_fact()` returns None and `checker.fact_fallback` is true, don't raise; go on to the form and channel block.
  - After the channel is decided:
    - if the channel is `form` or `email`, verify with `fact_text = NULL`, `form_notes.fact_mode = "none"` and an
      event `fact_fallback`;
    - otherwise (`assist`, `none`), raise `Reject("no verifiable fact")` as today, so Ray's CAPTCHA queue doesn't
      fill with fact-less firms.
- `leadbot/outreach_mail/writer.py`:
  - `form_first()` / `email_first()`: when `fact_text` is empty, label the variant `<label>-nofact`. The sentence is
    already dropped by `fact_sentence("")`.
  - `variant_groups()` and `best_variants()` report the nofact group separately, so the brain can weigh it (weight 0
    = off).
- `leadbot/checker/recheck.py`, new step `fact_fallback_sweep(ctx, limit=200)`:
  - Selects firms rejected `no verifiable fact` that are not dnc, excluded, dup or approved, with no kv
    `fact_fallback:<id>`.
  - Sets them back to `found` with a score of +0.2, writes the kv, and logs an event.
  - Runs from `job_recheck` (hourly) and `python -m leadbot.checker.recheck --apply`.
- `config/tunable.yaml`: `checker: {fact_fallback: true, fact_fallback_sweep_per_hour: 200}`.

**Tests** (`tests/test_fact_fallback.py`)
- No fact + plain form → verified, channel `form`, `fact_text` None, event logged.
- No fact + CAPTCHA form only → still rejected `no verifiable fact`.
- No fact + no form + no email → rejected, unchanged.
- Switch off → behaviour as today.
- Writer, no fact → no "I saw that"; passes `facts.check_form_message`; ≤ `FORM_MAX_WORDS`; label ends `-nofact`;
  the signature is exact.
- Sweep:
  - picks only that reason;
  - idempotent (kv);
  - skips dnc, excluded, dup and approved;
  - respects the hourly cap.
- Live-day fixture (as `test_e2e_liveday`): the livewatch MUST-BE-0 checks still pass.

**Rollout.** Deploy with the sweep at 50 an hour for a day, compare nofact proof and reply rates in the weekly line,
then go to 200.

### Plan 2: legal-page PECR proof

**Modules**
- `leadbot/checker/site.py`:
  - `LEGAL_LINK = re.compile(r"privacy|terms|cookie|complaint|legal|imprint|client[- ]money|cmp|redress", re.I)`
    over the links already collected per page.
  - `crawl_legal(fetcher, site, most=2) -> list[Page]`:
    - same host only;
    - through the PoliteFetcher (robots.txt, per-host delay, cache);
    - HTML at most 1.5 MB;
    - a PDF only if a PDF text library is already installed and the file is under 2 MB;
    - pages are added with kind `legal`.
- `leadbot/checker/check.py` `_corporate()`:
  - Only when the result is "not confirmed" (never on Companies House errors, which keep their `retry later`
    reject): call `crawl_legal`, then re-run the existing number, legal-name and postcode proofs (`corpname.py`) over
    the new pages.
  - The evidence gains `{"page": url, "kind": "legal"}`.
- Reuse the existing ignores:
  - "website by / designed by / powered by" lines;
  - third-party addresses: redress schemes, Propertymark, ICO, CMP providers (`rules.py` line 202 list);
  - virtual-office postcodes (`virtual_offices.py`).
- `leadbot/checker/recheck.py` `legal_rescue_sweep(ctx, limit=150)`:
  - past rejects starting `not confirmed corporate (PECR)` without `retry later` → `found` once (kv
    `legal_rescue:<id>`).

**Tests** (`tests/test_legal_pages.py`, HTML fixtures and a fake Companies House)
- Privacy page "Acme Lettings is a trading name of Acme Property Management Limited, company no. 01234567" + active
  company → corporate OK, evidence kind `legal`.
- Terms page "Website by Pixel Studio Ltd" → ignored.
- Complaints page naming the redress scheme or CMP provider → ignored.
- Registered office at a virtual-office postcode only → not enough.
- Dissolved company → still rejected.
- robots.txt disallows /privacy → not fetched; never more than 2 extra fetches.
- The sweep is idempotent and leaves `retry later` rejects alone.

**Rollout.** Sweep at 150 an hour. The weekly line shows "PECR proved on a legal page: N".

### Plan 3: Certificate Transparency feed

**Modules**
- New `leadbot/finder/ctlog.py`:
  - `fetch(ctx, keyword) -> list[dict]`:
    - crt.sh `?q=%25<kw>%25&output=json&exclude=expired&deduplicate=Y` through `leadbot/http.py`;
    - 90 s timeout; one request in flight; at least 120 s between requests;
    - cached in kv; HTTP 429/5xx → back off 1 h and record the error.
  - `domains(rows) -> dict[domain, first_seen]`:
    - split `name_value` on newlines and drop `*.`, addresses with `@`, and `www.`/`mail.` prefixes;
    - reduce to the registrable domain with a small suffix list (`co.uk`, `org.uk`, `uk`, `london`, `com`);
    - keep the earliest `not_before`.
  - `keep(ctx, domain)`:
    - the keyword is in the label;
    - the blocklist (`holiday|villa|spain|dubai|cars|recruit|cleaning|removals`, tunable) doesn't match;
    - the domain is not already in `firms` and not in `suppression`;
    - `.com` only with a strong keyword.
  - `run(ctx)`: one keyword per run, round-robin. It adds firms through `finder/store.py` with:
    - `source='ctlog'`, `website='https://<domain>'`;
    - a placeholder name from the domain (the checker replaces it from the site or Companies House);
    - the segment from a keyword map (lettings/management → core);
    - a FRESH bonus when the domain was first seen within 30 days.
  - It records `source_runs` so `finder/health.py` and the brain treat `ctlog` like any other source.
- `leadbot/main.py`: `Job("ctlog", job_ctlog, every=timedelta(hours=6), lane="find")`.
- `config/tunable.yaml`:
  - `finder.ctlog: {on: true, keywords: [lettings, letting, blockmanagement, propertymanagement, estatemanagement, managingagent, managingagents, residentialmanagement, leasehold, propertyservices], blocklist: [...]}`;
  - `sources.ctlog.weight: 0.6`.

**Tests** (`tests/test_ctlog.py`, a fixture crt.sh JSON)
- Multi-line `name_value`, wildcards, uppercase and e-mail rows are handled.
- Registrable domain: `a.b.acme-lettings.co.uk` → `acme-lettings.co.uk`; `.london` kept.
- Keyword and blocklist filters.
- Duplicates against `firms` and `suppression`.
- FRESH from `not_before`.
- The rate limiter (fake clock) allows one request per 120 s.
- 502 or timeout → error recorded, nothing stored, no exception.

**Rollout.** The backfill runs over about 3 days (one keyword per 6-hour run). Measure the form yield per keyword in
`source_health`, and let the brain weight it.

### Plan 4: supply autopilot

**Modules**
- New `leadbot/finder/autopilot.py`:
  - `forecast(ctx) -> dict`, with:
    - `need_24h = pipeline.forms_cap()`;
    - `ready = pipeline.form_ready()`;
    - `rotation_24h` = rotation candidates due within 24 h (`hygiene.rotation_candidates`);
    - `expected_new` = recent form-ready per hour × 24 (`pipeline.forms_per_hour`, `form_rate`);
    - `pool` = form-channel firms that are not dnc or approved;
    - `pool_target = cap × rotation_days` (7,000);
    - `cover = (ready + rotation_24h + expected_new) / need_24h`.
  - `LEVERS`, an ordered list. Each lever:
    - has `up(ctx)` and `down(ctx)`;
    - writes tunables only;
    - is bounded by limits.yaml.

    The levers:
    1. rescue sweeps per hour ×2 (#1, #2, #5, #7);
    2. bulk-file rows and website guesses per run ×1.5;
    3. CT and ICO batch sizes ×2;
    4. finders and event-driven weights +0.1 up to a ceiling (1.0 / 0.8);
    5. towns ring 2, a list the coordinator writes once in the tunables, all within about an hour.
  - `run(ctx)`, hourly:
    - cover < 1.0 → raise one lever;
    - cover ≥ 1.2 for 48 h → lower one;
    - the state is kept in kv `autopilot:level`;
    - each change is an event `autopilot`.
- Leaves alone, and the tests assert it: `forms.start_per_day`, the hard cap, `min_seconds_between`, rotation days,
  the CAPTCHA rules, `send_gate`, limits.yaml.
- `leadbot/report.py`: one line ("pool 1,240 / 7,000 · tomorrow covered 64% · levers 1–3 on").
- `leadbot/webapp/cards.py`: a "Supply" card.
- Telegram alert only if cover < 0.5 at the top level for 2 days.
- `leadbot/main.py`: `Job("autopilot", job_autopilot, every=timedelta(hours=1))`.

**Tests** (`tests/test_autopilot.py`, seeded database)
- Forecast arithmetic.
- One step up per run when short; at the top level nothing more happens.
- Step down only after 48 h above 1.2 (hysteresis).
- Never exceeds a ceiling.
- The protected settings are unchanged after 100 simulated runs.
- Report line text.
- The alert fires only on the 2-day rule.

### Plan 5: segment from the register

**Modules**
- `leadbot/checker/rules.py`: `record_segment(ctx, firm) -> (segment, firm_type, why) | None`. It returns a segment
  when:
  - `finder.agents` has at least 1 block care-of this company number → core / block manager;
  - the source is `directory:tpi` → core;
  - the source is `directory:tpo` with a residential-management sector in the finder's stored hints → core;
  - the source is `directory:fia` → finders.
- `leadbot/checker/check.py`: after `rules.classify` and `_llm_segment` both give None, try `record_segment`.
  - It continues only if the competitor score is < 3, `large_landlord` is false and there is no sales-only marker.
  - `ev["segment_from"] = "record"`.
- `leadbot/checker/recheck.py` `segment_record_sweep()`: past `no target segment fit` rejects that have record
  evidence → `found` once.

**Tests** (`tests/test_segment_record.py`)
- A TPI firm with a thin site → core.
- An agent with blocks care-of → core.
- A record-backed firm whose site reads as a competitor → still rejected.
- No record → rejected, unchanged.
- The sweep selects only record-backed rejects and is idempotent.

### Plan 6: delivery scoreboard

**Modules**
- New `leadbot/forms/delivery.py`:
  - `builder_of(form_notes)` uses the form kind that `forms/inspect.py` already records.
  - `weekly(ctx)` joins form messages with `proof_level` / `proof_net` and with `reply_rates` site notices and real
    replies. It writes kv `delivery:<iso-week>`.
  - `act(ctx)`, daily:
    - `mail_failed` → channel `email` if a published corporate address passes `checker.gate.send_gate` (dry run),
      otherwise `none` with the reason;
    - `spam` refusal → kv `form_refused:<firm>` adds the wording label (never sent again to that firm); a second
      refusal → parked;
    - two silent sends in a row → parked from rotation for 90 days.
- `leadbot/hygiene.py` `rotation_candidates()`: skips parked firms, and firms with confirmed delivery come first.
- `leadbot/finder/priority.py`: a builder bonus from `delivery:*`, between −0.2 and +0.2, used only after 30 or more
  sends per builder.
- The weekly line and a "Delivery" card in the Mini App.

**Tests** (`tests/test_delivery.py`)
- Aggregation from fixture messages and proofs.
- `mail_failed` → email when the gate passes, `none` when it doesn't.
- A refused wording is never re-sent; after 2 refusals the firm is parked.
- Two silent sends → parked.
- Rotation order.
- The bonus stays within its bounds and needs the minimum sample.
- **No-evasion guard:** a refusal never triggers a resend within 14 days, and never a changed text or timing on the
  same form.

### Plan 7: re-watch

**Modules**
- New `leadbot/finder/rewatch.py`:
  - Selects firms where:
    - the channel is `assist` or `ray`, or the reject reason is a no-form or CAPTCHA reason (from
      `checker.check.no_channel_reason`);
    - `checked_at` is 60 or more days ago;
    - the firm is not dnc or excluded;
    - the firm was never rejected `blocks bots`.
  - Per day: `finder.rewatch.per_day` (300).
  - It fetches the stored `form_url`, /contact and /contact-us through the PoliteFetcher and runs
    `forms.captcha.classify()` on the HTML.
  - A plain form → status `found`, score +0.3, event `rewatch_plain`. If the firm sat in Ray's assist queue, it is
    withdrawn from there (`leadbot/assist`).
  - Otherwise the date is stamped in kv `rewatch:<id>`.
- `leadbot/main.py`: `Job("rewatch", job_rewatch, every=timedelta(hours=2), lane="check")`, run only while fewer than
  50 firms wait for the checker.

**Tests** (`tests/test_rewatch.py`)
- CAPTCHA gone → found.
- Still a CAPTCHA → only the date is stamped.
- The 60-day spacing holds.
- Blocked or 403 sites are never selected.
- An assist item is withdrawn when the form is now plain.
- The daily cap holds.

### Plan 8: ICO register

**Modules**
- New `leadbot/finder/ico.py`:
  - `download(ctx)`, weekly:
    - reads the ICO "download the register" page and follows the dataset link;
    - streams the file to `data/ico/` with a size cap and keeps the previous file for the diff;
    - on failure, logs and stops.
  - `parse(path)`:
    - maps the header tolerantly: name, reference, address/postcode, tier, start date, trading names (if the file
      carries them; check the header on the first run);
    - keeps a row only if the postcode area is in ours, the name has a corporate suffix (Ltd, Limited, LLP, PLC,
      CIC) and property words appear (reuse `finder/guess.relevance` and the keyword lists);
    - every other row is dropped while reading, never written.
  - Table `ico_orgs(ref PRIMARY KEY, name, trading_names, postcode, tier, start_date, seen_at)`.
  - `link(ctx)`:
    - finds the Companies House number by name and postcode (ch_bulk index first, then a budgeted Companies House
      search);
    - firms not in `firms` go to the finder with `source='ico'`, and from there to the website finder.
  - Priority: tier 2 or 3 → +0.1; start date within 30 days → FRESH.
  - Optional evidence `ico_trading_name` in `corpname.py`. It needs an exact trading-name match, the same postcode
    on the site and an active company. It sits behind `checker.ico_link_evidence: false` until the coordinator
    approves it.
- `leadbot/main.py`: `Job("ico", job_ico, at="03:40", weekday=6, lane="find")`.
- The attribution line goes in docs/LEAD_STRATEGY.md.

**Tests** (`tests/test_ico.py`)
- Two header variants.
- A row without a corporate suffix is never stored (assert on the table).
- Area filter.
- Trading-name match rules.
- With the switch off, the evidence is not used.
- The new-registration diff.
- Size cap and download failure are handled safely.

## 4. Looked at and not proposed

- **Section 20 consultations:** there is no public feed. Tribunal decisions are already in LEAD_STRATEGY §5a #4.
- **EICR / fire risk assessment due dates per building:** no public data. #12 covers the timing instead.
- **Building Safety Regulator register, remediation data:** round 1.
- **HMO / selective licence registers:** marked "not for marketing" (LEAD_STRATEGY §5a #5).
- **Message forms on listing sites** (Yell, FreeIndex "contact this business"): Ray asked about these, and the answer
  is no.
  - Yell's terms forbid automated use, and FreeIndex blocks quote requests in robots.txt (LEAD_STRATEGY §5a).
  - A pitch relayed through a directory reads as spam and gets us blocked.
  - Directories stay as a way to find the firm's own site and its own form, as today.
- **A site's other forms (valuation, report-a-repair, landlord sign-up) when its contact form has a CAPTCHA:** using
  them gets round the site's own protection, and repair forms are for tenants.
- **reCAPTCHA v3 / invisible forms:** they stay in Ray's assist queue (`forms/captcha.py`). The rule is unchanged.
- **Referral asks to firms that already use us:** Ray wants zero involvement and the bot never replies. The client
  guard (IDEAS_AUTOMATION #6) keeps cold outreach off clients.
- **A separate weekly "what worked" report:** already covered by IDEAS_AUTOMATION #5 and the existing
  `weekly_report`. The new lines from this document go into that report.
- **Nominet WHOIS for company numbers:** its terms restrict bulk use and use linked to marketing. Not worth the risk
  when #2 and #8 do the job.
- **Scraping Google, Trustpilot or AllAgents reviews:** their terms forbid it. #21 is the safe version.
- **Multilingual messages:** no.

## Sources

- [ICO: download the register of fee payers](https://cy.ico.org.uk/about-the-ico/what-we-do/register-of-fee-payers/download-the-register/) (daily; OGL except personal data)
- [ICO: what the register publishes](https://ico.org.uk/about-the-ico/what-we-do/register-of-fee-payers) (name, address, reference, tier, dates, other trading names)
- [Environment Agency real-time flood-monitoring API](https://environment.data.gov.uk/flood-monitoring/doc/reference) (flood warnings and areas; open, no registration)
- [Companies House Streaming API overview](https://developer-specs.company-information.service.gov.uk/streaming-api/guides/overview) and [officers stream resource](https://developer-specs.company-information.service.gov.uk/streaming-api/resources/officersstream) / [insolvency cases stream](https://developer-specs.company-information.service.gov.uk/streaming-api/resources/insolvencycasesstream)
- crt.sh (public Certificate Transparency search, JSON output): https://crt.sh/
- HM Land Registry Price Paid Data (monthly, OGL, new-build flag): https://www.gov.uk/government/statistical-data-sets/price-paid-data-downloads
