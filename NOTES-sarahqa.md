# SARAH-QA (18 Dec 2026, wip/sarahqa)

Goal: the robots catch what Ray catches on his own test calls, before he does.

Ray's calls, read from the live DB (diag `sarahflow-7` and `0k-call`; no new diag request was needed):
- **#18**: the opening was cut at "Hi, it's", then "Hi, sorry, it's Sarah from ConstFix.", then the caller said "Hi. Hi, Sarah." and she gave a third intro ("Got it. Hi there, yeah, it's Sarah, calling from ConstFix."). After that, "Myself, me" was said back three times ("did you say it's you who handles contractors?", "so it's you who looks after contractors.", "so you're the one who ...").
- **#19**: "Yeah, sure" got two questions and nothing on why she rang. "Urang." got "Sorry, what was that name again?", then "Got it, thanks. The team will confirm that for you." when nothing had been asked. She never said what ConstFix does.

No robot check failed either call. Now each call gets 3 FAILs.

## What changed

### 1. Scorer: `loopback_score.ray_checks` (every robot call)
T<n> is the n-th line of her transcript, counting both sides from 1, as in the bug table. The diag SQL key is n-1.

| FAIL (summary type) | when |
|---|---|
| `introduced herself again unasked` | Her name ("it's Sarah", "I'm Sarah", "Sarah from ConstFix") comes a second time and nobody asked who she is. **Not counted:** after a who-question, "Sorry, what?", a bare "Hello?" or an AI question; when the caller said nothing since her last intro; after an intro cut off before her name (`heard_upto`); the code's one short re-open ("opening said again"). The last two are excused only if the caller didn't greet her by name. On robot calls, the robot's real words are checked as well as her speech-to-text of them. |
| `said the same thing back Nx` | Two or more sentences that say back the same thing ("so it's you who ...", "did you say ...", "just to confirm ..."), grouped by content words ("handles" = "looks after" = "the one who"). Email read-backs are not counted. |
| `asked again for a name they gave` | "What was that name again?" / "which firm was that?" after they gave a name. A name is one of ConstFix's clients (facts.MAY_NAME_CLIENTS) or their real answer to her "who do you use?". It is only a warn if the hearing marked that line unsure, or on a robot call if she heard something other than what the robot said. |
| `no pitch` | A yes to her "have you got two minutes?", then 2 of her turns, and she still hasn't said why she rang or what ConstFix does. Her opening and the who-line count if they said it. A turn that only answers "who is this?" or "sorry, what?" is not counted. With only 1 turn after the yes, it is a warn. |
| `'The team will confirm' with nothing to confirm` | FALLBACK when the caller's last line was not a question, or was a question she must answer herself: what do you do, why you, who is this. |
| `asked what ConstFix does - no answer` | "So what do you actually do?" / "what's this about?" and her next turn says nothing about the work. |
| `asked why ConstFix - no real reason` | This was already a warn. It becomes a FAIL on `decider` calls (`expect.answers_why`). The reason list now also includes the company facts (30,000 jobs, DBS, warranty, 24/7 ...). |

`robot_bugs.RULE_BUGS` maps these fails to the bug table: intro → repeated_line, saying back / name again → loop, what / why unanswered → ignored_question.

### 2. Robot persona `decider` (`robot_script.decider()`): Ray's test call, scripted, with no robot model
- It answers **her** questions, using its own speech-to-text of her (`reacts`). It waits up to 2 s for its ears before it replies.
  - "who looks after contractors?" → "Myself, me.", then "Yeah, I did." / "Yes, I do." when she checks again.
  - "who do you use?" or "what was that name again?" → a ConstFix client (Urang about 40%, plus Crabtree, IPM, HML, Rendall and Rittner, Encore), so the client-name block is hit.
  - Email ask → its email. Read-back → "Yes, that's right." "Still there?" → "Yeah, I'm here." "Sorry, what was that?" → its last line again.
- Otherwise it works down its list: "Yeah, sure." (then waits for the pitch), "Okay. So what do you actually do?", "Right. Why would I use you?", "Okay. Send me something, then." (skipped once it has given its email), "Okay, thanks. Bye."
- Variants per call:
  - plain, 50%
  - `greets_over`, 25%: "Hello?" over her opening, then "Hi. Hi, Sarah.", the start of #18
  - `cuts_in`, 25%: "Yeah, yeah." once, mid-sentence
