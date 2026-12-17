"""HEARING-VOCAB 17 Dec (Ray's live call 13 on Scribe v2 Realtime: 'contractors' heard as 'containers', the firm Urang
as 'You rang' four times, Reactik as 'ReactiQ'). Each speech-to-text is told the call's words and firm names (Scribe
keyterms within ElevenLabs' realtime limits, Deepgram keyterm, whisper's prompt), and the known mishearings are mapped
back only in their context. Fake data only."""
import json
import types
import urllib.parse

from leadbot.voice import agent, hearing, naturalness
from tests.test_deepgram_stt import XI, fake_pipecat, fake_websockets


# ---------------------------------------------------------------- 1) the vocabulary
def test_the_vocabulary_has_our_trade_words_and_the_firms_callers_name():
    terms = hearing.vocab_terms({})
    for t in ("ConstFix", "contractors", "block management", "managing agent", "RMC", "RTM", "leasehold", "EICR",
              "asbestos", "damp and mould", "fire door", "CHAS", "RAMS", "SafeContractor",
              "Urang", "Reactik", "GPPM", "XL Property", "Mayfords", "Northwood", "Fuller Gilbert", "Rightio",
              "Serviceteam"):
        assert t in terms, t
    assert len(terms) <= hearing.SCRIBE_MAX_TERMS and sum(map(len, terms)) <= hearing.SCRIBE_MAX_CHARS
    assert all(len(t) <= 50 and len(t.split()) <= 5 for t in terms)
    assert "Colin Bibra" not in terms                    # firm names only - never a person's


def test_the_firm_being_called_comes_first_after_our_words_and_a_test_phone_never(ctx):
    terms = hearing.vocab_terms({}, None, "Oak Block Management Ltd")
    assert "Oak Block Management" in terms
    assert terms.index("Oak Block Management") < terms.index("Urang")
    assert not any("Ray" == t or "test" in t.lower() for t in hearing.vocab_terms({}, None, "Ray (test phone)"))
    assert hearing.firm_term("Acme Property Services (UK) Limited") == "Acme Property Services"
    assert hearing.firm_term("") is None and hearing.firm_term("someone@example.com") is None


def test_firm_names_from_our_data_fill_up_to_the_limits(ctx):
    for i in range(60):
        ctx.db.execute("INSERT INTO firms(name, firm_type, segment, status, score, source) VALUES (?, 'block manager', "
                       "'core', 'verified', ?, 'seed')", (f"Example Block Managers Number{i} Ltd", 100 - i))
    ctx.db.execute("INSERT INTO firms(name, firm_type, segment, status, score, source) VALUES ('Rejected Lettings "
                   "Ltd', 'block manager', 'core', 'rejected', 999, 'seed')")
    terms = hearing.vocab_terms({}, ctx, "Oak Block Management")
    firms = [t for t in terms if t.startswith("Example Block Managers")]
    assert firms and len(firms) <= hearing.VOCAB_FIRMS_DEFAULT and firms[0].endswith("Number0")   # best first, no Ltd
    assert "Rejected Lettings" not in terms
    big = hearing.vocab_terms({"stt_vocab_firms": 40}, ctx)
    assert len(big) <= 100 and sum(map(len, big)) <= 1000        # ElevenLabs realtime: 100 keyterms, 1,000 characters
    assert hearing.vocab_terms({"stt_vocab_firms": 0}, ctx) == hearing.vocab_terms({}, None)


def test_the_vocabulary_can_be_switched_off_and_takes_extra_names():
    assert hearing.vocab_terms({"stt_vocab": False}) == list(hearing.KEYTERMS)
    assert hearing.vocab_on({}) and hearing.vocab_on({"stt_vocab": ""}) and not hearing.vocab_on({"stt_vocab": "off"})
    terms = hearing.vocab_terms({"stt_vocab_extra": "Bloggs Estates, Odd<Name>Ltd"})
    assert "Bloggs Estates" in terms and not any("<" in t for t in terms)


def test_whisper_reads_the_words_in_its_prompt_within_its_limit():
    terms = hearing.vocab_terms({}, None, "Oak Block Management")
    p = hearing.whisper_prompt(agent.STT_PROMPT, terms)
    assert p.startswith(agent.STT_PROMPT) and "Urang" in p and "Reactik" in p and "Oak Block Management" in p
    assert len(p) <= 700
    assert hearing.whisper_prompt("Base.", []) == "Base."
    assert agent.phantom("Words and names: contractors, Urang.", 0.5)        # its own word list read back: dropped


