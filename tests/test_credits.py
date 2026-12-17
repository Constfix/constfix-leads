"""CREDITS 17 Dec: Sarah's ElevenLabs credits - read every 30 min (GET /v1/user/subscription), shown in /calls and the
morning digest, Ray told once at 80% and 95%, a call on Flash from 98% or after a quota refusal, a failover chain to
Piper so a call is never silent, and each call's credits estimated. Pipecat isn't installed here: stand-ins."""
import asyncio
import inspect
import json
import sqlite3
import sys
import types

import pytest

from leadbot.voice import agent as A
from leadbot.voice import credits as K
from leadbot.voice import naturalness as N

GRACE, ALICE, LILY = (N.ELEVENLABS_VOICES[n] for n in ("grace", "alice", "lily"))
KEY = "sk_live_never_shown_123456"
NOW = 1_766_000_000.0                                    # mid-December 2025 (any fixed instant)
RESET = NOW + 10 * 86400                                 # 10 days to the reset: ~2/3 of the month gone


class DB:
    def __init__(self):
        self.kv = {}
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.execute("CREATE TABLE voice_calls (id INTEGER PRIMARY KEY, started_at TEXT, metrics TEXT)")

    def kv_get(self, k, default=None):
        return self.kv.get(k, default)

    def kv_set(self, k, v):
        self.kv[k] = v

    def all(self, sql, params=()):
        return self.c.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        return self.c.execute(sql, params).fetchone()


class Ctx:
    def __init__(self):
        self.db = DB()


def clock(t=NOW):
    return lambda: t


def sub(count, limit=100_000, **kw):
    return {"tier": "creator", "character_count": count, "character_limit": limit, "status": "active",
            "next_character_count_reset_unix": int(RESET), "character_refresh_period": "monthly_period",
            "can_extend_character_limit": False, "max_credit_limit_extension": 0, **kw}


def reading(ctx, count, limit=100_000, at=NOW, **kw):
    ctx.db.kv[K.KV_SUB] = json.dumps(K.parse(sub(count, limit, **kw), clock(at)))


@pytest.fixture(autouse=True)
def _fresh():
    K._INFLIGHT.clear()
    yield
    K._INFLIGHT.clear()


# ------------------------------------------------------------------------------------------ credits a character
def test_multipliers_follow_elevenlabs_api_pricing():
    assert K.multiplier("eleven_v4") == 1.0 and K.multiplier("eleven_v4_turbo") == 0.5
    assert K.multiplier("eleven_v3") == 1.0 and K.multiplier("eleven_v3_conversational") == 0.5
    assert K.multiplier("eleven_multilingual_v2") == 1.0
    assert K.multiplier("eleven_flash_v2_5") == 0.5 and K.multiplier("eleven_turbo_v2_5") == 0.5
    assert K.multiplier("eleven_something_new") == 1.0                   # unknown: the dearer rate
    assert K.multiplier(None) == 0.0 and K.multiplier("") == 0.0          # Piper / no ElevenLabs model
    assert K.multiplier("eleven_flash_v2_5", {"eleven_credit_multipliers": {"eleven_flash": 1}}) == 1.0
    assert K.call_credits(400, "eleven_flash_v2_5") == 200.0 and K.call_credits(400, "eleven_v4") == 400.0


# ------------------------------------------------------------------------------------------ reading the plan
def test_parse_keeps_usage_reset_tier_and_overage():
    d = K.parse(sub(42_000), clock())
    assert d["pct"] == 42.0 and d["reset"] == int(RESET) and d["tier"] == "creator" and d["overage"] is False
    assert K.parse(sub(1, can_extend_character_limit=True, max_credit_limit_extension="unlimited"))["overage"]
    assert not K.parse(sub(1, can_extend_character_limit=True, max_credit_limit_extension=0))["overage"]
    assert K.parse(sub(1, limit=0))["pct"] is None


def test_refresh_saves_the_reading_and_never_logs_the_key(caplog):
    caplog.set_level("INFO")
    ctx, seen = Ctx(), []

    def get(key):
        seen.append(key)
        return 200, sub(12_345)
    d = K.refresh(ctx, KEY, now=clock(), get=get)
    assert seen == [KEY] and d["pct"] == 12.3 and json.loads(ctx.db.kv[K.KV_SUB])["count"] == 12_345
    assert KEY not in caplog.text and KEY not in ctx.db.kv[K.KV_SUB]


