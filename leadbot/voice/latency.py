"""LATENCY 17 Dec: how fast Sarah's model and voice answer, measured from the server - `python -m leadbot.voice.latency
--report [--n N]`.

The reply gap (caller stops -> Sarah heard) on call 9 was ~1.7 s median; the model's first sentence was ~0.76 s of it.
This times the parts the code can change, against the live services, with made-up words (no firm, no number, nothing
stored but the spend):
  - the model (limits voice.model) on Sarah's real system prompt (a made-up firm) and a short made-up call:
      A cold     a new HTTPS connection and no prompt cache (what a call's first turn paid without the pre-warm)
      B warm     the same connection, no prompt cache
      C cached   the same connection, the call's prompt read from the cache (a call's 2nd+ turn)
      D shared   a NEW firm each request, the prompt as 2 cached blocks (shared + the call's tail): a new call's 1st turn
      E prewarm  max_tokens 0 while it 'rings', then the first turn
      F playbook D with SARAH-TEACH's human playbook in the shared part (robot calls + Ray's test phone): what the
                 ~750-token block costs a new call's first turn once its shared part is cached (round 1 writes it)
    each: time to first words (TTFT) and to the first whole sentence, the cache tokens read / written;
  - the voice (Text to Dialogue websocket, Sarah's locked voice and model) - time to first audio for a short reaction,
    a short sentence and a long one (a few hundred characters of credits), when ElevenLabs' key is in this container.
Safety: at most MAX_N rounds (~5 model requests a round, ~3k prompt tokens each, mostly cached: ~$0.01 a round), one
run per EVERY_S (kv voice.latency_last); the spend goes on the live database under the AI cap (purpose
'voice_latency'). Never prints a key, a number or a real firm.
"""
from __future__ import annotations

import argparse
import json
import os
import time

MAX_N = 5
EVERY_S = 10 * 60
KV_LAST = "voice.latency_last"
FIRM = "Latency Test Ltd"
CALL = ("The call so far:\nAssistant: Hi, it's Sarah from ConstFix, have you got two minutes?\nCaller: Yeah, go on, "
        "what's it about?\n\nWrite the assistant's next words only: answer what they actually said, in one short "
        "sentence and at most one question.")
TTD_LINES = (("reaction", "Right."), ("short", "Lovely, who looks after your contractors at the moment?"),
             ("long", "We do the day-to-day repairs and maintenance across London, leaks, doors, that sort of thing, "
                      "and we'd like to be on your approved list for when you need someone."))


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _client(keep: float):
    import httpx
    return httpx.Client(timeout=30.0, limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=keep))


def _one(llm, system, user, cache: bool) -> dict:
    """One streamed answer: TTFT, first sentence, cache tokens (numbers only)."""
    from .naturalness import split_sentences
    st: dict = {}
    t0 = time.monotonic()
    buf, first = "", None
    gen = llm.stream(system, user, max_tokens=160, purpose="voice_latency", cache_system=cache, stats=st)
    try:
        for piece in gen:
            buf += piece
            if first is None and split_sentences(buf)[0]:
                first = round((time.monotonic() - t0) * 1000)
    finally:
        gen.close()
    total = round((time.monotonic() - t0) * 1000)
    return {"ttft": st.get("ttft_ms"), "first_sentence": first or total, "total": total,
            "read": st.get("cache_read", 0), "write": st.get("cache_write", 0)}


def model_rounds(ctx, n: int, make=None) -> dict:
    """{kind: [result, ...]} for A-E (make(keep) -> an LLM; tests pass a stand-in)."""
    from ..llm import LLM
    from . import script
    from .session import VoiceModel, split_system
    base = getattr(ctx, "llm", None)
    model = str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
    provider = getattr(base, "provider", None) or ctx.settings.llm_provider
    key = getattr(base, "key", None) or ctx.settings.llm_key

    def new(keep=60.0):
        if make is not None:
            return make(keep)
        m = LLM(provider, key, model, db=ctx.db, client=_client(keep))
        if base is not None and getattr(base, "cap_fn", None):
            m.cap_fn = base.cap_fn
        return m
    system = script.system_prompt(FIRM, None, True)
    out: dict = {k: [] for k in ("A cold", "B warm", "C cached", "D shared", "E prewarm", "F playbook")}
    warm = new()
    stamp = str(int(time.time()))
    for i in range(n):
        # A: a fresh client (new TLS) and a prompt nobody cached (a unique first line)
        cold = new(5.0)
        out["A cold"].append(_one(cold, f"[latency probe {stamp}-{i}a]\n" + system, CALL, cache=False))
        try:
            cold.client.close()
        except Exception:                                # noqa: BLE001
            pass
        out["B warm"].append(_one(warm, f"[latency probe {stamp}-{i}b]\n" + system, CALL, cache=False))
        out["C cached"].append(_one(warm, system, CALL, cache=True))
        firm = script.system_prompt(f"{FIRM} {stamp}{i}", None, True)        # a new firm: only its tail is new
        out["D shared"].append(_one(warm, split_system(firm), CALL, cache=True))
        firm2 = script.system_prompt(f"{FIRM} {stamp}{i}e", None, True)
        vm = VoiceModel(warm)
        w = vm.prewarm(firm2) or {}
        r = _one(warm, split_system(firm2), CALL, cache=True)
        r["prewarm_ms"] = w.get("ms")
        out["E prewarm"].append(r)
        firm3 = script.system_prompt(f"{FIRM} {stamp}{i}p", None, True, human_playbook=True)   # SARAH-TEACH
        out["F playbook"].append(_one(warm, split_system(firm3), CALL, cache=True))
    return out


