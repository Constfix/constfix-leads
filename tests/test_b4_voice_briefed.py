"""B4 16 Dec - Ray's decision (16 Dec 22:56 Tbilisi): where EVERYONE at a firm who might answer has agreed and been
told that ConstFix's caller is an automated assistant, the opening need not say so. Ray 16 Dec 23:16: the caller is
'Sarah', never with a human job title or role. Wording approved by Ray 23:23; voice pinned OFF in tests (conftest):
  1) consent rows get team_briefed (+ date, + who set it): default false, set only by Ray (his upload's 'Team briefed'
     column or the tick per firm in the Mini App), never inferred;
  2) briefed -> 'Hi, it's Sarah from ConstFix, calling on behalf of the management team ...' (Ray 17 Dec 05:09); not
     briefed -> 'Hi, it's Sarah, ConstFix's virtual assistant, calling for <owner> ...'; office rows: 'the director';
  3) both: never says or implies she is a person; asked -> the truth at once (in code); a model reply claiming to be
     human, a job title or role (manager, staff, 'one of the team', 'from our office', colleagues) or an office /
     desk / age / family of her own is replaced by the truth ('I'm ConstFix's automated calling assistant');
  4) both: an answerer who plainly doesn't know ConstFix / Sarah hears 'I'm ConstFix's automated calling assistant';
  5) voicemail: 'Sarah, ConstFix's assistant' (name + reason + callback number only).
Fake clients only: nothing leaves the machine."""
import pytest

from leadbot import app_api
from leadbot.voice import calls, consent, relay, script
from leadbot.voice.session import CallSession

LIST = ("Number,What they do,Company,Who to call,consent\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes\n"
        "020 7946 0002,Block management,Elm Estates Ltd,Office,y\n"
        "020 7946 0003,Lettings,Ash Lettings Ltd,,yes\n")
BRIEFED_LIST = ("Number,What they do,Company,Who to call,consent,Team briefed\n"
                "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,yes\n"
                "020 7946 0002,Block management,Elm Estates Ltd,Office,y,\n"
                "020 7946 0003,Lettings,Ash Lettings Ltd,,yes,no\n")
NOT_BRIEFED = ["Who?", "Sorry, who?", "What company?", "I don't know anything about this", "Is this a sales call?",
               "Who is this?", "What's this about?", "Never heard of ConstFix", "Sarah who?",
               "What arrangement? We haven't set up anything"]
ASKED = ["Am I talking to a real person?", "Are you a robot?", "Is this AI?", "Are you human?"]


def load(ctx, text=LIST):
    return consent.import_rows(ctx, consent.rows_from_upload("list.csv", text.encode()))


def row(ctx, company):
    return ctx.db.one("SELECT * FROM call_consent WHERE company=?", (company,))


def call(ctx, company="Oak Block Management Ltd"):
    calls.ensure(ctx.db)
    cid = row(ctx, company)["id"]
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, f"tok{cid}", "twilio", "dialing"))


def brief(ctx, company, value=True):
    return consent.mark(ctx, row(ctx, company)["id"], "team_briefed", value, by="Ray")


# ---------------------------------------------------------------- 1) the field: default false, only Ray sets it
def test_team_briefed_is_false_by_default_and_never_inferred(ctx):
    load(ctx)
    for r in ctx.db.all("SELECT * FROM call_consent"):
        assert r["team_briefed"] == 0 and r["team_briefed_date"] is None and r["team_briefed_source"] is None
        assert consent.row_view(r)["team_briefed"] is False
    s = CallSession(ctx, call(ctx), llm=lambda *a: "Thank you, Ray will email you. [END]")
    s.opening()
    s.hear("Yes, we agreed to this, the whole team knows about Sarah.")       # what they say never sets it
    load(ctx)                                                                 # nor does a list without the column
    assert ctx.db.scalar("SELECT COUNT(*) FROM call_consent WHERE team_briefed=1") == 0


def test_a_table_from_before_gets_the_column_false(ctx):
    old = "\n".join(x for x in consent.SCHEMA.splitlines() if "team_briefed" not in x).replace(
        "last_outcome TEXT,", "last_outcome TEXT")
    ctx.db.executescript(old)
    assert "team_briefed" not in {r[1] for r in ctx.db.all("PRAGMA table_info(call_consent)")}
    load(ctx)
    assert {r["team_briefed"] for r in ctx.db.all("SELECT team_briefed FROM call_consent")} == {0}


