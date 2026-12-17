# SARAH-CALIBRATE (18 Dec 2026, wip/sarahcalibrate)

Goal (Ray): "naturalness 100" should mean as natural as a skilled human caller. That only holds if real people
score about 90-100 on the judge and the same call gets about the same score twice. I own `leadbot/voice/robot_natural.py`.
TEACH owns human_reference and the robot callers. QA owns the other scorer checks (loopback_score was not touched).

**Hard lines are unchanged.** Nothing here touches Sarah's prompt, her fixed lines (APPROVED_TEXTS / RAY_PROMPT,
APPROVED_SHA), the unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates, the opt-out close, the voice or
any limit. Only the judge and the coach line changed. The judge's AI clause is kept word for word: honesty about
being an AI is never a fault, and hiding it is never more natural. Advice to act human or give her a life is still
dropped. No reference line goes near Sarah's prompt.

## Calibration (lesson 1): the numbers

`leadbot voice.robot_natural --report --calibrate 20` was run once via diag as `0sarahcalibrate-cal1` on release 0043,
judge claude-haiku-5-5, prompt cal-4.

| | result |
|---|---|
| **real people** (20 short real exchanges from human_reference.json, speaker A in Sarah's place) | **median 58**, p10 38, p25 42, p75 62, p90 62, range 22-72 (18 scored, 2 unreadable) |
| Sarah's robot calls (#317-#326, same judge) | median 22 now (26 stored) |
| **drift** (same call, same prompt, scored twice) | \|difference\| **median 0**, p90 0, max 16; 1 of 7 moved 10+ |
| prompt change teach-1 -> cal-4 vs the stored scores | +1 on average (8 calls) |
| unreadable answers | 4 of 40 (no score) |
| **cost** | **$0.0744 for 40 judge calls** (llm_robot, inside the robot day budget) |

What it showed:
- The scale's top was out of reach. A real person scored 58, so "100" could not be reached by talking like people.
- The judge marked real people down for sales-ideal habits, not for sounding unnatural:
  - con-6 (22): "restate briefly and lead back to the business"
  - cor-5 (38): "acknowledge what they said before moving on"
  - end-2 (42): "a warmer, shorter line"
- Drift was not the problem: the judge is near-deterministic on the same prompt.
- About 10% of answers were lost as unreadable, most likely cut off mid-fix at max_tokens 160.

## What changed (one commit per lesson)

| commit | lesson |
|---|---|
| 88c6c426 (+ b84e4e78) | **1/ calibration report.** `--report --calibrate N` (N <= 20, capped in code and in the diag allowlist 1-20). Runs the judge with its own model on N real exchanges (one of every kind first; the judged exchange is never one of the prompt's 3 examples) and at most N judge calls on recent judged robot calls. A call first scored by the current prompt is re-scored once. A call scored by an older prompt is scored twice, so drift is the judge's own noise, and the prompt change's shift is printed separately. Output: human median/spread, drift, cost. Stored in the robot DB (kv `voice.natural.calibration`), so `--report` alone reprints it for free. Allows one run per judge version per 12 h. Refuses if the robot day budget can't take it. Stops after 3 model errors, and a failed run doesn't lock. Every live score is now stamped with the prompt version (`n.natural.v`). `loopback._natural` uses `rn.SYSTEM`. The allowlist line is in deploy/updater/core.py. |
| 251ef6e1 | **3/ coach line in plain words.** The coach's Naturalness line puts her median next to real people's median on the same judge (from the stored calibration). Then, for the top 2 areas, it says what real people do and what she does instead, with her measured numbers next to theirs where the robots measure them. Example: "What keeps her 51 points below real people: 1) listening (12 calls): real people answer what was just said and ask again when they miss something; she answers what she thought she heard or goes back to her script. 2) timing ...". SARAH-TEACH's other measured gaps are kept at the end. |
| b54215b8 | **4/ biggest blind spot: the judge only read Sarah's own transcript,** where the caller's words are what she HEARD. On #285, "Hello? Sorry, who's that?" reached the judge as "either. Sorry.". The judge now also gets what the caller actually said: the robot's own lines, in order. These are passed to the judge only and never stored. It is told to judge her as the caller heard her. It also gets three numbers it lacked: noise heard vs noise answered (it was told "10 replies to noise" when she answered 7), caller lines she never heard, and her longest unbroken stretch. Calibration re-scores see the same view. |
| 9b2b8a49 | **5/ (lead, Teacher's #13: #285, #282, #300).** The judge is told the 'Them' lines are speech-to-text. Asking once when a line makes no sense is good listening and never a fault. Pretending to understand is the fault (answering garbled words as if they made sense, or carrying on with the script), and so is asking again and again. |
| dab367da | **2/ the scale, from the calibration.** The real exchanges in the prompt score 95. The judge starts at 95 and takes fixed points off only for faults it can point to: pretending to understand / answering what nobody said -15, passing over a question -10, the same line again -10, monologue / list / 30+ word turn -8, scripted wording -5, no reaction to mood -5, slow replies / talk-over / answering noise -5 per kind, no or long goodbye -5. What it marked real people down for is now named as never a fault (one-word turns, 'Okay', asking once, not restating, not steering to the business, plain wording, short goodbyes). A call too short to show a fault scores 90+. "strict" was dropped from the prompt and SYSTEM. A cut-off answer keeps its score and area (its half-written fix is dropped). Drift was ~0, so there is no median-of-2 and no extra spend. Judge version cal-6. |

| (lesson 6) | **6/ (the lead) Ray's own test calls on the same judge.** `leadbot voice.robot_natural --report --score-test-calls N` (N <= 10, capped in code and in the allowlist 1-10). The board can show a real-phone naturalness number next to the robot one. It is read-only on voice_calls in the live database: `test=1`, done, both sides talked, robot tokens left out. It judges the newest calls this judge version hasn't scored, with the real call's own numbers (first words, reply gaps). There is no robot record, so there is no caller's-real-words block, and the speech-to-text clause applies. Scores are kept in the robot database (kv `voice.natural.test_calls`, per judge version), so each call is judged once per version. Each call's score and top fault are printed, then the median, the robot median on the same judge (free, from stamped scores) and the real-people calibration median. It runs inside the robot day budget at ~$0.002 a call (approved). `--report` alone reprints the stored scores for free. |

| (lesson 7) | **7/ (the lead) Ray's test calls score themselves; no names stored.** After each call to Ray's test phone ends (`agent.closed()`, after every metric is stored; a small separate `judge_test_call()`), `robot_natural.after_call` runs the cal-6 judge on that one call, using the call's own timing. The checks run on the call's lane after the call is over, and the model call runs in a background thread, so it never waits on the call's path and never raises. It needs: switch `voice.score_test_calls` (default true); Ray's test phone only (the consent row's 'test' line or the Settings number; never a firm, never a robot); both sides talked; not already scored by this judge. Its own day cap is `voice.score_test_calls_usd_per_day` ($1), counted on note `voice_robot_natural_test#...`, inside the robot day budget (`llm_robot`, $10). The score and top fault are stored with the others (kv `voice.natural.test_calls`). `--report` prints a board line: `board: ray_natural=<median of the newest 10> ray_calls=<n>`. **Names:** every fault is cleaned before it is stored (`clean_fault`) - robot calls, test calls and calibration alike. Masked: known clients (facts.MAY_NAME_CLIENTS), the firm on the call, names said on the call (a capitalised word mid-sentence, a 1-2 word answer that isn't a common word: 'Urang.', 'oakfield.'), and any other capitalised word that doesn't start a sentence, unless it's a plain word on the safe list -> `[name]`. Faults stored before this (Ray's #19 named an excluded client, #13 a firm) are cleaned when read and rewritten on the next run. |

| (lesson 8) | **8/ (the lead) said twice, word for word - a hard count.** This is Ray's #1 fault tonight: #20-#22 scored 8-12 because she said the email line again word for word. `robot_natural.said_twice`: any sentence of hers of 5+ words said again verbatim anywhere in the same call, ignoring case, v4 tags and the end mark; each extra time counts 1. Fixed lines count too, because Ray hears them twice all the same. It is free (no model). Robot calls store `n.said_twice` (and the top repeated sentence, cleaned of names) for every scored call. `voice.loopback --summary` gets a line: "said twice word for word (a sentence of 5+ words, same call): X of N calls, Y repeats; worst: #id xk '...'". Ray's test calls carry it per call (stored when judged; `--report` recounts it from the calls for free). It is not QA's `repeated` check (fuzzy, within a turn or two turns running), which missed the email line said again two turns later. Email addresses in stored text are now masked whole, except sales@constfix.co.uk. |

Judge versions: teach-1 (SARAH-TEACH), cal-4 (lesson 4, released in 0043), cal-5 (lesson 5), cal-6 (lesson 2).

## After

The second approved run (`0sarahcalibrate-cal2`) was on release 0122, prompt cal-6, the same judge model and the same 20 exchanges:

| | before (cal-4) | **after (cal-6)** |
|---|---|---|
| real people, median | 58 | **90** |
| real people, spread | p10 38, p90 62, range 22-72 | p10 85, p25 88, p75 92, p90 92, range 72-95 |
| real people scored | 18 of 20 | 20 of 20 |
| Sarah's robot calls (#318-#327), median | 22 | 58 |
| drift (same call and prompt scored twice) | median 0, max 16 | median 4, max 6; 0 of 9 moved 10+ |
| unreadable answers | 4 of 40 | 1 of 40 |
| cost | $0.0744 | $0.0913 |

What this means:
- Real people now land at 90 (85-92 for most). "100 = as natural as real people" can now be reached.
- On the same ten robot calls, the new ruler gives Sarah +20 on average against their stored scores. So the gap to real people is about **32 points** (58 vs 90), not "she is at 22-42".
- Drift stays small.
- **Board:** the bar's jump at 0122 is the ruler changing, not Sarah improving. The lead was asked to mark a new baseline there.
- The lowest humans:
  - con-6 (72): a customer saying "My dog." then explaining. They are judged in Sarah's place, where the line reads oddly.
  - war-2 (75): a short sympathy line with nothing asked.

Total calibration spend: $0.1657 for 80 judge calls, two runs, both approved.

**Ray's real test calls (lesson 6)** were scored in `0sarahcalibrate-ray1` on release 0208, prompt cal-6, the 10 newest
(#13-#23): **median 51** (p10 12, range 8-84). The lead had me write it to board/sarah as `ray_natural` 51 and
`ray_calls` 10.

| comparison, same judge | median |
|---|---|
| real people | 90 |
| robot calls (22 scored) | 61 |
| Ray's real calls | 51 |

Ray's newest calls:

| call | score | top fault |
|---|---|---|
| #20 | 8 | repeating herself |
| #21 | 12 | repeating herself (the email line said again word for word) |
| #22 | 12 | repeating herself (the email line again, plus his question about why he should email not answered) |
| #23 | 40 | listening (repeating 'Got it' and restarting the pitch instead of answering) |

The older calls scored 33-84. The main pattern is the email line said again word for word, with Ray's question left
unanswered. 6 older test calls are not scored yet. Cost: $0.0266 for 10 judge calls. Two of the judge's fixes quote a
firm name from the call. They are in the diag log; keep them out of anything lead-facing.

## Cost

- **Calibration:** $0.0744 (cal-4) + $0.0913 (cal-6, approved by the lead) = $0.1657 for 80 judge calls (llm_robot, inside the robot day budget).
- **Ray's test calls:** $0.0266 for 10 judge calls (approved).
- **Judge prompt:** cal-6 is ~1,100 characters longer than cal-5 (~+280 tokens), plus the caller's real lines (lesson 4, a few hundred characters). That is roughly +$0.0003-0.0005 per judged robot call on Haiku, inside `llm_usd_per_day` <= $10. No caps, limits or switches were changed.

## Tests

- **tests/test_natural.py:** 36 collected (17 new test functions: calibration, allowlist, coach line, line view, garbled lines, anchored scale, cut-off answers). Each lesson's tests were run against a detached worktree of the commit before it and fail there (lesson 3: 5 failed, lesson 4: 3, lesson 2: 3; lessons 1 and 5 are new functions or clauses).
- **tests/test_sarahteach.py:** one coach assert updated to the new wording. Its pins on the reference block, the 3 examples, the AI clause and dropped human-life fixes all still pass.
- **tests/test_loopback.py.**
- 160 passed together after the last merge of origin/main.

## Open decisions / for Ray

1. **The board's 0-100 bar jumped at release 0122 (cal-6).** The ruler changed, not Sarah: the same calls score +20 on average. Mark a new baseline there. Now: real people 90 vs Sarah 58 on the same judge.
2. **The rubric's point values** (-15 / -10 / -8 / -5) and the anchor (real exchanges = 95) are mine. Real people landed at 90 (85-92), so they look right. Re-run `--calibrate 20` (~$0.09) after any prompt change: a new version is allowed one run per 12 h.
3. **Who stands in Sarah's place in the calibration.** Speaker A of each real exchange is put in Sarah's place. In some exchanges A is the customer, not the business. Both are real people, so both should score as natural. The exchanges are 2-4 lines, which is easier than a full call, so the human median is an upper bound for a full human call.
4. **`voice.score_test_calls`** is ON by default, as the lead asked, for Ray's test phone only. It costs ~$0.003 a call, capped at $1 a day, inside the existing robot budget (`llm_robot`, no new budget line). Set it to false to stop.
5. **`robot_natural.LOW = 70`** (the coach threshold for naming the measured gaps) is unchanged. On the new scale 70 still means "good but with some stiff moments".
