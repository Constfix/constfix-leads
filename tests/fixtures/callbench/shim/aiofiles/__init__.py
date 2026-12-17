"""Local bench shim (pip blocked): aiofiles.open over the blocking open (bench only)."""


class _F:
    def __init__(self, path, mode="r", *a, **k):
        self._f = open(path, mode, *a, **k)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self._f.close()

    async def read(self, *a):
        return self._f.read(*a)

    async def write(self, data):
        return self._f.write(data)


def open(path, mode="r", *a, **k):  # noqa: A001
    return _F(path, mode, *a, **k)
