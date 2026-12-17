# SARAH-ACKS (18 Dec 2026, wip/sarahacks)

Lane: the first one to three words of each of Sarah's replies (her reaction) and reaction-only turns. Goal: she
reacts the way real people do on the phone. That means varied, matched to what was said, and short.

**Hard lines are unchanged.** This branch doesn't touch:
- the unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates or the opt-out close;
- the voice, the model or any limit (only five new switches, all defaulting to robot calls only);
- Ray's fixed lines (APPROVED_TEXTS / RAY_PROMPT word for word; `acks` refuses to touch any of them, and a test
  checks this).

Everything works only on her model sentences and the agent's quick filler. Nothing is invented: a reaction becomes
another reaction or goes, and the rest of her sentence is kept word for word. No lesson makes her claim or imply
she is human.

All code is in `leadbot/voice/acks.py`, wired into `session.hear_stream` (the first sentence of a model turn, and the
filler) and `agent.TurnBridge._fitting_clips` (which Grace clip). The tests are in `tests/test_sarahacks.py` (155).

## What was measured

**Real people.** AIxBlock `home_service_inbound`: 11,285 usable calls, 358,041 turns. Turns were split the
SARAH-TEACH way, after a '?' or a pause of 600 ms or more, because there are no speaker labels. The scripts are in
/home/claude/scripts/sarahacks (`mine_openers.py`, `mine_sorry.py`, `mine_um.py`). They were run with
`python3 -I`, read-only, and print numbers only.
- 45% of turns open with a reaction; 7.8% are reaction-only.
- Reactions:
  - 'Okay' 28% (37% with 'Okay, thank you' / 'Okay, perfect' ...), 'Yes' 15%, 'Yeah' 10%, 'Thank you' 8%,
    'All right' 7%, 'No' 6%.
  - **'Got it' is under 0.3%.**
  - 'Okay' leads 56% of acknowledgement-led turns that carry on after it.
- What comes after each kind of turn:
  - after a question, 60% open with no reaction (the answer first);
  - after a yes, 'Okay' 27%, 'Thank you' 7%, 'All right' 6%, 'Perfect' 2%;
  - after plain information, 'Okay' 17% of all turns.
- 'Sorry' / "I'm sorry" opens 0.94% of turns. The same speaker says it two turns running 46 times in 335,306 pairs.
  When people do say it, it is mostly to hear something again ('Sorry?' alone 19%).
- People DO repeat 'Okay': the same reaction opens turn i and turn i+2 in 20% of cases, and 'Okay' -> 'Okay' in
  35%. Each one sounds different from a person. Hers is the same voice rendering every time, so lesson 2 is
  stricter than people are, as the lead asked.
- These transcripts keep almost no fillers: 0.08 'um' / 'uh' / 'mm' per 1,000 words, where people say several per
  100. **They cannot measure 'um'.**

