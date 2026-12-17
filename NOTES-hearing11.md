# HEARING-10 / HEARING-11 handover (17 Dec 2026)

Goal: Ray (16:44 UK): "Hearing needs to be 10/10 so improve that." Every hearing change is measured on a fixed
bench before it becomes a default.

## What is live (main, release with 2664c0ca)

- Hearing bench: `leadbot/voice/hearbench.py`. The diag command `leadbot voice.hearbench ...` is allowlisted in
  `deploy/updater/core.py`.
  - 63 fixed synthetic caller lines: trade words, firm names (Urang / Reactik / GPPM / Rendall & Rittner ...),
    10 email addresses (said, spelled, NATO, "admin, A, D, M, I, N"), postcodes and numbers, short answers, open lines.
  - Each line is spoken by one of 12 robot Piper/VCTK accents with a mood.
  - Conditions: clean, and noise (traffic behind even lines, office babble behind odd ones).
  - Audio path: G.711 a-law 8 kHz -> 16 kHz, exactly the robot -> Sarah leg.
  - Options: whisper base/small (+ high-pass / + denoise), Scribe v2 Realtime (as live, keyterms), Scribe v3 Live,
    rt v2 + per-turn context keyterms, Scribe batch v2 / v3, and Deepgram (only with DEEPGRAM_API_KEY).
  - Derived rows: `+fix` (hearing.fix_words), two-pass at 400/800/1500 ms, two_pass_all (batch every turn),
    `+email_v0` (the old parser).
  - The run happens in the voice-agent background thread, never during a real call; robot calls pause while it runs.
  - Hosted audio is capped at 40 min a run (~$0.17 for the full hosted set).
  - Clips are cached in `/data/voice-cache/hearbench/clips-v1/`. Measured hyps are kept in `raw-*.json`; run 1 kept
    only `rows-*.json`.
- Email parser: `script.email_in` handles spelled letters, NATO, "double l", "all one word", a word followed by its
  own spelling, and commas around at/dot. The old parser is kept as `script.email_in_v0` for the before/after.
- Two-pass final words: `hearing.py` HearingSTT, `voice.stt_second_pass: true`, `stt_second_model: scribe_v2`,
  `stt_second_budget_ms: 800`.
  - Turns with a name / address / number / acronym / spelled letters in the partial words, or the answer to
    "who looks after / which company" / "best email?" (`hearing.turn_kind`), are also sent to Scribe batch at the
    VAD stop. Its words are used if they arrive within 800 ms and fit what was asked (`choose_words`).
  - Short turns (<= 1.6 s): batch is asked but never waited on. It only replaces the whisper fallback when realtime
    gives nothing.
  - Metrics: stt_second_tried / used / late / ms / s. Spend is recorded at $0.25/h.
- Per-turn context keyterms (`voice.stt_context_terms`): built, measured no better, OFF.
- Robot calls: `voice.loopback.scribe_share: 0.2` hear with Scribe, capped at `scribe_s_per_day: 1800`.

## Bench run 1 (17 Dec 17:28 UTC, release 2055, 126 clips, hosted spend $0.17)

| option | all WER | all entities | firm | email* | postcode | number | short | ms median / p90 |
|---|---|---|---|---|---|---|---|---|
| Scribe batch v2 | 5.6% | 87.0% | 100% | 45% | 91.7% | 94.4% | 100% | 573 / 808 |
| Scribe batch v3 | 5.8% | 85.0% | 93.3% | 45% | 83.3% | 100% | 100% | 609 / 764 |
| two-pass (rt v2 + batch v2) @1500 | 6.2% | 85.5% | 96.7% | 45% | 91.7% | 94.4% | 97.5% | 523 / 774 |
| two-pass @800 (LIVE NOW) | 7.2% | 84.5% | 96.7% | 42.5% | 87.5% | 94.4% | 97.5% | 464 / 708 |
| two-pass @400 | 11.1% | 74.5% | 81.7% | 22.5% | 70.8% | 100% | 95% | 175 / 199 |
| Scribe v3 Live | 11.4% | 73.0% | 80% | 20% | 83.3% | 100% | 85% | 173 / 187 |
| Scribe v2 Realtime (live before) | 11.5% | 72.0% | 83.3% | 25% | 58.3% | 100% | 85% | 176 / 190 |
| rt v2 + context keyterms | 11.9% | 71.0% | 80% | 25% | 58.3% | 100% | 85% | 155 / 170 |
| whisper small.en | 14.9% | 62.0% | 90% | 5% | 25% | 94.4% | 70% | 1090 / 1205 |
| whisper base.en (+fix) | 18.8% | 63.0% | 83.3% | 5% | 25% | 100% | 80% | 431 / 499 |
| whisper base + high-pass / denoise | 20.6-21.2% | ~60% | | | | | | (worse: not used) |

