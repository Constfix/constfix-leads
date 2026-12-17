"""HUMAN-D2 17 Dec: did Sarah get ConstFix onto the firm's contractors list? Each call's outcome score (from the
existing call-end summary + transcript, no second model call), the funnel by day (SALES-RESEARCH-2's stages: dialled ->
reached -> decision-maker -> next step agreed -> on their list (Ray's tap) -> first job (Ray's tap)) with the headline
Ray's 80% target is measured on, and the same line in /calls and the morning digest. Fake data only: never a phone
number or a person's name in what is stored or shown."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from leadbot.voice import calls, handoff, quality

NUMBER = "+447700900123"                                 # Ofcom drama range: never a real line
_TOK = iter(range(1, 10_000))


def _row(ctx, test=0, company="Oak Block Management Ltd"):
    calls.ensure(ctx.db)
    number = NUMBER[:-1] + str(test)
    have = ctx.db.one("SELECT id FROM call_consent WHERE number=?", (number,))
    if have:
        return have["id"]
    return ctx.db.insert("INSERT INTO call_consent(number, company, who, state, test, line, team_briefed, "
                         "consent_source, imported_at) VALUES (?,?,?,?,?,?,?,?,datetime('now'))",
                         (number, company, "Office", "ok", test, "test" if test else "landline", 1, "signed contract"))


def _call(ctx, them=(), outcome="talked", state="done", test=0, email=None, answered=None, day=None, kind="role"):
    cid = _row(ctx, test)
    tx = [{"who": "ai", "text": "Hello, it's Sarah from ConstFix."}] + [{"who": "them", "text": t} for t in them]
    started = day or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, outcome, started_at, "
                         "ended_at, transcript, email_given, email_kind, answered_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (cid, f"tok{next(_TOK)}", "sip", test, state, outcome, started, started, json.dumps(tx), email,
                          kind if email else None, answered))


def _score(ctx, call_id, summary=None):
    return quality.score(ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (call_id,)), summary)


# ------------------------------------------------------------ 1. each call's outcome
@pytest.mark.parametrize("said, main, extra", [
    (["Yes, we can add you to our approved contractors list."], "agreed_to_add", {"decision_maker": True}),
    (["I'll send you our supplier onboarding form."], "agreed_to_add", {"next_step": True}),
    (["Speaking. I look after the contractors here, but we're fully covered."], "not_interested",
     {"decision_maker": True, "next_step": False}),
    (["We've got a small leak at one of our blocks, could you quote for it?"], "small_job", {"next_step": True}),
    (["We won't add you, sorry."], "talked", {}),
    (["You'd need to speak to the procurement team about that."], "referred", {"referred_role": "procurement team"}),
    (["Speak to Dave Example in facilities."], "referred", {"referred_role": "facilities"}),
    (["Can you call back tomorrow morning? I'm in a meeting."], "callback", {"callback_when": "tomorrow morning"}),
    (["Busy right now, ring me again."], "callback", {"callback_when": "yes"}),
    (["Sorry, wrong number."], "wrong_number", {}),
    (["Not interested, thanks, we're all sorted."], "not_interested", {}),
])
def test_each_call_gets_an_outcome_from_what_the_caller_said(ctx, said, main, extra):
    s = _score(ctx, _call(ctx, said))
    assert s["main"] == main and s["reached"] and s["conversation"]
    for k, v in extra.items():
        assert s[k] == v
    assert "dave" not in json.dumps(s).lower()                           # a role only, never a person's name


def test_voicemail_no_answer_and_an_email(ctx):
    assert _score(ctx, _call(ctx, outcome="voicemail"))["outcomes"] == ["voicemail"]
    assert _score(ctx, _call(ctx, outcome="talked", answered="machine_end_beep"))["main"] == "voicemail"
    na = _score(ctx, _call(ctx, outcome="no_answer", state="no_answer"))
    assert na["outcomes"] == ["no_answer"] and not na["reached"]
    em = _score(ctx, _call(ctx, ["Send it to contractors at oakblock dot co dot uk"], email="contractors@oakblock.co.uk"))
    assert em["main"] == "email_given" and em["next_step"] and not em["decision_maker"]   # reception can
    s = _score(ctx, _call(ctx, ["Please don't call us again."], outcome="opted_out"))
    assert s["main"] == "not_interested" and "callback" not in s["outcomes"]
    hung = _score(ctx, _call(ctx, [], outcome="no_conversation"))
    assert hung["reached"] and not hung["conversation"] and hung["main"] == "no_conversation"


def test_the_call_end_summary_gives_the_score_without_a_second_model_call(ctx):
    cid = _call(ctx, ["Hmm, maybe."])
    asked = []

    def llm(system, text):
        asked.append(system)
        return {"interested": "yes", "agreed_to_add": "yes", "decision_maker": "yes", "added_to_list": "yes",
                "first_job": "yes", "callback_when": "ring John back on Monday after 2pm",
                "referred_role": "Dave Example", "who_looks_after_contractors": ""}

    mails = []
    res = handoff.hand_off(ctx, cid, llm=llm, send=lambda c, subj, body: mails.append(body) or True)
    assert len(asked) == 1 and "agreed_to_add" in asked[0] and "NEVER a person's name" in asked[0]
    stored = json.loads(ctx.db.one("SELECT summary FROM voice_calls WHERE id=?", (cid,))["summary"])
    sc = stored["score"]
    assert sc["main"] == "agreed_to_add" and sc["next_step"] and sc["decision_maker"]
    assert sc["callback_when"] == "monday after 2pm"
    assert "added_to_list" not in stored and "first_job" not in stored           # Ray's taps: never from the model
    row = ctx.db.one("SELECT ray_list_at, ray_job_at FROM voice_calls WHERE id=?", (cid,))
    assert row["ray_list_at"] is None and row["ray_job_at"] is None
    assert "referred_role" not in stored and "referred" not in sc["outcomes"]   # a name is never kept as the role
    assert "john" not in json.dumps(stored).lower() and "dave" not in json.dumps(stored).lower()
    assert "score:" not in mails[0] and "agreed to add: yes" in mails[0]
    assert res["summary"]["score"] == sc


def test_a_call_with_no_words_is_still_scored_at_hand_off(ctx):
    cid = _call(ctx, outcome="voicemail")
    handoff.hand_off(ctx, cid, llm=lambda *a: pytest.fail("no model call for a voicemail"), send=lambda *a: True)
    stored = json.loads(ctx.db.one("SELECT summary FROM voice_calls WHERE id=?", (cid,))["summary"])
    assert stored == {"score": {"v": 2, "main": "voicemail", "outcomes": ["voicemail"], "reached": False,
                                "conversation": False, "decision_maker": False, "next_step": False}}


def test_role_and_time_words_only():
    assert quality.role_only("Dave Smith") == "" and quality.role_only("Jane (procurement)") == "procurement"
    assert quality.role_only("Head of Facilities") == "head of facilities"
    assert quality.when_words("call Jane tomorrow at 3pm") == "tomorrow at 3pm"
    assert quality.when_words("Jane") == "yes" and quality.when_words("") == ""


# ------------------------------------------------------------ 2. the funnel and the conversion %
def _day(d):
    return (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%d 10:00:00")


def _fill(ctx):
    ids = [_call(ctx, ["Speaking. Yes, we can add you to our list."], day=_day(1)),          # DM + next step
           _call(ctx, ["Email contractors at oakblock dot co dot uk"], email="contractors@oakblock.co.uk", day=_day(1)),
           _call(ctx, ["I look after contractors, but we're not interested."], day=_day(1)),   # DM, no next step
           _call(ctx, outcome="voicemail", day=_day(1)),
           _call(ctx, ["Call back on Friday."], day=_day(0)),
           _call(ctx, outcome="no_answer", state="no_answer", day=_day(0)),
           _call(ctx, ["Yes, add us."], test=1, day=_day(0))]               # Ray's test phone: not in the real funnel
    return ids


def test_the_funnel_by_day_and_the_headline_rate(ctx):
    ids = _fill(ctx)
    f = quality.funnel(quality.rows_between(ctx, _day(1)[:10]))
    assert (f["dialled"], f["reached"], f["decision_maker"], f["next_step"], f["added_to_list"], f["first_job"]) == \
        (6, 4, 2, 2, 0, 0)
    assert f["headline_pct"] == 50 and f["next_step_of_reached_pct"] == 50 and f["dm_next_step"] == 1
    assert (f["agreed_to_add"], f["email_given"], f["callback"], f["not_interested"], f["voicemail"],
            f["no_answer"]) == (1, 1, 1, 1, 1, 1)
    line = quality.funnel_line(f)
    assert line.startswith("next step agreed with 50% of decision-makers reached (1 of 2; target 80%) · ")
    assert "dialled 6 → reached 4 → decision-maker 2 → next step agreed 2 → on their list (Ray) 0 → first job " \
           "(Ray) 0" in line
    # Ray's taps are the only way the last two stages move
    from leadbot.telegram_bot import TelegramBot
    bot = TelegramBot.__new__(TelegramBot)
    bot.ctx, bot.n = ctx, ctx.notifier
    bot.handle_callback(f"vcall_list:{ids[0]}")
    bot.handle_callback(f"vcall_job:{ids[0]}")
    assert ctx.notifier.sent[-1][0].startswith(f"Noted: call #{ids[0]} - first job")
    assert quality.mark(ctx, "vcall_list:999999") == "That call isn't on record."
    assert quality.mark(ctx, "vcall_boom:1") == "That button isn't recognised."
    f = quality.funnel(quality.rows_between(ctx, _day(1)[:10]))
    assert (f["added_to_list"], f["first_job"]) == (1, 1)
    rep = quality.report(ctx)
    assert "Conversion funnel (real calls, by UTC day" in rep and "are Ray's taps" in rep
    assert f"  {_day(1)[:10]}: next step agreed with 50% of decision-makers reached (1 of 2" in rep
    assert f"  {_day(0)[:10]}: next step agreed: - (no decision-maker reached yet" in rep
    assert "  outcomes: agreed to add us / send their form 1 · email for our details 1" in rep
    assert "Test calls (Ray's phone, not counted above): next step agreed with 100%" in rep
    assert "result: call back (friday)" in rep and "Ray: on their contractors list, Ray: first job" in rep
    assert "7700" not in rep and "oakblock" not in rep and "Oak Block" not in rep


def test_the_alert_carries_rays_two_taps(ctx):
    cid = _call(ctx, ["Yes, send me your details."])
    handoff.hand_off(ctx, cid, llm=lambda *a: {"interested": "yes"}, send=lambda *a: True)
    text, kw = ctx.notifier.sent[-1]
    assert kw["buttons"] == quality.mark_buttons(cid) and "Tap when they've added us" in text
    vm = _call(ctx, outcome="voicemail")
    handoff.hand_off(ctx, vm, send=lambda *a: True)
    assert "buttons" not in ctx.notifier.sent[-1][1]                    # nobody to add us: no taps


def test_calls_command_and_morning_digest_get_the_same_line(ctx, monkeypatch):
    from leadbot import morning, tg_lookups
    _fill(ctx)
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    want = quality.funnel_line(quality.funnel(quality.rows_between(ctx, since)))
    text = tg_lookups.calls_text(ctx)
    assert f"🎯 Last 7 days: {want}" in text and "(1 of 2; target 80%)" in want
    monkeypatch.setattr(ctx.settings, "dry_run", False)
    from leadbot.context import UK
    now = datetime.now(timezone.utc).astimezone(UK)
    ctx.now = lambda: now
    n = morning.numbers(ctx)
    digest = morning.render(ctx, n)
    a, b, _ = morning.yesterday_bounds(ctx)
    assert f"🎯 Sarah's conversion: {quality.summary_line(ctx, a, b)}" in digest
    for out in (text.split("Last calls:")[0], digest):
        assert "7700" not in out and "90012" not in out


def test_test_calls_only_are_labelled(ctx):
    _call(ctx, ["Yes, add us."], test=1)
    assert quality.summary_line(ctx).startswith("test calls only: next step agreed with 100% of decision-makers")
    assert quality.summary_line(ctx, "2000-01-01", "2000-01-02") == "no calls"


def test_diag_still_allows_the_report():
    from deploy.updater import core
    assert core.parse_request("leadbot voice.quality --report --n 3")[0].args[0] == "voice.quality"


# ------------------------------------------------------------ Ray's NDA: who looks after contractors = a role only
@pytest.mark.parametrize("said, kept", [
    ("Jane Example", ""), ("Jane Example (procurement)", "procurement"), ("Jane, our office manager", "office manager"),
    ("Dave Example in facilities", "facilities"), ("the property manager", "the property manager"),
    ("Head of Facilities", "Head of Facilities"), ("Mr Patel", ""), ("", "")])
def test_who_looks_after_contractors_keeps_the_role_only(said, kept):
    assert handoff.role_of(said) == kept


def test_a_caller_given_name_never_reaches_the_summary_email_or_chat(ctx):
    cid = _call(ctx, ["Jane Example looks after our contractors, she's the office manager."])
    mails = []
    handoff.hand_off(ctx, cid, llm=lambda *a: {"who_looks_after_contractors": "Jane Example, office manager",
                                              "interested": "yes", "notes": ""},
                     send=lambda c, subj, body: mails.append(body) or True)
    stored = json.loads(ctx.db.one("SELECT summary FROM voice_calls WHERE id=?", (cid,))["summary"])
    assert stored["who_looks_after_contractors"] == "office manager"
    summary_part = mails[0].split("Transcript:")[0]                    # the transcript is the call record itself
    assert "who looks after contractors: office manager" in summary_part and "Jane" not in summary_part
    assert all("Jane" not in str(t) for t in ctx.notifier.sent)
    assert "notes never name a person" in handoff.SUMMARY_SYSTEM


def test_names_already_stored_are_scrubbed_once(ctx):
    cid = _call(ctx)
    ctx.db.execute("UPDATE voice_calls SET summary=? WHERE id=?",
                   (json.dumps({"who_looks_after_contractors": "Jane Example", "interested": "yes"}), cid))
    ctx.db.kv_set(calls.SCRUB_KEY, None)
    assert calls.scrub_names(ctx.db) == 1
    assert json.loads(ctx.db.one("SELECT summary FROM voice_calls WHERE id=?", (cid,))["summary"]) == \
        {"who_looks_after_contractors": "", "interested": "yes"}
    assert calls.scrub_names(ctx.db) == 0                              # once per database
