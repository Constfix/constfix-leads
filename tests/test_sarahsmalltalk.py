"""SARAH-SMALLTALK 18 Dec - the social bits of a call, measured against real calls (AIxBlock home-service set, numbers
only; no sentence from it is used here): greetings back, 'how are you?', thanks and goodbyes, a caller's joke.
New lead-facing behaviour sits behind limits voice.smalltalk (default 'robot': robot calls only until Ray OKs it).
Hard lines pinned here too: 'are you a robot?' still gets the AI line, and she never claims a day of her own.
Fake data only: no network, no phone."""
import pytest
import yaml

from leadbot.voice import calls, consent, gatekeeper, loopback, script, social
from leadbot.voice.session import CallSession

pytestmark = pytest.mark.social_on
_N = iter(range(10 ** 6))


def _session(ctx, replies, robot=True, briefed=1, seen=None, model=False):
    """model=True: the model path for 'how are you?' (as when lesson 4's in-code answer doesn't apply)."""
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management Ltd', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (f"+44207946{next(_N):04d}", briefed))
    tok = (loopback.TOKEN_PREFIX if robot else "tok-st-") + str(cid)
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 0, 'dialing', datetime('now'))", (cid, tok))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    s = CallSession(ctx, call_id, llm=llm)
    if model:
        s._hello_back = lambda said: False
    return s


def _notes(seen):
    return [line for line in seen[-1][1].splitlines() if line.startswith("Note:")]


# ---------------------------------------------------------------- lesson 1: 'how are you?'
@pytest.mark.parametrize("said, hay, how", [
    ("Hi Sarah, how are you?", True, False), ("Hello, how's it going?", True, False),
    ("Oh hi Sarah, you alright?", True, False), ("Hiya, yeah not bad, how are you?", True, True),
    ("Good thanks, how are you doing?", True, True), ("Hope you're well.", True, False),
    ("Yeah, good thanks.", False, True), ("Not great, to be honest.", False, True), ("Fine thanks.", False, True),
    ("How are you going to get to our sites?", False, False), ("Are you alright with that?", False, False),
    ("Good morning, who's calling?", False, False), ("Well, we use a couple of firms.", False, False),
    ("Yes, go on.", False, False),
])
def test_a_how_are_you_and_how_they_are_are_read_from_their_words(said, hay, how):
    assert social.greeting_q(said) is hay, said
    assert social.says_how(said) is how, said


@pytest.mark.parametrize("text, asks, stripped", [
    ("Good thanks, and you?", True, "Good thanks."), ("I'm good, thanks, how are you?", True, "I'm good, thanks."),
    ("How are you?", True, ""), ("And yourself?", True, ""), ("Good, thanks.", False, "Good, thanks."),
    ("Who looks after your contractors?", False, "Who looks after your contractors?"),
])
def test_her_ask_back_is_found_and_can_be_taken_off(text, asks, stripped):
    assert social.asks_how(text) is asks
    assert (social.strip_ask_back(text) if asks else text) == stripped


def test_how_are_you_is_a_hello_not_a_yes_to_two_minutes(ctx):
    seen = []
    s = _session(ctx, ["Hi! I'm good, thanks, how are you? So, I'm calling about getting ConstFix on your contractor "
                       "list."], seen=seen, model=True)
    s.opening()
    said, end = s.hear("Hi Sarah, how are you?")
    notes = " ".join(_notes(seen))
    assert "They've said yes" not in notes and "now the short pitch" not in notes      # old: pitch now
    assert "They asked how you are" in notes and "ask it back" in notes and "stop there" in notes
    assert "no life of your own" not in notes                                            # old: the stiff AI frame
    assert "then why you're calling in one line" not in notes
    assert said == "Hi! I'm good, thanks, how are you?" and not end
    assert not s._time_ok()                               # 'two minutes?' is still open: checked after the hello