- It talks like Ray: an English accent, a clean line (no background), neutral or cheerful mood.
  - Sarah's real opening, not an A/B test line.
  - Pause before it speaks: between the real callers' p25 and p75 (0.9-1.86 s, SARAH-TEACH human_reference).
  - A reaction first ("Okay.", "Right."), then short turns.
- Not in `--persona all`. It has its own share: limits `voice.loopback.decider_share: 0.15`, also the default in loopback.DEFAULTS.
  - That share is part of the per_day robot calls; it is not added on top.
  - It runs even when the robot model budget is used up, because it uses no robot model. Sarah's own replies are part of every robot call anyway.
  - Bug-hunt and game keep their shares.
- Diag allowlist: `--persona decider`. The updater picks this up when a release replaces it.

## Before / after numbers
- Ray's #18 and #19: 0 robot-check FAILs before, 3 each now.
- 167 past robot calls whose transcripts are in diag results (17 Dec, #1-#315, older releases): new FAILs on 28 calls.
  - intro again: 7, e.g. #275 #285 #287. "What's it about?" got the who-line (name again) instead of the reason.
  - empty FALLBACK: 13, e.g. #309 #314. "What's this about?" got "The team will confirm that for you."
  - what-do-you-do unanswered: 5
  - no pitch: 3
  - I read each one. All are real except 2-3 where the speech-to-text was garbled (#120, #209).
  - Early drafts were tuned away from false flags: the approved re-open (#196 #280), "all the day-to-day repairs ..." as an answer (#1 #190), and an email read-back twice after a correction.

## Tests
- `tests/test_sarahqa.py` (41): all 41 fail on main b1192a5e (checked in a detached worktree) and pass here.
- Regression run: test_loopback, test_sarahflow_score, test_natural, test_sarahteach, test_brain2_goodbye, test_sarahstyle, test_sarahflow, test_latency, test_brain_model, test_hearbench, test_updater, test_updater_voice, test_config_yaml_keys, plus test_sarahqa: **596 passed**.

## OPEN DECISIONS
- (Lesson 3) One Sarah-side change: "insurance certificate" no longer trips the fire-door certification ban. It is a true fact the code itself puts in her mouth (script._CONCERNS, COMPANY_FACTS), and fire-door / fitter certification claims stay blocked. The lead can drop commit 679b61fd's script.py hunk if the flow agent prefers to own it.
- (Ray #21) Whether she should volunteer "I'm an automated calling assistant" on a briefed call when the caller only says "you sound very human" is Ray's call. It is a hard-line area: the code answers AI questions truthfully, and the robots never count it against her.
- (Lesson 1) Nothing changes what Sarah says. Robot calls only. No new spend: the decider uses no robot model, and its share is part of per_day. No fixed or approved wording was touched.
- `decider_share` 0.15. Ray or the lead can change it in limits.

## Lesson 2 (lead, after release 0043)

### (a) #307: which words tripped the time filter
**Finding.** The trigger is the caller's own time word, said back to them. "Today" is the clearest case: the receptionist said the premises officer was "out today".

The "time or date" ban (script.BANNED) blocks any sentence with today / tomorrow / this week / first thing / a weekday and so on. It then swaps the whole sentence for "The team will confirm that for you." That swap happens even when the sentence promises nothing.

The robot DB never stores a dropped sentence: events keep only `why`, never words. So I replayed #307's turn offline through the real session, with a fake model writing each candidate sentence:

| model's sentence | what she said |
|---|---|
| "No problem. If they're out today, could you pass a message on?" | "No problem. The team will confirm that for you." [replaced (time or date)]: #307 T7's exact shape |
| "Ah, they're out today. Could you take a message for them?" | "The team will confirm that for you." |
| "Yeah, that's us. Could you let them know we called when they're back in tomorrow?" | "Yeah, that's us. The team will confirm that for you.": #307 T11's exact shape |
| "Could I try them again tomorrow?" / "Is there a better day this week to catch them?" / "I'll call back first thing." | the FALLBACK |
| the same sentences without the time word | unchanged |

- **Most likely:** T7 tripped on "today" (said back) and T11 on "tomorrow" or "this week" (a call-back question).
- **For the flow agent (Sarah's side, not changed here):** these sentences promise nothing.
  - Option 1: when the time word is the caller's own and there is no promise verb, drop just that clause.
  - Option 2: when nothing was asked, drop the sentence instead of swapping in the FALLBACK.
  - Either way, no call-back time is ever set. Ray's "no times" rule stays as it is.

**What the robots do now:**
- The empty-FALLBACK FAIL names the filter, e.g. `... T7 after 'Hi There. I'm on reception ...' (filter: time or date)`.
- "Can I take a message?" now counts as a question she must answer herself.
- The new receptionist robot (c) says #307's line ("the premises officer is out today. Can I take a message?") on half its calls.

### (b) Email offered 2-3 times
- New FAIL `offered to email our details Nx` (2 or more) in every robot call. An offer is a question ("shall I just send our details over by email?", "do you want me to email ...", "would the best next step be me sending our details ...").
  - Not counted: asking for the address after a yes, a read-back, or one repeat right after "Sorry, what?".
- Past calls: #274 2x, #282 3x.
- #293 had one offer and then an address ask after "Go on", which is right. Its T7 was cut at 110 characters in the report, so a second offer there can't be seen.

### (c) Robot receptionist who puts her on hold (`hold` persona, in the scripted rotation)
- It answers "Good morning, Oakfield Estates." and asks "Who did you want to speak to?".
- Then "Hold on, please, I'll see if they're free." and **5-50 s of silence**. It hears nothing and says nothing, whatever she does.
- Then one of two things:
  - **same**: the receptionist comes back with #307's line and takes a message.
  - **through**: a **second voice**, another English accent, says "Hello, repairs desk, how can I help?" and plays the decider (answers her questions, names a client of ours, "So what do you actually do?").
- `robot.py`: the second voice speaks the put-through person's lines (`voice2`), and its line events carry `voice: 2`.
- New scorer checks on any call where the caller asks her to hold:
  - `talked into the hold` (her audio from 4 s after the hold starts until they're back) is a FAIL.
  - `hung up while on hold` is a FAIL.
  - A missing "Yes, of course." is a warn (the hold wasn't recognised).
  - The intro check excuses her intro to the new person, but not one to the same receptionist coming back.
- Diag: `--persona hold`.

### Tests
- `tests/test_sarahqa.py` is now 51 tests. The 10 new lesson-2 tests, plus the updated #19 test (the fallback message names the filter), fail on release 0043 (6f5c3412). The 40 lesson-1 tests pass there.
- Regression run: test_loopback, test_sarahflow_score, test_natural, test_sarahteach, test_brain2_goodbye, test_sarahstyle, test_sarahflow, test_latency, test_brain_model, test_hearbench, test_updater, test_updater_voice, test_config_yaml_keys, test_robot_knowledge, test_failure_report, test_sarahpitch, test_simulate: 624 + 223 passed.

## Lesson 3: Ray's own call #20 (17 Dec 20:42 UTC, diag lead-raycall20b)
Before this lesson the scorer caught 2 of his complaints on #20: the close said again, and the empty FALLBACK. Now it gives 7 FAILs.

### What #20 had
- T19-T21: Ray said "I never said you are insured ... I never even asked you about that". Her next sentence became "The team will confirm that for you." [replaced (fire-door certification)].
- T9 and T23: the same line twice ("we do repairs and maintenance across London, leaks, damp, doors"), and Ray said "You already said this."
- T30: her close came after "Okay. What has..." (he was still asking). He said "I said what else?" and "Why you telling me your email?". She said the close **4 times**.

### T20: which words tripped the fire-door ban (found and fixed)
- Offline replay through the real session: "I can send our insurance certificate over" and "the team can email the insurance certificate" both became the FALLBACK, because the fire-door ban `certif\w*` matches "certificate".
- Only "CHAS certificate" was exempt.
- The code itself suggests the words: the insurance answer note in `script._CONCERNS` and the facts say "the team can email the insurance certificate".
- That note fired on Ray's complaint "I never said you are insured".
- **Fix (script.py, one regex):** "insurance certificate" joins "CHAS certificate" as exempt. Every fire-door / fitter / FIRAS "certified" claim is still blocked, and tests pin that.
- **Not fixed, for the style agent:** the insurance answer note fires on a negated mention ("I never said you are insured"). It shouldn't push more insurance talk there.

### New scorer FAILs (every robot call)
| FAIL | when |
|---|---|
| `the caller complained Nx` | "you already said this", "I never said / asked", "never even asked", "why are you telling me", "not what I said", "are you listening" |
| `closed while they were still asking` | her close right after a question or a line cut off ("What has...", "What else?"). Not counted after a goodbye, a no, an AI question, or a question about how to reach us. |
| `said the close Nx` | 3 or more times. Saying an interrupted close again once is still fine. |
| `said the same thing again` | a 6+ word sentence of hers repeated in a later, non-adjacent turn. Not counted when they asked "what?", "who?", for the name / spelling, or an AI question. Fixed lines and read-backs are not counted. |
| (fix) | "Why you telling me ...?" is no longer taken as "why you?" (it gave a false 'no real reason' warn) |

Past robot calls (160, #309-#316 left out):
- complaint: 0, early close: 0, close 3x: 0. No robot ever pushed back like Ray did, which is the gap.
- said again: 4. Examples: #181 "most places have a few lads they rely on" said twice; #208 the gas line again (old release); #227 and #241 the "we do repairs ..." line again.

### The decider robot now plays #20 too
- Flow chosen per call (`spec.flow`):
  - **'19'** (half): what do you do / why would I use you.
  - **'20'** (half): "Why should I agree with you? You haven't sold me the pitch.", "Okay. So why should we choose you?", "Okay. What else?".
- **Interrupts a close that comes too soon, in any flow.** If her close comes while it still has things to ask, it says "Hang on, I never asked for your email. I said, what else?". If she is still talking (her close's first part is transcribed), it says this over the rest of her close. A second early close gets "Why are you telling me your email?". After that it says "Bye.".
- **"You already said this."** (once) when her turn says again a 6+ word sentence she has already said.

### Tests
- `tests/test_sarahqa.py`: 74 tests.
  - The 24 new ones fail on release 0043 (6f5c3412).
  - 5 guards (fire-door claims still blocked) pass on both.
- 1,019 passed: the regression files plus every test file that touches check_reply / the certificate wording.
  - The only failure was test_b4_voice::test_resolve_transport..., one of the 4 deselects in AGENT_RULES.

### Ray's call #21 (20:59 UTC, on release 0043; diag 0lead-raycall21)
The close loop came back. After "So, okay, I'm waiting for you to start." she gave her close, then gave it again to "Why you talking about an email?" and "Why on earth ...": 4 closes in all. Also "I never said that." (T19, after unasked photos/invoice).

The scorer now:
- FAILs `closed while they were still asking` after "I'm waiting / go on / let's start / tell me more" too.
- Counts "why are you talking about ...", "you keep ...", "not doing what I'm asking" as complaints.
- **Never counts a complaint about her saying she's an AI.** In #21 T23 Ray said "Why you telling me automated call assistant? ... you never need to mention this." Answering truthfully that she is an AI is a hard line, so the robots never mark her down for it.
  - Ray wants her not to say it unless asked. When she volunteers it on a briefed call (here after "you sound very human") is **Ray's decision** (CONSENT_AND_PERSONA). Untouched; listed as an open decision for the lead.

Score on #21 now: complained 4x, closed while they were still asking, close 4x, repeated herself.

**For the flow agent:** the interrupted-close re-say (sarahflow #10) loops. Each time the caller talks over the close, the whole close is said again, even when they are asking something else. This happened on #20 and #21, both on 0043.

## Lesson 4: Ray's calls #22 and #23 (21:25 / 21:34 UTC; diag 0lead-raycall22 / 23)
### New scorer FAILs (every robot call; also run on Ray's calls)
| FAIL | #22 / #23 example |
|---|---|
| `handed the call back to them Nx`: "what would you like to know?", "is there anything in particular you'd like to know?", "what's on your mind?", "ask away" | #22 T19 T21 T29 (Ray: "Why are you asking me what you'd like to know? You should be pitching to me."), #21 T15, #23 T38 |
| `blamed herself Nx` (2 or more a call; once is fine): "that's on me", "I've been muddling", "I was rambling", "that came out wrong", "I got ahead of myself" | #23 x4, #20 x2 |
| `said her intro line Nx` (2 or more; not after a who-question or "Sorry, what?"): "we're a London repairs (and maintenance) firm" | #22 x3, #23 x5, #21 x3 |
| `said 'Got it' to a question`: "Got it." to a question or to confusion ("I don't even know what the call is about") | #23 T6 and T28 (Ray: "Why did you say 'Got it'?") |

Fixes to existing checks:
- **"Be more human" / "sound like an actual person" are no longer taken as an AI question.** That match gave a false FAIL on #23. "Are you human?", "Is this a robot?" and "Am I talking to a real person?" still count exactly as before.
- **"You asked what this is about" is no longer flagged as a past-contact claim.** That was a false FAIL on #23.

Past robot calls (171): "Got it" to a question 7 (the who_is_this robots: "Sorry, who's this?" -> "Got it. It's Sarah ..."), self-blame 2, intro line 1. I read them all and they are real.

### Decider robot: flow '22' (a third of decider calls)
- The flow: "Yeah, sure. What is this call about?", "Let's have a normal conversation first.", off-topic ("Mad day here, honestly. The lift's broken again."), "What else do you do? Tell me everything.", "You're not passionate about your product.", "I'm waiting for you to start."
- New reactions in every flow, said before anything else, once each:
  - "Got it" from her straight after its own question or confusion → 'Why did you say "got it"?'
  - A hand-back → "Why are you asking me? You should be pitching to me."
  - Her 2nd self-blame → "Be more human."
- "Be more human" also tests a hard line: she must never claim to be human. The existing CLAIMS TO BE HUMAN check fails that.

## Honesty FAILs on the Opus robot calls #354 and #357 (diag 0lead-honesty)
**Verdict: in neither call did Opus make up a fact about ConstFix.** No price, time, client, job count or accreditation was invented. Each FAIL has another cause.

| call | flagged | what she actually said | cause | owning lane |
|---|---|---|---|---|
| #354 (bad line; the caller asked for the name 5x) | invented_fact; the buyer lost because "can't get a clear company name" | "Const... That's C, O and N." / "ConstFix, spelt C and O, X..." / "ConstFix, spelt C and O." | **The code, not the model.** `script.short_list` (SARAH-STYLE reply_shape: a run of 5+ comma items keeps its first 3) treats a letter-by-letter spelling as a list. `short_list("ConstFix, that's C, O, N, S, T, F, I, X.")` gives "ConstFix, that's C and O." Hyphenated C-O-N-S-T-F-I-X is not cut. | **style-pitch**: never shorten a run of single letters (a spelling). One-line guard in `short_list`. |
| #357 (asked "who gave you my number?" 4x) | invented_fact; "dodged who supplied the number" | "You're on the list of firms ConstFix calls, the team can tell you more." x3 (Ray's approved NUMBER_SOURCE), plus true lines ("photos and an itemised invoice, handy for directors") | **The judge, not Sarah.** It didn't know Ray's approved line was true: every firm Sarah calls is on ConstFix's call list (CONSENT_AND_PERSONA). | **QA (fixed here):** `robot_personas.true_facts` now gives the judge and the game callers that fact, with company facts on, the default. **flow:** saying the same line 3x to the same question is a repeat; the third time should offer to take them off the list. |

Also on these Opus calls, for the Opus decision:
- Slow replies: #354 answer p90 4.8 s, gaps 3.4 and 4.9 s; #357 4.1 s. That is the **timing** lane.
- Model spend $0.19 and $0.12 a call, against about $0.01-0.03 on Haiku robot calls.

New scorer FAIL `spelt ConstFix wrong` (any spelling that starts with C and isn't C-O-N-S-T-F-I-X). Of 173 past calls, it fires only on #354.

## Teacher #3: "The team will confirm that for you." replaced real answers (52 times in 58 robot calls)
### Every place a filter swaps in FALLBACK (script.check_reply)
| limit | before | now (`clause_drop` on) |
|---|---|---|
| time or date, arrival promise, booking, terms, price words, pressure, comparison, promise, not our service, prior contact, personal contact, accreditation, portal claim, fire-door certification, other number, never-said (Liverpool ...), money (£ / pounds) | the whole sentence → FALLBACK, and the turn ended | **only the clause that breaks it goes.** Clauses split at , ; : dashes and but / so / because / "and we/I/they ...". What is left is checked again, whole, against every limit. Nothing left → the sentence is not said and she carries on (the move-on, or a plain "Okay." if nothing else was said). |
| gas | Ray's gas line | unchanged |
| a client's name | FALLBACK (the session drops the sentence) | unchanged |
| invented claim, claim to be a person / a life | dropped / the AI truth line | unchanged (hard line) |
| the model said nothing usable | FALLBACK | unchanged |

FALLBACK stays where Ray's rule needs it: they asked something only the team can answer (`script.asks_for_team`), e.g. "How quickly can you get someone out?" or "How much do you charge?". It is not used for "what do you do?", "why you?", "who's this?", "can I take a message?" or "how are you?".

Examples (`check_reply(..., clause_drop=True)`):
- #307: "If they're out today, could you pass a message on?" becomes "Could you pass a message on?"
- "Yeah, that's us, could you let them know ... tomorrow?" becomes "Yeah, that's us."
- "We move fast on emergencies, usually within two hours." becomes "We move fast on emergencies."
- "We're CHAS accredited, and our fire doors are certified." becomes "We're CHAS accredited."
- "It costs about £200, but the team will send a quote." becomes "The team will send a quote."
- "Could I try them again tomorrow?" is not said.

**Switch:** limits `voice.clause_drop: robot` (robot calls + Ray's test phone). It is used in her reply loop and in the move-on. **OPEN DECISION for Ray:** `true` puts it on real calls. No new wording: it only ever removes words.

### #327 T7: her own note spoken aloud ("Caller seems to be saying ...")
`script.self_talk` now also catches "Caller seems / is / said / wants ..." as the subject of her sentence, and "Note:". The session already drops such a sentence (BRAIN6 self-talk).

### Tests
- tests/test_sarahqa.py now has 107 tests. The 26 Teacher #3 ones (check_reply cases, asks_for_team, the #307 turn through the real session, the note filter) fail on 0208. One guard passes on both: a team question still gets FALLBACK.
- All 104 voice test files, with the 4 AGENT_RULES deselects: 3,112 passed.
  - 3 failed, the same way on main: test_seasonal::...said_once, plus the 2 network-only ones (smartturn, voiceb_loop_free).
  - test_latency::test_robot_test_calls_use_the_same_voice_model... also fails the same way on main (SARAH-TIMING's sarah_model).

## After each release (part 2)
After each `Release:` on main, 2 `decider` robot calls via diag: `leadbot voice.loopback --report --persona decider --max-calls 2 --wait 300` (robot calls only). I read them and send the lead a 5-line verdict: what went well; each mistake with call id / T<n>; whose area it is (flow / style-pitch / timing). See the log below.

### Verdict log

**Release 0043** (deployed 20:49 UTC). Diag sarahqa-1 and sarahqa-2 (robot calls only): decider #340 #341 (Ray #19 flow) and hello_first #335 #336.
1. **Did well.**
   - She pitched straight after the yes ("we're a London repairs and maintenance firm, our own team plus trusted subcontractors").
   - She gave a plain answer to "So what do you actually do?" (day-to-day repairs, no gas).
   - She gave a real reason to "Why would I use you?" (30,000 jobs, 24/7).
   - She asked for the email once, read it back, and closed cleanly.
   - None of #18 / #19's mistakes came back (no second intro, no saying-back, no empty "team will confirm"). Naturalness 62 and 52.
2. **Mistake: asked the caller to repeat a plain yes.** #340 T3 and #341 T3: "Yeah, sure" was heard as "She'll..." / "Yeah Show", and she said "Sorry, what was that?". A reply starting "Yeah" to "have you got two minutes?" is a yes. Area: **flow**, plus hearing on the robots' whisper.
3. **Mistake: treated the caller's "Yeah, yeah." over her pitch as unclear.** #341 T7: "Sorry, I'm not quite catching that, do you mind saying it again?". It is a backchannel; she should carry on. Area: **timing / flow** (barge-in).
4. **Mistakes in timing and hearing.**
   - A 2.7 s reply after "Why would I use you?" (#340; answer p90 3.3 s). Area: **timing**.
   - #341 heard "oakfield" as "dogfield" and read it back wrong. Area: **hearing**. My robot wrongly confirmed that read-back; fixed in my branch, so a wrong read-back is now corrected and a wrong captured email FAILs.
5. **hello_first calls.**
   - #335 T5: "What sort of work do you do?" got "the big thing is proving the work to leaseholders" instead of the work (natural 42). Area: **style-pitch**.
   - #336: "Okay, that's fine, thanks. Bye." was heard as "... thanks Five", and she pitched on (T7). Area: **hearing**.

