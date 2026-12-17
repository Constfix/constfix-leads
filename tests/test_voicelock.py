"""VOICE-LOCK 17 Dec (Ray 12:52 UK: "voice should never be switched - we aim at the best voice and keep improving it"):
Sarah speaks in ONE voice (kv voice.locked). Grace seeds it on her first spoken check; only Ray changes it (with
'confirm'); the resolver tries only that voice (v4 over Text to Dialogue, then Flash); it can't speak -> no calls,
Ray told hourly, re-checked every 10 min; Flash failing mid-call ends the call. Stand-ins only: nothing leaves."""
import asyncio
import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from leadbot.voice import agent as A
from leadbot.voice import calls
from leadbot.voice import naturalness as N
from leadbot.voice import voicelock as L

ROOT = Path(__file__).resolve().parents[1]
GRACE, ALICE, LILY = (N.ELEVENLABS_VOICES[n] for n in ("grace", "alice", "lily"))
V4M, FLASH = "eleven_v4_turbo", "eleven_flash_v2_5"
V4 = {"elevenlabs_model": V4M}
KEY = "sk_voicelock_never_logged"


@pytest.fixture(autouse=True)
def _fresh():
    memos = (A._ELEVEN_OK, A._ELEVEN_ADDED, A._ELEVEN_ADD_TRIED, A._MODEL_PENDING, A._SCOPED, A._RESOLVED,
             A._RESOLVED_AT, A._CHAIN_PENDING, A._WHY, A._RECHECK)
    for m in memos:
        m.clear()
    yield
    for m in memos:
        m.clear()


class KV:
    def __init__(self):
        self.kv, self.queued, self.events = {}, [], []

    def kv_get(self, k, default=None):
        return self.kv.get(k, default)

    def kv_set(self, k, v):
        self.kv[k] = v

    def queue_for_ray(self, kind, title, detail=None, **kw):
        self.queued.append((kind, title, detail))
        return 1

    def log_event(self, *a, **kw):
        self.events.append(a)


class Notes:
    def __init__(self):
        self.sent = []

    def send(self, text, **kw):
        self.sent.append(text)


def mk(lock=None):
    c = SimpleNamespace(db=KV(), notifier=Notes())
    if lock:
        c.db.kv[L.KV_LOCKED] = json.dumps({"voice_id": lock, "name": "Locked", "since": 1, "by": "test"})
    return c


def speaks(ok_pairs):
    seen = []

    def probe(key, vid, model, vs):
        seen.append((vid, model))
        return ((True, "audio") if (vid, model) in ok_pairs else (False, "voice_not_found"))
    return probe, seen


NO_HTTP = lambda *a: (False, "HTTP 404 voice_not_found")             # noqa: E731
inline = lambda fn: fn()                                              # noqa: E731


class API200:
    def __init__(self):
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(path)
        return 200, {}

    def post(self, path, body):
        return 500, None


# ---------------------------------------------------------------- no substitution (grep-style + behaviour)
def test_the_resolver_has_no_other_voice_left_in_it():
    src = (ROOT / "leadbot/voice/agent.py").read_text()
    body = src[src.index("def sarah_voice("):src.index("def ws_probe(")]
    assert 'ELEVENLABS_VOICES["lily"]' not in body and 'ELEVENLABS_VOICES["alice"]' not in body
    assert "FALLBACK_VOICE" not in src                                # the Alice fallback constant is gone
    for fn in ("_chain", "resolve_chain", "scoped_pick", "eleven_pick"):
        code = inspect.getsource(getattr(A, fn))
        assert not re.search(r'\[\s*"(lily|alice)"\s*\]', code), fn


@pytest.mark.parametrize("model", [V4M, FLASH])
def test_with_a_lock_the_chain_is_only_that_voice(model):
    ctx = mk(lock="LockedVoice123")
    chain = A._chain(V4, "LockedVoice123", model, ids=A._voice_ids(ctx, "LockedVoice123"))
    assert {v for v, _ in chain} == {"LockedVoice123"}
    assert all(v not in (ALICE, LILY) for v, _ in chain)
    assert chain[0] == ("LockedVoice123", model) and chain[-1] == ("LockedVoice123", FLASH)


def test_a_locked_voice_is_used_whatever_the_config_asks_for():
    ctx = mk(lock="LockedVoice123")
    probe, seen = speaks({("LockedVoice123", V4M)})
    got = A.eleven_pick({**V4, "elevenlabs_voice": "alice"}, KEY, "alice", api=API200(), ctx=ctx, spawn=inline,
                        probe=probe)
    assert got == ("LockedVoice123", V4M) and seen == [("LockedVoice123", V4M)]


