# ConstFix lead bot — handover (16 Dec 2026, 12:40 UK)

Give this file to the next Claude, with this message:

> "You are taking over ConstFix's lead-generation bot from another Claude session. Read docs/HANDOVER.md in the GitHub repo Constfix/constfix-leads (also attached), then docs/MEMORY.md and docs/handover/BOARD.md. Continue from section 7 'Next steps'. Keep to every rule in section 5. Tell me about each new task you give an agent and each fix that is finished."

The new account needs GitHub connected with push access to **Constfix/constfix-leads**. Everything else goes through GitHub.

## 1. What this is
- **Ray** owns ConstFix Ltd, a London repairs and maintenance contractor; he signs off as "Ray".
  - He often writes from Tbilisi (UTC+4). UK time is UTC.
  - Office and contact details are in docs/MEMORY.md: the outreach phone line, the **sales mailbox** used for outreach, and the info mailbox and number that are NEVER used.
- **The bot ("leadbot")** runs on Ray's Hostinger VPS, Docker Compose in /docker/constfix-leads, SQLite. It:
  - finds UK property firms (letting agents, block/property managers, housing providers, landlord companies, RMC/RTM);
  - checks them: company proof for PECR (corporate subscribers only), area (London + about 1 hour), firm type, contact form;
  - submits their website contact forms with a real browser (Playwright), 24/7;
  - emails some firms from the sales mailbox (weekdays 08:00-12:00 UK);
  - reports to a **Telegram Mini App** that Ray calls the "web3 app" (Live / Forms / Messages / Reports / Today / Settings).
- **Ray's focus:** generating leads and bringing clients into the inbox.
  - Everything is automated: **nothing is ever routed to Ray to do by hand** (no lists, no queues).
  - The bot never replies to leads and never books anything. Ray's other AI handles the inbox.
- **Ray's target (16 Dec 11:53):** "1000 forms actually submitted with thank you" every 24 hours, i.e. **1,000 ACCEPTED forms a day** (site thank-you or server confirmation). It is set in the app's Settings: target 1000, attempts ceiling 2000.

## 2. Where everything lives
| What | Where |
|---|---|
| Code | GitHub **Constfix/constfix-leads**, branch `main` |
| Deploy | The VPS updater checks GitHub about every 2 min for branches `release/YYYYMMDD-HHMM` (**Tbilisi time** in the name). It deploys the newest, runs a health check and **rolls back by itself** if the check fails. |
| Deploy status | branch `diag-results`, file `status/deploy.json` |
| Live read-only data | the **diag channel** (section 3) |
| Project memory | `docs/MEMORY.md` (facts about ConstFix, segments, contacts, past decisions) |
| Work board | `docs/handover/BOARD.md`: copy of the coordinator board (PAUSED / BACKLOG incl. DEAD ENDS / BUG QUEUE / IN PROGRESS with a READY line per commit / NEEDS RAY) |
| Unfinished agent work | GitHub branches `wip/block1`, `wip/conv1`, `wip/source1` (section 7) |

## 3. Working method
**Release (the lead only):**
```
git checkout master            # local master == github main
git merge --no-edit <work branch>
timeout 90 git fetch -q github && git merge -q --no-edit github/main
git commit --allow-empty -m "<plain-English title>

area: <forms|finding|email|...>
<what changed, plain words>"
TAG=release/20261216-$(TZ=Asia/Tbilisi date +%H%M)
git push github HEAD:main HEAD:refs/heads/$TAG
```
Then poll `status/deploy.json` on `diag-results` until the tag shows deployed / healthy.

**Gate:** the full suite must be green.
```
timeout 3000 python -m pytest -q -p no:cacheprovider
```
- It takes about 27 min on 2 cores (about 2,800 tests).
- **Wait on it in the foreground in ≤10-min chunks.** The cloud worker restarts when the session is idle and kills background runs.
- Config-only hotfixes went out today after their related targeted tests.

**Diag channel (live, read-only):**
1. Write a file of allowlisted lines. The allowlist is in `deploy/updater/`. Allowed lines:
   - `sql: SELECT ...`
   - `leadbot <module> --report` / `--probe`
   - `nproc`, `stats`
   - `shot <message id>`
2. Push it as `diag/requests/<id>.sh` to `main`. The helper script is `docs/handover/diag.sh` (set REPO to your clone).
3. 1-3 min later, read `git show github/diag-results:diag/results/<id>.log`.

