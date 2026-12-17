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
