# NOTES - BRAIN (wip/sarahbrain), 18 Dec 2026

Ray's decision (02:23 Tbilisi): Haiku stays Sarah's live model (Opus 5.5 live was +1 s a reply and 4x cost, tried
21:30-22:10 UTC). Opus 5.5 works only where nobody is waiting:

1. **PREP**: a short brief for each firm, written by Opus before she is connected, carried by the live Haiku prompt.
2. **COACH**: after each call Opus reviews it. Its behaviour notes go into her next calls' prompts; its lessons go to
   the agents (the report).

Ray approved this Opus spend (about $600-800 a month on the Claude API in total). It is behind switches, with a
daily cap.

## What changed

**New: `leadbot/voice/brain.py`.** It is the only module with logic. Every hook calls into it and none of them can
raise.

### PREP
- **The brief, `prep_brief`.** Opus gets the firm's non-personal fields only: company name, what they do, firm
  type, and for live calls the area / segment / type / angle from our `firms` data. It also gets researched notes
  on that kind of firm from `robot_knowledge.yaml`: needs, pressures, usual pushbacks and questions. It never gets
  the robot's hidden concerns.
- **What Opus never sees.** The call list's `who` (a contact name, under NDA), the number and emails never reach
  Opus. As a second guard, the `who` words are also stripped out of every text that is sent.
- **Facts are picked by key.**
  - Opus picks the fact to lead with by key (`script.PROOFS`).
  - Opus picks the approved answer for each of the 2 likeliest pushbacks by key: `script._CONCERNS`, plus
    SARAH-OBJECTIONS' "send it in writing", "polite no" and "go through our portal".
  - The brief's fact text and answer text are rendered from those approved lines. So no fact outside
    COMPANY_FACTS / RAY_FACTS can get in.
  - Opus's own words pass `keep_line()`: "what they likely care about", "tone" and their likely pushback.
  - The brief is at most 120 words.
- **When it runs.**
  - Live calls: `agent.dial_queued` calls `brain.hold`.
  - Robot calls: `loopback.dial_round` calls `brain.hold_robot`, and `bind_robot` attaches the brief to Sarah's call
    id.
  - The brief starts in a background thread when the call is about to be placed.
  - The dial is held, without blocking, for at most `hold_s` (20 s). The dialler round returns and re-checks every
    3 s. After that the call is placed without the brief.
- **A brief that arrives late.** If it isn't ready when the call is answered, the call goes on without it. The row
  gets `late=1` and an event `brief_late` is logged. Her prompt is decided once per answered call and never
  changes mid-call.
- **Where it goes.** The brief is appended at the end of the system prompt, in the call's own cached tail after
  "Why you called:". It doesn't break the shared prompt cache.
- **Storage.** Table `voice_brain_briefs`, keyed by (src live|robot, voice_calls.id), with `ensure()` in the repo's
  usual migration style. The rows live in the main database. Robot calls reach it through `RobotDB.live`.

### COACH
- **When it runs.** `session._end` calls `brain.call_ended`. A background thread waits for the robot's scores (the
  judge's findings) or for the live call's closing metrics. Then `coach_after` sends Opus:
  - the transcript, with names / numbers / emails scrubbed (`loopback.scrub` plus the `who` words) and
    turn-numbered;
  - the measured numbers;
  - the robot judge's naturalness score, weakest area and fix, the fails and the sale.
- **What Opus checks.** The cal-6 faults plus tonight's faults: answering after pitching, "Got it" + restarting the
  pitch, re-asking a check, repeating a line word for word, handing the call back, slow replies. It also checks
  the hard lines.
- **What Opus returns.**
  - Up to 3 behaviour notes. Each passes `keep_line()`, with no facts allowed in notes.
  - Lessons for the agents: lane, title, turns.
  - Faults, and a hard_line flag.
- **Storage.** Table `voice_brain_coach`, one review per call.
- **What the live prompt carries.** The newest deduped notes from the last 24 h, at most `carry_notes` (5). They
  pass the filter again when read.

### The filter (`keep_line` / `why_dropped`)
It runs on everything Opus writes before it can reach the live prompt. It drops any line with:
- **Money or prices:** a price or money (`script._money_ok` plus £ / quid / pounds / grand); rates, "free",
  discounts, terms.
- **Times and promises:** a time, day or deadline promise; an arrival or "meet your deadlines" promise; booking;
  pressure; comparison.
