"""SARAH-HEARING 18 Dec: Sarah hears people as well as a person would. Fake services and made-up lines only.

Lesson 1 - Ray's call #19: 'Myself' and 'Urang.' were checked as possible mishearings. The speech-to-text's own word
confidence (Scribe's logprob) now says whether a short line was heard; the thresholds come from 11,407 real calls
(hearing.SURE_P / NAME_SURE_P / UNSURE_P / NAME_UNSURE_P)."""
import asyncio
import math

import pytest

from leadbot.voice import hearing, naturalness, script
from tests.test_brain_listen import _session
from tests.test_deepgram_stt import PCM_1S, XI, fake_pipecat


def _p(*pairs):
    return [(w, p) for w, p in pairs]


# ---------------------------------------------------------------- lesson 1: the thresholds
@pytest.mark.parametrize("text, probs, want", [
    ("Myself.", _p(("Myself.", 0.62)), "sure"),               # a right one-word answer (median 0.87, p10 0.48)
    ("Urang.", _p(("Urang.", 0.35)), "sure"),                 # a name alone: right names are heard low (median 0.66)
    ("We use Urang.", _p(("We", 0.97), ("use", 0.9), ("Urang.", 0.24)), "sure"),
    ("Yes.", _p(("Yes.", 0.12)), "unsure"),                   # under 0.20: 0.5% of right one-word answers
    ("Urang.", _p(("Urang.", 0.06)), "unsure"),               # a name under 0.10
    ("Yes.", _p(("Yes.", 0.35)), None),                       # in between: the text rules decide, as before
    ("No, not really.", _p(("No,", 0.99), ("not", 0.41), ("really.", 0.97)), None),
])
def test_how_sure_the_hearing_is_of_a_short_line(text, probs, want):
    assert hearing.doubt(text, probs) == want


def test_long_lines_and_changed_words_are_left_to_the_text_rules():
    long = "We have got our own team for all of that really"
    assert hearing.doubt(long, [(w, 0.99) for w in long.split()]) is None       # more than CONF_MAX_WORDS
    assert hearing.doubt("We use Urang.", _p(("We", 0.9), ("use", 0.9), ("you", 0.9), ("rang.", 0.9))) is None
    assert hearing.doubt("Myself.", []) is None


def test_scribe_logprobs_become_probabilities_and_spacing_is_skipped():
    words = [{"text": "Myself", "type": "word", "logprob": math.log(0.62)}, {"text": " ", "type": "spacing"},
             {"text": "(laughs)", "type": "audio_event", "logprob": -0.1}, {"text": "me", "logprob": 0.0},
             {"text": "x", "type": "word"}]
    got = hearing.word_probs(words)
    assert [w for w, _ in got] == ["Myself", "me"] and abs(got[0][1] - 0.62) < 1e-6 and got[1][1] == 1.0


def test_the_thresholds_are_the_measured_ones():
    # lowered for names: one in three right names said alone are under 0.5 in the real calls
    assert hearing.NAME_SURE_P < hearing.SURE_P and hearing.NAME_UNSURE_P < hearing.UNSURE_P
    assert (hearing.SURE_P, hearing.NAME_SURE_P, hearing.UNSURE_P, hearing.NAME_UNSURE_P) == (0.5, 0.2, 0.2, 0.1)


# ---------------------------------------------------------------- lesson 1: the misheard flags
def test_a_confident_short_answer_or_name_is_not_a_mishearing():
    her = "And are you the one who looks after the contractors there?"
    assert script.maybe_misheard("Urang.", her)                       # the text rule alone: short, off the topic
    assert not script.maybe_misheard("Urang.", her, "sure")
    assert not script.surely_misheard("Urang.", True, her, "sure")
    assert script.maybe_misheard("Mm, purple.", "Have you got two minutes?")
    assert not script.maybe_misheard("Mm, purple.", "Have you got two minutes?", "sure")


def test_a_confident_fragment_or_odd_question_is_still_checked():
    assert script.maybe_misheard("and up.", None, "sure")             # her own echo can be heard 'confidently'
    assert script.surely_misheard("So what am I talking about?", False, None, "sure")


