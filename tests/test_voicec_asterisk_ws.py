"""VOICE-C 17 Dec: Asterisk's chan_websocket <-> the agent's WebSocket server, end to end on the real stack
(FastAPI + uvicorn + websockets, as in deploy/voice/Dockerfile.agent), byte for byte as Asterisk 22 talks.

Ray's 12:54 / 12:56 test calls were answered, then Asterisk's Dial(WebSocket/constfix-agent) failed with 'Invalid
response code' (res_websocket_client: an HTTP status other than 101/400/401/404) and hung up. These tests replay
Asterisk's exact upgrade request (res/res_http_websocket.c websocket_client_handshake) and check what our server
answers, how fast, and that the first MEDIA_START reaches the call with its token / amd."""
import asyncio
import base64
import hashlib
import os
import socket
import struct
import threading
import time

import pytest

from leadbot.voice import agent

try:                                                     # CI installs them (tests.yml); the bot image has them
    import fastapi  # noqa: F401
    import uvicorn
    import websockets  # noqa: F401
    STACK = True
except ImportError:                                      # a local run without them: only the protocol test runs
    uvicorn = None
    STACK = False
needs_stack = pytest.mark.skipif(not STACK, reason="fastapi / uvicorn / websockets not installed")

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeTransport:
    """Stands in for pipecat_asterisk.AsteriskWebsocketTransport: built per connection from the accepted socket."""
    def __init__(self, websocket=None, **kw):
        self.websocket = websocket


class Server:
    """Our real asterisk_app on uvicorn in a thread; optionally a 'dialler' that blocks the event loop."""
    def __init__(self, block_loop_s: float = 0.0, offload: bool = False):
        self.port = _free_port()
        self.calls, self.texts = [], []
        self.block_loop_s, self.offload = block_loop_s, offload

        async def on_call(transport, params):
            self.calls.append(params)
            try:
                msg = await asyncio.wait_for(transport.websocket.receive_text(), 5)
                self.texts.append(msg)
            except Exception as e:                       # noqa: BLE001
                self.texts.append(f"error:{type(e).__name__}")

        app = agent.asterisk_app(FakeTransport, on_call)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning",
                                                    access_log=False))

        async def dialler():                             # the agent's dialler loop: blocking work every round
            while not self.server.should_exit:
                if self.block_loop_s:
                    if self.offload:
                        await asyncio.to_thread(time.sleep, self.block_loop_s)
                    else:
                        time.sleep(self.block_loop_s)    # what the dialler's database / Asterisk calls used to do
                await asyncio.sleep(0.05)

        async def main():
            await asyncio.gather(self.server.serve(), dialler())

        self.thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started and time.time() < deadline:
            time.sleep(0.02)
        assert self.server.started, "uvicorn did not start"
        return self

    def __exit__(self, *a):
        self.server.should_exit = True
        self.thread.join(10)


def asterisk_upgrade(port: int, query: str = "token=tok_ABC-123&amd=MACHINE", protocols: str = "media",
                     timeout: float = 1.0):
    """Asterisk 22 websocket_client_handshake, byte for byte (protocols from websocket_client.conf, v() params with
    ',' turned into '&'). -> (socket, status line, headers dict, seconds to the status line)."""
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET /asterisk?{query} HTTP/1.1\r\n"
           f"Sec-WebSocket-Version: 13\r\n"
           f"Upgrade: websocket\r\n"
           f"Connection: Upgrade\r\n"
           f"Host: 127.0.0.1:{port}\r\n"
           + (f"Sec-WebSocket-Protocol: {protocols}\r\n" if protocols else "")
           + f"Sec-WebSocket-Key: {key}\r\n\r\n")
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    t0 = time.monotonic()
    s.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    took = time.monotonic() - t0
    head, _, rest = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for ln in lines[1:]:
        k, _, v = ln.partition(":")
        headers[k.strip().lower()] = v.strip()
    expect = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    return s, lines[0], headers, took, expect, rest


def ws_text_frame(text: str) -> bytes:
    """A masked client TEXT frame (Asterisk is the client, so it masks)."""
    data = text.encode()
    mask = os.urandom(4)
    head = bytes([0x81])
    n = len(data)
    head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


MEDIA_START = ("MEDIA_START connection_id:1f2e channel:WebSocket/constfix-agent/0x7a0a "
               "channel_id:1797497415.2 format:slin16 optimal_frame_size:640 ptime:20 channel_variables:")


@needs_stack
def test_asterisks_upgrade_gets_101_with_media_quickly():
    with Server() as srv:
        s, status, headers, took, expect, _ = asterisk_upgrade(srv.port)
        s.close()
    assert status.startswith("HTTP/1.1 101"), status                     # Asterisk: anything else fails the Dial
    assert headers.get("upgrade", "").lower() == "websocket"
    assert "upgrade" in headers.get("connection", "").lower()
    assert headers.get("sec-websocket-accept") == expect
    assert headers.get("sec-websocket-protocol") == "media"               # must be one Asterisk offered
    assert "sec-websocket-extensions" not in headers                      # Asterisk refuses any extension
    assert took < 0.5, took                                               # Asterisk waits connection_timeout * 2


@needs_stack
def test_the_call_gets_its_token_amd_and_the_first_media_start():
    with Server() as srv:
        s, status, *_ = asterisk_upgrade(srv.port)
        assert status.startswith("HTTP/1.1 101"), status
        s.sendall(ws_text_frame(MEDIA_START))
        deadline = time.time() + 5
        while not srv.texts and time.time() < deadline:
            time.sleep(0.02)
        s.close()
    assert srv.calls == [{"token": "tok_ABC-123", "amd": "MACHINE"}]
    assert srv.texts and srv.texts[0].startswith("MEDIA_START")


@needs_stack
def test_no_subprotocol_offered_is_still_accepted():
    with Server() as srv:
        s, status, headers, *_ = asterisk_upgrade(srv.port, protocols="")
        s.close()
    assert status.startswith("HTTP/1.1 101"), status
    assert "sec-websocket-protocol" not in headers


@needs_stack
def test_a_blocked_event_loop_misses_asterisks_handshake_window_and_offloading_fixes_it():
    """TC1c: blocking work on the agent's event loop delays the 101 past Asterisk's window (500 ms config was
    1 s with the doubling); the same work in a thread does not."""
    with Server(block_loop_s=1.5) as srv:
        time.sleep(0.2)
        try:
            s, status, headers, took, *_ = asterisk_upgrade(srv.port, timeout=5)
            s.close()
        except OSError:
            took = 99
    assert took > 1.0
    with Server(block_loop_s=1.5, offload=True) as srv:
        time.sleep(0.2)
        s, status, headers, took, *_ = asterisk_upgrade(srv.port, timeout=5)
        s.close()
    assert status.startswith("HTTP/1.1 101") and took < 0.5, (status, took)


def test_protocol_helpers_match_asterisk():
    assert agent.ASTERISK_PATH == "/asterisk" and agent.pick_subprotocol("media") == "media"
    assert agent.pick_subprotocol(None) is None and agent.pick_subprotocol("json, media") == "media"
    assert agent.call_params({"token": "tok_ABC-123", "amd": "MACHINE"}) == {"token": "tok_ABC-123",
                                                                            "amd": "MACHINE"}
