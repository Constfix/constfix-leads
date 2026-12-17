"""Call-bench shim (no PyPI in the build sandbox): the names pipecat's FastAPI websocket transport imports. The bench
hands the transport its own fake Asterisk peer; no server runs."""


class WebSocket:  # annotation only
    pass


class FastAPI:
    def __init__(self, *a, **k):
        raise RuntimeError("fastapi shim: no web server in the call bench")