- **Digits:** any digits except 24/7, 12-month, FD30 and FD60.
- **Names and contacts:**
  - "Ray";
  - a person's name (a capitalised word that isn't on a known list);
  - a client name (`clients_ok`);
  - any email except sales@constfix.co.uk.
- **Being a person:** anything claiming or implying she is a person or has a life. This uses `CLAIMS_HUMAN` /
  `LIFE_CLAIM`, with "you" read as "I", plus a list of life words.
- **The AI question and fixed lines:**
  - anything about the AI question, opt-out, do-not-call, or the opening / closing / approved lines;
  - any 5-word run copied from `APPROVED_TEXTS`.
- **Lines for her to read:** an instruction verb followed by a quote. A quote of their words ("when they ask
  '...'") is allowed.
- **Facts, in coach notes only.**

### Opus plumbing (`brain.ask`)
- **The request.** One Anthropic Messages request.
  - The static system part is cached.
  - Opus 5.5 always thinks (`llm.ALWAYS_THINKS`), so there is no `thinking: disabled` (that gives a 400).
    `output_config.effort` sets how much it thinks: prep low, coach medium.
  - `max_tokens` leaves room for thinking + text: prep 2,500, coach 6,000. Only the tokens used are paid.
- **Spend.** Written to `spend` as provider `opus_brain`, with cache writes at 1.25x and cache reads at 0.1x.
- **If Opus errors.** Prep / coach are skipped. There is no Haiku stand-in.
- **The daily cap.**
  - `daily_usd` (10) is checked before each request, including in-flight reservations. It is the UK day.
  - At the cap, both are skipped silently.
  - The A/B control arm stops at the cap too, so both arms cover the same hours.

### Step 2 (lesson brain-2): reuse briefs, and the coach checks the brief
- **A brief is reused.** A brief Opus wrote for exactly the same input (firm fields, facts switch, prompt version
  `PREP_VERSION`) within `brief_reuse_h` (24 h) is reused: it is ready at once, there is no dial hold and nothing is
  spent. Robot calls use 22 invented firms (7 types x 3 names, plus the script's one). So after the first call per
  firm, robot briefs cost $0 and are always ready before answer. Real firms are rarely called twice, so for them
  this changes little.
- **The coach checks the brief.** The coach now sees the brief that was used on the call ('brief_on_this_call').
  It says whether she `followed` it, `ignored` it, or it `hurt`. The report counts these ("brief use"), which is
  the learning signal for better briefs.

### Step 3 (lesson brain-3): carry notes ranked by how often they come up
- **Ranked by support.** The notes in her prompt are ranked by how many reviews raised them in the last 24 h. Near
  duplicates are grouped, and the newest wording is kept.
- **Why.** Before, the newest notes simply won. Now a fault seen on several calls beats a one-off from one odd call
  (for example a garbled robot line). A review of one of Ray's own test calls counts double.
- **Faster.** The filter's verdicts are cached (`lru_cache`), and so is the note list: it is rebuilt only when a new
  review arrives, or every 10 minutes. With 200 reviews, building the notes took 165 ms before and takes about
  3 ms warm. It runs once per answered call, while the opening plays.

### Step 4 (lesson brain-4): briefs learn per firm type from the coach
- **Fixed fault kinds.** The coach now labels each fault with one of `FAULT_KINDS`: "pitched before answering",
  "repeated a line", "got it then restarted the pitch", "re-asked a check", "handed the call back" and the rest.
  That makes faults countable.
- **Faults per firm type.** `type_faults()` finds the fault kinds seen on 2 or more reviewed calls to the same firm
  type in the last 48 h. That covers both A/B arms, since control calls have a brief row with their firm type.
- **What the brief gets.** Opus's prep prompt gets those faults ("What went wrong on her recent calls to this kind
  of firm"). Opus writes a `watch_for` line: behaviour only, filtered as a coach note, rendered "- Watch for: ...".
- **New pattern, new brief.** The reuse key includes the firm type's top fault kinds, so a new pattern gets a new
  brief and an unchanged one keeps reusing. `PREP_VERSION` is now p2.

### Step 5 (lesson brain-5): the coach reads Ray's test-call score; main merged
- **The coach reads Ray's test-call score.** On main, SARAH-CALIBRATE 7 now scores each of Ray's test calls on the
  cal-6 judge in the background (`robot_natural.after_call`). The coach of a test call now waits up to 45 s more
  for that score, then includes it: the score, the weakest area, and the fix, scrubbed. So the review of Ray's
  calls rests on the same judge as the robots. `natural` is stored with the review.
- **Main merged.** `origin/main` (55a2192f) is merged into the branch. It merged cleanly: the `_system` wrapper
  sits after SMALLTALK's new `character=` argument.

### Step 6 (lesson brain-6): pace the robot spend over the UK day
- **The volume is far above 30 a day.** Diag `sarahbrain-b1` (23:05 UTC) showed 414 robot calls on 17 Dec. At about
  $0.065 a review, the $10 cap would be spent on the first ~150 robot calls of the day, and the brain would be off
  for the rest.
- **Pacing.** With `pace: true`, robot calls may have spent at most `daily_usd` x (hours gone + 1) / 24 of the day's
  cap. So the brain samples robot calls evenly through the day. Ray's own test calls are never paced: they only
  stop at the full cap.

### Baseline (diag sarahbrain-b1, 17 Dec 23:05 UTC, before the brain)
- **Robot calls (UK 17 Dec).** 414 calls, 369 scored, 94 with no fail.
  - Sales score 0/54 won; likeability 3.5/10; honesty fails 17.
  - Top fails: slow replies (101), no close (101), phantom turns (80), turns over 30 words (74), talked over (40),
    repeated herself (29).
- **Naturalness (cal-6 judge).**
  - Robot calls: median 62 (52 scored).
  - Ray's test calls: median 51 (the newest 10: #13-#23); 7 of those 10 have a sentence said twice word for word
    (20 repeats in all).
  - Real people: median 90.
- **Claude API spend, the last 24 h.**

  | Provider | Spend |
  |---|---|
  | `anthropic_ws` (AI firm search) | $11.81 |
  | `llm_robot` | $7.49 (of its own $10) |
  | `llm` | $2.53 |
  | **Total** | **about $21.8 a day, about $650 a month** |

### Switches (`config/limits.yaml` voice.brain)
- `prep: robot`, `coach: robot`. "robot" means robot calls plus Ray's own test phone (the `_robot_or_test`
  convention from 0143). `true` means every call, `false` means off.
- `model: claude-opus-5-5`, `daily_usd: 10`, `carry_notes: 5`, `hold_s: 20`.
- `ab: true`: robot calls alternate by robot call id. Even ids get the brain (brief + notes); odd ids are the
  control (no brief, no notes, no hold). The coach reviews both arms. Ray's test phone always gets it.

### Report
`leadbot voice.brain --report [--since-id N]` (added to the diag allowlist in `deploy/updater/core.py`). It shows:
- briefs made, ready-before-answer rate, late, dial-hold and Opus time, lines dropped by the filter;
- cost per brief, per review and per call, and spend per day;
- the carry notes live now and the newest brief;
- the A/B on robot calls: cal-6 naturalness median, sales won, repeats a call, clean calls;
- the newest lessons for the agents by lane.

### Hooks (small; 13 other agents edit these files)
- `session.py` +8 lines. Only new lines, no existing line changed:
  - `_system_base = _system`, then `_system()` returns the base plus `brain.block(self)`;
  - 2 lines at the end of `_end`.
- `agent.py` +3 lines in `dial_queued`.
- `loopback.py` +4 lines in `dial_round`.

## Tests
`tests/test_sarahbrain.py`: 54 tests.
- **Filter:** keeps behaviour notes; drops each hard-line break (22 cases); the only email allowed is sales@.
- **Brief by key:** unknown keys and invented facts are dropped.
- **Test phone end to end:**
  - the call is held, then dialled;
  - the brief is stored;
  - the brief is in the answered call's prompt, in the tail;
  - `used` = 1;
  - Opus is asked with effort low, no `thinking`, and `max_tokens` >= 2,000;
  - the spend row is written.
- **Late brief:** not used, `brief_late` logged once, the prompt doesn't change when the brief lands mid-call.
- **Nothing waits:** a 1.5 s Opus call; the hold and the prompt return in under 0.5 s.
- **Holding the dial:** `hold_s` 0 never holds.
- **Opus error:** no brief, one Opus try, no Haiku.
- **No contact data reaches Opus:** no contact name, number or email in any Opus input (brief and coach).
- **Switch gating:**
  - "robot" means robot calls and Ray's phone, never a firm, and no coach on a firm;
  - false switches everything off, even for Ray;
  - true covers every call.
- **Cap:** no Opus, rows skipped; the A/B control arm stops at the cap too.
- **Coach:** the review is filtered (2 of 3 notes dropped) and stored once, and the next call's prompt carries it.
  It is asked with effort medium.
- **Carry notes:** deduped, capped, expire after 24 h, refiltered when read.
- **Session end:** starts the coach in the background only.
- **Robot calls:**
  - even ids get the brief, odd ids are the control;
  - the brief binds to Sarah's call;
  - the brain's tables are only in the main database;
  - `dial_round` waits for the brief without dialling.
- **Report and diag:** the report's numbers are right; the diag allowlist takes the report and refuses other flags.
- **Reuse:** the same firm again reuses its brief, with no hold and no Opus (and `brief_reuse_h` 0 turns reuse
  off).
- **The coach and the brief:** the coach sees the brief used on the call, and its verdict reaches the report.
- **Ranking:** a note raised by several calls beats the newest one-off.
- **Per firm type:** the firm type's frequent faults reach Opus and come back as "Watch for", and a new pattern means
  a new brief.
- **Ray's test-call score:** the coach waits for the score and includes it.
- **Pacing:** robot spend is paced through the UK day, and Ray's test calls are never paced.

On old code (origin/main f525a046) the file doesn't import at all. With `brain.py` copied in but no hooks, 8 tests
fail: the dial hold, the prompt injection, the late brief, the coach session hook, the robot A/B, the robot dial
round, the report and the diag.

I ran these related files, all green:
- `test_b4_voice*`, `test_testphone*`, `test_updater*`, `test_prompt35`, `test_human2_social`;
- `test_loopback`, `test_latency`, `test_natural`, `test_sarahtiming_model`, `test_sarahbrain`;
- `test_sarah*.py` (all), `test_brain2_goodbye`.

After merging main (55a2192f) that is 2,250 tests passed, with the 4 standard deselects. One failure is not from this branch:
`test_limits_no_duplicate_keys::test_claude_search_settings_survive` (600 vs 17) fails on main too (not run in the
batch above).

## Cost estimate (Opus 5.5 at $4 / $20 per M tokens, llm.MODEL_PRICES)
- **A brief:** about 1,800 tokens in (about 1,400 of it cached after the first) and about 300-1,000 thinking + 150
  JSON out. That is about **$0.015-0.025**.
- **A review:** about 3,500 tokens in (the transcript dominates) and about 1,500-3,000 thinking + 350 JSON out at
  medium effort. That is about **$0.05-0.08**.
- **A robot call:** about $0.08 on the brain arm (brief + review) and about $0.065 on the control arm (review
  only), so about **$0.07 average** before reuse. With briefs reused (step 2) a robot call is mostly just the
  review: about **$0.065**.
- **At 30 robot calls a day:** about $2.2 a day, about **$65-70 a month**.
- **At today's real volume (about 400 robot calls a day):** the cap binds. So it is **$10 a day, $300 a month at
  most**, spread over the day by pacing.
- **These are estimates.** The report shows the real cost per brief / review / call after the first calls.

## OPEN DECISIONS for Ray
1. **Real firms.** Prep and coach notes on real firms' calls: they are 'robot' now (robot calls plus his test
   phone). Should they go to `true` when the call list goes live? The brief is guidance from approved facts only
   and passes the filter. It is still new lead-facing behaviour.