def test_a_key_without_the_permission_is_noted_and_calls_carry_on(caplog):
    ctx = Ctx()
    reading(ctx, 50_000, at=NOW - 7200)
    d = K.refresh(ctx, KEY, now=clock(), get=lambda k: (401, {"detail": {"status": "missing_permissions"}}))
    assert d["noperm"] is True and d["pct"] == 50.0 and d["checked_at"] == int(NOW)    # the last reading kept
    assert not K.stale(K.cached(ctx), clock(NOW + 60), ctx)              # tried again in 30 min, not every minute
    assert K.stale(K.cached(ctx), clock(NOW + 1801), ctx)
    assert "User" in caplog.text and KEY not in caplog.text
    fresh = Ctx()
    K.refresh(fresh, KEY, now=clock(), get=lambda k: (401, {"detail": {"status": "missing_permissions"}}))
    assert K.line(fresh).startswith("ElevenLabs: usage not readable")


def test_a_network_error_keeps_the_last_reading():
    ctx = Ctx()
    reading(ctx, 30_000, at=NOW - 4000)

    def boom(k):
        raise OSError("down")
    d = K.refresh(ctx, KEY, now=clock(), get=boom)
    assert d["pct"] == 30.0 and d["checked_at"] == int(NOW)
    assert K.refresh(ctx, "", now=clock(), get=boom)["pct"] == 30.0     # no key: no read at all


def test_stale_after_30_minutes_or_a_quota_refusal():
    ctx = Ctx()
    assert K.stale(None, clock())
    reading(ctx, 10, at=NOW)
    assert not K.stale(K.cached(ctx), clock(NOW + 1700), ctx) and K.stale(K.cached(ctx), clock(NOW + 1900), ctx)
    K.note_quota(ctx, "quota_exceeded", clock(NOW + 60))
    assert K.stale(K.cached(ctx), clock(NOW + 120), ctx)


def test_background_refresh_one_at_a_time():
    runs = []
    assert K.refresh_in_background(Ctx(), KEY, spawn=runs.append, now=clock())
    assert not K.refresh_in_background(Ctx(), KEY, spawn=runs.append, now=clock(NOW + 30))
    assert K.refresh_in_background(Ctx(), KEY, spawn=runs.append, now=clock(NOW + 61)) and len(runs) == 2
    assert not K.refresh_in_background(Ctx(), "", spawn=runs.append, now=clock(NOW + 999))


# ------------------------------------------------------------------------------------------ when a call goes cheap
def test_flash_from_98_percent_until_the_reset():
    ctx = Ctx()
    reading(ctx, 97_000)
    assert K.cheap_reason(ctx, {}, clock()) is None
    reading(ctx, 98_000)
    assert "98%" in K.cheap_reason(ctx, {}, clock())
    assert K.cheap_reason(ctx, {}, clock(RESET + 1)) is None              # reset passed: the next reading decides
    assert K.cheap_reason(ctx, {"eleven_cheap_at_pct": 99}, clock()) is None


def test_a_quota_refusal_since_the_reading_makes_calls_cheap():
    ctx = Ctx()
    reading(ctx, 40_000, at=NOW)
    K.note_quota(ctx, f"quota_exceeded for {KEY}", clock(NOW + 10))
    why = K.cheap_reason(ctx, {}, clock(NOW + 20))
    assert why and "quota_exceeded" in why and KEY not in why
    reading(ctx, 40_000, at=NOW + 30)                                     # a new reading after it: normal again
    assert K.cheap_reason(ctx, {}, clock(NOW + 40)) is None