def test_an_ignored_how_are_you_gets_good_thanks_first(ctx):
    s = _session(ctx, ["So, I'm calling about getting ConstFix on your contractor list. Have you got two minutes?"], model=True)
    s.opening()
    said, _ = s.hear("Hello, how's it going?")
    assert said.startswith("Good, thanks. So, I'm") and "ConstFix on your contractor list" in said     # (WORDS may
    # say 'ringing' for 'calling'); SARAH-FLOW (Ray's test call #23): the opening asked the time - never again
    assert "two minutes" not in said


def test_ask_back_once_never_over_their_news_and_never_unasked(ctx):
    s = _session(ctx, ["Good, thanks, how are you?"], model=True)
    s.opening()
    assert s.hear("Hiya, yeah not bad, how are you?")[0] == "Good, thanks."          # they said how they are
    s2 = _session(ctx, ["Good thanks, and you?", "Brilliant. So we're a London repairs firm.",
                        "Good, thanks. How are you?"], model=True)
    s2.opening()
    assert s2.hear("Hi Sarah, how are you?")[0] == "Good thanks, and you?"
    s2.hear("Yeah fine thanks, go on.")
    assert s2.hear("Sorry, how are you, did you say?")[0] == "Good, thanks."          # never asked back twice
    s3 = _session(ctx, ["Great, how are you today? We're a London repairs firm."], model=True)
    s3.opening()
    said, _ = s3.hear("Yes, go on.")
    assert "how are you" not in said.lower()                                          # never the cold-call opener


def test_their_answer_gets_a_warm_word_then_business(ctx):
    seen = []
    s = _session(ctx, ["Good thanks, and you?", "Good stuff. So we do repairs for blocks in London."], seen=seen, model=True)
    s.opening()
    s.hear("Hi Sarah, how are you?")
    s.hear("Yeah, good thanks.")
    notes = " ".join(_notes(seen))
    assert "They've answered your 'how are you?'" in notes and "Don't ask how they are again" in notes
    seen2 = []
    s2 = _session(ctx, ["Good, and you?", "Oh no, sorry to hear that."], seen=seen2, model=True)
    s2.opening()
    s2.hear("How are you?")
    s2.hear("Not great, to be honest.")
    assert "They're not great" in " ".join(_notes(seen2))


def test_a_day_of_her_own_is_never_said(ctx):
    for bad in ("Good thanks, busy day here!", "My day's been lovely.", "I've had a quiet morning.",
                "It's been a long week for me."):
        assert social.own_day(bad), bad
    for ok in ("Sounds like you've had a busy day.", "Have a good day.", "Good, thanks."):
        assert not social.own_day(ok), ok
    s = _session(ctx, ["Good thanks, busy day here! And you?"], model=True)
    s.opening()
    assert s.hear("Hi Sarah, how are you?")[0] == "Good, thanks. And you?"


def test_the_ai_answer_still_wins_over_a_hello(ctx):
    s = _session(ctx, ["Good thanks, and you?"])
    s.opening()
    said, _ = s.hear("Hi, how are you? Are you a robot?")
    assert said == script.disclosure_for("Are you a robot?")


def test_real_calls_keep_the_old_behaviour_until_ray_oks_it(ctx):
    assert yaml.safe_load(open("config/limits.yaml"))["voice"]["smalltalk"] == "robot"
    seen = []
    s = _session(ctx, ["So, I'm calling about getting ConstFix on your contractor list."], robot=False, seen=seen)
    s.opening()
    said, _ = s.hear("Hello, how's it going?")
    assert not said.startswith("Good, thanks.") and "They asked how you are" not in " ".join(_notes(seen))


def test_fine_thanks_to_her_and_you_is_an_answer_not_a_goodbye(ctx):
    seen = []
    s = _session(ctx, ["Good thanks, and you?", "Glad to hear it. So, we're a London repairs firm, and I'm calling about "
                       "getting on your contractor list."], seen=seen, model=True)
    s.opening()
    s.hear("Hi Sarah, how are you?")
    said, end = s.hear("Fine thanks.")                    # old: read as 'okay, thanks' - pitch dropped, the close
    assert not end and "contractor list" in said and not s._closing()
    assert "wrapping up" not in " ".join(_notes(seen))


