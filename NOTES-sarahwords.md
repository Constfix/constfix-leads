# SARAH-WORDS (18 Dec 2026, wip/sarahwords)

Goal: Sarah's own sentences should sound like a friendly British office caller, not a US call centre or a chatbot.
That means no AI tells, short spoken sentences, British words used lightly, and no needless apologies. She stays
honest about being an AI.

**Hard lines are unchanged.** All of these are untouched:
- the unbriefed AI opening
- AI_DISCLOSURE / AI_TRUTH and their detection
- the persona gates
- the opt-out close and do-not-call handling
- Ray's rules
- APPROVED_TEXTS / RAY_PROMPT (APPROVED_SHA unchanged)
- the voice

The new step works only on her MODEL sentences, after `check_reply` and the SARAH-STYLE reply shape.
`words.protected()` returns a sentence unchanged when it is any of these:
- anything about being an AI, automated, an assistant, a robot or a real person
- the opt-out or do-not-call words
- the sales email
- a fixed line, or a piece of one

The opening reaction of a reply ('Fair enough.', 'Got it.') belongs to the ACKS lane. This step never changes it.
Nothing is invented: words are only dropped, split, or swapped for a plainer word with the same meaning.

## What changed (one commit per lesson; all behind `voice.words_tidy`, default `robot`)

Lesson 5 is the Teacher's #5 and lesson 6 is Ray's test call #23; the lead sent both after the first four. The tidy
is live from release 0122 (robot calls), and from 0143 it also reaches Ray's own test phone.