def test_only_rays_column_or_tick_sets_it(ctx):
    out = load(ctx, BRIEFED_LIST)
    assert out["team_briefed"] == 1
    oak = row(ctx, "Oak Block Management Ltd")
    assert oak["team_briefed"] == 1 and oak["team_briefed_date"] and oak["team_briefed_source"] == "Ray's upload"
    assert row(ctx, "Elm Estates Ltd")["team_briefed"] == 0 and row(ctx, "Ash Lettings Ltd")["team_briefed"] == 0
    # the tick in the app (Mini App Settings), with the date; and off again
    code, body = app_api.voice_post(ctx, "voice/mark", {"id": row(ctx, "Elm Estates Ltd")["id"],
                                                        "what": "team_briefed", "value": True}, "Ray")
    assert code == 200 and body["row"]["team_briefed"] is True and body["row"]["team_briefed_date"]
    assert row(ctx, "Elm Estates Ltd")["team_briefed_source"] == "Ray (app tick)"
    brief(ctx, "Elm Estates Ltd", False)
    assert row(ctx, "Elm Estates Ltd")["team_briefed"] == 0 and row(ctx, "Elm Estates Ltd")["team_briefed_date"] is None
    # an upload: blank leaves it, 'no' clears it
    load(ctx, BRIEFED_LIST.replace("Jane,yes,yes", "Jane,yes,"))
    assert row(ctx, "Oak Block Management Ltd")["team_briefed"] == 1
    load(ctx, BRIEFED_LIST.replace("Jane,yes,yes", "Jane,yes,no"))
    assert row(ctx, "Oak Block Management Ltd")["team_briefed"] == 0
    ev = [e for e in ctx.db.all("SELECT data FROM events WHERE type='voice_consent_mark'")]
    assert ev and not any("7946" in (e["data"] or "") for e in ev)         # never a number in an event
    page = (__import__("pathlib").Path(__file__).resolve().parents[1] / "leadbot" / "webapp" / "app_page.py")
    assert 'data-w="team_briefed"' in page.read_text()


# ---------------------------------------------------------------- 2) the two openings
BODY = ("We're calling to tell you about our repairs and maintenance services, and to ask whether you'd like to add "
        "us to your contractors list. We work right through Christmas, including the 31st. Would that be of interest?")
BRIEFED = "Hi, it's Sarah from ConstFix, have you got two minutes?"       # Ray 17 Dec 14:44 (his prompt, step 1)
UNBRIEFED = "Hi, it's Sarah, ConstFix's virtual assistant, calling on behalf of the management team. " + BODY


def test_openings_exact_text(ctx):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd")
    s = CallSession(ctx, call(ctx), llm=lambda *a: pytest.fail("no model for the opening"))
    assert s.opening() == BRIEFED                                                # Ray's 23:19 script, word for word
    s2 = CallSession(ctx, call(ctx, "Elm Estates Ltd"), llm=lambda *a: pytest.fail("no model"))
    assert s2.opening() == UNBRIEFED
    assert script.opening(True).lower().count("assistant") == 0                  # briefed: no assistant line
    assert script.opening(False).lower().count("assistant") == 1                 # otherwise said once
    for text in (s.opening(), s2.opening()):
        assert script.check_reply(text)[1] is None                               # neither claims to be a person
        assert "record" not in text.lower() and "8144" not in text and "Maria" not in text and "£" not in text


def test_twilio_greeting_follows_the_row(ctx):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd")
    cid = call(ctx)
    tok = ctx.db.scalar("SELECT token FROM voice_calls WHERE id=?", (cid,))
    code, body = relay.answer(ctx, tok, {"AnsweredBy": "human"}, "https://voice.example")
    assert code == 200 and "Hi, it's Sarah from ConstFix, have you got two minutes?" in body
    cid2 = call(ctx, "Elm Estates Ltd")
    tok2 = ctx.db.scalar("SELECT token FROM voice_calls WHERE id=?", (cid2,))
    body2 = relay.answer(ctx, tok2, {"AnsweredBy": "human"}, "https://voice.example")[1]
    assert "virtual assistant, calling on behalf of the management team. We" in body2


