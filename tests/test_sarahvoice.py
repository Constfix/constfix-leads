"""SARAH-VOICE 18 Dec 2026: how Sarah's words are spoken by the voice (Grace on eleven_v4_turbo, locked).
Lesson 1: her pace and pauses, measured on her own TTS audio the way real people's were (liveliness.pace)."""
import pytest

from leadbot.voice import agent, liveliness, quality


def _speech(rate, plan):
    """plan: [('w', s) a voiced 'word', ('q', s) quiet] -> 16-bit PCM bytes."""
    np = pytest.importorskip("numpy")
    out = []
    for kind, s in plan:
        n = int(rate * s)
        if kind == "w":
            t = np.arange(n) / rate
            out.append((np.sin(2 * np.pi * 190 * t) * 9000).astype("<i2"))
        else:
            out.append(np.zeros(n, dtype="<i2"))
    return np.concatenate(out).tobytes()


def _sentence(words, gap=0.05, word_s=0.25):
    plan = []
    for i in range(words):
        plan.append(("w", word_s))
        if i < words - 1:
            plan.append(("q", gap))
    return plan


# ---------------------------------------------------------------- lesson 1: pace and pauses like real people's
def test_pace_counts_words_a_minute_and_the_pauses_inside_her_talk():
    # two 5-word sentences with a 0.3 s pause between them (one TTS run), quiet before and after
    run = [("q", 0.2)] + _sentence(5) + [("q", 0.3)] + _sentence(5) + [("q", 0.4)]
    p = liveliness.pace([(16000, _speech(16000, run))], 10)
    talk = 10 * 0.25 + 8 * 0.05 + 0.3                     # 3.2 s from her first sound to her last
    assert abs(p["pace_wpm"] - 60 * 10 / talk) <= 6      # ~188 words a minute
    assert p["pauses_per_100w"] == 10.0                  # one pause (the short gaps between words aren't pauses)
    assert 250 <= p["pause_ms_median"] <= 350


def test_a_long_silence_inside_a_run_is_not_counted_as_talk():
    run = _sentence(5) + [("q", 1.2)] + _sentence(5)
    p = liveliness.pace([(16000, _speech(16000, run))], 10)
    talk = 10 * 0.25 + 8 * 0.05                          # the 1.2 s gap is left out, as for the human numbers
    assert abs(p["pace_wpm"] - 60 * 10 / talk) <= 6
    assert p["pauses_per_100w"] == 0.0 and "pause_ms_median" not in p


def test_pace_needs_enough_to_measure():
    assert liveliness.pace([], 40) == {}
    assert liveliness.pace([(16000, _speech(16000, _sentence(2)))], 2) == {}
    assert liveliness.pace(None, 0) == {}


def test_the_benchmarks_carry_her_pace_and_the_report_shows_it_next_to_real_people():
    seg = (16000, _speech(16000, _sentence(6) + [("q", 0.3)] + _sentence(6)))
    b = liveliness.benchmarks([1.0], ["Lovely, thanks. [softly] Who looks after your contractors at the moment?"],
                              4.0, [seg])
    assert b["pace_wpm"] > 0 and b["pauses_per_100w"] > 0
    line = quality.erica_line(b)
    assert f"{b['pace_wpm']} words a minute" in line and "real people 183-206" in line


def test_pace_off_real_people_is_named_as_a_problem():
    probs = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900, "pace_wpm": 240,
                                    "pauses_per_100w": 0.5})
    assert any("240 words a minute vs real people 183-206" in p for p in probs)
    assert any("0.5 pauses per 100 words" in p for p in probs)
    ok = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900, "pace_wpm": 196,
                                 "pauses_per_100w": 5.5})
    assert not any("words a minute" in p or "pauses per 100" in p for p in ok)


# ---------------------------------------------------------------- lesson 2: addresses, postcodes, the brand, like a person
from leadbot.voice import naturalness as N  # noqa: E402
from leadbot.voice import pronounce as P  # noqa: E402
from leadbot.voice import script as S  # noqa: E402


