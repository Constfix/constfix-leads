# SARAH-INTERRUPT: when both talk at once (17-18 Dec 2026)

Branch `wip/sarahinterrupt`. Lane: barge-in, what she does after being cut off, not talking over people. Goal: she
stops within a moment when the caller really talks, doesn't stop for a cough / "mm" / noise, picks up sensibly after
a stop, and never talks on over someone. Nothing here changes her voice, the providers, the spend, Ray's fixed lines
or any wording: every new behaviour is behind a limits switch that is `robot` (robot calls only) until the lead / Ray
decide.

## What changed (one lesson each)

| commit | lesson | switch (limits voice.*) |
|---|---|---|
| d2c1bf69 | **1. She gives way when she has started over a caller who keeps talking.** When her reply or close starts while the caller is already talking, the EchoGuard gives them the floor (made for her short "Mm."), so no barge-in could stop her, and TIMING4's carry-on is off once the close is decided. Robot #264: "...I've got to go. [pause] Send your details..." got the whole 8 s close over it. Now her reply / close, audible `OVER_YIELD_S` (0.3 s) over a caller whose voice began before it and is still on, stops; their words are answered as one turn with the first part (TIMING4's rejoin; a cut close is said again whole). Metric `over_yields`. | `yield_over_caller: robot` |
| e8de99e5 | **2. A background voice in the first second of her answer no longer stops her.** SARAH-TIMING's fix (patch bgstop-69c9f7f8, handed to this lane), ported to main (its agent.py hunk needed their unreleased code) and changed in one way: the voice's *loud end* (90th percentile over the carry-on window, as the segment screen measures a background voice) must reach the caller's own level less `background_db` (12 dB), not every frame. With the patch's per-frame floor a real caller carrying on quietly (one loud frame in three) no longer stopped her - checked: per-frame rule False, this rule True - which would be talking over them. Metric `echo_background_held`. | `barge_ignores_background: robot` |
| 078d5abe | **3. "Hello? Hello?" over her opening stops her.** Robot #250 / #285 (bug-hunt "Hello? Hello?" 0.5 s into her opening): she said the whole 7 s opening over it (#285: 0 barge-ins). The first "Hello?" (0.38 s of voice) was too short for a barge-in, and a loud run that dies away with no barge-in is learned as her echo: her echo level jumped ~20 dB to the caller's own, so the second "Hello?" (and anything else for seconds) could not stop her. Now a run whose middle is clear speech (`BARGE_SURE_DB` over the threshold, which her echo almost never is) is not learned as her echo once her echo is measured; during her first ~0.5 s everything is learned as before, so a loud echo line never cuts her off. Metric `echo_words_not_echo`. | `echo_ignores_caller_words: robot` |
| a1fc0ab8 | **4. After a stop that was no turn, she picks up her line.** A barge-in is decided ~0.4 s in, before any words are known, and a real-length "okay" (see below) or a loud noise / background voice is long enough. Before: words dropped (noise, background, echo) -> silence until "Hello? You still there?" 6 s later; a lone "Okay." -> the model wrote a new reply to it. Now she says the rest of her cut line from the start of the sentence it was cut in (`session.resume_cut`: her own, already-checked words, whole sentences, so a fixed line stays word for word; a cut close is said again and counts as the close). Not the opening (TIMING5), not twice for one line, not for a "yeah" cut in her last sentence (it may answer it). The robot scorer no longer calls a picked-up line a repeat (`loopback_score.repeated`). Metric `resumes`. | `resume_after_false_stop: robot` |

| cd2df684 | **5. A voice in the callee's office no longer cuts her off - her opening included** (lead's Teacher's #3: openings cut and said again). Robot #297: "Bye Sue, see you tomorrow" from someone in the callee's office, 0.1 s into her opening, stopped it (1 barge-in); she then answered "I can't really talk now" with her short re-open. Lesson 2's check (the voice's loud end under the caller's own level less 12 dB) now applies to every barge-in rule, not only the carry-on one, and while her opening plays the caller's level is taken from their one greeting ("Hello, Oakfield."). Bench (office voice 14 dB under the caller, 2 s into her line, quiet-echo line): stopped her after 0.78 s -> no stop; the caller at -26 dBFS still stops her (0.74-0.98 s, unchanged). | `barge_ignores_background: robot` (same switch) |