# ---------------------------------------------------------------- 3) the truth, both openings
@pytest.mark.parametrize("briefed", [True, False])
@pytest.mark.parametrize("asked", ASKED)
def test_asked_if_a_person_the_truth_at_once_in_both(ctx, briefed, asked):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd", briefed)
    s = CallSession(ctx, call(ctx), llm=lambda *a: pytest.fail("the truth never comes from the model"))
    s.opening()
    assert s.hear(asked) == (script.disclosure_for(asked), False)
    assert script.AI_TRUTH.startswith("I'm ConstFix's automated calling assistant, not a person.")
    assert script.AI_DISCLOSURE.startswith("Yes, I am. I'm ConstFix's AI assistant")


@pytest.mark.parametrize("briefed", [True, False])
def test_a_reply_claiming_or_implying_to_be_a_person_is_replaced_in_both(ctx, briefed):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd", briefed)
    bad = iter(["Yes, I'm a real person.", "I'm at my desk, so I can note it down.", "My office is in Croydon.",
                "I'm 28 and live in Kent.", "My family uses ConstFix too.", "I'm in the office until five."])
    seen = []
    s = CallSession(ctx, call(ctx), llm=lambda system, user: (seen.append(system), next(bad))[1])
    s.opening()
    for said in ("Yes, Jane speaking.", "OK, go on.", "Fine.", "Right.", "Sure.", "Go on then."):
        assert s.hear(said) == (script.AI_TRUTH, False), said
    assert all("Never claim to be human and never imply it" in p for p in seen)
    assert ("agreed beforehand" in seen[0]) is briefed and ("You said at the start" in seen[0]) is (not briefed)


# ---------------------------------------------------------------- 4) an answerer who wasn't briefed
@pytest.mark.parametrize("briefed", [True, False])
@pytest.mark.parametrize("said", NOT_BRIEFED)
def test_an_answerer_who_doesnt_know_constfix_hears_virtual_assistant_next(ctx, briefed, said):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd", briefed)
    model_said = "Yes, honestly, it's about getting us on your contractors list. Have you got two minutes?"
    model = (lambda *a: model_said) if briefed and not script.who_confused(said) else \
        (lambda *a: pytest.fail("said in code, not by the model"))
    s = CallSession(ctx, call(ctx), llm=model)
    s.opening()
    reply, end = s.hear(said)
    assert not end
    if not briefed:                                  # Ray 16 Dec rule 4, unchanged: the full assistant line, in code
        assert reply.startswith("I'm ConstFix's automated calling assistant, not a person.")
        assert "contractors list" in reply
        assert s.transcript[-1]["note"] == "answerer didn't know ConstFix / Sarah: automated assistant said"
    elif script.who_confused(said):                  # SIM 17 Dec: a briefed firm asking who -> the short line
        assert reply == script.BRIEFED_WHO
        assert s.transcript[-1]["note"] == "asked who is calling (briefed): name + ConstFix"
    else:                                            # a briefed firm: 'a sales call?' / 'what arrangement?' -> the model
        # SARAH-FLOW (Ray's test call #23): one time check a call - the opening asked it, so the model's second
        # 'Have you got two minutes?' goes
        assert reply == model_said.replace(" Have you got two minutes?", "") and script.UNBRIEFED_LINE not in reply


@pytest.mark.parametrize("said", ["I don't know who does contractors, to be honest. Try the general inbox.",
                                  "I don't know, try the inbox.", "Yeah, go on, what's it about?",
                                  "Who's that does contractors?", "What company do you use for repairs?",
                                  "I don't know who looks after that."])
def test_normal_answers_never_get_the_assistant_line_on_a_briefed_call(ctx, said):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd", True)
    s = CallSession(ctx, call(ctx), llm=lambda *a: "Ah, no worries. Which team looks after contractors there?")
    s.opening()
    reply, _ = s.hear(said)
    assert not script.unbriefed_answerer(said), said
    assert script.UNBRIEFED_LINE not in reply and script.BRIEFED_WHO not in reply


def test_normal_answers_do_not_trigger_it():
    for said in ("Yes, Jane speaking.", "She's in a meeting, can I take a message?", "The leak is in flat 3",
                 "Hold on, I'll get her", "Who should I say is calling?", "Yes, what can I do for you?",
                 "We manage 40 blocks in Croydon", "I don't know who does contractors, to be honest.",
                 "I don't know, try the general inbox.", "Yeah go on, what's it about?",
                 "I'm not sure who handles that, sorry."):
        assert not script.unbriefed_answerer(said), said