# ---------------------------------------------------------------- lesson 2: goodbyes
def _talked(ctx, robot=True, replies=()):
    s = _session(ctx, list(replies), robot=robot)
    s.opening()
    s._say("them", "Yes, go on.")
    s._say("ai", "We're a London repairs firm, we'd love to be on your contractor list.")
    return s


@pytest.mark.parametrize("said, lead", [("Okay, thanks. Bye.", "Thank you."), ("Not today, thanks.", "Thank you."),
                                        ("Sorry, I've got to go. Bye.", "No problem."),
                                        ("Okay, have a good day. Bye.", "You too."),
                                        ("Lovely, thanks, have a good Christmas!", "Thank you, you too.")])
def test_their_goodbye_is_mirrored_before_rays_close(ctx, said, lead):
    s = _talked(ctx)
    text, end = s.hear(said)
    close = script.close(None, thanked=script.thanks_in(lead))
    assert end and text == f"{lead} {close}"                                   # old: the close alone
    assert script.opt_out_offered(text) and "sales at constfix dot co dot uk" in text   # Ray's close, whole
    assert text.lower().endswith("bye.") and text.count("Thank") <= 1          # never thanks twice
    assert s.transcript[-1]["note"] == "close: the caller said goodbye"


def test_a_wish_after_her_close_is_wished_back(ctx):
    s = _talked(ctx, replies=["Okay, no problem. [END]"])
    s._close()
    assert s._close_said_bye()
    text, end = s.hear("Thanks, have a lovely Christmas!")
    assert end and text == "You too, bye!"                                      # old: '' - the line just went down
    s2 = _talked(ctx)
    s2._close()
    assert s2.hear("Thanks, bye.") == ("", True)                                # a plain bye: hers was the last word


def test_the_ai_answer_and_opt_out_still_come_first_at_a_goodbye(ctx):
    s = _talked(ctx)
    text, _ = s.hear("Are you a robot? Anyway, bye.")
    assert text.startswith(script.disclosure_for("Are you a robot?")) and "No problem" not in text
    s2 = _talked(ctx)
    text2, end2 = s2.hear("Don't call us again. Bye.")
    assert end2 and "No problem" not in text2 and "Thank you." not in text2.split(".")[0]


def test_goodbyes_unchanged_on_real_calls_until_ray_oks_them(ctx):
    s = _talked(ctx, robot=False)
    text, _ = s.hear("Okay, thanks. Bye.")
    assert text == script.close_and_bye(None)
    s2 = _talked(ctx, robot=False)
    s2._close()
    assert s2.hear("Thanks, have a lovely Christmas!") == ("", True)


def test_wishes_are_read_from_their_words():
    for w in ("Have a good day.", "Take care!", "Merry Christmas!", "Enjoy your weekend.", "All the best."):
        assert social.wishes(w), w
    for n in ("Did you have a good weekend?", "Have a good look at our site.", "We take care of that ourselves?"):
        assert not social.wishes(n), n


# ---------------------------------------------------------------- lesson 3: a remark or joke, then the in-code line
@pytest.mark.parametrize("said, react", [
    ("Hello, yeah, repairs, who's this? Sorry, bad morning, my boiler's packed in at home.", "Oh no."),   # robot #292
    ("Who's this then, Father Christmas? Ha!", "Ha!"),
    ("Who is it? It's been one of those days.", "Oh no."),
    ("Sorry, sad week here, we lost a colleague. Who's calling?", "Oh, I'm sorry."),
])
def test_a_joke_or_rough_day_said_with_who_is_this_gets_a_word_first(ctx, said, react):
    s = _session(ctx, [])
    s.opening()
    who = s._who_line()                                  # FLOW's who line (voice.who_short: robot calls cut it)
    text, end = s.hear(said)
    assert text == f"{react} {who}" and not end                                 # old: the who-line alone
    assert s.transcript[-1]["note"] == "asked who is calling (briefed): name + ConstFix"


@pytest.mark.parametrize("said", ["Hello? Who's calling?", "Who's calling? Quickly, I've got viewings in ten minutes.",
                                  "Not another sales call. Who is this?"])
