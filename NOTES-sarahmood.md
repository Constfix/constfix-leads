# SARAH-MOOD - she reads the caller's mood and fits her turn to it (17-18 Dec 2026, wip/sarahmood)

Goal: Sarah reads how the caller sounds (curt, chatty, annoyed, confused or unsure, rushed, busy or holding on) and
changes her length, pace and warmth the way a person does:
- annoyed: shorter and calmer, sorry once, offer to leave it
- chatty: a touch warmer, still steering
- confused: slower and simpler, one thing at a time

How it works:
- `leadbot/voice/mood.py` (new) reads the caller's words and the length of their turns. Pure code: no extra model
  call and no new spend.
- `session.py` adds one short note for the model and applies a few code rules.
- Everything is behind **limits `voice.mood`**: `robot` (the default: robot calls only), `true` or `false`.

Matching a mood is for comfort and clarity, never for pressure. No note tells her to push, flatter or hurry anyone.
An annoyed, rushed or busy caller always gets a way out.

## Commits

| commit | lesson |
|---|---|
| 26367fae | **1/ Her length follows theirs.** A curt answer gets a short turn back: about 14 words, with the statement before her question cut at a comma so the question still fits. A chatty caller gets a "touch warmer, no extra length" note. |
| fb0d0f1a | **2/ Annoyed callers.** Wider detection, about 14 words, calm (social.py's tag rules now see it: no cheer, no laugh, no "um"), and an offer to leave it. **Sorry once a call** is enforced in code. Annoyed a second time: no pitch, one sentence, then Ray's close if nothing else is left. |
| e944a648 | **3/ Confused or unsure callers.** Wider detection (plus hesitant: two or more "um", "not sure" or "maybe"). About 14 words. In code, a list keeps two items and a statement over 8 words is split at ", and / so / but + subject". Note: "slow down, one thing at a time". |
| f480777b | **4/ Rushed callers** (the weakest mood on robot calls, see below). Wider detection. "Short of time" holds for the rest of the call. With two or more questions from them: the note says "answer each, in order, then stop", and in code her own question that turn is not said once she has answered. |
| b2497051 | 4b: the short-turn cut never stops inside a list, before "that sort of thing", or in an answer naming the areas we cover (found by an offline replay). |
| f7d2e85a | Merge with the 0043 bundle (the lead: it conflicted in session.py). Both sides kept: see "Pitch turn" below. |
| 824ae6a8 | **5/ "Hold on" / "I'm busy"** (Teacher's #6). Busy: one tiny reaction (5 words at most) and one plain question. An either/or keeps its first option, a better time. The apology and any extra statement go. SARAH-FLOW's flow is unchanged (one question, then the close). Hold on: one short sentence, no question, then she waits. If she has nothing short, she says "No worries." (an existing REACTIONS line). |
| 0fee4b38 | Merge with release 0122, resolved as the lead did. Two fixes so the rules still hold. First, WORDS / STYLE now hand over two sentences in one piece, so the short-turn cut keeps whole sentences while they fit. Second, the busy either/or is now picked before BRAIN6's "asked for time again" filter, which had dropped the whole question; the email option is kept when they already said yes to the time. 587 pass across test_sarahmood, test_sarahwords, test_sarahacks, test_sarahpitch, test_b4_voice_briefed and test_loopback. |
| (6/) | **6/ Annoyed WITH HER** (Ray's call #23: "why did you say got it?", "be more human", "why are you mumbling, bumbling", "did I ask you for that?"). `mood.frustrated()` reads it; AI questions never count. Note: one calm, short acknowledgement (the lead's "Fair enough, let me be clearer."), then exactly what they asked for, given properly. When they've just asked what the call is about, the note spells out what that answer covers. In code: no 'Got it.' first, no 'sorry' at all, no talk about her own muddling (`mood.self_blame`, which also counts as her one apology on any turn), no arguing ("You asked what this is about..."), no line said before (`mood.repeats`, fillers ignored; kept when they have just asked what the call is about), no 'um'. Her question waits until after the substance. If nothing is left: `CLEARER_ACK + CLEARER` once a call, then "Fair enough.", never FALLBACK. Being annoyed with her twice is not lesson 2's way out. Sequential replay of #23 (her own words as the model): apologies / self-blame 7 -> 1, words 370 -> 326. |
| (7/) | **7/ What a rushed or unsure caller really says** (the lead: misunderstandings a call since #266 - rushed 5.0, hesitant 2.33). In robot calls #320 #325 #334 she misread three things:
  - a request under the hedges ('Right, well... Um, I'm not sure. Look, send me something in writing', #325). This code read the second one as *chatty* and would have sent a pitch back. `_chatty` now excludes hedges and requests (`mood.wants_writing`). A hesitant turn that asks for something gets 'do exactly that first' with no 14-word cap. SARAH-OBJECTIONS' SEND_NOTE is still the address ask.
  - a half-sentence ('So what we'd want is... The thing is...', #334). New mood *trailing*: the note says let them finish, and in code she gets one short line of up to 5 words, or 'Go on.' (new wording, OPEN DECISIONS 9).
  - 'Look, I'm really rushed' (#320) read as curt or annoyed. It now reads as *rushed*, and that sticks for the rest of the call.
  A '...' counts as one hesitation, so 'Erm... yeah, go on.' reads as hesitant. |
| a61edcff | Merge with release 0208. WORDS 6/'s self-blame move-on and OBJECTIONS' restate and clear ask are kept. My 'clearer line' fallback now fires only when nothing of substance was said; a question or OBJECTIONS' ask stands on its own. Six expectations follow the combined behaviour, and a new test keeps the fallback covered. 923 pass. |
| (8/) | **8/ A busy caller gets about 4 words and a kind exit** (Teacher's #9). Real replies to 'hold on / busy / call me back' are median 4 words, 66% in 6 or fewer (n=2,335). Hers were 13+ words 11 times and still 9-16 after 5/. Now: her reaction is cut to its core ('Oh, no problem at all.' -> 'No problem.'), with no 'um'. Her one question, if it runs past 7 words, becomes "When's a better time?", or "Shall I email instead?" when a time ask would be dropped. That is new wording, OPEN DECISIONS 10. A short question of her own is kept. SARAH-FLOW's kind exit follows unchanged. The four robot replies: 24-29 words -> 4-6. |

## Numbers

**Real calls** (AIxBlock home-service, read-only, `python3 -I` scripts in /home/claude/scripts/mood/; only numbers were
taken, no sentences):

| what | real people |
|---|---|
| the asker's next turn after a 1-2 word answer | median 8 words, p75 14 |
| ... after an answer of 15+ words | median 10, p75 20 |
| how closely one turn's length follows the last (rank corr) | 0.05 |
| next turn after a short "hold on / one sec" | median 7 words (p25 3, p75 12) |
| next turn after "call me back" | median 7.5 |

- 8,092 question -> answer -> next-turn triples from 4,000 calls.
- Turns were split the SARAH-TEACH way, with no speaker labels, so these numbers are approximate.
- The "hold on" and "call me back" rows come from 6,000 calls. The teacher's own figure for those replies is a median
  of 4 words.
- People follow the other side's length only a little. They stay short either way.

**Robot calls #266-#308, before** (85 model replies, taken from the existing logs sarahtiming-d5 and sarahteach-l1):

| what | Sarah |
|---|---|
| her reply after a 1-3 word answer | median 14 words |
| ... after 4-9 words | 20 |
| ... after 10-14 words | 25 |
| ... after 15+ words | 21 |
| how closely her length follows theirs (rank corr) | 0.35 |
| annoyed caller lines (6) | social.mood caught 0; her replies median 25 words |
| model apologies | 3 in #274, 2 each in #285 and #308 |
| busy replies (#280 #298 #299 #306) | 20-29 words with an either/or |
| rushed (#272) | asked "which areas" 3 times while she asked her own questions |

The lead's figures since #266: rushed callers had 5.0 misunderstandings a call and hesitant callers 2.33. These were
the weakest moods.

**Offline replay, after** (the code only). Her real words from #266-#308 were fed back as the model's output, with mood
on and with mood off:

| what | mood off | mood on |
|---|---|---|
| busy turns (4) | 22.5 words (median) | 11.5 ("Okay. Is there a better time I could try you?") |
| rushed turns (11) | 20 | 16 (no detour question after answering) |
| apologies across all 88 turns | 8 | 5 |
| all turns | 17 | 16 (median) |

- Turns with no mood read: unchanged (49 of 49).
- The notes' effect on the model can't be replayed. It needs live robot calls.
- Curt turns in these calls are mostly the pitch turn, which stays SARAH-PITCH's (see "Pitch turn" below).

**After, live:** not measured yet. The branch has not been released, because the 0043 merge conflicted. After the
release, check:
- `leadbot voice.loopback --report --summary --since-id N`: the per-mood lines, rushed and hesitant misunderstandings
  a call, and the "vs real people" line.
- `voice_reply_filtered` events, `why`:
  - "sorry again"
  - "rushed: no question back"
  - "busy / hold on: kept it short"

**Diag:** I used 1 request, `sarahmood-d1` (calls #309-#332). It had not come back by the end of my run, and those
calls were in the Opus empty-reply period anyway.

## Pitch turn (merge with SARAH-PITCH)

The pitch turn (30 words, ending on the ask) stays SARAH-PITCH's for a curt or chatty caller. On a pitch turn the
curt / chatty note is left out.

An annoyed, confused, unsure or rushed caller gets the short turn even on a pitch turn: their comfort comes first. An
annoyed caller who is annoyed a second time never gets a pitch turn.

## Tests

- `tests/test_sarahmood.py`: 86 tests. Each lesson's tests were run against a detached worktree of the commit before
  that lesson, and the new ones fail there:
  - 1/: 3 session tests fail on main.
  - 2/: 2 session tests fail on 1/'s session; the annoyed reading fails on main.
  - 3/: 1 fails on 2/'s session with the new mood.py; the confused reading fails on 2/.
  - 4/: 7 fail on 3/, including the #272 replay.
  - 5/: 9 fail on the code before it.
- After the last merge, these pass: `tests/test_sarahmood.py`, `tests/test_b4_voice_briefed.py` and
  `tests/test_loopback.py`, 284 in all. `tests/test_sarahpitch.py` also passed after the conflict merge (335 with the
  three above).
- Mood is off in every other test file, because their call tokens are not robot tokens, so no conftest change was
  needed.

## Hard lines

None crossed:
- No fixed line changed (APPROVED_TEXTS, RAY_PROMPT, APPROVED_SHA).
- The unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH and the persona gates are untouched. The apology cut, `plainer`
  and `one_option` never touch a line about her being an AI or assistant (tests pin it), and "are you a robot?" after
  "hang on" is still that question.
- The opt-out close is untouched. Annoyed-again and busy both end in Ray's close.
- No voice change, no new spend, no outward action, no phone numbers.
- No sentence from the real-call set was copied into a prompt, a line or a test.
- `mood.py` does not import `human_reference`.

## Open decisions (for Ray / the lead)

1. **Real calls:** `voice.mood` stays `robot` until the robot numbers are in. Then `true`.
2. **Sorry once a call:** her second apology on a call is cut, or the sentence goes. "Sorry, what was that?", "sorry
   to hear that", the re-open line and AI lines are never touched.
3. **Annoyed twice:** no pitch, one sentence, then Ray's close (contact + opt-out). This matches FLOW's "can't talk"
   twice.
4. **Busy either/or:** it keeps "a better time", because Ray's prompt says to agree a better time. If they already said yes to
   the time, it keeps the email option, because BRAIN6 would drop a second time ask.
5. **Rushed with two or more questions:** she answers and asks nothing back that turn.
6. **Hold on:** after her word ("No worries." or her own short one) she waits. The still-there check (TIMING's
   STILL_THERE) may say "Hello? You still there?" too soon during a real hold. This is for TIMING.
7. **Pitch turn precedence** (above): please confirm with SARAH-PITCH.
8. **New wording, behind `voice.mood` (robot calls and Ray's test phone):** if a reply to a caller annoyed with her has nothing left, she says "Fair enough, let me be clearer. We're ConstFix, a London repairs and maintenance firm, and we'd like to be on your contractor list for repairs in your blocks." (`mood.CLEARER_ACK` + `CLEARER`, once a call; after that "Fair enough.", an existing reaction line). The acknowledgement is the lead's wording; the rest is mine, built only from approved facts. Ray to approve before real calls.
9. **'Go on.' after a half-sentence** (`mood.TRAIL_REPLY`, behind `voice.mood`): said only when her own reply had nothing of 5 words or fewer. New wording.
10. **The short busy question** (`mood.BUSY_Q` "When's a better time?" / `BUSY_Q_EMAIL` "Shall I email instead?", behind `voice.mood`): it replaces her question only when hers runs past 7 words. New wording.
11. **Model notes:** the mood notes are new guidance text, not fixed lines. The model writes its own words from them.
   They are listed in `mood.NOTE` / `ANSWER_ALL` / `AGAIN`.
