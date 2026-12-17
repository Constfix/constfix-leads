"""Twilio FALLBACK transport: the small public service Twilio talks to (B4, 16 Dec). Standard library only (no new
package): an HTTP server with three paths, each tied to one voice_calls row by its random token (?t=...):

  POST /voice/answer  Twilio asks what to do when the call connects (answering-machine detection result in
                      AnsweredBy): a machine gets the voicemail (name + reason + callback number only) and the call
                      ends; a person gets <Connect><ConversationRelay> to our WebSocket, opening with the draft line.
  POST /voice/status  the call ended: duration / status recorded (no answer, busy ...).
  GET  /voice/relay   ConversationRelay's WebSocket: Twilio sends what the caller said as text ({"type": "prompt"}),
                      session.CallSession decides the reply (opt-out, script filter), we send {"type": "text"} and
                      {"type": "end"} to hang up.
Every HTTP request must carry a valid X-Twilio-Signature (HMAC-SHA1 with TWILIO_AUTH_TOKEN); the WebSocket must carry
a live call token. Nothing works without TWILIO_AUTH_TOKEN. Runs as `python -m leadbot.voice.relay` (compose profile
'voice-twilio', OFF), behind Caddy at limits voice.public_url (https).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape, quoteattr

from . import script

log = logging.getLogger("leadbot.voice.relay")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 64 * 1024


# ---------------------------------------------------------------- Twilio's request signature
def twilio_signature(token: str, url: str, params: dict) -> str:
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def signature_ok(token: str | None, url: str, params: dict, given: str | None) -> bool:
    if not token or not given:
        return False
    return hmac.compare_digest(twilio_signature(token, url, params), given)


# ---------------------------------------------------------------- TwiML
def twiml_voicemail(text: str | None = None) -> str:
    return f"<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response><Say language=\"en-GB\">" \
           f"{escape(text or script.VOICEMAIL)}</Say><Hangup/></Response>"


def twiml_relay(ws_url: str, greeting: str | None = None, tts_provider: str | None = None,
                voice: str | None = None) -> str:
    """ConversationRelay: Twilio does speech-to-text and text-to-speech; we stream text. interruptible = barge-in
    (the caller talks over Sarah: Twilio stops her speech and sends 'interrupt'). The voice: limits voice.twilio_voice
    (the most natural British female voice there, Amazon Polly 'Amy' generative - check it on the first test call)."""
    greeting = greeting or script.opening(False)
    tts = (f" ttsProvider={quoteattr(tts_provider)}" if tts_provider else "") + \
        (f" voice={quoteattr(voice)}" if voice else "")
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response><Connect><ConversationRelay "
            f"url={quoteattr(ws_url)} welcomeGreeting={quoteattr(greeting)} language=\"en-GB\"{tts} "
            "interruptible=\"true\" dtmfDetection=\"false\"/></Connect></Response>")


def is_machine(answered_by: str | None) -> bool:
    return str(answered_by or "").startswith(("machine", "fax"))


# ---------------------------------------------------------------- WebSocket (RFC 6455, the little we need)
def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def ws_frame(text: str) -> bytes:
    """One unmasked text frame (server -> client)."""
    data = text.encode()
    n = len(data)
    head = bytes([0x81]) + (bytes([n]) if n < 126 else (bytes([126]) + struct.pack(">H", n) if n < 65536
                                                         else bytes([127]) + struct.pack(">Q", n)))
    return head + data


def ws_read(rfile) -> tuple[int, bytes] | None:
    """(opcode, payload) of the next frame, None at end of stream. Client frames are masked."""
    head = rfile.read(2)
    if len(head) < 2:
        return None
    op, n = head[0] & 0x0F, head[1] & 0x7F
    masked = head[1] & 0x80
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    if n > MAX_FRAME:
        return None
    mask = rfile.read(4) if masked else b""
    data = rfile.read(n)
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return op, data


# ---------------------------------------------------------------- the calls
def _call_by_token(ctx, token: str):
    if not token or len(token) > 64:
        return None
    return ctx.db.one("SELECT * FROM voice_calls WHERE token=?", (token,))


def answer(ctx, token: str, params: dict, public_url: str) -> tuple[int, str]:
    call = _call_by_token(ctx, token)
    if call is None or call["state"] not in ("dialing", "in_call"):
        return 404, "<Response><Hangup/></Response>"
    ctx.db.execute("UPDATE voice_calls SET answered_by=? WHERE id=?", (str(params.get("AnsweredBy") or "")[:30],
                                                                       call["id"]))
    from .session import CallSession
    if is_machine(params.get("AnsweredBy")):
        return 200, twiml_voicemail(CallSession(ctx, call["id"]).voicemail())
    ws = public_url.replace("https://", "wss://", 1).rstrip("/") + f"/voice/relay?t={token}"
    from .calls import cfg as voice_cfg
    from .naturalness import settings
    nat = settings(voice_cfg(ctx))
    return 200, twiml_relay(ws, CallSession(ctx, call["id"]).opening(), nat["twilio_tts_provider"],
                            nat["twilio_voice"])


def status(ctx, token: str, params: dict) -> None:
    call = _call_by_token(ctx, token)
    if call is None:
        return
    st = str(params.get("CallStatus") or "")
    try:
        dur = int(params.get("CallDuration") or 0)
    except ValueError:
        dur = 0
    outcome = {"no-answer": "no_answer", "busy": "no_answer", "failed": "failed", "canceled": "no_answer"}.get(st)
    ctx.db.execute("UPDATE voice_calls SET duration_s=?, state='done', ended_at=COALESCE(ended_at, datetime('now')), "
                   "outcome=COALESCE(outcome, ?, CASE WHEN transcript LIKE '%\"them\"%' THEN 'talked' "
                   "ELSE 'no_conversation' END) WHERE id=?", (dur, outcome, call["id"]))


def converse(ctx, token: str, rfile, wfile, llm=None, sock=None, tick_s: float = 1.0, rng=None) -> None:
    """One ConversationRelay WebSocket. A reader thread puts Twilio's messages on a queue; this loop answers them:
      - 'prompt' (the caller's words) -> the reply STREAMED sentence by sentence (text tokens, last=false; Twilio
        starts speaking the first sentence at once), sometimes after a short filler ('Right.');
      - 'interrupt' (barge-in: Twilio already stopped Sarah's speech) -> no more sentences of that reply are sent,
        the turn is noted (session.interrupted);
      - nothing for tick_s -> session.tick() (5-minute cap; 'Goodbye.' after 15 s of silence following the close).
    Per-turn latency (words heard -> first words sent) goes to voice_calls.metrics (and an event on test calls)."""
    import queue
    import threading

    from .calls import cfg as voice_cfg
    from .naturalness import FillerPolicy, Latency, settings
    from .session import CallSession
    call = _call_by_token(ctx, token)
    if call is None or call["state"] not in ("dialing", "in_call"):
        return
    s = CallSession(ctx, call["id"], llm=llm)
    nat = settings(voice_cfg(ctx))
    fillers, lat = FillerPolicy(float(nat["fillers"]), rng), Latency()
    lock, inbox = threading.Lock(), queue.Queue()

    def send(obj: dict) -> None:
        with lock:
            wfile.write(ws_frame(json.dumps(obj)))
            wfile.flush()

    def reader() -> None:
        try:
            while True:
                fr = ws_read(rfile)
                if fr is None or fr[0] == 0x8:          # closed
                    break
                if fr[0] == 0x9:                         # ping -> pong
                    with lock:
                        wfile.write(bytes([0x8A, len(fr[1])]) + fr[1])
                        wfile.flush()
                    continue
                if fr[0] != 0x1:
                    continue
                try:
                    inbox.put(json.loads(fr[1].decode("utf-8", "replace")))
                except ValueError:
                    continue
        except (OSError, ValueError):
            pass
        inbox.put(None)

    def barge_in() -> bool:
        """An 'interrupt' waiting on the queue (other messages stay queued, in order)."""
        keep, hit = [], False
        while True:
            try:
                m = inbox.get_nowait()
            except queue.Empty:
                break
            if isinstance(m, dict) and m.get("type") == "interrupt" and not hit:
                hit = True
                s.interrupted(m.get("utteranceUntilInterrupt"))
            else:
                keep.append(m)
        for m in keep:
            inbox.put(m)
        return hit

    threading.Thread(target=reader, daemon=True).start()
    try:
        while not s.done:
            try:
                msg = inbox.get(timeout=tick_s)
            except queue.Empty:
                got = s.tick()
                if got:
                    text, end = got
                    if text:
                        send({"type": "text", "token": text, "last": True})
                    if end:
                        send({"type": "end", "handoffData": json.dumps({"outcome": s.outcome})})
                        break
                continue
            if msg is None:                              # the line closed
                break
            if msg.get("type") == "interrupt":
                s.interrupted(msg.get("utteranceUntilInterrupt"))
                continue
            if msg.get("type") != "prompt" or not msg.get("last", True):
                continue
            lat.heard()
            gen = s.hear_stream(str(msg.get("voicePrompt") or ""), filler=fillers.pick(s.turns + 1))
            end = cut = False
            for chunk, stop in gen:
                if not (end or stop) and barge_in():     # checked before every sentence goes out
                    cut = True
                    s.unsent = True                      # this sentence was never sent
                    gen.close()                          # the rest of this reply is never sent
                    s.interrupted()
                    break
                if chunk and "[" in chunk:               # STYLE 17 Dec: emotion tags are for ElevenLabs v4 only -
                    from .naturalness import strip_tags  # Twilio's voice would read '[warmly]' out
                    chunk = strip_tags(chunk)
                if chunk:
                    lat.first_words()
                    send({"type": "text", "token": chunk + " ", "last": False})
                end = end or stop
            send({"type": "text", "token": "", "last": True})
            lat.turn_done()
            if end and not cut:
                send({"type": "end", "handoffData": json.dumps({"outcome": s.outcome})})
                break
    except OSError:
        pass
    finally:
        s.hung_up()
        s.add_metrics(lat.summary(int(nat["first_audio_target_ms"])))
        if sock is not None:
            try:
                import socket as _socket
                sock.shutdown(_socket.SHUT_RD)           # the reader thread stops
            except OSError:
                pass
        try:
            wfile.flush()
        except OSError:
            pass


def make_handler(ctx, llm=None):
    auth = os.environ.get("TWILIO_AUTH_TOKEN") or ""

    class Handler(BaseHTTPRequestHandler):
        server_version = "ConstFixVoice"
        sys_version = ""
        timeout = 600

        def log_message(self, fmt, *args):            # the path only: never the query (token) or a number
            log.info("%s %s", self.command, self.path.split("?")[0][:40])

        def _send(self, code: int, body: str, ctype: str = "text/xml") -> None:
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _public(self) -> str:
            return str(ctx.limits.get("voice", "public_url", default="") or "").rstrip("/")

        def do_POST(self):
            u = urlsplit(self.path)
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 20000)
            except ValueError:
                n = 0
            params = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
            url = self._public() + self.path
            if not signature_ok(auth, url, params, self.headers.get("X-Twilio-Signature")):
                return self._send(403, "<Response/>")
            token = (parse_qs(u.query).get("t") or [""])[0]
            if u.path == "/voice/answer":
                code, body = answer(ctx, token, params, self._public())
                return self._send(code, body)
            if u.path == "/voice/status":
                status(ctx, token, params)
                return self._send(200, "<Response/>")
            return self._send(404, "<Response/>")

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/healthz":
                return self._send(200, "ok", "text/plain")
            token = (parse_qs(u.query).get("t") or [""])[0]
            key = self.headers.get("Sec-WebSocket-Key")
            call = _call_by_token(ctx, token) if u.path == "/voice/relay" else None
            if not auth or not key or call is None or "websocket" not in (self.headers.get("Upgrade") or "").lower():
                return self._send(404, "not found", "text/plain")
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", ws_accept(key))
            self.end_headers()
            self.wfile.flush()
            converse(ctx, token, self.rfile, self.wfile, llm, sock=self.connection)
            self.close_connection = True

    return Handler


def serve(ctx, port: int = 8096, llm=None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("0.0.0.0", port), make_handler(ctx, llm))


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    from ..context import build_context
    ctx = build_context()
    from .calls import ensure
    ensure(ctx.db)
    if not os.environ.get("TWILIO_AUTH_TOKEN"):
        log.warning("TWILIO_AUTH_TOKEN not set: every request is refused")
    srv = serve(ctx, int(ctx.limits.get("voice", "relay_port", default=8096) or 8096))
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
