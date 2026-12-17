# SARAH-VOICE: how her words are spoken by the voice (18 Dec 2026, wip/sarahvoice)

Lane: the text Grace is given and how it is paced. The voice, model and provider are unchanged (Grace on
eleven_v4_turbo, Flash same-voice backup). Every change is speech-only: it is applied in the voice's text transform
(`naturalness.speak_text`), never to the transcript, `check_reply`, `APPROVED_TEXTS` or `RAY_PROMPT`
(`wording_approved()` is pinned in the tests). Nothing touches the AI disclosure, the persona gates, the opt-out close
or any hard line.

## What changed (one commit per lesson)

| commit | lesson | what | switch |
|---|---|---|---|
| 1bb1c5d6 (merged 386360a8) | 1 | **Her pace and pauses, measured like real people's.** `liveliness.pace()` counts words a minute on her own TTS audio, with gaps of 0.7 s or more left out (the way the human figure was counted), plus pauses of 0.15-0.7 s per 100 words and their median. New per-call metrics `pace_wpm`, `pauses_per_100w`, `pause_ms_median`, `pause_ms_p75`. They are shown in the Erica line, in robot `--call` ("her own metrics"), and as a call problem when she is off the human range. | none (a measurement) |
| 0a5e017a (merged 0894a79d) | 2 | **Addresses said the way a person reads them out.** The model writes `sales@constfix.co.uk` (it is in the prompt), and the voice used to get `sales@Const-fix.co.uk`, a dash inside an address. Now it gets "sales at Const-fix, dot co dot uk". Any email is handled the same way (dot / underscore / dash said). Ray's close, already in words, gets the same small break before "dot co dot uk". Web addresses become "w w w dot ...". Postcodes are read out: "WC2H 9JQ" becomes "W C two H, nine J Q". **v4 had no pronunciation dictionary:** the Text to Dialogue voice is never given the Sarah UK dictionary, so CHAS, RAMS and the London names now get their dictionary respellings in the text when no dictionary is attached (VAT is left as it is). | none (speak_normalise) |
| 96cd2012 (merged 42af820a) | 3 | **Prosody through punctuation.** The voice only rises on '?'. A sentence that is plainly a question but ends in '.' now gets its '?' back. That covers yes/no openers after a reaction ("Right, so could you ..."), who/what/which/how questions, and tag questions (", is that right."). Statements and rhetorical openers are left alone: "What we do is ...", "Do you know what, ...", "Can I just say ...", "Should you need anything, ...", indirect "I was wondering who ...", and a trailing "...". Lists are said rather than read: bullet lines and semicolons become commas, "doors/windows" becomes "doors or windows", and brackets become a comma-break aside. No approved line changes. | none |
| 8da3886d | 5 | **The pause between her sentences.** Each sentence is its own TTS run: Pipecat speaks every TTSSpeakFrame as a context of its own, and on v4 Text to Dialogue that is a fresh `new_turn`. So lesson 1's pauses were only ever the pauses inside a sentence. Each run is now marked with its reply (the caller segments before it). For two runs of the same reply, the quiet at the end of one plus the quiet at the start of the next is `sentence_gap_ms_median` / `_p75` / `sentence_gaps`: the least silence the phone plays between them. It is shown in the Erica line and robot `--call`, and named as a problem when over ~0.7 s or under 80 ms (real people ~0.3 s). | none (a measurement) |
| f8a9a82c | 4 | **Biggest gap: the brand in the opening.** Robot ears (the same tiny.en on the same G.711 line) heard Grace's "Const-fix" right only 5 of 13 times. They heard "Constevix" x5, "Constafix" x2 and "const-thick": a vowel at the hyphen. 7 of 7 Grace openings ("Sarah from ConstFix, have you got two minutes?") were heard wrong. Piper's "Const Fix" (two words, LOOPBACK6) was heard right 258 of 316 times (81%). The voice can now say it as two words, "Const Fix". With the switch on, the dictionary's "Const-fix" no longer meets it. | `voice.brand_respell`: **robot** (live default: robot calls only) \| true \| false |

## Numbers