| 544bae77 | **6. On a silent line she opens before the callee's own "Hello?"** (lead, after Ray's #23 at 01:22: opening cut, "Hi, sorry, it's Sarah from ConstFix.", "Hi Sarah"). Ray picks up silent and says "Hello?" ~1.8-2.0 s in; she opened into the silence at 1.7 s + the voice (#20: first word 1803 ms after the line opened; robot #295 'silent': first audio 2.07 s after pick-up), so the two collided. With the switch, the silence wait is `OPEN_EARLY_S` 1.1 s (bounded 0.8-1.7 s): heard ~1.35 s after the line opens, ~0.5 s before his "Hello?". A voice starting on the line still holds her (ONSET_HOLD_S, up to OPEN_ONSET_MAX_S); a callee who speaks first is answered as before (SARAH-TIMING's greet_pause_s untouched); an opening they talk over before hearing it is still withdrawn. Metric `open_early` in the opening numbers. **The number is not yet agreed with SARAH-TIMING** (SendMessage: "No agent named 'sarahtiming' is reachable"; its notes say nothing on the open wait) - the lead to confirm. | `open_early: robot`, `open_early_s: 1.1` |

| 30eda9c4 | **7. On a line with no echo of her, she stops 0.2 s into the caller's words** (lead: Ray talked over her 7 / 9 / 5 / 9 times in #20-#23 - where and why; analysis below). His line carries almost none of her echo ("line under Sarah p90" -70 / -69 dBFS), yet she needed 0.4 s of loud audio (or 0.4 s within 0.8 s) to stop: his short-word interruptions ran on under her. Once her echo on a line is measured at or under -60 dBFS, 0.2 s of clear speech (BARGE_SURE_DB over the threshold; speech by the speech model where it scores the line) stops her. Bench, her echo -54 dB (line ~-70 like Ray's): "Sorry, can I just stop you there?" 0.68 -> 0.18 s; "Sorry, sorry - ..." 0.74 -> 0.18 s; "Hello? Hello?" 0.38 -> 0.22 s; Ray-rhythm "No, no, no, no." 0.56 -> 0.20 s, "Stop, stop, stop." 0.60 -> 0.20 s. No change where her echo is measurable (-40 / -30 / -15 dB lines). No false stop with no caller or a cough-like burst. Cost: a 0.26 s "mm" now stops her (real "okay"s, 0.68 s median, already did at 0.4 s; lesson 4 picks her line up after it). Metric: rule "quick" in echo_barges. | `quick_yield_clear_line: robot` |

| 573e585f | **8. She waits out "um" and half-finished sentences** (Teacher's #13). Ray #22: T20 "Well, I was..." got "Did you want to ask about something in particular?"; T24 "Okay Well, as-" got "Did you want to say something about it?" and he had to say it again ("I said, 'What else do you do?'"); T30 "Um..." fired the close. #20: "I said, um-", "Okay. What has...". Each turn ended on the 1.5 s turn cap during a thinking pause. Now words that leave the thought open (TIMING4's `leaves_open`) wait up to `OPEN_CAP_S` 2.5 s from their last sound; finished words keep 1.5 s, and the short-answer / goodbye fast paths are unchanged. Real calls: pauses between turns p75 1.3-1.9 s, p90 1.7-2.3 s (11,285 home-service + 4,004 outbound): 2.5 s is longer than ~90% of ordinary gaps. Cost: a caller who really stops on "so..." waits 1 s more. Metric `open_waits`. | `wait_out_open_words: robot` |

| fe06e637 | **9. Let them say hello first: lesson 6's early opening is OFF** (Teacher's #4). Lesson 6 opened on 1.1 s of silence to get ahead of Ray's late "Hello?" (~1.8-2.0 s). The real outbound calls say that is wrong for real callees: in 4,004 calls (`insurance_outbound.zip`, script `aix_hello.py`, numbers only) the person called says a short hello first in 83%, starting median 1.04 s after pick-up (p25 0.72, p75 1.36, p90 2.48 s), and the caller starts 0.96 s after it (p75 1.36). A hello that begins after her decision and before her voice reaches them (+0.2 s to react) collides: **9.3% of hellos at a 1.1 s wait vs 3.1% at the 1.7 s wait**, and 1.1 s would pre-empt 15.5% of hellos (10.0% at 1.7 s). So `voice.open_early` is now `false` everywhere (robots and Ray's phone included); the code stays for a later A/B. After their hello she already starts ~1 s later (robot after-hello median ~1.0 s vs real 0.96 s); the opening's own wording ("a short hello back") is Ray's choice. | `open_early: false` |