@pytest.mark.parametrize("text, spoken", [
    # the model writes our address as symbols: before, the voice got 'sales@Const-fix.co.uk' (a dash inside an address)
    ("You can email us at sales@constfix.co.uk.", "You can email us at sales at Const-fix, dot co dot uk."),
    ("Send it to contractors_ldn@oak-block.co.uk, please.",
     "Send it to contractors underscore ldn at oak dash block, dot co dot uk, please."),
    ("So that's j.smith@abc-estates.com?", "So that's j dot smith at abc dash estates, dot com?"),
    # already in words (Ray's close): the same small break before 'dot co dot uk'
    ("email us at sales at constfix dot co dot uk, and", "email us at sales at Const-fix, dot co dot uk, and"),
    ("Our site is www.constfix.co.uk.", "Our site is w w w dot Const-fix dot co dot uk."),
    ("71 to 75 Shelton Street, London WC2H 9JQ.", "71 to 75 Shelton Street, London W C two H, nine J Q."),
    ("SE16 4AB or E1 6AN", "S E sixteen, four A B or E one, six A N"),
    ("CHAS and SafeContractor accredited, RAMS for every job", "Chaz and SafeContractor accredited, rams for every job"),
])
def test_addresses_postcodes_and_acronyms_are_said_the_way_a_person_reads_them(text, spoken):
    assert N.speak_text(text) == spoken


def test_rays_close_is_spoken_with_its_words_unchanged():
    said = N.speak_text(S.close())
    assert "@" not in said and "sales at Const-fix, dot co dot uk" in said
    # only how it is said changes: the words (brand respelt, one comma) are the close's own
    assert said.replace("Const-fix,", "constfix").split() == S.close().split()
    assert S.wording_approved()                                 # APPROVED_TEXTS / RAY_PROMPT untouched


def test_with_the_dictionary_attached_the_brand_is_left_to_it_in_one_spelling():
    assert N.speak_text("sales@constfix.co.uk", P.COVERED) == "sales at ConstFix, dot co dot uk"
    assert N.speak_text("sales at constfix dot co dot uk", P.COVERED) == "sales at ConstFix, dot co dot uk"


def test_ordinary_sentences_and_the_read_back_are_untouched():
    for plain in ("Is that the managing agent?", "May I ask who looks after repairs?", "Order 2026, ref 12345.",
                  "I'm at the office.", "We look at it, then quote."):
        assert N.speak_text(plain) == plain
    rb = S.read_back("maintenance@harbour-estates.co.uk")          # the read-back is already chunked by commas
    assert N.speak_text(rb) == rb.replace("  ", " ")


# ---------------------------------------------------------------- lesson 3: prosody through punctuation
@pytest.mark.parametrize("text, spoken", [
    # a question the model closed with a full stop was read with a statement's falling tune
    ("Could you just tell me the one you use most often.", "Could you just tell me the one you use most often?"),
    ("Right, so who looks after your contractors at the moment.",
     "Right, so who looks after your contractors at the moment?"),
    ("Brilliant. Have you got two minutes.", "Brilliant. Have you got two minutes?"),
    ("So that's the office, is that right.", "So that's the office, is that right?"),
    ("Which company do you use for repairs.", "Which company do you use for repairs?"),
    ("Thanks. [warmly] Would that help.", "Thanks. [warmly] Would that help?"),
    # lists said, not read off a page
    ("We do leaks; doors; roofing.", "We do leaks, doors, roofing."),
    ("We cover:\n- leaks\n- doors\n- roofing", "We cover: leaks, doors, roofing"),
    ("Any doors/windows work?", "Any doors or windows work?"),
    ("We have eight vans (all London based), so we move fast.", "We have eight vans, all London based, so we move fast."),
])
def test_questions_rise_and_lists_are_said(text, spoken):
    assert N.speak_text(text) == spoken


@pytest.mark.parametrize("text", [
    "What we do is repairs and maintenance.", "What that means is we move fast.", "Do you know what, I'll send it over.",
    "Can I just say, we're fully insured.", "I was wondering who handles that.", "That's fine.", "Okay.",
    "So, um... who looks after it...", "Is that okay?", "We cover leaks, doors and roofing.",
    "Should you need anything, just email us.",
])
def test_statements_keep_their_full_stop(text):
    assert N.speak_text(text) == text


def test_no_approved_line_changes_its_tune():
    for t in S.APPROVED_TEXTS:
        assert N.question_tune(t) == t and N.list_tune(t) == t


# ---------------------------------------------------------------- lesson 4: the brand said as two words (switch)
import asyncio  # noqa: E402

import yaml  # noqa: E402

from leadbot.voice import loopback  # noqa: E402


class _Voice:
    """A stand-in voice class: keeps the text transforms it is built with."""
    def __init__(self, text_transforms=None, **kw):
        self.text_transforms = text_transforms


def _said(cfg, text):
    (_k, fn), = agent.spoken_voice(_Voice, cfg).text_transforms
    return asyncio.run(fn(text))