def test_a_plain_busy_or_annoyed_who_is_this_gets_just_the_line(ctx, said):
    s = _session(ctx, [])
    s.opening()
    who = s._who_line()
    assert s.hear(said)[0] in (who, gatekeeper.SCREEN_WHO)         # FLOW's who line, or GATEKEEPER's screening one


def test_who_line_reaction_only_on_robot_calls_and_never_before_the_ai_answer(ctx):
    s = _session(ctx, [], robot=False)
    s.opening()
    who = s._who_line()
    assert s.hear("Who's this then, Father Christmas? Ha!")[0] == who
    s2 = _session(ctx, [])
    s2.opening()
    said = "Ha, who's this, a robot?"
    assert s2.hear(said)[0] == script.disclosure_for(said)


@pytest.mark.parametrize("said, asks", [("Ha, who's this, a robot?", True), ("Who is it, a recording?", True),
                                        ("Who's calling, a real person?", True), ("Who's this?", False),
                                        ("Who's this, the gas board?", False)])
def test_who_is_this_a_robot_is_an_ai_question(said, asks):
    assert script.asks_if_human(said) is asks                                   # old: the who-line, no truth


# ---------------------------------------------------------------- lesson 4: a plain 'how are you?' answered at once
def test_a_plain_how_are_you_is_answered_in_code_at_once_with_no_model(ctx):
    seen = []
    s = _session(ctx, ["Glad to hear it. So, we're a London repairs firm."], seen=seen)
    s.opening()
    text, end = s.hear("Hi Sarah, how are you?")
    assert text in social.HELLO_BACK and not end and not seen                # old: a model turn (and a pitch note)
    assert s.transcript[-1]["note"] == "smalltalk: 'how are you?' answered"
    assert all(len(x.split()) <= 6 and x.endswith("?") for x in social.HELLO_BACK)   # real calls: 2 words + ask-back
    s.hear("Yeah, good thanks.")                                             # their answer: the model, told so
    assert seen and "They've answered your 'how are you?'" in seen[-1][1]
    assert s.hear("Sorry, how are you, did you say?")[0] != text             # never the code line twice a call


@pytest.mark.parametrize("said", ["Hiya, yeah not bad, how are you?", "Hi, how are you? What's this about?",
                                  "How are you? I'm in a rush, mind.", "Oh hi, how are you? Freezing today, isn't it?"])
def test_anything_more_than_a_plain_how_are_you_goes_to_the_model(ctx, said):
    seen = []
    s = _session(ctx, ["Good, thanks."], seen=seen)
    s.opening()
    s.hear(said)
    assert seen and s.transcript[-1].get("note") != "smalltalk: 'how are you?' answered"


def test_the_in_code_hello_back_is_robot_only_and_never_beats_the_ai_answer(ctx):
    seen = []
    s = _session(ctx, ["Good, thanks, and you?"], robot=False, seen=seen)
    s.opening()
    s.hear("Hi Sarah, how are you?")
    assert seen                                                               # a real call: the model, as before
    s2 = _session(ctx, [])
    s2.opening()
    said = "How are you? Are you a real person?"
    assert s2.hear(said)[0] == script.disclosure_for(said)


# ---------------------------------------------------------------- lesson 5 (Teacher's #14): one ask after small talk
def _ready(ctx, replies, robot=True, seen=None):
    s = _session(ctx, replies, robot=robot, seen=seen)
    s.opening()
    s._say("them", "Yeah, go on.")
    s._say("ai", "Okay. We do leaks, damp, doors and general repairs across London.")
    return s


def test_after_small_talk_one_ask_a_turn_robot_288(ctx):
    seen = []
    s = _ready(ctx, ["Ah, sounds miserable out there. I'll be quick: would you be open to adding us to your contractor "
                     "list, or who's the best email for our details?"], seen=seen)
    said, _ = s.hear("Oh, the weather's dreadful today, isn't it?")
    assert "sounds miserable" in said                                     # the line back stays
    assert said.lower().endswith(("would you be open to adding us to your contractor list?",   # old: both asks
                                  "could you add us to your contractor list?", "for your approved list?"))  # LEAD
    assert len(script.question_intents(said)) == 1       # one ask (OBJECTIONS may make it the email ask)
    assert "Chat like a person" in seen[-1][1]           # lesson 6: their first off-topic turn is chat (no pitch);