def test_opt_out_still_comes_first(ctx):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd")
    s = CallSession(ctx, call(ctx), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s.opening()
    assert s.hear("Never heard of you - don't call us again.") == (script.opt_out_close(ctx.limits), True)
    assert row(ctx, "Oak Block Management Ltd")["state"] == "withdrawn"


# ---------------------------------------------------------------- 5) voicemail; still OFF
def test_voicemail_and_still_off(ctx):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd")
    vm1 = CallSession(ctx, call(ctx)).voicemail()
    assert vm1 == ("Hello, this is Sarah, ConstFix's assistant, calling on behalf of the management team about our "
                   "repairs and maintenance services. Please call us on 020 3290 8568, or write to us at 71 to 75 "
                   "Shelton Street, London WC2H 9JQ. Thank you.")
    vm2 = CallSession(ctx, call(ctx, "Elm Estates Ltd")).voicemail()
    assert vm2.startswith("Hello, this is Sarah, ConstFix's virtual assistant, calling on behalf of the management")
    for vm in (vm1, vm2):
        assert "8144" not in vm and "Jane" not in vm and "info@" not in vm      # name + reason + how to reach us
    assert script.wording_approved() is True                                     # Ray approved 23:23
    # voice is pinned OFF in tests (conftest _voice_off_in_tests); the live switch: test_live_voice_config
    assert ctx.limits.get("voice", "enabled") is False and calls.gate(ctx)


# ---------------------------------------------------------------- Ray 16 Dec 23:14: the group-poll column of his list
POLL = "Internal agreement: do not mention AI during calls"
AGREED = "Agreed internally: do not mention AI during calls"
POLL_LIST = (f"Number,What they do,Company,Who to call,consent,{POLL}\n"
             f"020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,{AGREED}\n"
             "020 7946 0002,Block management,Elm Estates Ltd,Office,yes,\n"
             f"07700 900123,Lettings,Birch Lettings Ltd,Tom,yes,{AGREED}\n")


def _today():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()


def test_rays_internal_agreement_column_sets_team_briefed_from_the_group_poll(ctx, caplog):
    out = load(ctx, POLL_LIST)
    assert out["imported"] == 3 and out["team_briefed"] == 2 and out["held_mobiles"] == 1
    oak, elm, birch = (row(ctx, c) for c in ("Oak Block Management Ltd", "Elm Estates Ltd", "Birch Lettings Ltd"))
    assert oak["team_briefed"] == 1 and oak["team_briefed_source"] == "group poll, confirmed by Ray"
    assert oak["team_briefed_date"] == _today()                              # no date column: the upload day
    assert oak["consent_source"] == "Ray confirmed 16 Dec 2026 (partner list + group poll)"
    assert elm["team_briefed"] == 0 and elm["team_briefed_source"] is None    # a row without it stays false
    assert elm["consent_source"] == "Ray confirmed 16 Dec 2026 (partner list)"
    assert birch["team_briefed"] == 1 and birch["state"] == "held"           # a mobile is still held
    assert CallSession(ctx, call(ctx)).opening() == BRIEFED
    assert CallSession(ctx, call(ctx, "Elm Estates Ltd")).opening() == UNBRIEFED
    dump = " ".join(r["data"] or "" for r in ctx.db.all("SELECT data FROM events")) + caplog.text
    assert "7946" not in dump and "900123" not in dump                       # never a number in events or logs
    v = consent.row_view(oak)
    assert v["team_briefed"] is True and v["team_briefed_source"] == "group poll, confirmed by Ray"
    assert "7946" not in v["number"]
    assert load(ctx, POLL_LIST)["updated"] == 3 and ctx.db.scalar("SELECT COUNT(*) FROM call_consent") == 3


def test_a_list_whose_consent_is_the_internal_agreement(ctx):
    text = (f"Number,What they do,Company,Who to call,{POLL}\n"
            f"020 7946 0000,Block management,Oak Block Management Ltd,Jane,{AGREED}\n"
            "020 7946 0002,Block management,Elm Estates Ltd,Office,\n"
            "020 7946 0003,Lettings,Ash Lettings Ltd,Sam,Not agreed\n")
    out = load(ctx, text)
    assert out["imported"] == 1 and out["no_consent"] == 2 and out["team_briefed"] == 1
    assert [r["company"] for r in ctx.db.all("SELECT company FROM call_consent")] == ["Oak Block Management Ltd"]
    assert row(ctx, "Oak Block Management Ltd")["consent_source"].endswith("(partner list + group poll)")


@pytest.mark.parametrize("head", [POLL, "Internal agreement", "Do not mention AI", "internal agreement - don't "
                                  "mention AI on calls", "Agreed internally (do not mention AI)", "INTERNAL AGREEMENT"])
def test_the_poll_column_is_matched_loosely_and_never_taken_for_consent(ctx, head):
    text = (f"Number,What they do,Company,Who to call,consent,{head}\n"
            f"020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,{AGREED}\n"
            "020 7946 0002,Block management,Elm Estates Ltd,Office,yes,no\n")
    out = load(ctx, text)
    assert out["imported"] == 2 and out["team_briefed"] == 1
    assert row(ctx, "Oak Block Management Ltd")["team_briefed"] == 1
    assert row(ctx, "Elm Estates Ltd")["team_briefed"] == 0


@pytest.mark.parametrize("cell,want", [(AGREED, True), ("agreed", True), ("Yes", True), ("✓", True),
                                       ("Not agreed", False), ("no", False), ("Disagreed", False), ("", None)])
def test_agreement_cells(cell, want):
    assert consent.agreed(cell) is want


@pytest.mark.parametrize("head,cell,want", [("Date", "15/12/2026", "2026-12-15"), ("Date of poll", "2026-12-14",
                                            "2026-12-14"), ("Agreed on", "13 Dec 2026", "2026-12-13"),
                                            ("Date", "46370", "2026-12-14"), ("Date", "soon", None)])
def test_a_date_column_gives_the_briefing_date(ctx, head, cell, want):
    text = (f"Number,What they do,Company,Who to call,consent,{POLL},{head}\n"
            f"020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes,{AGREED},{cell}\n")
    load(ctx, text)
    assert row(ctx, "Oak Block Management Ltd")["team_briefed_date"] == (want or _today())
    assert row(ctx, "Oak Block Management Ltd")["company"] == "Oak Block Management Ltd"


def test_a_mobile_the_list_marks_as_a_company_line_is_not_held(ctx):
    text = (f"Number,What they do,Company,Company line,Who to call,consent,{POLL}\n"
            f"07700 900123,Lettings,Birch Lettings Ltd,yes,Tom,yes,{AGREED}\n"
            "07700 900124,Lettings,Fir Lettings Ltd,,Ann,yes,\n"
            "07700 900125,Lettings,Yew Lettings Ltd,no,Bo,yes,\n")
    out = load(ctx, text)
    assert out["held_mobiles"] == 2
    birch = row(ctx, "Birch Lettings Ltd")
    assert birch["state"] == "ok" and birch["company_line"] == 1 and birch["company"] == "Birch Lettings Ltd"
    assert row(ctx, "Fir Lettings Ltd")["state"] == "held" and row(ctx, "Yew Lettings Ltd")["state"] == "held"


# ---------------------------------------------------------------- Ray 23:16: 'Sarah', never a human job title or role
@pytest.mark.parametrize("bad", ["I'm a manager at ConstFix.", "Sarah, a manager at ConstFix, speaking.",
                                 "I'm calling from our office.", "I'm one of the team here.",
                                 "My colleague Ray will email you.", "I work at ConstFix.", "I'm the office manager.",
                                 "I'm staff at ConstFix.", "I'm an employee of ConstFix.", "I'm a member of staff.",
                                 "I've worked with your block before.", "As a manager I can tell you that."])
def test_a_job_title_or_role_is_replaced_by_the_truth(bad):
    assert script.check_reply(bad) == (script.AI_TRUTH, "claimed to be a person / personal details"), bad


@pytest.mark.parametrize("ok", ["I'm calling from ConstFix.", "I'm Sarah from ConstFix.",
                                "I'm ConstFix's automated calling assistant.", "Is the director around?",
                                "Could the manager call Ray back?", "The management team set this up."])
def test_true_lines_pass(ok):
    assert script.check_reply(ok)[1] is None, ok


@pytest.mark.parametrize("briefed", [True, False])
def test_a_model_reply_with_a_job_title_never_reaches_the_line(ctx, briefed):
    load(ctx)
    brief(ctx, "Oak Block Management Ltd", briefed)
    s = CallSession(ctx, call(ctx), llm=lambda *a: "Yes, I'm the office manager at ConstFix, one of the team.")
    s.opening()
    assert s.hear("OK, go on.") == (script.AI_TRUTH, False)
    sp = script.system_prompt("Oak Ltd", "Jane", briefed)
    # BRAIN 17 Dec (Ray's call 9): the prompt no longer offers 'on behalf of the management team' - it forbids it
    assert "Sarah" in sp and "Never give yourself a job title or a role" in sp and "on behalf of the management team" \
        not in sp and "never say you're calling on behalf of anyone" in sp and "Maria" not in sp


def test_sarah_everywhere_maria_nowhere():
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    for f in list((root / "leadbot" / "voice").glob("*.py")) + [root / "leadbot" / "webapp" / "app_page.py"]:
        assert "Maria" not in f.read_text(), f
    for line in (script.OPENING_BRIEFED, script.OPENING_UNBRIEFED, script.VOICEMAIL_BRIEFED,
                 script.VOICEMAIL_UNBRIEFED):
        assert "Sarah" in line
    assert script.NAME == "Sarah" and script.wording_approved() is True


# ---------------------------------------------------------------- Ray's script 23:19: contractors list, email, close
def _talk(ctx, company="Oak Block Management Ltd", replies=("Great - who looks after your contractors?",)):
    it = iter(replies)
    s = CallSession(ctx, call(ctx, company), llm=lambda *a: next(it))
    s.opening()
    return s


def test_interested_a_role_address_is_taken_then_the_close_then_goodbye(ctx):
    load(ctx)
    s = _talk(ctx)
    assert s.hear("Yes, that could be of interest.") == ("Great - who looks after your contractors?", False)
    # Ray 17 Dec (SALES 2.23): the address is read back once, then the close
    assert s.hear("Send it to contractors at oak block dot co dot uk please") == (
        "So that's contractors, at, oakblock, dot co dot uk. Is that right?", False)
    reply, end = s.hear("Yes, that's right.")
    # BRAIN2: Ray's short close (17 Dec 15:10 UK) - its own thanks left out after 'Thank you, ...' (never twice)
    assert not end and reply == ("Thank you, we'll email the details to that address. You can email us at sales at "
                                 "constfix dot co dot uk, and if you'd rather we didn't call again, just say and "
                                 "we'll take you off our list. Bye.")
    c = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (s.call_id,))
    assert c["email_given"] == "contractors@oakblock.co.uk" and c["email_kind"] == "role"
    assert s.hear("Lovely, thanks.") == ("", True) and s.outcome == "talked"   # BRAIN2: the close said 'Bye.'
    assert not any("oakblock" in (e["data"] or "") for e in ctx.db.all("SELECT data FROM events"))   # never logged


