# ConstFix lead bot — handover (16 Dec 2026, 22:30 Tbilisi / 18:30 UK)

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
| Agent worktrees (this workspace) | `/home/claude/<branch>`: blockb, lead3, conv1, blockline, ratesb, srcfix, block1 (section 3) |
| Research notes | `/home/claude/research/` (R1-R3 rounds, REVIEW1, voice script draft) and `READY.log` (every finished task, time-stamped) |
| Old board (done items, 16 Dec) | `docs/handover/BOARD-archive-20261216.md` |

## 3. Working method
**Release (the lead only):**
```
git checkout master            # local master == github main
git merge --no-edit <work branch>
timeout 90 git fetch -q github && git merge -q --no-edit github/main
bash docs/handover/ci.sh       # the GATE: full suite on GitHub's machines (below)
git commit --allow-empty -m "<plain-English title>

area: <forms|finding|email|...>
<what changed, plain words>"
TAG=release/20261216-$(TZ=Asia/Tbilisi date +%H%M)
git push github HEAD:main HEAD:refs/heads/$TAG
```
Then poll `status/deploy.json` on `diag-results` until the tag shows deployed / healthy.

**Gate = CI (since 16 Dec):** `bash docs/handover/ci.sh [ref]` pushes the commit to a new branch `ci/<UTC time>`.
- GitHub Actions (`.github/workflows/tests.yml`) runs the whole suite on 4 machines, each one fixed group (`--shard-group I/4`) in 3 processes (`--shards 3`). About 6-7 minutes for ~3,700 tests.
- The script waits through the checks API and prints each group's result and failed tests. Exit 0 = all 4 passed.
- `CI_BRANCH=ci/<time> bash docs/handover/ci.sh` shows an earlier run again. Logs and JUnit XML are on the run page (artifact, 7 days).
- The session proxy refuses GitHub's /actions API; the checks API works.
- The workflow runs only on `ci/**` pushes and by hand; read-only, no secrets; it never touches main, release/* or the VPS updater. `ci/*` branches are left in place (never delete).
- Last full run: ci/20261216-182350, all 4 groups green.

**Local runs:** `PYTHONPATH=/tmp/b1shim timeout 580 python -m pytest -q -p no:cacheprovider <files>` (httpx + offline DNS shim; pip is blocked).
- `--shards N` runs files in N processes side by side (browser tests are ~80% waiting). `-m "not slow"` leaves out the 86 tests marked slow (15 s+ end-to-end); full runs still include them.
- Agents never run the whole suite here (2 shared cores); CI does.

**Diag channel (live, read-only):**
1. Write a file of allowlisted lines (`deploy/updater/core.py`, max 25): `sql: SELECT ...` (no EXPLAIN, no ';' inside strings), `leadbot <module> --report` / `--probe`, `nproc`, `stats`, `shot <message id>`.
2. `REPO=/home/claude/constfix-leads bash docs/handover/diag.sh <id> <file>` pushes it as `diag/requests/<id>.sh` to `main`.
3. 1-3 min later (longer while a release deploys): `git fetch -q github diag-results && git show github/diag-results:diag/results/<id>.log`.

**Useful reports (all read-only, allowlisted):**
- `leadbot supply --report` (today) and `leadbot supply --watch` (per day x 7: new form-ready by source, forms tried / accepted first vs rotation 7-13 d vs 14 d+, stops + complaints per 100 touches)
- `leadbot finder.value --report` (source value per shared budget; switch is OFF)
- `leadbot finder.source_score --report`, `leadbot forms.relook --report`, `leadbot forms.refind --report`
- `leadbot outreach_mail.address_rules --report`, `leadbot outreach_mail.send_order --report`, `leadbot lead_outcomes --report`

**Agents:** one git worktree and branch each, in `/home/claude/<branch>`; rules in `/home/claude/AGENT_RULES.md`.
- Never commit on master, never push main or release branches (only `ci/*` via ci.sh and diag requests via diag.sh).
- No WebFetch/WebSearch. Live data only via diag. Targeted tests that fail on the old code.
- Each finished task: commit, append a READY line to `/home/claude/research/READY.log`, start the next queued task at once.
- The lead merges, runs CI and releases. **Ray wants one short line for every task given and every fix finished.**

## 4. Gotchas
- **Tunables need a version bump.** `config/tunable.yaml` reaches the live bot ONLY when `version:` goes up; the bot keeps its own copy in the DB table `tunables`. Every edit needs a bump AND the new fingerprint in `tests/test_tunables_version.py` (the test prints it). **Now v21**; the next edit is v22.
- **Limits values are read-only `mappingproxy`.** Use `isinstance(x, collections.abc.Mapping)`, never `dict`.
- **YAML `on:` key:** a bare `on:` reads as True. Use `enabled:` (guard test `tests/test_config_yaml_keys.py`).
- **App Settings override the YAML** (target 1000, attempts 2000, "Forms side by side" workers, default 6).
- **Production runs SQLite 3.45.1** (the workspace has 3.53). Query plans can differ: test index use on 3.45 (CI has it; locally `/usr/bin/python3.12` has 3.45).
- **Tests with a fixed clock:** SQLite's `datetime('now')` (event timestamps) is the real time. Compare test-clock values with test-clock values only.
- **Supply is the limit, not speed.** 0.4-0.6 accepted per firm tried; 1,000 accepted a day needs ~70-104 form-ready firms an hour (live ~3-20/h).
- **Companies House:** 8,000 requests a day budget (API allows 600 per 5 min); the monthly bulk file is used up until January.
- **Updater:** check `last_fetch_error` in `status/deploy.json` (18:24 UTC it showed an old 'Permission denied (publickey)' while release 6 still deployed fine).

## 5. Ray's rules (non-negotiable)
- **Secrets:** never type passwords, API keys, tokens, card details or codes into fields. Never store or use bank details, UTR, NI/passport/ID numbers or DOB; a form asking for a date of birth is skipped. VAT number is allowed.
- **CAPTCHA:** no solving or bypass, no solver services. CAPTCHA forms are SKIPPED, with no CAPTCHA queue.
- **No evasion:** no firewall, bot-detection or spam-filter evasion.
  - No IP rotation, no user-agent or fingerprint tricks, no headless tricks, no fake human timing. `forms.min_dwell_seconds` stays 0.
  - Obey robots.txt. A refusal (403/429/challenge) = stop.
  - Rewording our own message so a content filter doesn't read it as code is allowed: plain resend, then minimal, then stop.
- **Who we contact:** corporate subscribers only (PECR).
  - Never directors' or private persons' emails or phones; never free-mail addresses. Since release 6 a named address that matches a Companies House officer is held at send time (fails closed).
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

## 6. Live state
**Live release: `release-20261216-2220` (release 6), deployed healthy 18:24 UTC.** Today's releases (names in Tbilisi time):

| Release | Live (UTC) | What it added |
|---|---|---|
| 1642 | ~12:45 | 16 website lookups side by side, directories 1,800 pages/day, SafeAgent every 30 min / ICO every 2 h while they have work; probes for PRS / client-money / council registers (sources OFF) |
| 1750 | ~13:50 | Self-managed residents' block companies (RMC/RTM, no agent) become leads via their own website / generic own-domain address (BLOCK1) |
| 1836 | ~14:36 | Attempts ceiling counts every click; rolling lookup pool; more estate-agency names (SIC 68310); area by place names; 'not sure' forms proven by auto-reply count as accepted |
| 1919 | ~15:20 | **7-day form rotation** (Ray 15:14 UK); safety exclusions (PBM, LMV, twins, Ray's clients / partners); AI asks for no thinking; positive-only source scoring; Wix forms take the CAPTCHA route; charities / co-ops built OFF |
| 2035 | 16:38 | SIC-label-only firms not contacted; exclusion matching folds plurals / '&' / any ending; Ray's 19 form repliers marked replied; wrong websites rejected; email order by client fit; forms fixes; lead_outcomes table; **OpenStreetMap OFF** (robots) |
| 2117 | 17:21 | Release 5: opt-out wins over 'copy of our form'; big managers' first email 14 days after the last form; cut-short / role inboxes never emailed; **Claude web-search finder ON ($17 cap, 150-run pilot)**; Brave results as pointers only; interested-reply alert; block-count line (strict proof); rmc_self lookups 200/day (tunables v21); Claude website finder, business rates, Mojeek, AI opening line built OFF |
| 2220 | 18:24 | Release 6: **never directors' emails** (Companies House officers, fails closed); block-agent leads (rmc_agent, 100/day); CAPTCHA-on-Send = CAPTCHA form; declarations never ticked; SQLite 3.45 statistics fix; checker priority favours block managers; finder value weighting built OFF; supply --watch; CI; **AI voice calls built OFF** |

**Switched OFF / waiting (state at release 6):** AI voice calls (`limits voice.enabled false`, cap 0, `script.WORDING_APPROVED False`); contractor (subcontract) lane; AI opening line; Claude website finder (cap 0); business rates (no files listed); Mojeek (paid); Charity Commission / Co-operatives UK / CQC sources; member-search registers (PRS / client money) until the terms are read; finder.value weighting; F1 slug proof (its gate failed 18:30 UTC).

**Email:** sales@ was stopped 16 Dec 10:36 UTC (bounces 4/55). Ray chose a restart on 17 Dec at 20 a day (`limits email.health.manual_restart`) with stricter addresses. Check on 17 Dec that the event `mailbox_restarted` (manual true) appeared and the first 20 look right (`outreach_mail.send_order --report`).

**Numbers (live diag 17:08-17:13 UTC, 16 Dec):** first forms 191 tried / 164 with proof; the first 7-day rotation wave 60 forms at 15:25-15:27 UTC (all Ray's 9 Dec forms-used firms), 52 with proof; new form-ready firms 16 Dec: Companies House 73, SafeAgent 50, Brave 29, TPO 24, ch_bulk 24, ICO 11. Rotation watch: 1 genuine 'No thanks' after a wave form (msrsurveying.co.uk); BLOCKB flagged the rotation stop rate at over 2x first contact on a small sample (17:06 UTC).

## 7. Next steps (in order)
1. **Merge and release what is READY after release 6 was cut (18:20 UTC):** blockb fba48e2 (no-sales / bot-blocked sites never contacted - safety, before the 17 Dec 08:00 emails), conv1 5fa6dec / 94e0465 / 3769829, lead3 2858db7 (claude_search retarget) and 813238d (relook, OFF). Gate: `bash docs/handover/ci.sh`.
2. **17 Dec 08:00 UK emails:** check the restart (section 6) and the first 20 (`send_order --report`).
3. **Rotation watch:** run `leadbot supply --watch` daily. 7 vs 14 days is Ray's decision; the complaint brakes act on their own.
4. **PRS member search** (~20,000 members, the biggest supply lever): read its terms / privacy / robots, then switch `finder.member_search.prs` on with the probe's search call (tunables v22) only if allowed.
5. **finder.value:** read `leadbot finder.value --report`; switching on needs `finder.value: {enabled: true}` (v22 + fingerprint).
6. **Business-rates councils:** the lead reads the no-ban candidates in READY.log 17:44 (Waltham Forest, Sutton, Lewisham...) before listing any file. Never Barnet or Camden.
7. Board: `docs/handover/BOARD.md` (agents, queues, open decisions).

## 8. For Ray (already told him)
- **Defoe Lettings:** a valuation was booked by mistake for 16 Dec 17:00 at the office. The cancel link is in their email of 15 Dec 22:09 in the sales mailbox.
- **Damp and Mould Solutions:** they emailed a real job request (bedroom mould, Greenford; they want subcontractors) at 01:31 UK.
- **Other mistaken requests** before the no-booking fix: Eaton, Hills Consortium, G Peers, Nationwide Vehicle Claims, Robtee, S2F, KPG, Prestige Shared Living.
- **Open decisions from the morning summary:**
  - ordinary email wording (switch to the pro style?);
  - conveyancers/probate as leads;
  - postcode districts for distance;
  - buying-position forms (skipped).