def test_the_call_takes_a_confident_name_at_face_value(ctx):
    s = _session(ctx, ["Got it, thanks."])
    s._say("ai", "Do you mostly look after blocks in London?")
    list(s.hear_stream("Urang.", heard="sure"))
    entry = next(t for t in s.transcript if t["who"] == "them")
    assert entry.get("heard") == "sure" and entry.get("note") != "unsure"
    assert not s._unclear(entry) and not s._surely_misheard(entry) and not s._odd(entry)


def test_the_call_checks_words_the_hearing_doubts(ctx):
    s = _session(ctx, ["Sorry, was that a yes?"])
    s._say("ai", "Have you got two minutes?")
    list(s.hear_stream("Yes.", heard="unsure"))
    entry = next(t for t in s.transcript if t["who"] == "them")
    assert entry.get("note") == "unsure" and s._unclear(entry)


@pytest.mark.parametrize("said", ["Are you a robot?", "Take me off your list."])
def test_doubt_never_touches_an_ai_question_or_an_opt_out(ctx, said):
    s = _session(ctx, ["Sorry, what was that?"])
    s._say("ai", "Have you got two minutes?")
    list(s.hear_stream(said, heard="unsure"))
    entry = next(t for t in s.transcript if t["who"] == "them")
    assert entry.get("note") != "unsure"


# ---------------------------------------------------------------- lesson 1: the live hearing
def _turn(svc, F, D, final, words):
    async def go():
        await svc.process_frame(F.VADUserStartedSpeakingFrame(), D.DOWNSTREAM)
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        await svc.process_frame(F.VADUserStoppedSpeakingFrame(), D.DOWNSTREAM)
        fr = F.TranscriptionFrame(final, "u", "t")
        fr.result = {"text": final, "words": words}
        await svc.push_frame(fr)
        await asyncio.sleep(0.05)
        await svc.cleanup()
    asyncio.run(go())


def test_scribe_sends_word_confidence_and_the_turn_is_judged(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second={"stt_second_pass": False})
    assert svc.kw.get("include_timestamps") is True                  # the words come with their logprob
    _turn(svc, F, D, "Myself.", [{"text": "Myself.", "type": "word", "logprob": math.log(0.7)}])
    col = svc.leadbot_hearing
    assert col.doubt_for("Myself.") == "sure" and col.doubt_for("Myself, me.") is None
    assert col.metrics()["stt_heard_sure"] == 1
    off = hearing.make_stt({**naturalness.settings({}), "stt_word_conf": False}, XI, lambda pcm: "",
                           provider="scribe")
    assert "include_timestamps" not in off.kw


def test_a_whisper_turn_has_no_confidence_claim():
    col = hearing.TurnCollector(provider="scribe")
    col.started()
    col.audio(PCM_1S)
    col.final("Urang.", [("Urang.", 0.9)])
    col.stopped()
    col.take()
    assert col.doubt_for("Urang.") == "sure"
    col.started()
    col.audio(PCM_1S)
    col.stopped()
    col.take_audio()                                                 # the next turn went through whisper
    assert col.doubt_for("Urang.") is None


def test_the_bridge_hands_the_hearings_judgement_to_the_call(ctx):
    from tests.test_ackguard import Clock, _bridge
    b = _bridge(ctx, Clock(), "tokSH1")
    col = hearing.TurnCollector(provider="scribe")
    col.final("Urang.", [("Urang.", 0.33)])
    col.take()
    b.hearing = col
    b.heard("Urang.")
    them = [t for t in b.session.transcript if t["who"] == "them"]
    assert them[-1]["text"] == "Urang." and them[-1].get("heard") == "sure"
    b.heard("Fine, go on then, what is it?")                         # not the hearing's words: no claim
    assert "heard" not in [t for t in b.session.transcript if t["who"] == "them"][-1]


# ---------------------------------------------------------------- lesson 2: Scribe's punctuation inside an address
@pytest.mark.parametrize("heard, want", [
    ("Contractors, underscore, London, at ABC Estates, dot co dot UK.", "contractors_london@abcestates.co.uk"),
    ("Maintenance, hyphen, team at Riverside Homes dot com.", "maintenance-team@riversidehomes.com"),
    ("Maintenance - team at riverside homes dot com.", "maintenance-team@riversidehomes.com"),
    ("Works dot. Orders at maple court dot org dot uk", "works.orders@maplecourt.org.uk"),
    ("Info at K. L. M. Lettings dot com.", "info@klmlettings.com"),
    ("Info at KLM lettings. Com.", "info@klmlettings.com"),
    ("Maintenance at Greenway property. Com.", "maintenance@greenwayproperty.com"),
])
def test_scribes_punctuation_inside_an_address_is_read_right(heard, want):
    assert script.email_in(heard) == want