@pytest.mark.parametrize("text, want", [
    ("Would you be open to adding us to your list, or who's the best email for our details?",
     "Would you be open to adding us to your list?"),
    ("Is it leaks or damp mostly?", "Is it leaks or damp mostly?"),
    ("Who looks after contractors there?", "Who looks after contractors there?"),
])
def test_one_ask_cuts_only_a_second_ask(text, want):
    assert social.one_ask(text) == want


def test_one_ask_is_robot_only_until_ray_oks_it(ctx):
    two = ("Would you be open to adding us to your contractor list, or who's the best email for our details?")
    s = _ready(ctx, [two], robot=False)
    assert "best email" in s.hear("Oh, the weather's dreadful today, isn't it?")[0]       # a real call: as before


def test_a_later_goodbye_never_brings_the_close_back_flow_20(ctx):
    """FLOW (Ray's call #20): once the close was heard, a later goodbye is a plain one - the mirror never re-says it."""
    s = _talked(ctx, replies=["Sure, we cover leaks and damp across London."])
    s._close()
    s.hear("Oh, one more thing, do you do roofs?")                            # they talked on after the close
    text, end = s.hear("Okay, thanks. Bye.")
    assert end and text == script.GOODBYE and "sales at" not in text
    s2 = _talked(ctx, replies=["Sure, we cover leaks and damp across London."])
    s2._close()
    s2.hear("Oh, one more thing, do you do roofs?")
    assert s2.hear("Lovely, have a good Christmas. Bye.") == (social.BYE_BACK, True)


# ---------------------------------------------------------------- lesson 6 (Ray 01:40): off topic - chat, then back
@pytest.mark.parametrize("said, topic", [("Freezing out there today, isn't it?", "weather"),
                                         ("Did you see the Arsenal game?", "football"),
                                         ("Did you have a good weekend?", "a question about you"),
                                         ("Ha, can you fix my Monday too?", "a joke"),
                                         ("Hi Sarah, how are you?", None), ("This government's useless.", None),
                                         ("Our pipes are freezing, can you help?", None), ("Yes, go on.", None)])
def test_what_takes_the_call_off_topic(said, topic):
    assert social.side_topic(said) == topic


def test_off_topic_chat_a_turn_then_back_to_constfix(ctx):
    seen = []
    s = _ready(ctx, ["Ah no, that's a pain. Sounds like a proper winter one. Is the office warm at least?",
                     "Ha, miserable weather is when the leaks show up, that's actually why I rang. Who looks after "
                     "contractors there?"], seen=seen)
    first, _ = s.hear("Freezing out there today, isn't it?")
    note = seen[-1][1]
    assert "Chat like a person" in note and "No pitch this turn" in note and "then why you called" not in note
    assert "that's a pain" in first and "proper winter one" in first     # old: the second chat line was dropped
    second, _ = s.hear("Ha, no, it's grey and miserable out there all week.")
    note2 = seen[-1][1]
    assert "now bring it back to ConstFix" in note2 and social.ONE_ASK_NOTE in note2
    assert second.endswith("Who looks after contractors there?") and social.BRIDGE not in second


def test_she_always_comes_back_if_the_model_does_not(ctx):
    s = _ready(ctx, ["Ha, I bet. Do you get out much in it?", "Ha, sounds grim, hope it brightens up.",
                     "Oh dear, what a week."])
    s.hear("Freezing out there today, isn't it?")
    second, _ = s.hear("Ha, no, it's grey and miserable out there all week.")
    assert second.endswith(social.BRIDGE)                                 # old: chat, chat, no way back
    third, _ = s.hear("Honestly, it's been miserable out all week.")
    assert social.BRIDGE not in third                                     # never twice a call