def test_brand_switch_robot_by_default_true_everywhere_false_never():
    assert N.brand_said({}) is None                                  # a real call, default 'robot': unchanged
    assert N.brand_said({"robot_call": True}) == "Const Fix"
    assert N.brand_said({"brand_respell": True}) == "Const Fix"
    assert N.brand_said({"brand_respell": "true"}) == "Const Fix"
    assert N.brand_said({"brand_respell": "false", "robot_call": True}) is None
    assert N.brand_said({"brand_respell": False, "robot_call": True}) is None
    assert N.brand_said(None) is None


def test_the_voice_says_the_brand_as_two_words_where_the_switch_is_on():
    opening = "Hi, it's Sarah from ConstFix, have you got two minutes?"
    assert _said({}, opening) == "Hi, it's Sarah from Const-fix, have you got two minutes?"          # real call
    assert _said({"robot_call": True}, opening) == "Hi, it's Sarah from Const Fix, have you got two minutes?"
    assert _said({"brand_respell": True}, "You can email us at sales@constfix.co.uk.") == \
        "You can email us at sales at Const Fix, dot co dot uk."
    # the dictionary (when attached) said 'Const-fix' too: with the switch on, the text no longer meets it
    assert N.speak_text(opening, P.COVERED, "Const Fix") == "Hi, it's Sarah from Const Fix, have you got two minutes?"


def test_robot_calls_are_marked_and_the_live_default_is_robot():
    class _DB:
        def one(self, *a, **k):
            return None

    class _R:
        db = _DB()
    c = loopback.call_cfg({"stt_provider": "auto", "loopback": {"scribe_share": 0}}, _R(), "rb-x")
    assert c["robot_call"] is True
    lim = yaml.safe_load(open("config/limits.yaml"))
    assert lim["voice"]["brand_respell"] == "robot"
    # the transcript and Ray's approved lines are never touched: this is the voice's text only
    assert S.wording_approved() and "Const Fix" not in " ".join(S.APPROVED_TEXTS)


def test_a_web_address_path_is_said_with_slash_not_or():
    assert N.speak_text("visit constfix.co.uk/contact-us/ today") == \
        "visit Const-fix dot co dot uk slash contact dash us today"


# ---------------------------------------------------------------- lesson 5: the pause BETWEEN her sentences
def test_the_pause_between_two_sentences_of_one_reply_is_measured():
    a = _speech(16000, [("q", 0.05)] + _sentence(4) + [("q", 0.25)])     # ends with 0.25 s of quiet
    b = _speech(16000, [("q", 0.15)] + _sentence(4) + [("q", 0.05)])     # starts with 0.15 s of quiet
    g = liveliness.sentence_gaps([(16000, a), (16000, b)], [3, 3])
    assert abs(g["sentence_gap_ms_median"] - 400) <= 30 and g["sentence_gaps"] == 1
    # a new reply (the caller spoke in between) is not a pause between her sentences
    assert liveliness.sentence_gaps([(16000, a), (16000, b)], [3, 4]) == {}
    assert liveliness.sentence_gaps([(16000, a)], [3]) == {} and liveliness.sentence_gaps([], []) == {}
    p = liveliness.pace([(16000, a), (16000, b)], 8, [3, 3])
    assert abs(p["sentence_gap_ms_median"] - 400) <= 30


def test_a_long_gap_between_sentences_is_named_and_shown_next_to_real_people():
    probs = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900,
                                    "sentence_gap_ms_median": 950})
    assert any("950 ms between her sentences vs real people ~300 ms" in p for p in probs)
    ok = agent.quality_problems({"connect_to_media_ms": 50, "media_to_first_audio_ms": 900,
                                 "sentence_gap_ms_median": 320})
    assert not any("between her sentences" in p for p in ok)
    line = quality.erica_line({"pace_wpm": 190, "pauses_per_100w": 5.0, "sentence_gap_ms_median": 420})
    assert "420 ms between her sentences (real people ~300)" in line


def test_a_call_marks_each_sentence_with_its_reply(ctx):
    from tests.test_humand_quality import Clock, _call, _metrics
    tok, clk = _call(ctx), Clock()
    b = agent.TurnBridge(ctx, tok, amd="HUMAN", llm=lambda s, u: "Lovely. Who looks after your contractors?",
                         clock=clk, cfg={"tts_provider": "elevenlabs"})
    clk.at(0.3)
    b.media_started()
    b.first_words()
    tail = _speech(16000, _sentence(5) + [("q", 0.3)])
    head = _speech(16000, [("q", 0.2)] + _sentence(5))
    b.tts_sentence()
    b.tts_audio_in(tail, 16000)                          # reply 1, sentence 1
    b.tts_sentence()
    b.tts_audio_in(head, 16000)                          # reply 1, sentence 2: a 0.5 s pause between them
    b.caller_started()
    clk.at(2.0)
    b.caller_stopped()
    b.tts_sentence()
    b.tts_audio_in(head, 16000)                          # reply 2: after the caller, not a sentence pause
    assert b.tts_marks[0] == b.tts_marks[1] != b.tts_marks[2]
    clk.at(3.0)
    b.audio_started()
    clk.at(9.0)
    b.audio_stopped()
    b.closed()
    m = _metrics(ctx)
    assert abs(m["sentence_gap_ms_median"] - 500) <= 40 and m["sentence_gaps"] == 1
    assert b.tts_segments == [] and b.tts_marks == []