| b61d4f77 | **10. An opening nobody heard is said as it was - not "Hi, sorry, ..."** (Teacher's #4: "she was talked over and re-opened 20 times"). I read 8 of those robot calls in full (#275, #280, #282, #287, #294, #298, #299, #306): none was talked over on the line. The robot said "Hello, Oakfield." / "Hello, block management." with a pause after "Hello,"; her opening was queued in that pause and withdrawn before any of it reached them (SARAH-TIMING aa904b91), so the first thing they heard was "Hi, sorry, it's Sarah from ConstFix." - sorry for nothing, and no question; in 6 of 8 the busy robot then said it was busy. Now an opening nobody heard any of is simply said; one they heard part of ("Hi, it's" - Ray #20 / #23) still gets the short re-open; a firm not briefed hears its whole assistant opening either way. No new wording. Timing note for SARAH-TIMING / the lead: the pause after "Hello," was over `greet_pause_s` (0.5 s); real callers start 0.96 s after the hello (p75 1.36) - a greet pause nearer 0.75 s would queue her opening in fewer of these pauses (their setting: not changed). | `fresh_opening_if_unheard: robot` |

| (lesson 11 commit) | **11. A question split by a pause is one turn again, and a wordless sound no longer throws her answer away.** (a) Robot #369 / #374 ("closed while they were still asking"): "Right, okay. Sorry, what was that about the checks?" and "Sorry, what? Email where, though?" were split by the VAD after "Sorry,"; her answer to the fragment "Sorry." - a wrap-up and the close - went out before the rest came back as words (whisper took 2.6 s on a busy CPU, #369 stt median 2637 ms; TIMING4's held answer waits only 2 s for a carried-on part's words), so the real question got the close again. Now her held answer waits up to `CARRY_WORDS_S` 3.5 s for those words (bounded; Scribe's ~0.5 s words change nothing). (b) SARAH-TIMING's bench: a sound with no words right after her answer was synthesized fired TIMING4's "pending" flush at the VAD's start - the ready answer was dropped and made again (+~1.9 s). Now that flush waits until their voice has gone on `CARRY_FLUSH_S` 0.35 s (VAD on and the line loud), or until their words carry the sentence on (rejoin). #361 / #365 ("Sarah talked over the caller", both on release 0122): #361 was her reply going on 3 s over "Okay, that's fine, thanks. Bye." and #365 background-voice and phantom-turn trouble - before lessons 3 / 5 / 7 were live; to re-check on 0246. Metrics `carry_flushes`. | `carry_waits_for_words: robot`, `carry_flush_on_voice: robot` |

Merges of origin/main: 1009811c, e1aadbab, bad3c9d3, 6c7c9e11, f64ff9e8, 9692f042, 3c916d24.

**Proof on release 0208** (diag 0sarahinterrupt-8, 22:34-22:37 UTC; lessons 6-7 live for robots + Ray's phone):
- `silent` persona, #392 / #393: first Sarah audio **1.54 / 1.44 s** after pick-up (first word 1379 / 1294 ms), was
  2.07 s (#295) - lesson 6 works as built. Lesson 9 then turns it off by default (the outbound data above).
- `hello_first`, #395 / #396: she opened **1.24 / 0.96 s** after their "Hello?" (real callers: 0.96 s), never over it,
  no talk-over in either call. Both calls' other faults are other lanes' ("Yeah, go on." never transcribed on
  whisper -> "Sorry, didn't quite catch that."; one 2.6 s slow reply).

**Lesson 7, live check** (diag 0sarahinterrupt-6, Ray's #20-#23): his barge-ins fired on the "run" rule after
0.39-0.50 s (one "window" 0.76 s; TIMING4 carry-ons 0.24-0.32 s), his voice -12 to -27 dBFS against a threshold of
-42 - every one clears the quick rule's bar (threshold + 6 dB), so on his line each would have stopped her at 0.2 s.
Where he cut in (heard_upto): #23 T11 just after her check "...so you're the one who decides." (the handover point);
#21 T14 and #21 T30 before a word of the line had reached him.

## Ray's test calls #20-#23: where and why he talked over her (lesson 7's analysis)

From the transcripts (diag lead-raycall20b, 0lead-raycall21/22/23; 'interrupted' notes) - 29 lines cut:
- **10 her close**, said again word for word after the turn cap (MAX_TURNS 14) closed mid-conversation and he talked
  over it ("Why you telling me your email?", "You should be pitching to me"): 13 closes said, 10 cut. SARAH-FLOW has
  fixed this on main (`_talks_on` / `_close_talk`: a question over the close is answered, the close is never said
  back to them) - I had the same fix half-written and dropped it.
- **2 her opening** colliding with his "Hello?" (#20, #23): lesson 6.
- **17 other lines**, and length alone doesn't explain them: cut lines median 19 words, uncut 19 words; by sentences
  1: 3/13 cut, 2: 6/23, 3: 6/17, 4+: 2/7 (a mild rise). His words right after say why - mostly lines he didn't want:
  proof / pitch he hadn't asked for ("I never said you are insured", "You already said this", "Did I ask you for
  that?"), reactions he dislikes ("Why did you say 'Got it'?", "Why did you thank me?"), two mishearings. That's
  PITCH / WORDS / ACKS, for the board. In this lane: one handover point missed (#23 turn 11: "...so you're the one
  who decides." - he answered that check while she went on to "What's the best email...?") and, in every one of
  them, how long she talked on over him - lesson 7. WORDS / MOOD: she talked 115-125 s to his 50-53 s per call; a
  check sentence ("so you're the one who decides") is a handover point - a turn shouldn't go on past it.
From release 0143 'robot' switches also cover Ray's own test phone (session._switch: robot calls + his test phone,
never a firm). Lessons 1-2 went out in release 0043 (robot switches).

## Numbers

**Robot calls before** (diag sarahinterrupt-1, 20:43 UTC): calls #190 on, 120 scored: Sarah talked over the caller in
**21** calls; #266 on, 50 scored: **6** (#276, #284, #307, #318, #320, ...). Of the 17 talk-over calls I could read in
full (#186-#316): **8 were her close** started after "...got to go." / a misheard "bye" while the caller went on, and
she never stopped (#195, #214, #217, #223, #248, #264, #276, #284); **3 a reply begun mid-sentence** that ran to the
end (#260 3.5 s, #186 2.4 s, #241 1.4 s); 6 were a 1-word reaction or ack clip over the caller resuming (#194, #213,
#239, #258, #263, #307 - SARAH-TIMING's ack-onset work, not changed here). How fast she yields when talked over (robot's
view, 21 cases): median **0.95 s**, but 2.5 s for "Sorry, sorry - can I stop you there?" (#207, #208, #278) and
**4.9 / 6.6 s** for "Hello? Hello?" over the opening (#250, #285).

**Offline EchoGuard bench** (my script, CALL-TEST's clips; caller -22 dBFS; time from the caller's first sound to the
stop), before -> after:
- "Hello? Hello?" 0.5 s into her opening, quiet-echo line (-30 dB; like the robot loopback): **never -> 0.76 s**.
- "Sorry, can I just stop you there?" / "Sorry, sorry - ...": 0.64-0.82 s, unchanged (so the live 2.5 s yields for
  "Sorry, sorry" are not the window rule; likely CPU - voice-agent throttled ~50 s a call - or the robot's own timing).
- No caller (her echo only) at echo -10 / -15 / -30 dB: no false stop before or after. (A variant that also skipped
  learning during her first 0.5 s cut her off on her own echo at -10 / -15 dB - not used.)
- A real-length "okay" / "yeah" (0.5-0.86 s): stops her 0.38-0.48 s in, before and after (lesson 4 handles what
  comes next; the bench's own "Yeah." clip is 0.26 s, which is why CALL-TEST's backchannel scenario passes).

**Real calls** (`home_service_inbound.zip`, a 3,000-call sample of the 11,407; mono, word timestamps, no speakers;
script outside the data folder, run with `python3 -I`; patterns and numbers only): 231,854 sentences.
- Lone backchannels ("okay" 56%, "yes", "yeah", "right", "sure", ...; 21,597): **median 0.68 s, p75 0.78, p90 0.86,
  p95 0.90 s**; 94% are longer than 0.35 s, 68% longer than 0.55 s. Her barge-in needs ~0.4 s, so most real "okay"s
  stop her - hence lesson 4.
- Cut-off sentences (ending on "the / and / to / ..."): 5.6% of sentences, 4.3 a call. The next words come within
  0.1 s 35% of the time (median 0.16 s) - overlap; the cut sentence's first two words are said again within the next
  two sentences only **2.2%** of the time - people drop out and move on rather than restart.
- Pauses inside a sentence after "and / the / to / ...": p95 0.10 s, only 1.2% over 0.5 s and 0.5% over 1.2 s.
- (The commit messages of lessons 1 and 4 say "Real calls (11,407)": the numbers are from this 3,000-call sample.)

**Live, 18 Dec, after release 0043** (diag 0sarahinterrupt-3, 20:52): 1 robot call scored since #326, no talk-over.
voice-agent log 20:47: a loud 0.14 s sound barged in and was then dropped as line noise (lesson 4's case); 20:18
(before 0043): a background voice made her yield in her answer's first second, its words then dropped as "someone in
the background (barge-in True)" (lesson 2's case). First calls after 0043 (diag 0sarahinterrupt-4 / -5, calls #324-#329, 6 scored): talk-over in 2 - #325: 1-word
clips / reactions ("Got it.", 0.84 s) over a long caller line (ack clips: SARAH-TIMING's lane, not lesson 1's case);
#329: her reply and the caller's "Thanks, bye." started within 0.1 s of each other and she talked 7 s on (0
barge-ins on the call). They started together, so lesson 1 (she began over a caller already talking) did not apply
and the ordinary barge-in never fired - the kind of locked-out threshold lesson 3 (not in 0043) fixes; to confirm on
the next robot calls. The voice-agent log shows no "gives way" (lesson 1) yet in 90 min - too few calls. Re-run
`leadbot voice.loopback --report --summary --since-id 324` and grep the voice-agent log for
`gives way|picks up` (lesson 1 logs "she gives way", lesson 4 "she picks up her line"; metrics `over_yields`,
`resumes`, `echo_words_not_echo`, `echo_background_held`).

## Tests

New (each fails on the old code, checked in a detached worktree of the base): `tests/test_sarahinterrupt_over.py`
(8), `tests/test_sarahinterrupt_background.py` (5), `tests/test_sarahinterrupt_hello.py` (5; 3 fail on the old code,
2 pin the old failure and the loud-echo case), `tests/test_sarahinterrupt_resume.py` (8; 7 fail on the old code).
Run green with them: `tests/test_b4_voice_briefed.py`, `tests/test_loopback.py`, `tests/test_config_yaml_keys.py`,
`tests/test_sarahflow_score.py` (the repeat scorer I touched). Lesson 5 added 3 tests to
`tests/test_sarahinterrupt_background.py` (2 fail on the lesson-4 head). Only these files were run (shared box).

## Open decisions (for the lead / Ray: no wording, no spend; all four only change *when* she talks)

1. `yield_over_caller` (robot): she stops 0.3 s into a reply / close begun over a caller who keeps talking. For real
   calls: true. Risk: a caller's trailing word could cut her first word (needs their voice still on after 0.3 s).
2. `barge_ignores_background` (robot): a voice whose loud end is 12 dB under the caller's own level doesn't stop her
   (lessons 2 and 5; during her opening their greeting sets the level). For real calls: true. Risk: a caller who
   turns from the phone and goes on 12+ dB quieter can't stop her (opt-outs / "are you a robot?" are still heard
   once she finishes: the segment screen keeps them).
3. `echo_ignores_caller_words` (robot): their short words are never learned as her echo. For real calls: true.
9. `carry_waits_for_words` and `carry_flush_on_voice` (robot): real calls are on Scribe (fast words), so (a) matters
   mostly on whisper fallback; (b) on every call. Turn on once robot reply gaps hold (TIMING's numbers).
8. `fresh_opening_if_unheard` (robot): for real calls once robot numbers hold (no new wording).
7. `wait_out_open_words` (robot): for real calls once robot / Ray numbers hold (watch reply gaps: TIMING's).
6. `quick_yield_clear_line` (robot): she stops after 0.2 s of clear speech on lines with no echo of her. For real
   calls: true once robot / Ray numbers hold. Risk: the shortest "mm"s stop her too (lesson 4 resumes after them).
5. `open_early`: now **false** (lesson 9) - do not turn it on for real calls; the outbound data says it triples
   opening collisions. Its proof run is moot; the earlier plan was to run
   `leadbot voice.loopback --report --persona silent --max-calls 2` (and `hello_first`, which must not get worse:
   its "opened after the hello" / "spoke over the hello" checks) and compare "first Sarah audio ... after pick-up"
   with #295's 2.07 s (target ~1.45 s). Then Ray's next test call: no collision at the start.
4. `resume_after_false_stop` (robot): she picks up her cut line after noise / a lone "okay". For real calls: true.
   Risk: a "yeah" meant as an answer mid-pitch gets the rest of the pitch (the cut must be before her last sentence).
   Measure on robot calls first: robots never say "mm" / "okay" while she talks (robot*.py has no backchannels), so
   the "okay" half of lesson 4 shows only on real calls or a bench scenario with a real-length "okay".

## Teacher's #3 and Ray's call #20 (20:42 UTC; diag lead-raycall20 / 20b)

- Ray stayed silent after picking up; she opened at 1.8 s ("audio start -> first word 1803 ms") into the silence
  and his "Hello?" came at the same moment: her opening was cut at "Hi, it's", and she re-opened short. Her barge-in
  can't fire in her first ~0.5 s (her echo is still being measured), so a "Hello?" at her very start is heard over.
  The collision itself is the opening's timing (OPEN_WAIT_S 1.7 / OPEN_WAIT_MAX_S 1.75 s: SARAH-TIMING's settings,
  not changed here). Proposal for the lead / TIMING: real answerers speak first in 79% of calls (lead's data) - one
  who hasn't by ~1.0 s is usually waiting for the caller; opening at ~1.0-1.2 s of silence instead of 1.75 s would
  meet Ray's ~1.8 s "Hello?" less often. Needs measuring on robot calls with a silent persona first.
- "The caller talked over Sarah 7 times": 4 of the 7 are the close. MAX_TURNS (14) closed the call while Ray was
  asking "What has... [else?]"; he talked over the close, and an interrupted close whose opt-out wasn't heard is said
  again whole on the next turn whatever was said - so "Why you telling me your email?" got the same close twice more.
  That restarts her line instead of answering him, but the close and its opt-out offer are a hard line and FLOW's
  lane: not changed. For the lead / FLOW / Ray: let the turns cap wait for a natural end (not mid-question), and after
  a cut close answer a question in one short line before the close again.
- The other 3 (16, 18, 22) were long, unasked-for turns he cut into (Zurich, the pitch again) - PITCH / WORDS.
- #297 (lead: "re-opened over 'I can't really talk now'"): the re-open came 0.7 s after he finished - not over him,
  but as the reply to it (her opening had been cut by a background voice before a word was heard, and then who she is
  comes first, SARAH-TIMING aa904b91). Lesson 5 stops that background voice cutting the opening.

## Not fixed / for other lanes

- **TIMING4 "carried on before her answer was out" fires many times a call** (~40 in 20 min of robot calls, 17 Dec
  20:10-20:36), each holding her answer up to `CARRY_RELEASE_S` (2 s) after they stop - robot TTS pauses between
  sentences split turns. Likely a big part of "slow replies" (the #1 fail, 36 of 120). TIMING's lane (latency); the
  end-of-turn side is mine - not changed, shared setting.
- A "Hello?" that starts in her first ~0.3 s (while her echo is still being measured) still doesn't stop her; and on
  a loud-echo line (-10 dB) "Hello? Hello?" never stops her, before or after (bench). Needs the EchoModel trusted
  sooner; not attempted.
- Ack clips / 1-word reactions over a caller who resumes (6 of the 17 talk-over calls): SARAH-TIMING's ack-onset work.
- #297: a background "Bye Sue, see you tomorrow" stopped her opening (caller level not known yet: 1 turn), then her
  short re-open answered "I can't really talk now". Lesson 2 needs 2 turns of the caller's level; the opening has 1.
- CALL-TEST's backchannel scenario uses a 0.26 s "Yeah." (real ones: 0.68 s median) - it should get a real-length
  "okay" to catch what lesson 4 handles.
- SendMessage to the lead was refused in this session; the per-lesson lines went to the board (agents/interrupt,
  lessons/interrupt-1..4) and this file.
