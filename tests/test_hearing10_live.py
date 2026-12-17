"""HEARING-10 17 Dec (Ray 16:44 UK: "Hearing needs to be 10/10"): what the live hearing gained - the two-pass final
words (Scribe batch on a turn with a name / address, used if it comes within the budget), the per-turn context keyterms
(what Sarah just asked), and a share of robot calls on Scribe (capped). Fake services only."""
import asyncio
import json
import time
import types

from leadbot.voice import hearing, loopback, naturalness
from tests.test_deepgram_stt import PCM_1S, XI, fake_pipecat

ON = {"stt_second_pass": True, "stt_second_budget_ms": 400, "stt_context_terms": False,
      "stt_second_model": "scribe_v2"}


def _turn(svc, F, D, final, partial=""):
    async def go():
        await svc.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        if partial:
            await svc.push_frame(F.InterimTranscriptionFrame(text=partial))
        await svc.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        t = time.monotonic()
        await svc.push_frame(F.TranscriptionFrame(final, "u", "t"))
        svc.leadbot_took = time.monotonic() - t          # the stop -> the words going on
        await asyncio.sleep(0.05)
        out = [f.text for f in svc.out if isinstance(f, F.TranscriptionFrame)]
        await svc.cleanup()
        return out
    return asyncio.run(go())