# ---------------------------------------------------------------- 2) the speech-to-text is told them
def test_scribe_and_deepgram_get_the_call_vocabulary(monkeypatch):
    fake_pipecat(monkeypatch)
    terms = hearing.vocab_terms({}, None, "Oak Block Management")
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe", terms=terms)
    assert svc.settings.kw["keyterms"] == terms[:100] and "Urang" in svc.settings.kw["keyterms"]
    assert svc.leadbot_hearing.premium == hearing.KEYTERM_PREMIUM
    assert svc.leadbot_hearing.metrics()["stt_keyterms"] == len(terms)
    dg = hearing.make_stt(naturalness.settings({}), "dg", lambda pcm: "", provider="deepgram", terms=terms)
    assert dg.settings.kw["keyterm"] == terms[:hearing.DEEPGRAM_MAX_TERMS]


def test_keyterms_refused_at_start_up_means_calls_send_none(monkeypatch):
    fake_pipecat(monkeypatch)
    hearing._STATE.pop("scribe", None)
    calls = []

    def check(key, c, timeout, terms=None):
        calls.append(bool(terms))
        return (False, "invalid_request: keyterms") if terms else (True, "session_started")
    ok, why = hearing.check_scribe_vocab(XI, {}, check=check)
    assert ok and "keyterms refused" in why and calls == [True, False]
    assert hearing._STATE["scribe"]["keyterms_ok"] is False
    svc = hearing.make_stt(naturalness.settings({}), XI, lambda pcm: "", provider="scribe",
                           terms=hearing.vocab_terms({}))
    assert "keyterms" not in svc.settings.kw and svc.leadbot_hearing.premium == 1.0
    hearing._STATE.pop("scribe", None)


def test_the_start_up_check_sends_the_keyterms_on_the_url(monkeypatch):
    ws = fake_websockets(monkeypatch, [{"message_type": "session_started"}])
    hearing._STATE.pop("scribe", None)
    ok, why = hearing.check_scribe_vocab(XI, naturalness.settings({}))
    url = ws.opened[0][0]
    sent = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["keyterms"]
    assert ok and "Urang" in sent and "Rendall & Rittner" in sent and XI not in url
    assert hearing._STATE["scribe"]["keyterms_ok"] is True
    hearing._STATE.pop("scribe", None)


def test_the_firm_being_called_is_added_before_the_service_connects():
    col = hearing.TurnCollector(provider="scribe")
    svc = types.SimpleNamespace(_settings=types.SimpleNamespace(keyterms=["ConstFix"]), leadbot_hearing=col,
                                leadbot_vocab={"prompt": "old"}, _model=types.SimpleNamespace(_prompt="old"))
    terms = hearing.vocab_terms({}, None, "Oak Block Management")
    hearing.use_terms(svc, terms, "new prompt")
    assert "Oak Block Management" in svc._settings.keyterms and col.keyterms == len(svc._settings.keyterms)
    assert svc.leadbot_vocab["prompt"] == "new prompt" and svc._model._prompt == "new prompt"
    hearing.use_terms(None, terms)                       # nothing to set: never raises
    assert col.premium == hearing.KEYTERM_PREMIUM


def test_keyterms_cost_twenty_percent_more_in_the_spend(ctx):
    plain = hearing.record_spend(ctx, 60, call_id=1, provider="scribe")
    more = hearing.record_spend(ctx, 60, call_id=1, provider="scribe", premium=hearing.KEYTERM_PREMIUM)
    assert round(more / plain, 2) == 1.2


# ---------------------------------------------------------------- 3) call 13's mishearings, mapped back in context
def test_call13_containers_is_contractors_unless_bins_or_waste_are_near():
    fix = hearing.fix_words
    assert fix("We've got an approved containers list.") == ("We've got an approved contractors list.",
                                                             ["contractors"])
    assert fix("Containers, yes, we've got a few.")[0] == "Contractors, yes, we've got a few."
    assert fix("Which container do you mean?")[0] == "Which contractor do you mean?"
    for text in ("We need the waste containers moved.", "The bin containers are broken.",
                 "storage containers in the basement"):
        assert fix(text) == (text, []), text


def test_call13_you_rang_is_urang_only_where_a_firm_fits():
    fix = hearing.fix_words
    assert fix("Yeah we use You rang for most of it.")[0] == "Yeah we use Urang for most of it."
    assert fix("It's you rang, mostly.")[0] == "It's Urang, mostly."
    assert fix("You rang do all our repairs.")[0] == "Urang do all our repairs."
    assert fix("You rang.", expect_firm=True)[0] == "Urang."                    # their answer to 'who looks after...?'
    assert fix("Mostly you rang, yeah.", expect_firm=True)[0] == "Mostly Urang, yeah."
    for text in ("You rang?", "Hello, you rang?", "Hi, you rang? Do you want me?", "Who is it? You rang me earlier."):
        assert fix(text) == (text, []), text
    assert hearing.asks_for_firm("So, um... who looks after your contractors at the moment?")
    assert hearing.asks_for_firm("Which company do you use for repairs?")
    assert not hearing.asks_for_firm("Have you got two minutes?")


