# SARAH-HEARING (18 Dec 2026, wip/sarahhearing)

Goal: Sarah hears people as well as a person would. Lane: `hearing.py`, `hearbench.py`, `script.email_in` /
`domain_in`, and the misheard / unsure flags. Live calls: Scribe v2 Realtime + Scribe batch second pass. Robot calls:
mostly whisper base (unchanged, no spend change).

Real-call data: AIxBlock home-service inbound, 11,407 US calls (per-word ASR confidence, no speaker labels), read
from the zip in memory with `python3 -I` scripts kept in /tmp/sarahhearing_tools (outside the repo and the data
folder). Only numbers were taken. No sentences were copied into prompts, lines or tests.

## 1/ Short answers and names checked as possible mishearings (Ray's call #19: "Myself", "Urang.") - 6edee7f3

Measured (6.4 M words; turns split at 0.7 s pauses; "heard right" = the other person carried on without asking again):

| line | n | median conf | p10 | p5 | under 0.5 |
|---|---|---|---|---|---|
| every word | 6.4 M | 0.98 | 0.60 | 0.46 | 6% |
| one-word answer that fits a question | 5,431 | 0.87 | 0.48 | 0.36 | 11% |
| a name said on its own (person / firm / place) | 13,372 | 0.66 | 0.20 | 0.13 | 34% |
| a line (<= 6 words) the other person asked to have said again | 363 | 0.57 | 0.23 | 0.19 | 40% |

So a threshold set on ordinary words would doubt 1 in 9 right one-word answers and 1 in 3 right names.

- `hearing.doubt(text, probs)`: for lines of 6 words or fewer.
  - **sure** when every ordinary word is >= 0.50 and every name is >= 0.20.
  - **unsure** when an ordinary word is < 0.20 or a name is < 0.10.
  - Otherwise None, and the text rules decide as before.
  - Name = capitalised inside a sentence, a COMPANY_TERMS word, or a non-everyday word in a line of 3 words or fewer.
- Measured on the real calls with this rule:
  - right one-word answers after a question: 89.9% sure, 0.3% unsure;
  - right names said alone: 88.5% sure, 2.6% unsure.
- Scribe realtime now sends word logprobs (`include_timestamps`, no extra cost).
  - Switch: `limits voice.stt_word_conf` (default on).
  - TurnCollector keeps each turn's (word, p) and `doubt_for(text)`.
  - Bridge -> `session.hear_stream(heard=)`.
  - Metrics: `stt_heard_sure` / `stt_heard_unsure`.
- What the flags do:
  - `script.maybe_misheard` / `surely_misheard(heard=)`: a **sure** short line is never a mishearing just for being
    short or off the topic. Fragments ("and up.") and odd self-questions are still flagged.
  - **unsure** sets the existing 'unsure' note. It is NEVER set on an AI question or an opt-out, which are always
    answered or honoured (`_odd_pair` would otherwise close the call before the AI answer).
  - Fixed or joined words (fix_words, carried-on turns) make no claim either way.
- Tests: `tests/test_sarahhearing.py` (19 for this lesson; all fail on old main).

## 2/ Emails (bench detail via diag, 17:55 run) - ce5c6908, 2b in 30bf08d7

- `email_in` fixes (2/):
  - commas around a spoken underscore or hyphen ("contractors, underscore, london" gave `london@`);
  - " - " before the name's @;
  - "works dot. orders";
  - Scribe's full stops inside a said domain ("k. l. m. lettings", "property. com.").
- 2b, from the bench's own heard words:
  - whisper's "Coe, UK" = co.uk;
  - "maintenance-team of riversidehomes.com" reads "of" as "at", but only after a mailbox-like name;
  - a little word ("and@", "is@") is never returned as an address. Before: `and@worstgate.london` would have been
    read back.
- The 20 bench hyps per option, re-parsed with this branch:
  - batch_v2 12/20 (60%), rt_v2 8/20 (40%): unchanged;
  - whisper_small 1 -> 4/20.
