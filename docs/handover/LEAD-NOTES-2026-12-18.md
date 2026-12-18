# Coaching loop notes (lead), 18 Dec 00:32 Tbilisi

Board: artifact slug 8f789f12-0286-442a-904a-56c8221438a3 (https://claude.ai/artifact/JiZ5bopW81AsrtgWjgy1o8)
Docs on the board:
- board/sarah: natural, sales, openings, clean, hearing, calls, release, voice_release, headline, checked_at, next_check. Written by the lead only.
- history/<ms>: {t, overall, metrics}. Lead only.
- agents/<id>: {order, name, lane, status, doing, lessons}. Agents write their own.
- lessons/<id>-<n>: {agent, agent_name, n, title, status pushed|released, release, hash, at}. Agents create them; the lead marks them released.
- commands/*: {kind lesson|pause|resume|focus|note, agent, metric, text, status queued|done, reply, at}. Written by Ray from the page; the lead acts on them and marks them done.

Agents (id -> board id, branch):
- a15936ebde623769a flow (wip/sarahflow)
- a6f5f761f00372d82 pitch (wip/sarahpitch). Switch voice.pitch_coach robot.
- aa403a8bf0378a002 teach (wip/sarahteach): ranked lesson list
- adab2bda57099edaa timing (wip/sarahtiming). Also root-causing the empty Opus replies.
- a3627731fbe027676 qa (wip/sarahqa)
- a4fc0a2d81b4c41e6 hearing (wip/sarahhearing)
- ac21f5c0ca5fbbccf objections (wip/sarahobjections)
- ae194dd215c0b0066 gatekeeper (wip/sarahgatekeeper)
- a51764b0352960e34 calibrate (wip/sarahcalibrate). 8a483757 needs a release, then it runs one capped calibration.
- a9413795433affefa interrupt (wip/sarahinterrupt). Has timing's bgstop patch.
- a3f77eaeef9bb7352 words (wip/sarahwords)
- a9037a6fd99aaf392 acks (wip/sarahacks)
- abfc90d670b51d844 voice (wip/sarahvoice)
- af4c2ac8817577e9a smalltalk (wip/sarahsmalltalk)
- a0289a88f950c7f69 mood (wip/sarahmood)

01:22 Tbilisi: RELEASE 0122 = flow 5def5fa6, pitch eec308a0, timing 569a3c16, hearing 9ffb1445, interrupt f64ff9e8, voice 8aa31416, acks 0788924d, gatekeeper 2801bb34, words bf3c460d, objections 5cd7bc3d, calibrate d8421df1, qa 0ab18382. Robot calls on Opus (voice.loopback.sarah_model). voice.model stays Haiku. 2069+619 tests green. Board marked released 0122.
HELD, now READY for the next bundle (both merged 0122, tests green): smalltalk 13b49636, mood 5e5002a0. Merge smalltalk first, then mood (mood's note stays last).
21:26 UTC: 0122 deployed on the bot; the voice was still building (started_for 0043).
NEXT: wait for voice started_for == 0122 (use a diag `status`). Then robot summary since the first call after that. Watch Opus llm_ttft and llm_cut_max_tokens on robot calls. If OK, flip voice.model to claude-opus-5-5 in a config-only release (Ray asked). Mark the new baseline on the board (cal-6 ruler).
Ray #21 (20:59 UTC, ran on 0043): board ray21-1..4. Open with Ray: on his briefed phone, she said "I'm an automated calling assistant" when he said "you sound very human" and when re-introducing. That's a hard line: she never implies she's human. A re-intro on a briefed call could match the briefed opening (FLOW), but answering honestly stays.

01:43 Tbilisi: RELEASE 0143 = TESTPHONE-SWITCHES ('robot' = robot calls + Ray's own test phone), smalltalk 13b49636, mood 5e5002a0, pitch f9bdcaed (PAIN_HOOKS lead the call). 2235 tests green.
Robot #343+ (0122, Opus on robots): 15 scored, 5 clean; natural 42 (cal-6); sales 0/4; slow replies x5 top; first audio 2.57 s; $0.053 a call; honesty FAILs #354 and #357 (diag 0lead-honesty; QA is checking). voice.model stays Haiku until the Opus speed and honesty checks pass.
All 15 agents were resumed at 01:45 with next lessons.
FIX IN NEXT BUNDLE: tests/test_latency.py::test_robot_test_calls_use_the_same_voice_model_as_a_real_call fails on main since 0122, because robots now use voice.loopback.sarah_model (Opus). Update the test so a deliberate robot-only override is allowed.
READY for the next bundle: flow 49045c20 (Ray #23: 'what we are' said once, one time check per call, explain before 'how does that work?'; it updated tests in the briefed/smalltalk/brain2 files), objections 450fa1e7 (confident restate plus CLEAR_ASK, apologies and exit offers dropped. OVERLAP: WORDS turns 'would you be open to adding us' into 'Could you add us…' while OBJECTIONS turns it into CLEAR_ASK (the email). Check which wins after the merge, and run words+objections+mood+pitch tests together), mood bb4d5be3 (annoyed with HER: one calm acknowledgement, then the answer; new fallback line behind voice.mood, open decision 8), smalltalk ddd81249 (off-topic chat then a bridge back; the character line; no apologising for ringing), voice 243e62d4 (lesson 6, expressive delivery: [calm] to annoyed, [warmly] to a problem, one [cheerfully] pitch line; voice.expressive robot incl. Ray's phone; brand_respell now also on Ray's phone; conftest change), acks 7cabc7dc (no 'Got it' in the prompt on every call, not just behind a switch: tell Ray), hearing 73d3fc65 (Ray #23 mishearings: tank->thank, 'what did he say', the email non-answer gets "Sorry?"), words a80dab62 (no self-blame runs; one plain question: either/or 14.8 -> 1.2, 'open to' 7.4 -> 0 per 100 turns; it changed test_sarahmood's expectation, so tell MOOD), interrupt 30d7f4b3 (open_early: she opens after 1.1 s of silence, not 1.7 s; robot + Ray's phone. After the release: run --persona silent and hello_first. Tell TIMING about open_early_s), calibrate 14a1d4ee (score Ray's own test calls: `--score-test-calls N`; after the release it runs 10 and sends the median, which goes on the board as "your calls"), pitch 89a151992 (ray22-2 hands_back check on every call; lesson 9: areas and trades in one clean sentence, order hook > proof > ask, a proof for each game worry). Robot calls use the PIPER voice for Sarah, not Grace, so robot scores don't cover Grace's sound. Tell PITCH the release time and the first call id after it (it runs --persona game). Ray asked (01:40-01:42): continuous lessons, voice emotion, personality, off-topic chat then bridge back to ConstFix, sales skills, learn faster. "A life": I said no invented human life facts (hard line); personality and emotion yes.

02:08 Tbilisi: RELEASE 0208 = flow e3eed5a1, timing 8d0a763a, hearing 73d3fc65, interrupt 508c848a, acks da9afe78, gatekeeper 255034c8, words d7901631, objections d5b2fa31, calibrate 14a1d4ee, teach a6688d34 (--archive), pitch 89a15199, voice 451bd57c. Robots back on Haiku (Opus trial: +1 s a reply, 4x cost). 2700 tests green, plus 1 xfail (OBJECTIONS/FLOW note order).
HELD: mood e7b11b2a, qa 81d03c2f, smalltalk 73f7af4c (conflicts). Tell them to merge main (0208).
After the voice is on 0208: (1) calibrate `--score-test-calls 10` gives the "Ray's calls" median for the board; (2) teach `--report --archive --since-id 1`, 2 pages; (3) interrupt: --persona silent and hello_first; pitch: --persona game; gatekeeper: --persona hold.
Board: Teacher put the top 15 on it as teach-next-1..15 (todo). Hand them to finished lanes.
At 00:00 UTC (04:00 Tbilisi), ACKS: set voice.ack_okay_clip true in a bundle, so the "[warmly] Okay." clip gets made (about 14 characters).
Lessons tonight: 105 on the board by 01:58 Tbilisi, about 1 a minute. Ray asked for 200 at 1 a minute.
Opus verdict for Ray: not fit as the only live model (+1 s a reply). Options: Haiku live + Opus where nobody waits, or the Haiku-starts/Opus-continues build (1-2 days).

READY for the bundle after 0208: pitch bfc9556a7 (Teacher #2: "what's this about?" gets the reason, not her name and 'two minutes?'; switch voice.reason_answer robot; the seasonal fix makes test_seasonal pass), smalltalk 963afb0c (merged 0208; robots ask how-are-you and go off topic, plus scorer checks; Teacher #14). After it's live, send SMALLTALK the first robot call id. mood 0dd43016 (merged 0208 + lesson 8, busy caller ~4 words), flow a0746ddf (Teacher #1, no close on a hesitation), acks 7a576803 (Teacher #10, stock openers; 'Okay' 9% -> 32%). Add tests/test_seasonal.py to the release test list: it fails on 0208 (PITCH lesson 9 drops the seasonal line on pitch turns), and PITCH is fixing it.
22:10 UTC: server alive, last_tick 22:08, 0143 deployed and voice on 0143; 0208 not picked up yet.

02:23 Tbilisi: RAY CHOSE the Opus option 1: Haiku stays live; Opus 5.5 does PREP (per-firm brief before she's connected) and COACH (review after each call -> carry notes + board lessons). Agent 16 BRAIN a94e6193f6b2e7dd3 (wip/sarahbrain, board id brain) builds it: brain.py, voice.brain {prep: robot, coach: robot, model, daily_usd 10, carry_notes 5}, filter, `leadbot voice.brain --report`. After release: A/B on robots.
Calibrate done (aa101b7a merged main): Ray's calls median 51 on cal-6 (robots 61, people 90). Top fault: the email line said again word for word (#20-#22 at 8-12). Sent to OBJECTIONS as priority. Calibrate's next: calibrate-7 auto-score Ray's test calls, calibrate-8 'said twice word for word' count.
Still unanswered by Ray: ElevenLabs/Scribe robot spend.

0208 deployed 22:20 UTC, voice up on 0208 at 22:23 UTC (12 min from push: fast when no release waits).
Robot summary #360+ (0143/0208 mix, 28 scored): natural 62 (cal-6), sales 0/9, clean 5/28 = 18%, best opening likeability 5.0, hearing 87 -> overall ~41. Top fails: slow replies 19, phantom turns 10, honesty 5 (#368 #369 #370 #376 #379), re-intro unasked 4, repeated 3, no close before end 3, closed while asking 2, what ConstFix does unanswered 2, why ConstFix no reason 2. Lost because: vague pitch, nothing concrete, no SSIP evidence.
02:46 Tbilisi: RELEASE 0246 = flow a0746ddf, hearing e86ae804, interrupt fa0b9ac3 (open_early OFF, wait out 'um', fresh opening), acks 7a576803, gatekeeper f02081b3, objections 90fd6949 (email line once, reason first), calibrate 20e57c13 (Ray's calls self-score, said-twice count), teach 7ce64292, pitch bfc9556a7 (reason answer, seasonal fix), voice b25a5cc4 (light pauses; tag-question bug fix ALL calls), smalltalk 963afb0c, mood 0dd43016, qa bcbdbb6c (clause_drop robot), timing 0db65241 (carry hold 0.9 s), words b4f0e007 (NO-REPEAT GUARD voice.no_repeat robot). Lead fixes: mood annoyed note never re-describes; acks stock swap never touches AI lines. 1865 + 1518 green (2 env fails). Main pushed 38ea043d.
Ray's call ~02:30 (id > 23): diag 0lead-ray24 queued.

02:53 Tbilisi: RAY: "we wasted so much usage" - wants instant knowledge without all the agents. STOPPED 12 agents (flow, pitch, timing, qa, gatekeeper, calibrate, interrupt, words, acks, voice, smalltalk, mood). DO NOT resume them unless Ray asks. Their pushed work is in 0246; unpushed in-progress work stays on their worktrees (calibrate 44d3d014 robot_fair tool pushed, not released).
Only 4 run now: HEARING a4fc0a2d81b4c41e6 (URGENT call #24 heard nothing: stt_provider None, voice agent at 2318 MB, recycled 22:32:36), TEACH aa403a8bf0378a002 (human playbook in her prompt, voice.human_playbook robot), OBJECTIONS ac21f5c0ca5fbbccf (answer bank in her prompt, voice.answer_bank robot), BRAIN a94e6193f6b2e7dd3 (Opus prep + coach on the server: replaces agent lessons with an automatic coach after every call).
Plan: one KNOWLEDGE PACK release (playbook + answer bank + hearing fix + brain) when they push; then measure with robots and Ray's calls; the Opus coach does the per-call lessons from then on. Loop check every 30-40 min, light.

0246 voice up 22:55:21 UTC. 02:59 Tbilisi: RELEASE 0259 = KNOWLEDGE PACK: teach 7e0e0ca7 (HUMAN_PLAYBOOK, voice.human_playbook robot; lead edits: 'Sounds grim' not 'Isn't it', no 'Mostly' claim) + objections 273443f2 (answer_bank.py 54 Q->A, voice.answer_bank robot). 1870+1608 green. Main 55b21f12. TEACH and OBJECTIONS finished (idle; don't resume). Only HEARING (#24) and BRAIN still run.
Objections' open list for Ray (no approved fact): SSIP wording, Constructionline/TrustMark/CSCS, DBS level, SLAs, payment terms, minimum job, asbestos training, fire-door sign-off, other portals, frameworks/DPS, social value. Ray should read the 54 answers.
Teach archive (by release): natural ~40 -> 61 (0122) -> 62 (0143) -> 65 (0208); slow replies 47-88% since 0122; honesty fails 28% at 0122 -> 5% at 0208.

03:06 Tbilisi: RELEASE 0306 (lead, no agents) = answer_bank.SALES_METHOD (Sales plugin handle-objection + Gong 300M objection study + Gong 90k cold-call study; no fake familiarity, no times/prices, no promise-not-to-call), voice.sales_method robot, tests/test_lead_sales_method.py. 1869+1613 green. Main ad5d8a2a. HOLD further releases until voice.started_for == 0306.
Asked Ray (again): robot calls hear with Scribe instead of whisper tiny (list ~$0.22/hr, pennies a day) - 19-20 of 21 robot listening fails were whisper-only.

READY (lead, pushed wip/lead-sales2 415e97fe, on top of 0306): 'copy the winners' tactics in SALES_METHOD (problem scene -> one-line help -> interest check -> then email; back-and-forth; time on next steps; accreditation/paperwork/portal first; small first step 'try us on that one job'). Release when voice.started_for == 0306 (run full voice tests first). New wording -> Ray's open decisions (robot only).

03:34 Tbilisi: RELEASE 0334 = hearing cfce375f (connect watchdog -> whisper if Scribe not open in 1 s; deaf detector voice_stt_deaf after 3 segments with no words) + brain 2942c51b (Opus prep+coach, daily_usd 5 not 10: API spend already ~$21.8/day) + lead: SALES_METHOD winners' tactics, their email first / ours spelled, REPAIR_SKILLS (voice.repair_skills robot), short_list never cuts spelled letters (all calls), ENGAGED_WRAP at the turn cap (voice.engaged_wrap robot). 1935+1643 green. Main ecadc1cb. Voice was still on 0246 at 23:24 UTC (0306 deployed, build waiting for a quiet gap). HOLD releases until voice.started_for == 0334.
Ray #25 (23:10 UTC, voice 0246): heard him this time. Faults: opening twice ('Hi, sorry,' re-open = Ray's line), 'Sorry, didn't catch that' to a clear 'On the internet', quiz questions, missed his reply once ('Did you not hear me?'; caller line silenced under Sarah 137.6 s - echo guard), assumed approval, and THE CLOSE at the 14-turn cap right after 'Talk more about it'/'Everything.' -> fixed by ENGAGED_WRAP. Good: off-topic football handled then bridged back; honest 'nothing's agreed'.
All agents finished/stopped. BRAIN measures: after 0334 voice is up, `leadbot voice.brain --report --since-id N` + loopback summary.

03:47 Tbilisi: RELEASED ad-libs as release 20261218-0342 (6155d3be). Nothing else pending in code.
Emma (Nuance Labs, launched 9 Nov 2026): own full-duplex model Nuplex 1.0 (listens and talks at once, reacts mid-sentence), persona from a licensed actress's mannerisms; beta API, no phone/SIP or pricing published. Copyable idea for later: short backchannels ('mm-hm') during long caller turns - needs careful timing code.

Rules learned tonight:
- status/deploy.json on the diag-results BRANCH is only rewritten when the updater publishes, so it can be stale. Use a diag `status` request for the live state. The voice had been on 0043 since 20:52 UTC; I misread the branch copy until 21:16.
- voice_error {"mail": "ForbiddenContent"} repeats every tick for old call ids 7-16: the mailer is rejected. Not voice. Tell Ray later.
- Voice image rebuild happens only when NO release is waiting. Releasing every ~5 min froze the voice agent on 0002 from 20:09 UTC. Release only after voice.started_for == the deployed release.
- Releases 0010/0014/0017/0024/0030 were deployed to the bot. The voice runs 0002 until it rebuilds.
- Opus (0010) -> robot calls #309-#315 got empty model replies (FALLBACK x15). Rolled back to Haiku in 0030. Timing is tracing the cause. Re-enable Opus only behind a robot-only test.
- A push of main can be rejected because diag requests also push to main. Push the release tag, then merge origin/main and push main again.
- ElevenLabs robot characters were 7444/8000 at 20:25 UTC. Robot calls likely pause until UK midnight (04:00 Tbilisi) unless Ray raises it.

Baseline (calls #266-#314, voice 0002, 20:25 UTC): natural 42, sales 0/5 = 0, openings hiya_chat 4.0/10 = 40, clean 17/42 = 40, hearing 87 -> overall 35.

00:43 Tbilisi: RELEASE 0043 = 9 agents' lessons (acks e9f6e5c9, calibrate b84e4e78, flow 222315d3, hearing ce5c6908, interrupt e8de99e5, pitch 029aec80, qa 42c69eed, teach 446b57e7, voice f8a9a82c). 1665 tests green. Board lessons marked released 0043.
Held because of session.py conflicts: gatekeeper, mood, objections, smalltalk, words. They were told to merge main and push. Also held: acks-3 dcdc72a0, calibrate lesson 5 9b2b8a49 (judge told caller lines are speech-to-text; judge version cal-5, so the naturalness scale shifts again).
NEXT BUNDLE (after voice is on 0043): hearing 9ffb1445 (6 lessons, done; stt_word_conf ON for all calls: watch stt_commit_ms_median, +30 ms = set false; sorry_on_unsure robot; KEY: 19-20 of 21 robot 'listening' fails are whisper-only, i.e. the cheap robot hearing, not Scribe), voice 8aa31416 (lesson 5 + fixes; done. Ray note: on v4 only stability is read, so speed/style settings do nothing; each sentence is its own TTSSpeakFrame, so tone resets per sentence -> TIMING/INTERRUPT idea), acks 0788924d (6 lessons; done), gatekeeper 2801bb34, smalltalk 41e417d2, words bf3c460d, mood 2e3a01fc, objections 5cd7bc3d, calibrate 6286d744 (new ruler cal-6: mark a NEW BASELINE on the board at that release; 2nd --calibrate 20 approved), timing 759f23f7 = clip fixes + the Opus fix DONE (llm.ALWAYS_THINKS, effort low, max_tokens 1024, backup Haiku guard, voice.loopback.sarah_model unset -> set claude-opus-5-5 in the bundle; watch llm_ttft and llm_cut_max_tokens). Also fix callbench._hook: `def _say(self, who, text, note=None, **kw)` (session._say now takes heard=), flow 5def5fa6 (Ray #20 close-loop fix a27c63f4 done: cause = MAX_TURNS 14 cap closed mid-question, then the cut close was re-said), pitch eec308a0 (Ray #20 pitch fix c1dec853 done).
Ray #20 (20:42 UTC, old 0002 code): board lessons ray20-1..6 todo -> flow, pitch, qa, hearing, words.
ACKS notes: the prompt's SPOKEN_STYLE uses "Got it. Um" as its example (the habit's source); a shared-wording decision for lead/WORDS.
DO NOT release again until voice.started_for == release-20261218-0043. Then release the held ones as one bundle.
Ray decisions collected: pitch_coach true?; 4 drawn benefits (Awaab's Law, schools out of hours, landlord pass-on, volunteer directors); gatekeeper screening line; brand_respell 'Const Fix'; 15 s post-bye opt-out wait (flow); shorter close after bye (teach #8).

(Older) waiting to release after the voice catches up:
- pitch 8a82dfcf (lessons 1-2, robot-only switch)
- calibrate 8a483757
- hearing lesson 1 (check its branch)
- flow lesson 4+ (when pushed)

04:20 Tbilisi (new session): Ray #26 (23:45 UTC, voice 0334): cut by a sound no words came of -> silent 5-6 s. Fix STALL resume (agent.stall_resume_due, ticker; switch resume_after_false_stop) + ack_okay_clip true. Coach daily_usd 5 -> 50 (release 0411, Ray). Ray: NO Claude sessions for ~10 h; all coaching on the VPS (Opus coach). At ~14:00 Tbilisi: robot summary since first call on this release, brain --report, A/B, stall_resumes in metrics.
