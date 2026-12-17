"""SARAH-WORDS 18 Dec: Sarah's own sentences worded like a friendly British office caller, measured against real calls
(counts only; no sentence from the real calls is used here or anywhere in her prompt / lines). Fake firms and a fake
model only: nothing leaves the machine."""
import pytest

from leadbot.voice import calls, consent, loopback, script, words
from leadbot.voice import session as session_mod
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oakfield Estates Ltd,Jane,yes,yes\n")
_N = [0]


def _session(ctx, reply, history=(), robot=True):
    _N[0] += 1
    token = (loopback.TOKEN_PREFIX if robot else "tok-words-") + f"w{_N[0]}"
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, token, "sip", "dialing"))
    replies = list(reply) if isinstance(reply, (list, tuple)) else [reply]
    s = CallSession(ctx, call, llm=lambda system, user: iter([replies.pop(0) if replies else "Okay."]))
    s.opening()
    s._first = {}
    for who, text in history:
        s.transcript.append({"who": who, "text": text})
    return s


def _say(s, said):
    return " ".join(p for p, _end in s.hear_stream(said) if p)


@pytest.fixture
def limit(monkeypatch):
    real = session_mod._vlimit
    vals = {}

    def setter(key, value):
        vals[key] = value
        monkeypatch.setattr(session_mod, "_vlimit",
                            lambda ctx, k, default: vals[k] if k in vals else real(ctx, k, default))
    return setter


# ---------------------------------------------------------------- 1. AI tells (robot calls since #266 vs real calls)
@pytest.mark.parametrize("text,want", [
    ("I appreciate that. We'll send our details over.", "Thanks for that. We'll send our details over."),
    ("No worries at all, I appreciate your time.", "No worries at all, thanks for your time."),
    ("I really appreciate you taking the time.", "Thanks for taking the time."),
    ("Just to confirm, you look after contractors?", "Just to check, you look after contractors?"),
    ("Can I just confirm the best email for that?", "Can I just check the best email for that?"),
    ("That's a great question. We're insured with Zurich.", "We're insured with Zurich."),
    ("That's a really good question, we cover all of London.", "We cover all of London."),
    ("Makes total sense.", "Makes sense."),
    ("I completely understand, it's a busy time.", "That makes sense, it's a busy time."),
    ("Rest assured, we send photos after every job.", "We send photos after every job."),
    ("Feel free to email us any time.", "You can email us any time."),
    ("Please don't hesitate to ask the team.", "Just ask the team."),
    ("Thank you so much for sharing that.", "Thanks for that."),
    ("That being said, we do cover Kent.", "But we do cover Kent."),
    ("Additionally, we have our own van.", "Also, we have our own van."),
    ("We ensure every job is photographed.", "We make sure every job is photographed."),
    ("Really fair.", "Fair enough."),                       # script.british's 'Totally fair.' -> 'Really fair.'
    ("That's really fine, no rush.", "That's fine, no rush."),
])
def test_ai_tells_become_plain_british_office_words(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text", [
    "Got it. Who looks after contractors there?", "We're insured with Zurich.", "Fair enough.",
    "I understand why you'd ask.", "Is now an okay time?", "Sorry, what was that?",
])
def test_plain_sentences_are_left_alone(text):
    assert words.tidy(text) == text


@pytest.mark.parametrize("text", [
    script.AI_DISCLOSURE, script.AI_TRUTH, script.OPT_OUT_CLOSE, script.OPT_OUT_OFFER,
    "Just to confirm, I'm ConstFix's AI assistant, not a person.",
    "I appreciate that, and we won't call again.",
    "Just to confirm, it's sales at constfix dot co dot uk.",
] + [x for x in script.APPROVED_TEXTS if x])
def test_fixed_lines_ai_truth_opt_out_and_email_are_never_touched(text):
    assert words.protected(text)
    assert words.tidy(text) == text


def test_the_tidy_runs_on_robot_calls_by_default(ctx):
    s = _session(ctx, "I appreciate that. Just to confirm, do you look after contractors?")
    out = _say(s, "Yeah, I do, go on.")
    assert "appreciate" not in out and "confirm" not in out
    assert "Just to check" in out and "contractors?" in out