| commit | lesson |
|---|---|
| 5b88bf03 (1/) | **AI tells the earlier filters let through.** New `leadbot/voice/words.py`; `words.Tidy` runs in `session.hear_stream` straight after the reply shape. Swaps: 'I appreciate that / your time / you taking ...' -> 'Thanks for that / your time / taking ...'; 'Just to confirm' -> 'Just to check'; 'I (completely) understand.' -> 'That makes sense.'; 'makes total sense' -> 'makes sense'; 'feel free to' -> 'you can'; "don't hesitate to" -> 'just'; 'thank you for sharing' -> 'thanks for that'; 'ensure / assist / regarding / prior to / in order to' -> plain words; 'That being said / Additionally / Furthermore / However,' -> 'But / Also / And'. Dropped: "That's a great question.", 'rest assured', 'happy to help, ...'. Also fixed a bug in `script.british`: it turns 'Totally fair.' into 'Really fair.' and "totally fine" into "really fine"; these now become 'Fair enough.' and 'fine'. |
| b436059f (2/) | **Short sentences, like real people.** A statement glued to its question ('Sorry, I didn't quite catch that last bit, could you say it again?'), a colon or dash between two clauses, and examples tacked onto a statement ('We do the day-to-day repairs and maintenance, leaks, doors, that sort of thing.') are each said as two sentences. A statement over 10 words joined by ', and we ...' uses SARAH-STYLE's `split_long` at 10 rather than 12. Never split: an either-or question (that would make two questions, which the scorer FAILs), the areas list, an object list ('photos, an invoice and a report'), or Ray's lines. |
| d7b7c501 (3/) | **British, never overdone.** The British office word where the meaning is the same: "I'm ringing about", 'Have you got a form?', 'pass that on', 'at the weekend', 'a couple of things'. At most one British marker a turn (brilliant, lovely, cheers, no worries, to be honest ...); a second one becomes the plain word. Each set phrase once a call: 'a quick one', 'quick chat', 'I'll keep it quick', 'that sort of thing', 'basically', 'bread and butter'. A repeat goes. |
| (5/, after the 0043 merge) | **Asking them to say it again, in a word or two** (the Teacher's #5: people use 2 words, 90% 3 or fewer; hers median 8, up to 16 - #285 T13, #294 T5). A question that only asks for a repeat becomes 'Sorry?', 'Sorry, say again?', 'Sorry, what was that?' or 'Pardon?', never the one she said last. A statement becomes 'Sorry, didn't catch that.', so it stays a statement and never adds a second question to the turn. A long lead before a real check goes: 'Sorry, I didn't quite catch that last bit, did you say ...?' -> 'Sorry, did you say ...?'. One ask a turn. These stay as written: a check of what they said, an email / name / spelling ask, and Ray's own 'Sorry, didn't quite catch that, say again?' (RAY_PROMPT). |
| (6/) | **No self-blame runs (Ray's test call #23, diag 0lead-raycall23).** He heard 'Sorry, I was rambling there', 'Sorry, that came out wrong, I didn't mean to take up your time', "Sorry, I think I've been muddling things up, and that's on me", "Sorry, that's my fault. I've been muddling this up". People own a slip in two or three words and move on. The first slip of a call becomes 'My mistake.'; her own short 'Sorry, my mistake.' stays as it is. Every later one goes, and the rest of the sentence (the answer) stays. When a dropped slip leaves nothing said, the session's existing move-on runs (`moved_on`), never FALLBACK. `script.WORDS_TIPS` in the prompt says the same, on the same switch. **MOOD:** no clash. 'My mistake.' has no 'sorry', so `mood.apology()` doesn't count it and MOOD's sorry-once budget is untouched. MOOD's rule still applies to any other sorry after my step. test_sarahmood.py, test_sarahacks.py and mine pass together (533). |
| (7/) | **One plain question.** From my own findings: either/or questions ran at 9.9 a hundred of her turns and 'Would you be open to ...?' at 7.4, against almost none in real calls. An either/or keeps its first option ('Is there a better time to try you, or would an email ... be easier?' -> 'Is there a better time to try you?'), with two exceptions. The option that asks for the email address wins (SARAH-PITCH's EMAIL_ASK). For a caller who can't talk, the 'better time' option wins; SARAH-MOOD's busy rule runs before this and has usually chosen already. 'Would you be open to ...' becomes a plain question: 'Could you add us to your contractor list?', 'Could we go on your list as a backup?', "What's the best email to send our details to?" (PITCH's straight ask, never a permission offer first), 'Would that be okay?'. A plain choice ('London or Kent?') and 'whether ...' stay. **QA's scorer:** never more than one '?' in a model turn (`loopback_score.is_fixed` + the count, as QA's two-question rule). It only ever removes a question. **MOOD:** test_sarahmood's lost-caller test pinned 'Would you be open to that?' on a robot call; its expectation is now 'Would that be okay?' (same intent: one short thing and an easy question). Replay #266-#308: either/or 14.8 -> 1.2 a hundred turns (by a wider count than 9.9; the 1.2 left is a 'whether' question), 'open to' 7.4 -> 0, turns with 2+ questions 0 -> 0. |
| (8/) | **One opener a turn, then the content (Ray's #22, #21).** He heard:<br>- T4 'Sure. Brilliant, thanks, that's plenty of time'<br>- T22 'Right. Of course. Um, we're ...'<br>- T26 'Mm, okay. Sorry, I know that's a lot.'<br>- T28 'Sure. That makes sense, um, I'll stop ...'<br>- #21 T2 'Yeah, um, not bad'<br>The first word of each was TIMING's quick acknowledgement clip. Afterwards, `agent.strip_reaction` only dropped a reply's leading 'Got it / Okay / Right / Sure / Mm'. Now, on the words_tidy switch, `TurnBridge.reply_strip` -> `words.after_clip` drops every reaction the reply opens with, an 'um' glued to it, and a filler line ('Sorry, I know that's a lot.', 'Ah, I get that, ...'). That applies to both the audio (answer_chunk) and the transcript (clip_said). Inside a turn (`Tidy._one_opener`): after a reaction (or the quick filler), a filler line goes; an 'um' is only in the first sentence with content; a stray reaction after the content ('... Essex. Got it, thanks. Could you ...?', #274) goes. Thanks-only lines are left for BRAIN2's held thanks. **Boundary with ACKS (logged on the board):** ACKS / TIMING choose the opener (the clip and which word comes first). This step never picks or changes that word; it only removes a second one. AI / opt-out / fixed lines are never touched; every fixed line that opens with a reaction is protected (checked). Replay #266-#308 (a turn that starts with a clip phrase is replayed as clip + after_clip): two or more openers stacked 12.3 -> 4.9 a hundred turns; 'um' after the first content sentence 3 -> 0; with all lessons, sentences over 10 words 35% -> 23%, p90 17 -> 13. |
| (9/, the lead's priority) | **No line said twice: a global no-repeat guard in code** (`words.RepeatGuard`, limits `voice.no_repeat: robot` = robot calls + Ray's test phone). Ray's test calls #16 and #20-#23 failed on one thing: a line said again word for word. That was the opener, the email line, and 'we're a London repairs firm' five times on #23. Before she speaks a model sentence of 5+ words (case, punctuation and fillers aside), it is dropped if she already said it on this call. So is a sentence made only of clauses she has said ('We're a London repairs firm, and I'm calling to get ConstFix on your approved contractor list.'). A lead-in left on its own ('You asked what this is about, so, quickly.') goes with it. Every place model text reaches her mouth is guarded: the main reply, BRAIN4's move-on, FLOW's dangling-reason move-on, and OBJECTIONS' apology fill. When everything was a repeat, the model is asked once more ("You already said: '...'. Answer what they just asked in new words, one line."). Its first new sentence of 4+ words is said; otherwise she uses the first unused line of `words.NO_REPEAT_FALLBACKS` (true and short: 'In short, we'd like to be a backup on your contractor list.' / 'Every job comes with before-and-after photos and an itemised invoice.' / 'What would be most useful to know?'). An email-address ask made again on purpose (OBJECTIONS: the first went unanswered) comes in new words, 'Which email address should we use for that?', and never a third time. **Exempt:** the AI truth / disclosure, the opt-out and do-not-call words, and a goodbye, even when the model writes them. Lines the code says on purpose (Ray's fixed lines, her last question when they ask 'what did you say?') never pass here. **Counted** per call in metrics `repeat_dropped` / `repeat_fallback`, shown by `--call N` as `sarah_repeat_*`. Also here: more ways of asking again made short ("I've not caught it properly", "I missed what you said there", 'you cut out a bit there', 'I lost you there'). |
| (10/) | **Short bits, like people** (the lead: her sentences a median 7 words on robot calls #360+, 27% over 10; people 4-5). Split from 8 words (was 10). New joins: a comma splice (', it's just us asking ...', ', and all our operatives ...', ', with no extra charge' -> '. No extra charge.', ', our own team plus ...', ', around thirty ...', ', as a backup for ...'), and 'and / but / so' + I'm / we're / it's ... with no comma ('We're a London repairs firm and I'm ringing to ...' -> two). Throat-clearing lead-ins go: 'So basically what we do is fix ...' -> 'We fix ...', 'The thing is, ...', 'Quick version: ...', 'Mainly it's that ...', 'The reason I'm calling is to ...' -> "I'm ringing to ...". Questions, lists, the areas and protected lines (AI, opt-out, Ray's) stay whole. The prompt's WORDS_TIPS adds: 'Talk in short bits, most sentences five to eight words. A fragment is fine.' Replay (model turns, closes not counted), all ten lessons: Ray's #20-#23 median 8 -> 7, over 10 words 31% -> 18%; robot #266-#308 7.5 -> 7, 35% -> 22%; Opus #309-#332 7 -> 7, 24% -> 17%; #343-#363 7 -> 6, 32% -> 26%. **The median stops at 6-7 in code:** most of her 6-10-word sentences are one clause with nothing to split at ('Every job gets before-and-after photos and an itemised invoice.'). Getting to ~5 needs the model to write shorter in the first place (the new prompt line); watch it on the next robot calls. #360-#390 replay: my diag (0sarahwords-d3) had not come back when this was pushed. |
| e6298413 (4/) | **Fewer 'sorry's (the biggest wording gap in the data).** Never sorry for the line (HOUSE_RULES already say never blame the line). 'Sorry to catch you / bother you / add to the pile' at most once a call. No 'Sorry,' in front of a plain point ('Sorry, I'll keep it quick.' -> "I'll keep it quick."). One sorry a turn. These stay: asking again (Ray's 'Sorry, didn't quite catch that'), sympathy ('sorry to hear that') and owning a mistake ('Sorry, my mistake.'). |

The switch, `config/limits.yaml` `voice.words_tidy`, takes true, false or robot (`session._switch`).

## Data and method

- **Sarah:** her model turns on robot calls #266-#308, taken from diag logs already on `diag-results`
  (sarahtiming-d5, sarahteach-l1, sarahstyle-r3, sarahflow-9, sarahtiming-d3). That is 35 calls and 81 model
  turns; fixed lines are not counted (`style.model_turn`).
  - These calls are almost all from before the Opus 5.5 switch.
  - My diag request for the Opus calls (`sarahwords-d1`: `--summary --since-id 305` + `--call 309..332`) was
    pushed at ~20:31 UTC. It had not come back by the time I finished.
- **Real calls:** AIxBlock `home_service_inbound`, read with `python3 -I` scripts in /home/claude/scripts/words/
  (outside the data folder). Samples were 800 or 1,500 random calls. Turns were split on pauses of 600 ms or more,
  or after a '?' (the set has no speaker labels).
  - Only counts were taken. No sentence from the set is in her prompt, lines, code or tests.
  - The calls are American, so they are the yardstick for rhythm and tells, not for British words.
- **After:** a replay of the same 81 turns through `words.Tidy`, sentence by sentence (offline, no model). The
  replay shows what lessons 2-4 do. It can't show lesson 1, because the logged turns were already cleaned by
  `script.british` / `style.plain`, so the model's raw tells are not in the log.

## Before and after

| measure | real calls | Sarah before | Sarah after (replay) |
|---|---|---|---|
| task-list tells on the line ('Absolutely!', 'Great question', 'I understand your concern', "I'd be happy to", 'Certainly'), a hundred turns | 0.01-0.33 each | 0 (already rewritten in code) | 0 |
| tells still passing the old filters (found by feeding the list through check_reply + style): 'I appreciate', 'just to confirm', "that's a great question", 'makes total sense', 'rest assured', 'feel free', 'Really fair.' ... | 0.5 / 0.4 / ~0 ... a hundred turns | not measurable from logs | rewritten (tests) |
| sentence words, median / p75 / p90 | 4 / 8 / 14 | 8 / 12 / 17 | 7 / 11 / 15 |
| sentences over 10 words | 17% | 35% | 28% |
| sentences over 16 words | 6% | 12% | 8% |
| contraction share (contracted vs could-be) | 78% | 100% | 100% (no fix needed) |
| 'sorry', a hundred turns | 2.1 | 39.5 | ~30 (the rest are Ray's 'didn't quite catch that') |
| 'sorry' not asking again, a hundred turns | 1.9 | 12.3 | 3.7 after lesson 4; 4.9 with all eight (a stricter sentence-level count) |
| set phrases repeated in a call | - | 2 | 0 |
| turns with 2+ British markers | - | 3 | 2 |
| "calling about" -> "ringing about" | - | 2 / 1 | 0 / 3 |
| asking again (17 sentences), words median / max | 2 (90% <= 3) | 6 / 13 | 4 / 9 (the 9 is a specific check, 'the platform names'; Ray's line is 7) |
| asking again in 3 words or fewer | 90% | 0% | 29% |
| turns with 2+ questions | - | 0 | 0 |

Other gaps measured, but left to other lanes:
- 'Got it' 11.1 vs 0.5 a hundred turns (ACKS).
- (Either/or questions and 'Would you be open to ...?' were listed here; lesson 7 now handles both.)
- "didn't quite catch that" in 12% of her turns (HEARING / FLOW; it is Ray's own wording).

## Tests

- `tests/test_sarahwords.py` has 106 tests. Each lesson's tests were checked against a detached worktree of the
  commit before that lesson:
  - lesson 1: ImportError on main (new module)
  - lesson 2: 7 failed
  - lesson 3: 12 failed
  - lesson 4: 8 failed
  - The guard tests pass on both: fixed / AI / opt-out / email lines never touched, real calls unchanged, one
    question kept.
  - lesson 5: 9 failed on the lesson-4 commit.
  - lesson 6: 13 failed on the lesson-5 commit (main at bae1ad1a).
  - lesson 7: 12 failed on the lesson-6 merge; with test_sarahmood, test_sarahacks and test_sarahpitch: 630 pass.
  - lesson 10: 11 failed on the lesson-9 merge; with everything above plus test_b4_voice_approved and test_sarahteach
    (the prompt changed): 1,380 pass.
  - lesson 9 (no-repeat): 18 failed on the lesson-8 merge; with FLOW, OBJECTIONS, QA, PITCH, ACKS, MOOD and the clip
    suites: 1,113 pass. test_sarahobjections' "asked once more" test also accepts `words.EMAIL_ASK_AGAIN` (same intent,
    never word for word).
  - lesson 8: 16 failed on the lesson-7 merge; with the clip suites too (test_humana_turns,
    test_timing3, test_timing5, test_brain_listen): 775 pass.
- With tests/test_b4_voice_briefed.py, tests/test_loopback.py and (after the 0043 merge, which brought ACKS into
  session.py) tests/test_sarahacks.py: 375 passed.
- **Merge note:** the 0043 bundle conflicted only on session.py's import line; both are kept (`acks` and
  `words as wording`). NOTES-sarahflow.md and tests/test_sarahflow.py conflicted only because of the shallow
  history. I never edited them, so main's versions were taken.
- Nothing else was run (the box is shared).

## OPEN DECISIONS (for Ray, via the lead)

1. **`voice.words_tidy: robot`.** Robot calls only for now. `true` puts all four lessons on real calls. The tidy is
   all lead-facing wording, so it is Ray's call.
2. **"I'm ringing about" for "I'm calling about"**, and 'Have you got ...?' for 'Do you have ...?' (lesson 3). These
   are British-register swaps of her own model words, not fixed lines.
3. **One 'sorry to catch you' a call** (lesson 4). The first is kept as normal British politeness. Say if Ray wants
   none at all.
4. **The 'Totally fair.' -> 'Really fair.' bug in `script.british`** is only fixed inside the switch (on robots). If
   Ray wants it fixed on real calls now, the one-line fix is in BRITISH itself: `totally fair` -> `fair enough`
   before the `totally -> really` rule.

5. **Short asks ('Sorry?', 'Pardon?')** (lesson 5) are her own words, not a fixed line. Ray's own 'Sorry, didn't
   quite catch that, say again?' is left as he wrote it (7 words). If he wants it shorter, that's his wording.

6. **'My mistake.' once a call, and WORDS_TIPS in the prompt** (lesson 6): her own words and prompt guidance, on
   the words_tidy switch.

7. **One plain question** (lesson 7): the second option of an either/or is not said. 'Could you add us to your
   contractor list?' replaces 'Would you be open to adding us ...?'. These are her own words, on the same switch.

8. **One opener a turn** (lesson 8): after the quick clip, the reply's own 'Brilliant, thanks,' / 'Of course.' /
   'That makes sense, um,' is not said. This is on the same switch; with it off, the old strip runs.

9. **The no-repeat guard** (`voice.no_repeat: robot`), its three stand-by lines and 'Which email address should
   we use for that?': new lead-facing words on robot calls and Ray's test phone; `true` puts them on firms' calls.
10. **Ray's re-open line 'Hi, sorry, it's Sarah from ConstFix.'** (APPROVED_TEXTS, word for word) was the biggest
   single source of 'sorry' on the Opus robot calls #309-#332: 11 of 26 sorrys, 4.1 a thousand of her words. Real
   calls have 1.5 a thousand in all. Only Ray can change it (e.g. 'Hi, it's Sarah from ConstFix.').

## For the lead

- ACKS: the reaction slot is left alone. Two things are worth a look there: 'Really fair.' (above), and 'Got it' at
  11 a hundred turns.
- After a robot run with this branch: `--summary` (NATURAL's score, the "vs real people" line: sentence median and
  % over 10) and `--call N`.
- Rerun the counts: `python3 -I /home/claude/scripts/words/words_collect.py <min_id> out.json <diag logs>`, then
  `words_count.py sarah out.json`, `words_rates.py out.json <min_id> <zip>`, and
  `words_replay.py <repo> out.json <min_id>`.