def test_free_mail_is_refused_and_never_stored(ctx):
    load(ctx)
    s = _talk(ctx)
    assert s.hear("It's oakblock at gmail dot com") == (script.EMAIL_FREEMAIL, False)
    assert ctx.db.scalar("SELECT email_given FROM voice_calls WHERE id=?", (s.call_id,)) is None


def test_a_named_address_gets_one_ask_then_is_held_for_the_director_check(ctx):
    load(ctx)
    s = _talk(ctx)
    assert s.hear("Email jane dot smith at oakblock dot co dot uk") == (script.EMAIL_ROLE_ASK, False)
    # Ray 17 Dec 10:27 UK ('yes take it'): they won't give a team address -> theirs is taken, read back, then the close
    assert s.hear("No, just use jane dot smith at oakblock dot co dot uk") == (
        "So that's jane dot smith, at, oakblock, dot co dot uk. Is that right?", False)
    reply, end = s.hear("Yep.")
    assert reply.startswith(script.EMAIL_THANKS) and not end
    c = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (s.call_id,))
    assert c["email_given"] == "jane.smith@oakblock.co.uk" and c["email_kind"] == "person"
    s.hear("Thanks.")
    from leadbot.voice import handoff
    mails = []
    handoff.hand_off(ctx, s.call_id, llm=lambda *a: {"interested": "yes"},
                     send=lambda c_, subj, body: mails.append(body) or True)
    assert "Email for contractors: jane.smith@oakblock.co.uk - HELD, do not email it" in mails[0]   # fail closed


