# ConstFix leads bot — work board (refreshed 17 Dec 2026, 05:00 UK / 09:00 Tbilisi; done items: BOARD-archive-20261216.md)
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
# - Voice lock: Sarah has one voice (Ray 17 Dec 12:52); never substitute another voice. kv voice.locked holds it
#   (leadbot/voice/voicelock.py); only Ray changes it (/voice <name> confirm, /voice design-X confirm). Fallbacks are
#   v4 -> Flash in the SAME voice only; the credits guard's cheaper voice = Flash in the same voice (kv
#   voice.credits_saver = '1'), never Alice / Lily / Piper. Voice can't speak -> no calls ("Sarah's voice unavailable").

## LIVE
release-20261217-0846, healthy. Tunables v21. 17 Dec releases 0535 -> 0846: see docs/HANDOVER.md section 6.
Voice agent up (test calls only, £5 cap); Ray's first test call and his consent-list upload are pending.

## AGENTS (17 Dec: forks of the lead, one task each, worktrees /home/claude/wt-<task>, notes NOTES-*.md, branch wip/<task>)
| Task | Branch | State |
|---|---|---|
| ENH-A firm types | wip/enh-a | released 0701 |
| ENH-B/B2/B3, FORMRATE1 forms | wip/enh-b, enh-b2, enh-b3, formrate1 | released 0623 / 0701 / 0726 / 0746 |
| ENH-C replies, TG1 Telegram, WATCH1, DAILY1, DECIDE1 | wip/enh-c, tg1, watch1, daily1, decide1 | released 0550 / 0623 / 0726 / 0807 |
| VOICEFIX2/3 voice | wip/voicefix2, voicefix3 | released 0550 / 0623 |
| NET1, PECR1/2, RATES1, STARTUP1, EMAIL1, TRADES1 | wip/net1, pecr1, pecr2, rates1, startup1, email1, trades1 | released 0726 - 0846 |
| PRS1 | wip/prs1 18f5266 | READY, not released (source OFF; waits for Ray) |
| VALUE1 | wip/value1 3242ac0 | READY, not released (tunables v22 ICO 900->400; waits for Ray) |

## OPEN DECISIONS
Ray (the 9 in leadbot/morning.py OPEN_DECISIONS; answers recorded by /decisions in kv 'decision:<id>' - read with
`sql: SELECT key, value FROM kv WHERE key LIKE 'decision:%'`, apply in a release, retire the line):
- surveyors (drop_surveyors OFF); register-firm proof (REGISTER_NAME_PROOF OFF); email pace (80 a weekday?);
  quote-only forms (QUOTE_REQUESTS_ARE_REQUESTS True = skip); PRS member list (wip/prs1); rotation auto-pause (not built);
  ICO searches 900 -> 400 (wip/value1); independent schools source (wip/sources, finder.schools, ~700 new firms /
  ~100 form-capable, academies a 2nd switch); block managers named as company secretary (wip/sources,
  finder.block_secretaries, ~100 firms / ~10-15 form-capable). CQC care homes: reader fixed on wip/sources (live
  measure read 0 columns) - re-measure 'leadbot finder.cqc --measure' after release, then Ray's call.
Also Ray: huntpropertyservices (optional booking Yes/No radio); Chelmsford rates (https copies of no_relief / empties?);
the 7 firms tried twice by form -> email lane?; contractor lane; Mojeek; AI opening line; 7 vs 14-day rotation (only on alert).
Lead: nothing blocking.

## BACKLOG (ranked; older items with evidence: BOARD-archive-20261216.md)
1. [supply] PRS member search: terms checked 17 Dec (no website terms, robots allows) -> built OFF on wip/prs1; Ray decides.
2. [watch] DONE 0623: rotation watch alerts Ray on Telegram (one per cause per day). Was: daily 'leadbot supply --watch': rotation-wave stop / complaint rate vs first contact (R3 round 3 section 4 rule: alert at 300 accepted rotation sends if stops >= 3/100 or >= 2x first contact with >= 5 stops; any complaint = alert).
3. [supply] Card B follow-through: checked 17 Dec - 112 agents, ~5% reached contact (largely dry). Was: 24 new block-agent firms + 210 on the agent path (B5 30f7a23); check their form-ready rate after a day.
4. [finders] claude_search pilot gate: 0.3 form-capable per run needed (R3 round 4: 0.17 after 12 runs); stop at the gate if it stays below.
5. [tests] DONE 0623 (WATCH1). A rotation-watch alert job (R3 round 3 section 4: W1-W3, deduped per 100-bucket, changes no setting) on top of supply --watch.
