# Ideas round 2: form messages that get replies, when to submit, more firms, who to skip (agent 8, 15 Dec 2026)

Context: forms are now the main channel (500 a day, 24/7 window in config/limits.yaml), the 2-week rotation stays,
and the bot never replies to leads (Ray's own AI does). Facts only from leadbot/facts.py (= docs/MEMORY.md);
£120 + VAT is the only price; no spam-filter tricks.

## 1. What makes a contact-form message get a reply

What the research says (B2B cold email; a form message lands in the firm's inbox as an email, so it applies):
- **Length 50–125 words** gave the best response rates in Boomerang's 40M-email study (75–100 words peaked at 51%);
  Gong's analysis of 25M cold emails puts the ideal at 100 words or fewer, 3–4 sentences.
- **Plain words:** emails written at a 3rd-grade reading level got 36% more replies than college-level ones (Boomerang).
- **One to three questions** made a reply 50% more likely than none (Boomerang).
- **Interest-based ask** ("Would it be useful to…?", "Are you open to…?") beat asking for a meeting or for
  "thoughts" on cold emails (Gong, 304k emails); asking for "thoughts" lowered meeting success by 20%.
- **Personal, specific opening** (one-to-one personalisation) more than doubles replies for non-manager readers (Gong) —
  our "I saw that <their own fact>" line already does this.
- **Subject lines of 3–4 words** got the most replies (Boomerang).

Where the bot already is: `FORM_MAX_WORDS = 90`, own-fact first sentence, one question, signature with
SafeContractor/CHAS/insured, no links, no "!". That matches the research. The gaps:

| Idea | Impact | Effort | Risk | Exact bot change |
|---|---|---|---|---|
| 1a. Use **interest asks** in all variants ("Would it be useful…", "Are you open to…") instead of "Could we be added…" in half of them, and A/B it | Med | Low | Low | `writer.py` FORM_VARIANTS: add the 3 variants below; keep balanced picking (`pick_variant`); the brain's weights (`forms.variant_weights`) learn from replies |
| 1b. **Readability guard**: block a form body above grade ~7 (Flesch–Kincaid) | Low–Med | Low | Low | `facts.check_form_message` adds a grade check (pure Python syllable count); tests with the current variants (all must pass) |
| 1c. **Short subject** where the form has a subject box: 3–4 words, rotated | Low–Med | Low | Low | forms field filler: subject = one of "Repairs contractor, London" / "Contractor for your blocks" / "Approved contractor enquiry"; label stored in `messages.variant` second part so replies can be compared |
| 1d. **Segment proof line**: block managers get "blocks of flats" + 4 clients; insurers/loss adjusters get "escape-of-water make-safe and reinstatement"; fire risk assessors get "FRA remedials" | Med | Low | Low | already the `ANGLES` mechanism; make sure `angle_of` maps insurers/loss adjusters to `reinstatement` and FRA/H&S firms to `two_way_referrals` (check live: share of firms on `approved_contractor` fallback) |

### Three new A/B variants for the `approved_contractor` angle (true claims only)

Format matches `FORM_VARIANTS` (two paragraphs; `{fact}` = "I saw that …", `{intro}` = INTRO, `{who}` = INTRO +
"already working for Urang, Crabtree, IPM and Rendall & Rittner"). Each stays under 90 words with a typical fact.

```python
"form-approved-4": ("{fact} {who}.",
                    "When a leak, damp or a fire door needs sorting, we attend, find the cause and quote before any "
                    "problem and quote before any work starts. Would it be useful to have us on your contractor list?"),
"form-approved-5": ("{fact} {intro}.",
                    "We're SafeContractor and CHAS accredited and fully insured, with a 12-month warranty on every "
                    "job and a 24/7 emergency call-out. Are you open to adding another contractor for your London blocks?"),
"form-approved-6": ("{fact} {intro}.",
                    "Our call-out is £120 + VAT to attend, find the problem and quote, the same price on evenings, "
                    "weekends and bank holidays. Would that be useful for the buildings you look after?"),
```
- Labels for the dashboard: "Approved list · interest ask + clients", "Approved list · accreditation + interest ask",
  "Approved list · £120 call-out + interest ask".
- Checked against `facts.FORBIDDEN`: no response-time promise, no "same day", no discount, no "!", no links;
  "24/7 emergency call-out" and "12 months on every job" are in `FACTS`.
- Measure with `leadbot/reply_rates.py` per `messages.variant`; give each variant ~150 sends before judging
  (reply rates are low single digits, smaller samples are noise).

## 2. Timing: when should the bot press Send?

- B2B data (Belkins, 7.5M+ messages): morning sends 8 AM–12 PM had the highest reply rate (0.54%) and the highest
  meeting rate; night and late evening sat at 0.40%; Monday/Tuesday get most volume at slightly lower reply rates.
  HubSpot's survey: most B2B engagement 9 AM–12 PM.
- A form message arriving at 02:00 sits under every e-mail that arrives before the office opens; one arriving
  07:00–10:00 is near the top when they triage.

| Idea | Impact | Effort | Risk | Exact bot change |
|---|---|---|---|---|
| 2a. **Prepare at night, submit in the morning.** 22:00–06:30: open the page, find the form, check CAPTCHA, build the field plan, cache it (no submit). 06:30–11:30 weekdays: submit the prepared forms first (each takes seconds) | High | Med | Low | new `forms/prepare.py` (reuses `inspect.inspect_page`; stores notes + plan with a timestamp; plan older than 24 h is rebuilt); `submit.py` picks prepared firms first in the morning window |
| 2b. **Hour weights** instead of a flat 24/7 rate: weekday 06:30–11:30 ×2, 11:30–17:00 ×1, 17:00–21:00 ×0.5, 21:00–06:30 ×0 (prepare only); weekends ×0.3 and rotation sends only | Med–High | Low | Low | `limits.yaml forms.hour_weights` + `forms.weekend_weight`; pacing in `submit.py` computes the target per hour from the day's remaining cap × weight share. Throughput check: at ~70 s per form, 06:30–21:00 on weekdays gives ~740 slots, enough for 500 |
| 2c. **Bank holidays**: like Sunday (low weight) | Low | Low | Low | reuse the existing bank-holiday list |
| 2d. **Learn the best hours** from our own replies (hour submitted vs. reply rate) after ~2 weeks | Med | Low | Low | `reply_rates` grouped by submit hour; the brain nudges `hour_weights` within bounds |

## 3. More free sources of firms with simple contact forms

| Source | URL | What it gives | How to parse | Verdict |
|---|---|---|---|---|
| **RICS Find a Surveyor, "Estate & Block Management"** (RICS-regulated firms; ~1,760 listed under that service) | https://www.ricsfirms.com/commercial/property-management/estate-block-management | Firm profile pages `/office/<id>/<slug>` with services (e.g. "Block management, Service charges, Property management") | Category + location search → office pages → firm name, services, website link → `store.add(source='directory:rics')` → checker. Keep only firms listing block/property management | **MAYBE** — live-check robots.txt, terms and whether results are server-rendered (`deploy/dircheck.py`) |
| **safeagent "Find an agent"** (accreditation scheme for lettings *and management* agents) | https://safeagents.co.uk/find-an-agent | Accredited letting/management agents | Likely a JS search; look for the XHR/JSON endpoint; firms only | **MAYBE** — live-check |
| **UKALA "Find a UKALA agent"** (residential letting and managing agents) | https://www.ukala.org.uk/ (Agent Search link) | Member agencies | As above | **MAYBE** — live-check |
| **Insurer / loss-adjuster contractor networks** (not cold forms: their own "join our network" forms) | Sedgwick Repair Solutions contractor network (UK): https://www.sedgwick.com/en-gb/repair-solutions/managed-repair-network/ | A join form for repair contractors | Goes to agent 7's registration queue (fill + send if no bank/declaration fields) | **GOOD** as a registration, never a sales form |
| CILA (loss adjusters) | cila.co.uk | No public firm directory found | Use Companies House SIC 66210 + IPLA (already) | **NO** |
| RTM Federation | rtmf.org.uk | Acts as company secretary for many RTM companies; not the buyer of repairs | — | **NO** |
| FPRA (residents' associations), LEASE | fpra.org.uk, lease-advice.org | Associations are mostly unincorporated (PECR) and don't buy repairs; LEASE has no lists | — | **NO** |
| Council landlord accreditation lists | various | Mostly individuals; registers say not for marketing (see LEAD_STRATEGY §5a) | — | **NO** |
| Checkatrade / Rated People / MyBuilder / Bark | — | Paid leads, homeowners (individuals) | — | **NO** (paid; PECR) |

## 4. Firm types to deprioritise (they rarely or never hire a repairs contractor)

| Type | Why | Exact bot change |
|---|---|---|
| Sales-only estate agents (no lettings/management) | No managed properties → no repair budget | checker: segment needs a lettings/management/block word on the site; sales-only → reject "no target segment fit" (already partly); finder: SIC 68310 only with management words (already) |
| National chains / franchise HQs, big PLC agents | Central procurement, supplier portals only | existing exclusion list + `portal only` queue for Ray/agent 7 |
| Developers / housebuilders | Own contractors and frameworks | name/page words "developments", "new homes", "housebuilder" → reject |
| Commercial-only agents (office/retail leasing, investment) | No residential blocks; FM via big firms | page words only "commercial property, office space, retail units, investment" without residential → score ×0.2 |
| Online/let-only agents, tenant-find only, short-let booking platforms | No maintenance service | page words "tenant find only", "let only", "online letting agent", "holiday let" → score ×0.2 |
| Property sourcing / deal packagers, auction houses, mortgage brokers, conveyancers, inventory clerks, referencing, relocation agents | Not property managers | name/page words → reject (add to `rules.py` competitor/irrelevant list) |
| Company-secretary / RTM-secretarial and registered-office services | Not the buyer (e.g. RTMF Services is company secretary to hundreds of RTM companies) | exclude as care-of agents (done in `tools/agent_size.py` for accountants/virtual offices; reuse the pattern in the finder) |
| Residents' associations | Usually unincorporated, no budget | not corporate → already blocked by the PECR gate |
| Ground-rent investors / freehold SPVs ("… Holdings", "… Freeholds") | They appoint a managing agent; the agent hires | target the care-of agent instead (round 1 idea 1) |
| Repair / FM contractors and handymen | Competitors | already rejected ("repair contractor that competes with us"); keep |

## Summary of the exact changes (in order)
1. `writer.py`: add `form-approved-4/5/6` (+ labels) — interest asks; measure per variant.
2. `submit.py` + `limits.yaml`: hour weights (mornings ×2, nights 0, weekends 0.3, rotation-only at weekends).
3. New `forms/prepare.py`: night-time preparation so morning submits are fast.
4. `facts.py`: readability guard for form bodies.
5. Directories: live-check RICS Find a Surveyor (block management), safeagent, UKALA; Sedgwick network → agent 7.
6. `checker/rules.py`: deprioritise/reject the firm types in section 4.

## Sources
- Boomerang, 40M emails (length 50–125 words, reading level, questions, subject length): https://blog.boomerangapp.com/2016/02/7-tips-for-getting-more-responses-to-your-emails-with-data/
- Gong Labs, interest CTA (304k emails): https://www.gong.io/blog/cold-email-stats
- Gong Labs, 25M cold emails (≤100 words, 3–4 sentences): https://www.gong.io/blog/does-cold-email-even-work-any-more-heres-what-the-data-says.md
- Gong Labs, personalisation doubles replies (non-managerial): https://www.gong.io/resources/labs/4-data-backed-ways-to-increase-your-email-reply-rate-and-book-that-meeting/
- Belkins 2026, best time to send B2B emails (morning 0.54% vs night 0.40%): https://belkins.io/blog/best-time-to-send-email
- HubSpot survey, B2B engagement 9 AM–12 PM: https://blog.hubspot.com/marketing/best-time-to-send-email
- RICS Find a Surveyor, property management categories: https://www.ricsfirms.com/commercial/property-management
- RICS firm profile example (block management services): https://www.ricsfirms.com/office/763860/Pure-Block-Management-Limited
- safeagent find an agent: https://safeagents.co.uk/find-an-agent
- UKALA: https://www.ukala.org.uk/about-us/
- Sedgwick Repair Solutions contractor network (UK): https://www.sedgwick.com/en-gb/repair-solutions/managed-repair-network/
- RTMF Services as company secretary (Companies House appointments): https://find-and-update.company-information.service.gov.uk/officers/4pl3Im-BefZKcnduCwcHnd1ZzDE/appointments