def test_a_personal_work_address_is_taken_when_there_is_no_team_one_and_a_wrong_read_back_is_asked_again(ctx):
    load(ctx)
    s = _talk(ctx)
    assert s.hear("It's jane dot smith at oakblock dot co dot uk") == (script.EMAIL_ROLE_ASK, False)
    assert s.hear("No, there isn't one.") == ("So that's jane dot smith, at, oakblock, dot co dot uk. Is that right?",
                                             False)
    assert s.hear("No, it's smyth.") == (script.EMAIL_SPELL, False)   # wrong: asked to spell it (Ray 23:16), never guessed
    c = ctx.db.one("SELECT email_given, email_kind FROM voice_calls WHERE id=?", (s.call_id,))
    assert c["email_kind"] == "person" and "jane" not in str(ctx.db.all("SELECT data FROM events"))  # address only
    assert s.hear("jane dot smyth at oakblock dot co dot uk").__getitem__(0).startswith("So that's jane dot smyth")
    assert s.hear("That's it.")[0].startswith(script.EMAIL_THANKS)
    assert ctx.db.scalar("SELECT email_given FROM voice_calls WHERE id=?", (s.call_id,)) == "jane.smyth@oakblock.co.uk"


def test_not_interested_still_hears_who_we_are_and_dont_call_goes_on_the_list(ctx):
    load(ctx)
    s = _talk(ctx, replies=("No problem at all. [END]",))
    reply, end = s.hear("Maybe another time, we're busy.")
    assert reply == "No problem at all. " + script.close(ctx.limits) and not end     # BRAIN2: Ray's short close
    assert s.hear("Actually please don't call us again.") == (script.opt_out_close(ctx.limits), True)
    assert row(ctx, "Oak Block Management Ltd")["state"] == "withdrawn"
    assert ctx.db.is_suppressed("phone", "442079460000")
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='voice_consent_withdrawn'") == 1     # logged
    s2 = _talk(ctx, "Elm Estates Ltd")
    bye, end2 = s2.hear("Not interested, thanks.")                                # an opt-out: also who we are
    assert end2 and "sales at constfix dot co dot uk" in bye and "Shelton Street" not in bye   # BRAIN3: email only


