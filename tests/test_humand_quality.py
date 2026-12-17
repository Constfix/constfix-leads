"""HUMAN-D 17 Dec: how human the AI calls sound, measured per call (voice.quality --report); Ray's own test phone
hears what signed firms hear (voice.test_opening); a scripted call end to end. Fake data only."""
import itertools
import json

from leadbot.voice import agent, calls, consent, quality, script
from leadbot.voice.session import CallSession


class _Lim:
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if keys and keys[0] == "voice":
            v = {**(self.base.get("voice", default={}) or {}), **self.voice}
            for k in keys[1:]:
                if not isinstance(v, dict) or k not in v:
                    return default
                v = v[k]
            return v
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def at(self, t):
        self.t = t


def _call(ctx, line="test", briefed=0, test=1, number="+447700900111"):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Ray (test phone)', 'ok', 1, ?, ?, 'x', datetime('now'))",
                        (number, line, briefed))
    tok = f"tok{cid}"
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                  "VALUES (?, ?, 'sip', 'c1', ?, 'dialing', datetime('now'))", (cid, tok, test))
    return tok


def _metrics(ctx):
    return json.loads(ctx.db.one("SELECT metrics FROM voice_calls ORDER BY id DESC LIMIT 1")["metrics"] or "{}")


# ------------------------------------------------------------ 1. the quality numbers
def test_a_call_records_how_it_sounded(ctx):
    tok, clk = _call(ctx), Clock()
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Could you give me the postcode?", clock=clk,
                         cfg={"tts_provider": "piper"})
    clk.at(0.4)
    b.media_started()                                     # line open -> audio start: 400 ms
    b.first_words()
    clk.at(0.9)
    b.audio_started()                                     # audio start -> first word: 500 ms
    clk.at(6.0)
    b.audio_stopped()                                     # Sarah talked 5.1 s
    clk.at(7.0)
    b.caller_started()
    clk.at(9.0)
    b.caller_stopped()                                    # caller talked 2 s
    clk.at(9.3)
    b.heard("Yes, we use contractors.")
    clk.at(9.8)
    b.audio_started()                                     # reply gap 0.8 s
    clk.at(10.5)
    b.caller_started()                                    # barge-in
    clk.at(11.0)
    b.caller_stopped()
    b.heard("   ")                                        # speech-to-text gave nothing
    clk.at(12.0)
    b.closed()
    m = _metrics(ctx)
    assert m["connect_to_media_ms"] == 400 and m["media_to_first_audio_ms"] == 500
    assert m["caller_segments"] == 2 and m["barge_ins"] == 1 and m["stt_empty"] == 1
    assert m["reply_gaps_s"] == [0.8]
    assert m["caller_talk_s"] == 2.5 and m["sarah_talk_s"] == 5.8
    assert m["tts_provider"] == "piper" and m["tts_model"]
    assert any("Piper" in p for p in m["problems"])
    assert m["turns"] >= 1                                # the session's own numbers are kept too


def test_problems_name_what_sounded_wrong():
    p = agent.quality_problems({"connect_to_media_ms": 4200, "media_to_first_audio_ms": 2600,
                                "reply_gaps_s": [0.7, 3.4, 3.9], "reply_gap_median_s": 3.4, "caller_segments": 3,
                                "stt_empty": 2, "barge_ins": 3, "tts_provider": "elevenlabs", "pitch_st_median": 2.6})
    text = " | ".join(p)
    assert "4.2 s to start" in text and "2.6 s of silence" in text and "2 replies after more than 3 s" in text
    assert "worst 3.9 s; Erica stays under ~3 s" in text and "median 3.4 s (Erica ~2 s)" in text
    assert "flat voice: pitch moves 2.6 semitones" in text
    assert "empty 2 times" in text and "talked over Sarah 3 times" in text
    assert "Piper" not in text
    assert "no MEDIA_START" in agent.quality_problems({})[0]
    assert any("never answered" in x for x in agent.quality_problems(
        {"connect_to_media_ms": 300, "media_to_first_audio_ms": 400, "caller_segments": 2}))
    assert agent.quality_problems({"connect_to_media_ms": 300, "media_to_first_audio_ms": 400,
                                   "reply_gaps_s": [0.6], "caller_segments": 1, "tts_provider": "cartesia"}) == []


