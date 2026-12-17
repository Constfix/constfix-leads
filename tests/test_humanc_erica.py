"""HUMAN-C 17 Dec - Ray's benchmark ("this is how we need it to sound": a human-sounding sales agent), made British
(SALES-RESEARCH-2 topic 14), and Ray's decisions of 17 Dec ~14:25 Tbilisi:
  - a short reaction first, never the same one twice running (code swaps a repeat); 'um,' after it on a new point -
    at most one a turn, none next to a fact, a read-back, a goodbye or the AI line (code strips the rest);
  - American / call-centre words get the British office word; endearments and caricature never;
  - a tag ('..., right?') after a reflection doesn't end the turn - the real question does;
  - the model sees where the caller cut across her ('cut off'), so she says 'Sorry, go on' and never restarts;
  - gas / boilers / heating: Ray's line word for word (in code), never the fallback;
  - facts Ray confirmed (Zurich, CHAS + capability statement, RAMS on request, photos + itemised invoice) - Ray sends
    any document; no client names on calls at all.
Every disclosure / price / time rule is unchanged. Fake firms and a fake model only."""
import pytest

from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Office,yes,yes\n")


def session(ctx, *replies):
    consent.import_rows(ctx, consent.rows_from_upload("list.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.one("SELECT id FROM call_consent")["id"]
    call = ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, "tok-erica", "sip", "dialing"))
    said = list(replies)
    s = CallSession(ctx, call, llm=lambda system, user: iter([said.pop(0)]))
    s.opening()
    return s


# ---------------------------------------------------------------- the prompt
def test_the_prompt_has_the_rhythm_and_british_office_english():
    p = script.system_prompt("Oak Block Management Ltd", None, True)
    # Ray 17 Dec 14:44: his own words for the rhythm (reactions, fillers, pace); code still caps 'um' and rewrites
    for want in ("React to what they actually said", "Vary it, don't keep saying the same thing", "so, um...",
                 "Every so often, not every line", "If they talk over you, stop and answer what they said",
                 "Don't start your sentence again", "Match their pace", "Sorry, didn't quite catch that",
                 "Never say: \"Great question\"", "British English"):
        assert want in p, want
    assert script.check_reply("Awesome, thanks!")[0] == "Brilliant, thanks!"        # British rewrite, in code
    # unchanged: the truth when asked, the only price, no times - and Erica's 'book a time' is never copied
    for rule in ("Never claim to be human", "say truthfully that you are ConstFix's automated calling assistant",
                 "never give any price", "Never promise an arrival or response time",
                 "Never book, schedule or hold a visit"):
        assert rule in p, rule


def test_spoken_keeps_um():
    assert script.spoken("Got it. Um, how do you find contractors?") == "Got it. Um, how do you find contractors?"


# ---------------------------------------------------------------- 'um': at most one, never with a fact or the AI line
@pytest.mark.parametrize("raw,want", [
    ("Got it. Um, how do you usually find contractors at the moment?",
     "Got it. Um, how do you usually find contractors at the moment?"),
    ("Um, so we do repairs. Um, and maintenance.", "Um, so we do repairs. And maintenance."),
    ("So how do you, um, find contractors, um, at the moment?", "So how do you, um, find contractors at the moment?"),
    ("Um, we're insured with Zurich.", "We're insured with Zurich."),                        # next to a fact
    ("Um, we're CHAS and SafeContractor accredited.", "We're CHAS and SafeContractor accredited."),
    ("Um, I'm an AI assistant, um, calling for ConstFix.", "I'm an AI assistant calling for ConstFix."),
    ("Just to clarify, um, that's the maintenance team, is that right?",
     "Just to clarify, that's the maintenance team, is that right?"),                        # a read-back
    ("The drum and the umbrella stay.", "The drum and the umbrella stay."),
])
def test_at_most_one_um_and_never_next_to_a_fact_or_the_ai_line(raw, want):
    assert script.check_reply(raw) == (want, None)


def test_the_disclosure_never_gets_an_um():
    for line in (script.AI_DISCLOSURE, script.AI_TRUTH):
        assert "um" not in line.lower().split() and script.check_reply(line) == (line, None)
        assert script.spoken(line) == line                                         # word for word
    assert script.check_reply("Um, I'm a real person, honestly.")[0] == script.AI_TRUTH       # the truth, as is


def test_one_um_per_turn_across_sentences(ctx):
    s = session(ctx, "Got it. Um, we do day-to-day repairs. Um, which team looks after contractors there?")
    said, _ = s.hear("We manage blocks in Croydon.")
    assert said.lower().count("um,") == 1 and said.startswith("Okay. Um, we do")     # SARAH-ACKS 7/: never 'Got it' 


# ---------------------------------------------------------------- reactions: never the same twice running
def test_a_repeated_reaction_is_swapped():
    assert script.vary_reaction("Got it. Um, so which team is it?", "got it").startswith("Okay.")   # SARAH-ACKS 7/
    assert script.vary_reaction("Okay. Um, so which team is it?", "okay").startswith("Ah, right.")
    assert script.vary_reaction("Fair enough.", "got it") == "Fair enough."
    assert script.reaction_of("Oh, lovely! That's great.") == "oh lovely"
    assert all(script.reaction_of(r) for r in script.REACTIONS)