def test_call13_reactiq_and_constfix_spellings():
    fix = hearing.fix_words
    for heard in ("ReactiQ", "React IQ", "Reaktik", "React tick", "Reactic"):
        assert fix(f"We use {heard} for that.")[0] == "We use Reactik for that.", heard
    assert fix("Is this Const Fix?")[0] == "Is this ConstFix?"
    assert fix("We constantly fix things.") == ("We constantly fix things.", [])
    assert fix("ConstFix, right?") == ("ConstFix, right?", [])


def test_the_bridge_maps_them_back_and_counts_them(ctx):
    from tests.test_phantom_hearing import Clock, _bridge
    b = _bridge(ctx, Clock(5.0))
    assert "Urang" in b.vocab and b.vocab_on
    b.session.transcript.append({"who": "ai", "text": "Who looks after your repairs at the moment?"})
    assert b.fix_words("You rang.") == "Urang."
    assert b.fix_words("An approved containers list") == "An approved contractors list"
    m = b.hearing_counts()
    assert m["stt_fixes"] == 2 and m["stt_fixed"] == ["Urang", "contractors"] and m["stt_vocab_terms"] == len(b.vocab)
    b.vocab_on = False
    assert b.fix_words("You rang.") == "You rang."


def test_the_pipeline_fixes_words_before_anything_reads_them():
    import inspect
    pipe = inspect.getsource(agent.build_pipeline)
    assert pipe.index("frame.text = bridge.fix_words(frame.text)") < pipe.index("bridge.screen_words(frame.text)")
    run = inspect.getsource(agent._run)
    assert "hearing.use_terms(services.get(\"stt\")" in run and "build_services(c, ctx)" in run
    assert json.dumps(hearing.vocab_terms({}))           # plain strings only


# ---------------------------------------------------------------- 4) VOCAB2: Ray's call 14 - more ways Urang was heard
def test_call14_yoorang_is_always_urang():
    assert hearing.fix_words("YooRang, YooRang.") == ("Urang, Urang.", ["Urang", "Urang"])
    assert hearing.fix_words("Yeah we use Yoo rang.")[0] == "Yeah we use Urang."


def test_call14_youre_wrong_is_urang_only_where_a_firm_fits():
    fix = hearing.fix_words
    assert fix("You're wrong.", expect_firm=True)[0] == "Urang."             # the whole answer to 'who looks after...?'
    assert fix("Mostly you're wrong, yeah.", expect_firm=True)[0] == "Mostly Urang, yeah."
    assert fix("We use you're wrong for most things.")[0] == "We use Urang for most things."
    assert fix("It's you're wrong mainly.")[0] == "It's Urang mainly."
    assert fix("You're wrong do all our repairs.")[0] == "Urang do all our repairs."
    assert fix("We've got your rang.")[0] == "We've got Urang."
    assert fix("U rang.", expect_firm=True)[0] == "Urang."
    assert fix("We got it all wrong.", expect_firm=True)[0] == "We got Urang."


def test_call14_youre_wrong_as_an_objection_is_never_touched():
    fix = hearing.fix_words
    for text in ("You're wrong.", "You're wrong, do you know that?", "Well you're wrong there.",
                 "That's not right, you're wrong.", "We got it all wrong.", "You are wrong."):
        assert fix(text) == (text, []), text                              # after she stated a fact
    for text in ("No, you're wrong, we do have a list.", "You're wrong about that.", "Actually you're wrong.",
                 "But you're wrong.", "You're wrong, mate.", "We got it all wrong, honestly, last year."):
        assert fix(text, expect_firm=True) == (text, []), text            # even right after 'who...?'
    assert fix("You run, you know, on many different companies.", expect_firm=True)[1] == []   # too common to map


def test_a_who_question_means_who_they_use_not_who_to_speak_to():
    assert hearing.asks_for_firm("Who do you use for repairs?") and hearing.asks_for_firm("Who's your managing agent?")
    assert hearing.asks_for_firm("And who handles that for you now?")
    for said in ("Who do I speak to about contractors?", "Who should I send our details to?",
                 "We do the day-to-day repairs and maintenance, leaks, doors, that sort of thing."):
        assert not hearing.asks_for_firm(said), said


def test_call14_on_the_bridge_after_a_question_and_after_a_fact(ctx):
    from tests.test_phantom_hearing import Clock, _bridge
    b = _bridge(ctx, Clock(5.0))
    b.session.transcript.append({"who": "ai", "text": "So who looks after your contractors at the moment?"})
    assert b.fix_words("You're wrong.") == "Urang."
    assert b.fix_words("YooRang, YooRang.") == "Urang, Urang."
    b.session.transcript.append({"who": "ai", "text": "We cover everything except gas and boilers."})
    assert b.fix_words("You're wrong.") == "You're wrong."              # an objection to what she said
    assert b.hearing_counts()["stt_fixed"] == ["Urang"]