def _ttd_first_audio(key: str, vid: str, model: str, text: str, timeout: float = 8.0) -> int | None:
    """ms from sending one line on the Text to Dialogue websocket (connection already open) to its first audio."""
    import asyncio

    async def go():
        import websockets

        from .agent import ttd_url
        try:
            conn = websockets.connect(ttd_url(model), additional_headers={"xi-api-key": key}, open_timeout=timeout)
        except TypeError:
            conn = websockets.connect(ttd_url(model), extra_headers={"xi-api-key": key}, open_timeout=timeout)
        async with conn as ws:
            await ws.send(json.dumps({"context_id": "lat", "voices": [vid]}))
            t0 = time.monotonic()
            await ws.send(json.dumps({"context_id": "lat", "inputs": [{"text": text + " ", "voice_id": vid,
                                                                       "new_turn": True}]}))
            await ws.send(json.dumps({"context_id": "lat", "flush": True}))
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                if got.get("audio"):
                    ms = round((time.monotonic() - t0) * 1000)
                    try:
                        await ws.send(json.dumps({"close_socket": True}))
                    except Exception:                    # noqa: BLE001
                        pass
                    return ms
                if got.get("error") or got.get("is_final"):
                    return None
    try:
        return asyncio.run(asyncio.wait_for(go(), timeout * 2))
    except Exception:                                    # noqa: BLE001 - reported as not measured
        return None


def voice_rounds(ctx, n: int, env=None) -> list[str]:
    env = os.environ if env is None else env
    key = str(env.get("ELEVENLABS_API_KEY") or "").strip()
    if not key:
        return ["voice: not measured (no ElevenLabs key in this container)"]
    try:
        import websockets  # noqa: F401
    except ImportError:
        return ["voice: not measured (no websockets package in this container)"]
    from .agent import sarah_voice
    from .calls import cfg
    vid, model = sarah_voice(cfg(ctx), ctx)
    lines = [f"voice: Text to Dialogue, model {model}, Sarah's locked voice; first audio ms per line ({n} each)"]
    for name, text in TTD_LINES:
        ms = [_ttd_first_audio(key, vid, model, text) for _ in range(n)]
        lines.append(f"  {name:9s} ({len(text):3d} chars): {ms}  median {_med(ms)}")
    return lines


def report(ctx, n: int = 3, now: float | None = None, make=None, env=None) -> str:
    now = time.time() if now is None else now
    last = ctx.db.kv_get(KV_LAST)
    if last and make is None and now - float(last) < EVERY_S:
        return f"voice.latency: ran {int(now - float(last))} s ago - one run per {EVERY_S // 60} min"
    ctx.db.kv_set(KV_LAST, str(now))
    n = max(1, min(MAX_N, int(n)))
    out = [f"== voice.latency: {n} round(s), model "
           f"{ctx.limits.get('voice', 'model', default='claude-haiku-5-5')}, made-up firm and call =="]
    try:
        res = model_rounds(ctx, n, make=make)
    except Exception as e:                               # noqa: BLE001
        out.append(f"model: not measured ({type(e).__name__}: {str(e)[:100]})")
        res = {}
    for kind, rows in res.items():
        out.append(f"  {kind:10s} TTFT {[r['ttft'] for r in rows]} median {_med([r['ttft'] for r in rows])} | first "
                   f"sentence median {_med([r['first_sentence'] for r in rows])} | cache read "
                   f"{[r['read'] for r in rows]} write {[r['write'] for r in rows]}"
                   + (f" | prewarm ms {[r.get('prewarm_ms') for r in rows]}" if kind.startswith("E") else ""))
    if make is None:
        out.extend(voice_rounds(ctx, n, env=env))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--n", type=int, default=3)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), a.n))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
