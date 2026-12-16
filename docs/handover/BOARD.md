# ConstFix leads bot — work board (refreshed 16 Dec 2026, 18:30 UK; done items: BOARD-archive-20261216.md)
# Goal (Ray, 16 Dec 11:53 UK): "1000 forms actually submitted with thank you" every 24 h = 1,000 ACCEPTED forms a day.
# Focus (Ray, 16 Dec 03:23): lead generation and bringing firms into sales@. Replies, quotes, clients, website: Ray's
#   other AI's job.
#
# HOW TO WORK (full rules: /home/claude/AGENT_RULES.md)
# - One worktree + branch per agent in /home/claude/<branch>. Never commit on master, never push main / release/*.
# - Evidence first: live data only via docs/handover/diag.sh (allowlisted, read-only).
# - Targeted tests that fail on the old code; never the whole suite locally (CI: docs/handover/ci.sh, the lead's gate).
# - Each finished task: commit, READY line into /home/claude/research/READY.log, start the next queued task at once.
# - New outward actions, new sources, wording, spend, caps: build OFF and list them under OPEN DECISIONS.
# RAY'S RULES: docs/HANDOVER.md section 5 (no CAPTCHA solving, no evasion, PECR corporate only, never directors' or
#   private emails, never delete, no prices but £120 + VAT, never info@ / 020 8144 8113, no tenant portals, no secrets,
#   no legal declarations ticked, never book anything, nothing routed to Ray by hand).

## LIVE
release-20261216-2220 (release 6), healthy since 18:24 UTC. Tunables v21. CI green on ci/20261216-182350.

## AGENTS (branch = worktree name; latest READY lines in READY.log)
| Agent | Branch | Area | READY after release 6 was cut (18:20 UTC) - not live yet |
|---|---|---|---|
| BLOCKB | blockb | safety, exclusions, email order, replies, new sources (OFF) | fba48e2 'no sales approaches' / bot-blocked sites never contacted (gate refuses every channel; reversible sweep of 8 live firms) |
| LEAD3 | lead3 | finders: Claude search, Brave, CH names, relook | 2858db7 claude_search retarget (winner types x commuter towns first); 813238d relook pass built OFF. F1 slug proof: gate FAILED 18:30 -> stays OFF |
| CONV1 | conv1 | forms conversion (our-side failures) | 5fa6dec Google Maps 'OK' never taken for Send; 94e0465 CAPTCHA-on-Send watch ignores the thank-you page; 3769829 title lists answer Mr |
| B5 | blockline | block line, strict agent links, card B, lead_outcomes | report only since release 6 (30f7a23: charities 229 kept; card B 333 agents, 24 new) |
| B4 | ratesb | business rates, Mojeek, role inboxes, voice (all OFF) | e4c464a rates name rules via probe --names (OFF unless listed); 6e6f1a6 voice wording draft (WORDING_APPROVED False) |
| B6 | srcfix | tests / CI, supply --watch, finder.value | in master, not live yet: a87e9be Brave template weights (OFF with finder.value), fbf1a90 / 1f72d70 test fixes |
| BLOCK1 | block1 | self-managed block companies | released in 1750 |

## OPEN DECISIONS
Ray:
- Voice calls: approve the wording (/home/claude/research/voice-script-draft.md) and set up the line (SIP credentials for his switchboard, or Twilio). Until both: OFF.
- Contractor (subcontract) lane: lead type approved, wording NOT approved -> OFF.
- 7 vs 14-day rotation, only if the rotation watch alerts.
- Mojeek (paid), AI opening line (budget 0), block-count line in rotation forms, form subject A/B wording.
Lead:
- Switch on finder.value (read 'leadbot finder.value --report' first; v22 + fingerprint).
- PRS member-search terms check (biggest supply lever, ~20,000 members); client-money registers after it.
- Business-rates council files: read the no-ban candidates (READY.log 17:44); never Barnet or Camden.
- Where the rotation-watch alert shows (app-only silent notice proposed in R3 round 3 section 4).

## BACKLOG (ranked; older items with evidence: BOARD-archive-20261216.md)
1. [supply] PRS member search on once its terms allow (+100-150 form-ready firms/day for 2-3 days).
2. [watch] Daily 'leadbot supply --watch': rotation-wave stop / complaint rate vs first contact (R3 round 3 section 4 rule: alert at 300 accepted rotation sends if stops >= 3/100 or >= 2x first contact with >= 5 stops; any complaint = alert).
3. [supply] Card B follow-through: 24 new block-agent firms + 210 on the agent path (B5 30f7a23); check their form-ready rate after a day.
4. [finders] claude_search pilot gate: 0.3 form-capable per run needed (R3 round 4: 0.17 after 12 runs); stop at the gate if it stays below.
5. [tests] A rotation-watch alert job (R3 round 3 section 4: W1-W3, deduped per 100-bucket, changes no setting) on top of supply --watch.
