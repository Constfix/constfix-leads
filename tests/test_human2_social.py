"""HUMAN2 17 Dec - Ray 21:30: "sarah should have all types of knowledge, real life daily tasks, everything a human has:
expressions, emotions, feelings, humour, happy, sad". Her social skills (leadbot/voice/social.py + social.yaml), kept
honest: the caller's mood is read and matched (notes + a fitting v4 tag), small talk gets one line then business,
personal questions get an honest AI answer, a life of her own is never said (script.LIFE_CLAIM) - except Ray's persona
("34, married with two kids, from Chechnya, raised in London") on a BRIEFED call, only as written, only when asked or
in one small-talk line, and never once 'I'm an AI' has been said. 'Are you a real person?' always gets the AI line.
Fake data only: no network, no phone."""
import pytest
import yaml

from leadbot.voice import calls, consent, naturalness, script, social
from leadbot.voice.session import CallSession

pytestmark = pytest.mark.social_on
PERSONA = social.Persona(social.PERSONA_DEFAULT)
_N = iter(range(10 ** 6))


def _session(ctx, replies, briefed=1, seen=None):
    calls.ensure(ctx.db)
    consent.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, state, test, line, team_briefed, consent_source, "
                        "imported_at) VALUES (?, 'Oak Block Management Ltd', 'ok', 0, 'landline', ?, 'x', "
                        "datetime('now'))", (f"+44207946{next(_N):04d}", briefed))
    call_id = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                            "(?, ?, 'sip', 0, 'dialing', datetime('now'))", (cid, f"tok-h2-{cid}"))
    replies = list(replies)

    def llm(system, user):
        if seen is not None:
            seen.append((system, user))
        return replies.pop(0) if replies else "Sorry, what was that?"
    return CallSession(ctx, call_id, llm=llm)


def _started(ctx, replies, briefed=1, seen=None):
    s = _session(ctx, replies, briefed, seen)
    s.opening()
    s._say("them", "Yes, go on.")                         # they said now's fine (no time checks in the way)
    s._say("ai", "Lovely, thanks. We're a London repairs firm.")
    return s


# ---------------------------------------------------------------- 1. mood: read from their words, matched
@pytest.mark.parametrize("said, want", [
    ("Honestly, it's been one of those days.", "stressed"), ("We're absolutely swamped this week.", "stressed"),
    ("Sorry, it's a sad week, we lost a colleague.", "sad"), ("I'm not feeling great today.", "sad"),
    ("Quickly please, I've got a meeting.", "rushed"), ("I'm driving, make it quick.", "rushed"),
    ("Not another sales call.", "annoyed"), ("I've already told you, we don't need anyone.", "annoyed"),
    ("Ha, you've caught me on a mad day!", "joking"), ("Can you fix my Monday while you're at it?", "joking"),
    ("Last day before the holidays, I'm in a good mood!", "happy"), ("Yes, go on then.", None),
    ("Quick question, do you do roofs?", None), ("We use a couple of firms.", None),
])
def test_the_callers_mood_is_read_from_their_words(said, want):
    assert social.mood(said) == want


def test_the_model_is_told_their_mood_and_the_tag_fits_it(ctx):
    seen = []
    s = _started(ctx, ["Oh no, sounds like a rough one. I'll be quick, who handles contractors there?"], seen=seen)
    said, _ = s.hear("Honestly, it's been one of those days.")
    assert "They sound stressed" in seen[-1][1]
    assert said.startswith("[sympathetic] Oh no") and "[" not in s.transcript[-1]["text"]


def test_a_laugh_only_after_a_joke_once_a_call_and_never_cheer_at_an_annoyed_caller():
    allow = naturalness.EMOTION_TAGS
    assert social.tag_for("joking", allow) == "[laughs softly]"
    assert social.tag_for("joking", allow, laughed=True) is None                     # once a call
    assert not social.tag_ok("[laughs softly]", None) and not social.tag_ok("[chuckles]", "stressed")
    assert not social.tag_ok("[cheerfully]", "annoyed") and not social.tag_ok("[warmly]", "annoyed")
    assert social.tag_for("annoyed", allow) is None and social.tag_for("rushed", allow) is None
    assert social.tag_for("sad", allow) == "[sympathetic]" and social.tag_ok("[sympathetic]", "sad")


def test_a_model_laugh_nobody_joked_for_is_not_spoken(ctx):
    s = _started(ctx, ["[laughs softly] Fair enough. Who handles contractors there?"])
    said, _ = s.hear("Not another sales call.")
    assert "[laughs" not in said and "[warmly]" not in said and not said.lower().startswith(("um", "so, um"))


