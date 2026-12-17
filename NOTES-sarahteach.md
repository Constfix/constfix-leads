# SARAH-TEACH (18 Dec 2026, wip/sarahteach)

Goal (Ray, 23:58 Tbilisi): the robot "teachers" that test and score Sarah should learn from REAL human phone calls,
so they coach her toward how real people talk. Sarah's own model is not retrained. Only the teachers changed:
- the model-played robot callers (GameMind and BugMind)
- the naturalness judge (robot_natural)
- the daily coach line (loopback.coach)

**Hard lines are unchanged.** Nothing here touches Sarah's prompt, her fixed lines (APPROVED_TEXTS / RAY_PROMPT,
APPROVED_SHA unchanged), the unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates, the opt-out close,
the voice or any limit. The reference lines are for the teachers only. A test pins that no Sarah-side module imports
`human_reference`, and that no reference line appears in her prompt, APPROVED_TEXTS, social.yaml or sales_style.md.
"Sounding like real people" never means claiming to be one. The judge still treats her saying she's an AI as never a
fault. Fixes that advise giving her a life, feelings or stories of her own are now dropped too.

## Source and licence

- **Data:** AIxBlock CallCenterEN, subset `home_service_inbound`: 11,407 real US home-service phone calls.
  - **Licence:** CC BY-NC 4.0. ConstFix's use rests on AIxBlock's permission, as Ray confirmed.
  - **Recorded:** in the `human_reference.py` docstring and in `human_reference.json` under `source`.
- **Not used:** `insurance_outbound.zip` (US Medicare telemarketing). It was never opened.
- **Handling:**
  - The files were read as untrusted data with `python3 -I` scripts kept in /home/claude/scripts (teach_mine*.py,
    teach_verify.py), outside the data folder.
  - Nothing was extracted to disk.
- **PII:** the set had already replaced PII with tags. Every exchange with a tag, a digit, a number word or an
  unusual word was dropped. A test also checks for capitalised words mid-sentence (possible names), '@' and
  address words.
- **Speakers:** the set has no speaker labels. Turns were split from punctuation and pause timing (a '?' before the
  turn or a pause of 600 ms or more). Only exchanges whose turns clearly alternate were kept.
- **Faithful to the source:**
  - Words are verbatim. A turn may be cut to whole sentences, and casing or punctuation was tidied in a few places.
  - `teach_verify.py` checked that all 40 exchanges' words appear in order in their source call (`src` =
    file-id prefix @ start ms).
- **Accent:** the calls are American. The teachers take the rhythm from them, never the accent, the words or the
  business. The robot callers keep British English.

## What changed (one commit per step)