def test_never_the_same_reaction_two_turns_in_a_row(ctx):
    s = session(ctx, "Okay. Which team looks after contractors there?",       # SARAH-ACKS 7/: 'Okay' (was 'Got it')
                "Okay. Is there an email address Ray could send our details to?")
    first, _ = s.hear("We manage blocks in Croydon.")
    second, _ = s.hear("That'd be the maintenance team.")
    assert first.startswith("Okay.") and not second.startswith("Okay.")
    assert script.reaction_of(second) and script.reaction_of(second) != "okay"


def test_the_filler_counts_as_the_last_reaction(ctx):
    s = session(ctx, "Right. Which team looks after contractors there?")
    parts = [p for p, _ in s.hear_stream("We manage blocks.", filler="Right.")]
    assert parts[0] == "Right." and not parts[1].startswith("Right.")


# ---------------------------------------------------------------- British office English
@pytest.mark.parametrize("raw,want", [
    ("Awesome, I totally get that, you guys are busy.", "Brilliant, that makes sense, you are busy."),
    ("I totally get that.", "That makes sense."),
    ("Absolutely! Which team looks after contractors?", "Of course. Which team looks after contractors?"),
    ("Great question. We cover all London boroughs.", "We cover all London boroughs."),
    ("Can I get your zip code?", "Could I have your postcode?"),
    ("Thanks, love.", "Thanks."), ("Lovely, thanks mate.", "Lovely, thanks mate."),          # only ', mate.' goes
    ("Thanks, mate.", "Thanks."), ("Jolly good, cheerio!", "Lovely, bye for now!"),
    ("Is there anything else I can help you with today?", "Anything you'd want to know about us?"),
    ("We'd love to help with the flats.", "We'd love to help with the flats."),
    ("Our team covers apartments with elevators.", "Our team covers flats with lift."),
    ("My bad, I'll circle back.", "My mistake, I'll come back."),
])
def test_american_and_call_centre_words_get_the_british_office_word(raw, want):
    assert script.check_reply(raw) == (want, None)


def test_heating_and_air_con_are_never_offered():
    assert script.check_reply("We do HVAC too.") == (script.FALLBACK, "not our service")
    assert script.check_reply("We can look at the air conditioning.") == (script.FALLBACK, "not our service")


# ---------------------------------------------------------------- a tag after a reflection is not the question
def test_a_reflection_tag_does_not_end_the_turn(ctx):
    s = session(ctx, "Oh, that sounds like a lot of chasing, right? Would it help to have us on file as a backup? "
                     "We do lots of blocks.")
    said, _ = s.hear("Honestly, getting anyone out is a nightmare.")
    assert said == "Oh, that sounds like a lot of chasing, right? Would it help to have us on file as a backup?"


# ---------------------------------------------------------------- cut off -> 'Sorry, go on', never a restart
def test_the_model_sees_where_she_was_cut_off(ctx):
    s = session(ctx, "We do repairs and maintenance for blocks. Which team looks after contractors?", "Sorry, go on?")
    gen = s.hear_stream("We manage a few blocks.")
    next(gen)
    gen.close()                                          # the caller spoke over her
    assert s.transcript[-1]["note"] == "interrupted"
    assert "Assistant (cut off - they spoke over you): We do repairs" in s._prompt()


# ---------------------------------------------------------------- Ray's decisions, 17 Dec ~14:25 Tbilisi
def test_rays_gas_line_is_approved_and_said_in_code(ctx):
    assert script.GAS_LINE == ("We don't do gas or boiler work, but we cover pretty much everything else in "
                               "maintenance and repairs.")
    assert script.GAS_LINE in script.APPROVED_TEXTS and script.wording_approved()
    assert script.AI_DISCLOSURE == ("Yes, I am. I'm ConstFix's AI assistant, calling about getting us onto your "
                                    "contractor list. Happy to carry on, or I can get one of the team to ring you if "
                                    "you'd rather?")                                    # Ray 17 Dec
    s = session(ctx, "We can look at your boiler.")
    for q in ("Do you do boilers?", "Can you service our gas heating?", "The central heating's playing up."):
        assert s.hear(q) == (script.GAS_LINE, False)
    assert script.check_reply("Our gas engineers can look at the boiler.") == (script.GAS_LINE, "gas")
    assert script.GAS_LINE in script.system_prompt(None, None)


def test_the_facts_ray_confirmed_and_ray_sends_every_document():
    f = script.FACTS
    for want in ("Zurich", "capability statement", "RAMS", "before-and-after photos and an itemised invoice"):
        assert want in f, want
    assert f.count("Ray confirmed 17 Dec 2026") == 4
    for said in ("We're insured with Zurich.", "We can send our RAMS over.",
                 "You get before and after photos and an itemised invoice after every job."):
        assert script.check_reply(said) == (said, None)
    assert script.check_reply("I'll send you our RAMS.")[0] == "We'll send you our RAMS."


@pytest.mark.parametrize("reply", ["We already work with managing agents like Urang.", "Urang have used us for years.",
                                   "Crabtree and IPM both use us."])
def test_no_client_is_ever_named_on_a_call(reply):
    assert script.check_reply(reply) == (script.FALLBACK, "client named")
