# Sarah on ElevenLabs Agents (ElevenAgents)? Study, 17 Dec 2026 (AGENTS-PLAN)

Research and design only. Nothing here is built. Ray decides.

## Recommendation: LATER, as a pilot on the test phone only

- **Run it after** this week's current-stack upgrades, all using the same ElevenLabs Creator plan:
  - Grace via the paid plan;
  - Eleven v4 Turbo with emotion tags via the Text to Dialogue websocket (V4-TTD);
  - Scribe v2 Realtime speech-to-text (DEEPGRAM-STT/Scribe);
  - the turn-taking fixes already live.
- **Score both stacks** on test calls with the same 100-point rubric.
- **Migrate real calls only if** the Agents pilot beats the upgraded Pipecat stack by at least 15 points.
- **Expected gain from Agents alone: about +10–20 points,** mostly in turn-taking and interruptions (25 + 10 points of the rubric).
- **Voice and hearing are not reasons to move.** Their gain comes from the voice model and speech-to-text, which we can use in our own stack as well.

## 1. What the platform does better than our Pipecat stack

| Area | ElevenAgents | Our stack (release 1618) |
|---|---|---|
| End of turn | Turn-taking uses Scribe v2 Realtime signals "including emotional cues and speech patterns" and prosody, so a "yeah" can be read as either an acknowledgement or a lead-in ([expressive mode](https://elevenlabs.io/docs/eleven-agents/customization/voice/expressive-mode)). Turn eagerness: Eager / Normal / Patient ([conversation flow](https://elevenlabs.io/docs/eleven-agents/customization/conversation-flow)). | Silero VAD, 0.7 s of silence, plus our own barge-in rules |
| Speech-to-text | Scribe v2 Realtime "transcribes speech in 30-80ms", with a claimed best accuracy on poor audio and accents ([blog](https://elevenlabs.io/blog/scribe-v2-realtime-in-elevenlabs-agents)) | Whisper base.en on CPU: about 500 ms per 3 s of speech, and it mishears phone audio |
| Voice | Eleven v4 Turbo turns expressive mode on automatically, with a "median latency of ~100ms"; tags last about 4–5 words ([expressive mode](https://elevenlabs.io/docs/eleven-agents/customization/voice/expressive-mode)) | Flash over the TTS websocket. v4 needs the Text to Dialogue websocket (V4-TTD is building it) |
| Interruptions / fillers | Interruptions with "ignore terms" for short acknowledgements. A soft-timeout filler after 0.5–8 s when the LLM is slow. Speech starts once the LLM has "enough words and a comma" ([conversation flow](https://elevenlabs.io/docs/eleven-agents/customization/conversation-flow)) | Our ack clips at 1.2 s, hold line at 3 s, 0.55 s barge-in rule |

Not documented: "speculative turn-taking" by name, and whether expressive mode behaves the same with a custom LLM. Tags would come from our LLM's text either way.

## 2. Custom LLM: our server writes every reply

- ElevenAgents calls an OpenAI-compatible `/v1/chat/completions` (or `/v1/responses`) endpoint on our server. It must stream SSE (`text/event-stream`) ([custom LLM](https://elevenlabs.io/docs/eleven-agents/customization/llm/custom-llm)).
- Each turn's request carries `messages`, meaning the system prompt plus the history. Per-call data arrives in `elevenlabs_extra_body`, which is set per call as `custom_llm_extra_body` ([outbound call API](https://elevenlabs.io/docs/api-reference/sip-trunk/outbound-call)).
- **Safety stays in our code.** Our endpoint runs CallSession.hear(), the same code as today:
  - AI_DISCLOSURE / AI_TRUTH;
  - RECORDING_NO / NOTES_KEPT;
  - GAS_LINE;
  - opt-out → close + end;
  - check_reply on every sentence;
  - no prices, names or "Ray";
  - spoken();
  - emotion-tag policy.
- **Our endpoint streams only checked text.** The system prompt ElevenLabs holds would be a stub. Ours is applied server-side.
- **Ending the call:** our endpoint must emit the platform's `end_call` system tool as an OpenAI tool call when the session ends, at the point where `[END]` is today. Verify this on the pilot.
- **The opening:** set the agent's first message to empty, or override it per call, so our code says Ray's opening (classic or natural). Check that an empty first message waits for the callee's "hello". Otherwise, set the first message per call through `conversation_config_override`, built from our approved texts.
- **Latency cost:** one extra hop, from ElevenLabs to our VPS (Hostinger) to Anthropic and back. Estimate +100–300 ms to first token compared with their hosted LLMs; first audio is still about the same as or better than today, since Scribe saves about 400 ms over Whisper. The docs suggest streaming an early filler ending in "... " for slow LLMs ([custom LLM](https://elevenlabs.io/docs/eleven-agents/customization/llm/custom-llm)). We already have reaction + "um".
- **Endpoint needs:** a public HTTPS route behind Caddy, protected with a secret header plus IP allowlisting. The docs page doesn't describe auth for self-hosted servers, so this needs verifying.

## 3. Telephony with Telnyx

- **Telnyx side:** an FQDN SIP connection to `sip.rtc.elevenlabs.io`, signalling over TCP and RTP over UDP, an outbound voice profile (ours already allows the UK), and credentials for outbound calls ([Telnyx guide](https://elevenlabs.io/docs/eleven-agents/phone-numbers/telephony/telnyx)).
  - Ray's portal steps, about 20 minutes. The coordinator can do them in Chrome if Ray is signed in.
- **Outbound calls:** our dialler stays in charge of consent, the call window, caps, the do-not-call list and the test phone. Instead of an ARI originate, it calls `POST /v1/convai/sip-trunk/outbound-call` with:
  - `agent_id`, `agent_phone_number_id` and `to_number`;
  - `conversation_initiation_client_data`, holding `dynamic_variables` (firm, briefed), `custom_llm_extra_body` (our call token) and `conversation_config_override`;
  - optionally `async: true`.

  The response returns `conversation_id` and `sip_call_id` ([outbound call API](https://elevenlabs.io/docs/api-reference/sip-trunk/outbound-call)).
- **Caller ID:** the Telnyx number assigned to the ElevenLabs SIP connection. That's our outreach number; the info / old numbers are never used.
- **Answering machines:** there is no AMD on SIP trunk calls. The config only lists Twilio machine detection. Our words-based machine rule in hear() keeps working: voicemail OFF means a silent hang-up, through `end_call`.

## 4. Transcripts, webhooks and retention

- **Post-call webhook `post_call_transcription`:** carries the transcript, metadata (timing, cost, deletion settings), the analysis summary, and `conversation_initiation_client_data` with our variables. It's signed with HMAC (`ElevenLabs-Signature`) and must return 200 ([webhooks](https://elevenlabs.io/docs/eleven-agents/workflows/post-call-webhooks)).
  - We write it into voice_calls, matched by our token in the dynamic variables. The NDA scrub (who_role) and the quality and scoring code run on it as today.
- **The Erica benchmark changes:** the pitch-liveliness check needs Sarah's audio, which the platform's audio webhook only sends as a full MP3. Keep that webhook OFF; the "Send audio data" toggle is per agent. Reply gaps come from transcript timings instead.
- **Retention:** separate settings for transcripts and audio, 2 years by default, set in days via `platform_settings.privacy.retention_days` ([retention](https://elevenlabs.io/docs/eleven-agents/customization/privacy/retention)). Proposal: 30 days with audio saving off. Our own copy follows the 90-day policy in the GDPR note (sales_style 2.32).
- **Privacy notice:** caller audio would then be processed by ElevenLabs. Today ElevenLabs only gets Sarah's text. The notice must list ElevenLabs as a processor for call audio.

## 5. Cost on Creator

- **Agents plan:** Creator includes 275 minutes a month, with additional minutes at $0.08 and 10 concurrent calls. LLM and telephony are billed at cost on top ([pricing](https://elevenlabs.io/pricing/agents)). The page's table headers are ambiguous, so confirm in the dashboard.
- **A 2-minute call:**
  - inside the 275 included minutes, about 137 such calls a month: about $0 extra for the platform;
  - after that: about $0.16 for the platform, plus Haiku (under $0.01), plus Telnyx UK landline (about $0.01–0.02), for **about $0.18 (about 14p)**.
- **Today's stack:** about 3–5p a call (TTS credits, Haiku, Telnyx; Whisper is free). With Scribe, add about 1p.

## 6. Effort, migration plan, risks

**Effort: about 15–20 hours.**

| Piece | Hours |
|---|---|
| SSE `/v1/chat/completions` endpoint wrapping CallSession (opening, hear, tags, end_call tool) | 8 |
| Dialler transport `elevenagents` (API call, variables, async) | 3 |
| Webhook ingest (HMAC) → voice_calls, metrics mapping | 3 |
| Agent config as code (voice Grace, v4 Turbo, Scribe, Patient/Normal eagerness, interruptions, ignore terms, soft-timeout British filler, retention 30 d, audio off) | 2 |
| Telnyx FQDN connection plus test calls (Ray's portal) | 2 |
| Tests and pilot scoring | 2 |

**Plan:**
1. Finish current-stack upgrades, then score.
2. Build behind `voice.transport: sip | elevenagents` (default `sip`), for the test phone only.
3. Five pilot calls each on both stacks, same script (sales_style 2.35).
4. If Agents leads by at least 15 points, switch real calls; Asterisk and Pipecat stay as the instant fallback (one limits switch).

**Risks:**
- Platform behaviour we don't control: turn-taking, interruptions, filler phrases. The filler must be British and approved.
- Custom LLM plus expressive mode is undocumented.
- Auth for the self-hosted endpoint is undocumented, and the endpoint is exposed to the internet.
- Caller audio is now processed by a third party (privacy notice, retention).
- No AMD on SIP.
- Vendor lock-in and price changes; minutes beyond 275 cost extra.
- Erica pitch metrics lost unless audio is fetched.
- The Ofcom 2 s rule depends on the platform's first-message timing, which must be verified on the pilot.

## What Ray must decide

1. Whether to approve a test-phone-only pilot (about 15–20 h) after the current upgrades are scored.
2. Whether to accept that ElevenLabs processes caller audio (30-day retention, audio saving off) and to update the privacy notice.
3. The budget: the 275 included minutes, then about $0.08 a minute.
4. Whether to add the ElevenLabs FQDN connection in the Telnyx portal (about 20 minutes).