**Useful reports:**
- `leadbot supply --report` (ready firms, lane pace, checker, forecast)
- `leadbot forms.relook --report`
- `leadbot forms.refind --report`
- `leadbot outreach_mail.address_rules --report`
- `leadbot checker.area --report`

**Agents:** one git worktree and branch each.
- Never commit on master, never push main or release branches.
- No WebFetch/WebSearch: permission prompts block agents.
- Live data only via diag.
- Targeted tests that fail on the old code.
- A READY line on the board (`branch@sha - what - tests`) and a final report in plain words.
- The lead merges, runs the full suite and releases.
- **Ray wants one short line for every task given and every fix finished.**

## 4. Gotchas found today
- **Tunables need a version bump.** `config/tunable.yaml` reaches the live bot ONLY when `version:` goes up; the bot keeps its own copy in the DB table `tunables`. Every edit needs a version bump AND the new fingerprint in `tests/test_tunables_version.py` (the test prints it). Now **v15**; BLOCK1 must use v16.
- **Limits values are read-only `mappingproxy`.** Use `isinstance(x, collections.abc.Mapping)`, never `dict`. `outreach_mail.address_rules.cfg()` had this bug; fixed in release 1521.
- **YAML `on:` key:** a bare `on:` reads as boolean True. Quote `"on":` or use `enabled:` (guard test `tests/test_config_yaml_keys.py`).
- **App Settings override the YAML** (target 1000, attempts 2000, "Forms side by side" workers, default 6).
- **Supply is the limit, not speed.**
  - 0.4 accepted per firm tried, so 1,000 accepted a day needs about 2,500 firms tried, about **104 form-ready firms an hour**.
  - Live supply is about 3 an hour; the best night was about 34 an hour.
  - Each firm gets a form only every 14 days. Ray KEPT `rotation_days: 14`.
- **Companies House is used up for now.**
  - London slices are used up; the best are in a 14-day cooldown.
  - Budget 8,000 requests a day (the API allows 600 per 5 min).
  - The monthly bulk file is used up until January.

## 5. Ray's rules (non-negotiable)
- **Secrets:** never type passwords, API keys, tokens, card details or codes into fields. Never store or use bank details, UTR, NI/passport/ID numbers or DOB; a form asking for a date of birth is skipped. VAT number is allowed.
- **CAPTCHA:** no solving or bypass, no solver services. CAPTCHA forms are SKIPPED, with no CAPTCHA queue.
- **No evasion:** no firewall, bot-detection or spam-filter evasion.
  - No IP rotation, no user-agent or fingerprint tricks, no headless tricks, no fake human timing. `forms.min_dwell_seconds` stays 0.
  - Obey robots.txt. A refusal (403/429/challenge) = stop.
  - Rewording our own message so a content filter doesn't read it as code is allowed: plain resend, then minimal, then stop.
- **Who we contact:** corporate subscribers only (PECR).
  - Never directors' or private persons' emails or phones; never free-mail addresses.
  - Do-not-contact lists apply.
  - Excluded clients (Urang, Rendall & Rittner and others) are suppressed, including hyphen/www twins of their domains.
- **Never delete anything:** hide, close or mark instead.
- **Never use the info mailbox or the old 020 8144 number** (see MEMORY.md).
- **What we say:**
  - No prices except the approved £120 + VAT; Ray's new form messages carry no price.
  - Never promise arrival or response times. No gas/boilers. Never claim fire-door certification.
  - Lead-facing wording is Ray's decision.
- **Channels:** never message through Fixflo/Dwellant/tenant portals, or through directories' own contact forms.
- **Form answers:**
  - Legal declarations are never ticked. Required consent/privacy boxes ARE ticked. Marketing boxes only when required.
  - Odd questions get honest answers: age 28; "Yes" to over-18 / happy to be contacted; the office address for flat no.
- **Never book anything:** no valuations, viewings or time slots. Never press Send on an empty form.
- **Email exclusions:** no email to firms whose forms are broken, dead or behind a firewall, or whose sites block all bots. Forms that only open an email app take the normal email route.

## 6. Live state at handover
**Live release:** `release-20261216-1521` (efcb452), healthy since 11:24 UTC. It contains:
- **Speed:**
  - 6 forms side by side (setting 1-8), with no pause of our own between forms.
  - The container has 6 GB / 4 CPUs (the server has 8 CPUs and 32 GB). Lane capacity is about 980 an hour.