**Sarah.** Robot calls #190-#308, 296 model turns, from the existing diag logs (sarahtiming-d5, sarahteach-l1 and
earlier) plus sarahacks-d1. #309-#315 are left out: those were the empty-reply FALLBACK flood, which I reported and
the lead fixed in release 0030.
- 52% of her turns open with a reaction (#266-#308), close to people's 45%. The mix is off:
  - 'Got it' is 27% of her own reactions and 19% of all the reactions she says;
  - 'Okay' is 9%;
  - 'Sorry' opens 26% of her model turns (#266-#308: 28%).
- Misfits:
  - 'Right.' to "the boiler's gone at home" (#271);
  - 'Sure.' to "I get ten of these calls a day" (#270);
  - 'Mm, okay.' to "I'm in the middle of something" (#311 #315);
  - 'Got it, thanks.' in front of answers (#249 #255 #257 #307).
- The same first word as her line before: 26 of 296 (8.8%), 'Sorry' 15 of them (#227 x3, #257 x3).

## What changed (one commit per lesson; every switch takes true / false / robot, default robot)

| commit | lesson | switch |
|---|---|---|
| 6beebf16 (1/) | **Her reaction fits what they said.** `acks.heard_kind` sorts what they said into question, busy, trouble (a problem of theirs), no, yes (a clean yes said at the start; misheard words never earn warmth), news, thanks or info. A reaction that misfits becomes one that fits: 'Okay.' to information, 'Lovely.' to a yes (then 'Great.', then 'Okay.'), 'Oh no.' / "Ah, that's a pain." to a problem, 'Oh right.' to news, 'Fair enough.' to a no, 'No worries.' when they're busy, and none in front of the answer to their question. | `voice.react_fit` |
| 27fbf91e (2/) | **Never the same opener twice in a row.** A repeated reaction becomes another that fits (never 'Got it.'). A repeated leading 'Sorry,' / 'Hi there,' / 'So,' / 'Yeah,' goes when a whole sentence of 3+ words is left. The agent's quick filler is never the word her last line opened with. | `voice.react_vary` |
| dcdc72a0 (3/) | **The quick reaction said while she thinks fits too.** This changes WHICH words only, never when or how often (SARAH-TIMING's; SendMessage to the lead was refused, so no timing was changed). The agent's filler (about 1 turn in 4, said at once before the model's words) follows the lesson-1 table. Before an answer it is 'Right.', never 'Mm, okay.' (Ray's BRAIN6 rule, which the filler had escaped). Grace's pre-made clip (real calls only): never 'Got it.'; before an answer only 'Right.'; 'Sure.' only to a request. No new clips: nothing new is spent. | `voice.react_filler` |
| d5516371 (4/) | **'Sorry,' only where a person says it**: to hear something again, or as the apology itself ('Sorry about the line', 'Sorry to catch you'). A bare leading 'Sorry,' on anything else goes ("Sorry, I'll keep it quick." -> "I'll keep it quick."). | `voice.react_sorry` |
| f7d7df39 (5b/) | **'Got it' (SARAH-WORDS: 11 per 100 of her turns, real calls 0.5)** becomes 'Okay.' after anything but a question (where lesson 1 already takes it off the answer), never twice running. | `voice.react_okay` |
| (8/, see git log) | **Teacher #10: fewer stock openers, more 'Okay'.** 'Fair point' / 'Fair question' came up 8 times on Ray's calls; on robots they sat right after her first reaction ('Mm, okay. Fair question. Um, ...'). In the real calls 'fair point' and 'fair question' open no turn at all (358,336 turns), 'good question' 0.009 a hundred, 'that's fair' 0.001, while 'Okay' opens 16 a hundred. A stock opener ('Fair question.', 'Yeah, fair point, ...', "That's fair, ...", "That's a good question.") becomes the reaction that fits: none before the answer to their question, 'Fair enough.' to a no, 'Okay.' otherwise, and her own 'Yeah,' is kept. Straight after her reaction or the filler, it just goes. To plain information 'Right.' / 'Sure.' become 'Okay.' too, never twice running (a request like 'Hang on' keeps its 'Sure'). Replayed #190-#308: 'Okay' 9% -> 32% of her reaction-led turns (real 40%); stock phrases in her first two sentences 9 -> 6 (the rest sit mid-sentence, after content). | `voice.react_stock` (stock), `voice.react_okay` (Okay) |
| 64d56672 (7/) | **'Got it' gone on every call** (lead's approval; none of it is a fixed line). `script.REACTIONS` starts with 'Okay.' instead of 'Got it.', so `vary_reaction`'s swap is 'Okay.', or 'Ah, right.' after an 'Okay'. `agent.ACK_PHRASES` (Grace's clips) is now 'Mm, okay.', 'Right.', 'Okay.', 'Sure.', and `naturalness.ACK_TAGGED` tags 'Okay.' [warmly] in place of 'Got it.'. SARAH-FLOW's name-dropped line is `acks.plain_ack`: 'Okay.', or 'Right.' / 'Fair enough.' so it never shares a word with the filler before it. The model's own 'Got it' (first sentence and the move-on reply) becomes 'Okay' (or 'Right' after an 'Okay', or nothing before an answer) on every call. **The 'Okay.' clip costs about 14 ElevenLabs characters ('[warmly] Okay.') to make, once, and is then kept on disk by voice + model + settings + text.** It is made only once limits `voice.ack_okay_clip` is true. Until then the agent plays the other three clips, and nothing else is remade (they are on disk already). | the clip: `voice.ack_okay_clip` (default off; lead sets true after UK midnight); the rest: every call |
| aff429ff (6/) | **'Got it' fixed at the source** (Ray's test call #23 T28: "Why did you say 'Got it'? ... like 'Okay, let me explain to you'"; the lead approved changing this shared wording). The model's prompt no longer teaches it, on every call. SPOKEN_STYLE's reaction list now follows the rules above ('Okay.' to what they tell you, 'Lovely.' / 'Great.' to a yes, 'Oh right.' to news, 'Oh no.' to a problem, 'Fair enough.' to a no, 'No worries.' when busy, no reaction before an answer, "Never 'Got it.'"), and its 'um' example is "Okay. Um, how do you ...". HOUSE_RULES, SPOKEN_TIPS and the two session notes say 'Okay, thanks.' where they said 'Got it, thanks.'; ANSWER_TIPS' don't-stack example is 'Okay. Brilliant, thanks. ...'. Two lines that skip the first-sentence path follow the same rule behind the switch: the move-on reply after a missed word ('Got it, thanks.' -> 'Okay, thanks.') and SARAH-FLOW's 'Got it.' when a firm's name had to go ('Okay.', or 'Right.' / 'Fair enough.' after a filler, never 'Mm, okay. Okay.'). wording_approved() is still true: APPROVED_TEXTS and RAY_PROMPT are unchanged, and RAY_PROMPT never had 'Got it'. | prompt: every call; the two lines: `voice.react_okay` |
| b30458fe (5/) | **Teacher #12: 'Okay.' is her plain reaction to plain information** ('Got it.' / 'I see.' / 'Mm, okay.' / 'Right, okay.' -> 'Okay.', in her own words and in the filler; never twice running). 'Right.', 'Yeah' and the warm or sympathetic reactions stay. | `voice.react_okay` |

## Before / after (robot turns #190-#308 replayed offline through the new code)

| measure | before | after | real people |
|---|---|---|---|
| reactions that misfit what was said (her own words) | 36 / 296 (12.2%) | 0 | - |
| filler turns whose filler misfits or repeats | 18 / 55 | 2 | - |
| 'Got it' share of her own reactions (lesson 1 alone) | 27% | 2% | < 0.3% |
| turns opening 'Got it' (lessons 1-5b, filler included) | 9.8 per 100 | 0.3 per 100 | 0.5 per 100 (SARAH-WORDS) |
| 'Okay' share of her reaction-led turns (lessons 1-5) | 9% | 22% | 40-56% |
| 'Okay' share of her reaction-led turns (lessons 1-8) | 9% | 32% | 40% |
| same first word as her line before | 26 / 296 (8.8%) | 3 (1.0%, content words only) | - |
| turns opening with 'Sorry' | 77 / 296 (26%) | 52 (18%) | 0.94% |
| ... of those, not asking to hear something again | ~29 | 4 | - |

What's left of 'Sorry' is her asking to hear garbled robot lines again (48). That is a hearing matter, not an opener
habit.

**Live after-numbers: not yet.** Diag sarahacks-d2 (20:54 UTC) found only 2 robot calls since #330, after the
server restart. #330 still said 'Mm, okay. Oh, no problem at all.' to "I'm in the middle of something". The same
turn replayed through this branch's session gives 'No worries. Um, is there a better time to try you ...?'. Re-run
on robot calls after the release that carries acks-3/4/5:
`leadbot voice.loopback --report --summary --since-id <first call after it>`, plus
`python3 -I /home/claude/scripts/sarahacks/openers.py` over its `--call` logs (parse_calls.py first).

**Where 'Got it' came from (fixed in lesson 6).** SPOKEN_STYLE (script.py, the model's prompt) lists 'Got it.' first among the
reactions, and its 'um' example is "Got it. Um, how do you ...". Session notes also tell the model "Say 'Got it,
thanks.'" (lines ~875 and ~1006). The code above converts it after the fact. Changing the prompt is left to WORDS
and the lead, because it is shared prompt text and other agents edit it; see OPEN DECISIONS 5.

## Tests

- `tests/test_sarahacks.py`: 155 tests. Each lesson's in-call tests were run against a detached worktree of
  origin/main with only `acks.py` copied in (old session and agent code); every lesson has tests that fail there
  (lesson 1: 5, lesson 2: 2 more, lesson 3: 3 more, lesson 4: 1, lesson 5: 2; 5b: 2 fail on the lesson-5 commit; 6: 9 fail on the 5b commit; 7: 8 fail on the lesson-6 commit; 8: 21 fail on the lesson-7 commit). The unit tests need `acks.py`, so
  they fail on main.
- After each merge with origin/main: test_sarahacks + test_b4_voice_briefed + test_loopback, 308 passed. Lesson
  6 also touched `tests/test_brain4_call13.py`: its fake model keys on the move-on note, which now says 'Okay,
  thanks.', so its MOVE_ON and the 'Okay, thanks. You can email us at' close were updated with that reason. Lesson 6
  run: test_sarahacks, test_brain4_call13, test_sarahflow, test_prompt35, test_b4_voice_briefed and test_loopback,
  421 passed.
- Lesson 7 changes code that other lanes' tests pin ('Got it' clips, swaps and replies). Those tests were updated, each
  with a SARAH-ACKS 7/ note:
  - test_humana_turns (3 clip tests; they set voice.ack_okay_clip);
  - test_voicev4, test_emotion_voice, test_humanc_erica (3);
  - test_sarahflow (4), test_sarahstyle (2), test_brain5_call14 (the move-on now says 'Okay, thanks.');
  - test_timing_turns (looks up the 'Okay.' clip).
- The full voice set (76 files, the lead's list plus every test_sarah*.py) gave 2,381 passed and 2 failed. The 2
  fail the same way on origin/main: test_smartturn::test_the_session_loader_records_why_and_never_raises and
  test_latency::test_robot_test_calls_use_the_same_voice_model_as_a_real_call.
- Lesson 8, full voice set after merging main (now with more files): 2,586 passed. The one failure,
  test_smartturn::test_the_session_loader_records_why_and_never_raises, fails on main too. test_sarahmood's hold-on
  test caught 'Sure, no rush.' -> 'Okay, no rush.' to 'Hang on'; fixed with a 'request' kind before it was pushed. Also
  test_ackguard + test_humana_turns (gap_filler), 53 passed.
- My mistake, once: a mistyped single-test command ran the whole suite for about 6 minutes on the shared box before
  I stopped it.

## OPEN DECISIONS (for Ray, via the lead)

1. Turn the six switches on for real calls (`voice.react_fit`, `react_vary`, `react_filler`, `react_sorry`,
   `react_okay`, `react_stock`: robot -> true)? Lead-facing words they add: 'Lovely.', 'Great.', 'Oh no.', "Ah, that's a pain.",
   'Oh right.', 'Fair enough.', 'No worries.', 'Okay.', 'Right.'. All but 'Oh no.' are already in her reaction
   lists, and 'Oh no.' is already in style's reaction patterns.
2. 'Um' after her reaction (Teacher #12: 18 of 47 turns): not changed. It is Ray's 'Erica' benchmark
   (`voice.style_um_rate` 0.6), and the real-call transcripts can't measure fillers (see above). If he wants fewer,
   lower `style_um_rate`.
3. For SARAH-TIMING: (a) robot calls never play Grace's clips (Piper voice), so lesson 3's clip half is tested
   offline only; (b) on a question the filler is still said (now 'Right.'), although 60% of real answers start with
   no reaction. Dropping it there would change the gap, so that is TIMING's call. (c) After a clip has played, the
   reply's own opening reaction is dropped only if it is Got it / Okay / Right / Sure / Mm (`agent.strip_reaction`),
   so 'Sure.' + 'Brilliant, thanks.' can still stack.
4. FALLBACK repeated ("The team will confirm that for you." x8 on #310): the line is fixed, so lesson 2 can't vary
   it. Saying it twice running is a FLOW / WORDS question.
5. Done in lesson 6, with the lead's approval: the prompt no longer teaches 'Got it'. This is prompt wording on
   every call, not behind a switch. Ray should know his firms' calls get it at the next release.
6. **After UK midnight (00:00 UTC):** set limits `voice.ack_okay_clip: true` in a bundle. The next agent start makes
   the 'Okay.' clip once (about 14 ElevenLabs characters) and keeps it on disk.
