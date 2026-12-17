# SARAH-TIMING: when Sarah speaks and what she listens to (17-18 Dec 2026)

Branch `wip/sarahtiming`. Goal: her timing and listening feel like a person's. She speaks soon after the callee's
"Hello?", replies without long gaps, never talks over the caller, and doesn't take noise for words. Nothing here
changes her voice (Grace is locked), the providers, the spend or any wording Ray approved.

## What changed (one commit each)

| commit | what | released |
|---|---|---|
| afd45743 | **Opening after "Hello?"** Before the opening, a greeting of at most 2 s of voice now ends after `voice.greet_pause_s` (0.5 s, 0 = off) of silence, whatever Smart Turn says. Before, Smart Turn's "unfinished" held it to the 1.5 s turn cap. That happened on whisper (no partial words) and on Scribe for "Hello there!" (not a "short answer"). Words that leave the greeting open still wait. Metric: `greet_ends`. | 2335 |
| aa904b91 | **The opening is never lost.** "Hello, Oakfield." (#188, #212): the opening was queued after "Hello,", the callee carried on before any of it was heard, and TIMING4 dropped it silently. Her first words were then the model's "Sorry, what was that?". Now the unheard opening is withdrawn (history: interrupted, `heard_upto` '') and said again once they finish. Whatever they said, who she is comes first. A firm that was not briefed hears its whole assistant opening, so the AI line still comes first. | 2335 |
| bd9d3138 | **Background voices aren't turns.** Once the caller's own level is known (median p90 of their last turns, at least 2), a separate segment 12 dB or more quieter (`voice.background_db`, 0 = off) is dropped as someone in the background. An opt-out or "are you a robot?" always counts, however quiet. Metric: `background_dropped`. | 2353 |
| ddda4b22 | **The slow-reply tail.** A reply's first reaction ("Brilliant, thanks.") no longer waits another 0.3 s for its sentence when the turn is already late. It waits only while her first sound still lands within `ack_at_s` (1.2 s) of the caller's last sound, or after a clip has already filled the gap. Early turns are unchanged and still said in one breath. | pending |
| 3d9302c9 | **The `stt_model` metric was wrong.** It always showed the whisper model ('base.en'), so Ray's call #18 looked like the whisper backup had heard it. In fact Scribe heard all 6 turns. Now `stt_model` names the model that really heard the call (`scribe_v2_realtime`), and `stt_whisper_model` holds the backup's name. | pending |

Tests (each new file fails on the old code): tests/test_sarahtiming_open.py, tests/test_sarahtiming_kept.py,
tests/test_sarahtiming_background.py, tests/test_sarahtiming_tail.py. tests/test_smartturn.py's settings dict now
includes the two greet keys. Voice files run (timing, turns, opening, brain, human*, b4_voice*, latency, phantom,
loopback, sarahflow, sarahstyle, natural): 1391 passed. The one failure,
test_smartturn::test_the_session_loader_records_why_and_never_raises, also fails on main here because pipecat is
installed in this sandbox.

## Call bench (CALL-TEST, offline, real agent._run), Scribe / whisper path

All 12 default scenarios pass before and after on both paths. Gaps are from the caller's last sound to her first
audible sound.

| scenario | before (main 4d13692) | after |
|---|---|---|
| hello ("Hello?", Smart Turn sure) | 0.52 / 0.48 s | 0.52 / 0.52 s (unchanged) |
| hello_held* ("Hello there!", Smart Turn p=0.05) | **1.74 / 1.74 s** | **0.72 / 0.74 s** |
| background* (office voice 18 dB under the caller) | **taken as a turn and answered** (Scribe); merged into the caller's turn (whisper) | not a turn on both paths |
| bare_yes ("Yes." -> "Brilliant, thanks. ...") | 2.42 / 2.28 s | 2.12 / 2.24 s |
| barge, barge_echo15 / 10 (reply after "can I just stop you there?") | 2.58-2.64 s | 2.42-2.52 s |
| hello_two* ("Hello," + 0.7 s + "Oakfield Lettings, Jane speaking.") | pass | pass (her first words say who she is) |

\* These are local scenarios for this task and are **not committed**: callbench.py is CALL-TEST's file and this
branch must not carry it. To add them to CALL-TEST: a `db` field on `Say` (the line's level relative to the caller),
the three scenarios above, the checks `first_words_who` and `background_not_a_turn`, and the flite 'kal' / 'awb'
clips hello_there, hello_comma, oakfield and print.

## Robot calls (loopback), before and after

- Before (release 2204; calls #190 on, 40 calls): first audio median 2.93 s; reply gaps median 1.44 s, p90 2.67 s;
  phantom turns 15; talk-over in 6 calls; slow replies (> 2.5 s) 15; opened late after the hello 4 (hello_first 4 of
  6). The lead's count for #190-#245: slow 19, p90 2.58 s, phantom 20 in 12 calls, talk-over 8, opened late 4.
- After afd45743 + aa904b91 (release 2335, voice up 19:41 UTC; calls #266 on, 20 scored, other agents' changes
  mixed in): first audio median 2.78 s; gaps median **1.21 s, p90 2.22 s**; talk-over in **2** calls; slow replies
  **2**; **no 'opened late' failures**. Phantom turns 19, but 7 of the 8 phantom fails come from one whisper call
  (#282: misheard real lines).
- Human reference (lead, 1,998 real home-service calls; word timestamps, no speaker labels): pauses of 0.7-4 s have
  median 1.24 s (p25 0.90, p75 1.86); speaking rate median 182 wpm. Her median is already in the human range. The
  work is the tail (p90) and the slow-reply failures.
- "listening" (the naturalness judge's weakest point in 14 of 15 calls since #266): about half is hearing (garbled
  words on whisper; robot calls hear on whisper about 80% of the time, limits voice.loopback.scribe_share 0.2). The
  other half is conversation: not answering "who did you say you were?", or repeating the pitch. That also happens on
  Scribe (#279, 22/100).

## Open decisions / next

1. More Scribe on robot calls (scribe_share): this is spend, so it is Ray's call (the lead has it). Without it, robot
   "listening" and phantom numbers mostly measure whisper on a throttled CPU, not live calls.
2. greet_pause_s 0.5 / greet_voice_s 2.0 and background_db 12 are code defaults. They can be tuned in limits
   `voice.*`, and no wording changed. Risk to watch: a caller who moves away from the phone (12 dB quieter) is
   ignored, except for opt-outs and AI questions.
3. Not fixed yet:
   - Words said over one of her short clips are lost. Example: #194, where "Bye." came under her "Got it.". The
     EchoGuard has no echo measurement during a clip under ~0.5 s, so it mutes the caller.
   - Ack clips that start in the 0.2 s before the VAD confirms the caller has resumed. A fix would check the line's
     own onset (Ear) in gap_filler.
   - A background voice that starts in the first second of her answer can still stop her. TIMING4's quieter
     carry-on barge-in takes it for the caller carrying on; seen on the whisper-path bench run of 'background'. Its
     words are dropped now, but she yields and answers the turn again.
   - The robot report prints background-voice lines as "SARAH" in "on the line (robot's view)" (loopback._fmt_call).
     Scoring is not affected.
4. The slow-reply tail beyond the reaction wait. On Scribe, partial words that arrive before the VAD's start are
   wiped (`bridge.partial = None` on the started frame), so a bare "Yes." waits for the 0.9 s no-words path instead
   of the 0.6 s short-answer path. Seen on the bench only, so measure it live before changing it.

## 18 Dec, after midnight: more lessons (pushed in wip/sarahtiming 759f23f7)

| commit | what |
|---|---|
| 292b278c | **Words said under one of her short clips come through.** When a piece of her audio of 1.5 s or less ends ('Got it.', 'Mm.'), the caller frames under it that were clearly over her expected echo (EchoModel) go to the VAD after all. Example: #194, where 'Bye.' came under 'Got it.' and was lost. Her echo alone, a click, or an unmeasured echo path: nothing replayed. Metric: `echo_short_replays`. |
| 4d5de32c | **No 'Mm, okay.' when the caller's voice is just starting again.** gap_filler skips the clip when the line went loud in the last 0.3 s and none of her audio was playing. Applies to clips only, so no reply waits. Seen on #194 and #206. |
| ca8dbd83 + 61f4cabe | **Opus 5.5 always thinks.** Robot calls #310 #312 #314 ran on Opus after the agent's in-place memory restart re-read the bind-mounted limits. Its default medium thinking used up the 160-token reply ('Cheers, we'd like'), so 15 replies became the FALLBACK, and ttft was about 2 s. Changes: the 'disabled' thinking field is never sent to models in llm.ALWAYS_THINKS. Phone replies send output_config effort `voice.model_effort` (low) and max_tokens `voice.model_max_tokens` (1024). A reply cut at max_tokens hands the rest of the call to `voice.model_backup` (Haiku). Each request now records ttft and stop reason. New switch `voice.loopback.sarah_model` lets robot calls try a model first (unset; spend is Ray's call). |

Item 3 (a background voice in her first second stops her) is barge-in, so it went to SARAH-INTERRUPT as a patch
(/tmp/sarahtiming/bgstop-69c9f7f8.patch).

Real-call yardsticks (2,000 calls, read-only, no speaker labels). Time from a question to the next word: median
0.70 s, p75 1.16 s, p90 1.78 s. Over 2.5 s: 6.0%; over 2.0 s: 9.5%. Before a reaction word: median 0.62 s. A lone
'Okay.' lasts 0.66 s. Overlap can't be measured from these transcripts.

To do once Opus is live on robots: llm_ttft and reply gaps against the Haiku calls since #266 (gaps median 1.21 s,
p90 2.22 s), plus llm_cut_max_tokens and llm_backup_turns.

## 18 Dec ~02:00: is Opus 5.5 (low effort) fit for real calls?

Robot calls #343-#363 (diag 0sarahtiming-d9). Time from request to the model's first words:

| | per call | median |
|---|---|---|
| Haiku (#343-#351) | 639 / 728 / 763 / 779 ms | ~0.75 s |
| Opus, low effort (#355-#363) | 1618 / 1852 / 2037 / 1438 ms | ~1.75 s |

Time to her real answer after the caller stops: Opus 0.99-3.64 s, Haiku 0.89-1.86 s. Since the effort / max_tokens
fix there have been no cut replies and no 'team will confirm' FALLBACK. Cost: Opus calls run $0.04-0.12 each against
$0.01-0.03 on Haiku, about 4x.

Verdict: not fit as the only live model. It adds about 1 s to every real answer, while people answer in 0.7 s
median and only 9.5% of real answers take more than 2 s. Options:
- a. Haiku writes the first short sentence and Opus continues from it. Tight timing and a 1-2 day build.
- b. Opus only where nobody waits: the opening, briefs, coach and judges.
- c. A quicker reaction while a slow model thinks: done in a9473103. The acknowledgement now comes at 0.8 s
  instead of 1.2 s (`voice.ack_slow_at_s`). Local bench with a 1.7 s scripted model: her first sound moved from
  1.20-1.26 s to 0.80-0.96 s.

f9502a67: robot reports keep each request's ttft, thinking, max_tokens cuts and backup turns. The summary prints a
"model:" line.