def test_a_firm_answer_gets_the_second_listen_when_it_comes_in_time(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    sent = []

    def batch(pcm, key, model, terms):
        sent.append((len(pcm), model, terms[0] if terms else None))
        time.sleep(0.1)
        return "We use Urang."
    monkeypatch.setattr(hearing, "batch_text", batch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           terms=hearing.vocab_terms({}), second=ON)
    svc.leadbot_kind = lambda: "firm"
    assert _turn(svc, F, D, "We use you rang.") == ["We use Urang."]
    assert sent and sent[0][0] >= len(PCM_1S) and sent[0][1] == "scribe_v2" and sent[0][2] == "Urang"  # firms first
    m = svc.leadbot_hearing.metrics()
    assert m["stt_second_tried"] == 1 and m["stt_second_used"] == 1 and m["stt_second_ms"][0] < 400


def test_a_late_second_listen_never_holds_the_reply(monkeypatch):
    F, D = fake_pipecat(monkeypatch)

    def slow(pcm, key, model, terms):
        time.sleep(0.7)
        return "We use Urang."
    monkeypatch.setattr(hearing, "batch_text", slow)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe", second=ON)
    svc.leadbot_kind = lambda: "firm"
    assert _turn(svc, F, D, "We use you rang.") == ["We use you rang."]
    assert 0.35 <= svc.leadbot_took < 0.55 and svc.leadbot_hearing.metrics()["stt_second_late"] == 1


def test_a_plain_answer_is_never_held_and_the_default_is_the_benchs_pick(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    calls = []
    monkeypatch.setattr(hearing, "batch_text", lambda *a, **k: calls.append(1) or "x")
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe", second=ON)
    svc.leadbot_kind = lambda: "yesno"
    assert _turn(svc, F, D, "Yeah, go on then.", partial="yeah go on") == ["Yeah, go on then."]
    assert svc.leadbot_took < 0.1                        # a short answer is never held for a second listen
    calls.clear()
    off = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second=hearing.second_settings({"stt_second_pass": False}))
    off.leadbot_kind = lambda: "email"
    assert _turn(off, F, D, "contractors at oakblock dot co dot uk") == ["contractors at oakblock dot co dot uk"]
    assert calls == []
    d = hearing.second_settings({})                      # the bench's pick: on, batch v2, 800 ms; context terms off
    assert d["stt_second_pass"] is True and d["stt_second_budget_ms"] == 800 and d["stt_context_terms"] is False
    import yaml
    with open("config/limits.yaml") as f:
        v = yaml.safe_load(f)["voice"]
    assert hearing.second_settings(v) == d


def test_the_context_keyterms_go_between_turns_once_per_question(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           terms=hearing.vocab_terms({}), second={**ON, "stt_second_pass": False,
                                                                 "stt_context_terms": True})
    msgs = []

    class WS:
        async def send(self, m):
            msgs.append(json.loads(m))
    svc._websocket = WS()
    kind = ["email"]
    svc.leadbot_kind = lambda: kind[0]

    async def go():
        await svc._context()
        await svc._context()                             # the same question: nothing more sent
        kind[0] = "firm"
        await svc._context()
        svc.leadbot_hearing.speaking = True              # never while the caller talks
        kind[0] = "yesno"
        await svc._context()
    asyncio.run(go())
    kinds = [m["message_type"] for m in msgs]
    assert kinds == ["input_audio_chunk", "update_keyterms", "input_audio_chunk", "update_keyterms"]
    assert msgs[0]["commit"] is True and msgs[1]["keyterms"][0] == "at" and msgs[3]["keyterms"][0] == "Urang"
    assert all(len(m["keyterms"]) <= 100 and sum(map(len, m["keyterms"])) <= 1000 for m in msgs[1::2])
    assert svc.leadbot_hearing.metrics()["stt_context_updates"] == 2


def test_what_sarah_asked():
    assert hearing.turn_kind("Lovely. What's the best email to send our details to?") == "email"
    assert hearing.turn_kind("Could I take an email address for that?") == "email"
    assert hearing.turn_kind("So who looks after your contractors at the moment?") == "firm"
    assert hearing.turn_kind("Have you got two minutes?") == "yesno"
    assert hearing.turn_kind("Brilliant. Is that something you handle?") == "yesno"
    assert hearing.turn_kind("We do the day-to-day repairs and maintenance.") == "open"


def test_the_words_that_fit_the_question_win():
    assert hearing.choose_words("contractors at oakblock dot co dot uk", "contractors at oak block.",
                                "email") == ("contractors at oakblock dot co dot uk", "first")
    assert hearing.choose_words("contractors at oak block", "contractors@oakblock.co.uk",
                                "email") == ("contractors@oakblock.co.uk", "second")
    assert hearing.choose_words("We use Urang.", "We use you rang.", "firm",
                                hearing.vocab_terms({})) == ("We use Urang.", "first")
    assert hearing.choose_words("Yes.", "", "yesno") == ("Yes.", "first")
    assert hearing.choose_words("", "Yes.", "yesno") == ("Yes.", "second")


def test_second_listens_are_priced_as_scribe_batch(ctx):
    c = hearing.record_spend(ctx, 3600, call_id=1, provider="scribe", usd_h=hearing.BATCH_USD_H)
    assert c == 0.25
    assert hearing.second_settings({"stt_second_pass": "off", "stt_second_budget_ms": 9999,
                                    "stt_second_model": "scribe_v3"}) == {
        "stt_second_pass": False, "stt_second_model": "scribe_v3", "stt_second_budget_ms": 3000,
        "stt_context_terms": False, "stt_filter_background": False, "stt_second_budget_email_ms": 1200}


# ---------------------------------------------------------------- robot calls: a share on Scribe, capped
class RDB:
    def __init__(self, used=0.0):
        self.used = used

    def scalar(self, sql, params=(), default=None):
        return self.used


def _rctx(used=0.0):
    from datetime import datetime, timezone
    return types.SimpleNamespace(db=RDB(used), now=lambda: datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc))


def test_a_share_of_robot_calls_hear_with_scribe_like_real_calls(monkeypatch):
    monkeypatch.setattr(loopback, "row_for_token", lambda db, tok: None)
    toks = [f"rb-{i}" for i in range(400)]
    on = [t for t in toks if loopback.robot_scribe({}, _rctx(), t)]
    assert 0.12 * len(toks) <= len(on) <= 0.28 * len(toks)                   # ~20%
    assert all(loopback.robot_scribe({}, _rctx(), t) for t in on)            # the same answer every time
    c = {"stt_provider": "auto"}
    assert loopback.call_cfg(c, _rctx(), on[0])["stt_provider"] == "auto"
    off = next(t for t in toks if t not in on)
    assert loopback.call_cfg(c, _rctx(), off)["stt_provider"] == "whisper"
    assert loopback.call_cfg(c, _rctx(used=1800), on[0])["stt_provider"] == "whisper"   # today's cap reached
    assert not any(loopback.robot_scribe({"loopback": {"scribe_share": 0}}, _rctx(), t) for t in toks)


