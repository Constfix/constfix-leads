"""Call-bench shim: starlette.websockets names used by pipecat's FastAPI websocket transport."""
import enum


class WebSocketState(enum.Enum):
    CONNECTING = 0
    CONNECTED = 1
    DISCONNECTED = 2
    RESPONSE = 3


class WebSocketDisconnect(Exception):
    def __init__(self, code: int = 1000, reason: str | None = None):
        super().__init__(code, reason)
        self.code, self.reason = code, reason
