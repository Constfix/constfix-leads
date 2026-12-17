"""VOICE-B 17 Dec: a live call's database work and model loading never block the agent's event loop (the loop carries
the audio and answers Asterisk's WebSocket handshake). Fakes only: no Pipecat, no Asterisk, no network."""
import asyncio
import inspect
import json
import threading
import time

from leadbot.voice import agent, calls, consent

LIST = "Number,Company,consent,Internal agreement\n020 7946 0000,Oak Block Management Ltd,yes,\n"


def _bridge(ctx, llm=None):
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                  "(?, 'tokB', 'sip', 1, 'dialing', datetime('now'))", (cid,))
    return agent.TurnBridge(ctx, "tokB", amd="HUMAN", llm=llm or (lambda s, u: "Lovely."), cfg={"fillers": 0})


def test_barge_in_flags_are_immediate_and_the_note_is_deferred(ctx):
    b = _bridge(ctx)
    queued = []
    b.defer = queued.append
    b.first_words()
    b.audio_started()
    b.caller_started()                                   # barge-in
    assert b.cut is True and b.speaking is False         # the reply stops at once
    assert len(queued) == 1 and callable(queued[0])      # the database note waits for the lane (BRAIN: with an
                                                         # estimate of how much of her line they heard)
    tr = json.loads(ctx.db.scalar("SELECT transcript FROM voice_calls WHERE token='tokB'"))
    assert "interrupted" not in json.dumps(tr)           # nothing written on the loop
    queued[0]()
    tr = json.loads(ctx.db.scalar("SELECT transcript FROM voice_calls WHERE token='tokB'"))
    assert "interrupted" in json.dumps(tr)


def test_the_lane_is_one_thread_in_order_with_its_own_connection(ctx):
    b = _bridge(ctx)
    seen = []
    futs = [b.lane.submit(lambda i=i: seen.append((i, threading.current_thread().name))) for i in range(5)]
    for f in futs:
        f.result(5)
    assert [i for i, _ in seen] == [0, 1, 2, 3, 4]
    assert len({n for _, n in seen}) == 1 and seen[0][1].startswith("call")
    assert b.lane.submit(b.first_words).result(5)[0].startswith(("Hi", "Hello"))      # database from the lane
    b.lane.submit(b.closed).result(5)
    assert ctx.db.scalar("SELECT state FROM voice_calls WHERE token='tokB'") == "done"
    b.close_lane()


def test_a_slow_database_step_on_the_lane_never_stalls_the_loop(ctx):
    b = _bridge(ctx)

    async def scenario():
        loop = asyncio.get_running_loop()
        beats = []

        async def heartbeat():                            # stands for the audio / the next handshake
            t0 = time.monotonic()
            while time.monotonic() - t0 < 0.6:
                beats.append(time.monotonic())
                await asyncio.sleep(0.02)
        slow = loop.run_in_executor(b.lane, time.sleep, 0.5)      # a database write waiting on a lock
        await asyncio.gather(heartbeat(), slow)
        return max(y - x for x, y in zip(beats, beats[1:]))
    worst_gap = asyncio.run(scenario())
    assert worst_gap < 0.2                                # the loop kept running while the lane was busy
    b.close_lane()


def test_models_load_in_a_worker_thread_and_fall_back_to_the_loop(monkeypatch):
    loaded = {}

    def slow_stt(ps, *a, **kw):                          # DEEPGRAM-STT: make_stt also gets the config + ctx
        loaded["stt_thread"] = threading.current_thread().name
        time.sleep(0.3)
        return "stt"

    def tts_needs_loop(cfg):
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("There is no current event loop in thread")
        return "tts"
    monkeypatch.setattr(agent, "make_stt", slow_stt)
    monkeypatch.setattr(agent, "tts_service", tts_needs_loop)

    async def scenario():
        beats = []

        async def heartbeat():
            t0 = time.monotonic()
            while time.monotonic() - t0 < 0.4:
                beats.append(time.monotonic())
                await asyncio.sleep(0.02)
        got, _ = await asyncio.gather(agent.build_services({}), heartbeat())
        return got, max(y - x for x, y in zip(beats, beats[1:]))
    got, worst_gap = asyncio.run(scenario())
    assert got == {"stt": "stt", "tts": "tts"}
    assert loaded["stt_thread"] != threading.main_thread().name
    assert worst_gap < 0.2


def test_the_call_handler_keeps_database_work_off_the_loop():
    src = inspect.getsource(agent._run)
    for must in ("asyncio.to_thread(TurnBridge", "await on_lane(bridge.first_words)", "await on_lane(bridge.tick)",
                 "await on_lane(bridge.closed)", "build_services(c, ctx)", "bridge.defer"):
        assert must in src, must
    assert "bridge.closed()" not in src and "bridge.tick()" not in src
    assert "run_in_executor(bridge.lane, produce)" in inspect.getsource(agent.build_pipeline)


def test_offload_check_reads_the_installed_methods():
    assert agent.offloads("segments = await asyncio.to_thread(self._model.transcribe, audio)")
    assert not agent.offloads("segments = self._model.transcribe(audio)")
    lines = agent._offload_report()                       # Pipecat not installed here: says so, never raises
    assert len(lines) == 2 and all(ln.startswith("offload ") for ln in lines)
