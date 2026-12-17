# CALL-TEST: Sarah's call bench (handover notes, 17 Dec 2026)

Branch `wip/calltest`. Code: `leadbot/voice/callbench.py`, `tests/test_callbench.py`, fixtures and shims in
`tests/fixtures/callbench/`. Merges cleanly into main; nothing in it runs on a live call.

## What it is
The real `agent._run()` / `on_call` / `build_pipeline` run in real time, offline, with no keys and no credits:
real Silero VAD and Smart Turn v3, the real pipecat-asterisk transport and flow controller, the real Pipecat v4
Text-to-Dialogue TTS class (with `dialogue_watchdog` + `spoken_voice`). Stand-ins only at the edges:

- `FakeAsterisk`: MEDIA_START, the caller's audio every 20 ms (slin16), Sarah's audio played from a buffer at real
  time (the playback clock), echo of what actually played (delay / level), comfort noise, FLUSH_MEDIA, HANGUP.
- `FakeTTD`: ~80 ms to first audio, then audio 4x faster than real time (like v4). The voice is flite (ffmpeg
  `flite` filter) stretched to 150 wpm, or syllable-shaped noise if ffmpeg/flite is missing.
- Hearing, `--stt oracle` (default, the whisper path as on call 9): faster-whisper's model is replaced by an
  oracle that knows which caller line / echo / noise is in each segment. `--stt scribe`: the live path since
  release 1702, a fake Scribe v2 Realtime socket (partials every 0.25 s, commit 0.3 s after the VAD stop).
  `--stt whisper`: real faster-whisper base.en, if it is cached on disk.
- LLM: a scripted stand-in (`ScriptedLLM`, ~0.75 s to its first words).
- A throwaway database with one made-up test row; the live DB is never touched.

