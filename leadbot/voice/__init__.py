"""AI phone calls to firms that agreed to hear from ConstFix (B4, 16 Dec). BUILT OFF.

Ray (16 Dec 20:46 Tbilisi): 159 block-management firms consented to AI calls FROM CONSTFIX; he keeps the agreements
himself. Research: /home/claude/research/R1-calls-round11.md (PECR reg 19 - automated calls only with the subscriber's
specific prior consent to calls from us; say it is an AI; never withhold the caller ID; opt-out acted on at once).

  consent.py  the call_consent table (number, company, who to ask, consent source, imported / withdrawn) and the
              upload Ray makes in the Mini App Settings (xlsx / csv). Numbers live ONLY in the live database: never in
              git, logs, events or prompts. Mobiles (07...) are 'held' (Ray's personal-numbers rule) until Ray marks
              them company lines in the app.
  script.py   Ray's 23:19 script (a contractors-list call; APPROVED by Ray 23:23, pinned by APPROVED_SHA): his
              opening where the firm's whole team was told the caller (Sarah) is an automated assistant (consent
              team_briefed, only from Ray), else 'ConstFix's virtual assistant'; the line for an answerer who doesn't
              know ConstFix / Sarah; the contractors' email check (company / role address; free-mail never); the
              close with sales@ + the office address (PECR reg 24) and the opt-out offer; voicemail; Sarah's persona
              and the facts she may use (approved bot copy only); the output filter (no prices, no times / dates, no
              booking, no gas, no fire-door certification, no clients, never a claim to be a person, a personal life
              or a human job title); opt-out words.
  session.py  one conversation (transport-free): the assistant's turns through Claude (a cheap model), the filter,
              opt-out -> polite end + do-not-call at once.
  calls.py    the dialer: every gate, the call window, attempts, one call at a time; `--report`;
              `--test-calls N` (only rows Ray marked 'test', e.g. his own phone: hear it, measure the pause).
  transports.py  pluggable line (limits voice.transport): 'sip' PRIMARY = Ray's switchboard number and minutes
              through a self-hosted Asterisk (registers like a desk phone) + the voice-agent; 'twilio' FALLBACK.
  agent.py    SIP side: dials the queued call through Asterisk (127.0.0.1) and runs Pipecat (Silero VAD,
              faster-whisper on CPU, session.py with Claude Haiku, Piper en_GB) - docker-compose profile 'voice'.
  relay.py    Twilio side: TwiML answer (voicemail or ConversationRelay), status callbacks (signature checked), the
              ConversationRelay WebSocket (stdlib, no new package) - profile 'voice-twilio'.
  handoff.py  after a call: summary + transcript to sales@ and a Telegram alert (leadbot's own job).
  firmbrief.py  FIRM-BRIEF 17 Dec: a <= 80-word brief per call-list firm from our own data (type, areas, size in
              words, what its own site offers, supplier page / portal, our history, the angle) for Sarah's prompt;
              job firm_briefs (weekly refresh, one polite read of a thin firm's own home / about page).

OFF until ALL of: limits voice.enabled true, voice.monthly_cap_gbp > 0, the line's keys on Ray's Settings page
(SIP_* + ASTERISK_ARI_PASSWORD, or TWILIO_*), the compose profile started by a person, and script.wording_approved()
True (Ray's approval of the wording). Deploy files: deploy/voice/ (Asterisk config templates, the agent's Dockerfile).
"""