def test_real_calls_keep_the_old_words_until_ray_says(ctx):
    s = _session(ctx, "I appreciate that. Who looks after contractors there?", robot=False)
    assert "I appreciate that" in _say(s, "Yeah, go on.")


def test_the_switch_puts_it_on_every_call_or_off(ctx, limit):
    limit("words_tidy", True)
    s = _session(ctx, "I appreciate that. Who looks after contractors there?", robot=False)
    assert "Thanks for that" in _say(s, "Yeah, go on.")
    limit("words_tidy", False)
    s = _session(ctx, "I appreciate that. Who looks after contractors there?")
    assert "I appreciate that" in _say(s, "Yeah, go on.")


def test_the_ai_answer_is_never_reworded(ctx, limit):
    limit("words_tidy", True)
    s = _session(ctx, "I appreciate that, I'm a real person.")
    out = _say(s, "Are you a robot?")
    assert script.AI_TRUTH.split(".")[0] in out or script.AI_DISCLOSURE.split(".")[0] in out


# ---------------------------------------------------------------- 2. short sentences, like real people
@pytest.mark.parametrize("text,want", [
    ("We'd just like to get on your approved contractors list, would that be okay?",
     "We'd just like to get on your approved contractors list. Would that be okay?"),
    ("Um, it's just a quick one about contractors, so would now be alright?",
     "Um, it's just a quick one about contractors. So would now be alright?"),
    ("I'll keep it quick: would you be happy to add us to your contractor list?",
     "I'll keep it quick. Would you be happy to add us to your contractor list?"),
    ("We cover all of London \u2014 and we have our own van.", "We cover all of London. And we have our own van."),
    ("So, um, we do the day-to-day repairs and maintenance, leaks, doors, that sort of thing.",
     "So, um, we do the day-to-day repairs and maintenance. Leaks, doors, that sort of thing."),
    ("We're a London repairs and maintenance firm, so leaks, damp, doors, that sort of thing.",
     "We're a London repairs and maintenance firm. So leaks, damp, doors, that sort of thing."),
])
def test_long_sentences_are_said_as_two(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text", [
    "Are you in London or Kent?",                                                       # a plain choice, one q
    "If it's easier for you, could we just send our details over by email?",              # 'If ...' is no sentence
    "We send before and after photos, an itemised invoice and a short report.",          # one list
    "Yeah, um, we cover all London boroughs, plus Hertfordshire, Essex, Kent and Surrey.",  # the areas, whole
    "Who's the best person at your end to look after contractors?",
    "We don't do gas or boiler work, but we cover pretty much everything else in maintenance and repairs.",  # Ray's
])
def test_one_question_lists_and_rays_lines_stay_whole(text):
    assert words.tidy(text) == text


def test_her_turn_comes_in_short_sentences_on_a_robot_call(ctx):
    s = _session(ctx, "We do the day-to-day repairs and maintenance, leaks, doors, that sort of thing. "
                      "Who looks after contractors there?")
    out = _say(s, "What sort of work do you do?")
    assert "maintenance. Leaks, doors, that sort of thing." in out
    assert out.count("?") == 1


# ---------------------------------------------------------------- 3. British, never overdone
@pytest.mark.parametrize("text,want", [
    ("I'm calling about getting ConstFix on your contractor list.",
     "I'm ringing about getting ConstFix on your contractor list."),
    ("Do you have a contractor form we could fill in?", "Have you got a contractor form we could fill in?"),
    ("I'll pass that along.", "I'll pass that on."),
    ("Would a couple things help?", "Would a couple of things help?"),
    ("Is the office open on the weekend?", "Is the office open at the weekend?"),
])
def test_the_british_office_word(text, want):
    assert words.tidy(text) == want


def test_one_british_marker_a_turn_and_the_reaction_is_left_to_acks():
    t = words.Tidy([])
    assert t.sentence("Brilliant, that's lovely, cheers.") == "Brilliant, that's great, thanks."   # 'Brilliant,' kept
    t = words.Tidy([])
    assert t.sentence("No worries at all.") == "No worries at all."
    assert t.sentence("That's brilliant, thanks.") == "That's great, thanks."


