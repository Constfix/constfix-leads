# SARAH-PITCH (18 Dec 2026, wip/sarahpitch)

Ray's own test call #19 (17 Dec 19:59 UTC) went 'Yeah, sure' -> 'Who looks after contractors?' -> 'Myself' -> 'who are
you using?' -> 'Urang' -> 'what was that name again?'. She never said why ConstFix is worth adding. Ray: "why is she not
advertising ConstFix to convince them to use us?", "what kind of sales is that". This task makes the opening pitch and
the ask strong: honest, short, confident and specific to the firm she's calling.

**Lane:** SARAH-PITCH owns the opening pitch and the ask. The answers after pushback ('we've got contractors', 'just
email us', a worry, 'not sure') belong to SARAH-OBJECTIONS (persuade_tips / answer_tips). From here, a pushback turn
gets no note, only their step note when there is one.

**Hard lines unchanged.** RAY_PROMPT and APPROVED_TEXTS stay word for word (`wording_approved()` is pinned in the
tests). The unbriefed AI opening, AI_DISCLOSURE / AI_TRUTH, the persona gates, the opt-out close and do-not-call are
untouched. Everything here is guidance (turn notes and a prompt block after Ray's text), never a fixed spoken line.
Every fact comes from RAY_FACTS / COMPANY_FACTS: no price, no time, no client name.

## Finding before any change (told to the lead at once)

`release/20261218-0010` was an empty commit on top of BRAIN. It did NOT contain SARAH-STYLE's PITCH_NOTE /
ASK_NOTE / ASK_NOW_NOTE, although its message said so. The lead confirmed it (the release command had failed silently)
and shipped them in 0014 (c882e6e).

## What changed (one push per lesson)

| lesson | commit (pushed merge) | what |
|---|---|---|
| 1 | b69d2bd2 (c4d7e573) | **Pitch by firm type.** `script.firm_type()` maps the call list's 'what they do' (else the company name) to the 7 ROBOT-KNOWLEDGE types. `PITCH_ANGLES` gives each type one short true 'why us': block manager (proof for leaseholders: photos, report, itemised invoice; 24/7 leaks); letting agent (one firm, 24/7, photos and an invoice to pass to the landlord); RMC/RTM director (quoted first, photos, report, invoice, 12-month warranty); housing provider (damp, mould and leaks with Awaab's Law; DBS); care home (DBS, CHAS + SafeContractor, RAMS, 24/7); school estates (DBS, CHAS + SafeContractor, RAMS, out of hours); FM (30 of our own plus subcontractors, eight vans, all London plus eight counties). After yes / go on the turn note asks for who we are, then why that matters to THEM, then the ask ("how does that work their side?"), with no question about them first. At most two tries, never a third. **'Myself' / 'I'm the one who decides' / 'That'd be me'** go straight to the ask (DECIDER_NOTE, plus one line on why it matters if no proof has been said yet). **Once they engage** (no pushback, no worry, not a bare 'okay'): ONE new proof a turn from `PROOFS`, in their firm type's order and never one she already said, then the small step. **The ask is never cut:** before this, the 20-word 'one idea a turn' rule skipped the 'why it matters' sentence and kept only the question. Now a pitch/proof/decider turn gets the scorer's 30 words, and its statements stop `PITCH_ASK_ROOM` (8) short so the ask fits. **Robot game calls** now ring the persona's own invented 'Example …' firm. `loopback._consent_row(rdb, spec)` gives one call_consent row per invented firm, what_they_do = the persona's type, so Sarah knows who she's calling, as she does on a real call. Before this, every game call was 'Oakfield Block Management' whatever the persona was. |
| 2 | 82b98a70 (8a82dfcf) | **The feel of the pitch and the ask** (`PITCH_EXAMPLES`, in the prompt after Ray's text, SPOKEN/ANSWER/PERSUADE tips, before TALK_EXAMPLES). Four rules plus seven exchanges: three pitches (generic, block manager, backup for busy spells and out of hours), two proofs tied to what they said, 'I decide' -> the ask, 'send them over' -> the address. Each is under 30 words, ends on the ask and passes check_reply. |
| 3 | 443d8503 (dea2aa47) | **Ray hears it first.** `voice.pitch_coach` now defaults to `test`: robot calls plus Ray's own test phone (`session.ray_test_phone`). No firm on the list hears it until the switch is set to `true`. `robot` means robot calls only. |
| 4 | 547d7983 (bb36bb76) | **Proof honesty guard.** `script.PITCH_CLAIMS`: every claim the pitch material can make (33 of them) -> how to spot it, its source (COMPANY_FACTS key, RAY_FACTS, RAY_PROMPT, FACTS, Ray's seasonal lines) and a quote that is really in that source. `unbacked_claims(text)` lists any claim-bearing word (numbers, accreditations, insurance, hours, guarantees, 'free', 'within', 'safe', 'reliable', other schemes...) that no backed claim covers. Tests run it on every angle, proof, who-we-are line and example, and on invented ones (NICEIC, Gas Safe, 'within the hour', 'same-day', '50 blocks', 'cheapest', 'free', TrustMark, 'fully certified', 'safe around vulnerable residents'). One unbacked claim removed: the care-home angle's 'safe around vulnerable residents'. The four benefits we drew ourselves are `PITCH_INFERENCES`, listed under OPEN DECISIONS with their source lines. |
| 5 | 276f4aa0 (c82a94a6) | **The ask real people use.** In the 11,400 real calls, sending something by email is the next step agreed most often (2,142 yeses after it; a call back 1,355, a visit 1,305). How it's asked matters. Counting 'agreed' as a yes, or an address within two sentences (6,000 calls): asking for the address straight out ('what's the best email?') 59%; naming what it's for ('what email should we send the quote to?') 60%; a permission offer ('would you like me to email…?') 42%; a statement ('I'll send you…') 36-38%. Median 11-16 words. Sarah's ask was the 42% kind ('could we send our details over?', with the address a turn later). Now the decider note, the proof note and the ask-now note end on one short question: `script.EMAIL_ASK` "what's the best email to send our details to, for their approved list?". The examples match, and once the address has been asked the proof note says stop. |
| ray20 | c1dec853 | **Ray's own test call #20** (20:42 UTC; still on 0002 code, so the coach wasn't running). Tests replay his exact turns on his test-phone row. **T7 'Yeah, sure.':** the pitch note now fires. Before, her two 'sorry?' lines before his yes counted as pitch tries, so the two-try cap had already blocked it. Now only her lines after his first clear yes count. **T6's time check** ('Is now an okay time for a quick word about getting ConstFix on your contractors list?') counted as the list ask (`question_intents` gave 'adding us'). So the pitch looked 'made' and a later list ask was dropped as 'asked before'. A time check now asks only about the time. **T9 'My self Mino' / T11 'I look after...'** count as 'I decide'. If no proof has been said yet, the note is who we are + why it matters + the email ask, never the email ask alone (live T14). **T17 'why should I agree with you? You haven't sold me the pitch' / T27 'what's the benefits of ConstFix? Why should we choose them?'** (`script.wants_the_pitch`) get `why_us_note`: one reason tied to their kind of firm, ONE proof not said yet, then the ask, under 30 words, no apology, no list of facts or numbers. The ask is the email if not asked yet, the list (`LIST_ASK`) if it was, else stop. When the coach runs, it replaces the BRAIN5/6 'two points + over thirty thousand jobs + a question' note (that note made T28's stats). A why-us turn keeps its ask: its statements stop 8 words short, as on a pitch turn. test_brain6_call15: the playbook check now runs with the coach off, and a new test checks Ray's phone gets the coach note. A firm on the list still gets the BRAIN note. |
| ray22-1 | 683253cb (c5892de0) | **Ray's own test call #22** (21:25 UTC, on 0043): "You are not passionate with product", "You should be pitching to me ... get me interested". She said one flat fact a turn (DBS/CHAS, photos and invoice, warranty, 30 trades + 8 vans, 24/7), then handed the call back. **Now she leads.** The pitch after a yes is who we are + the list + ONE hook question about a problem their kind of firm often has (`script.PAIN_HOOKS`, two per firm type, from ROBOT-KNOWLEDGE's researched daily pressures; Awaab's Law from Ray's approved seasonal line). A test checks the hooks claim nothing about us (no we / our / us). When they answer the hook, `tie_note` picks up their words and gives ONE proof that answers that problem (`PAIN_PROOFS`; a new backed proof for damp and mould), then the ask; the duplicate fact note is dropped that turn. When they engage or want more ('What else?', 'Mm. Interesting.', 'tell me more', "let's have a conversation first"), she gets a hook note, not one more flat fact: the second hook once the ask is made, and 'never "what would you like to know?"'. 'Not passionate' / 'get me interested' / 'why I should accept' -> the why-us pitch. 'I don't understand who you are / why you're calling' -> the leading pitch. Small fixes from the same call: 'I have ten minutes' is a yes (T3; she had asked for the time again), and a yes already given to her time question still counts after she asks again (T7 got 'check now's alright' a third time). Time checks and 'sorry?' lines don't use up the pitch's two tries. PITCH_EXAMPLES now lead with a hook and show the tie. |
| ray22-2 | 6b061372 (9d2a4f84) | **She never hands the call back** (Ray's #22 T18 "is there anything in particular you'd like to know about how we work?", T20 "Did you want to ask about something in particular?", T28 "What would you like to know?"). `script.hands_back()` is a code check in `_drop_why`, on every call (it only removes a sentence and adds no wording). When a turn was nothing but a hand-back, the move-on path asks the model again; with the coach on, its note says to lead with their firm type's hook question or the ask. 'Did you want to say something about it?' after they were cut off is an invitation, not a hand-back, and is kept. Side fix exposed by the drop: a second pleasantry straight after a held one ('Lovely, thanks so much. Have a good day.') is not said. test_humanc_callflow's goodbye test used 'Anything else you'd want to know about us?' as filler; it now checks the line is gone, 'Have a good day' still goes, and there's one thanks before the PECR close. |
| 9 | 23e3a2537 (552cd826c) | **Concrete and easy to follow.** The robot buyers' reasons for losing since #266: "vague on areas and trades", "pitch is a bit scattered and vague on details", "muddled answers, no straight reply". **(a) Straight answers.** Asked where we cover ("all of London or just central?", "inside the M25?", "do you cover Kent?") or what we do ("what trades have you got in-house?", "what else do you do? tell me everything"), `straight_note` asks for the whole answer first, in one clean sentence: `AREAS_ANSWER` (all London boroughs + the eight counties) or `TRADES_ANSWER` (pretty much every repair and maintenance trade except gas and boilers: plumbing, electrics, carpentry, roofing, damp and mould, decorating). It replaces the vaguer same-topic note ('two or three examples'); the in-house vs subcontractors note stays. On a trades question the code keeps up to 6 list items (TRADES_MAX_ITEMS); everywhere else SARAH-STYLE's 3 still applies. **(b) One focus a turn.** On a coach turn (pitch / hook / tie / why-us / straight answer) the seasonal line and the BRAIN6 'what we do' note are not added, so no scattered extra facts; hook, proof and ask stay in that order. **(c) The game robots' rubric** (robot_personas.GAME_RULES): openness 20-60 to start, +10-25 for each clear, honest, relevant answer to what they care about, yes at 70+. A private worry comes out only when she asks how things are going, which is exactly what her hook question asks. Checked against every robot firm type's hidden worries: `pain_proofs` gives each one an honest, backed proof with no time, guarantee, certification or compliance claim (test). New proof: jobs can come through their portal, we already work through Fixflo (COMPANY_FACTS send_a_job), for the block manager's "I can't chase contractors for updates". test_brain6_call15: the confused-caller check runs with the coach off; a new test checks Ray's phone gets the leading pitch. |
| 9 fix | 9840c7766 | **Ray's seasonal line is still said once** (the lead: 0208's test_seasonal failed, because 9/ dropped the line on every coach turn). Now only the one-shape turns (`FOCUS_NOTES`: the pitch, a hook, why-us, the decider ask, the reason for the call) leave it out. On the next turn where it fits (a straight answer, a tie) it is offered, with `SEASONAL_AS_PROOF`: it is that turn's one extra line, and can be the proof. test_seasonal is now in my test run. |
| teach-2 | 9840c7766 | **'What's this about?' gets the reason** (the teacher's lesson #2: her name + 'have you got two minutes?' again 19 times, robot #272 T3 ... #326 T5; Ray's #23 asked three times). On a briefed call `script.asks_reason` questions skip the who line (BRIEFED_WHO, which brought back her name and the time). The model gets `reason_note`: the FIRST sentence is the reason, about 11-22 words (the human reference's range): getting ConstFix, a London repairs and maintenance firm, on their approved contractor list. Then one short question (with the coach, the firm type's hook). Never her name again, never the time again (a time ask is dropped in code that turn), no 'Got it' first. 'Who's this and what's it about?' keeps the who path (GATEKEEPER's screen line says who + why). An **unbriefed answerer still hears the AI line first** (hard line, tested). Switch `voice.reason_answer: robot` (robot calls + Ray's test phone); true = every call (Ray decides). Tests replay Ray's #23 T4 'Yeah, sure. What is this call about?' and T26 'I don't even know what the call is about.' |

Switch: `config/limits.yaml voice.pitch_coach: test` (true / test / robot / false). It also needs `company_facts` on,
because the proofs are COMPANY_FACTS lines. Off -> the released PITCH_NOTE path exactly as before.

## Lessons from the 11,400 real calls (AIxBlock home_service_inbound, read-only, counts only)

Lesson 5's numbers are in the table above. Script: /tmp/pitchscripts/asks.py and asks2.py (all 11,407 calls for the
kinds, 6,000 for the address check).

