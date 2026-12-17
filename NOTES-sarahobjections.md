# SARAH-OBJECTIONS (18 Dec 2026, wip/sarahobjections)

Goal: Sarah handles pushback like a good, honest salesperson. She acknowledges it in a few words, gives one true
reason (facts only), makes one easy ask, and if it's still no, she lets it go and closes. There's no pressure after a
clear no, no fake urgency, no guilt or flattery, and nothing invented.

**Hard lines are unchanged.** The unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates, OPT_OUT and the
opt-out close are all as they were. Ray's rules hold: no prices, no times, never 'Ray', no names, never book. Ray's
wording is word for word: APPROVED_TEXTS, RAY_PROMPT and APPROVED_SHA are unchanged, and a test pins
`wording_approved()`. "How did you get my number" is still in OPT_OUT, as before. A clear no ('no thanks', 'not
interested', 'don't call') still goes straight to the existing close / do-not-call code, which runs before any of this.
The voice, model and provider are untouched, and there is no new spend.

**Switch:** everything here is behind limits `voice.objection_tips`, which defaults to `robot` (robot calls only). One
fixed line is new and lead-facing: `script.SEND_ADDRESS_ASK`. The rest is turn notes to the model, and every sentence
she writes still goes through `check_reply`.

## What changed (one commit per lesson)