def test_an_old_remembered_alice_pick_is_never_used():
    """Live 17 Dec 12:45: kv voice.elevenlabs_resolved said Alice on Flash for Grace - ignored, Grace checked again."""
    ctx = mk()
    ctx.db.kv[A.KV_RESOLVED] = json.dumps({"want": f"{GRACE}|{V4M}", "voice": ALICE, "model": FLASH, "how": "x",
                                           "at": 1})
    probe, seen = speaks({(GRACE, FLASH)})
    got = A.eleven_pick(V4, KEY, "grace", api=API200(), ctx=ctx, spawn=inline, probe=probe)
    assert got == (GRACE, FLASH) and ALICE not in [v for v, _ in seen]


# ---------------------------------------------------------------- seeding the lock
def test_grace_seeds_the_lock_on_her_first_spoken_check():
    ctx = mk()
    probe, _ = speaks({(GRACE, V4M)})
    assert A.eleven_pick(V4, KEY, "grace", api=API200(), ctx=ctx, spawn=inline, probe=probe) == (GRACE, V4M)
    lock = L.get_lock(ctx)
    assert lock["voice_id"] == GRACE and lock["name"] == "Grace" and "automatic" in lock["by"]
    assert ("voice_locked", None, "voice", {"name": "Grace", "by": lock["by"], "was": None}) in ctx.db.events


def test_grace_s_added_copy_seeds_the_lock_when_there_is_one():
    ctx = mk()
    ctx.db.kv.update({A.KV_ADDED_FOR: GRACE, A.KV_ADDED_ID: "GraceCopy777"})
    probe, seen = speaks({("GraceCopy777", V4M)})
    got = A.resolve_chain(V4, KEY, GRACE, V4M, ctx, probe=probe, hprobe=NO_HTTP)
    assert got == ("GraceCopy777", V4M) and seen[0] == ("GraceCopy777", V4M)
    assert L.get_lock(ctx)["voice_id"] == "GraceCopy777"
    # the next pick: the copy, at once (no new check)
    assert A.eleven_pick(V4, KEY, "grace", api=API200(), ctx=ctx, probe=lambda *a: 1 / 0) == ("GraceCopy777", V4M)


def test_no_other_voice_is_ever_seeded_and_ray_is_told_at_most_hourly():
    ctx = mk()
    t = [1_000_000.0]
    probe, seen = speaks({(ALICE, FLASH), (LILY, FLASH)})             # only the old fallbacks would speak
    got = A.resolve_chain(V4, KEY, GRACE, V4M, ctx, probe=probe, hprobe=NO_HTTP, now=lambda: t[0])
    assert got == (GRACE, FLASH) and seen == [(GRACE, V4M), (GRACE, FLASH)]
    assert L.get_lock(ctx) is None and L.unavailable(ctx)["name"] == "Grace"
    assert len(ctx.notifier.sent) == 1 and "Sarah's voice unavailable" in ctx.notifier.sent[0]
    assert [q[0] for q in ctx.db.queued] == ["voice_unavailable"] and KEY not in ctx.notifier.sent[0]
    t[0] += 600                                                       # re-checked 10 min later: still down, not told
    A.resolve_chain(V4, KEY, GRACE, V4M, ctx, probe=probe, hprobe=NO_HTTP, now=lambda: t[0])
    assert len(ctx.notifier.sent) == 1
    t[0] += 3600                                                      # an hour on: told again
    A.resolve_chain(V4, KEY, GRACE, V4M, ctx, probe=probe, hprobe=NO_HTTP, now=lambda: t[0])
    assert len(ctx.notifier.sent) == 2


# ---------------------------------------------------------------- no calls while the voice can't speak
def _calls_on(ctx, monkeypatch):
    from tests.test_b4_voice_trial import _Lim
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995555123456")
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=5)


