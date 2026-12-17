"""Local bench shim (pip blocked in the build sandbox): loguru's logger surface on top of stdlib logging."""
import logging as _logging

_log = _logging.getLogger("pipecat")


class _Logger:
    def _emit(self, level, msg, *a, **k):
        try:
            text = str(msg).format(*a, **k) if (a or k) else str(msg)
        except Exception:
            text = str(msg)
        _log.log(level, text)

    def trace(self, msg, *a, **k): self._emit(5, msg, *a, **k)
    def debug(self, msg, *a, **k): self._emit(_logging.DEBUG, msg, *a, **k)
    def info(self, msg, *a, **k): self._emit(_logging.INFO, msg, *a, **k)
    def success(self, msg, *a, **k): self._emit(_logging.INFO, msg, *a, **k)
    def warning(self, msg, *a, **k): self._emit(_logging.WARNING, msg, *a, **k)
    def error(self, msg, *a, **k): self._emit(_logging.ERROR, msg, *a, **k)
    def critical(self, msg, *a, **k): self._emit(_logging.CRITICAL, msg, *a, **k)
    def exception(self, msg, *a, **k): _log.exception(str(msg))
    def log(self, level, msg, *a, **k): self._emit(_logging.INFO, msg, *a, **k)
    def opt(self, *a, **k): return self
    def bind(self, *a, **k): return self
    def add(self, *a, **k): return 0
    def remove(self, *a, **k): return None
    def level(self, *a, **k): return None
    def patch(self, *a, **k): return self
    def contextualize(self, *a, **k):
        import contextlib
        return contextlib.nullcontext()
    def catch(self, *a, **k):
        def deco(fn): return fn
        return deco


logger = _Logger()