# ---------------------------------------------------------------- lesson 6: expressive delivery from the turn's feeling
from leadbot.voice import delivery as D  # noqa: E402


@pytest.mark.parametrize("social_mood, md_mood, heard, pitching, want", [
    ("annoyed", None, None, True, "calm"), (None, "annoyed", "no", False, "calm"),
    ("rushed", None, None, True, "brisk"), (None, "busy", None, False, "brisk"), (None, None, "busy", False, "brisk"),
    (None, "confused", None, True, "clear"), (None, "hesitant", None, False, "clear"),
    ("stressed", None, None, False, "empathy"), (None, None, "trouble", True, "empathy"),
    ("joking", None, None, False, "light"),
    (None, None, "yes", True, "enthusiasm"), ("happy", "chatty", None, True, "enthusiasm"),
    (None, None, "no", True, None), (None, None, "info", False, None), (None, None, None, False, None),
])
def test_the_turns_feeling_comes_from_mood_and_reaction_type_comfort_first(social_mood, md_mood, heard, pitching,
                                                                           want):
    assert D.feeling(social_mood, md_mood, heard, pitching) == want


def test_each_feeling_is_a_subtle_delivery_choice():
    st = {"laughed": False, "cheered": False}
    # calm: '[calm]' first, never cheer / a laugh, no '!' for the voice
    assert D.apply(None, "Of course, I'll keep it short!", "calm", True, st) == ("[calm]", "Of course, I'll keep it short.")
    assert D.apply("[cheerfully]", "Sure!", "calm", False, st) == (None, "Sure.")
    assert D.apply("[laughs softly]", "Right.", "brisk", True, st) == (None, "Right.")
    assert D.apply(None, "Is that okay?!", "clear", True, st) == (None, "Is that okay?")
    # empathy: warmth first ('[sympathetic]' from HUMAN2 stays)
    assert D.apply(None, "That sounds like a pain.", "empathy", True, st)[0] == "[warmly]"
    assert D.apply("[sympathetic]", "Oh no.", "empathy", True, st)[0] == "[sympathetic]"
    assert D.apply(None, "Second sentence.", "empathy", False, st)[0] is None
    # enthusiasm: one bright pitch line a call, then plain
    assert D.apply(None, "We're a London repairs firm.", "enthusiasm", False, st, pitch_line=True)[0] == "[cheerfully]"
    assert st["cheered"] is True
    assert D.apply(None, "We do the day-to-day stuff.", "enthusiasm", False, st, pitch_line=True)[0] is None
    assert D.apply(None, "Lovely.", "enthusiasm", True, {"cheered": False}, pitch_line=False)[0] is None
    # plain turns and a joke add nothing new (HUMAN2's one soft laugh stays theirs)
    assert D.apply(None, "Okay.", None, True, {}) == (None, "Okay.")
    assert D.apply(None, "Ha, fair enough!", "light", True, {}) == (None, "Ha, fair enough!")


def test_calm_is_only_spoken_where_the_switch_is_on():
    real = agent.VoicePolicy("eleven_v4_turbo", {})
    rob = agent.VoicePolicy("eleven_v4_turbo", {"robot_call": True})
    ray = agent.VoicePolicy("eleven_v4_turbo", {"robot_or_test": True})
    on = agent.VoicePolicy("eleven_v4_turbo", {"expressive": True})
    off = agent.VoicePolicy("eleven_v4_turbo", {"expressive": False, "robot_or_test": True})
    flash = agent.VoicePolicy("eleven_flash_v2_5", {"expressive": True})
    assert D.CALM not in real.allow and D.CALM not in off.allow and flash.allow == ()
    assert D.CALM in rob.allow and D.CALM in ray.allow and D.CALM in on.allow
    assert N.voice_tags("[calm] Of course.", True, [2], ray.allow)[0] == "[calm] Of course."
    assert N.voice_tags("[calm] Of course.", True, [2], real.allow)[0] == "Of course."
    assert N.lesson_on({"robot_or_test": True}, "brand_respell") and N.brand_said({"robot_or_test": True})


