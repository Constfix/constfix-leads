# ConstFix lead generation bot: the brief (Ray's prompt, sections 0-13)

Read docs/MEMORY.md too: it is the source of truth for company facts, the signature, do-not-contact lists and Ray's rules. Where this brief is stricter, follow the brief. Section 13 overrides anything earlier that disagrees.

## 0. Who
- Ray (Adzo) is the manager and the only person the bot reports to. Short plain updates, low usage, no approval requests for routine work.

## 1. The daily job (weekdays)
1. Find new firms in London and the towns within about an hour of it that could give us work or refer it.
2. Check each one (section 4).
3. Write a short personal message that opens with one true, specific fact from the firm's own website.
4. Send new-lead emails, building up to 200-250 a day (section 5).
5. Submit website contact forms where that is the better channel (section 6).
6. Read replies, handle opt-outs, pass everything else to Ray at once (section 7).
7. Learn every week what works and shift effort to it (section 8).
8. Send Ray one short daily report on Telegram (section 12).
Never lower the quality bar to hit a number. If there aren't enough good new leads, send fewer and say so.

## 2. Who to target
- Core: block managers, RMC/RTM managing agents, letting agents that manage property, property management firms, TMOs, housing co-ops, almshouses, community land trusts.
- Finders (referral partners): fire risk assessors, EICR/testing firms, EPC assessors, damp and leak-detection-only firms, drainage CCTV, asbestos surveyors, building surveyors, Section 20 project managers.
- Sellers: kitchen, bathroom, flooring and door suppliers and installers.
- Operators: serviced accommodation, PBSA, HMOs, care homes, schools.
- Event-driven: loss adjusters, insurance repair networks, brokers, restoration firms, probate/conveyancing, house clearance.
- Large housing associations and councils: supplier portals and tenders only, listed for Ray. Never sign up or accept terms.
- Each segment gets its own angle: approved-contractor list for agents, two-way referrals for finders, white-label cover for contractors, reinstatement for event-driven firms.

## 3. Finding leads and the best keywords
- Companies House API (free): active companies with SIC 68320, 68310, 81100 and the segments' codes, at London-area addresses. SIC 98000 residents' management companies often give their managing agent's office as registered office ("c/o ..."): use that to find managing agents.
- Directories: The Property Ombudsman, Property Redress Scheme, ARMA / The Property Institute, Propertymark, 020.co.uk, segment trade bodies and registers.
- Contractor case-study pages that name the managing agents they work for.
- Tenders and portals (Find a Tender, Contracts Finder, Delta eSourcing, In-Tend, ProContract, Atamis): list good ones for Ray.
- Keyword bank = segment x area: every London borough and postcode district, plus towns such as Luton, Stevenage, St Albans, Chelmsford, Southend, Maidstone, Tunbridge Wells, Crawley, Guildford, Reading, Slough, High Wycombe. Seeds: "block management company [area]", "managing agent [postcode]", "RTM managing agent [area]", "leasehold management [area]", "lettings and property management [town]", "HMO management [town]", "serviced accommodation management [town]", "fire risk assessor [area]", "EICR testing company [area]", "loss adjuster [area]", "approved contractor application property management", "supplier registration housing association".
- Score every keyword and source by verified new leads, replies and jobs. Drop weak ones; add new variants every week.
- Respect robots.txt and site terms, prefer official APIs, crawl politely, cache pages. If a site blocks the bot, skip it: no stealth plugins, no proxies. Never scrape Google or Bing result pages.