def test_every_ending_says_who_we_are_and_the_address_comes_from_config(ctx):
    for text in (script.contact_line(ctx.limits), script.voicemail(True, ctx.limits), script.voicemail(False, ctx.limits)):
        assert "71 to 75 Shelton Street, London WC2H 9JQ" in text and "8144" not in text and "info@" not in text
    # BRAIN3 (Ray 17 Dec 15:18 UK, 'no address unless asked'): every ending says how to reach us - the email
    for text in (script.close(ctx.limits), script.opt_out_close(ctx.limits), script.error_close(ctx.limits)):
        assert "sales at constfix dot co dot uk" in text and "Shelton" not in text and "info@" not in text
    # BRAIN2 (Ray 17 Dec 15:10 / 15:18 UK): the close gives our email and the opt-out; the address only when asked
    assert "sales at constfix dot co dot uk" in script.close(ctx.limits) and "Shelton" not in script.close(ctx.limits)

    class _Id:
        def get(self, *keys, default=None):
            if keys == ("identity",):
                return {"form_address": {"number": "10", "street": "Test Road", "town": "London",
                                         "postcode": "E1 1AA"}}
            return default
    assert "10 Test Road, London E1 1AA" in script.contact_line(_Id())            # the forms' address, from config
    from leadbot.forms.answers import office_for
    assert office_for(dict(ctx.limits.get("identity"))).get("street") == "Shelton Street"


def test_no_price_no_booking_no_times_on_these_calls():
    for bad in ("Our call-out is £100 + VAT.", "It's £95 a visit.", "I'll book you in for Monday.",
                "We can be there within 2 hours.", "We'll sign a maintenance contract."):
        assert script.check_reply(bad)[0] == script.FALLBACK, bad
    for ok in ("Would you like to add us to your contractors list?", "We work right through Christmas, including "
               "the 31st.", "We're SafeContractor and CHAS accredited."):
        assert script.check_reply(ok)[1] is None, ok
    # Ray 17 Dec 14:44 (his prompt): no price at all - the call-out too is now replaced
    assert script.check_reply("Our call-out is £120 + VAT to attend, investigate, find the problem and quote.")[1] \
        == "price"
    assert "never give any price" in script.system_prompt(None, None)


# ---------------------------------------------------------------- Ray 17 Dec 05:09: signed contracts, no names stored
# Ray's list (17 Dec) carries the signed contracts: 'Mutual agreement on AI disclosure' + 'Contract signed: AI not
# stated at call start; confirmed only if asked'. Fake firms / numbers / names only.
CONTRACT_HEAD = ("Number,What they do,Company,Who to call,Mutual agreement on AI disclosure,"
                 "Contract signed: AI not stated at call start; confirmed only if asked\n")
