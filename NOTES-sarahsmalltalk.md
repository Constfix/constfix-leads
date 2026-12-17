# SARAH-SMALLTALK (18 Dec 2026, wip/sarahsmalltalk)

Lane: the social bits - greetings back, "how are you?", thanks and goodbyes, a caller's joke or remark. FLOW owns the
close logic; only the goodbye words around it changed here. Everything lead-facing is behind **limits
voice.smalltalk, default `robot`** (robot calls only), so real calls behave exactly as before until Ray says yes.

**Hard lines unchanged:**
- The unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH and the opt-out close are untouched.
- The persona and its gates are untouched.
- APPROVED_TEXTS / APPROVED_SHA and the voice are unchanged.
- No names are handled anywhere.
- No new spend. Lesson 4 removes one model request on a plain hello.

Two changes make the hard lines stronger, on every call:
- "Who's this, a robot?" is now an AI question (the truth in code).
- A day of her own ("busy day here!") is never said.

## Real calls used (numbers only)

The data was AIxBlock home_service_inbound, read as untrusted data with `python3 -I` scripts in
/home/claude/smalltalk_work/scripts. Nothing was extracted to disk, and no sentence was copied into code, prompts or
tests. The calls are US calls: their shape was used, never their words.

**Greetings** (2,475 calls):
- "How are you?" comes up in the first turns of 8% of calls.
- The answer is short: 2 words median (p90 5). 73% of answers are good / fine / well, and about half ask it back.
- Business follows within a median of 2 turns.
- The answer comes 0.54 s after the question (median; p25 0.19, p90 1.22; 4,000 calls).

**Goodbyes** (2,499 calls):
- 61% end with a bye in the last six sentences.
- Those last sentences are tiny: 2 words median (p90 6). The very last one is 1 word.
- Thanks and byes are mirrored.
- A wish ("have a good day") is wished back in the next sentence about a third of the time.

**Reactions** (2,999 calls):
- After a trouble remark, the other side opens with a short reaction or none.
- When there is a reaction, its sentence is 3 words median. "Oh no / sorry" is only 2%.

## Robot calls looked at (diag)

**Calls checked:**
- #266-#316: the summary in `lead-board1`.
- #266-#308: the per-call transcripts from the existing logs `sarahtiming-d5`, `sarahteach-l1`, `sarahflow-9` and
  `sarahstyle-r1..3`.