def test_a_short_answer_is_never_held_but_batch_rescues_one_realtime_missed(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    calls = []

    def batch(pcm, key, model, terms):
        calls.append(len(pcm))
        time.sleep(0.3)
        return "Yes."
    monkeypatch.setattr(hearing, "batch_text", batch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "whisper words", provider="scribe",
                           second=hearing.second_settings({}))
    svc.leadbot_kind = lambda: "yesno"
    assert _turn(svc, F, D, "Yes.") == ["Yes."] and svc.leadbot_took < 0.1          # realtime heard it: at once
    assert calls                                                                    # (a short turn: batch asked)

    svc2 = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "whisper words", provider="scribe",
                            second=hearing.second_settings({}))
    svc2.leadbot_kind = lambda: "yesno"

    async def missed():                                  # realtime gives nothing: batch's words, not whisper's
        await svc2.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc2.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await svc2.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        await asyncio.sleep(hearing.FINALIZE_WAIT_S + 0.4)
        out = [f.text for f in svc2.out if isinstance(f, F.TranscriptionFrame)]
        await svc2.cleanup()
        return out
    assert asyncio.run(missed()) == ["Yes."]
    long_turn = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                                 second=hearing.second_settings({}))
    long_turn.leadbot_kind = lambda: "open"
    before = len(calls)

    async def long():
        await long_turn.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        for _ in range(3):
            await long_turn.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await long_turn.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        await long_turn.push_frame(F.TranscriptionFrame("we're quite happy with who we've got", "u", "t"))
        await long_turn.cleanup()
    asyncio.run(long())
    assert len(calls) == before                          # an ordinary longer turn: no second listen


def test_a_short_answer_ending_in_a_goodbye_waits_for_the_batch_words(monkeypatch):
    """Bench run 1, office babble: realtime 'No, thanks. Bye.' / 'Sorry. Hang up.' - the room's words, which could end
    the call; batch heard 'No, thanks'."""
    F, D = fake_pipecat(monkeypatch)

    def batch(pcm, key, model, terms):
        time.sleep(0.2)
        return "No, thanks."
    monkeypatch.setattr(hearing, "batch_text", batch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second=hearing.second_settings({}))
    svc.leadbot_kind = lambda: "yesno"
    assert _turn(svc, F, D, "No, thanks. Bye.") == ["No, thanks."]
    assert 0.15 < svc.leadbot_took < 0.6
    for plain in ("Yeah, go on then.", "No thanks.", "Bye."):
        assert not hearing._TAIL_END.search(plain), plain
    assert hearing._TAIL_END.search("Sorry. Hang up.") and hearing._TAIL_END.search("Okay. Not there.")


def test_the_background_filter_is_a_setting_off_until_measured(monkeypatch):
    fake_pipecat(monkeypatch)
    on = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                          second=hearing.second_settings({"stt_filter_background": True}))
    assert on.settings.kw["filter_background_audio"] is True
    off = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second=hearing.second_settings({}))
    assert "filter_background_audio" not in off.settings.kw


def test_an_address_waits_longer_for_the_batch_words_than_a_name(monkeypatch):
    F, D = fake_pipecat(monkeypatch)

    def batch(pcm, key, model, terms):
        time.sleep(1.0)
        return "info@klmlettings.com"
    monkeypatch.setattr(hearing, "batch_text", batch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second=hearing.second_settings({}))
    svc.leadbot_kind = lambda: "email"
    assert _turn(svc, F, D, "Info@k-l-andlettings.com.") == ["info@klmlettings.com"]
    firm = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                            second=hearing.second_settings({}))
    firm.leadbot_kind = lambda: "firm"
    assert _turn(firm, F, D, "We use you rang.") == ["We use you rang."]    # a name: 800 ms, then realtime's words