def test_no_call_starts_while_the_voice_is_unavailable_and_calls_resume_by_themselves(ctx, monkeypatch):
    from leadbot import app_api
    from tests.test_b4_voice_trial import FakeLine
    _calls_on(ctx, monkeypatch)
    L.mark_unavailable(ctx, "Grace", "Grace on eleven_flash_v2_5: websocket voice_not_found")
    why = calls.gate(ctx, test=False)
    assert why.startswith("Sarah's voice unavailable")               # real calls (before test-only mode)
    line = FakeLine()
    res = calls.test_call_now(ctx, transport=line)                    # the Mini App button / Telegram test call
    assert res["placed"] == 0 and res["why"].startswith("Sarah's voice unavailable") and line.calls == []
    code, body = app_api.voice_post(ctx, "voice/test_call", {}, "Ray")
    assert code == 200 and "Sarah's voice unavailable" in body["text"]
    # she speaks again (the 10-minute re-check): calls resume, nothing for Ray to do
    probe, _ = speaks({(GRACE, FLASH)})
    A.resolve_chain(V4, KEY, GRACE, V4M, ctx, probe=probe, hprobe=NO_HTTP)
    assert L.unavailable(ctx) is None and calls.gate(ctx, test=True, transport=line) is None
    assert calls.test_call_now(ctx, transport=line)["placed"] == 1


def test_a_call_queued_just_before_is_skipped_not_dialled(ctx, monkeypatch):
    from tests.test_b4_voice_trial import FakeLine
    _calls_on(ctx, monkeypatch)
    assert calls.test_call_now(ctx, transport=FakeLine())["placed"] == 1   # queued for Asterisk
    L.mark_unavailable(ctx, "Grace", "x")
    dialled = []
    assert A.dial_queued(ctx, originate=lambda n, t: dialled.append(n) or "chan") == 0 and dialled == []
    row = ctx.db.one("SELECT state, outcome FROM voice_calls")
    assert row["state"] == "failed"
    ev = ctx.db.one("SELECT data FROM events WHERE type='voice_call_skipped'")
    assert "Sarah's voice unavailable" in ev["data"]
    assert ctx.db.scalar("SELECT attempts FROM call_consent WHERE line='test'") == 0   # not an attempt


def test_the_recheck_runs_every_10_min_while_down_never_doubling():
    ctx = mk(lock="LockedVoice123")
    L.mark_unavailable(ctx, "Locked", "x")
    t, runs = [0.0], []
    A.voice_refresh_loop({}, ctx, KEY, "grace", sleep=lambda s: t.__setitem__(0, t[0] + s), now=lambda: t[0],
                         rounds=40, once=lambda *a: runs.append(t[0]) or (None, None))
    assert runs == [600, 1200, 1800, 2400]


def test_never_piper_or_another_provider_instead_of_her_voice(monkeypatch):
    for _n, env in N.TTS_KEYS:
        monkeypatch.delenv(env, raising=False)
    ctx = mk(lock=GRACE)
    with pytest.raises(RuntimeError, match="Sarah's voice unavailable"):
        A.tts_service({}, ctx=ctx)
    A.prewarm_voice({}, ctx, start=inline)                            # the agent starts with no ElevenLabs key
    assert "no ElevenLabs key" in L.unavailable(ctx)["why"] and len(ctx.notifier.sent) == 1


# ---------------------------------------------------------------- same-voice Flash, and the mid-call end
def test_v4_refused_means_flash_in_the_same_voice():
    ctx = mk(lock="LockedVoice123")
    probe, seen = speaks({("LockedVoice123", FLASH)})
    got = A.eleven_pick(V4, KEY, "grace", api=API200(), ctx=ctx, spawn=inline, probe=probe)
    assert got == ("LockedVoice123", FLASH) and seen == [("LockedVoice123", V4M), ("LockedVoice123", FLASH)]


def test_the_credits_saver_is_flash_in_the_same_voice_only():
    ctx = mk(lock="LockedVoice123")
    ctx.db.kv[L.KV_CREDITS_SAVER] = "1"
    assert A.sarah_voice(V4, ctx) == ("LockedVoice123", FLASH)


class FakeSettings:
    def __init__(self, **kw):
        self.kw = kw


class Base:
    """A Pipecat TTS service stand-in."""
    Settings = FakeSettings

    def __init__(self, api_key=None, sample_rate=None, settings=None, text_transforms=None):
        self.settings, self.pushed = settings, []

    async def run_tts(self, text, context_id=None):
        if False:
            yield None

    async def push_frame(self, frame, direction=None):
        self.pushed.append(frame)

    async def process_frame(self, frame, direction=None):
        pass


class TTSAudioRawFrame:
    pass


class InterruptionFrame:
    pass


class FakeSwitcher:
    def __init__(self, services, strategy_type=None):
        self.services, self.handlers = services, {}
        self.strategy = self

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


