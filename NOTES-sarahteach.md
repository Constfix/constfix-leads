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