# ------------------------------------------------------------------------------------------ what Ray reads
def test_the_line_for_calls_and_the_digest():
    ctx = Ctx()
    reading(ctx, 42_000)
    for i in range(4):
        ctx.db.c.execute("INSERT INTO voice_calls(started_at, metrics) VALUES (?, ?)",
                         ("2025-12-17 10:00:00", json.dumps({"tts_credits_est": 600 + i * 100})))
    s = K.line(ctx, clock())
    assert s.startswith("ElevenLabs: 42% of the month used, resets ")
    assert "room for ~77 more calls (~750 credits a call)" in s            # 58,000 left / 750
    assert "pace ~6 calls this month" in s and "% of credits by reset" in s
    assert "no overage: Flash from 98%" in s and KEY not in s
    reading(ctx, 98_500)
    assert "calls on Flash (same voice) to save credits" in K.line(ctx, clock())
    K.note_refused_all(ctx, "quota_exceeded", clock())
    assert "calls paused: voice refused" in K.line(ctx, clock())
    assert K.line(Ctx(), clock()) is None


def test_calls_and_the_digest_show_the_line():
    from leadbot import morning, tg_lookups
    assert "credits_line" in inspect.getsource(tg_lookups.calls_text)
    assert "credits_line" in inspect.getsource(morning.render)
    from leadbot import telegram_bot
    assert "credits_tick" in inspect.getsource(telegram_bot)


# ------------------------------------------------------------------------------------------ the bot's half
def test_bot_reads_every_30_min_and_tells_ray_once_at_80_and_95():
    ctx, sent, runs = Ctx(), [], []

    def send(text, kind=None):
        sent.append((kind, text))
    K.bot_tick(ctx, send, now=clock(), spawn=runs.append, key=KEY)
    assert len(runs) == 1 and sent == []                                  # no reading yet: one read in background
    runs[0]()                                                             # (the stand-in read is offline)
    reading(ctx, 81_000)
    K.bot_tick(ctx, send, now=clock(NOW + 5), spawn=runs.append, key=KEY)
    K.bot_tick(ctx, send, now=clock(NOW + 10), spawn=runs.append, key=KEY)
    assert len(sent) == 1 and sent[0][0] == "alert" and "81%" in sent[0][1] and "98%" in sent[0][1]
    reading(ctx, 96_000)
    K.bot_tick(ctx, send, now=clock(NOW + 20), spawn=runs.append, key=KEY)
    K.bot_tick(ctx, send, now=clock(NOW + 30), spawn=runs.append, key=KEY)
    assert len(sent) == 2 and "96%" in sent[1][1]
    ctx.db.kv[K.KV_SUB] = json.dumps({**K.parse(sub(85_000), clock()), "reset": int(RESET + 30 * 86400)})
    K.bot_tick(ctx, send, now=clock(NOW + 40), spawn=runs.append, key=KEY)
    assert len(sent) == 3                                                 # a new month: told again
    assert all(KEY not in t for _, t in sent) and len(runs) == 1          # fresh readings: no extra reads


def test_80_and_95_crossed_together_are_two_messages():
    ctx, sent = Ctx(), []
    reading(ctx, 99_000)
    for i in range(3):
        K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + i), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 2


def test_bot_says_once_the_key_cant_read_usage():
    ctx, sent = Ctx(), []
    ctx.db.kv[K.KV_SUB] = json.dumps({"noperm": True, "checked_at": int(NOW)})
    for i in range(3):
        K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + i), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 1 and "User" in sent[0] and "Calls carry on" in sent[0]


def test_bot_tells_ray_once_when_the_voice_is_refused_and_once_when_it_is_back():
    ctx, sent = Ctx(), []
    reading(ctx, 10)
    K.note_refused_all(ctx, f"ElevenLabs refused: quota_exceeded {KEY}", clock())
    for i in range(3):
        K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + i), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 1 and "Calls are paused" in sent[0] and "never uses another voice" in sent[0]
    assert "Piper" not in sent[0] and KEY not in sent[0]
    assert K.voice_block(ctx).startswith(K.BLOCK_REASON)
    K.note_resumed(ctx, clock(NOW + 600))
    assert K.voice_block(ctx) is None
    for i in range(3):
        K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + 601 + i), spawn=lambda fn: None,
                   key=KEY)
    assert len(sent) == 2 and "calls have resumed" in sent[1]
    K.note_refused_all(ctx, "HTTP 402", clock(NOW + 900))
    K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + 901), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 3