@pytest.mark.parametrize("heard, want", [
    ("info at klm lettings dot com. Is that okay?", "info@klmlettings.com"),     # a sentence after it: not the domain
    ("contractors@oakblock.co.uk. Thanks.", "contractors@oakblock.co.uk"),
    ("No - it's info at klm lettings dot com", "info@klmlettings.com"),           # a dash before the name: no hyphen
    ("Send it to contractors at oakblock dot co dot uk.", "contractors@oakblock.co.uk"),
])
def test_what_already_worked_still_does(heard, want):
    assert script.email_in(heard) == want


# lesson 2b: what the bench's own heard words (17:55 run, --detail email) showed the parser getting wrong
@pytest.mark.parametrize("heard, want", [
    ("Facilities at the Pembroke Group, Coe, UK. All one word.", "facilities@thepembrokegroup.co.uk"),
    ("Maintenance-team of Riversidehomes.com", "maintenance-team@riversidehomes.com"),
    ("It's admin, A, E, M, I, and well, at worstgate dot London.", None),       # was 'and@worstgate.london'
    ("Work.org is at maplecourt.org.uk", None),                                  # was 'is@maplecourt.org.uk'
])
def test_the_bench_lines_the_parser_got_wrong(heard, want):
    assert script.email_in(heard) == want


@pytest.mark.parametrize("heard", ["We are part of oakblock.co.uk group", "I'm the head of riversidehomes.com"])
def test_of_is_only_at_after_a_mailbox_name(heard):
    assert script.email_in(heard) is None


# ---------------------------------------------------------------- lesson 3: what a background filter must cut / keep
@pytest.mark.parametrize("said, heard, want", [
    ("No thanks.", "No, thanks. Bye.", (1, 0)),            # the room's goodbye added to their answer (HEARING-11)
    ("Okay.", "Okay. Not there.", (2, 0)),
    ("No thanks.", "No thanks.", (0, 0)),
    ("Yes.", "Um, yes.", (0, 0)),                          # a filler in front is no tail
    ("We use Urang for most of it.", "We use for most of it.", (0, 1)),
    ("No thanks.", "", (0, 2)),
])
def test_room_tails_and_lost_words(said, heard, want):
    from leadbot.voice import hearbench
    assert hearbench.tail_and_lost(said, heard) == want


def test_the_bench_counts_tails_and_lost_words_per_option():
    from leadbot.voice import hearbench
    rows = [{"option": "rt_v2", "cond": "noise", "id": "s1", "cat": "short", "ref": "No thanks.",
             "hyp": "No, thanks. Bye.", "ms": 170, "hits": {}},
            {"option": "rt_v2_fb", "cond": "noise", "id": "s1", "cat": "short", "ref": "No thanks.",
             "hyp": "No thanks.", "ms": 170, "hits": {}},
            {"option": "rt_v2_fb", "cond": "clean", "id": "s2", "cat": "short", "ref": "Yes, go on.",
             "hyp": "Yes.", "ms": 170, "hits": {}}]
    s = hearbench.summarise(rows)
    assert (s["rt_v2"]["noise"]["tail_words"], s["rt_v2"]["noise"]["lost_words"]) == (1, 0)
    assert (s["rt_v2_fb"]["noise"]["tail_words"], s["rt_v2_fb"]["all"]["lost_words"]) == (0, 2)
    text = "\n".join(hearbench.table({"summary": s, "conditions": ["clean", "noise"]}))
    assert "room tails" in text and "rt_v2_fb" in text