2. **BUDGET: $10 a day may take the total over Ray's $800 a month.** The Claude API spend is already about $21.8
   a day (about $650 a month: search $11.8, robot model $7.5, live model $2.5). At about 400 robot calls a day the
   brain will use its whole $10 a day cap (paced over the day). That is up to $300 a month more, about **$950 a
   month in total**.
   - **Recommend:** `voice.brain.daily_usd: 5`. That is about $150 a month, about $800 in total, and still about 75
     robot reviews a day plus all of Ray's test calls.
   - **The change:** one line in config.
   - **Left as briefed.** I kept 10 because that was the instruction. Ray or the lead should decide.
3. **Lessons to the board.** Coach lessons are in the report only; nothing is posted anywhere. The lead routes them.
   Should a later step put them on the board automatically?
4. **Research source.** The robot A/B uses the same researched buyer knowledge (`robot_knowledge.yaml`) that the
   robots play from. That's real research about real buyers, but it may flatter the robot result a little vs real
   calls. Ray's own test calls are the cleaner check.

## Measure after the lead releases it
- On robot calls: `leadbot voice.brain --report --since-id <first robot id after the release>` (the A/B by arm),
  alongside `leadbot voice.loopback --report --summary --since-id <same>`.
- Ray's next test calls: brief + notes always on.