def test_off_topic_is_as_before_on_real_calls(ctx):
    seen = []
    s = _ready(ctx, ["Ha, sounds grim, hope it brightens up.", "Ha, sounds grim, hope it brightens up."], robot=False,
               seen=seen)
    s.hear("Freezing out there today, isn't it?")
    assert "then why you called, in the same turn" in seen[-1][1]
    second, _ = s.hear("Ha, no, it's grey and miserable out there all week.")
    assert social.BRIDGE not in second


# ---------------------------------------------------------------- lesson 7 (Ray 01:42): her character
def test_her_character_is_in_the_calls_own_prompt_on_robot_calls_only(ctx):
    s = _session(ctx, [])
    p = s._system()
    assert social.CHARACTER in p and p.index(social.CHARACTER) > p.index("Why you called:")   # the call's own tail
    assert "never apologise for calling" in p and "Oh, that's brilliant" in p
    assert social.CHARACTER not in _session(ctx, [], robot=False)._system()
    for line in ("Oh, that's brilliant.", "Ah no, that's a pain.", "Ha, fair enough."):
        assert script.check_reply(line)[1] is None                  # feelings about the call pass every check
    assert not script.LIFE_CLAIM.search(social.CHARACTER.replace("never a life, body, family, home or weekend", ""))


@pytest.mark.parametrize("model, want", [
    ("Sorry, I'll keep it quick. Who looks after contractors there?", "I'll keep it quick. Who looks after contractors"),
    ("Sorry to bother you. Who looks after contractors there?", "Who looks after contractors there?"),
    ("Sorry for ringing out of the blue. We fix leaks and damp in blocks across London.", "We fix leaks and damp"),
])
def test_confident_not_apologetic_no_sorry_for_ringing(ctx, model, want):
    s = _ready(ctx, [model])
    said, _ = s.hear("Right, okay.")
    assert said.startswith(want) and "sorry" not in said.lower()       # old: 'Sorry, ...' (once a call)


@pytest.mark.parametrize("said, model, keep", [
    ("Erm, block man ... sorry, the line.", "Sorry, what was that?", "Sorry, what was that?"),
    ("We lost a colleague last week, sad time.", "Oh, I'm so sorry to hear that.", "sorry to hear that"),
])
def test_sorry_stays_for_a_repair_or_sympathy(ctx, said, model, keep):
    s = _ready(ctx, [model])
    assert keep in s.hear(said)[0]


# ---------------------------------------------------------------- Teacher's #14 (board teach-next-14): Ray's call #21
# Ray #21 T1-T3: 'Hi, Sarah. Yeah, how's it going?' -> 'Yeah, um, not bad, thanks for asking.' + a 20-word company line,
# no question back -> 'That's good. What do you want me to do?'. Real calls: 'how are you?' gets a 'fine' plus the question
# back in 52% (166 of 320, Teacher's count); the answer itself is 2 words (median, p90 5).
RAY21_MODEL = ("Yeah, um, not bad, thanks for asking. We're a London repairs and maintenance firm, our own team plus "
               "trusted subcontractors, 24/7, even Christmas Day.")


def test_ray_21_hows_it_going_gets_a_short_answer_and_the_question_back(ctx):
    seen = []
    s = _session(ctx, [RAY21_MODEL, "I'm calling to get ConstFix on your approved contractor list."], seen=seen)
    s.opening()
    said, end = s.hear("Hi, Sarah. Yeah, how's it going?")
    assert said in social.HELLO_BACK and not end and not seen          # Ray #21: the model's 20-word company line
    answer = social.strip_ask_back(said)
    assert len(answer.split()) <= 5 and social.asks_how(said)             # short (real p90 5 words) + the question back
    s.hear("That's good. What do you want me to do?")                     # Ray #21 T3
    notes = seen[-1][1]
    assert "answer it straight - why you rang" in notes and "A couple of warm words back" not in notes


def test_their_how_answer_still_gets_a_warm_word(ctx):
    seen = []
    s = _session(ctx, ["Glad to hear it. I'm calling to get ConstFix on your approved contractor list."], seen=seen)
    s.opening()
    s.hear("Hi Sarah, how's it going?")
    s.hear("Yeah, not bad, thanks.")
    assert "They've answered your 'how are you?'" in seen[-1][1]