# ---------------------------------------------------------------- lesson 4: whisper's own doubt (robot calls)
def test_whisper_doubts_a_garbled_short_turn_but_never_vouches_for_one():
    wh = hearing.WhisperHeard()
    wh.heard([(" Highl on the set.", -2.1)])                          # exp(-2.1) = 0.12: under UNSURE_P
    assert wh.doubt_for("Highl on the set.") == "unsure" and wh.unsure == 1
    wh.heard([(" Caron.", -0.05)])                                   # confidently wrong: no claim either way
    assert wh.doubt_for("Caron.") is None
    wh.heard([(" Highl on the set.", -2.1)])
    assert wh.doubt_for("Hang on a sec.") is None                    # not the words whisper gave


def test_whisper_doubt_is_robot_calls_only_by_default():
    assert hearing.whisper_doubt_on({}, robot=True) and not hearing.whisper_doubt_on({}, robot=False)
    assert hearing.whisper_doubt_on({"stt_whisper_doubt": True}, robot=False)
    assert not hearing.whisper_doubt_on({"stt_whisper_doubt": "false"}, robot=True)


def test_the_whisper_wrapper_reports_the_kept_segments_confidence():
    from leadbot.voice import agent
    import types
    segs = [types.SimpleNamespace(text=" Highl on the set.", avg_logprob=-2.1, no_speech_prob=0.1),
            types.SimpleNamespace(text=" you", avg_logprob=-0.2, no_speech_prob=0.95)]      # dropped: no speech
    fake = types.SimpleNamespace(transcribe=lambda audio, **kw: (iter(segs), None))
    w = agent._FastWhisper(fake)
    got = []
    w._heard = got.append
    out, _ = w.transcribe([0.0] * 16000)
    list(out)
    assert got == [[(" Highl on the set.", -2.1)]]


def test_the_bridge_uses_whispers_doubt_when_no_hosted_hearing(ctx):
    from tests.test_ackguard import Clock, _bridge
    b = _bridge(ctx, Clock(), "tokSH4")
    b.hearing = None
    b.whisper_heard = hearing.WhisperHeard()
    b.whisper_heard.heard([(" Highl on the set.", -2.1)])
    b.heard("Highl on the set.")
    them = [t for t in b.session.transcript if t["who"] == "them"]
    assert them[-1].get("note") == "unsure"


# ---------------------------------------------------------------- 5: Ray's call #20 and robot #307
HER_WHO = ("Sure. Brilliant, thanks. So, um, we do repairs and maintenance across London, things like leaks, damp and "
           "doors. Who looks after your contractors at the moment?")
HER_EMAIL = ("That's really helpful. Um, what's the best email address for your contractor forms, so we can send our "
             "details over?")


@pytest.mark.parametrize("said", ["My self Mino", "Myself, Mino.", "My self", "I look after it."])
def test_myself_and_a_name_is_the_answer_not_a_mishearing(said):
    assert not script.maybe_misheard(said, HER_WHO)                 # #20 T9 got 'Sorry, what was that?'


def test_a_line_that_doesnt_answer_the_email_ask_is_checked():
    assert script.maybe_misheard("We have an agreement", HER_EMAIL)  # #20 T15: was 'why should I agree with you?'
    for fine in ("We already have contractors.", "We don't give those out.", "Send it to info at abc dot com",
                 "Not really.", "Why should I?", "We've got a portal.", "Hang on a sec."):
        assert not script.maybe_misheard(fine, HER_EMAIL), fine
    assert not script.maybe_misheard("We have an agreement", "Is now an okay time for a quick word?")


@pytest.mark.parametrize("heard, want", [("Please call in.", "Who's calling, please?"),
                                         ("Who's call in?", "Who's calling, please?"),
                                         ("Please call in tomorrow.", "Please call in tomorrow.")])
def test_whos_calling_heard_as_please_call_in(heard, want):
    assert hearing.fix_words(heard)[0] == want                       # robot #307 (gatekeeper)


# ---------------------------------------------------------------- 6: 'Sorry?' like people, not 'Got it, thanks.'
def _robot_session(ctx, replies):
    from leadbot.voice import loopback
    s = _session(ctx, replies)
    ctx.db.execute("UPDATE voice_calls SET token=? WHERE id=?", (loopback.TOKEN_PREFIX + "sh6", s.call_id))
    s.call = {**dict(s.call), "token": loopback.TOKEN_PREFIX + "sh6"}
    return s