- **Form finder:**
  - It reads the crawl's contact pages and the sitemap, and says "try again" instead of "no form".
  - Firms marked 'none' get one more look. AI answers that were cut off are retried.
- **One-off re-look** at about 455 email-lane / set-aside firms for real forms (job email_relook), plus 74 early 'no form' rejects re-checked.
- **Area:** London district names count.
- **SafeAgent:** the letting-agent source is ON (tunables v12).
- **Email:** the sales mailbox was stopped at 10:36 UTC until 23 Dec (bounce rate 4/55).
  - **Ray chose:** restart 17 Dec at 20 a day (`limits email.health.manual_restart`), with stricter addresses: no free mail; branch inboxes held while a main address exists; seen on the site within 30 days.
  - Check on 17 Dec that the event `mailbox_restarted` with manual true appeared.

**Numbers at 11:29 UK:** 114 accepted of 288 firms tried; 0 ready; about 3 form-ready firms an hour.

**SOURCE1 RELEASED as `release-20261216-1642` (7fb0243), ~12:45 UTC; full suite 2,838 passed.** Check that deploy.json shows it healthy (if it rolled back, read 'why').
- What it adds:
  - read-only probes for the Property Redress Scheme / Client Money Protect / Money Shield;
  - a member-search source (OFF) and a council licence-register source (OFF);
  - SafeAgent every 30 min and ICO every 2 h while they have work;
  - guess_workers 16 (tunables v14);
  - directory pages 1,800 a day (v15).

## 7. Next steps (in order)
1. **SOURCE1 is already released** (release-20261216-1642). Confirm it's healthy in deploy.json.
2. **Run the probes via diag:**
   - `leadbot finder.member_search --probe --register prs`, then `--register cmp` and `--register moneyshield`;
   - `leadbot finder.licensing --probe --files 8 --councils`.
3. **Property Redress Scheme** (propertyredress.co.uk/agent-finder; about 20,000 members). Read its terms of reference, privacy page and robots.txt.
   - Switch on `finder.member_search.prs` with the search call the probe printed (tunables bump) only if all of these hold:
     - its search lists members by area;
     - there is no CAPTCHA token;
     - results include websites;
     - nothing bans automated reading or commercial contact.
   - Estimate: 100-150 form-ready firms a day for 2-3 days. **This is the biggest supply gain available.**
4. **Council registers:** never Barnet or Camden (they say "not for marketing"). Only files a person has cleared.
5. **BLOCK1** (`wip/block1`, 6 commits, nearly done).
   - What it does: self-managed residents' management / RTM companies, today dropped as `skip_rmc` when there is no c/o agent → proved own website → checker → form or email on their own domain only.
   - Rebase it onto master after SOURCE1 (tunables v16), test, release.
   - Ray: "block directors are also good leads". Never their personal contact details.
6. **CONV1** (`wip/conv1`, last commit is WIP and UNTESTED).
   - Goal: raise accepted per firm tried from 0.4, honestly.
   - A "not sure" send becomes accepted only when a later auto-acknowledgement from that firm proves receipt.
   - It also fixes the biggest failure groups we cause.
   - Finish it, test it, release.
7. **Attempts ceiling:** it ignores failed clicks. Counting every click is safer with 6 workers; Ray's 2000 ceiling allows it.
8. **BACKLOG in BOARD.md:**
   - rolling lookup pool;
   - interested-reply alert;
   - daily self-test;
   - the 120-character message boxes stay skipped unless Ray decides.

## 8. For Ray (already told him)
- **Defoe Lettings:** a valuation was booked by mistake for 16 Dec 17:00 at the office. The cancel link is in their email of 15 Dec 22:09 in the sales mailbox.
- **Damp and Mould Solutions:** they emailed a real job request (bedroom mould, Greenford; they want subcontractors) at 01:31 UK.
- **Other mistaken requests** before the no-booking fix: Eaton, Hills Consortium, G Peers, Nationwide Vehicle Claims, Robtee, S2F, KPG, Prestige Shared Living.
- **Open decisions from the morning summary:**
  - ordinary email wording (switch to the pro style?);
  - conveyancers/probate as leads;
  - postcode districts for distance;
  - buying-position forms (skipped).