@pytest.mark.social_on
@pytest.mark.expressive_on
def test_an_annoyed_caller_hears_her_calm_and_the_transcript_stays_as_written(ctx, monkeypatch):
    from leadbot.voice.session import CallSession
    from tests.test_human2_social import _started
    real = CallSession._switch
    monkeypatch.setattr(CallSession, "_switch",
                        lambda self, key, default: True if key == "expressive" else real(self, key, default))
    s = _started(ctx, ["Of course, I'll be really quick! We just want to be on your contractors list."])
    said, _ = s.hear("Not another sales call.")
    assert said.startswith("[calm] ") and "!" not in said
    assert "[" not in s.transcript[-1]["text"] and "quick!" in s.transcript[-1]["text"]    # her words as written


@pytest.mark.social_on
@pytest.mark.expressive_on
def test_with_the_switch_off_nothing_changes(ctx, monkeypatch):
    from leadbot.voice.session import CallSession
    from tests.test_human2_social import _started
    real = CallSession._switch
    monkeypatch.setattr(CallSession, "_switch",
                        lambda self, key, default: False if key == "expressive" else real(self, key, default))
    s = _started(ctx, ["Of course, I'll be really quick! We just want to be on your contractors list."])
    said, _ = s.hear("Not another sales call.")
    assert "[calm]" not in said and "quick!" in said


def test_pitch_movement_and_pace_are_measured_per_delivery():
    flat = _tone_run(200, 202)
    lively = _tone_run(160, 300)
    per = liveliness.by_delivery([(16000, flat), (16000, lively), (16000, flat)], {1: "cheerfully"},
                                 {0: 4, 1: 4, 2: 4})
    assert per["cheerfully"]["sentences"] == 1 and per["plain"]["sentences"] == 2
    assert per["cheerfully"]["pitch_st"] > 7 > 1 > per["plain"]["pitch_st"]
    assert 150 <= per["plain"]["wpm"] <= 170                # 4 words in 1.5 s of sound = 160 a minute
    assert liveliness.by_delivery([(16000, flat)], {}, {}) == {}
    line = quality.erica_line({"delivery": per})
    assert "by delivery: cheerfully" in line and "plain" in line


def test_the_bridge_labels_each_run_with_the_tag_the_voice_spoke(ctx):
    from tests.test_humand_quality import Clock, _call
    b = agent.TurnBridge(ctx, _call(ctx), amd="HUMAN", llm=lambda s, u: "Okay.", clock=Clock(),
                         cfg={"tts_provider": "elevenlabs"})
    b.tts_sentence()
    b.tts_audio_in(_tone_run(200, 202), 16000)
    for w in ("[calm]", "Of", "course,", "I'll", "be", "quick."):
        b.tts_text_in(w)
    b.tts_sentence()
    b.tts_audio_in(_tone_run(200, 202), 16000)
    b.tts_text_in("Thanks.")
    assert b.tts_labels == {0: "calm"} and b.tts_words == {0: 5, 1: 1}


def _tone_run(f0_from, f0_to, rate=16000, s=1.5):
    np = pytest.importorskip("numpy")
    n = int(rate * s)
    f0 = np.geomspace(f0_from, f0_to, n)
    ph = 2 * np.pi * np.cumsum(f0) / rate
    x = sum((0.5 / k) * np.sin(k * ph) for k in range(1, 8))
    return (np.clip(x, -1, 1) * 12000).astype("<i2").tobytes()


def test_rays_test_phone_call_builds_its_voice_with_the_robot_lessons():
    class _S:
        def _robot_or_test(self):
            return True

    class _B:
        session = _S()
    assert agent.own_test_phone(_B()) is True
    assert agent.own_test_phone(object()) is False
    import inspect
    src = inspect.getsource(agent)
    assert 'build_services({**c, "robot_or_test": True}, ctx)' in src


# ---------------------------------------------------------------- lesson 7: a reply as ONE v4 utterance
class _Pol:
    def __init__(self, model="eleven_v4_turbo", flow=True):
        self.model, self.flow, self.stats = model, flow, {}


def _utt(pol, frames=True):
    from pipecat.frames import frames as F
    from pipecat.utils.text.base_text_aggregator import TextType
    pushed = []

    async def push(f):
        pushed.append(f)
    fr = (F.AggregatedTextFrame, F.LLMFullResponseStartFrame, F.LLMFullResponseEndFrame, TextType) if frames else None
    return agent.Utterance(push, pol, F.TTSSpeakFrame, fr), pushed