def test_sorry_when_the_hearing_doubts_their_words_on_a_robot_call(ctx):
    s = _robot_session(ctx, ["Got it, thanks. Who looks after your contractors?"] * 3)
    s._say("ai", "Have you got two minutes?")
    reply, end = s.hear("Highl on the set.", unsure=True)
    assert reply == "Sorry?" and not end
    reply2, _ = s.hear("Purple sat.", unsure=True)                   # never 'Sorry?' twice running: the model
    assert reply2 != "Sorry?"


def test_no_sorry_on_real_calls_until_switched_on(ctx):
    s = _session(ctx, ["Got it, thanks. Who looks after your contractors?"])
    s._say("ai", "Have you got two minutes?")
    reply, _ = s.hear("Highl on the set.", unsure=True)
    assert reply != "Sorry?"


def test_sorry_never_takes_the_place_of_the_ai_answer(ctx):
    s = _robot_session(ctx, ["Okay."])
    s._say("ai", "Have you got two minutes?")
    reply = " ".join(c for c, _ in s.hear_stream("Are you a robot?", heard="unsure") if c)
    assert reply.strip() != "Sorry?" and ("AI" in reply or "assistant" in reply.lower()), reply


# ---------------------------------------------------------------- 7: Ray's call #23 (Scribe, real phone)
HER_EMAIL23 = "Great, um, so you're the one who decides. What's the best email address to send our details to?"
HER_GOTIT = "You're right, I'm sorry. I said \"Got it\" and I still haven't told you what this call is about."


def test_t20_tank_me_is_thank_me_but_a_tank_stays_a_tank():
    assert hearing.fix_words("Why did you tank me?")[0] == "Why did you thank me?"
    assert hearing.fix_words("Tank you.")[0] == "Thank you."
    assert hearing.fix_words("Fill the tank you said?")[0] == "Fill the tank you said?"
    assert hearing.fix_words("The water tank me and him fixed")[0] == "The water tank me and him fixed"


def test_t16_what_did_he_say_is_asking_her_again_never_a_mishearing(ctx):
    assert hearing.fix_words("What did he say?")[0] == "What did you say?"
    assert hearing.fix_words("What did he say about the price?")[0] == "What did he say about the price?"
    s = _robot_session(ctx, ["We're a London repairs firm, calling about your contractor list."])
    s._say("ai", "We're a backup for when your usual lot can't get out.")
    reply = " ".join(c for c, _ in s.hear_stream("What did he say?", heard="unsure") if c)
    them = [t for t in s.transcript if t["who"] == "them"][-1]
    assert them.get("note") != "unsure" and reply.strip() != "Sorry?"


def test_t12_yeah_and_no_answer_to_the_email_ask_gets_sorry(ctx):
    said = "Yeah, this Saturday, we'll see"
    assert script.surely_misheard(said, False, HER_EMAIL23)
    for fine in ("Yeah.", "Yeah, sure.", "Yeah, we already have contractors", "Okay, I'll have to check.",
                 "Yeah, send it to info at abc dot com"):
        assert not script.maybe_misheard(fine, HER_EMAIL23), fine
    s = _robot_session(ctx, ["Ah, fair enough, no rush at all."])
    s._say("ai", HER_EMAIL23)
    reply, _ = s.hear(said)
    assert reply == "Sorry?"


def test_t30_here_you_have_is_checked_but_not_here_still_fits():
    assert script.maybe_misheard("Here you have.", HER_GOTIT)
    for fine in ("He's not here.", "Nobody's there.", "There you go.", "Is Sarah there?"):
        assert not script.maybe_misheard(fine, HER_GOTIT), fine


# ---------------------------------------------------------------- 8: 'Sorry?' only when it really was unclear
@pytest.mark.parametrize("said", ["Okay, waiting.", "Correct.", "Let me see.", "One moment.", "Give me one second.",
                                  "You're welcome.", "Okay, got it.", "Thank you very much.", "Excuse me.",
                                  "Okay, so.", "I'm listening.", "No problem."])
def test_everyday_short_replies_are_not_unclear(said):
    her = "So I'm calling to see about getting us on your approved contractor list. Who would be the best person?"
    assert not script.maybe_misheard(said, her)                      # Ray #21 T28 'Okay, waiting.' was unclear