def test_no_elevenlabs_key_no_reads_no_messages(monkeypatch):
    monkeypatch.setattr(K, "_voice_key", lambda ctx: (None, {}))
    runs = []
    assert K.bot_tick(Ctx(), lambda *a, **k: runs.append(a), now=clock(), spawn=runs.append) == [] and not runs


# ------------------------------------------------------------------------------------------ credits a call
def test_characters_sent_to_the_voice_are_counted_with_the_models_rate():
    pol = A.VoicePolicy("eleven_flash_v2_5", {})
    [(_, spoken)] = A.speak_transforms("eleven_flash_v2_5", (), count=pol.spoke)
    out = asyncio.run(spoken("[laughs] Hiya, it's Sarah from ConstFix."))
    assert pol.stats["tts_chars"] == len(out) and pol.stats["tts_credits_est"] == round(len(out) * 0.5, 1)
    backup = A.VoicePolicy(None, {})                                      # Piper: characters, no credits
    backup.sink = pol
    backup.spoke("Sorry, where were we?")
    assert pol.stats["tts_chars"] == len(out) + 21 and pol.stats["tts_credits_est"] == round(len(out) * 0.5, 1)
    m = pol.metrics()
    assert m["tts_chars"] == pol.stats["tts_chars"] and "tts_credits_est" in m


def test_the_call_end_records_the_whole_calls_credits():
    src = inspect.getsource(A)
    assert "heard.update(voice_metrics(services))" in src


# ------------------------------------------------------------------------------------------ refusals
def test_refusal_reasons():
    assert "quota" in A.refusal_reason("received 1008 (policy violation) quota_exceeded")
    assert A.refusal_reason("connection reset by peer") is None and A.refusal_reason(None) is None

    class Resp:
        status_code = 402

    class InvalidStatus(Exception):
        response = Resp()
    assert "402" in A.refusal_reason("server rejected WebSocket connection", InvalidStatus("x"))

    class Rcvd:
        reason = "You have exceeded your character quota"

    class Closed(Exception):
        rcvd = Rcvd()
    assert A.refusal_reason("closed with an error", Closed("1008")) is not None
    why = A.refusal_reason(f"invalid_api_key {KEY}")
    assert why and KEY not in why


class FakeErrorFrame:
    def __init__(self, error, exception=None):
        self.error, self.exception = error, exception