AGREED = "Agreed by both parties: AI not announced at call start; confirmed if asked"
SIGNED = "Signed: don't open by saying I'm AI; say yes if asked"
CONTRACT_LIST = (CONTRACT_HEAD
                 + f'020 7946 0000,Block management,Oak Block Management Ltd,Jane Example (founder),"{AGREED}","{SIGNED}"\n'
                 + f'020 7946 0002,Block management,Elm Estates Ltd,Office,"{AGREED}","{SIGNED}"\n'
                 + f'020 7946 0003,Lettings,Ash Lettings Ltd,Sam Example,"{AGREED}",Not signed\n'
                 + f'07700 900123,Block management,Fir Mobile Ltd,Office,"{AGREED}","{SIGNED}"\n')


def test_rays_signed_contract_list_imports_briefed(ctx):
    out = load(ctx, CONTRACT_LIST)
    assert out["imported"] == 3 and out["no_consent"] == 1 and out["team_briefed"] == 3 and out["held_mobiles"] == 1
    for company in ("Oak Block Management Ltd", "Elm Estates Ltd", "Fir Mobile Ltd"):
        r = row(ctx, company)
        assert r["team_briefed"] == 1 and r["team_briefed_source"] == consent.CONTRACT_SOURCE
        assert r["consent_source"] == consent.CONSENT_SOURCE_CONTRACT
    assert row(ctx, "Ash Lettings Ltd") is None                       # 'Not signed': not imported, never called
    assert row(ctx, "Fir Mobile Ltd")["state"] == "held"              # a mobile still waits for Ray's company-line tick


def test_a_contract_column_alone_about_the_ai_line_also_briefs(ctx):
    text = ("Number,Company,Who to call,Contract signed: AI not stated at call start; confirmed only if asked\n"
            f'020 7946 0000,Oak Block Management Ltd,Office,"{SIGNED}"\n')
    out = load(ctx, text)
    assert out["imported"] == 1 and row(ctx, "Oak Block Management Ltd")["team_briefed"] == 1


def test_contract_firm_hears_hi_its_sarah_from_constfix_and_the_truth_when_asked(ctx):
    load(ctx, CONTRACT_LIST)
    s = CallSession(ctx, call(ctx), llm=lambda *a: "I'm Sarah from the office team.")
    first = s.opening()
    assert first == "Hi, it's Sarah from ConstFix, have you got two minutes?"                      # Ray 14:44
    assert "assistant" not in first.lower() and " ai" not in first.lower()
    for asked in ASKED + ["Are you a virtual assistant?", "Is this artificial intelligence?", "You a robot?", "AI?",
                          "Is Sarah a real person?", "This sounds like AI", "Is that a computer voice?",
                          "Are you real?", "Is this a recording?"]:
        said, end = s.hear(asked)                     # the truth, in code, every time - never left to the model
        assert said == script.disclosure_for(asked) and not end, asked
    for not_asked in ("Is it a real problem?", "Is this a sales call?", "Are you a contractor?"):
        assert not script.asks_if_human(not_asked), not_asked


def test_names_are_never_stored_or_prompted(ctx):
    load(ctx, CONTRACT_LIST)
    assert row(ctx, "Oak Block Management Ltd")["who"] == "founder"
    assert row(ctx, "Elm Estates Ltd")["who"] == "Office"
    dump = " ".join(str(v) for r in ctx.db.all("SELECT * FROM call_consent") for v in tuple(r))
    assert "Jane" not in dump and "Example" not in dump
    # a row stored before (a name in it) is cleaned when read and on the next upload
    ctx.db.execute("UPDATE call_consent SET who='Jane Example' WHERE company='Elm Estates Ltd'")
    assert consent.row_view(row(ctx, "Elm Estates Ltd"))["who"] == ""
    s = CallSession(ctx, call(ctx, "Elm Estates Ltd"), llm=lambda *a: "Lovely. [END]")
    assert s._who() is None
    load(ctx, CONTRACT_LIST.replace("Elm Estates Ltd,Office", "Elm Estates Ltd,"))
    assert row(ctx, "Elm Estates Ltd")["who"] is None
    for name, role in (("Jane Example (founder)", "founder"), ("Pat Example (Co-founder & MD)", "Co-founder & MD"),
                       ("Head of Maintenance", "Head of Maintenance"), ("Jane", ""), ("Mr Example", ""), ("", "")):
        assert consent.who_role(name) == role, name