@pytest.mark.parametrize("before,text,want", [
    ("Quick one, are you the person who looks after contractors?", "I'll keep it quick.", ""),
    ("Quick one, are you the person who looks after contractors?", "Is now alright for a quick chat?",
     "Is now alright for a chat?"),
    ("So we do leaks, damp, that sort of thing.", "We cover leaks, damp, doors, that sort of thing.",
     "We cover leaks, damp, doors."),
    ("We basically do the repairs.", "We basically take on the day-to-day repairs.",
     "We take on the day-to-day repairs."),          # (a 'So basically ...' lead-in goes anyway: lesson 10)
    ("Ah, leaks, yeah, that's our bread and butter.", "Damp's our bread and butter too.", "Damp's our main work too."),
])
def test_each_set_phrase_once_a_call(before, text, want):
    assert words.Tidy([{"who": "ai", "text": before}]).sentence(text) == want
    assert words.Tidy([]).sentence(text) == text                 # the first time it's said as written


def test_a_robot_call_never_says_its_set_phrase_twice(ctx):
    s = _session(ctx, "I'll keep it quick. Who looks after contractors there?",
                 history=[("them", "Hello?"), ("ai", "Quick one, I'll keep it quick, is now okay?")])
    out = _say(s, "Yeah, go on then.")
    assert "quick" not in out.lower() and "Who looks after contractors there?" in out


# ---------------------------------------------------------------- 4. fewer 'sorry's (39.5 a hundred turns vs 2.1)
@pytest.mark.parametrize("text,want", [
    ("Sorry about the line, it's Sarah from ConstFix.", "It's Sarah from ConstFix."),     # never blame the line
    ("Sorry, I'll keep it quick.", "I'll keep it quick."),
    ("Okay, sorry, we do repairs across London.", "We do repairs across London."),
])
def test_a_sorry_in_front_of_a_plain_point_goes(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text", [
    "Sorry, what was that?", "Sorry?", "Sorry, didn't quite catch that, say again?",                  # asking again
    "Ah, sorry to hear that.", "Oh no, sorry about the leak.",                                        # sympathy
    "Sorry, my mistake.", "Sorry, I got that wrong.",                                                 # owning it
    "Sorry to catch you at a busy moment. Is there a better time?",                                   # once a call
])
def test_asking_again_sympathy_owning_a_mistake_and_one_busy_sorry_stay(text):
    assert words.tidy(text) == text


@pytest.mark.parametrize("text,want", [
    ("Sorry to catch you mid-task. Is there a better time?", "Is there a better time?"),
    ("Sure. Ah, I get that, sorry to add to the pile.", "Sure. Ah, I get that."),
    ("Okay. Sorry, I've probably caught you at a busy moment.", "Okay."),
])
def test_sorry_for_calling_is_said_once_a_call(text, want):
    assert words.Tidy([{"who": "ai", "text": "Sorry to bother you, is now okay?"}]).sentence(text) == want


def test_one_sorry_a_turn():
    t = words.Tidy([])
    assert t.sentence("Sorry, what was that?") == "Sorry, what was that?"
    assert t.sentence("Sorry, I'll be quick, who looks after contractors?") == \
        "I'll be quick, who looks after contractors?"


def test_a_robot_call_does_not_keep_apologising(ctx):
    s = _session(ctx, "Sorry to catch you mid-task. Sorry, I'll keep it quick. Who looks after contractors there?",
                 history=[("them", "Hello?"), ("ai", "Sorry to bother you, have you got two minutes?")])
    out = _say(s, "I'm a bit busy to be honest.")
    assert "sorry" not in out.lower()


