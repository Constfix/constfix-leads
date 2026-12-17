"""How a call is placed (B4, 16 Dec; research R1 rounds 11-12). Pluggable: limits voice.transport.

  'sip' (PRIMARY, Ray's existing switchboard number and minutes): an Asterisk container (docker-compose profile
        'voice', OFF by default) registers with Ray's provider like a desk phone. The dialer queues the call; the
        voice-agent container asks Asterisk's REST interface (ARI, 127.0.0.1 only) to originate it into the dialplan
        context 'constfix-ai', which runs answering-machine detection and hands the audio to the agent (agent.py:
        Pipecat with faster-whisper speech-to-text, Claude Haiku through session.py, Piper UK-English speech). One
        call at a time.
        Needs (env / Ray's Settings page secrets, never git / logs / prompts): SIP_SERVER, SIP_USER, SIP_PASSWORD,
        SIP_CALLER_ID (one of Ray's own numbers, never 020 8144 8113), ASTERISK_ARI_PASSWORD; optional SIP_TRANSPORT
        (udp | tcp) and SIP_DIAL_FORMAT (e164 | national | intl00). Provider-agnostic: a UK switchboard, or a trial
        trunk such as a Telnyx credential connection (sip.telnyx.com, digest auth, UDP or TCP, caller ID = the
        Telnyx number; outbound voice profile + allowed destination country ticked in their portal).
  'twilio' (FALLBACK): Twilio's REST API places the call; Twilio fetches TwiML from relay.py (voicemail or
        ConversationRelay over a WebSocket to relay.py). Needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM (a
        number Ray owns / a verified caller ID) and limits voice.public_url (https, the relay behind Caddy).

Both: ready() says what is missing (None = ready); place() returns the provider's reference for the call or raises
TransportError. The number goes only into the request to the provider, never into a log line or event.
"""
from __future__ import annotations

import os
from urllib.parse import quote

import httpx

from .session import MAX_CALL_S

NEVER_CALLER_ID = ("2081448113", "02081448113", "442081448113")     # Ray's rule: never 020 8144 8113


class TransportError(RuntimeError):
    pass


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _digits(s: str) -> str:
    return "".join(ch for ch in s or "" if ch.isdigit())


HEARTBEAT_KEY = "voice_agent_seen"     # the voice-agent container writes this every 30 s while it runs
HEARTBEAT_MAX_S = 120
ARI_URL = "http://127.0.0.1:18088/ari"  # Asterisk's REST interface: host network, loopback only


class SipTransport:
    """Ray's switchboard line through Asterisk. The leadbot container only queues the call (state 'dialing',
    provider_ref 'queued'); the voice-agent container - on the host network next to Asterisk - places it through
    Asterisk's REST interface on 127.0.0.1 (ari_originate) and carries the audio. So the bot's container never needs a
    route to Asterisk, and nothing is queued unless the agent is alive (its heartbeat)."""
    name = "sip"
    KEYS = ("SIP_SERVER", "SIP_USER", "SIP_PASSWORD", "SIP_CALLER_ID", "ASTERISK_ARI_PASSWORD")

    def __init__(self, ctx, http: httpx.Client | None = None):
        self.ctx = ctx

    def ready(self) -> str | None:
        missing = [k for k in self.KEYS if not _env(k)]
        if missing:
            return "SIP line not set up (" + ", ".join(missing) + " missing)"
        if _digits(_env("SIP_CALLER_ID")).lstrip("0").removeprefix("44") in ("2081448113",):
            return "caller ID 020 8144 8113 is never used"
        seen = self.ctx.db.kv_get(HEARTBEAT_KEY)
        try:
            from datetime import datetime, timezone
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(seen)).total_seconds() if seen else None
        except ValueError:
            age = None
        if age is None or age > HEARTBEAT_MAX_S:
            return "the voice-agent / Asterisk containers are not running (compose profile 'voice')"
        return None

    def place(self, number: str, token: str) -> str:
        why = self.ready()
        if why:
            raise TransportError(why)
        return "queued"                                  # the voice-agent dials it (agent.dial_queued)


def dial_string(e164: str, fmt: str | None = None) -> str:
    """How the provider wants the number dialled (env SIP_DIAL_FORMAT, default e164): 'e164' '+44 7...' (Telnyx and most
    trunks), 'national' '07...' (some UK switchboards, UK numbers only), 'intl00' '0044 7...'."""
    f = (fmt or _env("SIP_DIAL_FORMAT") or "e164").lower()
    digits = _digits(e164)
    if f == "national" and e164.startswith("+44"):
        return "0" + digits[2:]
    if f == "intl00":
        return "00" + digits
    return "+" + digits


