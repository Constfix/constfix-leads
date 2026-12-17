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

GRACE, LILY = N.ELEVENLABS_VOICES["grace"], N.ELEVENLABS_VOICES["lily"]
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
    assert "calls on Flash to save credits" in K.line(ctx, clock())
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


def test_bot_tells_ray_once_when_every_voice_refused():
    ctx, sent = Ctx(), []
    reading(ctx, 10)
    K.note_refused_all(ctx, f"ElevenLabs refused: quota_exceeded {KEY}", clock())
    for i in range(3):
        K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + i), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 1 and "Piper" in sent[0] and KEY not in sent[0]
    K.note_refused_all(ctx, "HTTP 402", clock(NOW + 100))
    K.bot_tick(ctx, lambda t, kind=None: sent.append(t), now=clock(NOW + 101), spawn=lambda fn: None, key=KEY)
    assert len(sent) == 2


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


# ------------------------------------------------------------------------------------------ the call's voice chain
class FakePiper:
    def __init__(self, voice_id=None, text_transforms=None):
        self.voice_id, self.text_transforms, self.is_usable, self.settings = voice_id, text_transforms, True, None


class FakeSwitcher:
    def __init__(self, services, strategy_type=None):
        self.services, self.handlers = services, {}
        self.strategy = self

    def add_event_handler(self, name, fn):
        self.handlers[name] = fn


def voice(monkeypatch, pick, ctx=None, cfg=None, switcher=(FakeSwitcher, object), spawn=None):
    monkeypatch.setattr(A, "eleven_pick", lambda *a, **kw: pick)
    return A.credit_safe_voice(cfg or {}, KEY, "grace", ctx=ctx or Ctx(), cls=FakeTTS, piper_cls=FakePiper,
                               switcher=switcher, spawn=spawn or (lambda fn: None), now=clock())


def chain(sw):
    return [(getattr(s.settings, "kw", {}).get("voice"), getattr(s.settings, "kw", {}).get("model"))
            if s.settings else ("piper", s.voice_id) for s in sw.services]


def test_chain_is_the_voice_then_flash_then_lily_then_piper(monkeypatch):
    sw = voice(monkeypatch, (GRACE, "eleven_multilingual_v2"))
    assert chain(sw) == [(GRACE, "eleven_multilingual_v2"), (GRACE, "eleven_flash_v2_5"),
                         (LILY, "eleven_flash_v2_5"), ("piper", N.DEFAULTS["tts_voice"])]
    assert sw.leadbot_voice is sw.services[0].leadbot_voice
    assert all(s.leadbot_voice.sink is sw.leadbot_voice for s in sw.services[1:])
    assert "on_service_switched" in sw.handlers and hasattr(sw, "leadbot_resay")


def test_no_duplicates_when_the_call_is_already_on_flash(monkeypatch):
    sw = voice(monkeypatch, (GRACE, "eleven_flash_v2_5"))
    assert chain(sw)[:2] == [(GRACE, "eleven_flash_v2_5"), (LILY, "eleven_flash_v2_5")] and len(sw.services) == 3
    sw = voice(monkeypatch, (LILY, "eleven_flash_v2_5"))
    assert len(sw.services) == 2                                          # Lily Flash, Piper


def test_at_98_percent_the_call_starts_on_flash_in_the_same_voice(monkeypatch):
    ctx = Ctx()
    reading(ctx, 98_200)
    sw = voice(monkeypatch, (GRACE, "eleven_multilingual_v2"), ctx=ctx)
    assert chain(sw)[0] == (GRACE, "eleven_flash_v2_5") and (GRACE, "eleven_multilingual_v2") not in chain(sw)
    assert "98%" in sw.leadbot_voice.fallback


def test_a_stale_reading_is_refreshed_in_the_background(monkeypatch):
    runs = []
    voice(monkeypatch, (GRACE, "eleven_flash_v2_5"), spawn=runs.append)
    assert len(runs) == 1                                                  # never inline


def test_switching_updates_the_policy_resays_and_tells_ray_at_piper(monkeypatch, caplog):
    ctx = Ctx()
    reading(ctx, 50_000)
    sw = voice(monkeypatch, (GRACE, "eleven_multilingual_v2"), ctx=ctx)
    said = []

    async def resay(t):
        said.append(t)
    sw.leadbot_resay = resay
    first, flash, lily, piper = sw.services
    first._lb_wait = {"c9": (1.0, "Have you got two minutes?")}
    first._lb_give_up("ElevenLabs refused: quota_exceeded")
    assert "quota_exceeded" in json.loads(ctx.db.kv[K.KV_QUOTA_HIT])["why"]
    asyncio.run(sw.handlers["on_service_switched"](sw, flash))
    pol = sw.leadbot_voice
    assert said == ["Have you got two minutes?"] and pol.model == "eleven_flash_v2_5" and pol.can_tag is False
    assert "switched mid-call" in pol.fallback
    flash._lb_give_up("ElevenLabs refused: HTTP 402")
    lily._lb_give_up("ElevenLabs refused: HTTP 402")
    caplog.set_level("WARNING")
    asyncio.run(sw.handlers["on_service_switched"](sw, piper))
    assert pol.voice == "piper" and pol.model is None and K.KV_REFUSED in ctx.db.kv
    assert "Piper for the rest of this call" in caplog.text and KEY not in caplog.text


def test_no_switcher_in_this_pipecat_means_the_voice_alone(monkeypatch):
    for name in ("pipecat", "pipecat.pipeline", "pipecat.pipeline.service_switcher"):
        monkeypatch.setitem(sys.modules, name, None)
    sw = voice(monkeypatch, (GRACE, "eleven_flash_v2_5"), switcher=None)
    assert isinstance(sw, FakeTTS)


def test_piper_backup_can_be_switched_off(monkeypatch):
    sw = voice(monkeypatch, (GRACE, "eleven_multilingual_v2"), cfg={"piper_backup": False})
    assert all(s.settings for s in sw.services) and len(sw.services) == 3


def test_limits_carry_the_switches():
    import yaml
    with open("config/limits.yaml") as f:
        v = yaml.safe_load(f)["voice"]
    assert float(v["eleven_cheap_at_pct"]) == 98 and v["piper_backup"] is True


def test_tts_service_goes_through_the_credit_safe_chain():
    assert "credit_safe_voice(cfg, key" in inspect.getsource(A.tts_service)
