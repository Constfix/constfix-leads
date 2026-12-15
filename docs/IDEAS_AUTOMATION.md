# Ideas: less work for Ray (and for the coordinator)

Agent 9, 15 Dec 2026. Research only: nothing here is built yet. Every idea keeps the hard limits:
no CAPTCHA solving or bypass, no typing bank details / UTR / passwords, no spam-filter tricks,
never info@ or 020 8144 8113 for outreach, PECR corporate subscribers only, £120 + VAT is the only price,
and Ray approves anything that commits ConstFix to a job or a price beyond that.

## 1. What still needs Ray (or the coordinator) today

Found in the code (`telegram_bot.py`, `warm.py`, `outreach_mail/replies.py`, `importer.py`, `portals.py`,
`forms/`, `assist/`) and in today's live session.

| Who | What they do by hand today | Where it comes from |
|---|---|---|
| Ray | Taps "Send draft" on every real reply (templates A–I are drafted, never sent) | `replies._on_reply` → `_make_draft`, buttons `send_draft:` |
| Ray | Taps to create a follow-up draft after 5 working days of silence, then sends it himself from Gmail | `warm.py` docstring: "only made when Ray taps the button… Ray sends it himself" |
| Ray | Approves drafted prospects ("30 drafted prospects waiting for your OK") | `importer.py` line 86 |
| Ray | Works the portal / tender / tick-box / complaint queue | `db.queue_for_ray` from `portals.py`, `checker/check.py`, `finder/tenders.py`, `forms/submit.py`, `replies.py` |
| Ray | CAPTCHA forms (being made faster by agents 14/15/6) | `assist/` |
| Ray | Keeps the laptop on with the setup helper open; every deploy and diagnostic goes through it | `runner.ps1` (SSH from Ray's PC) |
| Coordinator | Writes `task.sh`, copies files to Ray's PC, waits for logs, decodes base64 screenshots | runner protocol |
| Coordinator | Can't see live state when SSH stalls (today: 17:00–17:08 and 16:13–16:44, laptop asleep then off) | — |
| Coordinator | Hostinger's log API returns only the last 300 lines across all services, and today those were almost all `GET /assist/state` polling lines | live `vps_docker_logs` at 17:00 |

## 2. Ranked ideas

Impact: how much time or result it buys. Effort: S < 1 day of one agent, M 1–2 days, L more.
Risk: chance of a wrong or embarrassing action.

| # | Idea | Impact | Effort | Risk | What Ray (or the coordinator) stops doing |
|---|---|---|---|---|---|
| 1 | Laptop-free deploys: the server updates itself from a private GitHub repo (quiet window, smoke test, automatic rollback) | Very high | M | Low | Keeping the laptop on; the coordinator stops using the runner |
| 2 | Diagnostics without SSH: a compact DIAG line in the logs every 5 min, quieter logs, an hourly read-only diag file pushed to a private branch | High | S | Low | The coordinator stops writing read-only diagnostic steps |
| 3 | Auto-send the safe reply templates after a 15-minute veto window (Telegram "Stop" button) | Very high | M | Medium | Tapping "Send draft" for routine replies |
| 4 | Follow-up autopilot for warm leads: one polite follow-up after 5 working days, out-of-office replies rescheduled to the return date | High | S | Low–Medium | Making follow-up drafts and sending them from Gmail |
| 5 | Results loop: every variant judged by real replies and approvals, allocation by Thompson sampling, weak sources and segments paused automatically, weekly self-review | High | M | Low | Deciding what to change; reading numbers to spot what works |
| 6 | Client guard from info@ headers: never cold-contact firms that already send ConstFix work | High (avoids embarrassment) | S | Low | Spotting "that's already our client" mistakes |
| 7 | Accreditation and insurance renewals picked up automatically from the new certificate emails | Medium | S | Low | Updating expiry dates and documents by hand |
| 8 | Self-healing: lane heartbeats, automatic lane restart, API-quota and disk watch; only alert when Ray must act | Medium | S | Low | Noticing a stuck lane |
| 9 | Alert budget: non-urgent Telegram messages batched into the 18:00 report; only jobs, complaints, approvals and bounce-stops go out straight away | Medium | S | Low | Reading noise |
| 10 | Job intake card: a job-request reply becomes a structured card (address, flat, problem, photos, access, PO) with one-tap actions | Medium | M | Medium | Copying job details by hand |
| 11 | Prospect batches auto-approved when they pass the same gate as cold email (the 30 waiting since 14 Dec) | Medium | S | Medium | Approving prospect batches |
| 12 | "Keep on file" recycling: friendly check-in 90 days later (only firms that replied, rotation rules, stop on any no) | Medium | S | Low | Remembering who said "maybe later" |
| 13 | Tender heads-ups: auto-drafted expression of interest, as a draft only | Low–Medium | S | Low | Writing the first draft |

Not recommended, and why:
- **Booking site visits straight from a calendar link.** It commits an engineer's time, so Ray must approve. See idea 10, which stops at a one-tap approval.
- **Tradify automation.** Tradify publishes no open, documented public API and no webhooks ([apis.io: Tradify](https://apis.io/providers/tradify/), [Supergood: Tradify integration](https://supergood.ai/docs/tradify-api)). Automating it would mean scripting Ray's logged-in session, which is brittle and against the spirit of their terms. Ray creates the job from the job card (idea 10).

## 3. Top 5: build plans

### Idea 1: laptop-free deploys (the server updates itself)

Why: today two deploys stalled because SSH from Ray's laptop timed out (the laptop slept, then turned off). One
deploy also restarted the bot in the middle of Ray's CAPTCHA session.

How (recommended path: pull and build on the server, no new paid service):
1. A private GitHub repo `constfix-leads` under Ray's account. Ray's GitHub org and user already exist
   (`constfixadmin`, `Constfix`). **Creating the repo needs Ray's yes.** The coordinator pushes release commits
   and tags from the sandbox, because github.com is reachable through the session proxy.
2. On the server, a read-only **deploy key** for that one repo, so the server can `git fetch` and nothing else
   ([GitHub docs: deploy keys](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys)).
   This needs one last setup step through the runner.
3. `deploy/updater.sh`, run by a systemd timer every 2 minutes:
   - `git fetch --tags`. Only a new tag `release-YYYYMMDD-HHMM` triggers an update.
   - Optional hardening: the tag must be signed by the coordinator's SSH signing key (`git verify-tag`), so a
     hijacked GitHub account can't ship code.
   - **Quiet-window gate:**
     - don't restart while an assist session is active (DB kv `assist_active_until`, or an `assist_*` event in the last 5 minutes);
     - don't restart while a form is mid-submit (`messages.status='sending'`);
     - don't restart within 2 minutes of a forms run.
     - It retries on the next tick and gives up after 2 hours, then tells Ray once.
   - Build a new image tagged with the commit, then run an offline smoke test in a throwaway container
     (`python -m leadbot.ops smoke --offline` plus `pytest -q -m smoke`). If that fails it doesn't switch, keeps
     the old version and sends one alert.
   - `docker compose up -d`. Health check: `/healthz` answers 200, a `started` event within 90 s, no traceback
     in the first 60 s of logs. If that fails, roll back to the previous image tag and alert.
   - Write `deploy-status.json` (version, result, time) for the dashboard's "What's new", and append the
     changelog automatically from the tag message.
4. Fallback with no SSH and no laptop: Hostinger's API can update a Docker Manager project, which pulls the
   latest images and recreates the containers while keeping volumes
   ([Hostinger API: update project](https://www.withone.ai/knowledge/hostinger/conn_mod_def%3A%3AGMr9wsxycYE%3A%3AubRnU3AlRcy58iAo4bPjPQ),
   `POST /api/vps/v1/virtual-machines/{id}/docker/{project}/update`). Docker Manager can pull from a private
   registry once credentials are added
   ([Hostinger: private registry credentials](https://www.hostinger.com/support/vps/docker-manager/)).
   - That needs pre-built images, so the compose file must use `image:` and not `build:`. GitHub Actions can
     build and push to GHCR on every release tag
     ([GitHub docs: publishing Docker images](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images)).
   - The coordinator then calls the Hostinger update operation through the connector it already has.
   - It's a good second path, but it has no quiet-window gate unless the bot itself refuses to stop mid-session,
     so keep path 3 as the default.

Modules and tests:
- `deploy/updater.sh` and `deploy/constfix-updater.service` / `.timer`.
- `leadbot/ops.py`: `smoke --offline` (no network, no sends).
- `leadbot/deploy_gate.py`: `quiet_now(db) -> (ok, why)`, used by the updater through
  `docker compose exec leadbot python -m leadbot.deploy_gate`.
- Tests:
  - `quiet_now` with an active assist session, a 'sending' row, a recent forms run, and all clear;
  - the updater script tested in a temporary git repo with a fake docker (bash `PATH` shim), proving no switch on
    a failed smoke test, rollback on a failed health check, and no action without a new tag.

### Idea 2: diagnostics without SSH

1. **DIAG line**: a `diag` job every 5 minutes logs one compact JSON line, `DIAG {...}`. It holds the version;
   forms today by proof level; emails today; the checker queue; form supply in hours; top 3 reject reasons in the
   last hour; lane heartbeats; the last error type per lane; and whether assist is on. No emails, names or bodies.
   The coordinator reads it with Hostinger's `vps_docker_logs` (no laptop, no SSH).
2. **Quieter logs**: the polling routes (`GET /assist/state`, `/assist/shot`, `/api/live`, `/healthz`) log at
   DEBUG. Today they filled the whole 300-line log window in under a minute.
   - Owner: agent 14 for `assist/`; one line in `webapp/server.py` for the rest.
3. **Hourly diag file** (needs idea 1's repo): the server pushes `diag/latest.json` (the same fields plus 24-hour
   series) to a separate `diag` branch with a second deploy key scoped to write.
   - The coordinator `git pull`s it, so it gets the read-only diagnostics it wrote by hand today, without the laptop.
   - Optional: `diag/requests/*.json`, a small allow-list of canned read-only queries, picked up on the next run.
     The server never runs free-form SQL from git.

Tests: the DIAG payload contains no '@' and no message text (property test on a seeded DB); the push stays on its
branch; the canned-query allow-list rejects anything not listed.

### Idea 3: auto-send the safe reply templates

Today every real reply is classified (`replies.classify`) and drafted from templates A–I. Ray must tap "Send draft".

Rule: a draft is **auto-sent 15 minutes after the Telegram alert** unless Ray taps "Stop". All of these must hold:
- the template is one of A (price question → the £120 + VAT wording), B (certificates/documents → pack link,
  optional PDFs), C (keep on file → back-up contractor ask), E (call → please send an invite), H (approved us →
  how you send jobs), I (interested → approved-list next step), or D (job → asks for address, photos, access, PO;
  this commits nothing, and Ray is alerted straight away as now);
- the rule classifier and an LLM second opinion agree on the category; on disagreement it stays a draft;
- the reply has no new question that a template can't answer (`?` sentences other than the ones the template
  covers), and no attachment the sender expects us to act on (a PDF with a PQQ → the registration agent instead);
- the thread is not a complaint or stop, the firm is not DNC, and we haven't already replied in the thread
  (`_already_replied`);
- the bot isn't paused, it's inside the send window (otherwise 08:30 next working day), and the daily cap for
  auto-replies (e.g. 20) isn't reached.

What always stays a draft: G (anything else), any reply mentioning money other than the call-out, dates or
deadlines we'd commit to, legal or insurance claims, or a person's personal situation.

Ray stops: about 80% of the "Send draft" taps, judging by the template mix.

Modules: `outreach_mail/autoreply.py` with `eligible(reply) -> (ok, why)`, `schedule(reply_id)` and
`send_due(ctx)`, plus a job every 2 minutes. Telegram gets a "⏳ sends at 14:32 · Stop" button; the 18:00 report
gets a line on what auto-sent.

Tests:
- one fixture reply per template, plus mixed and hostile ones (a price question with "can you do it for £80?", a
  PQQ attachment, a complaint hidden in a thank-you, an LLM disagreement);
- Stop pressed at minute 14 means nothing is sent;
- outside the window it waits until morning;
- the daily cap holds;
- no double reply in a thread.

### Idea 4: follow-up autopilot for warm leads

`warm.py` already knows the stages (`waiting_on_them` after 5 working days). Today it only offers a draft on a tap.

New behaviour:
- **One polite follow-up**, auto-sent in the same thread from the same mailbox (sales@ for email, and sales@
  email for form-originated warm leads that gave us an address):
  - at most 1 follow-up per lead, at most 15 a day;
  - stop forever on any reply, stop, complaint or out-of-office;
  - it's a template that only restates the ask; no new claims.
- **Out-of-office**: the `return_date` already parsed (`replies.return_date`) moves the follow-up to the return
  date plus 1 working day.
- **After the follow-up**: if there's still no answer after 10 more working days, mark the lead "lost (no answer)"
  and include it in the weekly report. No third message.
- PECR: these firms replied to us and are corporate; rotation and DNC rules still apply.

Tests: stage transitions on fixture timelines, including the weekend/bank-holiday clock, an out-of-office reschedule,
a reply arriving during the wait (no send), the cap, and never sending to a DNC address.

### Idea 5: the results loop (measure by real replies, not activity)

The bricks exist: `brain.py` (weekly weights, subject variants with a minimum of 50 sends), message variants in
`writer.py`, and agent 13's `reply_rates.py`. The gap: sources and keywords are judged by form yield, not by real
replies and approvals, and the fixed 50-sends minimum learns slowly at today's volume.

Plan:
- **One outcome per contact**: real reply (not auto-ack), positive reply (interested/job/price/certs/call/keep on
  file/question), approved us; credited to the firm's source, segment, area, form variant, body variant, subject,
  fact style (numbers / areas / services), weekday and hour.
- **Thompson sampling** (a Beta posterior per arm) for message variants and subject lines, replacing "fewest sends
  first", within the existing pre-approved libraries only. No new wording is invented automatically.
- **Automatic pause**: a source, segment or area with at least 150 contacts and a 95% upper bound on reply rate
  below 1% gets weight 0.2. That never goes below the floor, and Ray's zeros are never raised (the existing brain
  rule).
- **Weekly self-review** in Telegram (Monday 08:00), five lines: what got better, what was paused, what is being
  tested, best message, and anything Ray should know.

Tests: the bandit converges on a simulated better arm; pausing respects the floors and Ray's zeros; the outcome
credit is right for form and email paths; the weekly text is plain English.

## 4. Short notes on the rest

- **6, client guard from info@.** Read only the From/To domains of info@ mail (an IMAP app password Ray types
  once) into the client guard. Dwellant, Centrick, IPM, Encore, Urang and loveyourblock all send work to info@
  today. Never read bodies; never send from info@.
- **7, renewals.** When CHAS, SafeContractor or Zurich emails a new certificate PDF to sales@ or info@, parse its
  "valid until" date (like today's: CHAS and SafeContractor to 01/04/2027, Zurich to 04/07/2027), update the
  profile, swap the document used in registrations, and warn 30 days before expiry.
- **8, self-healing.** Each lane writes `lane_heartbeat:<lane>`. A supervisor restarts a lane thread stuck for
  more than 3× its budget and exits the process (Docker `restart: unless-stopped` brings it back) if two lanes are
  stuck. It also watches Brave/API quotas, disk use and DB size, and is quiet unless Ray must act.
- **9, alert budget.** A per-category Telegram budget with batching. Urgent only: job requests, complaints,
  approvals, bounce-stops, deploy failures.
- **10, job card.** The D reply already asks for address, flat, photos, access and PO. When the answer arrives,
  build a card. Buttons: "Book visit (£120 + VAT call-out)" means Ray's approval, then the bot confirms using his
  chosen slot; plus "Ask for more photos" and "Decline". A Google Calendar appointment schedule (booking page)
  would let the client pick a slot after Ray approves; Workspace supports booking pages
  ([Google Calendar appointment schedules](https://support.google.com/calendar/answer/10729749)).
- **11, prospects.** Send automatically when they pass the same `send_gate` as cold email, and stop asking.
- **12, recycling.** Category C ("keep on file") gets a 90-day check-in, once.
- **13, tenders.** Draft the expression of interest from the profile; Ray sends it.