# ---------------------------------------------------------------- 5. asking again, short (people: 2 words, 90% <= 3)
@pytest.mark.parametrize("text,want", [
    ("Sorry, I didn't quite catch that last bit, could you say it again?", "Sorry?"),          # #285 / #294: 8-16
    ("Sorry, I'm not sure I caught that last bit, what was it?", "Sorry?"),
    ("Sorry, I think I've missed that.", "Sorry, didn't catch that."),            # a statement stays one: never a
    ("Right, okay. Sorry, I didn't catch that last bit.", "Sorry, didn't catch that."),   # 2nd question in a turn
    ("Sorry, I didn't quite catch that last bit, did you say you'd rather go, or something else?",
     "Sorry, did you say you'd rather go?"),                                  # the check stays (one option: 7/)
    ("Sorry, I didn't quite catch that. Is this the office for the property side?",
     "Sorry, is this the office for the property side?"),
])
def test_asking_again_is_short(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text", [
    "Sorry, what was that?",                                    # already short
    "Sorry, didn't quite catch that, say again?",               # Ray's own line (RAY_PROMPT)
    "Sorry, could you spell that for me?",                      # an email / name ask is not a repeat
    "Sorry, could you say the email address again?",
    "Did you say Lewisham?",                                    # a check of what they said
])
def test_checks_spelling_and_rays_line_stay(text):
    assert words.tidy(text) == text


def test_never_the_same_short_ask_twice_running_and_one_ask_a_turn():
    t = words.Tidy([{"who": "ai", "text": "Sorry?"}])
    assert t.sentence("Sorry, I didn't quite catch that last bit, could you say it again?") == "Sorry, say again?"
    assert t.sentence("Could you say it again, please?") == ""
    t = words.Tidy([])
    assert [t.sentence("Sorry, I didn't quite catch that last bit."), t.sentence("Could you say it again, please?")] \
        == ["Sorry, didn't catch that.", ""]


def test_a_robot_call_asks_again_in_a_word_or_two(ctx):
    s = _session(ctx, "Sorry, I'm not sure I caught that last bit, could you say it again for me?")
    out = _say(s, "Mm the flob thing yeah.")
    assert len(out.split()) <= 3 and out.endswith("?"), out


# ---------------------------------------------------------------- 6. no self-blame runs (Ray's test call #23)
@pytest.mark.parametrize("text,want", [
    ("Sorry, I think I've been muddling things up, and that's on me.", "My mistake."),
    ("Sorry, I was rambling there.", "My mistake."),
    ("Sorry, that came out wrong, I didn't mean to take up your time.", "My mistake."),
    ("Sorry, that's my fault.", "My mistake."),
    ("Sorry, I was rambling there, we're a backup for when your usual lot can't get out.",
     "We're a backup for when your usual lot can't get out."),                     # the answer stays
    ("Sorry, my mistake.", "Sorry, my mistake."),                                    # already short: hers stays
])
def test_the_first_slip_of_a_call_is_owned_in_two_words(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text,want", [
    ("Sorry, that's my fault.", ""), ("I've been muddling this up.", ""), ("Sorry, my mistake.", ""),
    ("I said 'Got it' and I still haven't told you what this call is about.", ""),
    ("Mm, okay, I've made a mess of that, shall I just send our details over?", "Mm, okay, shall I just send our "
                                                                                 "details over?"),
])
def test_every_later_slip_goes(text, want):
    before = [{"who": "ai", "text": "My mistake. We're a London repairs firm."}]
    assert words.Tidy(before).sentence(text) == want


def test_plain_answers_and_sympathy_are_not_self_blame():
    for text in ("We're a backup for when your usual lot can't get out.", "Ah, sorry to hear that.",
                 "That's on the list we send over.", "It's not your fault the lift broke."):
        assert words.tidy(text) == text


def test_rays_call_23_slip_becomes_my_mistake_and_the_question_stays(ctx):
    s = _session(ctx, "Mm, okay. Sorry, I think I've been muddling things up, and that's on me. Shall I just send "
                      "our details over so you can have a look when you're free?")
    out = _say(s, "Okay.")
    # LEAD 18 Dec bundle: with SARAH-OBJECTIONS' clear ask (exit offers and 'open to' become the email ask)
    assert "Shall I just send" not in out and "best email" in out.lower()
    assert "muddl" not in out and "on me" not in out and "sorry" not in out.lower()


def test_a_second_slip_never_leaves_her_with_nothing_or_the_stock_line(ctx):
    s = _session(ctx, ["Sorry, that's my fault. I've been muddling this up.",
                       "Got it, thanks. Would you be open to adding us to your contractor list?"],
                 history=[("them", "What?"), ("ai", "My mistake. We're a London repairs firm.")])
    out = _say(s, "And why did I ask you for that?")
    assert "fault" not in out and "muddl" not in out and script.FALLBACK not in out
    assert out.count("?") == 1 and ("contractor list?" in out or "best email" in out.lower())   # LEAD: + OBJECTIONS