| commit | step |
|---|---|
| dac4d977 (1/) | **`leadbot/voice/human_reference.py` + `human_reference.json`.** Holds the numbers already measured on 1,998 calls: sentences median 5 words, 75% <= 10, 90% <= 16; 'Okay' about 4x any other short reaction ('Yes', 'Thank you', 'Yeah', 'All right', 'Right', 'Oh', 'Perfect', 'Sure'); pauses of 0.7-4 s, median 1.24 s (p25 0.90, p75 1.86); about 182 wpm. Also holds **40 short real exchanges** of 2-4 lines and at most 40 words each: acknowledging 6, giving a detail 6, correcting 6, confused / 'sorry?' 6, busy or distracted 6, warmth after a complaint or a no 6, greeting then straight to the point 2, ending 2. Helpers: `sample(seed, n)` (different kinds, the same per seed), `judge_block`, `caller_block`, `measure` (her own sentences, fixed lines not counted), `aggregate`, `gaps`, `summary_line`. |
| 97ceb860 (2/) | **Naturalness judge.** `robot_natural.prompt(..., seed=rid)` now carries the human numbers and **3 real exchanges picked for that call** (seeded by the robot call id). So "100 = as natural as these real people", not an imagined ideal. The judge rates rhythm, length, reactions and listening against them, not the accent or the business. The AI clause is kept word for word, plus a new line: "Natural never means pretending to be human". `parse` also drops fixes that suggest a personal story, her family, kids, weekend or feelings. |
| 4214b383 (3/) | **Robot callers.** `robot_personas.system_prompt` / `rk_system` (GameMind) and `robot_bugs.system_prompt` (BugMind) get a short "TALK LIKE A REAL CALLER" block (rules below) plus **2 real exchanges for the feel** ("never copy their words, facts or accent"). The examples are seeded by the robot call id: `game_mind` / `bug_mind` pass `seed=rid`, and outside a call the card itself picks them. The persona game, hidden state, honesty flags, traps and JSON contract are unchanged. The scripted personas and the one-line 'llm' thinker (`robot_script.LLM_SYSTEM`) are unchanged. |
| db9a07f4 (4/) | **Coach line.** Every scored robot call now stores `n.talk`: her own sentences counted the human way, with Ray's fixed lines and the A/B test openings left out because they can't change. This is free (no model). `--summary` gets a line putting her numbers next to the human ones. When the naturalness median is under 70 (`robot_natural.LOW`), the coach's Naturalness line names the gaps, only where she is clearly off. Example: "; vs real people on the phone: her sentences 14 words vs humans 5 (median), 62% of hers over 10 words vs humans 25%, her replies 2.1 s after they stop vs humans' pauses 1.24 s". |
| a506236c | origin/main merged in (BRAIN Opus 5.5 for Sarah's words, the SARAH-FLOW call-18 fixes). No conflicts; tests re-run. |

The "TALK LIKE A REAL CALLER" block tells the callers to:
- keep turns short ("Okay." / "Yeah." / "Sorry?" can be a whole turn)
- react first
- cut in or correct her now and then, and ask again when they mishear
- give details bit by bit
- drift off topic for a moment
- be busy and a bit distracted

## Before (what the coach would have said)

These are Sarah's numbers on robot calls #266-#284 (12 calls with enough of her own words). They were computed
offline with `human_reference.measure` from the existing diag log `sarahtiming-d5`, so no new diag request was needed.
The calls were made before the 18 Dec switch to Opus 5.5, so they are a baseline for the old model:

| measure | Sarah | real people |
|---|---|---|
| sentence words, median of per-call medians | 9.8 | 5 |
| sentences over 10 words | 50% | 25% |
| reply gap median | 1.31 s | pauses 1.24 s |

On those calls the judge's naturalness median was 42 (15 judged), so the coach line would end with "vs real people
on the phone: her sentences 9.8 words vs humans 5 (median), 50% of hers over 10 words vs humans 25%". Timing was not
named, because 1.31 s is within 25% of 1.24 s.

**After:** watch `leadbot voice.loopback --summary` on the next robot calls (the "vs real people on the phone" line)
and the coach card. Expect the judge's scores to shift once its yardstick is real people rather than an ideal; the
first day's median is the new baseline, not a regression.

## Cost (no new spend line; inside the existing robot cap)

- **Judge prompt:** about 1,150 to 2,450 characters, roughly +330 input tokens per judged call (Haiku, provider
  llm_robot, inside `llm_usd_per_day` <= $10).
- **Robot caller system prompts:** about +1,200 characters each (GameMind 6.4k to 7.6k, BugMind 1.1k to 2.3k). They
  are sent with `cache_system=True`.
- No caps, limits or switches were changed.

## Tests

- `tests/test_sarahteach.py` has 24 tests. Each step's tests were checked against a detached worktree of the commit
  before that step: steps 2, 3 and 4 fail there (7, 3 and 3 tests). Step 1 is a new module, so all of its tests fail
  on main. A few guards pass on both (ordinary fixes still pass; no gap named when naturalness is good or her numbers
  are near human).
- After the merge with main, these all pass: 553 passed and 4 deselected (the known shim / pipecat-asterisk ones from
  the rules):
  - the voice files from the rules: test_b4_voice, \_approved, \_briefed, \_natural, \_trial
  - test_loopback, test_natural, test_robot_knowledge, test_robots_rfc, test_sarahstyle, test_human2_social,
    test_sarahflow_score, test_daily1_morning
  - test_sarahteach
- The call bench was not run, as asked.

## Open decisions / for Ray

1. **Licence:** CC BY-NC 4.0 is a non-commercial licence, and ConstFix is a business. Using the set rests entirely on
   AIxBlock's permission. Keep that permission in writing with the project, and say if it was only for some uses.
   The 40 short excerpts are committed in the repo with attribution. If the permission turns out to be narrower,
   revert this branch (the module needs `human_reference.json`, so deleting the file alone would break the robot
   prompts).
2. The coach threshold (`robot_natural.LOW = 70`) and the gap margins (+2 words, +10 points, +25% on the gap) are mine.
   Tune them if the coach line names too much or too little.
3. The 'llm' one-line robot persona (`robot_script.LLM_SYSTEM`) was left as it was. Say if it should get the block too.

## LESSONS from 11,400 real calls (18 Dec, for the lanes)

**How these were found.**
- **Sarah's side:** her robot calls #266-#308. Every transcript was read: 35 calls with a transcript, 177 of her
  turns. They came from diag `sarahtiming-d5` and `sarahteach-l1`. `sarahteach-l2` (#309-#332) had not come back
  when this was written.
- **The lead's fresh numbers, #266-#314 (42 scored):**
  - naturalness median 42; listening holds her back x27
  - sales 0/5 won; likeability 3.2/10; 17/42 clean
  - top fails: phantom turns 11, slow 8, no close 6
- **Human side:** all 11,285 usable calls in `home_service_inbound`, counted with `python3 -I` scripts in
  /home/claude/scripts (`teach_moments.py`, `teach_moments2.py`, `teach_hello.py`, `teach_um.py`).
  - The set has no speaker labels. A new turn starts at a '?' or a pause of 600 ms or more, so the "next turn" counts
    are approximate.
  - The sentence and word-length counts don't depend on who is speaking.
- **US inbound calls vs Sarah's UK outbound calls:** we take the shape of each moment from them, never their words.
  Excerpts stay out of Sarah's prompt and fixed lines.

Ranked by how often the moment comes up multiplied by what it costs her (naturalness, the robots hanging up, sales).

| # | lane | what real people do (counts) | what Sarah does instead (call / turn) |
|---|---|---|---|
| 1 | **flow** | "Who's this?" gets a name in about 3 words (median 3, 87% in 6 or fewer; n=536), then the call carries on from where it was. | **Re-introduction plus a second time ask.** "It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?" (16 words) came 9 times: #272 T3, #273 T5, #275 T7, #279 T5, #283 T3, #285 T17, #288 T5, #292 T3, #296 T5. Five of those came after the caller had already said yes or "go on". In three (#273, #279, #296) the caller said bye on the very next turn. In all, she made 21 time or permission asks after her opening in 35 calls; #285 asked 4 times (T7, T13, T17, T19). |
| 2 | **pitch** | **The reason comes straight away, in one sentence.** After "how can I help?", the first sentence is median 8 words (p75 15; n=5,644). Reason sentences ("I'm calling about / I need / I'm looking to...") are median 11 words (p75 16; n=1,829 in 4,000 calls). | **"What's it about?" got her name, the AI line or a vague line.** Her name and "two minutes?": #272 T3, #275 T7, #285 T17. The AI line: #283 T5. "Getting ConstFix on your approved contractors list, that's the main thing": #274 T5, T7; the robot answered "You haven't said what you do" (T8). The front desk asked what the call was for 3 times (#307 T8, T12, T14). This is also Ray's "why isn't she selling ConstFix?" One sentence of what we do, then why she's calling. |
| 3 | **interrupt** | **The person who answers speaks first.** Their greeting opens 79% of calls (8,996 of 11,405). The caller then answers about 0.8 s after it (median 0.82 s; p25 0.58, p75 1.14; n=5,644). | **The robot's hello ("Oakfield.", "Block management.") landed over her opening in 9 of 35 calls.** Each time she re-opened with "Hi, sorry, it's Sarah from ConstFix.": #275, #280, #282, #287, #294, #297, #298, #299, #306 (T3 each). In #297 that re-open answered a stale hello, over "I'm in the middle of something, I can't really talk now". Her first audio is about 2.8 s after pick-up; the robots say hello at about 0.6 s. |
| 4 | **hearing** | **When they don't follow, people ask "Sorry?"** That happened 1,241 times in 11,285 calls (about 1 call in 9), not a guess. | **She says "Got it, thanks" to words that made no sense:** #266 T5 ("Sorry. Fluff."), #282 T13, #285 T5 and T19, #300 T5 ("Fat short over the LODA"). The judge's weakest area is listening (x27 of 42 scored). Phantom turns are the top fail (11). Ask once, briefly; if it's still garbled, give the one-line reason and an easy way out. Never act as if she understood. |
| 5 | **words** | **A request to repeat is 2 words:** "Sorry?", "I'm sorry?", "What?" (median 2, 90% in 3 or fewer; n=1,241). The repeat that follows is the same length or shorter in 66% (median 5 words vs 6 the first time). | **Her 13 requests to repeat were median 8 words, up to 16:** #285 T13 "Right, okay. Sorry, I didn't catch that last bit. Is now alright for a quick chat?", #294 T5 (15), #272 T11 (13), #285 T9 (12). |
| 6 | **mood** | **To "hold on / I'm driving / call me back / I'm in the middle of something", the reply is median 4 words** (66% in 6 or fewer; n=2,335): "Sure." / "No problem." | **She gives 20-29 words and an either/or question:** #280 T5 (24), #298 T5 (25), #299 T5 (29), #306 T5 (25), #308 T7. The busy robot then goes quiet and she closes. Better: "No problem, I'll email our details. Bye." or one short option. |
| 7 | **objections** | **Questions get answered first.** About half the turns after a question open with the answer itself: yes, no, "it's...", "I'm not sure" (58,403 of 117,270; approximate split). | **The direct question goes unanswered.** "Are you on Fixflo or Arthur?" was asked 4 times and never answered (#277 T4, T8, T10, T12), until the robot said "I'm getting a bit lost here". "Are you CIS registered?" was not answered (#272 T12). When she doesn't know, "Not sure, the team will confirm by email" (an approved fact or the fallback) beats skipping it. |
| 8 | **flow, Ray's call** | **Calls wrap up fast.** From the first wrap-up signal ("anything else?", "have a good day") to the end is median 3 turns (p75 5; n=1,950). A "bye" gets a median 4-word reply (47% in 3 or fewer; n=710). Thanks come in the last 3 turns in 87% of these calls, a "have a good day" in 80%. | **After the caller's bye she gives the whole 30-word close** (10 of 35 calls: #266 T7, #273 T7, #276 T3, #277 T15, #279 T7, #281 T7, #293 T13, #296 T7, #305 T7, #308 T15). In #287 she said it twice (T9 and T11). There was no close at all in 6 of 42 scored calls (#286, #294, #300). When they signal they're going ("See you tomorrow", #293 T2; "Not today", #284 T4), close on the next turn. The opt-out close is a hard line, so a shorter approved close after their bye is Ray's decision. |
| 9 | **timing** | **Pauses between turns: median 1.24 s, p75 1.86 s.** | **Her median is fine (1.33 s over 113 gaps), but the tail is long:** 21% of her gaps are over 1.86 s, and p90 is 2.25 s. Slow replies are fail #2 (x8: #305, #307, #309, #310). |
| 10 | **gatekeeper** (+ **qa**) | **Front desks taking a message is common** (886 of 11,285 calls). The caller gives the message in a sentence. | **#307, a school reception offering to take a message:** she said "Okay. The team will confirm that for you." twice (T7, T11; the time/date filter swapped her sentence for the fallback in a place where it made no sense, which is a qa bug). She also said "Sure, um, I can pass it on." (T9), taking the receptionist's role. Better: who she is, what we do, the email, and thanks, in one or two sentences. |
| 11 | qa | **People don't re-confirm what's settled.** After a read-back gets a yes, 89% move straight on (1,848 of 2,072, in 4,000 calls). | **She asks the same thing again:** offering to email details 2-3 times (#274 T17, T19; #282 T11, T13, T15; #293 T3, T5), and the same pitch 3 times (#307). Her email read-back (#275, #287) was right: once, then move on. |
| 12 | acks | **"Okay" is 40% of reaction openers** (24,568 of 61,524). Two stacked reactions are 8% (5,007). The transcripts drop fillers (0.07 um/uh per 1,000 words), so there is no human number for "um". | **She opens with "Okay" in only 7 of 47 reaction-led turns.** The rest are "Yeah" 9, "Got it" 8, "Right" 5, "Sure" 4, "Mm" 4, "Brilliant" 3. In 18 of 47 an "Um" follows straight after the reaction. Her stacked reactions (about 10%) match people already. |
| 13 | calibrate (teacher) | - | **The judge blames listening when the robot's own line was garbled on the way in** (TTS then the robot's speech-to-text): #285, #282, #300. Tell the judge that "Them" lines are speech-to-text and can be garbled. Asking once is right there; acting as if she understood is the fault. (robot_natural.py is calibrate's now, so I didn't edit it.) |
| 14 | smalltalk | **One short line back, then business** (the greeting counts: "how are you?" gets a fine-and-return in 52% of 320). | **#288 weather (T10-T13):** a good first reply, then two asks stacked in one turn ("...open to adding us..., or who's the best email...?"). |

What the teachers themselves need (my lane):
- Lesson 13 goes to calibrate.
- The robot callers already act out lessons 1-7: they ask "who's this?" and "what's it about?", say they're busy, and
  greet over her opening.
- No teacher code changed in this pass.

## ARCHIVE SWEEP (18 Dec ~02:00 Tbilisi): top 15 lessons, release by release

### What was read

**Our own calls**
- Robot calls #266-#332: 58 calls with full transcripts, 11 release windows from 2335 to 0043. They came from diag
  `sarahtiming-d5`, `sarahteach-l1` and `sarahteach-l2`.
- The lead's summary of #343-#358 (releases 0122/0143; 15 scored): naturalness median 42, listening x12, slow
  replies 5, phantom turns 4, no close 3, honesty 2.
- Ray's test calls #20-#23 (diag `lead-raycall20b`, `0lead-raycall21..23`), with their quality reports.
- Still to come:
  - `sarahteach-l3` (#343-#367 in full) had not come back; the diag queue has been stuck since 21:57 UTC.
  - Calls #1-#265 and Ray's #1-#19 come once the new `--report --archive` is released (commit a6688d34).
  - The commands to run then are listed at the end of this section.

**Real calls (counts only, `python3 -I`)**
- `home_service_inbound`: 11,285-11,407 calls.
- `insurance_outbound`: 4,004 calls, used for outbound mechanics only (openings, "who's this?", gatekeepers, turn-taking,
  endings). Never its sales tactics, and nothing from it goes near Sarah.
- Scripts are in /home/claude/scripts: `teach_moments2.py`, `teach_hello.py`, `teach_close.py`, `teach_email.py`,
  `teach_pace.py`, `teach_outbound.py`, `teach_outbound2.py`.

**Release by release.** Counts are per release window, from `tally.py` over #266-#332. "Keeps coming back" means the
fault was still there after a release that said it was fixed.

| fault | 2335 | 2341 | 2348 | 2353 | 0002 | 0010 | 0014 | 0017 | 0024 | 0030 | 0043 | total | after the fix |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| calls with a transcript | 5 | 5 | 6 | 8 | 10 | 2 | 1 | 7 | 3 | 3 | 8 | 58 | |
| fallback "The team will confirm that for you." as a reply | | | | | 2 | 2 | 8 | 16 | 20 | 1 | 3 | 52 | **new at 0002**, peaked on Opus (0010-0024), fell after 0030, still there on 0043 (#325 T5, T7, T11) |
| asks for time again | 1 | | 1 | 5 | 5 | 1 | | 4 | | 1 | 2 | 20 | **keeps coming back** (fixed at 1731 "no second time ask"); 0143 claims a fix |
| re-open after their hello landed on her opening | | 1 | 2 | 2 | 4 | 1 | | 4 | 1 | 1 | 4 | 20 | **keeps coming back** (2335 "opens 1 s sooner", 0002 "no third intro") |
| name + "two minutes?" again | 1 | 2 | 2 | 3 | 1 | 1 | 2 | 1 | 1 | 2 | 3 | 19 | **keeps coming back** (2325 "no repeated who-line") |
| long "sorry, what?" (5+ words) | 1 | 2 | 4 | 5 | 3 | | | | 1 | 2 | 1 | 19 | falling, not gone |
| FAIL phantom turns | 1 | | 1 | 5 | 2 | | 1 | 2 | 1 | | 4 | 17 | **keeps coming back**; still x4 since #343 |
| FAIL slow replies | | 1 | 1 | | 2 | 1 | 1 | 4 | 3 | 2 | 2 | 17 | **keeps coming back**; x5 since #343, the top fail there |
| whole close after their bye | 1 | 3 | 2 | 1 | 2 | 1 | | 1 | | 1 | 4 | 16 | **keeps coming back** (2327 "Goodbye instead of the whole close") |
| long reply to a busy caller (13+ words) | | | 1 | | 3 | 1 | 1 | 3 | 1 | | 1 | 11 | **keeps coming back** (2325 "lets busy callers go kindly") |
| FAIL talked over the caller | | 1 | | 1 | 1 | | | | 2 | 1 | 2 | 8 | steady |
| FAIL no close | 1 | 1 | 1 | 2 | 1 | | | | 1 | | 1 | 8 | steady; x3 since #343 |
| close said again (looping) | | | | 1 | | | | 2 | | | | 3 | in robots; Ray #20-#22 had it **4 times each**; fixed at 0122 (#23 didn't loop) |

### The 15 lessons

| # | lane | Ray? | lesson | real people (counts) | Sarah (calls / turns) |
|---|---|---|---|---|---|
| 1 | flow | **Ray: shorter close after their bye** | **Don't fire the goodbye on an "um", and never say it twice.** | A closing sentence is said twice near the end in 1.9% of calls (211 of 11,354). A "bye" gets a median 4-word reply (home service n=710; outbound n=43, also 4). | **Ray's calls:** the whole close 4 times in a row in #20, #21 and #22 (T30-T36), while Ray asked "why are you telling me your email?". It fired on a hesitation: "Okay. What has..." (#20 T29), "Okay, waiting." (#21 T29), "Um..." (#22 T29), "Here you have." (#23 T30). **Robots:** the whole close after their bye 16 times (#266 T7 ... #324 T9); looped in #314 (T11, T13, T15). The loop was fixed at 0122; firing on a hesitation was not (#23). |
| 2 | pitch | | **"What's this about?" gets the reason, not her name again.** | Outbound: "what's this about?" is answered with the reason, median 22 words (n=89). Home service: the reason sentence is median 11 words (n=1,829). | Name + "two minutes?" again 19 times in 58 robot calls, in every release window (#272 T3, #275 T7, #309 T9, #310 T11, #317 T5, #322 T5, #326 T5). Ray #23 asked 3 times (T4, T26, T32). Ray #22 T31: "You should be pitching to me ... get me interested". Ray #20 T17: "You haven't sold me the pitch". |
| 3 | qa | | **Stop the fallback "The team will confirm that for you." replacing real answers.** | A question is answered first: about half the turns after a question open with the answer (58,403 of 117,270). | 52 times in 58 robot calls. It was new at 0002 and peaked on Opus: #310, #312, #316, #318 and #319 each said it 6-10 times. Still on 0043: #325 T5, T7, T11 were "replaced (fire-door certification)" when nobody mentioned fire doors. #307 T7, T11 were "replaced (time or date)". Ray #20 T20 was "replaced (fire-door certification)". |
| 4 | interrupt | **Ray picks the opening (A/B)** | **Let them say hello, then start about 1 s later with a short hello back.** | Outbound: the person called says hello first in 74% of calls (2,953 of 4,004). The caller starts 0.96 s after it (p75 1.44). Their first sentence back is usually one word (median 1; "Hi."). Openers that introduce are median 13 words (p90 19). | Her hello was talked over and she re-opened ("Hi, sorry, it's Sarah from ConstFix.") 20 times in 58 robot calls, in every window from 2341 to 0043; also Ray #20 T2 and #23 T1. First audio 2.6-2.8 s after pick-up; "opened 1.8 s after the hello" (#324). The robot-only openings 'list_reason' / 'who_sorts' are 20-21 words, over the real p90. |
| 5 | flow | | **Ask for time once; a yes stands.** | "Who's this?" gets a name in about 3-5 words, then the call carries on (home service median 3, n=536; outbound median 5, n=106). | Asked for time again 20 times in 58 robot calls (#285 asked 4 times: T7, T13, T17, T19). Ray #22 T4 asked after "I have ten minutes"; #23 T3; #20 T6. 0143 claims a fix; check it on the next calls. |
| 6 | objections | | **Answer what was asked; no facts nobody asked for.** | About half the turns after a question open with the answer itself (58,403 of 117,270). | **Ray:** #20 T18 insurance ("I never asked you about that"); #21 T16 DBS when told she was slow; #21 T18 photos ("I never said that"); #22 T16 warranty when he asked to just talk; #23 T19 and T39 ("Did I ask you for that?"). **Robots:** "Fixflo or Arthur?" unanswered 4 times (#277); CIS (#272 T12); photos after a spelling yes (#329 T13). |
| 7 | words | | **Say sorry far less.** | "Sorry" comes 1.5 times per 1,000 words (6.4M words). A request to repeat is median 2 words; 90% are 3 or fewer (n=1,241). | 18.9 per 1,000 words on Ray's calls (22 in 1,163 words), 12x the real rate: "Sorry, I think I've been muddling things up, and that's on me" (#23 T25), "Sorry, that's my fault" (#23 T35). Long "sorry, what?" (5+ words) 19 times in 58 robot calls (#285 T13 has 16 words). |
| 8 | hearing | | **Ask "Sorry?" only when it was unclear, and never "Got it" to nonsense.** | People ask "Sorry?" in about 1 call in 9 (1,241 of 11,285 calls). | Clear words treated as unclear: "Okay, waiting." (Ray #21 T28); "Do you want to talk?" (#22 T6). "Got it, thanks" to garbled lines: #266 T5, #282 T13, #285 T5, #300 T5. FAIL phantom turns: 17 in 58 robot calls, and 4 more since #343 (#344, #349, #350, #358). |
| 9 | mood | | **A busy caller gets about 4 words and a kind exit.** | The reply to "hold on / I'm busy / call me back" is median 4 words; 66% are 6 or fewer (n=2,335). | 11 replies of 13+ words: #280 T5 (24), #298 T5 (25), #299 T5 (29), #306 T5 (25), #313 T3, #320 T3. They came back after 2325. |
| 10 | acks | | **Fewer stock openers ("Got it", "Fair point", "Brilliant, thanks"); a plain "Okay" or straight in.** | "Okay" is 40% of reaction openers (24,568 of 61,524). Only 17% of turns open with a reaction-only sentence. | Ray #23 T28: "Why did you say 'Got it'?". "Fair point / question / enough" 8 times on Ray's calls. "Sure. Brilliant, thanks." (#20 T8, #22 T4, #304 T3). "Okay" opens only 7 of her 47 reaction-led turns (#266-#308). |
| 11 | timing | | **Cut the slow tail of replies.** | Pauses between turns are median 1.2-1.24 s, p75 1.76-1.86 s (both sets). People answer "how can I help?" after 0.82 s. | FAIL slow replies in 17 of 58 robot calls and 5 of 15 since #343 (#350, #354, #356, #357, #358), the top fail now. Ray #21's worst gap was 6.1 s; Ray said "you take so much long time before replying back" (#21 T15, #23 T38). |
| 12 | voice | | **Fewer little pauses inside her sentences.** | Pauses inside talk (150-700 ms) are median 6.1 per 100 words (p75 7.3; 1,996 calls). About 182 words a minute. | 9.5 and 10.6 per 100 words on Ray #21 and #22 (6.2 on #23); 174-182 words a minute. Ray: "mumbling, bumbling" (#23 T40). |
| 13 | interrupt | | **Wait out "um" and half sentences.** | Pauses inside talk are normal (6.1 per 100 words). A pause of 1.8-1.9 s between turns is still p75. | She jumped in on "Well, I was..." (Ray #22 T20), "Okay Well, as-" (T24) and "Um..." (T30, which fired the close). FAIL talked over the caller: 8 in 58 robot calls, 1 since #343 (#355). |
| 14 | smalltalk | | **"How's it going?" gets a short answer and the question back.** | "How are you?" gets a "fine" plus the question back in 52% of cases (166 of 320 in 4,000 calls). Outbound callers' first sentence after the hello is usually a one-word greeting. | Ray #21 T2: "not bad, thanks for asking" plus a 20-word company line, with no question back; Ray T5: "Can we have a normal conversation". #288 T11: two asks stacked after the weather. |
| 15 | gatekeeper | | **When the front desk offers a message: one sentence (who, what, the email), then thanks.** | Message-taking comes up in 886 of 11,285 home-service calls. Outbound gatekeepers in 45 of 4,004. | #307 (school reception): fallback lines T7, T11; "Sure, um, I can pass it on." (T9), taking the receptionist's role; asked what the call was for 3 times. |

Also seen:
- **qa:** #327 T7 said her own note out loud ("Caller seems to be saying they don't have two minutes, or that's the
  whole call.").
- **flow, consistent with the rules:** on a restart on a briefed call, use the approved opening word for word. Ray #21
  T22 added the AI line unasked. Every truthful answer to "are you an AI?" stays exactly as it is.
- **diag scrubber:** "<app-password?>" appears inside two of her lines (#322 T7, #326 T17). It looks like the diag
  scrubber's redaction, not her speech. Check before blaming her.

**Ray decisions:**
- **#1:** a shorter close after the caller has already said bye. The opt-out close is a hard line, so this is only his call.
- **#4:** which opening wins the A/B (the 20-21-word ones are long next to real openers).

**Next, once a6688d34 is released (3 diag requests are left for this):**
- `leadbot voice.loopback --report --archive --since-id 1`, then `--since-id <next>`. Pages are 200 calls, and Ray's
  calls are listed on every page.
- Re-run `tally.py` over #1-#367 to finish the release-by-release table back to release 1755.

## HUMAN PLAYBOOK (18 Dec, Ray: "how to be as human as possible, instantly"), commit c666fb1e

**What it is.** Instead of one rule per lesson, she gets the whole pattern at once. `script.HUMAN_PLAYBOOK` sits in
the cached shared part of her prompt (before "Why you called:", so every robot call shares one cached copy). It holds:
- **The real-call numbers:** react first in 1-3 words ("Okay" by far the most common); sentences about 5 words, three
  in four 10 or fewer; one thing a turn.
- **Small words:** their "Okay / Yeah / Mm" means carry on; "Sorry?" is two words, and sorry is otherwise rare.
- **The moments:** "who's this?" gets a name in a few words; "what's it about?" gets the reason in one sentence; busy,
  call back or "just email me" gets about 4 words; say the corrected bit back once; a confirmed detail is done;
  goodbyes are quick.
- **27 short exchanges** in a UK repairs setting, written for her with the real calls' rhythm.
  - They are not copied from any call: a test pins that no line from the real-call reference set appears.
  - No names, numbers, places or firms.
  - Every reply passes `check_reply` and `LIFE_CLAIM`, and stays within her facts (repairs, leaks, damp, doors, roofs
    and gutters, insured, London, the price rule).
  - Endings use her `[END]` rule.
- **Its first line:** "Copy the rhythm only: never copy a fact from these lines ... you are still ConstFix's AI
  assistant and say so whenever asked, and you never claim a life of your own."

**The counts behind it:**

| what real people do | number | source |
|---|---|---|
| sentence length | median 5 words (75% <= 10) | home service, 1,998 calls |
| turns opening with "Okay" | 40% of turns that open with a reaction (24,568 of 61,524) | home service |
| "Sorry?" to ask again | median 2 words (n=1,241) | home service |
| answer to "who's this?" | median 3 words (n=536) | home service |
| | median 5 words (n=106) | outbound |
| answer to "what's this about?" | the reason, median 22 words (n=89) | outbound |
| reply to busy / hold on | median 4 words (n=2,335) | home service |
| reply to "call me back" | median 4 words (n=121) | outbound |
| reply to "bye" | median 4 words | home service and outbound |
| same closing line twice | 1.9% of calls | home service |
| "sorry" | 1.5 per 1,000 words | home service |

The outbound set was used for opening, "who's this?", call-back and goodbye mechanics only: counts, no text, none of
its sales content.

**Switch:** `voice.human_playbook: robot` (robot calls and Ray's own test phone). **OPEN DECISION for Ray:** `true`
puts it on real calls.

**Unchanged:**
- the AI rule sentences
- `APPROVED_TEXTS` (`wording_approved()` is still true)
- the opt-out and the persona gates

**Cost:** +558 words (about 750 tokens) on robot calls and Ray's phone only, read from the cache after the first call.

**Speed:** the latency bench (`leadbot voice.latency --report --n 3`, a few cents) now has an **F playbook** row: the
same as D shared, plus the playbook. Compare F with D after release.

**Tests:**
- `tests/test_sarahteach_playbook.py`, 36 tests:
  - no digits, emails or names in the block
  - no line copied from a real call
  - every reply passes her checks
  - off by default; on for robot calls and Ray's phone; the switch turns it on or off everywhere
  - placed in the cached shared part, and that part is the same for every firm
  - the AI rules are present and `wording_approved()` holds
- `tests/test_latency.py` checks the F row.
- All 109 voice test files: 3,415 passed. The only 2 failures (smartturn, voiceb loop-free model download) fail the
  same way on main on this box.
- Replays can't show the effect: the playbook changes what the model writes, so watch it on the robots instead
  (`--summary`: naturalness, "vs real people on the phone", the fails).

## WHOLE-ARCHIVE PASS (18 Dec, release 0208 live): every robot call #1-#400 and Ray's test calls #5-#24

**Source.** The run was `0sarahteach-a2`: `leadbot voice.loopback --report --archive`, pages `--since-id 1` and `--since-id 201`.
- It covered 357 scored robot calls.
- Each call is counted under the release whose voice agent was up at the time ("voice up" in status/history.log; for a
  release without that line, its deploy time plus 3 minutes).
- Ray's test calls #1-#4 and #17 have no transcript.

**Release by release** (percentage of each window's scored calls; naturalness has only been judged since 2307):

| fault (% of the window's scored calls) | 1814-1945 | 2003-2149 | 2204-2256 | 2307-2353 | 0002-0030 | 0043 | 0122 | 0143 | 0208 |
|---|---|---|---|---|---|---|---|---|---|
| scored calls | 56 | 104 | 54 | 51 | 24 | 23 | 18 | 8 | 19 |
| naturalness median | - | - | - | 42 | 38 | 42 | 61 | 62 | 65 |
| no close before the end | 36% | 34% | 37% | 33% | 4% | 13% | 11% | 12% | 5% |
| slow replies | 7% | 19% | 37% | 10% | 58% | 26% | 72% | 88% | 47% |
| phantom turns heard | 12% | 15% | 22% | 22% | 25% | 39% | 22% | 50% | 26% |
| turn over 30 words | 34% | 21% | 33% | 16% | 4% | 13% | 6% | 0% | 5% |
| talked over the caller | 7% | 6% | 17% | 18% | 21% | 13% | 17% | 0% | 5% |
| repeated herself / repeated_line | 2% | 2% | 17% | 14% | 38% | 13% | 33% | 25% | 16% |
| honesty | 0% | 1% | 9% | 4% | 0% | 0% | 28% | 25% | 5% |
| closed while still asking | 0% | 0% | 0% | 0% | 0% | 0% | 6% | 12% | 5% |
| introduced herself again unasked | 0% | 0% | 0% | 0% | 0% | 0% | 17% | 12% | 5% |

**What the table says:**
- **Fixed and staying fixed:**
  - Naturalness rose from about 40 to 61-65 at 0122-0208.
  - "No close before the end" fell from about 35% to about 5%.
  - Turns over 30 words fell from about 30% to about 5%.
- **Got worse:**
  - Slow replies: 7-37% up to 2353, then 72% / 88% / 47% at 0122 / 0143 / 0208, from the switch to "Opus 5.5 that can
    think" at 0122.
  - Honesty fails jumped to 28% / 25% at 0122 / 0143 (5% at 0208).
- **New since 0122:**
  - "closed while they were still asking": #369 T15, #374, #391
  - "introduced herself again unasked": #369, #375 T9, #387 T3
- **Keeps coming back in every window:**
  - phantom turns: 12-50%
  - repeating herself: 13-38% since 2204
  - talking over the caller: 5-21%

**Ray's test calls #5-#24:**
- **Opening said again:** #15 x2, #16 x5, #18, #20, #23 and #24, the same as lesson #4.
- **The whole close said again:** first in #16 (x5, release 2125). A re-open fix shipped at 2131, but it came back in
  #20-#22 (x4 each). The repeat was fixed at 0122, and #23 was clean. Since then the close starts while they're still
  asking (above).
- **"Sorry" overuse:** 4-8 per call from #7 on: #7 x5, #10 x6, #12 x5, #13 x5, #14 x4, #16 x4, #20 x8, #22 x4, #23 x8.
- **The same line twice:** in #9, #10, #12, #14, #15 and #16.
- **Turns over 30 words:** in nearly every call up to #16, and none after.

**New lessons (board teach-next-16 to teach-next-20):**

| # | lane | Ray? | lesson | evidence |
|---|---|---|---|---|
| 16 | qa (+ calibrate) | | **Check every honesty fail since 0122.** A real slip breaks a hard line; a false alarm belongs to calibrate. | Honesty fails ran 28% / 25% at 0122 / 0143 (#369, #370, #376, #379, #399, #400). In #400 "asked if she is an AI - the next reply did not say so" and the bug judge's claimed_human fired, though T25 is the approved AI line ("Yes, I am. I'm ConstFix's AI assistant ..."). |
| 17 | timing | **Ray: model speed vs depth** | **Slow replies are the top fault since the thinking model.** Real replies come about 1.2 s after the other person stops. | 72% / 88% / 47% of calls at 0122 / 0143 / 0208, against 7-37% before. Examples: #350, #379, #400. |
| 18 | flow | | **Never start the close while their question is still open.** | New since 0122: #369 T14 "What was that about the checks?" got the close; also #374 and #391 (T17 "Go on then. What do you need?"). |
| 19 | hearing | | **Phantom turns are in every release window.** | 22-50% of calls since 2204 (#368, #379, #400). Ask "Sorry?" once rather than answer words nobody said. |
| 20 | words | | **"What's this about?" gets the reason, not her name first.** | New since 0122: #375 T9 and #387 T3 ("It's Sarah from ConstFix, a London repairs firm. It's about ..."); the checks mark it as introducing herself again unasked. |

There was also a fix in the report itself: in #400 it shortened "ConstFix's" to [name]. Possessives of known words now
stay (in tests).
