# ConstFix lead bot — handover (updated 17 Dec 2026, 09:00 Tbilisi / 05:00 UK; first written 16 Dec 22:30 Tbilisi)

Give this file to the next Claude, with this message:

> "You are taking over ConstFix's lead-generation bot from another Claude session. Read docs/HANDOVER.md in the GitHub repo Constfix/constfix-leads (also attached), then docs/MEMORY.md and docs/handover/BOARD.md. Continue from section 7 'Next steps'. Keep to every rule in section 5. Tell me about each new task you give an agent and each fix that is finished."

The new account needs GitHub connected with push access to **Constfix/constfix-leads**. Everything else goes through GitHub.

## 0. UPDATE 17 Dec 2026, 17:55 UK (read this first; sections 1-8 below are from 05:00 UK and partly out of date)

**Start message for the next Claude:** "You are taking over ConstFix's lead bot and AI caller Sarah from another Claude session. Clone GitHub Constfix/constfix-leads (needs push access), read docs/HANDOVER.md section 0 first, then sections 1-8, docs/MEMORY.md and docs/handover/BOARD.md. Keep every rule in 0.4 and section 5. Restart the agents in 0.6 (one task each, own branch wip/<task>), release after local tests (0.3), and send Ray a short progress update about every 10 minutes."

### 0.1 Live now
- Newest release: see `diag-results` (status lines "status: deployed release-…" then "status: voice voice up release-…"). 17 Dec releases (Tbilisi time in the name): 1650 Grace v4, 1702 Scribe hearing, 1715 voice lock + credits, 1731 Mini App redesign (dark default), 1737 supply ($600 AI search, relook 1500/day), 1755/1756 Sarah listens (playout clock, EchoGuard), 1814 calm chat + Brave keyword bank, 1815/1818 robot caller + bare-yes fix, 1827 faster barge-in + phone level, 1849 sources on (PRS, CQC, schools, academies) + subcontract lane, 1909 robot scale + style, 1917 iOS full screen, 1929 short close, 1945/2020 robot memory guard, 2003/2031 Ray's call-13/14 fixes, 2041 smarter robots (accents, moods, background voices), 2055 company facts + call outcome tags + robot knowledge base + hearing bench/email parser, 2101 seasonal line, 2120 email-correction fix + follow-up email after calls + per-firm brief, 2125 robot upgrade (researched buyer personas, gatekeepers, honesty judge, best-opening A/B robot-only, weak-spot training, Sarah coach card), 2131 Ray's call-15 fixes (one short re-open 'Hi, sorry, it's Sarah from ConstFix.', never 'Sarah' as the caller's name, no second time ask, whole answers up to 35 words, why-us playbook, plain answer to a confused caller), 2145 two-pass hearing (Scribe batch v2, 800 ms, entity turns only) + faster goodbye turn end + bug-hunter robots (30%, bug judge, --bugs), 2149 people skills (mood, small talk, honest AI answers) + Ray's persona (gated).
- Voice stack: Telnyx SIP -> Asterisk 22 chan_websocket -> Pipecat 1.18. Hearing ElevenLabs Scribe v2 Realtime (whisper fallback). Model claude-haiku-5-5 (prompt cache, pre-warm). Voice LOCKED to ElevenLabs Grace (LZAcK8Cx5QjdQhfBsJQZ) eleven_v4_turbo, Flash same-voice backup only; never another voice.
- Robot caller (tests Sarah without Ray): Asterisk Local loopback, separate robot DB (voice-robot.sqlite), Piper/VCTK accents, LLM "game" personas, 1,000/day target, $10/day model cap, memory recycle at 2,300 MB. Report: `leadbot voice.loopback --report [--summary --since-id N] [--call N]`.
- Forms: target 1,000 accepted/day; the limit is SUPPLY (~650 form-capable firms). AI firm search $600/month (Ray), Brave free 1,000 only (no paid Brave).