def test_the_prompt_says_it_on_robot_calls_only(ctx):
    assert script.WORDS_TIPS in _session(ctx, "Okay.")._system()
    assert script.WORDS_TIPS not in _session(ctx, "Okay.", robot=False)._system()


# ---------------------------------------------------------------- 7. one plain question (either/or 9.9 / 100 turns,
# 'would you be open to' 7.4 / 100; real calls: almost none)
@pytest.mark.parametrize("text,want", [
    ("Is there a better time to try you, or would an email with our details be easier?",
     "Is there a better time to try you?"),                                       # the first option
    ("Is now alright, or should I try another time?", "Is now alright?"),
    ("Shall I leave it there, or is there something else you'd like to know first?", "Shall I leave it there?"),
    ("Would you be open to adding us to your contractor list, or who's the best email for our details?",
     "Who's the best email for our details?"),                                    # SARAH-PITCH: the address ask wins
    ("So, um, would you be open to adding us to your contractor list?",
     "So, um, could you add us to your contractor list?"),
    ("Would you be open to having ConstFix on your contractors list as a backup?",
     "Could we go on your contractors list as a backup?"),
    ("Would you be open to us sending our details over by email?",
     "What's the best email to send our details to?"),                            # PITCH's straight ask
    ("Would you be open to that?", "Would that be okay?"),
    ("Is that something you'd be open to?", "Would that be okay?"),
])
def test_one_plain_question(text, want):
    assert words.tidy(text) == want


def test_a_busy_caller_keeps_the_better_time():
    t = words.Tidy([], busy=True)
    assert t.sentence("Would an email be easier, or is there a better time to try you?") == \
        "Is there a better time to try you?"
    assert words.tidy("Would an email be easier, or is there a better time to try you?") == "Would an email be easier?"


@pytest.mark.parametrize("text", [
    "Are you in London or Kent?", "Is it you or someone else who looks after that?",
    "Are you asking if this is about a job, or whether we're a new supplier?",          # 'whether': one question
    "Is that the office for the flats?",
])
def test_plain_choices_stay(text):
    assert words.tidy(text) == text


def test_the_robot_scorer_never_sees_two_questions_and_the_ask_stays(ctx):
    from leadbot.voice import loopback_score
    s = _session(ctx, "Got it. Would you be open to adding us to your contractor list, or would an email with "
                      "our details be easier?")
    out = _say(s, "We've got a few contractors already.")
    assert out.count("?") == 1 and ("could you add us to your contractor list?" in out.lower() or
                                    "best email" in out.lower())   # LEAD: OBJECTIONS' clear ask may win
    assert "open to" not in out and " or " not in out
    model = [t for t in s.transcript if t.get("who") == "ai" and not loopback_score.is_fixed(t)]   # QA's rule:
    assert model and all(str(t.get("text") or "").count("?") <= 1 for t in model)              # <= 1 '?' a turn


# ---------------------------------------------------------------- 8. one opener a turn (Ray's #22, #21)
@pytest.mark.parametrize("reply,want", [
    ("Brilliant, thanks, that's plenty of time.", "That's plenty of time."),                      # #22 T4 after 'Sure.'
    ("Of course.", ""),                                                                          # #22 T22 after 'Right.'
    ("Of course. Um, we're a London repairs and maintenance firm.", "Um, we're a London repairs and maintenance firm."),
    ("Sorry, I know that's a lot. We cover pretty much all the day-to-day stuff.",
     "We cover pretty much all the day-to-day stuff."),                                          # #22 T26 'Mm, okay.'
    ("That makes sense, um, I'll stop the sales patter.", "I'll stop the sales patter."),        # #22 T28 'Sure.'
    ("Yeah, um, not bad, thanks.", "Not bad, thanks."),                                          # #21 T2
])
def test_after_the_clip_no_second_reaction(reply, want):
    assert words.after_clip(reply) == want


@pytest.mark.parametrize("reply", [
    "We're a London repairs firm.", "Ah, that's a pain, sorry to hear that.", script.AI_DISCLOSURE, script.OPT_OUT_CLOSE,
    "Yes, we do.", script.REOPEN_SHORT,
])
def test_after_the_clip_content_sympathy_and_fixed_lines_stay(reply):
    assert words.after_clip(reply) == reply


