class ClientConnection:  # never connected in the bench
    pass
async def connect(*a, **k):
    raise OSError("websockets shim: no network in the call bench")