# ---------------------------------------------------------------- 2. small talk: one line, then business
@pytest.mark.parametrize("said, topic", [("Freezing out there today, isn't it?", "weather"),
                                         ("It's mad here with Christmas coming.", "christmas"),
                                         ("Kids are off school this week.", "school"),
                                         ("Did you see the Arsenal game?", "football"),
                                         ("Our pipes are freezing, can you help?", None),     # a job, not chat
                                         ("Are you open over Christmas?", None)])
def test_small_talk_is_noticed_but_a_job_is_business(said, topic):
    assert social.small_talk(said) == topic


def test_one_small_talk_line_then_back_to_business(ctx):
    seen = []
    s = _started(ctx, ["Ah, sounds like a proper winter one. Bet everyone's wrapped up. It's been grey all week. "
                       "Quick one, who looks after contractors there?"], seen=seen)
    said, _ = s.hear("Freezing out there today, isn't it?")
    assert "one short friendly line back" in seen[-1][1]
    assert "proper winter one" in said and "wrapped up" not in said and "grey all week" not in said
    assert said.endswith("who looks after contractors there?")


@pytest.mark.parametrize("line", ["Arsenal won 3-1 last night.", "It's going to rain all weekend.",
                                  "Did you see the news about the strikes?", "Energy prices have gone up again.",
                                  "I think the government is hopeless.", "Your boss sounds clueless.",
                                  "Oh great, just what you need."])
def test_facts_that_change_opinions_and_put_downs_are_not_said(ctx, line):
    assert social.changing_fact(line) or social.opinion(line) or social.put_down(line)
    s = _started(ctx, [f"{line} Who looks after contractors there?"])
    said, _ = s.hear("Ugh, what a week. Anyway, go on.")
    assert line not in said and said.endswith("Who looks after contractors there?")


def test_politics_gets_no_opinion_note(ctx):
    seen = []
    s = _started(ctx, ["Ha, I'll stay out of that one. Who handles contractors there?"], seen=seen)
    said, _ = s.hear("This government's useless, isn't it?")
    assert "no opinion at all" in seen[-1][1] and said.startswith("Ha, I'll stay out of that one")


def test_a_stock_phrase_is_said_once_a_call(ctx):
    s = _started(ctx, ["Oh no, sounds like a rough one. Who handles contractors there?",
                       "Oh no, sounds like a rough one. Is there an email for our details?"])
    first, _ = s.hear("It's been one of those days.")
    second, _ = s.hear("Honestly, it's a nightmare today.")
    assert "rough one" in first and "rough one" not in second and second.endswith("email for our details?")


# ---------------------------------------------------------------- 3. honesty: no life of her own (unbriefed / off)
@pytest.mark.parametrize("bad", ["Ha, my husband says the same!", "My kids would love that.", "I grew up in London.",
                                 "I'm originally from Chechnya.", "I'm 34.", "I had a coffee earlier, so I'm awake.",
                                 "I'm knackered today.", "I watched the match last night.", "I support Arsenal.",
                                 "I'll be spending Christmas with family.", "Two kids, they keep me on my toes."])
def test_human_life_claims_are_dropped_by_check_reply(bad):
    assert script.check_reply(bad) == ("", "human life"), bad


@pytest.mark.parametrize("ok", ["Ha, I'm an AI, so no weekend for me, but I hope yours was good.",
                                "School holidays? I hear that a lot, must be chaos.", "Oh no, sounds like a rough one.",
                                "With the kids off school, it must be chaos.", "We've done over thirty thousand jobs.",
                                "I'm sorry to hear that.", "I'll be quick."])
def test_honest_warm_lines_pass(ok):
    assert script.check_reply(ok)[1] is None, ok


def test_a_personal_question_gets_an_honest_ai_answer_when_the_model_invents_a_life(ctx):
    seen = []
    s = _started(ctx, ["I had a lovely weekend, thanks, went to the market with my husband."], briefed=0, seen=seen)
    said, _ = s.hear("Did you have a good weekend?")
    assert "They asked about you personally" in seen[-1][1]
    assert said == "Ha, I'm an AI, so no weekend for me, but thanks for asking."
    s2 = _started(ctx, ["My kids would love that."], briefed=0)
    assert s2.hear("We look after a block in Croydon.")[0] == script.AI_TRUTH       # a life nobody asked about


def test_the_prompt_bank_is_a_data_file_in_the_cached_part_and_every_example_is_honest():
    data = yaml.safe_load(social.PATH.read_text())
    assert {"stressed", "sad", "rushed", "annoyed", "happy", "joking", "weather", "personal"} <= set(data["examples"])
    p = script.system_prompt("Oak Ltd", None, True)
    shared = p[:p.index("Why you called:")]
    assert "Everyday chat, feelings and humour" in shared and social.bank()["examples"]["joking"] in shared
    assert "About you:" in p[p.index("Why you called:"):]                           # per call, in the tail
    for k, line in social.bank()["examples"].items():
        you = line.split(" / You: ", 1)[1]
        words, why = script.check_reply(you)
        assert why is None and words == script.spoken(you), (k, you)
        assert you.endswith("?") and "!" not in you, (k, you)
        assert not social.changing_fact(you) and not social.opinion(you) and not social.put_down(you), k
    assert len(p.split()) <= 2860                                                  # tests/test_prompt35.py's cap