Real people (AIxBlock home_service_inbound, 1,500 calls, ordinary words only):
- **Pace:** 194 words a minute (middle half 183-206), counted inside stretches with no gap of 0.7 s or more.
- **Pauses:** about 5.0 of 0.15-0.7 s per 100 words, median 0.19 s; after a full stop, median 0.30 s (p75 0.50 s).
- **Gap after a full stop, same speaker:** median 0.12 s, p75 0.38 s. After a comma: median 0.06 s.
- **Emails / addresses:** said at about half the usual pace (email 1.5 tokens a second vs 3.2 words), with a break of 0.15 s or more in about 1 gap in 4-5 (ordinary speech: 3%).
- Scripts: /home/claude/scripts/sarahvoice/voice_mine*.py, outside the data folder, run with `python3 -I`. Only numbers were printed.

Sarah, before:
- **Pace:** the old `words_per_s` on Ray's v4 test calls in diag logs is 3.2 / 2.9 / 2.5 words a second, which is 192 / 174 / 150 wpm. That figure is counted over all her talk time, including pauses, so it is not comparable with the human number. `pace_wpm` is.
- **Live `pace_wpm`:** none yet. It starts once this branch is released (it needs her TTS audio).
- **Diag `sarahvoice-l1`:** queued at 20:27 UTC, no result when this was written.
- **Diag `0sarahvoice-l5`:** real test calls #10-#20 on v4, old `words_per_s` 2.4-3.8, median ~2.95, which is about 177 wpm counted over all her audio, silences included. That is close to people. Pitch spread is 8.1-9.6 semitones, lively. `pace_wpm` and `sentence_gap_ms_median` were still empty: call #20 came before release 0043. The model's own lines held no '@' address; the close says it in words. One question had no '?': #18 "so it's you who looks after contractors.", a check-back statement, which the new rule correctly leaves alone. No transform errors in the voice-agent log.
- **Brand:** heard right 38% on Grace (13 mentions, 7 Grace robot calls #11-#16, diag 0lat-c / sarahflow-1 / sarahstyle-r1) vs 81% on Piper's two-word form (316 mentions). Script: /home/claude/scripts/sarahvoice/brand_heard.py.

## Tests
- `tests/test_sarahvoice.py` (45 tests): 33 fail on main 9e6c49ee. The 12 that pass on main are the "nothing changes" pins. The lesson 5 tests also fail on release 0043.
- Also run, all green (391 passed): test_humanb_voice, test_pronounce, test_emotion_voice, test_credits, test_humand_erica, test_b4_voice_briefed, test_loopback, test_hearing10_live.

## OPEN DECISIONS (for Ray, via the lead)
1. **`voice.brand_respell: robot -> true`?** "Const Fix" (two words) on real calls too. First check it on a few Grace robot runs: brand heard right on `--call` "on the line" lines, or run brand_heard.py over new diag logs. Don't spend ElevenLabs characters before UK midnight (7444/8000 today).
2. **Delivery settings: nothing changed.** On v4 Text to Dialogue only `stability` (0.4 now; ElevenLabs' reference points are 0 / 0.5 / 1) and `clone_strength` are read. `elevenlabs_similarity`, `elevenlabs_style` and `elevenlabs_speed` do nothing on v4; they only reach the Flash backup. So her pace can only be steered by punctuation on v4. A stability A/B (0.4 vs 0.5) belongs behind a 'robot' switch once `pace_wpm` / `pitch_st_median` come in from released calls.

## For the lead
- Release 0043 has lessons 1-4 (f8a9a82c). Still to merge: the head of `wip/sarahvoice`, which adds lesson 5, the web-path "slash" fix, the "Should you need ..." fix and these notes. After release: `sql: SELECT id, json_extract(metrics,'$.pace_wpm'), json_extract(metrics,'$.pauses_per_100w'), json_extract(metrics,'$.sentence_gap_ms_median') FROM voice_calls ORDER BY id DESC LIMIT 10`. If the gap between sentences is well over 0.3 s, the next delivery lesson is to trim each sentence's leading / trailing silence on robot calls first. The other route is to send one reply's sentences in one TTD context, so prosody carries across them; that is TIMING / INTERRUPT's speak path, so ask them first. On robot calls these show in `--call`.
- **Things outside my lane I saw:**
  - LOOPBACK6's Piper respelling (`loopback.piper_respell`) already used "Const Fix". Lesson 4 brings Grace in line with it.