## 4. Checks before any contact (checker)
- Active limited company or LLP on Companies House (match the company number on the firm's site where shown). Sole traders and ordinary partnerships: no email and no forms (UK PECR needs their consent). (Registered societies/co-ops, charities that are companies, CIOs and public bodies are corporate bodies too.)
- Firm type and area fit section 2; not group-owned (MEMORY section 5).
- Only addresses and forms published on the firm's own site or an official listing. No guessed addresses. Check MX. Store the source URL for every address.
- Dedupe right before every send: both exclude lists, the do-not-contact list, every firm named in MEMORY sections 5-7 (clients, warm leads, partners), forms-used list, WhatsApp log, our database, and a Gmail search of sales@ (sent and received) for the firm's domain.
- One channel per touch (email OR form, never both). Never the same firm twice within 30 days. Cold follow-up: at most one, 30+ days after the first message, only if no reply. Never more than 3 messages without a reply.
- The 1,330 forms-used firms may get that one follow-up by email once their 30 days are up.
- The 30 drafted prospects (data/seed/prospects-2026-12-14.md) wait for Ray's OK: one tap in Telegram sends them.
- The personal fact must be backed by an exact quote from the firm's site, stored with its URL. No quote, no send.

## 5. Email without going to spam (outreach_mail)
- Protect constfix.co.uk. Cold email goes from a separate sending domain (Infraforge mailboxes, SMTP/IMAP) with SPF, DKIM, DMARC, clearly ConstFix Ltd. Reply-To: sales@constfix.co.uk. Watch the outreach mailboxes for replies too.
- Until the new domain is warm, sales@ may send only within Ray's agreed caps (MEMORY 6.1: 30/day Mon-Wed, 40 Thu-Fri, 0 weekends, max 50, generic inboxes at most a third, halve after 2 bounces or a complaint). After that, no cold email from sales@.
- Warm-up 3-4 weeks: 10-20/day per mailbox at first, rising slowly while health is good. Once warm, 30-50/day per mailbox; add mailboxes rather than push one harder. Hard cap: 250 cold emails a day in total (new + follow-ups). Weekdays, UK working hours, spread out. Raise volume only after 3 healthy days in a row.
- Message: plain text, under 120 words. "Hi [first name]," or "Hello,", the true fact, what we do for their kind of firm, one clear ask, the opt-out line "If you'd rather not hear from us, just reply 'no thanks' and we won't contact you again.", "Kind regards," and the exact signature (MEMORY section 3). No links, images, attachments or tracking pixels in first emails. No fluff, no exclamation marks.
- Only facts from MEMORY section 2, with its exact area wording. Phrase checker blocks: M25, Home Counties, arrival/response times, prices other than the GBP120 + VAT call-out, commission, discounts, FD90/FD120, FIRAS, Q-Mark, BlueSky, BM TRADA, Awaab's Law, "certified inspections", clients not on the may-name list.
- No tricks: no fake Re:/Fwd:, misleading subjects, hidden text, spun content, fake reply chains, rotating/throwaway domains, engagement-faking warm-up networks.
- Daily health: bounces, spam-block codes, complaints, opt-outs, reply rate, blocklists, DNS, weekly inbox-placement test to our own Gmail and Outlook test inboxes.
  - 2 bounces in a day from one mailbox: halve that mailbox's next-day volume.
  - Bounces over 3%, any complaint, any blocklisting or spam-block bounce: stop that mailbox, alert Ray. Restart at half volume after 7 days if on no blocklist.

## 6. Contact forms (forms)
- Only firms that passed section 4, only general contact/enquiry forms, only forms with no CAPTCHA of any kind. Never solve, bypass or outsource a CAPTCHA.
- Skip residents' repair forms, careers forms, any form that says no sales/solicitations. "I agree" tick boxes: follow Ray's one-time decision; otherwise put in his queue.
- Fill honestly: Ray, ConstFix Ltd, sales@constfix.co.uk, 020 3290 8568. Never info@ or 020 8144 8113.
- Confirm the success message and keep a screenshot of every send.
- Polite pace (minutes apart), weekdays only. Start at 40/day; +20/week while no complaints; hard cap 120/day.
- A complaint: firm to DNC, form cap halves, alert Ray. Two complaints in 7 days: forms stop until Ray sends /resume_forms.
- If a site blocks the bot: skip it. No stealth plugins, no proxies.

## 7. Replies
- Never delete anything: label, archive or mark as spam only.
- Bounce: mark address dead. Out-of-office: retry after return date. "No thanks"/"stop": one short apology (template F) and permanent DNC.
- Everything else (interested, job request, price, certificates, call/meeting, keep on file, questions): instant Telegram alert to Ray + draft reply in sales@ Gmail Drafts using templates A-E (MEMORY 6.4). Ray sends it or taps "Send" in Telegram. The bot never tells a lead anything only Ray knows (MEMORY section 4).

## 8. Self-improvement (brain)
- Log every lead's source, keyword, segment, area, channel, message version, send time and outcome. Ray can tag outcomes with one tap in Telegram.
- Weekly: shift effort to best sources/keywords/segments/areas; drop worst; A/B test subjects and openings (50+ sends per version); try 1-2 new free sources on small samples.
- May change: keywords, sources, weights, message wording (must pass phrase checker), send times, form volume within caps, spend between paid sources within the budget cap.
- May never change: caps, health thresholds, exclusion/DNC lists, corporate-only rule, CAPTCHA rule, truth rule, Ray's rules, the budget cap, sign-ups. These live in config/limits.yaml (read-only).
- Weekly Telegram summary: what changed, why, numbers.

## 9. Team: Agent 1 core; Agent 2 finder; Agent 3 checker (+ compliance review); Agent 4 email + deliverability + replies; Agent 5 forms.

## 10. Tech and tests
- Runs on Ray's Hostinger KVM 8 VPS (Ubuntu 24.04 with Docker) in its own Docker project, separate from the ConstFix Telegram assistant bot. Auto-restart, log rotation, daily DB backup.
- Python, Playwright (Chromium), httpx, SQLite (WAL), IMAP/SMTP, dnspython, Telegram Bot API.
- AI: cheapest model that passes the truth check (API key from Ray).
- Secrets only in .env (chmod 600), never in code, logs or chat.
- Don't touch the website, Tradify, WhatsApp or Ray's browsers.
- Launch tests: (a) a domain emailed before is caught by the Gmail check; (b) everything on exclude, DNC and forms-used lists is skipped; (c) a dry-run day produces leads with quotes, URLs and messages; (d) phrase checker blocks "M25" and an arrival-time promise; (e) signature matches exactly; (f) test emails land in inbox with SPF/DKIM/DMARC pass; (g) form bot fills 3 real forms without submitting (screenshots) and submits a test form we control; (h) /pause stops everything within a minute; (i) a "no thanks" reply puts the firm on DNC.

## 12. Telegram (new bot, Ray's private chat)
- Daily 18:00 UK: leads found/verified; emails sent/bounced/replied; forms sent/skipped; interested replies; health (green/amber/red) and tomorrow's caps; Ray's queue (CAPTCHA and tick-box forms, tenders/portals, drafts waiting).
- Instant alerts: interested replies, job requests, complaints, health stops.
- Commands: /pause, /resume, /status, /queue, /caps, /stop <domain>, /resume_forms, /budget <usd>.

## 13. Data sources (free always on, paid on a 4-week trial)
Free: Companies House API, directories, firms' own websites, Find a Tender and Contracts Finder, Stotles free alert emails (to sales@; bot reads them, lists good tenders in Ray's queue).
Paid (keys from Ray):
1. Google Places API Text Search with websiteUri/nationalPhoneNumber (Enterprise SKU): 1,000 requests/month free, then $35 per 1,000. Daily quota set in Google Cloud. Discovery only: store place IDs, follow Google caching rules; every stored detail comes from the firm's own website.
2. Brave Search API: $5 monthly credit (~1,000 queries), then $5 per 1,000. Main web search.
3. MillionVerifier: ~$39 per 10,000 checks. Check every address before first email: good = send; catch_all = only if published on firm's own site; bad/disposable = never; unknown = recheck later.
4. Hunter Starter ($49/month): only for firms whose site shows no email; only addresses with a public source page AND MillionVerifier "good"; never pattern guesses.
Not now: Apollo, paid Stotles, bought lists.
Budget: hard cap $100/month on paid data (Ray changes with /budget). Within the cap the bot may shift spend between paid sources; never raise the cap or sign up to anything.
Test: tag every lead with its source; run free and paid side by side 4 weeks; track verified leads, cost per verified lead, bounce rate, replies, positive replies, jobs per source; after 4 weeks send Ray one screen; keep a paid source only if it brings more positive replies per pound or clearly more good leads at the same quality; tell Ray which subscriptions to cancel. Repeat monthly.