def _kinds(pushed):
    return [(type(f).__name__, getattr(f, "text", None)) for f in pushed]


def test_a_flowing_reply_is_one_utterance_and_its_first_sentence_goes_at_once():
    pytest.importorskip("pipecat")
    u, pushed = _utt(_Pol())

    async def run():
        await u.say("Brilliant, thanks.")
        assert _kinds(pushed) == [("LLMFullResponseStartFrame", None), ("AggregatedTextFrame", "Brilliant, thanks.")]
        await u.say("Who looks after your contractors?")
        await u.end()
        await u.end()                                    # once only (after a barge-in, and again at the reply's end)
    asyncio.run(run())
    assert _kinds(pushed) == [("LLMFullResponseStartFrame", None), ("AggregatedTextFrame", "Brilliant, thanks."),
                              ("AggregatedTextFrame", "Who looks after your contractors?"),
                              ("LLMFullResponseEndFrame", None)]
    assert pushed[1].text_type == "sentence"


@pytest.mark.parametrize("pol, frames", [(_Pol(flow=False), True), (_Pol(model="eleven_flash_v2_5"), True),
                                         (None, True), (_Pol(), False)])
def test_off_flash_or_an_older_pipecat_keep_a_sentence_an_utterance(pol, frames):
    pytest.importorskip("pipecat")
    u, pushed = _utt(pol, frames)

    async def run():
        await u.say("Brilliant, thanks.")
        await u.say("Who looks after your contractors?")
        await u.end()
    asyncio.run(run())
    assert _kinds(pushed) == [("TTSSpeakFrame", "Brilliant, thanks."),
                              ("TTSSpeakFrame", "Who looks after your contractors?")]


def test_v4_giving_up_mid_reply_closes_the_utterance_and_says_the_rest_a_sentence_at_a_time():
    pytest.importorskip("pipecat")
    pol = _Pol()
    u, pushed = _utt(pol)

    async def run():
        await u.say("Brilliant, thanks.")
        pol.model = "eleven_flash_v2_5"                  # failover_voice's on_fail
        await u.say("Who looks after your contractors?")
        await u.end()
    asyncio.run(run())
    assert [k for k, _ in _kinds(pushed)] == ["LLMFullResponseStartFrame", "AggregatedTextFrame",
                                              "LLMFullResponseEndFrame", "TTSSpeakFrame"]
    assert pol.stats["flow_replies"] == 1


def test_the_flow_switch_is_robot_calls_and_rays_phone_on_v4_only():
    assert agent.VoicePolicy("eleven_v4_turbo", {"robot_call": True}).flow is True
    assert agent.VoicePolicy("eleven_v4_turbo", {"robot_or_test": True}).flow is True
    assert agent.VoicePolicy("eleven_v4_turbo", {}).flow is False                       # a firm's call
    assert agent.VoicePolicy("eleven_v4_turbo", {"voice_flow": True}).flow is True
    assert agent.VoicePolicy("eleven_v4_turbo", {"voice_flow": False, "robot_call": True}).flow is False
    assert agent.VoicePolicy("eleven_flash_v2_5", {"voice_flow": True}).flow is False
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["voice_flow"] == "robot"
    import inspect
    src = inspect.getsource(agent.build_pipeline)
    say = src[src.index("async def say(text):"):src.index("await speak_turn(")]
    assert "await speak((lead.strip()" in say and "TTSSpeakFrame((lead" not in say
    assert src.index("await end_flow()") < src.index("await proc.push_frame(EndFrame())")


def _ttd_messages(frames, flush_each):
    """The real Pipecat Text to Dialogue service (our LeadbotDialogueTTS on it) fed `frames`, on a stand-in socket:
    every message it sends."""
    pytest.importorskip("pipecat")
    import json as _json

    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.services.elevenlabs.dialogue.tts import ElevenLabsDialogueTTSService as Dlg

    class WS:
        state = None

        def __init__(self):
            self.sent = []

        async def send(self, m):
            self.sent.append(_json.loads(m))

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(3600)

    cls = agent.dialogue_watchdog(Dlg, stall_s=60, flush_each=flush_each)
    svc = cls(api_key="x", settings=Dlg.Settings(voice="v", model="eleven_v4_turbo"))
    ws = WS()

    async def connect():
        svc._websocket = ws
        await svc._on_websocket_connected()

    async def disconnect():
        svc._websocket = None
    svc._connect, svc._disconnect = connect, disconnect

    class Src(FrameProcessor):
        async def process_frame(self, f, d):
            await super().process_frame(f, d)
            await self.push_frame(f, d)

    worker_cls, runner_cls, params_cls = agent.pipeline_runtime()

    async def main():
        w = worker_cls(Pipeline([Src(), svc]), params=params_cls())
        r = agent.make_runner(runner_cls)

        async def drive():
            await asyncio.sleep(0.4)
            await w.queue_frames(frames)
            await asyncio.sleep(0.8)
            await w.cancel()
        await asyncio.wait_for(asyncio.gather(agent.run_worker(r, w), drive()), 15)
    asyncio.run(main())
    return [m for m in ws.sent if m.get("context_id") != "pipecat-keepalive"]


