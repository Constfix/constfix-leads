"""How human the AI calls sounded (HUMAN-D 17 Dec): `python -m leadbot.voice.quality --report [--n N]`.

Read-only. One block per recent call from voice_calls.metrics: connection -> MEDIA_START, MEDIA_START -> Sarah's first
audio, each reply gap (caller stopped -> Sarah's first audio), the caller's speech segments, barge-ins, empty
speech-to-text results, talk time each side, the voice used and what went wrong. Never a number dialled, never a
word said by the caller."""
from __future__ import annotations

import argparse
import json

FIELDS = (("connect_to_media_ms", "line open -> audio start (ms)"),
          ("media_to_first_audio_ms", "audio start -> Sarah's first word (ms)"),
          ("first_audio_ms_median", "reply gap median (ms)"), ("first_audio_ms_max", "reply gap worst (ms)"),
          ("reply_gaps_s", "reply gaps (s)"), ("caller_segments", "caller speech segments"),
          ("turns", "turns"), ("barge_ins", "barge-ins"), ("stt_empty", "speech-to-text empty"),
          ("caller_talk_s", "caller talked (s)"), ("sarah_talk_s", "Sarah talked (s)"),
          ("backchannels", "backchannels"), ("tts_provider", "voice"), ("tts_model", "voice model"),
          ("amd", "answering-machine check"), ("line_end", "line end"))


def report(ctx, n: int = 10) -> str:
    from .calls import ensure
    ensure(ctx.db)
    rows = ctx.db.all("SELECT id, test, state, outcome, started_at, ended_at, metrics FROM voice_calls "
                      "ORDER BY id DESC LIMIT ?", (int(n),))
    if not rows:
        return "AI call quality: no calls yet"
    out = [f"AI call quality (last {len(rows)} calls; numbers only)"]
    for r in rows:
        try:
            m = json.loads(r["metrics"] or "{}") or {}
        except ValueError:
            m = {}
        head = (f"#{r['id']} {'test' if r['test'] else 'real'} {r['started_at']} -> {r['ended_at'] or '-'} "
                f"{r['state']}/{r['outcome'] or '-'}")
        out.append(head)
        for key, label in FIELDS:
            if m.get(key) not in (None, "", []):
                out.append(f"   {label}: {m[key]}")
        for p in m.get("problems") or []:
            out.append(f"   PROBLEM: {p}")
        if not m.get("problems") and "connect_to_media_ms" in m:
            out.append("   no problems measured")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--n", type=int, default=10)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), max(1, min(50, a.n))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