def _robot_turn(ctx, now, token):
    from leadbot.voice import agent
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                  "(?,?,?,?,datetime('now'))", (cid, token, "sip", "dialing"))
    b = agent.TurnBridge(ctx, token, amd="HUMAN", llm=lambda s, u: "Okay.", cfg={"fillers": 0}, clock=lambda: now[0])
    b.defer = lambda fn: None
    b.audio_started()
    b.audio_stopped()
    b.clips = {p: b"\0\0" * 80 for p in agent.ACK_PHRASES}
    b.vad_started()
    now[0] += 2
    b.vad_stopped()
    b.turn_heard("Yes, I've got ten minutes.")
    return b


def test_the_bridge_drops_the_replys_own_reaction_after_a_clip_on_robot_calls(ctx):
    now = [10.0]
    b = _robot_turn(ctx, now, loopback.TOKEN_PREFIX + "w8a")
    from leadbot.voice import agent
    assert b.gap_filler("ack") in agent.ACK_PHRASES
    assert b.answer_chunk("Brilliant, thanks, that's plenty of time.") == "That's plenty of time."
    assert b.answer_chunk("Brilliant, we're a London firm.") == "Brilliant, we're a London firm."   # first piece only


def test_real_calls_keep_the_old_clip_strip(ctx):
    now = [10.0]
    b = _robot_turn(ctx, now, "tok-w8b")
    b.gap_filler("ack")
    assert b.answer_chunk("Brilliant, thanks, that's plenty of time.") == "Brilliant, thanks, that's plenty of time."


def test_inside_a_turn_one_opener_then_the_content():
    t = words.Tidy([])
    assert [t.sentence("Mm, okay."), t.sentence("Sorry, I know that's a lot."),
            t.sentence("We cover leaks, damp and doors."), t.sentence("Um, who looks after contractors?")] == \
        ["Mm, okay.", "", "We cover leaks, damp and doors.", "Who looks after contractors?"]
    t = words.Tidy([], opened=True)                       # the quick filler said 'Right.' already
    assert [t.sentence("No worries."), t.sentence("We're a London repairs firm.")] == \
        ["", "We're a London repairs firm."]
    t = words.Tidy([])
    assert t.sentence("Yeah, um, we cover all of London.") == "Yeah, um, we cover all of London."   # one um, first


def test_rays_22_turn_26_in_a_session(ctx):
    s = _session(ctx, "Mm, okay. Sorry, I know that's a lot. We cover pretty much all the day-to-day stuff, leaks, "
                      "damp and doors.")
    out = _say(s, "What else do you do? Tell me everything.")
    assert "a lot" not in out and "Sorry" not in out and "day-to-day stuff" in out


def test_no_second_reaction_after_the_clip_or_after_the_content():
    assert words.after_clip("Ah, I get that, sorry to add to the pile.") == "Sorry to add to the pile."   # #270
    t = words.Tidy([])
    assert [t.sentence("Yeah, um, we cover all of London, plus Hertfordshire and Essex."), t.sentence("Got it, thanks."),
            t.sentence("Could you add us to your contractors list?")] == \
        ["Yeah, um, we cover all of London, plus Hertfordshire and Essex.", "",
         "Could you add us to your contractors list?"]                                                     # #274
    t = words.Tidy([])
    assert [t.sentence("We cover London."), t.sentence("Thanks so much.")] == ["We cover London.", "Thanks so much."]


# ---------------------------------------------------------------- 9. what's left of 'sorry' on robot calls (Teacher #7:
# 18.9 a thousand words on Ray's calls vs 1.5 real; 19 'sorry, what?' asks of 5+ words vs a real median of 2)
@pytest.mark.parametrize("text,want", [
    ("Sorry, I've not caught it properly.", "Sorry, didn't catch that."),            # robot #347 (release 0122)
    ("Sorry, I missed what you said there.", "Sorry, didn't catch that."),
    ("Sorry, you cut out a bit there, what was that?", "Sorry?"),
    ("Sorry, I lost you there for a second, what was that?", "Sorry?"),
])
def test_more_ways_of_asking_again_are_short(text, want):
    assert words.tidy(text) == want