*Email accuracy was measured with the new parser. The old parser was within +/-1 address on Scribe: the losses are
in how the spelled letters are heard, not in the parsing.

Cost per hour of caller audio:
- realtime v2 + keyterms: $0.27
- second listens (batch $0.25/h) on ~40-50% of the audio: ~+$0.10-0.13, so the chosen setup is ~$0.37-0.40
- batch on every turn: $0.52

## HEARING-11 (wip/hearing11, not released yet)

- Findings from the per-line detail (`--rescore --detail email` / `--detail short`, 17:55 UTC):
  - Short answers: realtime's misses were the room's words added after the answer ("No, thanks. Bye.",
    "Sorry. Hang up.", "Okay. Not there."), all with office babble behind the caller. Batch never added them.
  - Emails: mostly misheard domains ("oakblock" -> "allblock"/"oplot") and Scribe's own formatting:
    "k-l-mlettings", "Group Co UK", "A-E-M-I-N, well@westgate.london".
- Done:
  - `script.email_in`: Scribe's hyphenated spellings glued to the next word; "co uk" / "com" said without "dot";
    fillers before at/@ ("well@"); a spelling of the word just said that has one letter wrong; a full stop between
    sentences is not taken for a domain dot.
  - Short answers that end in a goodbye-like sentence of their own wait for the batch words (`hearing._TAIL_END`;
    they could end the call). Every other short answer still goes out at once.
  - Address turns (after Sarah asked for an email) wait up to `voice.stt_second_budget_email_ms` 1200 ms.
    Spelled addresses took 0.7-1.0 s on batch.
  - `voice.stt_filter_background` (Scribe's background filter): a setting, off. Bench option `rt_v2_fb` is now in
    the quick / hosted / full sets.
- Before / after, from bench run 1's heard words (re-parsed; no new audio):

| email accuracy | v0 parser | HEARING-10 parser | HEARING-11 parser |
|---|---|---|---|
| Scribe batch v2 | 45% | 45% | 60% |
| Scribe v2 Realtime | 30% | 25% | 40% |
| live two-pass rt v2 + batch v2 @800 ms | 45% | - | 55% |
| ... with the 1,200 ms address budget | - | - | 60% |

  Short answers (rt v2 + the goodbye-tail guard): 85% -> 100% on the bench's 20 short answers. The three misses are
  the room-words tails; batch heard all three right within 0.4-0.5 s.
- Next:
  1. Release, then `leadbot voice.hearbench --run --set quick --wait 540` (whisper base, rt v2, rt v2 + background
     filter, batch v2; ~$0.10). If `rt_v2_fb` cuts the babble tails without losing words, set
     `voice.stt_filter_background: true`.
  2. Emails are still capped by misheard domains. Sarah's read-back + "say it again, slowly" covers it. A further
     step could ask callers to spell the domain when the read-back is denied.
  3. Deepgram Nova-3 is untested (no key). Save DEEPGRAM_API_KEY to add it to the bench.

## How to run the bench (diag channel)

- `leadbot voice.hearbench --run --set full --wait 540`: starts in the voice-agent; a full run takes ~25 min.
  The sets are quick | local | hosted | full; `--clean-only` and `--lines N` are also accepted.
- `leadbot voice.hearbench --report`: the last result (and progress while it runs).
- `leadbot voice.hearbench --rescore`: re-scores the stored run with the current code (free).
- `leadbot voice.hearbench --report --detail email|short|firm|number|trade|open`: per-line words heard per option.
- Tests: `tests/test_hearbench.py`, `tests/test_hearing10_live.py`, `tests/test_hearing_vocab.py`.