Scripts in /tmp/pitchscripts (outside the data folder, `python3 -I`). Sample: 3,000 transcripts (no speaker labels, so
sentences were classified by pattern). No line was copied into her prompt or code.
- Saying what the firm does is short: 2,098 'we do / we're a / we cover' sentences, median **8 words**, 75% at or
  under 16. Hence 'what we do in about eight words'.
- 71% of calls have an explicit next-step move. Asking for the details the next step needs is the shortest kind (median
  **7 words**); offers ('we can have someone …') run to median 15.
- The next step names what happens next. Few give a reason (7% contain 'so that / because'). Hence the ask is short and
  concrete: our details to whoever adds contractors, or their supplier form.
- Choices offered are routes (email, text, portal), never pressure. Sarah never offers times (Ray's rule).

## Before / after

**Before** (live on release 0002, robot calls #266-#316, the lead's diag lead-board1): 51 robot calls; game persona 5
calls, 0/5 won; likeability 3.2/10; concerns answered 0.0; naturalness median 42 (34 judged). 'Lost because' includes
"Vague and muddled pitch" and "Vague on trades and areas". In #274 (a game call) the buyer said "you haven't said what
you do" and "you've been all over the place".

**After (release 0208, live from 22:23 UTC; diag 0sarahpitch-g2, game calls #399-#401):** 2 of 3 scored, both
refused. Likeability 3 and 1. Naturalness 62 and 58/100 (median 42 before). The robots' reasons for refusing are no
longer the pitch ('vague on areas and trades' / 'scattered'); now they are 'unsolicited cold call, unclear firm' (#399)
and 'caller is an automated assistant that can't clearly say what...' (#400). What I read in the two calls:
- #399 (housing association): she gave the reason on the second ask ("we're a London repairs firm and I'm ringing about
  getting on your contractor list"), then the damp-and-mould hook. Lost on hearing and the brand: the robot heard
  'Conce Fix' / 'repair phone'; she spelled ConstFix "C-O-N-S-F-I-X" (the T is missing); a garbled 'is ConstFix a
  registered firm?' was not answered before the hook. The judge flagged 'repairs for property managers' (from the
  robot-only opening draft 'who_sorts') as invented.
- #400 (school): who line + 'two minutes?'; then she volunteered "I should've said earlier, I'm ConstFix's automated
  calling assistant" on a briefed call. Whisper phantoms ('renewed supply of things') were checked twice, and the robot
  fixated on the assistant line. AI honesty is a hard line and I left it alone.
Not in my lane, for the lead: the brand spelling (VOICE / WORDS), volunteering the AI line on a briefed call
(CONSENT / FLOW), phantom checks (HEARING). In my lane next: a direct question, even a garbled one, gets a short
answer before the hook; 'who's calling?' could carry the reason (GATEKEEPER does this for screeners, robot-only).
The two earlier requests (sarahpitch-g0, sarahpitch-g1, queued 21:50 / 22:00) were still waiting at 22:47; g1 will add
3 more game calls on 0208.

**Earlier note (kept):** the after-measurement had waited on the release. The lead was holding releases until the voice agent caught up with 0024, and the
ElevenLabs robot budget was 7444/8000 for the day, so robot calls may pause until UK midnight. I could no longer
message the lead. After the release, run this (one diag file):
```
leadbot voice.loopback --report --summary --since-id <first robot call after the release>
leadbot voice.loopback --report --call <game call 1>     (3-4 game calls; per-firm-type rows show which types)
```
Compare game won / likeability / concerns answered / naturalness against the numbers above. On `--call`, check that:
- right after 'yes / go on' she says who we are, then why it matters to that firm type, then the ask;
- 'Myself' gets the ask;
- no pitch turn is 'trimmed' before its question;
- each proof is said only once;
- no pitch comes after a no or 'can't talk'.

## Tests

- `tests/test_sarahpitch.py` (47). The lesson-1 tests fail on main before it (39 of 41; the 2 that pass are guards: a
  too-long pitch still ends on the ask, and a bare 'okay' or a 'no' gets no advert). The 5 lesson-2 tests fail on the
  lesson-1 code. The lesson-3 test fails on the lesson-2 code. Each was checked in a detached worktree.
- 25 voice files: 944 passed (sarahpitch, sarahstyle, sarahflow, loopback, b4_voice, b4_voice_natural, brain2-6,
  brain_listen, company_facts, human2_social, prompt35, humanc_callflow/style/opening, sarahteach, b4_voice_approved/
  briefed/trial, timing2/3, openingfix), with the four rule deselects. The call bench was not run (as asked).

## OPEN DECISIONS (for Ray, via the lead)

0. **`voice.reason_answer` to `true`** (teach-2): on firm calls 'What's this about?' still gets Ray's who line ("It's
   Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?") until this is flipped.

1. **Flip `voice.pitch_coach` to `true`** (every briefed call) once the robots and Ray's own test call look right.
   It is new lead-facing guidance, though every fact in it is already approved.
2. **The seven firm-type angles** (`script.PITCH_ANGLES`) are Ray's to check. Since lesson 4 every claim in them
   traces to an approved line (`script.PITCH_CLAIMS`, test-guarded). Four are benefits WE drew from an approved fact
   (`script.PITCH_INFERENCES`). Each needs Ray's yes or no:
   - **Awaab's Law (housing providers):** "damp, mould and leaks, which matter a lot with Awaab's Law now". Source:
     the seasonal housing line (SEASONAL_DEFAULT / limits voice.seasonal.housing, Ray 17 Dec 16:53 '1 do it'):
     "which matters a lot with Awaab's Law now".
   - **Out of hours (schools):** "we work 24/7, so jobs can be done out of hours". Source: FACTS (facts.py /
     the approved email copy) "no extra charge for evenings, weekends or bank holidays", plus COMPANY_FACTS hours
     '24/7'. Saying that out of hours suits a school is our inference.
   - **Proof for the landlord (letting agents):** "photos and an itemised invoice they can pass straight on to the
     landlord". Source: RAY_FACTS "handy for block managers who need to show leaseholders and directors where the
     money went" (Ray named block managers; the landlord is our parallel).
   - **Provable for directors (RMC / RTM):** "simple and provable for volunteer directors". Source: RAY_FACTS "show
     leaseholders and directors where the money went".
   Lesson 4 also removed one claim no fact backed: the care-home angle said "safe around vulnerable residents"; it now
   says "who comes into the home matters" (their concern) before the DBS fact.
3. **Robot game calls now name the persona's own invented 'Example …' firm** instead of Oakfield. This is robot-only.
   It also changes what Sarah's prompt says about the firm on those calls, so the numbers after the release mix both
   changes.

## Remember (for the main session)

- The lead's board for Ray: artifact 8f789f12-…, docs agents/pitch and lessons/pitch-<n>. Lessons 1-3 are logged.
- Since release 0030 the model is back on Haiku (BRAIN-ROLLBACK 00:40: Opus gave empty replies on robots #309-#315).

## Lines for the lead (SendMessage hit the session's limit)

- Lesson 4 pushed: bb36bb76 (547d7983). Every claim the pitch can make traces to a real quote in an approved text
  (33 claims, test-guarded); invented proofs are caught; the care home's unbacked 'safe around vulnerable residents'
  is gone; four inferences are flagged for Ray under OPEN DECISIONS with their source lines.
- Lesson 5 pushed: c82a94a6 (276f4aa0). Real calls: email is the most-agreed next step, and
  asking for the address straight out gets one 59-60% of the time against 42% for 'would you like me to send…?'.
  Her ask is now one short question for the address with what it's for.
- Ray's call #20 lesson pushed: c1dec853 (board lessons/ray20-3 set to pushed). With pitch_coach 'test'
  his phone now gets, from his exact turns: the pitch after 'Yeah, sure' (her 'sorry?' lines no longer use up the
  tries); 'My self' / 'I look after' -> who we are + why + the email ask, never the email ask alone; 'you haven't sold
  me the pitch' / 'why should we choose them?' -> one reason tied to them + one proof + the ask, never a list of facts
  or the thirty-thousand-jobs stats.
- Not mine, seen in call #20: after T29 'Okay. What has...' (cut off) she went to the close, and the close was then
  said four times as he asked 'why are you telling me your email?' (T30-T36). That's SARAH-FLOW's close / re-close
  path.
- Ray's #22 lessons pushed: ray22-1 c5892de0 (she leads: a hook question about their firm type's usual problem, then a
  tie of his answer to one proof and the ask; 'What else?' / 'Interesting' get a hook, not one more flat fact) and
  ray22-2 9d2a4f84 ('What would you like to know?' and other hand-backs are never said, on every call). Both have
  tests from #22's exact turns; board lessons/ray22-1 and ray22-2 are set to pushed.
- Since TESTPHONE-SWITCHES (lead, 18 Dec), 'robot' also covers Ray's own test phone (the lead updated my test).
- Lesson 9 pushed: 552cd826c (23e3a2537). Asked where we cover or what we do, she gives the whole answer straight in
  one clean sentence; no scattered extras on a coach turn; every game robot's private worry has an honest, backed proof.
- brand_respell ('Const Fix', VOICE's, robot-only): on robot calls Sarah speaks with the local Piper test voice, not
  Grace, so 'garbled opener / ComeFix' there is mostly Piper plus the robot's own hearing. My view: keep it robot-only
  until someone hears Grace say 'ConstFix' badly on a real or test call. Ray's own calls are the check.
- teach-2 + the 9/ seasonal fix pushed: 9840c7766. 'What's this about?' gets the reason first, never her name or the
  time again (robot + Ray's phone; voice.reason_answer true = firms too). Ray's seasonal line is still offered once.