### 0.2 Ray's decisions today (all approved, already built unless noted)
- "stop asking me keep publishing" (12:50 UK): release after local tests, no need to ask.
- Voice never switched (Grace locked). Short close: "You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say and we'll take you off our list. Thanks, bye." Address only if asked (lawyer OK'd).
- Sources on: PRS, CQC, independent schools, academies. Subcontractor lane yes (wording "approve").
- Company facts for Sarah: all staff DBS checked; emergencies "we move fast, once a job's quoted and approved we do it as soon as possible" (never a time); emergency number 020 3290 8568; eight vans; invoice after the job; CHAS + SafeContractor accredited; never mention Liverpool (Ray: "ignore why"); "over thirty thousand jobs since we started" (Ray can prove it across old systems).
- Four ideas approved: instant follow-up email after a call; best-opening A/B test (robot-only, Ray picks); daily Sarah coach line; call outcome tags in the app (released 2055).
- Follow-up email first line (Ray 16:54): "Thanks for speaking with Sarah just now." Attach insurance certificate AND capability statement (Ray confirmed £120 + VAT call-out). Only to an email the caller CONFIRMED on the read-back.
- Seasonal line (16:53 "do it"): Dec-Feb "With the cold weather and the holidays, we're covering burst pipes and leaks right through, Christmas included."; housing providers "We do a lot of damp, mould and leak work for housing providers, which matters a lot with Awaab's Law now." Once per call, never in the opening, never a time promise.
- Weak-spot training (16:53 "good"): robots focus each day on the firm type Sarah scored worst on.
- Hearing must be "10/10".
- NOT approved / not asked yet: "past clients" email lane from Tradify (idea 2, no answer).
- Bug-hunter robots (21:30 Tbilisi): robots try to catch Sarah out; built and live (2145).
- People skills (21:30): moods, humour, small talk, expressions; live (2149).
- PERSONA (Ray 21:35-21:36, "everyone's given consent, lawyers agreed"): "Sarah is 34, married with two kids, originally from Chechnya and raised in London." Built GATED (limits voice.persona, enabled true): only on briefed calls (call-list firms that signed + robot + Ray's test phone); only when asked something personal or one small-talk line; max one detail a call unless asked again; never next to a pitch; only claims matching the text pass check_reply (no invented names, ages, stories); off for the rest of a call once any AI line is said; "are you real / an AI / a robot?" is ALWAYS answered with the AI line. Unbriefed callers never hear it.

### 0.3 How to release now (GitHub Actions is down for billing, so no ci.sh)
```
cd <clone>; git fetch github; git checkout -B int/rNN github/main; git merge --no-edit github/wip/<task> ...
PYTHONPATH=/tmp/b1shim:. python -m pytest -q -p no:cacheprovider <voice/app test files> \
  --deselect tests/test_b4_voice.py::test_relay_refuses_unsigned_requests_and_unknown_tokens \
  --deselect tests/test_b4_voice.py::test_twilio_and_sip_transports \
  --deselect tests/test_b4_voice_natural.py::test_llm_stream_yields_pieces_and_records_spend
git commit --allow-empty -m "Release: <plain words>"
tag=release/20261217-$(TZ=Asia/Tbilisi date +%H%M); git push github HEAD:main HEAD:refs/heads/$tag
```
- /tmp/b1shim is a local httpx shim (the workspace has no network for pip). Without it, run the files that import fine. Many finder/checker/claude_search tests fail identically on main because of the shim: compare against a detached worktree of github/main before blaming a merge. Run files alone if order pollution appears.
- Diag (read-only live data): `REPO=<clone> timeout 260 bash docs/handover/diag.sh <id> <file>`; result at `github/diag-results:diag/results/<id>.log`. Queue runs alphabetically, 3 per tick: start ids with "0" for priority. Allowed: `sql: SELECT ...` (long values cut: use json_extract), `leadbot <module> --report`, `logs <svc> --grep a|b` (no quotes, <=80 chars), `status`.

### 0.4 Rules added today (on top of section 5)
- Sarah: email is sales@constfix.co.uk; never says "Ray"; no prices on calls; always confirms she is an AI when asked, never claims to be human; no fake urgency/familiarity; contact names under NDA (roles only, never stored); RAY_PROMPT verbatim; voicemail OFF; never book anything; never promise times ("meet your deadlines" blocked too); no client names on calls; never worker names anywhere; never give 020 8144 8113 (Ray's test phone only).
- Never print API keys or phone numbers in reports. .env is Ray's only; never paste it.
- Agents: never commit on master, never push main/release (the lead does); new outward actions, sources, wording, spend, caps -> build OFF and list under OPEN DECISIONS.

### 0.5 Bench and robot numbers (17 Dec ~17:00)
- CALL-TEST bench (wip/calltest): 12/12 PASS on Scribe and whisper paths; barge stop ~0.70 s; reply ~2.1-2.3 s.
- Robots (calls #64-#123): first audio median 2.86 s, reply gap median 1.16 s (p90 2.16 s). Top fails: no close (busy persona), turns >30 words, whisper phantoms ("Five.", invented names), email kept wrong after a correction (#90 #97 #103 #109 #114; fix in progress wip/emailfix), slow replies (CPU). Cost ~$0.005/call; llm_share 0.2 allows ~1,000/day under the $10 cap.

### 0.6 Work in flight (17:55 UK; restart these as agents in the new session; branches are pushed to GitHub)
| Task | Branch | State / next |
|---|---|---|
| HEARING-11 | wip/hearing11 (+ wip/hearing10 notes) | after 2145 is voice up: `leadbot voice.hearbench --rescore --detail email`, then `--detail short`; fix spelled-letter emails (emails are the weak spot: realtime 25%, batch 45%); re-score free; release |
| ACKGUARD | wip/ackguard (WIP, tests not yet run) | backchannel never during Smart Turn hold / within BC_GAP_S of an ack clip; whisper early words read by ending_heard. Run tests + voice suite, bench, release |
| CALL-TEST | wip/calltest (NOTES-calltest.md) | bench every new release on Scribe + whisper paths (12 scenarios) |
| Robot reports | (no branch) | after each voice release: `leadbot voice.loopback --summary`, `--bugs`, `--call N`; fix the top bug type |
| Tradify | (Ray's laptop only) | read-only aggregates taken 17 Dec: 3,445 jobs in Tradify, 1,095 active. Never names. |
Done today and released: facts, calltags, robotknow, hearing10, emailfix, followup, firmbrief, loopback6, brain6, bughunt, byeturn, human2 (see NOTES-*.md on each branch where present).

### 0.6b Open decisions for Ray (ask once, short)
1. Best opening: robots A/B 4 openings; Ray picks the winner from `--summary` (real calls stay on "Hi, it's Sarah from ConstFix, have you got two minutes?" until then; add the winner to script.APPROVED_OPENINGS + voice.opening_variant).
2. Re-open line "Hi, sorry, it's Sarah from ConstFix." (built; Ray was told, no objection yet).
3. Persona: may it continue after she has said she's an AI (now: no)? Add "Sarah's the character ConstFix gave me" to the AI line (now: no)?
4. Follow-up email: set VOICE_TEST_EMAIL (Ray's own address) to receive a sample on his test call; mention the attachments in the text?; firms on his list with no checked company record get no email (PECR fail-closed) - keep?
5. Firm-brief website top-up read (voice.firm_brief.topup true) - keep?
6. Past-clients email lane from Tradify (idea 2) - not answered.
7. The 159-firm consent list is still not imported (call_consent has only Ray's 2 test rows): Ray uploads it in Mini App Settings -> AI calls.

### 0.7 Next steps
1. Release each branch above as it is READY (local tests, then release).
2. After each voice release: robot summary + one CALL-TEST bench; fix the top fail type.
3. Keep Ray updated every ~10 minutes in short plain messages; ask only for wording, spend or new outward actions.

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
**Live release: `release-20261217-0846`, deployed healthy (17 Dec 04:5x UTC).** Tunables v21. 17 Dec releases (Tbilisi time):

| Release | What it added |
|---|---|
| 0535 | Sarah: briefed opening 'Hi, it's Sarah from ConstFix, calling on behalf of the management team.' (Ray approved 17 Dec 05:09); Ray's signed-contract list imports (consent + team_briefed); wider 'are you an AI?' detection (always the truth, in code); call-list names never stored (consent.who_role); two date-dependent tests fixed |
| 0550 | Voice agent crash loop fixed (pipecat_asterisk:AsteriskWebsocketTransport + own server); updater force-recreates leadbot (no false roll-back after key saves / reboot); replies: 'declined' (own contractors / procurement only / not interested) -> do-not-contact in every lane; other-domain replies matched; booking confirmations = autoack |
| 0623 | Telegram /help (all commands), /stop several at once, /replies, /calls; quote-request forms skipped; 'Book a viewing' in a dropdown no longer skips a contact form; rotation watch alerts on Telegram; Asterisk conf fixed (connection_type, dial line) and Asterisk recreated each release |
| 0701 | Security / guarding firms not leads; GU/RG/RG9/CO10 out-of-area districts; rejudge v3; surveyor drop built OFF; optional privacy box that won't tick no longer blocks a form; Subject-box placeholder no longer means 'booking' |
| 0726 | Morning digest 09:00 Tbilisi (config morning_digest; leadbot/morning.py); a carrier that took our message with 2xx is never 'failed' / re-sent (Framer, EmailJS, Formspark); REGISTER_NAME_PROOF built OFF |
| 0746 | Checker tries www / non-www / https when the stored address fails (never after a refusal; switch home_alternates); 'thank-you but no request' parked, late request (<= 6 s) counts; LeadConnector recognised |
| 0807 | /decisions (Yes / No / Later buttons; records only); company number the finder stored looked up directly (switch ndp_known_number); rates: arrears / debt / credit files never read |
| 0830 | Send gate holds cold sends to GU/RG/RG9/CO10 firms until rejudged (Collins Residential); one shared Companies House limiter (leadbot/ch_rate.py, 540 / 5 min; 429 = back-off, firm re-queued unchecked); lanes start staggered after a restart; 'HTTP 202' labelled 'blocked challenge page' |
| 0846 | Trade contractors' names (electric*, builders, maintenance, cleaning ...) not leads unless name / headline says they let or manage property (switch trade_names); held at the send gate until rejudged (Primelectrics) |

**AI calls (voice):** `voice.enabled true`, test calls only, £5 cap. voice-agent is up (pipecat-ai 1.18.0, pipecat-asterisk 0.1.4, AsteriskWebsocketTransport served by our FastAPI/uvicorn on 127.0.0.1:18765, heartbeat kv `voice_agent_seen`); Asterisk is force-recreated with each release. **Ray's first test call is pending** (Settings -> AI calls -> 'Call my test number'). Ray must still **upload his signed-contract list** in Mini App Settings -> AI calls: consent list - it imports 159 firms, all briefed, 9 mobiles held until he ticks 'company line'. Live call_consent had only his test row at 01:24 UTC. Names of the people on the call list are under NDA (Ray, lawyer's advice): never store, log or prompt them - 'Who to call' keeps the role only (consent.who_role). Opening wording: Ray approved 17 Dec 05:09 Tbilisi (script.APPROVED_SHA). Asked if she is an AI, Sarah always says yes (in code).

**Email:** sales@ was stopped 16 Dec 10:36 UTC (bounces 4/55); manual restart at 20 a day from 17 Dec 08:00 UK (Mon-Fri 08:00-12:00). EMAIL1 checked the first 20 at 04:16 UTC: 19 good, Collins Residential (Basingstoke) now held by the 0830 gate, Primelectrics held by the 0846 gate.

**Ray's open decisions:** the 7 in `leadbot/morning.py` OPEN_DECISIONS (surveyors, register-firm proof, email pace, quote-only forms, PRS member list, rotation auto-pause, ICO searches 900->400). He answers with /decisions or the digest button; a tap only records kv `decision:<id>` + event `decision_answered` - nothing changes until the lead applies it in a release. Read them with diag `sql: SELECT key, value FROM kv WHERE key LIKE 'decision:%'`, apply, then retire the line from OPEN_DECISIONS. Also open (not in the list): huntpropertyservices (optional booking Yes/No radio -> answer 'No'?), Chelmsford rates (are no_relief / empties served over https?), the 7 firms tried twice by form (ejstewartproperties, goldlandsurveyors, snedition, krisleakdetection, mdlettings, step4property, moritaestates) -> email lane?

**Ready, not released (waiting for Ray):** wip/prs1 18f5266 (PRS member list parser, source OFF; CI had one flaky failure), wip/value1 3242ac0 (tunables v22: ICO backlog 900 -> 400).

**Supply (SUP1, 17 Dec 02:30 UTC):** 256 / 297 accepted forms on 15 / 16 Dec vs 500 target; only ~73 form-ready firms queued; 939 verified firms wait for email (585 CAPTCHA-only, 224 no form); ~612 PECR rejects / day (246 'no postcode', 237 of them register firms -> REGISTER_NAME_PROOF OFF); card B agent path ~5% to contact.

## 7. Next steps (in order)
1. **~12:15 Tbilisi (08:15 UK):** check the first email batch - event `mailbox_restarted`, sends / bounces, nothing to held firms (`leadbot outreach_mail.send_order --report`, sql on messages).
2. **After Ray's test call:** read `voice_calls` (outcome, transcript, metrics) and `logs voice-agent --since 1h`; untested until then: SIP registration with his provider, answering-machine check, barge-in under pipecat 1.x.
3. **Apply Ray's answered decisions** (section 6) in one bundled release; release wip/prs1 / wip/value1 only on his yes (PRS: also run one page-walk probe first).
4. Watch the morning digest (09:00 Tbilisi, from 18 Dec) and /replies for the first live 'declined' replies.
5. Board: `docs/handover/BOARD.md`.

**Process notes (17 Dec):**
- Local tests: `PYTHONPATH=/tmp/b1shim:. timeout 580 python -m pytest -q -p no:cacheprovider <files>`; /tmp/b1shim holds httpx / dns stand-ins (no MockTransport: Telegram / browser / MockTransport tests only run in CI). Recreate it if /tmp was wiped.
- The session's worker restarts every ~15-25 min and kills agents and waiting shells: agents keep NOTES-*.md in their worktree and push wip/* early; push ci/* branches and read results with `gh api repos/Constfix/constfix-leads/commits/<sha>/check-runs` (or `CI_BRANCH=ci/... bash docs/handover/ci.sh`).
- **Bundle releases:** each release restarts the bot; 6 restarts on 17 Dec caused a Companies House 429 burst (now limited by ch_rate + staggered start).
- Known flaky CI tests (timing): `test_scale::test_monitor_overhead_is_small`, `test_find1_finder_speed::test_lookups_go_in_full_batches`.
- diag module commands need the `leadbot` prefix (e.g. `leadbot forms.outline --message N`); voice-agent / asterisk logs are readable since 0550.
- Ray's rule (17 Dec): names on the AI-call list are under NDA - never in git, logs, prompts or the database.

## 8. For Ray (already told him)
- **Defoe Lettings:** a valuation was booked by mistake for 16 Dec 17:00 at the office. The cancel link is in their email of 15 Dec 22:09 in the sales mailbox.
- **Damp and Mould Solutions:** they emailed a real job request (bedroom mould, Greenford; they want subcontractors) at 01:31 UK.
- **Other mistaken requests** before the no-booking fix: Eaton, Hills Consortium, G Peers, Nationwide Vehicle Claims, Robtee, S2F, KPG, Prestige Shared Living.
- **Open decisions from the morning summary:**
  - ordinary email wording (switch to the pro style?);
  - conveyancers/probate as leads;
  - postcode districts for distance;
  - buying-position forms (skipped).
