"""Local bench shim (pip blocked): sentencex.segment - splits after . ! ? followed by space (keeps whitespace)."""
import re

_END = re.compile(r"(?<=[.!?\u2026])(?=\s+\S)")


def segment(language, text):
    pos = 0
    for m in _END.finditer(text or ""):
        yield text[pos:m.start()]
        pos = m.start()
    if pos < len(text or ""):
        yield text[pos:]