Her played audio is recognised by content (exact hash; by waveform shape when a branch changes her level, e.g.
phone-audio's LevelMatch). Every check is about what was audible at the phone, not what the code thinks.

## How to run
Needs Pipecat 1.18 + pipecat-asterisk importable. Either they're installed (the voice-agent image), or source
trees are given via `CALLBENCH_PIPECAT_SRC=/path/pipecat/src:/path/pipecat-asterisk/src` (default: the build
sandbox's `/home/claude/ext/pipecat/src` and `/home/claude/ext/pipecat-asterisk/src`, pipecat tag v1.18.0,
pipecat-asterisk 9f868c0). With no PyPI, `tests/fixtures/callbench/shim` stands in for loguru, loudness,
pipecat_resampler, sentencex, aiohttp, aiofiles, websockets, fastapi/starlette names, docstring_parser and
num2words (appended last on sys.path, so a real install always wins). In the old sandbox the repo's tests also
needed `PYTHONPATH=/tmp/b1shim:.` (httpx/dns test shims, not in the repo).

    python -m leadbot.voice.callbench --report                      # default set, whisper path, timelines
    python -m leadbot.voice.callbench --report --stt scribe         # the live hearing path
    python -m leadbot.voice.callbench --report --scenario barge,goodbye --brief
    python -m leadbot.voice.callbench --json --scenario default > out.json
    python -m pytest -q tests/test_callbench.py                     # ~5.5 min; skipped without Pipecat
    CALLBENCH_STT=scribe CALLBENCH_SCENARIOS=barge,goodbye python -m pytest -q tests/test_callbench.py

Each scenario runs in its own process (~15-45 s, real time). Timings have about +-0.1 s of jitter on a busy
2-CPU box. To bench a branch: in a scratch worktree, check out the branch, `git merge wip/calltest`, run, and
never push the merge.

## The 12 default scenarios (+ `echo_faint`, off by default)
| scenario | what happens | checks |
|---|---|---|
| silent | callee says nothing (call 9) | opens <= ~2 s; still-there at most once, >= still_there_s after her PLAYBACK end; close fully heard then hangup; no phantom turns |
| hello | 'Hello?' at 0.8 s | opens after it, not over it; opening said once |
| echo | echo 250 ms / -15 dB, 'Hello?', one answer | none of her words come back as caller turns |
| echo_strong | echo 150 ms / -10 dB, noise -55 dBFS | same |
| waits | answers her question 1.5 s after she stops | nothing said before the answer; reply <= 3 s; never over the caller; 1 line = 1 turn |
| barge | 'Sorry, can I just stop you there?' 1.5 s into her pitch | cut by FLUSH_MEDIA within vad_start + BARGE_IN_S + 0.3 s (0.85 s); never over the caller; history keeps only words heard |
| backchannel | 'Yeah.' 1.5 s into her pitch | she plays on; not a turn |
| barge_echo15 / barge_echo10 | barge (caller -22 dBFS) over her echo at -15 dB / -10 dB | barge checks + no echo turns |
| bare_yes | 'Yes.' after the opening question | reply <= 3 s; on with the call (not the opening again, not still-there). 'Brilliant, thanks.' is fine (lead's call) |
| goodbye | 'No thanks, we're not interested. Bye.' | reply <= 3 s; no pitch / question / still-there; close fully heard, hangup <= 2.5 s after |
| pause | 'We do use a couple of firms,' 0.9 s 'but only for the bigger blocks.' | silent in the pause; final history = 1 caller turn; 1 real reply (a lone filler doesn't count) |

## Results per release (Scribe / whisper path)
| code | result | key numbers |
|---|---|---|
| main fbea962 (call 9 code) | silent, echo_strong, waits, barge FAIL | still-there 2x at 3.1 / 5.4 s after playback end (the bridge's 'stopped' came 2-4 s early); 4 phantom echo turns at -10 dB; split-segment duplicate 'on.'; barge never cut (9.4 s) |
| int-r10 / release de68e1d | barge FAIL | stop 1.07 s; history kept all 40 words (fixed in c8f41a9) |
| int-r14 eacd74f (timing2) | barge_echo15/10, bare_yes, waits FAIL | barge 0.70 s; over a -10 dB echo never cut; bare 'Yes.' reply 4.1 s |
| release 1849 5aeb77f | all pass (whisper) | barge_echo15 0.72 s, barge_echo10 0.80 s, bare_yes 2.90 s |
| release 1909 85aff27 | 10/10 Scribe | waits 1.70 s, bare_yes 2.42 s |
| int-r18 e649eee | 12/12 both | barge 0.70 / 0.68 s |
| release 8f867fa | 12/12 both | opt-out close email only, hangup +0.11 s |
| main 5e79eda, a0c2db4 | 12/12 both | unchanged |
| release 4212653 | Scribe 12/12, whisper 11/12 | goodbye: close 3.08 s after 'Bye.' on whisper (limit 3.0) |
| wip/byeturn f5836be (released in 2664c0c) | 12/12 both | goodbye 0.76 s Scribe / 1.82 s whisper; bare_yes whisper 2.30 s; pause whisper 2.42 s |

## Open items
- ACK-GUARD (`wip/ackguard`, WIP pushed): on whisper, a backchannel ('Yeah.' / 'Mm-hm.' / 'Right.') went out ~1.5 s
  after 'not interested. Bye.', because the bridge counted Smart Turn's held silence as 'still talking'. Fix:
  backchannel only while `TurnGate.speaking` (not holding); no backchannel within BC_GAP_S of an ack/hold clip;
  `ending_heard` also reads whisper's early words. Tests in `tests/test_ackguard.py`. To do: run them and the voice
  suite, re-bench goodbye on whisper, report.
- Earlier reports of an ack clip 'interleaved'/'garbled' with a backchannel were a bench artefact: after LevelMatch
  changed her gain, a TTS 'Right.' / 'Mm.' matched the identical-sounding ack clip by shape. To do in the bench:
  shape matching should prefer the most recently announced utterance (TTS registration / `bridge.note_said` for clips).
- Release 2664c0c (two-pass hearing + byeturn + bughunt): bench both paths (was running at handover).
- Ideas for more scenarios: caller asks 'are you a robot?' (AI disclosure timing); name / email spelling (two-pass
  hearing); hold music; a second person picking up.