def e164_caller(v: str) -> str:
    """TC1 17 Dec: the caller ID as +E.164 with no spaces ('+44 20 3290 8568' -> '+442032908568'; 00.. -> +..;
    a UK 0... -> +44...). Telnyx refuses anything else (403 D35)."""
    s = "".join(ch for ch in v or "" if ch.isdigit() or ch == "+")
    if s.startswith("+"):
        return "+" + s[1:].replace("+", "")
    if s.startswith("00"):
        return "+" + s[2:]
    if s.startswith("0"):
        return "+44" + s[1:]
    return "+" + s if s else ""


def ari_originate(number: str, token: str, http: httpx.Client | None = None, ari: str = ARI_URL) -> str:
    """Asterisk places the call on Ray's line into the dialplan context 'constfix-ai' (answering-machine detection,
    then the audio to the agent with CALL_TOKEN). Runs in the voice-agent container. -> Asterisk's channel id."""
    caller = _env("SIP_CALLER_ID")
    if not caller or _digits(caller).lstrip("0").removeprefix("44") == "2081448113":
        raise TransportError("no caller ID (or 020 8144 8113, never used)")
    http = http or httpx.Client(timeout=20)
    params = {"endpoint": f"PJSIP/{dial_string(number)}@switchboard", "context": "constfix-ai", "extension": "s",
              "priority": "1", "callerId": e164_caller(caller), "timeout": "35"}
    try:
        r = http.post(f"{ari.rstrip('/')}/channels", params=params, json={"variables": {"CALL_TOKEN": token}},
                      auth=("constfix", _env("ASTERISK_ARI_PASSWORD")))
    except httpx.HTTPError as e:
        raise TransportError(f"Asterisk not reachable ({type(e).__name__})") from None
    if r.status_code not in (200, 201):
        raise TransportError(f"Asterisk refused the call (HTTP {r.status_code})")
    try:
        return str((r.json() or {}).get("id") or "")
    except ValueError:
        return ""


def ari_channel_state(channel_id: str, http: httpx.Client | None = None, ari: str = ARI_URL) -> str | None:
    """TC1 17 Dec: the line's channel as Asterisk sees it now: its state ('Down', 'Ring', 'Ringing', 'Up' ...), None
    when Asterisk no longer has it (the call ended), '' when Asterisk can't be asked (leave the call alone)."""
    http = http or httpx.Client(timeout=5)
    try:
        r = http.get(f"{ari.rstrip('/')}/channels/{channel_id}", auth=("constfix", _env("ASTERISK_ARI_PASSWORD")))
    except httpx.HTTPError:
        return ""
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        return ""
    try:
        return str((r.json() or {}).get("state") or "?")
    except ValueError:
        return ""


class TwilioTransport:
    name = "twilio"
    KEYS = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM")
    API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"

    def __init__(self, ctx, http: httpx.Client | None = None):
        self.ctx = ctx
        self.http = http
        self.public = str(ctx.limits.get("voice", "public_url", default="") or "").rstrip("/")

    def ready(self) -> str | None:
        missing = [k for k in self.KEYS if not _env(k)]
        if missing:
            return "Twilio not set up (" + ", ".join(missing) + " missing)"
        if not self.public.startswith("https://"):
            return "limits voice.public_url (https address of the relay) not set"
        if _digits(_env("TWILIO_FROM")).lstrip("0").removeprefix("44") in ("2081448113",):
            return "caller ID 020 8144 8113 is never used"
        return None

    def place(self, number: str, token: str) -> str:
        why = self.ready()
        if why:
            raise TransportError(why)
        http = self.http or httpx.Client(timeout=20)
        record = bool(self.ctx.limits.get("voice", "record", default=False))
        data = {"To": number, "From": _env("TWILIO_FROM"),
                "Url": f"{self.public}/voice/answer?t={quote(token)}", "Method": "POST",
                "StatusCallback": f"{self.public}/voice/status?t={quote(token)}", "StatusCallbackMethod": "POST",
                "StatusCallbackEvent": "completed", "MachineDetection": "DetectMessageEnd", "Timeout": "30",
                "TimeLimit": str(MAX_CALL_S),            # lead 16 Dec: 5 minutes at most, cut by Twilio itself
                "Record": "true" if record else "false"}
        try:
            r = http.post(self.API.format(sid=_env("TWILIO_ACCOUNT_SID")), data=data,
                          auth=(_env("TWILIO_ACCOUNT_SID"), _env("TWILIO_AUTH_TOKEN")))
        except httpx.HTTPError as e:
            raise TransportError(f"Twilio not reachable ({type(e).__name__})") from None
        if r.status_code not in (200, 201):
            raise TransportError(f"Twilio refused the call (HTTP {r.status_code})")
        try:
            return str((r.json() or {}).get("sid") or "")
        except ValueError:
            return ""


def transport_for(ctx, http: httpx.Client | None = None):
    kind = str(ctx.limits.get("voice", "transport", default="sip") or "sip").lower()
    return TwilioTransport(ctx, http) if kind == "twilio" else SipTransport(ctx, http)