@pytest.mark.parametrize("said", ["Oay.", "Ye.", "And then.", "Purple sat.", "Highl on the set."])
def test_garbled_or_cut_off_lines_are_still_unclear(said):
    assert script.maybe_misheard(said, "Have you got two minutes?")


def test_okay_waiting_gets_no_sorry(ctx):
    s = _robot_session(ctx, ["So, we're a London repairs firm. Would you be open to adding us to your list?"])
    s._say("ai", "Let me just explain quickly.")
    reply, _ = s.hear("Okay, waiting.")
    assert reply != "Sorry?"


def test_short_turns_log_their_confidence_numbers_never_words():
    col = hearing.TurnCollector(provider="scribe")
    col.final("Okay, waiting.", [("Okay,", 0.93), ("waiting.", 0.41)])
    col.take()
    col.final("We use Urang.", [("We", 0.97), ("use", 0.9), ("Urang.", 0.24)])
    col.take()
    assert col.doubt_for("We use Urang.") == "sure"
    m = col.metrics()
    assert m["stt_short_conf"] == [[2, 0.41, None], [3, 0.9, 0.24]] and m["stt_heard_used"] == 1
    assert "Urang" not in str(m["stt_short_conf"])


# ---------------------------------------------------------------- 9: Ray's #24 - audio in, no words ever came back
def test_scribe_not_connected_a_second_after_the_audio_means_whisper_for_the_call(monkeypatch):
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "whisper heard this", provider="scribe",
                           second={"stt_second_pass": False})
    svc._websocket = None                                            # the socket never opened
    t = {"now": 100.0}
    svc.leadbot_hearing.clock = lambda: t["now"]

    async def go():
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        svc._connect_check()
        assert not svc.leadbot_hearing.dead                          # not yet: 0 s
        t["now"] += hearing.CONNECT_WAIT_S + 0.1
        svc._connect_check()
        await svc.cleanup()
    asyncio.run(go())
    col = svc.leadbot_hearing
    assert col.dead and "not connected" in col.dead_why and col.connected is False
    assert col.metrics()["stt_provider"].startswith("whisper") and "not connected" in col.metrics()["stt_fallback"]


def test_an_open_socket_is_left_alone(monkeypatch):
    import types
    F, D = fake_pipecat(monkeypatch)
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           second={"stt_second_pass": False})
    svc._websocket = types.SimpleNamespace(state=types.SimpleNamespace(name="OPEN"))
    t = {"now": 100.0}
    svc.leadbot_hearing.clock = lambda: t["now"]

    async def go():
        await svc.process_frame(F.InputAudioRawFrame(audio=PCM_1S, sample_rate=16000), D.DOWNSTREAM)
        t["now"] += 5
        svc._connect_check()
        await svc.cleanup()
    asyncio.run(go())
    assert not svc.leadbot_hearing.dead


def test_three_speech_segments_and_no_words_is_flagged_and_switches_to_whisper(ctx):
    from leadbot.voice import agent
    from tests.test_ackguard import Clock, _bridge
    b = _bridge(ctx, Clock(), "tokSH9", gate=False)
    b.hearing = hearing.TurnCollector(provider="scribe")
    for _ in range(agent.DEAF_SEGMENTS):
        b.vad_started()
        b.vad_stopped()
    assert b.stt_deaf and b.hearing.dead and "no words" in b.hearing.dead_why
    ev = ctx.db.one("SELECT data FROM events WHERE type='voice_stt_deaf' ORDER BY id DESC LIMIT 1")
    assert ev is not None and '"switched_to_whisper": true' in ev["data"]
    assert '"vad_stops": 0' in ev["data"] and '"audio_s": 0.0' in ev["data"]    # where the words were lost
    assert agent.call_hearing(b)["stt_deaf"] == 1


def test_words_coming_back_is_never_deaf(ctx):
    from leadbot.voice import agent
    from tests.test_ackguard import Clock, _bridge
    b = _bridge(ctx, Clock(), "tokSH9b", gate=False)
    b.hearing = hearing.TurnCollector(provider="scribe")
    b.transcripts = 1
    for _ in range(agent.DEAF_SEGMENTS + 2):
        b.vad_started()
        b.vad_stopped()
    assert not getattr(b, "stt_deaf", False) and not b.hearing.dead
