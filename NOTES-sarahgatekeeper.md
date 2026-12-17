# SARAH-GATEKEEPER: the front desk (18 Dec 2026, lane YOU)

Branch `wip/sarahgatekeeper`. One commit per lesson, each merged with origin/main and pushed:

| lesson | commit (after merge) | what |
|---|---|---|
| 1 | fa2005d4 (b52568da) | The person is out or a message is offered: a short message or the best email. Never the FALLBACK, never pushed past. |
| 2 | 8af59851 (1da0496a) | Quiet on hold: the real calls' hold phrases are recognised, and the same receptionist coming back is answered. |
| 3 | 77128aa5 (nothing new on main to merge) | After a transfer, the new person gets a fresh short intro and her own questions. |
| 4 | ce4e37c6 (c346ac46) | The screener hears who and why in one short line. This is new wording, robot calls only. |
| merge | 5f55ee10 | origin/main (release 0043) merged in. session.py imports both `acks` (main) and `gatekeeper` (mine). For test_sarahflow.py and NOTES-sarahflow.md (not my files) main's side was taken. |
| 5 | 9a9908d4 (d3dedea2) | The desk passes the message on, not her. Her message is one sentence and keeps her name (SARAH-TEACH #10). |
| 7 | c548d97c (merge db62b5af) | SARAH-TEACH #15: when reception offers to take a message - who she is and what we do in one statement, then Ray's close in code (our email, the opt-out, "Thanks, bye."). |
| 6 | b73c5315 (c153ab45) | SARAH-QA's "hold" robot (#366, #367): the rest of a hold line keeps her quiet on hold; the receptionist back from a hold is the front desk; no selling to a desk; never ask for an email twice. |

Goal: she gets through a front desk as smoothly as a good human caller. She gives a short, clear reason, waits on hold, restarts cleanly after a transfer, and leaves a brief message or asks for the best email. She never invents a name or reason and never pushes past a no.

I read NOTES-sarahflow.md first. The who-line loop work is not redone: SARAH-FLOW's `_who_again` guard still applies, and the screening line's note starts "asked who is calling", so the guard sees it.

## Evidence

**Robot calls with gatekeeper moments** (other agents' diag logs, already on diag-results: sarahtiming-d5 #266-#284, sarahteach-l1 #285-#308, sarahflow-5):

- **#307 (school reception):**
  - "Who's calling, please?" was misheard as "Please call in.", so she asked "is this the property office?" (a hearing problem, not this lane).
  - "I'm on reception, so I can take a message, but the premises side is out on inspections today" got "Okay. The team will confirm that for you." Her own "today" was blocked as a time and the reply was replaced by FALLBACK. This happened twice (T4, T6).
  - She then gave the pitch twice more and asked "Who looks after contractors there?" of someone who had just said that side was out.
  - Judge: naturalness 40/100. The robot's fix: "acknowledge what the receptionist said".
- **#265 (healthcare reception):** "Hello, Example Healthcare, reception." got "sorry to catch you on reception ... is now alright?", which asks a screener for their time.
- **sarahflow-5 (procurement desk):** "Send me what you've got and I'll pass it on." got three different email asks, then a muddle.
- **No robot ever puts her on hold or transfers her to a new voice.** The GameMind gatekeeper (`robot_knowledge` `with_gatekeeper`, every third researched-persona call) only screens, in the same voice. So lessons 2 and 3 are proven by unit tests only. A request for QA or TEACH is below.
- **My own diag** `sarahgatekeeper-d1` (`--report --summary --since-id 309`; 1 of my 6 requests) covered calls #309-#322, 14 scored, 4 with no FAIL. Naturalness median was 12: this was the Opus empty-reply period, when "The team will confirm" was said again and again, since fixed on main.
  - Only 3 were researched-persona game calls (letting agent, school estates, RMC), and the summary printed no transcripts.
  - So there is no new front-desk evidence from it; this needs to be re-checked after release.

**Real calls** (AIxBlock home-service, 11,405 calls, `/home/claude/scripts/gatekeeper/gk_measure.py` run with `python3 -I`). Only numbers and phrase counts were taken; no sentence was copied. The same numbers are in the `gatekeeper.py` docstring.

- **Hold phrases (14,412 in all):**
  - "one moment / just a sec": 6,511
  - **"let me check / I'll check": 4,943**
  - "can you hold / put you on hold": 1,860
  - "bear with me": 481
  - "hang on": 308
  - "transfer / put through": 309
- **How long the line goes quiet after a real hold (3 s or more of silence):**
  - median ~10 s ("one moment" 9.6 s, "can you hold" 10.2 s, "let me check" 7.3 s)
  - p75 14-24 s, p90 24-52 s
- **How often the silence after a hold phrase reaches each length:**
  - 6 s or more (the still-there timer): 29%
  - 10 s or more: 20%
  - 30 s or more: 5%
  - 60 s or more: 2%
  - 180 s or more (HOLD_MAX_S): about 0%
- **First words back after a hold of 6 s or more:**
  - mostly "okay / so / right" or straight to the news: 3,900 of 4,238
  - a bare "hello": 116
  - "this is / speaking": 96
  - "thanks for holding": 83
  - "still there?": 17
- **After a transfer:** the new person opens with "this is / speaking / how can I help". The caller's re-intro is short, median 15 words. That sample is small (n=12).
- **Answers to "who's calling / what's it regarding":** median 6 words, p75 11, p90 17.
- **After "not available / can I take a message?":** "okay / thanks" 135, a short message (name and reason) 80, asking for the best email or number 49, asking when they're back 27.

## What changed

All of it is in a new module, `leadbot/voice/gatekeeper.py` (detection and model notes; one new fixed line, robot calls only). It has small hooks in `session.py` and `agent.hold_turn`. Switches:
- `voice.gatekeeper` (default true) covers lessons 1-3. They add no new fixed wording: only the model's own words under notes, Ray's approved lines, or HOLD_OK.
- `voice.gatekeeper_who` (default 'robot') covers lesson 4's new line.

### Lesson 1: the person is out, or a message is offered

The front-desk detector `gatekeeper.front_desk` matches:
- "she's out on inspections", "he's in a meeting", "nobody's in"
- "can I take a message?", "I'll pass it on"
- "email the general inbox"
- "we don't put sales calls through"

A first-person "I'm in a meeting" stays SARAH-FLOW's `cant_talk`.

**The note** (`desk_note`) tells the model:
- no pitch
- don't ask who looks after contractors, to speak to someone else, when they're back or when to ring
- leave a short message (Sarah from ConstFix, London repairs and maintenance, hoping to get on their approved contractor list), then ask for the best email
- never a day or time, and never anyone's name
- if they won't put sales calls through: thank them and [END]
- if an email was already given: thank them and [END]

**In code, on a desk turn:**
- Her sentences that push past the desk are dropped (`gatekeeper.pushes`).
- A sentence blocked for "time or date", "booking", "asks for a name" or "arrival promise" is dropped and the rest is said. It is no longer replaced by FALLBACK.
- If nothing is left, Ray's close is said (our email and the opt-out), never "The team will confirm that for you."

### Lesson 2: quiet on hold

**`agent.hold_turn` also recognises the real calls' phrases:**
- "let me check if she's in"
- "hang on, I'll just get her"
- "I'll put you on hold"
- "give me two secs"

These wider phrases count only as the last clause of the line, so "I'll see if we need anyone, send me an email." is not a hold. Before, these went to the model, and about 6 s into a hold (real median ~10 s) "Hello? You still there?" went out over it. While on hold the existing `on_hold` state already blocks still-there and backchannels.

**Other hold fixes:**
- A line that also asks who's calling or what it's about is never a hold. Before, "Hold on, who's calling please?" got "Yes, of course." and silence.
- **The same person back** is answered as an ordinary turn, with lesson 1's note, and never gets the opening again. Before, "Hi, sorry, she's in a meeting, can I take a message?" matched NEW_PERSON ("hi") and got the opening. This covers:
  - their news about the person she wants, or a message offer
  - "sorry about that"
  - "still there?"
  - a bare "Hello?" after a "let me check"
- **A new person** is recognised by "Jo speaking", "this is …", "how can I help?", or a bare greeting after a put-through.
- Back with another "I'll put you through", she goes on hold again.
- A `holds` count goes into the call metrics, next to `held_s`.

### Lesson 3: a fresh short intro after a transfer

The new person still hears the approved opening for their briefing state. For a briefed call that is "Hi, it's Sarah from ConstFix, have you got two minutes?"; for an unbriefed one, the full assistant opening, so the disclosure is kept.

On their first reply, the model is told they've heard only her name and ConstFix. It must not repeat what she told the front desk and never give the whole pitch: one short sentence on why she's calling, then one question.

What she asked the front desk no longer counts as already asked, and the check budget restarts for the new person (`gatekeeper.since_put_through`, used by `_asked_questions` / `_checks_used`). Before, "never ask again: adding us" carried over from the receptionist to the decision maker.

### Lesson 4: a short, clear reason to the screener

A briefed who-question with screening words goes to the new line `gatekeeper.SCREEN_WHO`. Screening words: "reception", "switchboard", "what's it regarding / about", "how can I direct your call".

The line is "It's Sarah from ConstFix, a London repairs firm. It's about getting us onto your contractor list." It is 16 words; real answers run median 6, p90 17. It replaces BRIEFED_WHO ("... Have you got two minutes?", 15 words, no reason). Asked again, SARAH-FLOW's who-loop guard applies as before.

**This is NEW lead-facing wording:** `voice.gatekeeper_who` defaults to 'robot', so real calls keep Ray's BRIEFED_WHO.

"And what's it regarding?" on its own (no who-question) gets a note: one short reason, no "two minutes?", no pitch.

### Lesson 5: the desk passes the message on, not her (SARAH-TEACH #10)

Robot #307 T9: "Sure, um, I can pass it on." She took the receptionist's role. The teacher counted 886 real calls where a front desk takes a message; the caller gives the message in a sentence.

My own count (`/home/claude/scripts/gatekeeper/gk_message.py`) found 408 clear message offers in 11,405 calls. After them:
- the caller's reply is median 15 words (p75 20)
- it is one sentence in 46% of cases and two in 21%
- in 0 of 408 did the caller say "I'll pass it on / take a message / let him know" back

What changed:
- **The desk note** now asks for the message in ONE sentence of about 15 words, then the best email, then thanks. It also says plainly that they pass it on, not her.
- **On a desk turn, her sentences that take the desk's role are dropped** ("I can pass it on", "I'll let her know", "I'll take a message"; `gatekeeper.takes_role`). Asking them to pass it on ("Could you pass on that ...?") is kept.
- **Her name stays in the message.** When the desk has offered to take a message, SARAH-FLOW's "intro already heard" cut no longer removes "It's Sarah from ConstFix" from it. Without that, the #307-style message had no name or firm in it.
- `SCREENS` also catches "what the call is about".

### Lesson 6: SARAH-QA's "hold" receptionist (robot #366, #367, diag `sarahgatekeeper-h1`)

The lessons were live since release 0122. Two "hold" robot calls and three "game" calls (one, #369, a screener) came back. They show what still went wrong.

**#366, the hold heard in two pieces.** "Hold on, please, I'll see if they're free." came in as "Hold on there." She said "Yes, of course." and went on hold. Then the rest of the line arrived, misheard as "Teeth, I'll see you there, freeze.", and ended the hold. What followed:
- "Sorry, didn't quite catch that, say again?" into the hold
- "Hello? You still there?" 13 s in
- then the close, and she hung up while still on hold

Scorer: "talked into the hold" FAIL, "hung up while on hold" FAIL.

**#367, the hold heard in three pieces:** "Hold on." / "Please." / "I'll see if they're free." What followed:
- "Thanks." into the hold, and "Yes, of course." twice
- Back from the hold, the receptionist said "Sorry. The premises officer is up today." ("out" was heard as "up"). That got a 17 s pitch to the receptionist about photos and itemised invoices.
- After "Can I take a message?" her one-sentence message was good.
- After "Okay, I'll pass that on." she said "it's worth mentioning we're CHAS and SafeContractor accredited", then the close.

**#369 (screener).** "Who's this, and what's it about?" got the new screening line, which worked. The judge, the decider robot and the bug-hunt issues on that call are other lanes'.

What changed:
- **The hold tail.** A short caller segment (12 words or fewer) within 5 s of going on hold keeps her quiet on hold (`gatekeeper.hold_tail`, `HOLD_TAIL_S`). It is logged in the transcript as "on hold: the rest of their hold line". It never covers news ("she's not in"), a new person, a question, an AI question or a goodbye. A "put you through" inside the tail marks the hold as a transfer.
- **Back from the hold is the front desk.** The same person's first line after the hold gets `BACK_NOTE` whatever the hearing made of it: answer in a few words, give a one-sentence message and ask for the best email if the person isn't free, don't pitch. A blocked day or time is dropped there, never FALLBACK.
- **No selling to a desk.** On a desk turn or a back-from-hold turn, a sentence with proof points or extras is dropped: accredited, CHAS, SafeContractor, DBS, photos, itemised, warranty, insured, "worth mentioning", emergencies and the like (`gatekeeper.selling`). The one-sentence message and the email ask are kept.
- **Never ask for an email twice.** "I'll pass that on" after she has already asked for an email gets a note to thank them and [END], so the close follows. She doesn't ask again.

### Lesson 7: who, what, our email, then thanks (SARAH-TEACH #15)

The teacher's archive sweep found message-taking in 886 of 11,285 home-service calls and gatekeepers in 45 of 4,004 outbound calls. The robot case is #307.

Their lesson: when the front desk offers to take a message, give one sentence (who and what), the email, then thanks.

**Before** (lessons 1-5), on a message offer she gave one sentence, then asked for THEIR best email. That cost another turn, and after "I'll pass that on" she sometimes asked again.

**Now:**
- **Her message.** When reception offers a message ("can I take a message?", "I'll pass it on"), the model gives ONE statement: who she is and what we do. The note forbids a pitch, a question and an email ask.
- **Then the close.** Ray's approved close follows in code: "You can email us at sales@constfix.co.uk, and if you'd rather we didn't call again, just say and we'll take you off our list. Thanks, bye." That gives our email, the opt-out (PECR) and the thanks.
- **No email ask.** An email ask in her reply on that turn is dropped (`gatekeeper.asks_email`).
- **"She's out" with no message offer** still gets the message plus an ask for the best email (lesson 1). An email already asked is never asked again (lesson 6).
- **After her close, "Okay, I'll pass that on."** ends the call; she already said "Thanks, bye." It is no longer sent to the model as SARAH-FLOW's "talks on after the close". This is a one-line exemption in FLOW's `_talks_on`.
- **Never the close twice.** On a desk turn where nothing usable is left after her close was heard, FLOW's plain "Goodbye." is said, never the close again and never FALLBACK. I found this while testing: the close was being said twice.

Trade-off: on a message offer we no longer get THEIR email, so there is no follow-up email for that firm. Our email is given instead, as the teacher and the lead asked.

## Tests

`tests/test_sarahgatekeeper.py` has 80 tests (51 after lesson 4, 61 after lesson 5, 77 after lesson 6, 80 after lesson 7). Lesson 7 changed what a message offer gets, so four earlier tests now expect our email and the close instead of an ask for theirs. Each lesson's behaviour tests were run against the commit before that lesson (a detached worktree with the module copied in):

| lesson | tests that fail on the code before it |
|---|---|
| 1 | 3 (FALLBACK / push / refusal) |
| 2 | 8 (5 hold phrases, hold over "who's calling?", same receptionist back, hold again) |
| 3 | 1 (transfer note + asked-questions reset) |
| 4 | 5 (3 screening lines, the who-loop guard, the regarding note) |
| 5 | 1 (#307 T9: no "I can pass it on"; the message keeps her name; the one-sentence note) |
| 7 | 4 (a message offer gets who + what + our email + thanks; the #307 lines; the hold robot's "same" flow ends without the close twice) |
| 6 | 6 (#366 hold tail, #367 split hold, a transfer in the tail, #367 back from hold, no CHAS to a desk, the email not asked twice in the hold robot's "same" flow) |

The rest are detector tests and regression guards: ordinary lines are not desk lines, a turn that wants her answer is never a hold, the switches off give the old flow, and real calls keep BRIEFED_WHO.

As the task asked, I ran only `tests/test_sarahgatekeeper.py`, `tests/test_b4_voice_briefed.py` and `tests/test_loopback.py`, plus `tests/test_sarahflow.py`: its conflict was resolved to main's side, and lesson 5 touches the intro cut. After the 0043 merge and lesson 5: 320 passed. After lesson 6: 350 passed. After lesson 7: 353 passed, plus 273 in test_sarahqa, test_sarahsmalltalk, test_sarahwords and test_brain4_call13 (because of the `_talks_on` touch). The hold tests in test_humana_turns, test_openingfix, test_sarahqa and test_timing_turns also pass (14). I also ran the hold tests in `tests/test_humana_turns.py` (`-k hold ...`) and `tests/test_openingfix.py -k hold`, because lesson 2 changes `hold_turn`; all pass. `script.wording_approved()` is still True. I did not run the full suite or the call bench.

## Numbers before and after

- **Before:** the moments listed under Evidence (#307 T4/T6 FALLBACK, its push past the desk, #265's "is now alright?" to a receptionist), and the real-call hold numbers. Most real holds outlast the 6 s still-there: the median quiet after a real hold is ~10 s and the p25 is ~5-6 s. "Let me check" and "hang on" alone are 5,251 of the 14,412 hold phrases (36%). Before this branch, the only one of these recognised was "let me see if she's free / in / around".
- **After:** not measured live yet (no release has carried this branch). Watch `leadbot voice.loopback --report --summary` on gatekeeper calls (every third researched-persona game call) for:
  - "The team will confirm that for you." after a desk line
  - pushes past "they're out"
  - the screening line on robot calls
  - once QA or TEACH add a hold/transfer robot, `holds`, `held_s` and `still_there_wrong`

## Requests for other lanes (SendMessage to the lead was refused after lesson 1, so they go here)

- **QA / TEACH:** a robot receptionist that really puts Sarah on hold and transfers her. Silence or hold music for 5-50 s, matching the real numbers (median ~10 s, p90 ~30-50 s), sometimes "let me check if she's in", then either the same voice back ("she's in a meeting, can I take a message?") or a second Piper voice opening "Facilities, X speaking". Today's gatekeeper persona only screens, in one voice.
- **TIMING:** `still_there` (agent.py) is right to stay silent while `on_hold` is set. On a hold she doesn't recognise, the 6 s timer fires inside most real holds (median ~10 s; 29% of hold phrases are followed by 6 s or more of silence). An option for TIMING: after a caller line ending in "one moment / let me / hang on"-type words that `hold_ask` didn't take, wait ~15 s before the first still-there. HOLD_MAX_S 180 is fine: about 0% of real holds pass it.
- **FLOW / WORDS:** "Who shall I say is calling?" isn't in `script.WHO_CONFUSED`, so it goes to the model. Lesson 4's `SCREENS` knows it, but the who path is gated on `unbriefed_answerer` first.
- **HEARING:** in #307, "Who's calling, please?" was heard as "Please call in."

- **QA (scorer):** "introduced herself again unasked" fires on her message to a desk that offered to take one (#367 T15: "Just that Sarah from ConstFix ... would love to get on your approved contractor list"). It also fires on her answer to "Sorry, what was the name again?" (#369 T5). A message is "from" someone, and a name asked for is not unasked. Please exempt both.
- **FLOW / WORDS (#369 T5):** "What was the name again?" got the name plus a sales line and a DBS claim (judge: invented_fact; robot: "what was that about the checks?"). The real answer to "who's this?" is about 3 words (SARAH-TEACH #1).

## Open decisions (Ray / the lead)

1. **SCREEN_WHO wording** (lesson 4, robot-only now): "It's Sarah from ConstFix, a London repairs firm. It's about getting us onto your contractor list." Turn it on for real calls with limits `voice.gatekeeper_who: true`, or change the words. Ray's BRIEFED_WHO stays for real calls until then.
2. **A front desk that says the person is out:** she leaves a short message and asks for the best email. She never asks when they're back or when to ring again, because that answer is a day or time, which she can't say back, and she can't book a call-back. A human sometimes asks "when's best to catch her?" (27 of ~625 real cases). Say if you want that allowed.
3. **Unbriefed transfer:** the new person hears the full approved unbriefed opening again (disclosure plus body). A shorter option is `OPENING_UNBRIEFED` alone, which keeps the disclosure up front and drops the body. Unchanged, because the disclosure lines are Ray's.
4. **Caller words with names stay in the transcript:** "Facilities, Jo speaking." is stored as the caller said it, as all caller words are today. Sarah never asks for, says or is prompted with a name; the notes say so and check_reply's "asks for a name" is kept. If the NDA should also cover caller-volunteered names in stored transcripts, that's a wider change (not this lane).

## Hard lines

None crossed:
- The AI disclosure for unbriefed people is unchanged; the new person after a transfer hears the full unbriefed opening.
- "Are you an AI?" is still answered in code. A hold never swallows it: `asks_if_human` is checked before the opening, and a hold line that asks anything goes to the normal path.
- There are no human-life claims and no persona change.
- Ray's rules: no "Ray", no client or worker names, contact names are never asked for, logged by me or prompted; no times (a time sentence on a desk turn is dropped, never said); never book.
- `APPROVED_TEXTS` / `RAY_PROMPT` are unchanged (`wording_approved()` True). The voice is untouched. There is no new spend and no outward action.
- The real-call data was read-only, through `python3 -I` scripts in `/home/claude/scripts/gatekeeper/`; only numbers were taken.