# ---------------------------------------------------------------- 4. Ray's persona: gated
def test_persona_reads_only_what_rays_text_says():
    p = PERSONA
    assert (p.age, p.married, p.kids, p.origin, p.raised) == (34, True, 2, "Chechnya", "London")
    for ok in ("I'm 34.", "I'm married with two kids.", "Ha, I've got two kids myself, so I hear you.",
               "I'm originally from Chechnya, but I grew up in London.", "I'm a Londoner, yes."):
        assert script.check_reply(ok, persona=p) == (ok, None), ok
    for bad in ("My husband works in construction.", "My kids are 5 and 8.", "My son loves football.",
                "Two kids, yes, they keep me on my toes.", "I'm 35.", "I'm from Kent.", "I was born in Chechnya.",
                "I had a coffee earlier.", "I'm tired today.", "As a mum, I'd want a reliable contractor.",
                "I grew up in London, so I know the area.",
                "I've got two kids, so I know how it is with contractors."):
        assert script.check_reply(bad, persona=p) == ("", "human life"), bad


def test_persona_is_on_only_for_a_briefed_call_and_off_once_the_ai_line_is_said(ctx):
    on = _started(ctx, [], briefed=1)
    assert on.persona() and "Sarah is 34" in on._system()
    off = _started(ctx, [], briefed=0)
    assert off.persona() is None and "Sarah is 34" not in off._system() and "no life of your own" in off._system()
    assert on.hear("Are you a real person?")[0] == script.AI_TRUTH                   # the AI line, always
    assert on.persona() is None and "Sarah is 34" not in on._system()                # then never the persona
    s = _started(ctx, [], briefed=1)
    assert s.hear("Hang on, are you a robot?")[0] == script.disclosure_for("are you a robot?")
    assert s.persona() is None


def test_persona_answers_a_personal_question_on_a_briefed_call_and_never_on_an_unbriefed_one(ctx):
    reply = "Ha, yes, two kids, so I know the school-run chaos. Who looks after contractors there?"
    on = _started(ctx, ["Yes, I've got two kids. Who looks after contractors there?"], briefed=1)
    said, _ = on.hear("Have you got kids yourself?")
    assert said == "Yes, I've got two kids. Who looks after contractors there?"
    off = _started(ctx, ["Yes, I've got two kids. Who looks after contractors there?"], briefed=0)
    said, _ = off.hear("Have you got kids yourself?")
    assert "two kids" not in said and said.endswith("Who looks after contractors there?")
    assert reply                                                                    # (school-run chaos: no story)


def test_persona_never_volunteered_and_one_detail_a_call_unless_they_ask(ctx):
    s = _started(ctx, ["I'm originally from Chechnya. Who looks after contractors there?",           # nobody asked
                       "Ha, I grew up in London, so I hear you. Is there an email for our details?",  # small talk: ok
                       "I'm married with two kids. Who handles repairs there?",                      # chat again: no
                       "I'm 34. So, who handles repairs there?"])                                     # they asked: ok
    first, _ = s.hear("We use a couple of firms.")
    assert "Chechnya" not in first and first.endswith("Who looks after contractors there?")
    second, _ = s.hear("Traffic's a nightmare round here today.")
    assert "grew up in London" in second
    third, _ = s.hear("Kids are off school this week, chaos.")
    assert "married" not in third and third.endswith("Who handles repairs there?")
    fourth, _ = s.hear("How old are you, if you don't mind me asking?")
    assert "I'm 34." in fourth


def test_the_persona_never_sells():
    for bad in ("As a mum, I know how important reliable repairs are.", "I'm a Londoner, so I know the area well.",
                "I've got two kids, so I'd want your blocks safe too, which is why we're on 24/7 call-out."):
        assert not PERSONA.allows(bad), bad


def test_persona_off_switch_and_social_off(ctx, monkeypatch):
    assert social.persona_from({"persona": {"enabled": False, "text": "x"}}) is None
    assert social.persona_from({}) is None
    assert social.persona_from({"persona": {"enabled": True, "text": social.PERSONA_DEFAULT}})
    v = yaml.safe_load(open("config/limits.yaml"))["voice"]
    assert v["social"] is True and v["persona"]["enabled"] is True and "Chechnya" in v["persona"]["text"]
    monkeypatch.setattr(social, "on", lambda cfg: False)
    s = _started(ctx, [], briefed=1)
    assert s.persona() is None and "Everyday chat" not in s._system()