def test_on_v4_the_reply_is_one_context_flushed_sentence_by_sentence():
    from pipecat.frames import frames as F
    from pipecat.utils.text.base_text_aggregator import TextType
    sent = _ttd_messages([F.LLMFullResponseStartFrame(),
                          F.AggregatedTextFrame("Brilliant, thanks.", TextType.SENTENCE),
                          F.AggregatedTextFrame("Who looks after your contractors?", TextType.SENTENCE),
                          F.LLMFullResponseEndFrame()], flush_each=True)
    ctxs = {m["context_id"] for m in sent}
    inputs = [m["inputs"][0] for m in sent if "inputs" in m]
    assert len(ctxs) == 1 and sum(1 for m in sent if "voices" in m) == 1          # one utterance
    assert [i["new_turn"] for i in inputs] == [True, False]                       # the tune carries on
    kinds = ["input" if "inputs" in m else "flush" if m.get("flush") else "close" if m.get("close_context") else
             "voices" for m in sent]
    assert kinds[:4] == ["voices", "input", "flush", "input"]                      # sentence 1 generated at once
    assert kinds[-1] == "close"


def test_before_each_sentence_was_its_own_context_starting_afresh():
    from pipecat.frames import frames as F
    sent = _ttd_messages([F.TTSSpeakFrame("Brilliant, thanks.")], flush_each=False)
    inputs = [m["inputs"][0] for m in sent if "inputs" in m]
    assert inputs and inputs[0]["new_turn"] is True and sent[-1].get("close_context")


def test_pitch_resets_at_sentence_joins_and_inside_a_reply():
    def tone(f0, s=0.6, rate=16000):
        np = pytest.importorskip("numpy")
        t = np.arange(int(rate * s)) / rate
        x = sum((0.5 / k) * np.sin(2 * np.pi * k * f0 * t) for k in range(1, 6))
        return (np.clip(x, -1, 1) * 12000).astype("<i2").tobytes()
    quiet = bytes(int(16000 * 0.3) * 2)
    # a sentence a run: the next one starts 3.2 st higher (the tune starts afresh)
    r = liveliness.pitch_resets([(16000, tone(200) + quiet), (16000, quiet[:3200] + tone(240))], [2, 2])
    assert r["joins"] == 1 and abs(r["join_reset_st_median"] - 3.2) < 0.4
    # one run with a pause: it carries on a little lower
    r = liveliness.pitch_resets([(16000, tone(200) + quiet + tone(190))], [2])
    assert r["resets"] == 1 and "joins" not in r and abs(r["reset_st_median"] + 0.9) < 0.4
    assert liveliness.pitch_resets([(16000, tone(200) + quiet), (16000, tone(240))], [2, 3]) == {}
    line = quality.erica_line({"reset_st_median": -0.9, "resets": 3, "flow_replies": 2})
    assert "pitch -0.9 st after a pause x3" in line and "one utterance a reply" in line


def test_the_live_v4_voice_flushes_each_sentence_only_where_the_flow_switch_is_on():
    import inspect
    src = inspect.getsource(agent.dialogue_tts)
    assert "lead.leadbot_flush_each = _flow_cfg(cfg)" in src
    assert agent._flow_cfg({"robot_or_test": True}) and not agent._flow_cfg({})