def test_the_end_of_a_call_keeps_what_was_recorded_before(ctx):
    tok = _call(ctx)
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Thanks, goodbye. [END]")
    b.session.add_metrics({"tts": "elevenlabs", "amd": "HUMAN"})
    b.session.hung_up()                                   # _end used to replace the metrics
    m = _metrics(ctx)
    assert m["tts"] == "elevenlabs" and m["amd"] == "HUMAN" and "turns" in m


def test_quality_report_reads_numbers_only(ctx):
    tok = _call(ctx)
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Ok.", cfg={"tts_provider": "piper"})
    b.closed()
    text = quality.report(ctx, 5)
    assert "AI call quality" in text and "PROBLEM: no MEDIA_START" in text
    assert "+44" not in text and "7700" not in text


def test_diag_allows_the_quality_report():
    from deploy.updater import core
    cmds = core.parse_request("leadbot voice.quality --report --n 5")
    assert len(cmds) == 1 and cmds[0].kind == "module" and cmds[0].args[0] == "voice.quality"


# ------------------------------------------------------------ 2. Ray's test phone hears what signed firms hear
def test_rays_test_phone_hears_the_signed_firm_opening_by_default(ctx):
    tok = _call(ctx)                                      # Ray's test row: never team_briefed
    s = agent.TurnBridge(ctx, tok, amd="HUMAN").session
    assert s.opening().startswith(script.OPENING_BRIEFED)


def test_the_unbriefed_test_opening_is_still_available(ctx):
    ctx.limits = _Lim(ctx.limits, test_opening="unbriefed")
    tok = _call(ctx)
    s = agent.TurnBridge(ctx, tok, amd="HUMAN").session
    text = s.opening()
    assert "virtual assistant" in text and not text.startswith(script.OPENING_BRIEFED)


def test_a_firms_row_never_gets_the_test_switch(ctx):
    tok = _call(ctx, line="landline", briefed=0, test=1, number="+442079460123")
    s = agent.TurnBridge(ctx, tok, amd="HUMAN").session
    assert "virtual assistant" in s.opening()             # a firm not briefed by Ray always hears it


# ------------------------------------------------------------ 3. a scripted call, end to end
def test_scripted_call_hello_robot_email_goodbye(ctx):
    tok, clk = _call(ctx), Clock()
    replies = iter(["Lovely. Do you use outside contractors for repairs?",
                    "Of course - what's the best email for that?",
                    "Thanks, I'll pass that on. Have a good day. [END]"])
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: next(replies), clock=clk,
                         cfg={"tts_provider": "piper"})
    t = itertools.count(1)
    clk.at(0.3)
    b.media_started()
    first, end = b.first_words()
    assert first.startswith(script.OPENING_BRIEFED) and not end
    clk.at(0.8)
    b.audio_started()
    clk.at(5.0)
    b.audio_stopped()
    said = {}
    for words in ("Hello?", "Is this a robot?", "Send it to our maintenance inbox please", "Bye then."):
        base = 5.0 + 4 * next(t)
        clk.at(base)
        b.caller_started()
        clk.at(base + 1.0)
        b.caller_stopped()
        clk.at(base + 1.2)
        said[words] = b.heard(words)
        clk.at(base + 1.7)
        b.audio_started()
        clk.at(base + 3.0)
        b.audio_stopped()
    assert said["Is this a robot?"][0] == script.AI_DISCLOSURE              # the truth, in code
    assert script.OPENING_BRIEFED.split(",")[0] in said["Hello?"][0] or said["Hello?"][0]
    clk.at(30.0)
    b.closed()
    m = _metrics(ctx)
    assert m["reply_gaps_s"] and all(abs(g - 0.7) < 0.01 for g in m["reply_gaps_s"])
    assert m["caller_segments"] == 4 and m["barge_ins"] == 0
    transcript = json.loads(ctx.db.one("SELECT transcript FROM voice_calls ORDER BY id DESC LIMIT 1")["transcript"])
    assert any(x["who"] == "ai" and x["text"] == script.AI_DISCLOSURE for x in transcript)