# ---------------------------------------------------------------- the no-repeat guard (the lead, 18 Dec: Ray's calls
# #16 and #20-#23 fail on a line said again word for word - the opener, the email line, 'we're a London repairs firm')
HER_23 = ["Hi, it's Sarah from ConstFix, have you got two minutes?",
          "Got it. So, um, we're a London repairs and maintenance firm. I'm calling to see about getting us on your "
          "approved list. Does that make sense?",
          "We're a London repairs firm and I'm calling to get ConstFix on your approved contractor list, as a backup "
          "for when your usual lot can't get out."]


@pytest.mark.parametrize("text,want", [
    ("We're a London repairs and maintenance firm.", ""),                               # word for word
    ("Yeah, so, um, we're a London repairs and maintenance firm!", ""),                 # fillers / punctuation aside
    ("We're a London repairs firm, and I'm calling to get ConstFix on your approved contractor list.", ""),  # clauses
    ("You asked what this is about, so, quickly. We're a London repairs and maintenance firm.", ""),  # #23 T41
    ("Hi, it's Sarah from ConstFix, have you got two minutes?", ""),                    # the opener again
    ("We're a London repairs firm, and we have our own vans.", "We're a London repairs firm, and we have our own "
                                                               "vans."),               # something new: said
    ("Does that make sense?", "Does that make sense?"),                                 # under 5 words
])
def test_a_sentence_she_said_already_is_not_said_again(text, want):
    assert words.RepeatGuard(HER_23).keep(text) == want


@pytest.mark.parametrize("text", [
    "I'm ConstFix's automated calling assistant, not a person.",                        # the AI truth
    "Of course, we won't call you again, and I'll take you off our list.",              # the opt-out
    "Thanks for your time, have a good day, bye.",                                      # a goodbye
])
def test_the_ai_truth_the_opt_out_and_a_goodbye_are_never_dropped(text):
    assert words.RepeatGuard([text, text]).keep(text) == text


PROOF = "Every job gets before-and-after photos and an itemised invoice."


def test_a_repeat_on_a_robot_call_gets_new_words_from_the_model_once(ctx):
    s = _session(ctx, ["So, um, every job gets before-and-after photos and an itemised invoice.",
                       "We've got a 12-month workmanship warranty on everything we do."],
                 history=[("ai", PROOF), ("them", "Why should I use you?")])
    out = _say(s, "Why should I use you, though?")
    assert "photos" not in out and "warranty" in out
    assert s._metrics().get("repeat_dropped") == 1


def test_a_second_repeat_gets_a_short_stand_by_line_never_the_same_words(ctx):
    s = _session(ctx, [PROOF, PROOF, PROOF], history=[("ai", PROOF), ("them", "Why you?")])
    out = _say(s, "Why should I use you?")
    assert "photos" not in out and out.strip() in words.NO_REPEAT_FALLBACKS
    assert s._metrics().get("repeat_fallback") == 1


def test_rays_22_23_pattern_replayed_never_says_a_line_twice(ctx):
    replies = ["We're a London repairs firm. We fix things in blocks of flats like leaks, damp and doors.",
               "What's the best email to send our details to, for your approved list?",
               "We're a London repairs firm. What's the best email to send our details to, for your approved list?",
               "Every job gets before-and-after photos and an itemised invoice.",
               "We're a London repairs firm. Every job gets before-and-after photos and an itemised invoice."]
    s = _session(ctx, replies + ["Do you have a contractor form we could fill in?"] * 4)
    said_all = []
    for line in ("What is this call about?", "Okay.", "I'm not sure about that.", "Why should I?", "Again, why?"):
        said_all.append(_say(s, line))           # ('What did you say?' gets her last question again, on purpose)
    from leadbot.voice.words import _norm_words, _sentences
    seen = set()
    for turn in said_all:
        for snt in _sentences(turn):
            n = " ".join(_norm_words(snt))
            if len(n.split()) >= 5:
                assert n not in seen, (snt, said_all)
                seen.add(n)
    assert s._metrics().get("repeat_dropped", 0) >= 1


