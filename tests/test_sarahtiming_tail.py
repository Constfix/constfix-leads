"""SARAH-TIMING 17 Dec (robot report since release 2204: reply gaps median 1.42 s - inside the human range (1,998 real
home-service calls: pauses median 1.24 s, p25 0.90 s, p75 1.86 s) - but p90 2.58 s and 19 'slow replies' > 2.5 s): the
tail. LATENCY3 holds a reply's first reaction ('Brilliant, thanks.') up to 0.3 s for the sentence after it; on a turn
that is already slow that wait is pure delay ('reaction_waits' [301, 0] on #180 #188 #193 #199 #212). Now the
reaction waits only while her first sound still comes within ack_at_s (1.2 s) of the caller's last sound - or when a
clip already filled the gap; past that it goes at once. Fake data only."""
import asyncio
import inspect

from leadbot.voice import agent, calls, consent


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def run_turn(items, delays, wait_fn=None, join_s=0.3):
    """Feed (sentence, end) items with delays before each -> [(text, seconds after the start)], [(ms, joined)]."""
    async def go():
        q, said, joins = asyncio.Queue(), [], []
        loop = asyncio.get_running_loop()
        t0 = loop.time()

        async def feed():
            for i, it in enumerate([*items, None]):
                await asyncio.sleep(delays[i] if i < len(delays) else 0)
                q.put_nowait(it)

        async def say(c):
            said.append((c, round(loop.time() - t0, 2)))

        async def finish():
            pass
        await asyncio.gather(feed(), agent.speak_turn(q, say, finish, join_s=join_s, wait_fn=wait_fn,
                                                      on_join=lambda ms, ok: joins.append((ms, ok))))
        return said, joins
    return asyncio.run(go())


# ---------------------------------------------------------------- the voice side
def test_a_late_turns_reaction_goes_at_once_not_after_the_join_wait():
    said, joins = run_turn([("Brilliant, thanks.", False), ("Who looks after your contractors?", False)],
                           [0, 0.25], wait_fn=lambda: 0.0)
    assert said[0][0] == "Brilliant, thanks." and said[0][1] < 0.05          # at once (old: held 0.3 s, then alone)
    assert said[1][0] == "Who looks after your contractors?"
    assert joins == [(0, False)]


def test_an_early_turns_reaction_still_waits_for_its_sentence():
    said, joins = run_turn([("Brilliant, thanks.", False), ("Who looks after your contractors?", False)],
                           [0, 0.1], wait_fn=lambda: 0.3)
    assert [s for s, _ in said] == ["Brilliant, thanks. Who looks after your contractors?"]
    assert joins[0][1] is True


def test_the_wait_is_never_longer_than_join_s():
    said, _ = run_turn([("Right.", False), ("That's fine.", False)], [0, 0.25], wait_fn=lambda: 5.0, join_s=0.1)
    assert [s for s, _ in said] == ["Right.", "That's fine."]


def test_without_a_wait_function_nothing_changes():
    said, _ = run_turn([("Right.", False), ("That's fine.", False)], [0, 0.05])
    assert [s for s, _ in said] == ["Right. That's fine."]


# ---------------------------------------------------------------- the bridge: how late the turn is
def _bridge(ctx, clk):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    n = ctx.db.scalar("SELECT COUNT(*) FROM call_consent")
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management', 'ok', 0, 'landline', 1, 'x', "
                        "datetime('now'))", (f"+44207946099{n}",))
    tok = f"toktail{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', 0, 'dialing', datetime('now'))", (cid, tok))
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely.", clock=clk,
                         cfg={"tts_provider": "piper", "fillers": 0})
    b.defer = lambda fn: None
    b.media_started()
    b.mark_opened()
    b.first_words()
    return b


def test_the_bridge_allows_the_wait_only_inside_the_ack_time(ctx):
    clk = Clock(10.0)
    b = _bridge(ctx, clk)
    clk.t = 20.0
    b.vad_started()
    clk.t = 21.0
    b.vad_stopped()                                       # their last sound: 21.0 - the VAD's pause
    end = b.turn["end"]
    b.turn_heard("Yes.")
    clk.t = end + 0.5
    assert abs(b.reaction_wait_s(0.3) - 0.3) < 1e-6      # early: the full wait (one breath)
    clk.t = end + b.ack_at - 0.1
    assert abs(b.reaction_wait_s(0.3) - 0.1) < 1e-6      # only up to the ack time
    clk.t = end + 2.0
    assert b.reaction_wait_s(0.3) == 0.0                  # late: at once
    b.turn["filled"] = True                               # 'Mm, okay.' already filled the gap: the wait is not heard
    assert b.reaction_wait_s(0.3) == 0.3


def test_the_answer_passes_the_bridges_wait_to_the_voice():
    src = inspect.getsource(agent.build_pipeline)
    assert "wait_fn=lambda: bridge.reaction_wait_s(js)" in src


# ---------------------------------------------------------------- the metric: which model really heard the call
def test_stt_model_names_the_hosted_model_while_it_hears_the_call():
    from types import SimpleNamespace as NS

    from leadbot.voice import hearing
    assert agent.stt_model_used(None, "base.en") == "base.en"                       # whisper heard it
    live = hearing.TurnCollector(provider="scribe")
    live.model = "scribe_v2_realtime"
    assert agent.stt_model_used(live, "base.en") == "scribe_v2_realtime"           # call #18: Scribe, not base.en
    live.dead = True
    assert agent.stt_model_used(live, "base.en") == "base.en"                       # Scribe failed: the backup
    assert agent.stt_model_used(NS(provider="deepgram", dead=False), "base.en") == "deepgram"
    src = inspect.getsource(agent.TurnBridge.turn_summary)
    assert 'stt_model_used(getattr(self, "hearing", None), whisper)' in src and '"stt_whisper_model"' in src