| lesson | commit | what |
|---|---|---|
| 1 | 1d126646 (pushed 827f4188) | **"Send me something in writing"**: yes in a word or two, then the address. Robots used this more than any other pushback (10 times in 7 logged calls). She asked where to send it only 3 times in 10. Three times she said it was on its way with nowhere to send it (#223 "Sure, I'll get that sent over.", #250 "I'll get the team to send it to the main office", #258 "Yes, we'll send it over."). In #226 she gave up without asking where the portal was. Now: a turn note (`SEND_NOTE`); if they ask again with no address given, one more ask with the reason (`SEND_AGAIN_NOTE`, at most 2 asks a call); a portal, main office or general inbox gets one "where would I find it?" and then she lets it go (`ELSEWHERE_NOTE`). In code: when her turn promises to send but there's no address on the call, none asked for yet, and no question in the turn, `SEND_ADDRESS_ASK` ("What's the best email address for that?") ends her turn. It is never added on top of her own or SARAH-PITCH's email ask. 7fee2aa2 moved this away from the FALLBACK line so it merges cleanly with SARAH-FLOW and SARAH-SMALLTALK. A later commit stops the pitch-coach note firing on a send request or a deflection. |
| 2 | 40b80a39 (+2963b92b) | **One try, then let it go.** Nothing in code remembered her one try. A repeated "we don't need anyone" brought back the backup-pitch note, and "unsure" brought back "our details on file?". Now `_second_no` spots a polite no that follows a pushback she has already answered with an ask. Its effect: the let-go note (`LET_GO_NOTE`), push notes filtered out (pitch, small step, backup, proof), any ask / question / pitch sentence dropped, then her thanks and Ray's close. The filter sits at the end of `_notes`, which makes it merge-friendly with SARAH-PITCH. |
| 3 | 2341755b | **Their direct question first** (the teacher's #7). In #277 "are you on Fixflo or Arthur?" was asked 4 times, heard as "Fick's Low", "thick slow", "Fickslow" and "fixed flow"; she asked "Do you mean Fixflo?" and never answered. In #272 "CIS registered?" (heard as "our UCIS registered") was never answered. Now `question_notes` puts the answer first: Fixflo however it was heard gets "yes, we already work through Fixflo" (COMPANY_FACTS; it is "not sure" when the facts are off). Arthur, other portals, frameworks and anything unknown get "not sure, the team will confirm by email" and never a guessed yes. CIS gets "no, we're not CIS registered" (RAY_FACTS: only when asked). A question asked again gets "answer it now, first". There is no generic note when a worry note already names the facts. |
| 4 | ac5b7131 | **The first polite no gets one honest try.** "No, we're fine, thanks." drew SARAH-PITCH's "pitch now, two or three sentences" note, and "We don't need anything right now" drew nothing. Now `first_no_note`: agree in two or three words, ONE true reason (a backup when their usual firm can't get out; with company facts, 24/7 including Christmas), one easy question (could the team email our details to keep on file?), under 20 words, no pitch. "No" to "have you got two minutes?" is still a bad time (`_time_ok`), not an objection. The next no is let go (lesson 2). |
| 5 | 1abbde24 (pushed 9c78c9aa) | **Confident and plain after pushback or confusion, then one clear ask** (Ray's test calls #22 and #23). In #23 she apologised for herself in 5 of her 20 turns: T15 "I was rambling", T21 "that came out wrong, I didn't mean to take up your time", T25 "I've been muddling things up, and that's on me", T29 "I still haven't told you what this call is about", T35 "that's my fault". Her asks were weak or were exits: T19 "Would you be open to adding us to your list?", T25 "Shall I just send our details over so you can have a look when you're free?", T27 "Does that make sense?". In #22 T11 ("Did they even say you're going to get approved?") her answer was honest but she didn't follow through with any confidence. Now, on robot calls and Ray's test phone: (a) a sentence apologising for herself is dropped (`gives_up`). (b) An exit offer is dropped. (c) A weak ask becomes the clear address ask: `CLEAR_ASK` is SARAH-PITCH's own wording, and `CLEAR_ASK_SHORT` is used when the whole ask won't fit the 30 words. It is never cut into a fragment and never asked a third time. (d) If the apology was all she had, she says `RESTATE` once a call ("We're ConstFix, a London repairs and maintenance firm, and we'd like a place on your approved contractor list."), then the ask. She never closes or says FALLBACK for it. (e) Doubt or "what's this about?" gets `confident_note`: answer honestly first (doubt), then the plain why-us with one or two TRUE points, then one clear ask. Where SARAH-PITCH's own pitch / hook note fires, theirs leads and `steady_note` adds only the manner. A second address ask is allowed when the first got no answer ("Yeah, this Saturday, we'll see"), never a third. `_drop_why`'s "asked before" rule makes an exception for exactly that case. |
| 6 | 2f3c95ac | **Robots that push back, and checks on how she handles it** (the lead: robot calls hardly objected, 1 have-contractors, 2 send-email and 1 price since #266, so lessons 1-5 couldn't be measured). `robot_objections.py`: game buyers get one objection on 60% of calls (`GAME_SHARE`, limits `voice.loopback.objection_share`). The kinds are price, "just send something", "not now", "already got contractors", "not the right person" and a direct question (Fixflo / CIS / framework). They follow the real-call order (price 5.5%, send-info 3.4%, a no ~0.7%, already-have 0.2%, wrong person 0.1% of the 11,407 calls, which are inbound), bumped for testing, with every kind at least 10%. Ray-style decider calls get an `obj` flow 30% of the time (`DECIDER_FLOWS` 19 / 20 / obj = .35 / .35 / .30). It is scripted (no model): its objection even if she asked something, then a second no after her one try (or "send me something" for wrong-person / question), then goodbye. `objection_score.py` runs on every robot call and adds four FAILs: "their question not answered first", "after pushback not one clear, honest try" (more than one question, a weak / exit ask, an apology), "kept pushing after a second no" and "apologised for herself". It also adds a `--summary` line ("pushback (SARAH-OBJECTIONS): ... one clear honest try x/y; second no let go x/y; direct question answered first x/y; apologies ..."). There is no spend change: one prompt paragraph for game buyers, and the decider has no model. QA's files get one-line hooks only (logged on the board for QA): `robot_script.decider`, `loopback.make_spec` / `persona_for` / `summary`, `loopback_score.score`, and the decider-flow test in `tests/test_sarahqa.py`. |
| 7 | c06271f4 | **Answer what was asked, and add no facts nobody asked for** (the teacher's #6). Ray's calls: #20 T18 'sell me' got insurance + CHAS ("I never even asked you about that"); #21 T16 / T18 got DBS and photos; #22 T16 got the warranty; #23 T19 / T39 got CHAS + DBS and "our own team plus trusted subcontractors". `asked_kind` sorts their line: 'meta' (about the call itself: a complaint, "start again", "let's chat", "what did you say?", "you're slow"), 'sell' ("you haven't sold me", why us), 'open' ("what else?", "tell me more") or normal. `unasked_fact` handles the two cases. On a meta line any fact about us is dropped (a fact repeated after "what did you say?" counts as an answer). On a sell line, compliance facts they didn't ask about are dropped and benefits stay. A dropped fact takes its "So you're covered ..." follow-on with it. An emptied sell-me turn gets the plain why-us; an emptied meta turn moves on, never closes. Notes: on a meta line, "answer exactly what they said, no fact about us" (and no pitch / proof note); on a sell line, "one or two benefits to THEM, no compliance facts they didn't ask about". The scorer gets a new FAIL, "a fact nobody asked for", and a summary count. Also from the lead: SARAH-FLOW's fuller-answer note leads on a second "what's this about?", and this lane adds only the manner + the ask (the xfail is removed). `RESTATE_BACKUP` ("We'd just like a place on your approved list, as a backup for when your usual lot can't get out.") replaces `RESTATE` once what we are has been said. My `_SELL_ME` shadowed SARAH-PITCH's same-named regex: it is renamed, and a test now guards against duplicate top-level names in script.py / session.py. |
| 8 | 23b1c5e0 | **PRIORITY: the email line once a call, the why first** (the lead: Ray's own calls on the cal-6 judge, median 51; #20-#22 scored 8-12, and each time the top fault was the email line said again word for word while "why should I email you?" went unanswered). An email line is either the address ask (`asks_email_address`) or our own email. It is never said again word for word: `same_email_line` matches exact or 3-in-4 of the words, and for our own email any second mention counts (the close aside). `CLEAR_ASK` goes once; the second ask (when allowed) is `CLEAR_ASK_SHORT`, in different words; there is never a third ask. "Why do you want my email?" / "Why should I email you?" / "Why are you telling me your email?" (`asks_why_email`) handling: an email line that would come first in her reply is dropped; the note asks for the reason first; if nothing else is left she says `EMAIL_REASON` ("It's just so the team can send over our insurance, CHAS certificate and capability statement for your approved list.") or `CONTACT_REASON` ("It's just so you can reach us if you ever need us."). An interrupted close whose email part was heard gets only its untold half, `CLOSE_REST` ("If you'd rather we didn't call again, just say and we'll take you off our list. Thanks, bye."), which is Ray's own CLOSE_SHORT words. The opt-out offer is still always said (PECR); if nothing of the close was heard, the whole close is said again as before. SARAH-FLOW's #20 rule (a question over the close goes to the model) is kept. The scorer gets two new FAILs, "email line said again" and "their 'why the email?' not answered first", plus a summary count. Also fixed: my lesson-8 list was first named `her_before`, which HUMAN2 already uses as a string in the same function. |
| 9 | 7332d1eb (pushed 9ce60f0c) | **The ANSWER BANK** (Ray: "give Sarah all the knowledge she needs instantly"; the robots lost on 0208 with "vague pitch, nothing concrete, no SSIP evidence", 0/9 won). I collected every question / pushback callers put to her: 897 caller lines in the logged robot transcripts #1-#388 (331 of them questions or pushback), ROBOT-KNOWLEDGE's 287 researched buyer questions, objections and deal-breakers, and Ray's #20-#24. I grouped them into 54 kinds (`leadbot/voice/answer_bank.py`; "is it a job you're chasing?" was added from #389-#410, and Ray's #13-#19 questions all fall under why-us / what-about), each with ONE short spoken answer (under 20 words) built only from COMPANY_FACTS, RAY_FACTS or Ray's own prompt. These go into her cached system prompt as one compact Q -> A block (`voice.answer_bank: robot`; ~6,200 characters). Kinds that code already answers in Ray's fixed words are left out (AI, who's calling, where we got the number, don't call, gas). 11 kinds have no approved fact behind them, so they say "the team will confirm / send that over" and are on Ray's list (below). Coverage of the 331 caller questions: 157 answered by the bank, 54 by code, 14 by other lanes (busy, hearing, meta), and 106 not about ConstFix at all ("Sorry, what?", "Hello?", garbled lines). |

**Lesson 5 replay (Ray's #23, turn by turn).** I took the real transcript up to each of Ray's lines and used her real model line as the fake model's reply. Robot token (lesson 5 on) vs a real token (before):

| per-turn replay, 20 turns | before | after |
|---|---|---|
| apologies for herself | 6 | 0 |
| weak asks ("open to adding us?", "does that make sense?") | 2 | 0 |
| exit offers ("shall I just send our details over ...?") | 1 | 0 |
| clear address asks | 0 | 6* |
| the plain why-us (`RESTATE`) | 0 | 4* |
| closes caused by a dropped apology | - | 0 |

\* Each turn was replayed on its own history, so the once-a-call and twice-a-call limits don't build up the way they would on a live call. On a live call the why-us is said once and the address is asked at most twice.

**Lesson 7 replay (Ray's #20-#23, turn by turn, 74 turns).** Sentences stating a fact nobody asked for: before 4, after 0. No extra closes came from the drops. The 2 closes that only appear in "after" are interrupted closes that other lanes' robot-only switches now finish.

**Lesson 8 replay (Ray's #20-#23, turn by turn).** Of the 9 "why the email?" moments, the first sentence of her reply was not the email line 2 times before and 9 times after.

**Lesson 6 live (release 0208, diag 0sarahobjections-3).** On robot #385 (decider `obj`, "not now"): "We don't need anyone right now" got one reason + the email ask, and "No, really, fine for now" got "Okay, no worries at all." + the close, with no objection FAILs. #386 (flow 20) still answered "why should we choose you?" with insurance + CHAS; lesson 7, not in 0208, fixes that. Robot #376 (release 0143) showed a different problem: check_reply's "terms" filter swaps "not about your contract" for FALLBACK, 5 times. That one is for the lead, on the board.

**Lesson 9: the bank's own checks.** Every answer is under 20 words. Every fact-word in it (Zurich, CHAS, thirty, eight vans, 24/7, Fixflo, FD30 ...) appears in the fact it cites. Every answer passes her own `check_reply` unchanged, with no price, time or name. The first draft failed 8 answers on that last check: "the team can send the certificate" trips the fire-door-certification filter, "terms" trips the terms filter, and "we'd be there" trips the arrival-promise filter. On a live call those 8 would have come out as "The team will confirm that for you."; they are reworded.

## Evidence

**Robot calls since #266 (diag logs sarahtiming-d5, sarahteach-l1, sarahflow-9/10, 0sarahtiming-d7/d8, sarahcalibrate-d1, 0sarahinterrupt-2, #266-#320).**
- There were very few classic objections: 1 "not interested" (#278, code close, correct) and 1 "we've got our list" (#318, answered with FALLBACK during the Opus empty-reply spell).
- Those calls did have two direct questions that were never answered: #277 Fixflo/Arthur x4, and #272 CIS. Lesson 3 covers them.
- So for objections I also read all 199 logged robot calls (#1-#320). That gave 10 send-email moments in 7 calls, 6 "no thanks / not interested" (all code closes), 2 "have a list", and 1 "not adding anyone".
- My diag `sarahobjections-1` (summary since #266 plus calls #309-#330) was still queued when I finished. Its result will be at `diag-results:diag/results/sarahobjections-1.log`.

**Real calls (AIxBlock home_service_inbound, 11,407 calls; read-only, numbers only, scripts in /home/claude/scripts/sarahobj, run with `python3 -I`).**
- These are inbound US calls with no speaker labels. Turns were split on a 450 ms pause or a '?'.
- **After an offer is turned down (n=80 by regex; ~45 clean, read by hand):**
  - The reply's first sentence has a median of 3 words ("Okay, no problem."). The whole reply has a median of 12 words, in 2 sentences.
  - The other side lets it go about 9 times in 10. By hand, about 2 in 45 make one more ask, each tied to the worry just given.
  - After a second no, both cases let go, with a short close and the door left open. The third-ask count is 0.
- **After "send me ..." (n=393):** reply median 12 words, first sentence median 4 words, 46% start with an acknowledgement, and a re-ask of the same thing in only ~8-10% (regex, an upper bound).
- **Price questions (n=632):** a number in 11%, and "it depends / once we see" in 14%. Sarah's rule (no figures) is stricter, so nothing changed there.
- **Already have someone (n=22) and wrong person (n=14):** replies are short (median 6 words) and almost always let go.
- None of the real sentences were copied into the prompt, the lines or the tests.

**Before / after: what the model is told on the turn (fake model, main @255d4481 vs this branch, robot call).**

| their words | before | after |
|---|---|---|
| "Send me something in writing and I'll look at it." | nothing | yes, then ask for the address; no promise without one |
| "So are you actually going to send me something or not?" (address asked once, none given) | nothing | one more ask, with the reason; else thanks + [END] |
| "I'm not giving out a direct email. Send it to the main office." | "pitch now" | ask once where to find it, then let it go (no pitch) |
| "No, we're fine, thanks." (first no) | "pitch now, two or three sentences" | agree, one true reason, one easy ask, under 20 words |
| "No, we really don't need anyone." (after her one try) | the backup pitch again | let it go: thanks, no question, [END]; asks dropped in code; the close |
| "Are you on thick slow or arter as well?" (#277) | "pitch now" | Fixflo: yes, we work through it (don't ask which); Arthur: not sure, the team will confirm by email |
| "...and are you CIS registered." (#272) | "pitch now" | no, we're not CIS registered |
| "How much do you charge?" / "We've already got contractors." (first) | facts note | unchanged |

What she actually says can't be replayed offline, because the notes change what the model writes. Watch it on robot
calls with `leadbot voice.loopback --report --summary --since-id <first id after release>`. The things to look for:
- concerns answered
- likeability
- bug judge `ignored_question` (it should drop on Fixflo / CIS)
- `no_close`
- "repeated herself"
- how many send-email calls end with a read-back address (`email: read back` in `--call`)

## Tests

- `tests/test_sarahobjections.py` (189 after lesson 9, including one test per bank answer; 132 after lesson 8, 8 of them fail on 3ac98bbc; 125 after lesson 7, 28 of them fail on d5b2fa31; 95 after lesson 6; 21 of them fail on 5cd7bc3d, and the file can't even be collected on the lesson-5 head 450fa1e7, because the lesson-6 modules don't exist there). Each lesson's tests fail on the commit before it. I checked this against detached worktrees: old main (all 24 of lesson 1), 827f4188 for lesson 2 (20 fail), 88054276 for lesson 3 (12 fail), 2341755b for lesson 4 (6 fail), and ac5b7131 for the pitch-filter fix (1 fails). A few guards pass on both.
- Green with it: `tests/test_b4_voice_briefed.py` and `tests/test_loopback.py` (required), plus `tests/test_sarahstyle.py`, `tests/test_sarahflow.py` and `tests/test_sarahpitch.py`, because I touch their code paths. 487 passed together (d0ebd56c).
- Trial merges of this branch into sarahpitch, sarahgatekeeper, sarahwords, sarahflow, sarahmood, sarahinterrupt, sarahsmalltalk, sarahhearing, sarahqa and sarahvoice were all clean. sarahacks, sarahtiming, sarahcalibrate and sarahteach couldn't be trial-merged here (the shallow clone has no merge base for them).

## OPEN DECISIONS (for Ray, via the lead)

0c. **Lesson 9, the answer bank** (`answer_bank.BANK`). Ray, please read the 54 answers once. These 11 kinds need your decision, because no approved fact answers them and she says "the team will confirm":
    - SSIP: may she say "CHAS and SafeContractor are both SSIP schemes"? "No SSIP evidence" lost robot sales.
    - Constructionline / TrustMark / CSCS
    - DBS level (basic or enhanced) and a letter of assurance
    - SLAs such as a four-hour P1
    - payment terms (30 / 60 days)
    - minimum job size / small jobs
    - asbestos-awareness training
    - fire-door sign-off wording
    - portals other than Fixflo
    - frameworks / DPS
    - social value
0b. **Lesson 8's new spoken lines:** `EMAIL_REASON` and `CONTACT_REASON`. `CLOSE_REST` is the second half of Ray's own CLOSE_SHORT, said on its own when its first half was heard. Robot calls and Ray's test phone only.
0a. **Lesson 7's new spoken line:** `RESTATE_BACKUP`. It is close to Ray's own pushback line ("handy having a backup on the list for when your usual lot can't get out"). Robot calls and Ray's test phone only.
0. **Lesson 5's new spoken lines** (robot calls and Ray's test phone only):
   - `RESTATE`: "We're ConstFix, a London repairs and maintenance firm, and we'd like a place on your approved contractor list."
   - `CLEAR_ASK_SHORT`: "What's the best email to send our details to?"
   - `CLEAR_ASK` reuses SARAH-PITCH's wording.
   - Also: dropping her apologies for herself, and turning "Would you be open to adding us?" into the address ask.

1. **Switch `voice.objection_tips` from `robot` to `true`** once the robots show the change, so real calls get it.
   It's all prompt notes, plus one new spoken line.
2. **New spoken line:** "What's the best email address for that?" (`script.SEND_ADDRESS_ASK`). It's said only after
   her own "we'll send it over" when no address has been given or asked for. SARAH-PITCH's `EMAIL_ASK` wording could
   replace it if Ray prefers one ask line.
3. **"Yes, we already work through Fixflo"** is steered from COMPANY_FACTS ("we already work through Fixflo"). The
   older CALL_FLOW text (no longer in the prompt) said "never say we're already on it". Please confirm the fact.
4. **One more address ask** when they say "send it then" but haven't given an address (at most 2 a call). The old
   rule was "never ask again". Real people re-ask once with a reason, so this is a judgement call.
5. **The first polite no gets one try** (Ray's prompt: "Push back gently once at most"). The real-call base rate is
   to let a no go about 9 in 10 times. If Ray wants her to let the first soft no go too, `first_no_note` becomes the
   let-go note.

## WORDS overlap (the lead's heads-up)

SARAH-WORDS (a80dab62 / 7b6792fe) also rewrites "Would you be open to adding us?" (to "Could you add us to your
list?") and self-blame (to "My mistake." once a call). In the reply loop my checks run first:
- The weak ask becomes the email ask while an address ask is still allowed (none asked yet, or a second after an
  unanswered first). Otherwise WORDS' plain question stands.
- Self-blame that `gives_up` matches is dropped before WORDS sees it, and the turn is filled with `RESTATE` + the
  ask. WORDS' "My mistake." covers the rest.

My proposal on the board: keep this order. The email ask is the stronger one (SARAH-PITCH's real-call numbers: 59% vs
42%).

## For other lanes (not done here)

- **PITCH:** `_coach_notes` doesn't treat "No, we're fine" or "not giving you a direct email" as pushback. This branch
  filters its pitch note on those turns, but the cleaner fix is in `_coach_notes`.
- **QA / CALIBRATE:** the robots rarely raise "already have contractors", "price" or "not the right person" since
  #266. More game-persona calls with those objections would give real before/after numbers for this lane.
