# SARAH-FLOW - the shape of a call (17 Dec 2026, evening)

Branch `wip/sarahflow`. Each fix was pushed as its own commit and released by the lead as it landed.
Goal: Sarah handles the shape of a call the way a good human caller does:
- she notices someone is busy and wraps up fast and politely
- she always reaches a proper close (her contact line + the opt-out offer, PECR)
- she never loops or repeats herself
- she handles "who is this?" naturally

Evidence: robot calls #14-#245, read through the diag channel (`--report --call N`, 4 requests).

## What changed

### 4c0cfcd2: busy callers, who-loops, gas (released 2325)

**1. Busy callers.** A caller who can't talk ("I'm in the middle of something, I can't really talk now", "bad time", "I'm driving", "I'm at work") gets `script.cant_talk`.
- She never pitches and never says "I'll be quick" (`keeps_going` drops those sentences). Her one kind question, a better time or an email for our details, is kept.
- With no question left, she says "I'll let you go." + Ray's close.
- A second "can't talk" means "I'll let you go." + the close, in code.
- Silence after her question means the close, not "still there?" twice (`wrapped_up` / `busy_wrapped`).
- Their answer to her question gets a note telling the model to add [END].
- A rushed caller who still listens ("make it quick", "go on", "I've only got a minute") is not `cant_talk`.
- Before: busy 5/5 calls had no close (#175 #203 #205 #212).

**2. No who-loop.** A who-question asked again right after her who line goes to the model. Its note says why she's calling, in plain words, and a repeat of the who line is dropped.
- Before: "Sorry, what?" x3 got the same line x3 (#189 #234 #241 #245), and "Who's this, and what's it regarding?" got it again (#195).

**3. Bad line.** Three caller turns in a row that didn't get her words ("Sorry, what?", "who's this?", "the line's rubbish") end the call with "I'll let you go." + the close.
- An AI question in that turn is still answered first.
- Before: a bad-line loop with no close (#198).

**4. Misheard who-questions** now get her name in code: "What is this?", "who did you say/see ...", "did you say you were" (#199 #207 #229).

**5. Gas line not fired by passing mentions.** It is no longer said for a boiler of the caller's own mentioned in passing ("boiler man due", "the boiler's gone at home", "a boiler clanking in the back") (#201 #208 #218).
- It is also not said again when they only say it back ("Right, so no gas.") (#206).
- A gas offer the model writes after the line was said is dropped, not replaced by the line again (#208).
- A gas question still gets Ray's line in code, every time.

### 929c953b: scorer, robot and judge (released 2325)

**6. "No close" is a WARN, not a FAIL, when the robot left her no turn.**
- When the robot's own 120 s limit ended the call mid-conversation (#193 #198 #200 #206 #208).
- When the robot hung up less than 1.5 s after its own last words with no Sarah audio after them (#173 #178).
- When she had a turn and didn't close, it is still a FAIL (busy #205-type calls).

**7. Repeats on request.** Saying a line again once after "Sorry, what?" / "say that again" / "I can't hear you" is not "repeated herself"; three times in a row still is.

**8. Robot goodbye.** After its own goodbye the robot waits up to 3 s for her reply, then hangs up when she stops.
- It used to hang up 0.5-0.8 s after its own words.
- A model-played caller says "Sorry, I've got to go. Bye." 15 s before its limit, so it is never cut off mid-call.
- An abrupt hang-up with no goodbye still happens at once.

**9. Bug judge.** Its rule now knows Ray's approved short close. Who she is was said in the opening, so no "no_close" for the approved close (#179 T6, #218 T6).

### e44c1fd7: interrupted close (released, d4288fe9)

**10.** Talked over near the end of her close, after the opt-out offer had gone out (by the transport's cautious estimate of heard words), she says "Goodbye." and the call ends. Before, the whole close was said again (#165 #235).
- Cut before the opt-out offer, the close is still said again (PECR).
- Scorer: her line said again once after being talked over is not a repeat.

### f00f1b1c: never the same sentence twice in one turn (released, 4fa4284d)

**11.** #235 ("Got it, thanks. Got it, thanks. Is it you who ..."): after a dropped check, `_move_on`'s note told the model to say "Got it, thanks.", so it said it again after hers. The move-on reply's opening reaction is dropped when she already reacted, and any sentence already said in the turn is dropped.

### 09a59091: gas line plus another question

**12.** A gas mention that comes with another question ("No gas or boilers. Do you cover Essex too?" #206; "... Then you? Same chap about the boiler contract" #241) is handled in two parts:
- Ray's gas line first, in code, as its own transcript line.
- Then the model answers the rest, with a note not to mention gas again. A gas offer in that answer is dropped; no FALLBACK.
- A gas question on its own is still the line in code.

### 9d4f18fb: busy reply never gets the FALLBACK

**12b.** A blocked sentence in her reply to a caller who can't talk (a call-back time, #256) is just dropped and the close follows. Before, it was replaced by "The team will confirm that for you."

### 85876e23: Ray's test call #18 (live, 19:38 UTC)

**12c. No third intro.** The opening was cut after "Hi, it's", then came "Hi, sorry, it's Sarah from ConstFix.", then the caller said "Hi. Hi, Sarah.", and the model answered "Got it. Hi there, yeah, it's Sarah, calling from ConstFix. Is now alright ...?".
- Once a line with her name has reached them, or they greet her by name, a model intro clause is cut (`script.drop_intro`): "Hi there! Is now alright for a quick chat?"
- No "Got it." in front of the reply to a greeting.
- A line that says she is an AI/assistant is never touched.
- If they ask who or her name, the intro stays.

**12d. No confirm loop.** In #18, "Myself, me" got "did you say it's you who handles contractors?", then "Yeah, I did." got "so it's you who looks after contractors.", then "Yes, I do." got "so you're the one who ...".
- "Myself, me" / "That's me" / "Yeah, I did." / "Hi, Sarah" are now known short answers, so they are no longer flagged as possible mishearings (`_KNOWN_SHORT`).
- After a yes to her check or her saying-back, a saying-back sentence (`script.recap`) is dropped and she moves to her next question (a note tells the model; `_move_on` applies the same filter).

The call's notes came from the live DB read-only: no turn was marked `unsure`; the check came from the soft misheard flag.

### Ray's test call #19 (live, 19:59 UTC, Scribe)

**12e. A firm's name is an answer.** "Who are you using at the moment for repairs?" got "Urang.", then "Sorry, what was that name again?", then "Urang." again.
- A 1-4 word answer with a name in it, right after she asked who they use / which firm / that name again, is no longer treated as unclear, surely misheard or odd (`session._firm_answer`).
- The model is told: that's their answer. No repeat, never the name back, nothing about that firm; move on.

**12f. Client-name block.** When a sentence names one of our clients ("... alongside Urang"), only that sentence is dropped and the rest is said, then the next step via the move-on path.
- If nothing is left, she says a plain "Got it." (an existing REACTIONS line), never the FALLBACK "The team will confirm that for you.", and the call doesn't end over it.
- Session.py only, as the lead asked (SARAH-STYLE is changing script.py).
- Reconciled with SARAH-STYLE 11/ (4d0ea42, merged in). There is now one client-name path, style's: the sentence goes and she moves on via `_move_on`. My separate block is gone.
- I kept the guards: a client's name dropped in the reply or inside `_move_on` never ends the call; with nothing left she says "Got it.", never FALLBACK.
- The firm-name-is-an-answer part (12e) stays. Style also drops "what was that name again?" as pressing for a firm's name.

### 5fd2224b: a dead line (lesson 2, 18 Dec)

**12g.** "Hello? You still there?" is said once; silence straight after it means the close. A second "still there?" in a call comes only after they spoke again (#179 T5, #218 T5, #270 T7, #271 T5: twice word for word, judged repeated_line / loop).
- Updated to the new rule: test_openingfix `..._still_there_once_then_the_close` and test_timing2 `test_real_words_still_allow_the_second_still_there`.

### 4c1aaa27: their own boiler (18 Dec)

**12h.** On a boiler of their own mentioned in passing, a model sentence that mentions it is dropped, never replaced by Ray's gas line (#271, judged missed_emotion).

Lesson 3 (busy "can't talk" twice means the close at once) has been in since 4c0cfcd2 (`_busy_again`).

### No stock line on a loop (18 Dec, robots #310 #312 #316)

**12i.** After the model switch, three bug-hunt calls (20:21-20:24 UTC) answered every caller turn with "The team will confirm that for you." 6-8 times in a row; naturalness 2-4/100.
- There was no filter note, so the model gave nothing usable at all. The cause is outside flow: the BRAIN agent's Opus switch (d0795469).
- Flow guard: with nothing usable twice in a row, she says "I'll let you go." + Ray's close. She never says the stock line twice running.

### Lesson 6, teacher's #1: "who's this?" short, the time asked once (18 Dec)

**12j.** The teacher's numbers: real people answer "who's this?" in about 3 words (87% use 6 or fewer). Sarah's who line ran 16 words + "Have you got two minutes?": in 5 of 9 calls they had already said yes, and 3 hung up next (#273 #279 #296). She asked for the time 21 times over 35 calls (4 in #285).
- A yes (or "go on" / "make it quick" / "what's it about?") after ANY of her time questions now counts. A later who line asking again no longer resets it.
- After that yes she never asks for the time again: not in the who line, which drops its "Have you got two minutes?", and not from the model in any wording ("is now still okay", "got a sec", "quick chat?").
- With `voice.who_short` the who answer is "It's Sarah from ConstFix." (the approved line's own first words).
  - Default `robot`: robot calls only.
  - **Open decision for Ray:** true for real calls.
- The unbriefed opening and its AI disclosure are untouched.

### Lesson 5: never re-ask what they already said (18 Dec)

**12k.** What a caller line has settled is now tracked (`session._answered`):
- who handles contractors ("myself", "the maintenance team")
- who they use (a firm's name, "our own team", "a few firms")
- whether they use contractors
- what kind of properties ("we manage blocks", "we're a lettings agency")

A question of hers that asks for any of these again, in any words and including a check ("did you say it's you who handles ...?"), is dropped (`_drop_why`: "already answered: ..."). The model is told what they've already said.
- Cases: Ray's #18 [7], #19's "which firm", the firm type.

### Ray's test call #20 (20:42 UTC): never the close twice, never mid-question (18 Dec)

**12l.** Ray's 15th turn, "Okay. What has..." (mid-question), went over the 14-turn cap (`MAX_TURNS`), so the close was said in code. He then talked over it three times ("Why you telling me your email?"), and each time the whole close was said again ("interrupted close").
- **The cap.** A question is answered first and the close follows in the same turn. An unfinished line ("What has...", "I said, um-") is let finish. Once any close was said, the cap (and the 255 s tick) never says it again. MAX_CALL_S still ends the call.
- **Talked over.** After a close, cut or whole, a question or more to say is answered by the model, never with the close again. A note says don't repeat our email or the goodbye.
- **Already heard.** Once the close's opt-out offer has been heard, any later ending (their bye, silence, the 300 s cap) is a plain "Goodbye."
- **Unchanged (hard line).** An opt-out is answered exactly as before. A goodbye over a close cut before its opt-out offer still gets the whole close.

### Ray's test call #23 (21:34 UTC, release 0122): said once, asked once, the reason before the ask (18 Dec)

**12m.**
- **(a) What we are, once.** "We're a London repairs and maintenance firm" (T5, T27, T33, T39, T41) is said once a call.
  - A later sentence loses that clause and keeps the rest, or goes if that was all it said.
  - When they ask "what's this about?" again, the model is told to give a new, fuller answer: what we'd do for them, plus why she rang.
- **(b) One time check a call.** After the opening asked (even when cut), "is now alright for a quick two minutes?" (T3) is never asked again.
  - A busy caller's "is there a better time to try you?" is a call-back question, not a time check.
  - After a yes to the time, any time question goes, as before (SARAH-MOOD relies on that).
- **(c) The reason before the ask.** "How does that work on your side?" before she has said what "that" is (T5, Ray's "What do you mean?") is dropped. The model is asked once more for why she rang + one question.
  - Applies to "does that make sense?" / "would that work?" too.
- **Tests updated to these rules (lead's lessons):**
  - test_sarahflow `test_ray_18_no_third_intro...`: straight to why after "Hi, Sarah".
  - test_b4_voice_briefed (the model's second "Have you got two minutes?").
  - test_sarahsmalltalk `test_an_ignored_how_are_you...`: no time re-ask.
  - test_brain2 `test_okay_thanks_right_after_the_opening...`: a move-on reply added.

### Ray's test calls #21 / #23: a real restart (18 Dec)

**12n.** "Let's start everything over", "Go back all the way. Introduce yourself first, then start" and "I'm waiting for you to start" got "Sure, let's go back to the start." with no restart, then the cap's close (#21 T17-T30).
- Now a restart request gets the same opening as the first one, in code:
  - **Briefed** (and Ray's test phone): exactly as the briefed gate gave it, no assistant line.
  - **Not briefed:** its opening, with the AI disclosure unchanged.
- The turn count and the flow's own state start again from there (`session._fresh()`): the time check, her questions, what they told her, "what we are", the pitch notes, and the model's history.
- Never reset: persona / AI-disclosure, opt-out and close state.
- An AI question in the same breath is answered truthfully first.
- After a close, "I'm waiting for you to start" restarts too.

### Teacher's sweep #1: never the goodbye on a hesitation (18 Dec)

**12o.** In Ray's #23, T30 "Here you have." (his 15th turn) started the close. In #21, T27 "Okay, waiting." got "Sorry, I'm not sure I caught that".
- A hesitation is now "they're waiting for her to go on". It never starts the goodbye, at the turn limit or as a "two unclear turns" close. Covers "Um...", "Okay, waiting.", "Here you have.", "Hmm.", "I'm listening.", "So?", "go on".
- It is never treated as a possible mishearing, and the model is told to carry on.
- A plain "Okay." at the limit still gets the close. A clear "Yes, go on." gets no hesitation note (it keeps LATENCY's prepared first reply).
- The shorter close after their bye stays Ray's decision.

### ab830047: robot hearing (robot only)

**13.** The robot no longer takes a lone "Bye." heard from Sarah before her close as her close. In #196 its whisper heard her 0.3 s "Mm." as "Bye.", and it hung up.

### Files
- `leadbot/voice/script.py`: cant_talk, still_listening, keeps_going, cant_hear, didnt_get_her, same_line, said_in, opt_out_offered, gas_aside, gas_recap, more_than_gas, mentions_gas; WHO_CONFUSED + 3 mishearings.
- `leadbot/voice/session.py`: `_fixed` (busy again / unheard streak / who again / gas lead / heard close), `_notes`, `hear_stream` filters, `wrapped_up` / `busy_wrapped`.
- `leadbot/voice/agent.py`: one change. The silence close after a busy caller starts "I'll let you go." and has its own note.
- `leadbot/voice/loopback_score.py`: `cut_off`, `repeated` on request / after being talked over.
- `leadbot/voice/robot_script.py`: the robot's goodbye wait, its pre-limit "got to go", and the lone-bye rule.
- `leadbot/voice/robot_bugs.py`: the judge's close rule.

## Tests
- `tests/test_sarahflow.py` (93) and `tests/test_sarahflow_score.py` (11) are new. Every fix's tests fail on the code before it; the rest are regression guards.
- `tests/test_loopback.py::test_a_game_caller_that_decides_to_go_says_it_then_hangs_up` was updated: the robot now waits for her close after "Not interested. Bye."
- All voice test files (every tests/test_*.py importing leadbot.voice, with the 4 deselects in AGENT_RULES): 3088 passed, 1 skipped (test_seasonal's once-a-call test fails on main too) (test_latency's robot-model test fails on main too) (with SARAH-STYLE 11/ merged in; test_sarahflow.py and test_sarahstyle.py pass together).
  - 2 tests fail the same way on main, both network-only (huggingface blocked here): test_smartturn.py::test_the_session_loader_records_why_and_never_raises and test_voiceb_loop_free.py::test_models_load_in_a_worker_thread_and_fall_back_to_the_loop.
- `script.wording_approved()` is still True: no approved text changed, and no new fixed wording. Sarah only uses LET_GO, CLOSE_SHORT, BRIEFED_WHO, GAS_LINE, GOODBYE; the rest is the model's own words under notes.

## Numbers
Before (robot calls #190-#245, release 2204, from the lead and the summaries):
- no close: 18 (busy 5/5, bughunt 8/17, game 5/8)
- repeated herself: 7 (#195 #206 #208 #234 #235)
- bug-hunt: no_close x22, repeated_line x9, loop x2, ignored_question x3

Where the cause was found in the transcripts:
- busy 5/5: her flow. Fixed (1).
- Game/bughunt no-close: mostly the robot's 120 s limit or its 0.8 s hang-up, so a scorer/robot artifact. Fixed (6, 8).
- 4 of the 7 repeats were the who line x3; 2 were the gas line; 1 was "Got it, thanks." twice. Fixed (2, 5, 11). Plus #165/#235's close repeat (10).
- Judge no_close on the approved close: judge rule (9).

After: release 2325's content went live with release 2331, deployed at 19:38 UTC (`status`).
- Calls #246-#265 still ran the old flow: busy calls #256 and #262 had none of the new notes and were still "no close".
- First calls on the new flow: #266 on (summary at 19:47 UTC).
  - 9 calls, 6 scored, 2 with no FAIL.
  - "no close before the end": 1 of 6. That call was #267, where Sarah never spoke on the line (an infra fail, not flow). Before: 18 of the 56 calls #190-#245.
  - "repeated herself": 0 (before: 7).
  - No "kept pitching after 'busy'".
  - Bug judge: repeated_line x2 and loop x2 (#270 T7, #271). Not read (the diag budget was used up), so they are the next thing to look at.
- The sample is small, so re-check with `leadbot voice.loopback --report --summary --since-id 266` once ~40 calls are in. Watch:
  - the busy persona (target 0 "no close")
  - "repeated herself"
  - bug-hunt no_close / repeated_line
- Later fixes, released after 2331 or still on this branch: e44c1fd7, f00f1b1c, 09a59091, ab830047, 9d4f18fb.
- The naturalness judge (new from NATURAL) puts these calls at median 40/100. Its top reason is "listening (missed what they said)", which is mostly hearing and timing, not flow.

## Lessons from 11,389 real calls (home_service_inbound, 18 Dec 00:20)
- **Method.** Read-only and aggregate. The script ran with `python3 -I` from /tmp/sarahflow_ana and read the zip directly: nothing extracted, nothing copied into Sarah's prompt or lines. The transcripts have no speaker labels, so these are sentence-level measures.
- **Confirming a detail.** 11,012 confirmation questions (median 7 words). After a yes, people moved on 99.3% of the time; the same thing was confirmed again within 3 sentences only 0.7% of the time.
  - Target: confirm once, briefly, then the next step.
  - Matches the #18 fix: no saying-back after a yes, "Myself, me" is an answer.
- **"Sorry, what?"** 3,770 requests. Afterwards the line before was said again word for word only 7.5% of the time; partly / shorter 18%; something else the rest.
  - Two requests in a row: 2.8% of runs. Three or more: 0.1%.
  - Target: the second "what?" gets it said another way (who-again goes to the model), and a third ends the call kindly (the three-in-a-row close).
- **Dead line.** "Are you there?" / "can you hear me?" runs: 1 in a row 82%, 2 in a row 13%, 3+ 5%.
  - Target: one check-in, then the close (5fd2224b).
- **Endings.** From the first closing signal to the end: median 3 sentences / 2.8 s (p90 10 / 36 s). The last sentence is "Bye" in about a third of calls.
  - Sarah's close is longer than that, because it is required (contact + opt-out). After it, she never adds turns: their "bye" ends it, with no second goodbye.
  - **Open, compliance:** her line stays open up to CLOSE_SILENCE_S = 15 s after "Thanks, bye." for a "don't call again", versus about 3 s for people. That window is part of the opt-out handling (a hard line), so it is unchanged and is Ray's / the lawyer's call.
- **Busy callers.** insurance_outbound (4,004 calls) was inconclusive: only 48 "busy / can't talk" matches, mostly said mid-conversation. Not used.

## Hearing, for the timing / hearing agent (not flow)
- "Who is this?" often doesn't reach her transcript as itself. Whisper gives "SOTY What is this?", "Who did you see where?", "sorry if he did you say you were", "Yeah. Hello. He's safe." (#14 #26-#28 #179 #199 #207). The first three are now caught in code (4); the last is hearing only.
- Split caller lines ("Sorry, I'm in the middle of something." / "I can't really talk now.") arrive as two turns (#175 #203). The flow now copes, but a rejoin would be cleaner.
- Robot phantoms such as "Five." and the answered background voice (#212) belong to the hearing / room agents.

## Open decisions (for Ray / the lead)
0. **Short who answer.** `voice.who_short` is robot-only. Turn it on for real calls? The robots measure it first. It uses only the approved who line's first words.
1. **Busy.** She asks one question (a better time, or an email) as Ray's prompt says, then closes on silence, their answer, or a second "can't talk". The alternative is to close at once on the first "can't talk": faster, but it skips Ray's "agree a better time".
2. **"Hello? You still there?" twice.** It is said twice verbatim before the close on a dead line; the bug judge flags it as repeated_line/loop (#179 T5, #218 T5). Options: the second silence goes straight to the close, or a second, different approved check-in line (new wording, so Ray's call). Unchanged for now; the timing agent owns STILL_THERE_MAX.
3. **Gas line narrowed.** It is no longer said for a boiler of their own mentioned in passing, or for "so no gas" after it was said; with a second question, the model answers that after the line. Ray's rule ("gas line in code") still holds for every gas question. Please confirm the narrowing.
4. **Bug judge close rule.** The judge now accepts Ray's short close (lawyer OK'd), which doesn't repeat "who we are"; ConstFix's name was said in the opening. If the lawyers want the name in every ending, CLOSE_SHORT itself would change (Ray's wording).
5. **Robot behaviour (robot only, no spend).**
   - A model-played caller says it has to go 15 s before the 120 s limit.
   - After its own goodbye the robot waits up to 3 s for her reply.
   - A raised limit would test longer calls, but means more spend per call.

## Hard lines
None crossed:
- AI disclosure is answered first on every new close path.
- Unbriefed openings are unchanged.
- No persona change.
- The opt-out offer is in every close and is never cut: an interrupted close is still said again unless the opt-out offer had gone out.
- No approved text changed.
- No new spend, no outward actions, no phone numbers.