- **Every remaining Scribe miss is a mishearing, not the parser**: domain words (oakblock -> allblock / oplot /
  dogblock, greenway -> greenlane), spelled letters (b-l-u-c-k-s, b-l-o-c-k without the s), NATO ("hotel, alpha,
  lima, echo" -> "Hotel at First, Leomer"), and "works dot" -> "work starter".
  - The parser is no longer the cap.
  - DOMAINSPELL's spell-ask (robot-only) is the lever for these.

## 3/ Background filter (`voice.stt_filter_background`) - 30bf08d7

- `leadbot voice.hearbench --run --set quick --wait 540` ran at 20:43 UTC. Spend was $0.036 (rt_v2 475 s).
- **rt_v2_fb and batch_v2 were skipped: "a real call came in"**, because the bench yields to real calls. So there is no
  filter measurement. The setting stays **false**.
- rt_v2 this run: WER 12.2%, entities 73%, short 85%. The noise tails came back: "No, thanks. Bye.", and "Sorry?"
  heard as "I'm off. Sorry. Bye. I'm off."
- Fix: the bench now counts **room tails** (words added after the caller's line) and **lost caller words**, per option
  and condition (`hearbench.tail_and_lost`, in `summarise` and the table; `--rescore` applies it for free). The filter
  decision is then two numbers: rt_v2_fb tails should drop below rt_v2's, with lost words no higher.

## 4/ Robot "listening" fails since #266 - 4aa622cb

- Summary for calls #266 on (20:35 UTC):
  - 57 calls, 49 scored;
  - judge's "listening (missed what they said)" x31;
  - "phantom turns heard" x13 calls (35 phantom turns).
- Per-call reports for #266-#315 (diag sarahhearing-2/3; #316-#330 asked in sarahhearing-4, not back yet). Of the
  50 calls, 40 had caller turns heard. A heard turn whose words overlap the robot's own line by less than half counts
  as misheard (or never said if nothing overlaps); this is rough.
  - 'listening' was the judge's weakest area on 27 calls: whisper 22, Scribe 1, provider not in the metrics 4.
  - **21 of those 27 had a caller turn heard wrong or never said. 19 were on whisper calls, 0 on Scribe calls, and 2
    had no provider recorded** (#272's 424 ms speech-to-text looks like whisper; #307 is unknown).
    - So **19 (likely 20) of 21 listening fails with a mishearing are whisper-only mishearings.**
    - Examples: 'Sorry. Fluff.', 'Okay, well gone then.', 'Yeah. No, Un.', 'Aloug, Aloug,'.
  - Whisper calls: 58 of 142 heard caller turns misheard, plus 14 never said. Scribe calls: 0 of 5 (a small sample).
  - No spend change: robots stay 80% whisper base (`loopback.scribe_share` 0.2).
- Fix: whisper's own confidence makes a short turn **unsure**, so the model checks it instead of saying "Got it,
  thanks" to nonsense.
  - It uses each kept segment's exp(avg_logprob), which is free, with the lesson-1 thresholds.
  - It is never "sure": whisper is often confidently wrong ("Caron." for "Go on.").
  - Switch: `limits voice.stt_whisper_doubt` = **'robot'** (default, robot calls only) | true | false.
  - No spend change; the robots stay on whisper base.

## 5/ Ray's call #20 and robot #307 - see the commit after 4aa622cb
- **T9**: "My self Mino" got "Sorry, what was that?".
  - "Myself" / "my self" / "me" / "I look after it" plus an optional name is now the answer
    (`script._SELF_ANSWER`), never a mishearing.
  - Lesson 1 also covers it on Scribe when the words are heard with confidence (released in 0043; this call's words
    weren't logged with confidence).
- **T15**: "We have an agreement" (really "why should I agree with you?") was answered as an arrangement.
  - After she asks for an email, a 2-8 word line with no address, no refusal, no question and nothing about email,
    contractors, who they use, or waiting does not answer the ask. It is now a soft maybe-misheard, so the model checks
    it fits instead of answering it (`script._not_the_email`).
- **#307** (gatekeeper): "Who's calling, please?" was heard as "Please call in."
  - `hearing.FIXES` maps the whole turn "Please call in." / "Who's call in?" / "Whose calling" back.
  - Only as the whole turn: "Please call in tomorrow." is unchanged.

## 6/ "Sorry?" like people (teacher's lesson 4)
- People who aren't sure what they heard ask "Sorry?" (1,241 times in 11,285 real calls, from the teacher). Robots
  #266 T5, #282 T13, #285 T5/T19 and #300 T5 got "Got it, thanks." to nonsense.
- New behaviour: when the hearing doubts the words ('unsure', lessons 1 and 4) or they surely make no sense here
  (`surely_misheard`), she says **"Sorry?"** in code (`script.SORRY_CHECK`, `session._sorry_check`).
  - Never twice running: if her last line was a check, the model moves on as before.
  - At most two checks a call.
  - Never to a firm's name given as their answer, never on an AI question or an opt-out.
- **New wording: `limits voice.sorry_on_unsure` = 'robot'** (robot calls only) | true | false.

## 7/ Ray's call #23 (Scribe, real phone)
Which ones context can fix, and which get her single "Sorry?":
- **T20** "Why did you tank me?" right after her "Right, thanks." **Context fix** in `hearing.FIXES`:
  - "tank you / me" -> "thank you / me", and "tanked me" -> "thanked me";
  - never after "the / a / water / header / fish ..." ("the tank you said" stays).
  - A keyterm would not help here: "thank" is an everyday word.
- **T16** "What did he say?" was flagged unsure by confidence and got "Sorry, what was that you said there?".
  - **Context fix**: "What did he / she say?" as the whole turn = "What did you say?" (two people on the line).
  - **Rule**: a request to hear her again, anywhere in the line (`script.asks_again`: "what did you say", "didn't
    understand", "say that again", "pardon" ...), is never 'unsure' and never gets "Sorry?". She says it again.
- **T12** "Yeah, this Saturday, we'll see" after "What's the best email address?" was answered as if it made sense.
  - **"Sorry?"**: a leading yeah / okay no longer makes the rest an answer to the email ask, and a line that doesn't
    answer it is now a sure mishearing. So she says the single "Sorry?" (`voice.sorry_on_unsure`).
  - "Yeah." / "Yeah, sure." / "Yeah, we already have contractors" / "Okay, I'll have to check." still count as
    answers.
- **T30** "Here you have." got the close.
  - **Soft check (the model checks it fits), not "Sorry?"**: "here" / "there" on their own no longer make a short
    line fit the call; "not here", "is X there", "nobody's there" still do.
  - "There you go / are", "here you go / are" and "there you have it" are known short answers.

## 8/ The real-call threshold check, and "Sorry?" only when it really was unclear (teacher's #8)
- **Scribe on Ray's real calls** (diag sarahhearing-5; word confidence on since #21):
  - **Commit latency**: pooled median 150 ms over #14-#20 (61 turns) vs 170 ms over #21-#23 (55 turns), so +20 ms.
    #21 and #23 alone are +15 ms; #22 alone +46 ms. That is under the 30 ms line, so `stt_word_conf` stays on.
  - **Turns judged**: 7 sure and 3 unsure on 3 calls.
    - The 'unsure' turns were real mishearings: #23 T16 "What did he say?" (was "you"); #22 T5.
    - **No 'sure' turn reached the transcript.** The 'sure' count also includes segments the bridge drops (echo,
      backchannels, pre-opening words), and the real short turns (11 on #23) were never sure.
    - So either Scribe's logprobs sit lower than the AIxBlock confidences on short answers, or the lookup misses.
      Nothing unsafe: no 'sure' simply means the old text rules decide.
  - Added so the next calls settle it, numbers only and never words:
    - metrics `stt_short_conf` = [words, lowest ordinary-word p, lowest name p] per short turn;
    - metrics `stt_heard_used` = judgements the call really used.
    - **Re-check after Ray's next call; if most real short answers sit at 0.3-0.5, lower SURE_P for Scribe.**
  - Fixed: in lines of 3 words or fewer, only a capitalised word counts as a name. A lower-case 'use' or 'waiting'
    got the lenient name threshold before. On the real calls: names alone 87.5% sure (was 88.5%), one-word answers
    89.9% (unchanged).
- **"Sorry?" only when really unclear** (Ray #21 T28 "Okay, waiting." treated as unclear).
  - On the 78,273 real short lines (1-4 words), 26.3% were doubted by `maybe_misheard` in all three test contexts,
    just for being short.
  - Added the everyday ones to `_KNOWN_SHORT`: correct, sir / ma'am, I'm sorry, let's see / let me see / check,
    one moment / give me a second, you're welcome, no problem, got it, excuse me, (okay,) waiting, I'm listening, carry
    on, well, so ...
  - Result: 26.3% -> **17.6%**. What is still doubted is mostly fragments ("and", "it's", "the") and ASR garbage ("oay",
    "ye", "o").
- "Got it" to nonsense: SARAH-ACKS already changed the move-on line to "Okay, thanks.". Lessons 4 and 6 (whisper
  doubt -> "Sorry?") cover the robots' nonsense turns; no robot calls have run since (budget pause).
- Phantom turns (17 of 58 calls): not changed here. They are whisper inventions on robot noise ("But feel it.",
  "intimate."). Lesson 4 marks the garbled short ones 'unsure' (so "Sorry?", not an answer). A whisper drop rule needs
  whisper's numbers per segment, which the bench does not log yet.

## 9/ Ray's call #24: zero caller turns (urgent)
- What happened (diag 0lead-ray24b):
  - The VAD heard Ray: the opening was interrupted and she re-opened because "the caller greeted over it".
  - No transcript ever came back; she said "still there?" and closed.
  - The metrics hold no stt_provider at all. The voice-agent recycled at 2,318 MB one second after the call ended,
    so the end-of-call metrics were likely never written.
- Defenses (both tested):
  - **Connect watchdog** (`hearing.CONNECT_WAIT_S` 1.0 s): if the hosted service's socket is not open 1 s after the
    call's first audio, whisper hears the whole call. Logged as stt_fallback "scribe not connected 1 s after the
    call's audio began". Only for socket-based services; an open socket is left alone.
  - **Deaf detector** (`agent.DEAF_SEGMENTS` 3): 3 caller speech segments and not one transcript means:
    - the hosted hearing is switched off for the call (whisper hears the rest);
    - event `voice_stt_deaf` is logged at once (call, segments, provider, why; never words);
    - metric `stt_deaf` 1.
- Root cause: **not found; the logs are gone.**
  - The container restarted (0246 at ~22:55), and `docker compose logs` only covers the new container.
  - 0lead-ray24c's 400-line tail started at 22:34; my 0sarahhearing-7 (5,000 lines) only reached the new container.
  - What is known:
    - session metrics were written (turns 0), but none of the agent's hearing metrics were. The memory guard
      exec'd the agent 1 s after the call ended, before the call's end-of-call hearing metrics were merged;
    - Scribe's start-up check passes about 1.5 s after each restart ("scribe reachable");
    - every robot call since then has transcribed all its segments.
  - So the deaf event now carries where the words were lost: audio seconds sent, the VAD 'stopped' events the hearing
    saw, whether the socket was seen open, hosted / whisper turns, misses, buffered audio. Never words.
    - The next time it shows which link broke.
- For the lead (loopback / QA lane, not changed here): the memory guard should wait a few seconds after a call ends
  before it exec's the agent, so the call's last metrics are written.

## Tests
- `tests/test_sarahhearing.py`: 81 tests. Each lesson's tests fail on the old code, except 6 regression guards that
  pass on both.
- Also run, all green on the branch:
  - test_b4_voice_briefed, test_loopback, test_hearing10_live, test_deepgram_stt, test_brain_listen,
    test_sarahflow, test_ackguard, test_hearbench, test_domainspell, test_emailnato, test_humana_turns.

## OPEN DECISIONS (for the lead / Ray)
1. `voice.stt_word_conf` is on by default (hearing only, no wording, no spend). Watch `stt_commit_ms_median` on the
   next real calls. Pipecat now waits for Scribe's timestamped commit message; if the median rises more than ~30 ms,
   set it false.
2. The thresholds come from another ASR engine's confidence (AIxBlock's). Re-check against Scribe's logprobs once
   real calls log `stt_heard_sure` / `stt_heard_unsure`. Expected: ~90% of short answers sure, under 3% unsure.
3. `voice.stt_filter_background`: still false. Re-run `leadbot voice.hearbench --run --set quick --wait 540` at a
   quiet hour (~$0.10; the 20:43 run spent $0.036 and skipped the filter). Set true only if rt_v2_fb's room tails
   drop and its lost words don't rise (the new table line).
5. **For Ray (wording):** may real callers hear "Sorry?" when Sarah didn't catch them? It is now robot-only
   (`voice.sorry_on_unsure: robot`). Measure first: robot "listening" weakest count, and "close: two unclear turns
   running" closes, before and after.
4. `voice.stt_whisper_doubt`: 'robot'. Real calls fall back to whisper only when Scribe fails. Turn it on for every
   call (true) once the robots show fewer "listening" fails and no extra "two unclear turns running" closes.

Only item 5 needs Ray (new wording, robot-only until he says yes). No spend, persona or disclosure change.
