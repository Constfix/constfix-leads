"""Local bench shim (pip blocked): names only; any request raises (the call bench is offline)."""


class ClientError(Exception): pass
class ClientResponseError(ClientError): pass
class ClientConnectionError(ClientError): pass
class WSServerHandshakeError(ClientError): pass


class ClientTimeout:
    def __init__(self, *a, **k): pass


class ClientSession:
    def __init__(self, *a, **k): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *e): return False
    async def close(self): pass
    def _no(self, *a, **k): raise ClientConnectionError("aiohttp shim: no network in the call bench")
    get = post = ws_connect = request = _no


class WSMsgType:
    TEXT, BINARY, CLOSE, CLOSED, ERROR = 1, 2, 8, 257, 258