@pytest.fixture
def pipecat_frames(monkeypatch):
    for name in ("pipecat", "pipecat.frames"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    mod = types.ModuleType("pipecat.frames.frames")
    mod.ErrorFrame = FakeErrorFrame
    monkeypatch.setitem(sys.modules, "pipecat.frames.frames", mod)


class FakeTTS:
    class Settings:
        def __init__(self, **kw):
            self.kw = kw

    def __init__(self, api_key=None, sample_rate=None, settings=None, text_transforms=None, voice_id=None):
        self.settings, self.text_transforms, self.voice_id = settings, text_transforms, voice_id
        self.errors, self.reconnects, self.is_usable, self.audio, self.interrupted = [], [], True, [], []

    async def run_tts(self, text, context_id):
        yield f"frame:{context_id}"

    async def append_to_audio_context(self, context_id, frame):
        self.audio.append(context_id)

    async def on_audio_context_interrupted(self, context_id):
        self.interrupted.append(context_id)

    async def push_error_frame(self, error, force_treat_as_permanent=False):
        self.errors.append((error.error, force_treat_as_permanent))
        if force_treat_as_permanent:
            self.is_usable = False

    async def _maybe_try_reconnect(self, error_message, report_error, error=None):
        self.reconnects.append(error_message)
        return True


class TTSAudioRawFrame:
    pass


def guarded():
    G = A.quota_watchdog(FakeTTS)
    return G(api_key=KEY, sample_rate=16000, settings=FakeTTS.Settings(voice=GRACE, model="eleven_flash_v2_5"))


def test_a_quota_error_fails_over_at_once_with_the_owed_sentence():
    async def go():
        s, hits = guarded(), []
        s.leadbot_on_fail = hits.append
        [_ async for _ in s.run_tts("Hi, it's Sarah from ConstFix.", "c1")]
        [_ async for _ in s.run_tts("Have you got two minutes?", "c2")]
        await s.append_to_audio_context("c1", TTSAudioRawFrame())          # c1 spoke; c2 didn't
        await s.push_error_frame(FakeErrorFrame("ElevenLabs API error: quota_exceeded"))
        return s, hits
    s, hits = asyncio.run(go())
    assert s.is_usable is False and s.errors[0][1] is True
    assert s.leadbot_pending == ["Have you got two minutes?"] and hits and "quota_exceeded" in hits[0]


def test_a_network_blip_is_left_to_pipecat():
    async def go():
        s = guarded()
        await s.push_error_frame(FakeErrorFrame("connection reset"))
        ok = await s._maybe_try_reconnect("connection closed, but with an error: 1006", None)
        return s, ok
    s, ok = asyncio.run(go())
    assert s.is_usable is True and s.errors == [("connection reset", False)] and ok and s.reconnects


def test_a_refused_socket_is_not_reconnected(pipecat_frames):
    async def go():
        s, reported = guarded(), []

        async def report(frame, force_treat_as_permanent=False):
            reported.append((frame.error, force_treat_as_permanent))

        class Rcvd:
            reason = "quota_exceeded"

        class Closed(Exception):
            rcvd = Rcvd()
        [_ async for _ in s.run_tts("Hello.", "c1")]
        ok = await s._maybe_try_reconnect("connection closed, but with an error", report, Closed("1008"))
        return s, reported, ok
    s, reported, ok = asyncio.run(go())
    assert ok is False and not s.reconnects and reported[0][1] is True and "quota" in reported[0][0]
    assert s.leadbot_pending == ["Hello."]


def test_barge_in_drops_the_owed_sentence():
    async def go():
        s = guarded()
        [_ async for _ in s.run_tts("Hello.", "c1")]
        await s.on_audio_context_interrupted("c1")
        await s.push_error_frame(FakeErrorFrame("HTTP 402 payment_required"))
        return s
    s = asyncio.run(go())
    assert s.leadbot_pending == [] and s.is_usable is False


# ------------------------------------------------------------------------------------------ the call's voice: ONE voice
class FakeDialogue(FakeTTS):
    """Stands in for Pipecat's ElevenLabsDialogueTTSService (V4-TTD wraps it with dialogue_watchdog)."""

    async def _handle_message(self, msg):
        pass

    async def push_error(self, error_msg, exception=None, **kw):
        self.errors.append((error_msg, kw.get("force_treat_as_permanent", False)))
        if kw.get("force_treat_as_permanent"):
            self.is_usable = False


class FakeSwitcher:
    def __init__(self, services, strategy_type=None):
        self.services, self.handlers = services, {}
        self.strategy = self

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


@pytest.fixture
def memo():
    for m in (A._ELEVEN_OK, A._RESOLVED):
        m.clear()
    yield
    for m in (A._ELEVEN_OK, A._RESOLVED):
        m.clear()


def voice(monkeypatch, pick, ctx=None, cfg=None, spawn=None):
    monkeypatch.setattr(A, "eleven_pick", lambda *a, **kw: pick)
    return A.credit_safe_voice(cfg or {}, KEY, "grace", ctx=ctx or Ctx(), cls=FakeTTS, dcls=FakeDialogue,
                               switcher=(FakeSwitcher, object), spawn=spawn or (lambda fn: None), now=clock())


def pairs(tts):
    return [(s.settings.kw.get("voice"), s.settings.kw.get("model")) for s in getattr(tts, "services", [tts])]


def test_flash_pick_is_one_voice_one_service(monkeypatch, memo):
    tts = voice(monkeypatch, (GRACE, "eleven_flash_v2_5"))
    assert not hasattr(tts, "services") and pairs(tts) == [(GRACE, "eleven_flash_v2_5")]
    assert tts.leadbot_lost is None and hasattr(tts, "leadbot_on_lost") and tts.leadbot_lazy is False


def test_v4_pick_is_dialogue_then_flash_in_the_same_voice_only(monkeypatch, memo):
    tts = voice(monkeypatch, (GRACE, "eleven_v4_turbo"))
    assert pairs(tts) == [(GRACE, "eleven_v4_turbo"), (GRACE, "eleven_flash_v2_5")]    # no Lily, no Piper
    assert type(tts.services[0]).__name__ == "LeadbotDialogueTTS" and tts.services[1] is tts.leadbot_flash
    assert tts.leadbot_flash.leadbot_lazy is True                          # no idle Flash socket
    assert all(LILY not in str(p) for p in pairs(tts))


def test_no_other_voice_anywhere_in_the_chain():
    src = inspect.getsource(A.credit_safe_voice) + inspect.getsource(A.call_voice)
    assert "lily" not in src.lower() and "piper" not in src.lower()
    assert not hasattr(A, "piper_backup")


def test_at_98_percent_a_v4_call_starts_on_flash_same_voice(monkeypatch, memo):
    ctx = Ctx()
    reading(ctx, 98_200)
    tts = voice(monkeypatch, (GRACE, "eleven_v4_turbo"), ctx=ctx)
    assert pairs(tts) == [(GRACE, "eleven_flash_v2_5")] and "98%" in tts.leadbot_voice.fallback


def test_the_locked_voice_wins(monkeypatch, memo):
    ctx = Ctx()
    ctx.db.kv[A.KV_LOCKED] = ALICE
    tts = voice(monkeypatch, (GRACE, "eleven_v4_turbo"), ctx=ctx)
    assert pairs(tts) == [(ALICE, "eleven_flash_v2_5")]                    # v4 never spoke for her: Flash
    assert "locked voice" in tts.leadbot_voice.fallback
    A._ELEVEN_OK[("model", "eleven_v4_turbo", ALICE)] = True
    tts = voice(monkeypatch, (GRACE, "eleven_v4_turbo"), ctx=ctx)
    assert pairs(tts) == [(ALICE, "eleven_v4_turbo"), (ALICE, "eleven_flash_v2_5")]
    for raw in ("alice", json.dumps({"voice_id": ALICE}), json.dumps({"voice": "alice"})):
        ctx.db.kv[A.KV_LOCKED] = raw
        assert A.locked_voice_id(ctx) == ALICE
    ctx.db.kv[A.KV_LOCKED] = ""
    assert A.locked_voice_id(ctx) is None


def test_a_stale_reading_is_refreshed_in_the_background(monkeypatch, memo):
    runs = []
    voice(monkeypatch, (GRACE, "eleven_flash_v2_5"), spawn=runs.append)
    assert len(runs) == 1                                                  # never inline


def test_flash_refused_ends_the_call_and_pauses_new_calls(monkeypatch, memo, caplog):
    ctx, ended = Ctx(), []
    tts = voice(monkeypatch, (GRACE, "eleven_flash_v2_5"), ctx=ctx)
    tts.leadbot_on_lost = ended.append
    caplog.set_level("WARNING")
    asyncio.run(tts.push_error_frame(FakeErrorFrame(f"ElevenLabs API error: quota_exceeded {KEY}")))
    assert tts.leadbot_lost and ended == [tts.leadbot_lost] and "quota" in ended[0]
    assert K.voice_block(ctx).startswith("ElevenLabs credits / voice unavailable")
    assert K.KV_QUOTA_HIT in ctx.db.kv
    assert "never another voice" in caplog.text and KEY not in caplog.text


def test_v4_refused_moves_to_flash_and_only_both_refused_ends_the_call(monkeypatch, memo):
    ctx, ended = Ctx(), []
    tts = voice(monkeypatch, (GRACE, "eleven_v4_turbo"), ctx=ctx)
    tts.leadbot_on_lost = ended.append
    lead, flash = tts.services
    asyncio.run(flash.push_error_frame(FakeErrorFrame("HTTP 402 payment_required")))   # the standby alone: not lost
    assert ended == [] and K.voice_block(ctx) is None
    flash.leadbot_failed, flash.is_usable = None, True
    asyncio.run(lead.push_error("text-to-dialogue: quota_exceeded"))
    assert ended == [] and tts.leadbot_voice.can_tag is False                # Flash, same voice, carries on
    assert K.KV_QUOTA_HIT in ctx.db.kv
    asyncio.run(flash.push_error_frame(FakeErrorFrame("HTTP 402 payment_required")))
    assert ended and K.voice_block(ctx)


def test_a_lazy_standby_opens_its_socket_only_when_used():
    class Conn(FakeTTS):
        connects = 0

        async def setup(self, setup):
            await self._connect()

        async def _connect(self):
            self.connects += 1

        async def run_tts(self, text, context_id):
            if not self.connects:
                await self._connect()
            yield "frame"
    G = A.quota_watchdog(Conn)
    lazy, eager = G(), G()
    lazy.leadbot_lazy = True
    asyncio.run(lazy.setup(None))
    asyncio.run(eager.setup(None))
    assert lazy.connects == 0 and eager.connects == 1

    async def speak():
        return [f async for f in lazy.run_tts("Sorry, where were we?", "c1")]
    asyncio.run(speak())
    assert lazy.connects == 1


def test_calls_resume_when_the_same_voice_speaks_again(monkeypatch, memo):
    ctx, seen = Ctx(), []
    monkeypatch.setattr(A, "eleven_pick", lambda *a, **kw: (GRACE, "eleven_v4_turbo"))
    monkeypatch.setattr(K, "refresh", lambda *a, **kw: None)
    A._UNBLOCK.clear()

    def probe(key, vid, model, vs):
        seen.append((vid, model))
        return (len(seen) > 1, "quota_exceeded")
    assert not A.unblock_if_speaks({}, ctx, KEY, "grace", probe=probe, now=clock()) and seen == []   # not paused
    K.note_refused_all(ctx, "quota_exceeded", clock())
    assert not A.unblock_if_speaks({}, ctx, KEY, "grace", probe=probe, now=clock(NOW + 1))
    assert seen == [(GRACE, "eleven_flash_v2_5")] and K.voice_block(ctx)    # still refused: stays paused
    assert not A.unblock_if_speaks({}, ctx, KEY, "grace", probe=probe, now=clock(NOW + 300)) and len(seen) == 1
    assert A.unblock_if_speaks({}, ctx, KEY, "grace", probe=probe, now=clock(NOW + 700))
    assert K.voice_block(ctx) is None and K.KV_RESUMED in ctx.db.kv
    ctx.db.kv[A.KV_LOCKED] = ALICE                                          # the locked voice is the one checked
    K.note_refused_all(ctx, "x", clock(NOW + 800))
    A.unblock_if_speaks({}, ctx, KEY, "grace", probe=probe, now=clock(NOW + 1400))
    assert seen[-1] == (ALICE, "eleven_flash_v2_5")


def test_the_refresh_loop_runs_the_resume_check():
    calls = []
    A.voice_refresh_loop({}, Ctx(), KEY, "grace", sleep=lambda s: None, now=clock(), rounds=2,
                         once=lambda *a: (None, None), unblock=lambda *a: calls.append(a))
    assert len(calls) == 2


def test_the_dialler_gate_says_why():
    from leadbot.voice import calls as C

    class Limits:
        def get(self, k, default=None):
            return {"enabled": True} if k == "voice" else default
    ctx = Ctx()
    ctx.paused, ctx.limits = False, Limits()
    K.note_refused_all(ctx, "quota_exceeded", clock())
    assert C.gate(ctx, test=True).startswith("ElevenLabs credits / voice unavailable")
    assert C.gate(ctx, test=False).startswith("ElevenLabs credits / voice unavailable")


def test_the_call_ends_gracefully_without_a_holding_line():
    src = inspect.getsource(A.build_pipeline)
    assert 'hasattr(tts, "leadbot_on_lost")' in src and "bridge.voice_lost = why" in src
    assert 'getattr(bridge, "voice_lost", None)' in src                    # fill_gap: no hold once it's gone
    run = inspect.getsource(A._run)
    assert "VOICE_LOST_HANGUP_S" in run and "EndFrame()" in run and "ended_voice_unavailable" in run


def test_limits_carry_the_switch():
    import yaml
    with open("config/limits.yaml") as f:
        v = yaml.safe_load(f)["voice"]
    assert float(v["eleven_cheap_at_pct"]) == 98 and "piper_backup" not in v


def test_tts_service_goes_through_the_credit_safe_chain():
    assert "credit_safe_voice(cfg, key" in inspect.getsource(A.tts_service)