def _say(svc, then=None, wait=0.08):
    async def go():
        async for _ in svc.run_tts("Hello there.", "c1"):
            pass
        if then is not None:
            await then(svc)
        await asyncio.sleep(wait)
    asyncio.run(go())


def test_flash_failing_mid_call_ends_the_call_and_counts_it():
    F = A.flash_watchdog(Base, stall_s=0.03)
    svc = F()
    dead = []

    async def end(why):
        dead.append(why)
    assert A.on_voice_dead(svc, end) == 1
    _say(svc)
    assert len(dead) == 1 and "no audio" in dead[0] and svc.leadbot_dead == dead[0]
    _say(svc)                                                         # once only
    assert len(dead) == 1


def test_flash_that_speaks_or_was_cut_off_is_left_alone():
    for then in (lambda s: s.push_frame(TTSAudioRawFrame()), lambda s: s.process_frame(InterruptionFrame())):
        svc = A.flash_watchdog(Base, stall_s=0.03)()
        dead = []
        A.on_voice_dead(svc, dead.append)
        _say(svc, then)
        assert dead == [] and svc.leadbot_dead is None


def test_the_call_voices_are_watched_in_the_same_voice():
    ctx = mk(lock="LockedVoice123")
    A._ELEVEN_OK[("voice", "LockedVoice123")] = True
    A._RESOLVED[("LockedVoice123", V4M)] = ("LockedVoice123", V4M)
    tts = A.elevenlabs_tts(V4, KEY, "alice", cls=Base, api=API200(), ctx=ctx, dcls=Base,
                           switcher=(FakeSwitcher, object))
    flash = tts.leadbot_flash
    assert flash.settings.kw["voice"] == "LockedVoice123" and flash.settings.kw["model"] == FLASH
    assert hasattr(flash, "leadbot_dead") and A.on_voice_dead(tts, print) == 1
    A._RESOLVED[("LockedVoice123", V4M)] = ("LockedVoice123", FLASH)  # Flash alone: watched too
    plain = A.elevenlabs_tts(V4, KEY, "alice", cls=Base, api=API200(), ctx=ctx)
    assert plain.settings.kw["voice"] == "LockedVoice123" and hasattr(plain, "leadbot_dead")


def test_the_report_counts_voice_failed_midcall():
    class DB:
        def all(self, *a):
            return [{"metrics": json.dumps({"voice_failed_midcall": 1})}, {"metrics": json.dumps({})}]
    assert any("voice_failed_midcall: 1" in x for x in calls.machine_report(DB()))


# ---------------------------------------------------------------- everything speaks in the locked voice
def test_ack_clips_and_the_benchmark_use_the_locked_voice(tmp_path, monkeypatch):
    ctx = mk(lock="LockedVoice123")
    asked, made = [], []
    monkeypatch.setattr(A, "_AGENT_CTX", ctx)
    monkeypatch.setattr(A, "eleven_resolved", lambda cfg, key, voice, ctx=None: asked.append(ctx) or
                        A.sarah_voice(cfg, ctx)[:1] + (FLASH,))
    monkeypatch.setattr(A, "_eleven_fetch", lambda voice, model, vs, key: (lambda text: made.append(voice) or
                                                                           b"\x00\x10" * 4000))
    env = {"ELEVENLABS_API_KEY": "k"}
    A.ack_clips({}, cache_dir=str(tmp_path / "a"), env=env)
    A.bench_clip({}, cache_dir=str(tmp_path / "b"), env=env)
    assert asked and all(c is ctx for c in asked)
    assert made and set(made) == {"LockedVoice123"}


def test_samples_play_her_current_voice_first_and_change_nothing():
    from leadbot.voice import samples as S
    ctx = mk(lock="LockedVoice123")
    v = S.variants(ctx)
    assert [x[1] for x in v[:2]] == ["LockedVoice123", "LockedVoice123"] and "her voice now" in v[0][0]
    assert len(v) <= S.MAX_VARIANTS
    ctx = mk(lock=GRACE)
    assert [x[1] for x in S.variants(ctx)].count(GRACE) == 2          # Grace not listed twice


def test_confirm_wording_and_the_board_rule():
    out = L.confirm_needed("Lucy", "/voice lucy")
    assert "this changes Sarah's voice for good" in out and out.endswith("/voice lucy confirm")
    board = (ROOT / "docs/handover/BOARD.md").read_text()
    assert "Voice lock: Sarah has one voice (Ray 17 Dec 12:52); never substitute another voice." in board
