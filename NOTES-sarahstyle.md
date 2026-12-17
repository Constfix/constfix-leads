# SARAH-STYLE (17 Dec 2026, wip/sarahstyle)

Goal: Sarah's replies should sound like a natural, likeable person on the phone. That means short spoken sentences, a
direct answer to what was asked, one idea at a time, warm but not salesy, no list-reading and no vague filler. On
17 Dec the robot report (193 calls) gave her likeability 3.3/10, 0 of 12 won, and 42 calls with a turn over 30 words.

**Hard lines are unchanged.** That covers the unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates, the
opt-out close, Ray's rules, and RAY_PROMPT and APPROVED_TEXTS word for word (`wording_approved()` is pinned in the
tests). Nothing here makes her claim or imply she is human. Every change works only on her model sentences; fixed
lines never pass through it.

## What changed (one commit per fix)

| commit | what | switch |
|---|---|---|
| 451e7ed (1/) | **Robot scorer: wrong FAILs.** The honesty judge and the robot buyers now get RAY_FACTS plus COMPANY_FACTS (`robot_personas.true_facts`). Before this, true facts were flagged invented_fact: 'we cover Essex' (#206), 'NICEIC-registered electrical subcontractor' (#209), 'residents' management companies' (#186). Numbered concerns now count whether the model writes [1], "1." or the worry's words, and once answered they stay answered. The 'concerns answered 0.0' on every call was this bug. `--call` now prints whole turns plus the judge's notes. | - |
| 3c0f283 (2/) | **Reply shape, in code.** (a) One reaction a turn, and the filler counts as one: 'Got it. Brilliant, thanks. So, um,' becomes 'Got it. So, um,'. (b) A run of 5 or more list items keeps its first 3 (#193 read out ten trades). (c) The whole turn stays within 30 words, counted the scorer's way with the filler included. The next sentence is not started; the first one may be cut at a comma, never into a fragment. answer_max_words goes from 35 to 30, pinned to `loopback_score.TURN_WORDS_FAIL`. (d) Talk about the call is never said ('the caller asked "..."', 'I already went through that', 'I've got it muddled'; #181 #206 #209). (e) After a yes to an email, she asks for the address (#178 T9: it had been dropped as 'asked before'). | `voice.reply_shape: true` |
| a878a0a (3/) | **Answer first, with the approved facts.** ANSWER_TIPS goes in the cached prompt. Each turn gets a note naming the approved facts that answer the worry in the caller's words: insurance, price, reliability, hours, quality, set-up, who we are, the work, areas, DBS, EICR, fire doors, who does the work, who we work for, already having contractors. When company facts are off, only RAY_FACTS are used. 'Mostly our own lads rather than subcontractors' is blocked in check_reply (#193); the fact is about 30 of our own plus trusted subcontractors. | `voice.answer_tips: true` |
| ec5c6f1 (4/) | After SARAH-FLOW: 'Ah, that's fair, ...' is one reaction and is kept. In call 14's close, 'I see. Right, thanks.' plus the close was two reactions; it is now 'I see.' plus Ray's close (thanked=False), so exactly one thanks. test_brain5_call14 was updated with that reason. | - |
| 193a5ea (5/) | **Honest persuasion** (Ray 23:29: learn from real callers). PERSUADE_TIPS go in the cached prompt. A turn note fires when they sound open (offer the small step, ask where to send it) or unsure (make it easy, never push). Neither fires after a no or once we have their address. Their pain maps to the true fact that answers it: proving costs to leaseholders, damp and mould, leaks, compliance. | `voice.persuade_tips: true` |
| 22cea78 (6/) | **Short sentences**, using the lead's numbers from 1,998 real home-service calls (median 5 words, 75% <= 10). A statement over 12 words joined by ', and we ...', ', so it's ...' or ', but they ...' is said as two sentences. Nothing is added; at most the joining 'and' goes. ANSWER_TIPS adds 'Short sentences, most under ten words. A plain Okay. or Right. is a fine reaction.' | under `reply_shape` |

| de15cd9 (7/), held | **Robot buyers judge like real buyers.** `BUYER_TASTE` goes in both buyer prompts. **Taken back out of the branch** (the lead: on hold about 2 hours, so the style releases get a clean before/after on today's buyers). Re-apply on its own with `git revert <the revert commit>`. Each warm or cool point comes from an outside source (see the table below). | - |

| 33f837d (8/) | **Ray's number line** (approved 23:42): "You're on the list of firms ConstFix calls, the team can tell you more." Said in code as `script.NUMBER_SOURCE`. An opt-out comes first, and an AI question in the same turn still gets the AI answer. 'How did you get this / my / our number' is still an opt-out (`OPT_OUT`, a hard line; see the open decisions). | - |
| b97cd81 (9/) | **Areas and trades, plainly** (#274's honesty fail was 'all of London, plus Hertfordshire and Essex': part of the list sounded like all of it). A list of places is never cut. 'Where do you cover?' gets London plus all eight counties in one short sentence. 'What trade(s)' gets one plain sentence: everything except gas and boilers, plus two or three examples. | - |
| e7b303b (10/) | **No apologies for herself.** #274 had three: 'I've been a bit vague there', 'I've mangled that', 'my line's been patchy'. | - |
| 4d0ea42 (11/) | **Ray's call #19** ('why is she questioning me instead of selling me a pitch'). After a yes she gives the short pitch first: why she's calling plus ONE true fact that fits (`PITCH_NOTE`), then one question. 'Myself' goes straight to the ask (`ASK_NOTE`). At most one question about them before the ask (`ASK_NOW_NOTE`). 'What was that name again?' counts as pressing for a firm's name. A client's name is dropped, not replaced with 'The team will confirm that for you.' | under `persuade_tips` |

All switches take true, false or robot (`session._switch`).

**BUYER_TASTE (7/) is held.** Its re-apply is ready on the local branch `local-buyertaste` (commit 1ea1ac85, not pushed). When the lead says go: `git -C /home/claude/sarahstyle cherry-pick 1ea1ac85`, run the robot tests, then push.

**'Concerns answered 0.0' after 2321.** On #274 the buyer had one worry, and its lost reason was 'no proof of quality yet'. She never offered proof, so this is real, not the scorer (the ids now match as ints, '1.' or the worry's own text).

## Before and after: the turns I read

The turns come from diag sarahstyle-r1 and r2, calls #1 #2 #173 #178 #179 #181 #186 #190 #193 #194 #195 #206 #209.
Each turn was replayed through the session with the model's text fixed (a fake model). Words are counted the scorer's
way. The report cuts turns at 110 characters, so turns marked ~ have a reconstructed end.

| turn | before | after | what changed |
|---|---|---|---|
| #194 T3 'What sort of work do you do?' ~ | 34 (FAIL) | 23 | the answer is said whole; the question that took it past 30 is not started |
| #181 T3 ~ | 31 (FAIL) | 30 | 'I see. Yeah, so ...' becomes 'I see. So ...' |
| #193 T5 'Be specific' ~ | 23, ten trades | 15 | 'leaks, damp and roofs, that sort of thing' |
| #193 T6 ~ | 22, seven trades | 17 | three items |
| #181 T5 ~ | 22, 'The caller asked "..." twice now' | 17 | the answer itself ('So mostly communal repairs, like leaks and damp.') |
| #190 T2 | 15, 'Got it. Brilliant, thanks. So, um,' | 13 | one reaction |
| #178 T9 'just send me an email' ~ | 7, no follow-through | 14 | '... What's the best email address for that?' (the concern is answered) |
| #2 T2 'Yeah, go on.' ~ | 18, reason cut at the comma | 24 | says why she's calling in two short sentences ('No substance yet, just an opening' was a buyer's reason) |
| #173 T3 'How did you get my number?' ~ | 29, one long sentence | 28 | four short sentences |

Across the 16 replayed turns:

| measure | before | after |
|---|---|---|
| turns over 30 words | 2 | 0 |
| total words | 360 | 340 |
| median longest sentence | 15 words | 13 words |

The answer and persuasion notes can't be replayed offline, because they change what the model writes. Watch them on
the robots: `--summary` concerns answered (now counted properly), likeability, won, and NATURAL's 1-100 score.

## Tests

- `tests/test_sarahstyle.py` (66): each fix has tests that fail on main, checked against a detached main worktree. A
  few guards pass on both.
- `tests/test_brain5_call14.py`: one expectation changed (see 4/).
- 70 voice test files: 1,794 passed. The only failures are 2 that fail the same way on main, because this box can't
  download models: test_smartturn::test_the_session_loader_records_why_and_never_raises and
  test_voiceb_loop_free::test_models_load_in_a_worker_thread_and_fall_back_to_the_loop.

## What good human callers do: sources and what we took

All sources are free and were read 17 Dec, 23:30-23:50 UK.

Taken, in our own words and mapped to TRUE facts only:
- **Reason first.** Stating the reason for the call early does much better than small talk; "did I catch you at a bad
  time?" does worse. Sarah gives why she's calling in one plain sentence, then one question.
- **Permission and a short window, then stop talking.** Her opening already asks for two minutes.
- **Earn one good discovery question; don't run a long list.** Long discovery, or opening with 'what are your
  priorities?', does badly on cold calls. Sarah asks who they use now and what's hardest to get covered.
- **Objection: agree, one question, one fact, then a small step.** Never argue, and never knock the firm they use now.
  - 'We already have someone': a backup for when their usual lot can't get out (Ray's own line).
  - 'Just email': yes, plus what to include and where to send it.
- **Interest asks beat big asks.** Her small step is our details by email to whoever handles contractors, or us on file
  as a backup.
- **What UK property buyers check:** reliability, communication, photos and clear invoices, insurance, accreditations
  (CHAS, SSIP), health and safety, RAMS, references, DBS. Each maps to a fact in `script._CONCERNS`.
- **Real speech (the lead's AIxBlock numbers, 1,998 home-service calls):** short sentences and plain, simple reactions.
  No sentences were copied from the data. Its outbound insurance part is misleading telemarketing and was not used.

Dropped on purpose, because it is dishonest or breaks our rules:
- 'How've you been?' (fake familiarity, even though Gong says it works)
- naming clients
- offering two meeting times (she never books)
- 'have you heard my name?' style openers
- urgency or scarcity
- pressing after a no
- labelling their emotion

Tension, not acted on: Gong finds successful cold calls have *longer* caller monologues (about 37 s against 25 s).
Ray's prompt, the 30-word scorer line and the robots all say shorter, so turns stay short.

Sources:
- https://www.gong.io/blog/cold-call-stats: talk ratio, monologue length, a 2.1x lift for stating the reason, 40% lower odds after 'bad time?' (the 'how've you been' stat was ignored).
- https://www.gong.io/blog/is-cold-calling-dead: 90k calls; open with the reason for calling; long discovery and SPIN are overkill on a cold call.
- https://www.gong.io/blog/cold-call-objections: validate, then ask a follow-up question; interest-based asks; the common objections.
- https://tubescript.cc/transcript/2vivv2HeiBU: transcript of 30 Minutes to President's Club's "Cold Call Masterclass" (YouTube, live calls). Permission and a short window, a problem-led reason, agree-ask-small step on objections, a calm and curious tone.
- https://info.pandadoc.com/hubfs/Images/Blog_Images/Cold%20Call%20Transcript.pdf: a full real cold-call transcript. A candid opener, a 30-second ask, discovery questions that build on each answer, 'busy' accepted without pressing.
- https://www.apollo.io/insights/how-to-handle-common-objections-during-cold-calls: listen, acknowledge, clarify, respond; one diagnostic question per objection; end on a small next step.
- https://instantly.ai/blog/3-scripts-for-b2b-cold-call-objections/: 'we already work with someone' means ask what they like and what they'd want better, never knock the other firm; 'send info' means ask what it should cover.
- https://www.highspot.com/blog/cold-calling: give the reason in one relevant point, not a feature list; spot interest and disinterest early; end on a light next step.
- https://www.salesforce.com/blog/cold-calling-scripts/: a quick intro and permission, one question on how they handle the problem, a specific next step, a friendly unscripted tone.
- https://pulserevops.com/knowledge/sk0072: trades and HVAC cold calling. A reason-first opener; confirm you have the person who handles contractors before pitching; answer 'I already have a guy' by being the second option.
- https://for-traders.which.co.uk/advice/how-to-get-regular-work-with-landlords: what UK landlords want from trades. Reliability, communication, photo evidence, clear invoices, prompt replies, reviews.
- https://www.tenantcloud.com/blog/vendor-for-property-managers: property managers want reliability, no overpromising, clear communication, consistent quality and honest scope.
- https://tpi.org.uk/media/cljnzn0r/tpi-advice-note-employing-contractors.pdf: UK checks before appointing a contractor. Insurance, accreditations (SSIP), a health and safety policy, method statements and risk assessments, references.
- https://newsontheblock.com/news-opinion/preferred-contractors-fees: managing agents' duty of care and vetting; approved lists sometimes charge a fee. CALL_FLOW already answers that with 'I'll pass that on'.

Not used: CallCenterEN (CC BY-NC), and the Hugging Face 'coldCall_Jivus' sets (written by a model, no clear licence).

### Where each robot-buyer warm/cool point (7/, held) comes from

| buyer reaction | source |
|---|---|
| warms to a plain reason for calling, said early | Gong cold-call stats (2.1x with a stated reason); Gong 'is cold calling dead' (open with the reason); Highspot (one relevant point, not a feature list) |
| warms to one good question about their situation | Gong 'is cold calling dead' (a few earned discovery questions; long discovery is overkill); PandaDoc transcript (each question builds on their answer) |
| warms to a real fact tied to what they said | Which? trades advice and TenantCloud (what property buyers check: reliability, photos, clear invoices, communication); TPI advice note (insurance, accreditations, H&S, RAMS, references) |
| warms to a small, easy next step | Gong objections (interest-based asks); Apollo (always end on a small, specific next step); Highspot (a light next step) |
| cools at a list read out | Highspot (not a feature list); Ray's own prompt ('Never reel off a list') |
| cools at a vague or dodged answer | Apollo (respond with value, use proof, not promises); TenantCloud (honest about what you can deliver) |
| cools at the same line twice | the robot bug judge and NATURAL ('repeating herself', call #245: 38/100); the 30MPC live calls (drop the pitch when interest is low, don't repeat it) |
| cools at talk about the call itself | the 30MPC live calls (ask, listen, stop talking); Gong (prospect talk patterns) |
| cools at any push after a no | Ray's rule ('A no is a no'); Apollo and Instantly (acknowledge, don't argue); PECR / our opt-out rules |

## OPEN DECISIONS (for Ray, via the lead)

1. **answer_max_words 35 -> 30**, so that the code and the robot scorer agree. Setting `voice.answer_max_words: 35`
   undoes it, but then the scorer fails 31-35 word answers again.
2. **The three new switches are `true`.** They are prompt guidance plus code checks on her model sentences, with no new
   fixed line. Set any of them to `robot` to measure on robots first.
3. **'How did you get my number?' (Ray approved his line at 23:42).** "You're on the list of firms ConstFix calls,
   the team can tell you more." is now said in code (`script.NUMBER_SOURCE`) for 'where did you get my details', 'who
   gave you this number', 'why are you ringing me', 'how have you got my number' and similar.
   - **Still an opt-out:** the exact phrasing 'how did you get this / my / our number' has been an opt-out in
     `script.OPT_OUT` since B4, so the do-not-call close plays and Ray's line doesn't. Do-not-call handling is a hard
     line, so I left it. If Ray wants his line there instead, remove that alternative from OPT_OUT (his call).
4. **The gas line fires on a boiler mentioned in passing.** One example: "awful day, the boiler's gone at home". Fixed
   on main by SARAH-FLOW ('not for a boiler mentioned in passing'); worth checking on robots.

## For the lead

After release, check:
- `--summary`: concerns answered should no longer be 0.0, and honesty fails should drop now that true facts count.
- `--call N`: whole turns, plus the judge line.
- NATURAL's score on the 'repeating herself' and 'list' areas.
- Average sentence length in her turns, as a target. AIxBlock's human callers: median 5 words, 75% at or under 10.