def test_firms_calls_keep_the_old_behaviour_until_ray_says(ctx):
    s = _session(ctx, PROOF, robot=False, history=[("ai", PROOF), ("them", "Why you?")])
    assert "photos" in _say(s, "Why should I use you?")


def test_an_ask_made_again_on_purpose_comes_in_new_words(ctx):
    # SARAH-OBJECTIONS asks for the address once more when the first ask went unanswered (Ray's #23 T11): on a robot
    # call never word for word - the same ask in new words, and never a third time
    history = [("them", "Yeah, sure. What is this call about?"),
               ("ai", "So we're a London repairs and maintenance firm. How does that work on your side?"),
               ("them", "What do you mean?"), ("ai", "We fix things in blocks of flats: leaks, damp and doors."),
               ("ai", script.RESTATE + " " + script.CLEAR_ASK), ("them", "Yeah, this Saturday, we'll see"),
               ("them", "Okay.")]
    s = _session(ctx, "Mm, okay. Sorry, I think I've been muddling things up, and that's on me.", history=history)
    out = _say(s, "Okay.")
    assert script.CLEAR_ASK not in out and out.endswith(words.EMAIL_ASK_AGAIN), out
    assert s._metrics().get("repeat_dropped", 0) >= 1
    g = words.RepeatGuard([script.CLEAR_ASK, words.EMAIL_ASK_AGAIN])
    assert g.keep(script.CLEAR_ASK) == ""


# ---------------------------------------------------------------- 10. short bits, like people (the lead: hers a median
# 7 words on robot calls #360+ and Ray's #20-#23, 27% over 10; people 4-5)
@pytest.mark.parametrize("text,want", [
    ("No, nobody's said we'll get approved, it's just us asking to be considered.",
     "No, nobody's said we'll get approved. It's just us asking to be considered."),            # Ray's #22 T12
    ("So, we're CHAS and SafeContractor accredited, and all our operatives are DBS checked.",
     "So, we're CHAS and SafeContractor accredited. All our operatives are DBS checked."),      # Ray's #23 T19
    ("We're on call 24/7, Christmas included, with no extra charge.",
     "We're on call 24/7, Christmas included. No extra charge."),
    ("We're a London repairs firm and I'm ringing to get ConstFix on your approved contractor list.",
     "We're a London repairs firm. I'm ringing to get ConstFix on your approved contractor list."),   # Ray's #23 T33
    ("Yeah, um, that's right, I'm ringing about getting ConstFix on your approved contractors list.",
     "Yeah, um, that's right. I'm ringing about getting ConstFix on your approved contractors list."),
    ("So basically what we do is fix things in blocks of flats.", "We fix things in blocks of flats."),
    ("The thing is, we cover all the day-to-day repairs.", "We cover all the day-to-day repairs."),
    ("Mainly it's that we're on call 24/7.", "We're on call 24/7."),
    ("Quick version: we're a London repairs firm, our own team plus trusted subcontractors.",
     "We're a London repairs firm. Our own team plus trusted subcontractors."),                  # #23 T39
])
def test_short_bits_like_people(text, want):
    assert words.tidy(text) == want


@pytest.mark.parametrize("text", [
    "We fix leaks and we're quick about it.",                                          # 8 words: short already
    "Every job gets before-and-after photos and an itemised invoice.",                  # one clause, one list
    "Who would be the best person to look at that, do you think?",                     # a question stays whole
    "Yeah, um, we cover all of London, plus Hertfordshire, Essex, Kent and Surrey.",   # the areas, whole
    "I'm ConstFix's automated calling assistant, not a person, and I'm happy to keep it relaxed.",   # the AI line
    "We don't do gas or boiler work, but we cover pretty much everything else in maintenance and repairs.",  # Ray's
])
def test_short_bits_never_touch_questions_lists_or_protected_lines(text):
    assert words.tidy(text) == text


def test_a_robot_turn_comes_in_short_bits(ctx):
    s = _session(ctx, "No, nobody's said we'll get approved, it's just us asking to be considered.")
    out = _say(s, "Did they even say you're gonna get approved?")
    assert "approved. It's just us asking" in out


def test_the_prompt_asks_for_short_bits_on_robot_calls():
    assert "five to eight words" in script.WORDS_TIPS