# ---------------------------------------------------------------- lesson 8: fewer little pauses (Teacher #12)
@pytest.mark.parametrize("text, spoken", [
    ("So, um, who looks after your contractors?", "So um who looks after your contractors?"),
    ("Brilliant, thanks. So, um, quick question: who handles it?",
     "Brilliant thanks. So um quick question: who handles it?"),
    ("Yeah, so, basically, we do the day-to-day repairs, leaks, doors, that sort of thing.",
     "Yeah so basically we do the day-to-day repairs, leaks, doors, that sort of thing."),
    ("Fair enough, um, how do new firms get added?", "Fair enough um how do new firms get added?"),
    ("Okay, so we, um... do repairs.", "Okay so we um do repairs."),
    ("We do leaks... and doors.", "We do leaks, and doors."),
    ("[warmly] Oh, lovely, thanks.", "[warmly] Oh lovely thanks."),
    # Ray #21 / #22: a short reaction runs into its sentence, as people say it
    ("Fair point, I'll be quicker.", "Fair point I'll be quicker."),
    ("Okay, fair enough, let's restart properly.", "Okay fair enough let's restart properly."),
    ("Mm, okay. Ask away, what would you like to know?", "Mm okay. Ask away, what would you like to know?"),
    ("Thanks, bye.", "Thanks bye."),
])
def test_filler_and_opener_commas_go_so_she_doesnt_bumble(text, spoken):
    assert N.light_pauses(text) == spoken


@pytest.mark.parametrize("text", [
    "No, that's fine.", "Yes, I am.", "We cover London, Essex and Kent.", "So it's you, then?",
    "You can email us at sales at Const-fix, dot co dot uk, and if you'd rather we didn't call again, just say.",
    "Hi, it's Sarah from ConstFix, have you got two minutes?",
])
def test_meaning_commas_lists_names_and_addresses_keep_their_pause(text):
    assert N.light_pauses(text) == text


def test_approved_lines_keep_every_word_and_the_cues_are_counted():
    import re as _re
    for t in S.APPROVED_TEXTS:                           # punctuation only: the words never change
        assert _re.findall(r"[\w'@.{}]+", N.light_pauses(t).replace(",", " ")) == \
            _re.findall(r"[\w'@.{}]+", t.replace(",", " "))
    for t in (S.AI_DISCLOSURE, S.AI_TRUTH, S.OPENING_BRIEFED, S.OPENING_UNBRIEFED):   # who she is: untouched
        assert N.light_pauses(t) == t
    assert N.pause_cues("So, um, who looks after it, then? We do leaks... and doors - all of it.") == (5, 15)
    before = N.pause_cues("Yeah, so, basically, um, we do repairs, leaks, doors.")[0]
    after = N.pause_cues(N.speak_text("Yeah, so, basically, um, we do repairs, leaks, doors.", light=True))[0]
    assert (before, after) == (6, 2)


def test_light_pauses_only_where_the_switch_is_on_and_the_cues_reach_the_metrics():
    from pipecat.frames import frames as F  # noqa: F401 - Pipecat present (spoken_voice's text transforms)
    said = lambda cfg: _said(cfg, "So, um, who looks after your contractors?")   # noqa: E731
    assert said({}) == "So, um, who looks after your contractors?"                      # a firm's call: as before
    assert said({"robot_or_test": True}) == "So um who looks after your contractors?"   # Ray's phone / robots
    assert said({"light_pauses": True}) == "So um who looks after your contractors?"
    assert said({"light_pauses": False, "robot_call": True}) == "So, um, who looks after your contractors?"
    pol = agent.VoicePolicy("eleven_v4_turbo", {})
    pol.spoke("So, um, who looks after it?")
    assert pol.metrics()["voice_cues_per_100w"] == round(100 * 2 / 6, 1)
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["light_pauses"] == "robot"


def test_a_bare_reaction_is_never_turned_into_a_question():
    # lesson 3's tag-question rule read 'Mm, okay.' as '..., okay?' - a reaction said as a question (found on Ray #21)
    for r in ("Mm, okay.", "Oh, right.", "Right, okay.", "Yeah, right.", "Ah, okay."):
        assert N.speak_text(r) == r
    assert N.speak_text("So that's the office, is that right.") == "So that's the office, is that right?"


def test_on_rays_calls_21_and_22_the_cues_fall_toward_real_peoples_pauses():
    lines = ["Yeah, um, not bad, thanks for asking. We're a London repairs and maintenance firm, our own team plus "
             "trusted subcontractors, 24/7, even Christmas Day.",
             "Fair point, I'll be quicker. Um, our operatives are all DBS checked. So you've got that covered on site.",
             "Okay, fair enough, let's restart properly.", "Mm, okay. Ask away, what would you like to know?",
             "Sure. That makes sense, um, I'll stop the sales patter.",
             S.close()]
    words = sum(N.pause_cues(N.speak_text(t))[1] for t in lines)
    before = sum(N.pause_cues(N.speak_text(t))[0] for t in lines)
    after = sum(N.pause_cues(N.speak_text(t, light=True))[0] for t in lines)
    assert 100 * before / words > 12 and 100 * after / words < 8      # real people ~6 pauses per 100 words