- My own request `sarahsmalltalk-1` (`--summary --since-id 312` and calls #312-#335) had not come back when I
  finished. Its id is in the queue.

**What the 35 transcribed calls show:**
- Robot callers never said "how are you?" (0 times). They never wished her well after the close either.
- 13 caller goodbyes got Ray's close straight away. Each reply opened on "You can email us at ...". 5 of those
  goodbyes carried a thanks or a wish, and the close's own "Thanks, bye." only came at the end, after about 25 words.
- One question held two asks (#288).
- The bug judge flagged one missed_humour plus ignored_question (#292).

## Lessons (one commit each, origin/main merged after each)

| # | commit | what |
|---|---|---|
| 1 | ab6c9853 (pushed as merge 7fceba4a) | **"How are you?" answered like people do.** See below. |
| 2 | 0780a365 (8e6778c7) | **Goodbyes mirrored in a few words.** See below. |
| 3 | 87b4cbb7 | **A joke or a rough day said with "who's this?" is heard.** See below. |
| 4 | a6b00728 (merge 3a9e4f70; resolves the 0043-bundle conflict in session.py: both sides kept) | **A plain "how are you?" is answered at once, in code.** See below. |
| 5 | ca50dc65 (12951b71) | **One ask a turn after small talk (Teacher's #14, robot #288).** See below. |

**1. "How are you?" answered like people do.**

What went wrong before:
- "Hi Sarah, how are you?" counted as a yes to "have you got two minutes?", because any question did (`_time_ok`). So
  the model was told "pitch now".
- Three notes pulled three ways (pitch / "a quick Hi! then why you're calling" / "you're an AI, so no life of your
  own").
- That pushed a stiff "I'm an AI, so no days for me".
- "Good, thanks." came out as "Thanks.", because `drop_unclear_name` read "Good" as a name.
- "Fine thanks." after her "and you?" was read as a wrap-up. The pitch was dropped and the call closed.

Now:
- A hello is not a yes.
- One note: answer in 2-4 words, ask back once, stop.
- An ignored hello gets "Good, thanks." first.
- At most one ask-back a call, never over their news and never unasked.
- Their answer gets a warm word, then business, and never counts as a wrap-up.
- Every call: "Good" is not a name.

**2. Goodbyes mirrored in a few words.**
- Their goodbye gets "Thank you." / "You too." / "Thank you, you too." / "No problem.", then Ray's close, whole. The
  close's own thanks moves up front, so she never thanks twice.
- A wish after her close ("Have a lovely Christmas!") gets "You too, bye!" instead of the line going down.
- The AI answer and the opt-out still come first.

**3. A joke or a rough day said with "who's this?" is heard.**
- "Ha!" / "Oh no." / "Oh, I'm sorry." now come before Ray's who-line when they joked or told her about a rough day.
- Annoyed or rushed callers get the line alone.
- Every call: "Ha, who's this, a robot?" and "Who is it, a recording?" now get the AI truth in code. They used to get
  the who-line.

**4. A plain "how are you?" is answered at once, in code.**
- The answer is "Good, thanks, and you?", "I'm good, thanks. How are you?" or "Good thanks, you?", picked by call id.
- There is no model wait and no model request.
- Anything more (they said how they are, asked something else, a mood, small talk, or she already asked back) goes
  to the model with lesson 1's notes.

**5. One ask a turn after small talk (Teacher's #14, robot #288).**
- After small talk, a joke, a mood remark or a personal question, the model is told "one ask only".
- A question holding two asks joined by ", or" / ", and" keeps the first. "Is it leaks or damp mostly?" stays.

## Before / after

| measure | before (robot #266-#308, code before this branch) | after (this branch, robot calls) |
|---|---|---|
| plain "how are you?" reply | a model turn told to pitch (gap ~1.33 s median, all turns) | answered in code, 3-6 words + ask-back, no model wait |
| "Good, thanks." said as | "Thanks." | "Good, thanks." |
| "Fine thanks." after her "and you?" | wrap-up: pitch dropped, close | answer: warm word, then business |
| caller goodbyes answered with a few mirrored words first | 0 of 13 (the close opens on the email line) | 13 of 13 ("Thank you." / "No problem." / "You too.", then the close) |
| wish after her close | silence, hang up | "You too, bye!" |
| joke / rough day with "who's this?" | who-line only | a 1-3 word reaction first (only when the words are heard: #292's "bad morning" reached her transcript garbled, so this fix would not have fired there) |
| questions holding two asks after small talk | 1 (#288) | 0 |

These "after" numbers come from the code and its tests, not from live robot calls. The robots never ask "how are
you?", so lessons 1 and 4 cannot show up in robot reports until they do (see "for other lanes").

## Tests

- `tests/test_sarahsmalltalk.py` has 61 tests.
- Each lesson's tests were run against a detached worktree of 9e6c49ee (the pre-branch main):

| lesson | fail on the old code |
|---|---|
| 1 | 27 of 28 |
| 2 | 7 |
| 3 | 7 |
| 4 | 1 (the in-code answer; the guards pass on both) |
| 5 | 4 |

- The guards (the AI answer first, real calls unchanged, plain / busy / annoyed who-is-this) pass on both, as they
  should.
- After the last merge, these all pass (318 passed):
  - test_sarahsmalltalk.py
  - test_human2_social.py
  - test_b4_voice_briefed.py
  - test_loopback.py
- Earlier in the branch I also ran test_brain2_goodbye.py, test_sarahflow.py, test_b4_voice.py and
  test_phantom_hearing.py (the ASKS_HUMAN change; 427 passed, with the 3 known deselects). They were not re-run after
  the final merge.

## Changed files

- leadbot/voice/social.py
- leadbot/voice/session.py
- leadbot/voice/script.py (two small changes, both on every call):
  - `_NOT_NAMES` gets "Good", "Glad", "Not", "Very", "Pretty", "Really", "Doing", "Grand", "Busy" and "Ta".
  - `ASKS_HUMAN` gets "who's this, a robot?".
- config/limits.yaml: `voice.smalltalk: robot`.
- tests/test_sarahsmalltalk.py

## OPEN DECISIONS (for Ray; robot calls only until he says yes)

1. **New words said in code.** Turn on for real calls with `voice.smalltalk: true`:
   - **Hello:** "Good, thanks, and you?" / "I'm good, thanks. How are you?" / "Good thanks, you?" / "Good, thanks."
   - **Goodbye:** "Thank you." / "You too." / "Thank you, you too." / "No problem." before his close, and "You too, bye!"
     after it.
   - **Reactions:** "Ha!" / "Oh no." / "Oh, I'm sorry." before the who-line.
2. **"You too, bye!"** returns a wish ("have a good Christmas") as a politeness formula. It claims no Christmas or
   weekend of her own. Say if he'd rather she said "Thank you, bye!".
3. **The "how are you?" answer is conventional ("Good, thanks").** She is never told to hide that she's an AI, and
   "are you real / a robot?" still gets the AI line in code. Is that OK for real calls?

## For other lanes / the lead

- **TEACH / QA:** the robot callers never say "how are you?", and never wish her well after her close. Until they do
  now and then, lessons 1, 2 (the after-close wish) and 4 can't be measured on robot calls.
- **HEARING:** #292's "Sorry, bad morning, my boiler's packed in at home" reached her as "...nameboiler's basket in
  at home". No code can react to words it never got.
- **FLOW:** two of your `_fixed` branches now carry my goodbye words (robot calls only):
  - the `ends_call` branch puts a mirror before `close_and_bye`, using `thanked=` so the close never thanks twice;
  - the after-close branch says `BYE_BACK` to a wish.
- **MOOD:** I added a local `_ROUGH` regex in social.py ("bad morning", "awful day", "packed in at home") so I didn't
  touch your `_MOOD` lists. You may want those words there too: today "awful morning" gets no mood note on model
  turns.
- **Persona (no change made):** on the model path, "how are you?" counts as a personal question for Ray's persona
  gate. Lesson 4's in-code answer sidesteps that on robot calls.
- **SendMessage:** sending to main was refused ("written as often as they may"), so this file and the board carry the
  updates. Board: lessons/smalltalk-1..5; agents/smalltalk reached 5 lessons.

## Merge with release 0122 (18 Dec, after the lead held the branch back)

- **session.py conflict.** In `_fixed`'s who branch, GATEKEEPER's screening line comes first, as main has it. Then
  FLOW's `_who_line()` (voice.who_short). My one-word reaction ("Ha!" / "Oh no.") goes in front of `_who_line()`.
- **Fixed after the merge:** FLOW's #20 rule (once the close was heard, a later goodbye is a plain "Goodbye.", never
  the close again) had been undone by my goodbye mirror, which rebuilt the close. Now:
  - when the close was heard, the mirror is skipped;
  - a later goodbye with a wish gets "You too, bye!", and anything else gets FLOW's "Goodbye.".
  - The test is `test_a_later_goodbye_never_brings_the_close_back_flow_20`.
- **Tests updated to the other lanes' code:**
  - who-line expectations use `s._who_line()`, so FLOW's short robot who-line is expected;
  - a plain who-is-this may also get GATEKEEPER's screening line;
  - WORDS may say "ringing" and split "quick: would" into two sentences, so those assertions don't depend on the words.
- **Tests run:** these all pass on the merged code (721 passed): test_sarahsmalltalk, test_sarahflow,
  test_sarahgatekeeper, test_sarahacks, test_sarahwords, test_b4_voice_briefed, test_loopback, test_human2_social and
  test_brain2_goodbye.

## Lessons 6 and 7 (Ray 01:40-01:42, through the lead; release 0143: 'robot' switches now include Ray's own test phone)

| # | commit | what |
|---|---|---|
| 6 | 649b8a97 (pushed as e6f30327) | **Off topic: chat a turn like a person, then back to ConstFix.** See below. |
| 7 | a0377e74 (pushed as 3f4e4d90) | **One warm, confident character on every call.** See below. |

**6. Off topic: chat a turn like a person, then back to ConstFix.**

Ray: "if the call goes off topic, let her carry on talking like a human, but always bring it back to ConstFix".

Real calls (3,953 read, numbers only):
- A side topic comes up mid-call in 9% of calls.
- It runs a median 2 speaker turns before business is back (p75 4, p90 7; 4 sentences, 27 words).
- A question is asked inside it 36% of the time.
- 65% of the way-backs go straight in, with no "anyway" or "so" (that sentence median 12 words).

HUMAN2 had her give one line back and pitch in the same breath, every time.

What she does now:
- **Their first off-topic turn** (weather, football, a joke, a question about her) is chat: a real reaction and a short
  follow-up, no pitch, and two chat lines allowed.
- **The next off-topic turn** brings it back with a link built from their own words, and one ask.
- **Past that**, straight back.
- **If a reply at stage 2 or later still says nothing about why she rang**, code adds "Anyway, I'd better tell you why
  I rang." (once a call).
- **Politics:** no chat, as before.

The robot transcripts (#266-#308) had only one off-topic run (#288, weather). The real-call numbers set the shape.

**7. One warm, confident character on every call.**

Real calls (3,984 read, numbers only):
- "Sorry" comes 1.1 times per 100 sentences (both sides), mostly sympathy or "sorry, what was that?".
- A softener ("sorry to bother you") comes 0.02 times per 100.
- Sarah, on robot calls #266-#308, said it 14.5 times per 100 of her own sentences. Without Ray's fixed re-open line
  ("Hi, sorry, it's Sarah from ConstFix.") it was 11.4, and about a third of those were softeners.

What changed:
- **A CHARACTER line in the call's own prompt tail** (`social.CHARACTER`), so the shared, cached part stays the same
  for every call:
  - warm, upbeat, genuinely interested, a bit of dry British humour, confident;
  - feelings about the conversation itself ("Oh, that's brilliant", "Ah no, that's a pain", "Ha, fair enough");
  - never a life, body, family, home or weekend of her own, and the AI answer said plainly when asked.
- **In code:** an apology for ringing or for their time is dropped even the first time (MOOD's `drop_apology`).
  - "Sorry, what was that?" and "sorry to hear that" are never touched.
  - An annoyed caller keeps MOOD's one sorry.
- **On the robot transcripts:** "sorry" goes from 14.5 to 10.6 per 100 sentences. Of the 30 left, 10 are Ray's fixed
  re-open line and 20 are "didn't catch that" repairs (HEARING: phantom turns drive these).
- **Unchanged:**
  - the persona and its gates;
  - the AI answer, the opening and the close;
  - APPROVED_TEXTS.

**Tests:** tests/test_sarahsmalltalk.py has 79 tests (lesson 6: 12 fail on the old code; lesson 7: 3). These all pass
(801 passed):
- test_sarahsmalltalk
- test_sarahmood
- test_sarahflow
- test_sarahgatekeeper
- test_sarahacks
- test_sarahwords
- test_b4_voice_briefed
- test_loopback
- test_human2_social
- test_prompt35

**OPEN DECISIONS, added:**
- The bridge line "Anyway, I'd better tell you why I rang." (said in code only when she would otherwise not come back).
- The character line (prompt guidance, not words she reads out).

Both are robot calls and Ray's test phone only until Ray says yes.

## Lesson 8 (for QA): robot callers make small talk, and the scorer measures it

Commit 3362f015 (pushed as 73f7af4c). Merged with release 0208 as 91d3230d.

**Why:** robot calls #266-#335 (58 transcribed) never had a robot say "how are you?" (0 times) or wish her well after
her close. They had one off-topic remark (#288). So lessons 1, 2, 4 and 6 could not be measured.

**robot.py: `chat_plan` and `ChatLayer`.** These sit between RobotCall and the persona engine.
- It uses scripted lines and no model, so there is no new spend.
- The plan is the same for the same robot call id. A call with no id gets no small talk.
- **How often it happens:**
  - "How are you?" in 1 call in 3. The caller's own line follows her answer, with "Yeah, good thanks." in front if
    she asked back.
  - One side topic in 1 call in 2: weather, football, a joke, her weekend or Christmas. Half of these have a follow-up
    line, and a second side topic comes up in 1 call in 5. Real calls have a side topic in 9%; this is bumped for
    testing.
  - A wish after her close in 1 call in 3, then a moment for her answer before it hangs up.
- **Never on these callers:** silent, busy, echo, noise, talker-over, AI question, no-thanks, hold / receptionist, bug
  hunter, and QA's Ray-style decider.
- The lines it said go into the timeline as `chat`.

**loopback_score.py: `smalltalk_checks`.** It judges her transcript in the scorer's own words, never her code's.

| Situation | Check | Result if missed |
|---|---|---|
| "How are you?" | answered | FAIL if ignored |
| "How are you?" | asked back once | warn if never; FAIL if 2+ |
| Side remark | her next turn reacts before any pitch | FAIL |
| Side remark | back on why she rang within 3 turns | FAIL |
| Side remark | the way back uses a word of theirs | warn |
| Wish after her close | answered | warn |

`n['smalltalk']` carries the numbers.

**Tests:** tests/test_sarahsmalltalk_robot.py (9 tests).

**Not related to this branch:** tests/test_latency.py::test_robot_test_calls_use_the_same_voice_model_as_a_real_call
fails the same way on plain origin/main (4d953126). It is the Opus robot model, not this branch.

## Lesson 9 (Teacher's #14, board teach-next-14): "How's it going?" - a short answer and the question back

**What happened on Ray's call #21** (20:59 UTC, before 0143 put the robot switches on his test phone):
- He said: "Hi, Sarah. Yeah, how's it going?"
- She said: "Yeah, um, not bad, thanks for asking." plus a 20-word company line, with no question back.
- He replied: "That's good. What do you want me to do?"

**Real calls (Teacher's count):** a "fine" plus the question back in 52% of cases (166 of 320). The answer itself is
2 words (p90 5).

**Pinned:** on robot calls and Ray's test phone, that exact line now gets lesson 4's in-code answer (2-4 words plus the
question back), with no model wait.

**New:** when they skip her "and you?" and ask what she wants, the note says to answer it straight (why she rang),
with no "Good stuff". A real "not bad, thanks" still gets the warm word.

**Tests:** the Ray #21 test fails on 91d3230d and passes now. 809 passed across smalltalk x2, words, pitch, objections,
b4_voice_briefed, loopback, human2_social and mood.
