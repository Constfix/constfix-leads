"""V4-TTD 17 Dec: ask the running voice-agent to check Sarah's ElevenLabs voice again, without a restart.

    python -m leadbot.voice.reresolve --report

Sets kv voice.reresolve (the voice-agent's background loop sees it within about a minute, runs the spoken chain -
Grace v4 through Text to Dialogue first - and remakes the acknowledgement clips if the pick changed) and prints the
current resolution (voice name, model, how it was checked, when). Never prints a key. Allowed on the diag channel.
"""
import argparse
import json
import time

KV_RERESOLVE = "voice.reresolve"
KV_RESOLVED = "voice.elevenlabs_resolved"


def report(ctx, set_flag: bool = True, now=time.time) -> str:
    from .naturalness import ELEVENLABS_VOICES
    names = {i: n for n, i in ELEVENLABS_VOICES.items()}
    if set_flag:
        ctx.db.kv_set(KV_RERESOLVE, str(int(now())))
    raw = ctx.db.kv_get(KV_RESOLVED)
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    lines = ["voice re-check: " + ("requested - the voice-agent runs it within about a minute" if set_flag
                                   else "not requested")]
    if d:
        want_v, _, want_m = str(d.get("want") or "").partition("|")
        age = int(now()) - int(d.get("at") or 0) if d.get("at") else None
        lines.append(f"current: {names.get(d.get('voice'), d.get('voice'))} on {d.get('model')} "
                     f"({d.get('transport') or '?'}; {d.get('how') or '?'})"
                     + (f", checked {age // 60} min ago" if age is not None else ""))
        lines.append(f"wanted: {names.get(want_v, want_v)} on {want_m}")
    else:
        lines.append("current: not resolved yet (Lily on Flash until the first check)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context()))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
