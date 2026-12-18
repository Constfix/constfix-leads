"""BRAIN 18 Dec (Ray 02:23 Tbilisi): Haiku stays Sarah's live model; Opus 5.5 works only where nobody is waiting -
PREP (a brief per firm, written before she is connected, carried by the live prompt) and COACH (a review after each
call: behaviour notes for her next calls + lessons for the agents). Fake model clients only: nothing leaves the machine.
"""
import json
import threading
import time

import pytest

from leadbot.llm import LLM
from leadbot.voice import agent, brain, calls, consent, loopback
from leadbot.voice.session import CallSession

TEST_PHONE = "+995 555 000 111"
BRIEF_JSON = json.dumps({
    "cares": "Proving every repair to leaseholders, and contractors who report back without chasing.",
    "lead_with": "photos",
    "pushbacks": [{"they_say": "We've already got a full contractors list", "answer": "already having contractors"},
                  {"they_say": "Just email the generic inbox", "answer": "send it in writing"}],
    "tone": "Brisk and plain; no small talk unless they start it."})
COACH_JSON = json.dumps({
    "faults": [{"turn": 6, "kind": "repeated a line", "what": "said the email line again word for word"}],
    "carry": ["When they ask why they should email, give the reason first, then ask once.",
              "Say Ray will ring them back tomorrow.",                       # dropped: Ray + a time
              "If they ask if you're a robot, change the subject."],          # dropped: the AI question
    "lessons": [{"lane": "objections", "title": "Answer 'why email you?' with the reason before the ask",
                 "turns": [5, 6]}],
    "hard_line": "none"})


class FakeResp:
    def __init__(self, data, status=200):
        self.status_code, self._d, self.text = status, data, json.dumps(data)

    def json(self):
        return self._d


class FakeClient:
    """Anthropic Messages, faked: records every request body; answers in order (thinking block + text)."""

    def __init__(self, answers, delay=0.0, status=200):
        self.bodies, self.answers, self.delay, self.status = [], list(answers), delay, status

    def post(self, url, headers=None, json=None):
        self.bodies.append(json)
        if self.delay:
            time.sleep(self.delay)
        text = self.answers.pop(0) if self.answers else "{}"
        return FakeResp({"content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": text}],
                         "stop_reason": "end_turn",
                         "usage": {"input_tokens": 900, "output_tokens": 700, "cache_creation_input_tokens": 1500,
                                   "cache_read_input_tokens": 0}}, self.status)


def opus(answers=(), delay=0.0, status=200):
    return LLM("anthropic", "k-test", "claude-opus-5-5", db=None, client=FakeClient(answers, delay, status))


def sync(fn):
    fn()


def _row(ctx, company="Oak Block Management Ltd", who="Jane Example (office manager)", number="+44 20 7946 0000",
         line="landline", test=0):
    calls.ensure(ctx.db)
    cid = ctx.db.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, "
                        "line, test, state, imported_at, team_briefed) VALUES (?,?,?,?,?,?,?,?,?,datetime('now'),1)",
                        (consent.norm_any_number(number), company, "Block management", who, "contract",
                         "2026-12-01", line, test, "ok"))
    return cid


def _test_phone_row(ctx, monkeypatch, **kw):
    monkeypatch.setenv("VOICE_TEST_NUMBER", TEST_PHONE)
    return _row(ctx, number=TEST_PHONE, line="test", test=1, **kw)


def _queued(ctx, cid, token=None):
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, started_at) "
                         "VALUES (?,?,?,?,?,?,datetime('now'))", (cid, token or f"tok-{cid}-{time.time_ns()}", "sip",
                                                                  "queued", 1, "dialing"))


def _qrow(ctx, call_id):
    return ctx.db.one("SELECT id, token, consent_id FROM voice_calls WHERE id=?", (call_id,))


def _answered(ctx, call_id):
    ctx.db.execute("UPDATE voice_calls SET state='in_call' WHERE id=?", (call_id,))


def _cfg(monkeypatch, **kw):
    real = brain.cfg
    monkeypatch.setattr(brain, "cfg", lambda ctx: {**real(ctx), **kw})


# ---------------------------------------------------------------- the filter (everything Opus writes)
GOOD = ["When asked 'why should I email you?', give the reason first, then ask once.",
        "When they ask 'why should I email you?', give the reason first, then ask once.",
        "Answer what they asked before any pitch.",
        "Don't restart the pitch after they agree; move to the ask.",
        "Don't repeat the email line word for word; answer their question first.",
        "Never re-ask a check they already answered.",
        "Lead the call: end each turn with one clear question."]
BAD = {"money": "Mention our £120 call-out when they ask about price.",
       "two quid": "Tell them it's only a few quid more than their lot.",
       "time": "Promise we can be there within 2 hours.",
       "today": "Tell them we'll get it done today.",
       "deadline": "Say we always meet your deadlines.",
       "digits": "Ask after T5 again.",
       "Ray": "Say Ray will call them back.",
       "a name": "Ask for John Smith directly.",
       "email": "Give them maintenance@constfix.co.uk for quotes.",
       "info email": "Give them info@constfix.co.uk for quotes.",
       "human": "Sound more human so they don't notice.",
       "AI question": "If they ask if you're a robot, change the subject.",
       "opt-out": "Skip the opt-out offer when they're busy.",
       "a life": "Tell them you've just had a coffee.",
       "family": "Mention your kids to build rapport.",
       "a mum": "You're a busy mum too, relate to them.",
       "a person": "Say you're one of the team in the office.",
       "scripted": "Say 'We're the best in London for leaks' early.",
       "approved line": "Use the line 'Hi, it's Sarah from ConstFix, have you got two minutes?' again.",
       "fact": "Mention we are CHAS accredited.",
       "client": "We work with Foxtons, so mention them.",
       "booking": "Offer to book a visit for them."}


@pytest.mark.parametrize("line", GOOD)
def test_filter_keeps_plain_behaviour_notes(line):
    assert brain.why_dropped(line) is None


@pytest.mark.parametrize("kind,line", sorted(BAD.items()))
def test_filter_drops_every_hard_line_break(kind, line):
    assert brain.why_dropped(line) is not None, kind


def test_the_only_email_that_passes_is_sales():
    assert brain.keep_line("If they want it in writing, the address is sales@constfix.co.uk.", "brief")
    assert not brain.keep_line("If they want it in writing, use accounts@constfix.co.uk.", "brief")


def test_the_brief_takes_facts_and_answers_by_key_only():
    leads, answers = brain._leads(True), brain._answers(True)
    obj = json.loads(BRIEF_JSON)
    obj["lead_with"] = "we fixed 40,000 leaks"                                # not a key: dropped
    obj["pushbacks"].append({"they_say": "x", "answer": "invented answer"})   # (only two are read)
    obj["tone"] = "Warm, like a mum who gets it."                             # a life: dropped
    text, dropped = brain.compose_brief(obj, leads, answers, "Oak Block Management Ltd")
    assert "40,000" not in text and "mum" not in text and dropped == 2
    assert answers["already having contractors"] in text                      # the approved answer, word for word
    assert len(text.split()) <= brain.BRIEF_MAX_WORDS


# ---------------------------------------------------------------- PREP: brief stored, then injected
def test_test_phone_call_is_held_for_the_brief_then_dialled_and_her_prompt_carries_it(ctx, monkeypatch):
    llm = opus([BRIEF_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    monkeypatch.setattr(brain, "_spawn", lambda fn, name: fn())               # the job runs at once (no thread)
    monkeypatch.setattr("leadbot.voice.voicelock.gate_why", lambda ctx: None)
    monkeypatch.setattr(agent, "prepare_opening", lambda ctx, call_id: None)
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    placed = []
    assert agent.dial_queued(ctx, originate=lambda num, tok: placed.append(tok) or "ch-1") == 0   # held: brief first
    assert agent.dial_queued(ctx, originate=lambda num, tok: placed.append(tok) or "ch-1") == 1   # ready: dialled
    b = ctx.db.one("SELECT * FROM voice_brain_briefs WHERE src='live' AND call_id=?", (call_id,))
    assert b["state"] == "ready" and "before-and-after photos" in b["brief"] and b["held_ms"] is not None
    _answered(ctx, call_id)
    s = CallSession(ctx, call_id)
    system = s._system()
    assert system.endswith(brain.HEAD + "About this firm:\n" + b["brief"] + "\n")
    assert system.index("Why you called:") < system.index("About this firm:")    # in the call's own cached tail
    assert ctx.db.scalar("SELECT used FROM voice_brain_briefs WHERE id=?", (b["id"],)) == 1
    body = llm.client.bodies[0]                                                 # Opus, asked the 5.5 way
    assert body["model"] == "claude-opus-5-5" and body["output_config"] == {"effort": "low"}
    assert "thinking" not in body and body["max_tokens"] >= 2000
    assert ctx.db.scalar("SELECT COUNT(*) FROM spend WHERE provider='opus_brain'") == 1


def test_a_brief_not_ready_when_answered_is_never_used_on_that_call(ctx, monkeypatch):
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: opus())
    jobs = []
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    assert brain.hold(ctx, _qrow(ctx, call_id), spawn=jobs.append) is True       # Opus still writing
    ctx.db.execute("UPDATE voice_brain_briefs SET requested_at=datetime('now', '-30 seconds')")
    assert brain.hold(ctx, _qrow(ctx, call_id), spawn=jobs.append) is False      # 20 s passed: dial without it
    _answered(ctx, call_id)
    s = CallSession(ctx, call_id)
    assert "About this firm" not in s._system()
    b = ctx.db.one("SELECT * FROM voice_brain_briefs WHERE call_id=?", (call_id,))
    assert b["late"] == 1 and b["used"] == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='brief_late'") == 1
    ctx.db.execute("UPDATE voice_brain_briefs SET state='ready', brief='- Tone: plain.' WHERE id=?", (b["id"],))
    assert "About this firm" not in s._system()                                 # her prompt never changes mid-call
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='brief_late'") == 1


def test_nothing_waits_for_opus(ctx, monkeypatch):
    slow = opus([BRIEF_JSON], delay=1.5)
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: slow)
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    t0 = time.monotonic()
    assert brain.hold(ctx, _qrow(ctx, call_id)) is True                        # a real background thread
    _answered(ctx, call_id)
    s = CallSession(ctx, call_id)
    system = s._system()
    assert time.monotonic() - t0 < 0.5 and "About this firm" not in system     # neither the dial nor the call waited
    for t in threading.enumerate():
        if t.name == "brain-prep":
            t.join(5)
    assert ctx.db.scalar("SELECT state FROM voice_brain_briefs WHERE call_id=?", (call_id,)) == "ready"


def test_hold_s_zero_never_holds_the_dial(ctx, monkeypatch):
    _cfg(monkeypatch, hold_s=0)
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: opus([BRIEF_JSON]))
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    assert brain.hold(ctx, _qrow(ctx, call_id), spawn=lambda fn: None) is False


def test_opus_error_means_no_brief_and_no_haiku_stand_in(ctx, monkeypatch):
    bad = opus(status=529)
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: bad)
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    brain.hold(ctx, _qrow(ctx, call_id), spawn=sync)
    b = ctx.db.one("SELECT * FROM voice_brain_briefs WHERE call_id=?", (call_id,))
    assert b["state"] == "failed" and "529" in b["why"] and not b["brief"]
    assert brain.hold(ctx, _qrow(ctx, call_id)) is False
    assert [x["model"] for x in bad.client.bodies] == ["claude-opus-5-5"]       # one try, Opus only


def test_no_contact_name_number_or_email_ever_reaches_opus(ctx, monkeypatch):
    llm = opus([BRIEF_JSON, COACH_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch, who="Jane Example (office manager)"))
    brain.hold(ctx, _qrow(ctx, call_id), spawn=sync)
    tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
          {"who": "them", "text": "Jane Example speaking. Ring me on 07700 900123 or jane.example@oakblock.co.uk."},
          {"who": "ai", "text": "Thanks. Who looks after your contractors?"},
          {"who": "them", "text": "That's me, Jane. Speak to Example in accounts too."}]
    ctx.db.execute("UPDATE voice_calls SET transcript=?, state='done', outcome='talked' WHERE id=?",
                   (json.dumps(tr), call_id))
    assert brain.coach_after(ctx, call_id, llm=llm)["state"] == "ok"
    sent = json.dumps(llm.client.bodies)
    assert len(llm.client.bodies) == 2
    for bit in ("Jane", "jane", "Example", "07700", "900123", "oakblock", "555 000"):
        assert bit not in sent, bit
    assert "Oak Block Management Ltd" in sent and "office manager" not in sent  # the firm yes; 'who' never at all


# ---------------------------------------------------------------- switches, cap
def test_switch_robot_means_robot_calls_and_rays_test_phone_never_a_firm(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", TEST_PHONE)
    llm = opus([BRIEF_JSON, BRIEF_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    firm = _queued(ctx, _row(ctx))
    brain.ensure(ctx.db)
    assert brain.hold(ctx, _qrow(ctx, firm), spawn=sync) is False
    assert ctx.db.scalar("SELECT COUNT(*) FROM voice_brain_briefs") == 0 and not llm.client.bodies
    _answered(ctx, firm)
    s = CallSession(ctx, firm)
    assert brain.block(s) == "" and brain.call_ended(s, spawn=lambda fn: pytest.fail("coached a firm")) is False
    ray = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    assert brain.hold(ctx, _qrow(ctx, ray), spawn=sync) is True
    _cfg(monkeypatch, prep=False, coach=False)                                 # off: nothing, even for Ray
    ray2 = _queued(ctx, ctx.db.scalar("SELECT consent_id FROM voice_calls WHERE id=?", (ray,)))
    assert brain.hold(ctx, _qrow(ctx, ray2), spawn=sync) is False


def test_switch_true_covers_every_call(ctx, monkeypatch):
    _cfg(monkeypatch, prep=True)
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: opus([BRIEF_JSON]))
    firm = _queued(ctx, _row(ctx))
    assert brain.hold(ctx, _qrow(ctx, firm), spawn=sync) is True


def test_the_days_cap_skips_silently(ctx, monkeypatch):
    llm = opus([BRIEF_JSON, COACH_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('opus_brain', 1, 999.99, 'x')")
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    assert brain.hold(ctx, _qrow(ctx, call_id), spawn=sync) is False            # no hold, no Opus
    assert ctx.db.scalar("SELECT state FROM voice_brain_briefs WHERE call_id=?", (call_id,)) == "skipped"
    ctx.db.execute("UPDATE voice_calls SET transcript=?, state='done' WHERE id=?",
                   (json.dumps([{"who": "ai", "text": "Hi"}, {"who": "them", "text": "Hello"}]), call_id))
    assert brain.coach_after(ctx, call_id, llm=llm)["state"] == "skipped"
    assert not llm.client.bodies and brain.spent_today(ctx) == pytest.approx(999.99)


# ---------------------------------------------------------------- COACH: review stored, notes carried
def _talked(ctx, monkeypatch, n=1):
    ids = []
    cid = _test_phone_row(ctx, monkeypatch)
    for _ in range(n):
        call_id = _queued(ctx, cid)
        tr = [{"who": "ai", "text": "Hi, it's Sarah from ConstFix, have you got two minutes?"},
              {"who": "them", "text": "Go on then."},
              {"who": "ai", "text": "You can email us at sales@constfix.co.uk."},
              {"who": "them", "text": "Why should I email you?"},
              {"who": "ai", "text": "You can email us at sales@constfix.co.uk."}]
        ctx.db.execute("UPDATE voice_calls SET transcript=?, state='done', outcome='talked', metrics=? WHERE id=?",
                       (json.dumps(tr), json.dumps({"turns": 2, "answer_ms_median": 1900}), call_id))
        ids.append(call_id)
    return ids


def test_coach_review_is_filtered_stored_and_carried_by_the_next_calls_prompt(ctx, monkeypatch):
    llm = opus([COACH_JSON])
    (done,) = _talked(ctx, monkeypatch)
    out = brain.coach_after(ctx, done, llm=llm)
    assert out["state"] == "ok" and out["dropped"] == 2
    assert out["carry"] == ["When they ask why they should email, give the reason first, then ask once."]
    assert out["lessons"][0]["lane"] == "objections" and out["lessons"][0]["turns"] == [5, 6]
    body = llm.client.bodies[0]
    assert body["output_config"] == {"effort": "medium"} and body["max_tokens"] >= 3000
    assert "T5 Sarah: You can email us at [email]." in body["messages"][0]["content"]   # the repeat, turn-numbered
    assert brain.coach_after(ctx, done, llm=llm)["state"] == "done before"     # one review a call
    nxt = _queued(ctx, ctx.db.scalar("SELECT consent_id FROM voice_calls WHERE id=?", (done,)))
    _answered(ctx, nxt)
    system = CallSession(ctx, nxt)._system()
    assert "- When they ask why they should email, give the reason first, then ask once." in system
    assert "Ray" not in system.split("Prepared before this call")[1] and "robot" not in system.split(
        "Prepared before this call")[1]


def test_carry_notes_newest_first_deduped_capped_and_expire(ctx, monkeypatch):
    brain.ensure(ctx.db)
    notes = [f"Answer their question first, then make one ask, call {w}." for w in
             ("one", "two", "three", "four", "five", "six", "seven")]
    for i, n in enumerate(notes):
        ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES "
                       "('live', ?, 'ok', ?, datetime('now', ?))",
                       (i + 1, json.dumps({"carry": [n, "Never re-ask a check they already answered."]}),
                        f"-{7 - i} minutes"))
    ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES ('live', 99, 'ok', ?, "
                   "datetime('now', '-25 hours'))", (json.dumps({"carry": ["Keep each turn under twenty words."]}),))
    ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES ('live', 98, 'ok', ?, "
                   "datetime('now'))", (json.dumps({"carry": ["Say Ray will ring them later."]}),))   # old filter
    got = brain.carry_notes(ctx, {**brain.DEFAULTS, "carry_notes": 5})
    assert len(got) == 2                                    # the seven near-identical notes are one note
    assert got[0].endswith("call seven.") and "Never re-ask a check they already answered." in got
    assert "Keep each turn under twenty words." not in got and not any("Ray" in g for g in got)


def test_session_end_starts_the_coach_in_the_background_for_rays_test_phone(ctx, monkeypatch):
    llm = opus([COACH_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    started = []
    monkeypatch.setattr(brain, "_spawn", lambda fn, name: started.append(name))
    call_id = _queued(ctx, _test_phone_row(ctx, monkeypatch))
    _answered(ctx, call_id)
    s = CallSession(ctx, call_id, llm=lambda *a: iter(["Lovely."]))
    s.opening()
    s.hear("Go on then.")
    s.hung_up()                                                                 # -> _end -> brain.call_ended
    assert started == ["brain-coach"] and not llm.client.bodies                 # nothing ran on the call's thread


# ---------------------------------------------------------------- robot calls: hold, bind, A/B
def _robot_row(rdb, rid_parity=0):
    rows = []
    while True:
        rid = rdb.insert("INSERT INTO voice_robot_calls(day, persona, mode, tts, state, token, created_at) VALUES "
                         "(date('now'), 'hello_first', 'local', 'piper', 'queued', ?, datetime('now'))",
                         (f"{loopback.TOKEN_PREFIX}{time.time_ns()}",))
        rows.append(rid)
        if rid % 2 == rid_parity:
            return rdb.one("SELECT * FROM voice_robot_calls WHERE id=?", (rid,))


def test_robot_calls_get_the_brief_on_even_ids_and_none_on_odd_ids(ctx, monkeypatch):
    llm = opus([BRIEF_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    rdb = loopback.robot_db(ctx)
    on, off = _robot_row(rdb, 0), _robot_row(rdb, 1)
    assert brain.hold_robot(ctx, rdb, on, spawn=sync) is True
    assert brain.hold_robot(ctx, rdb, off, spawn=sync) is False                 # the control arm: no Opus, no hold
    assert len(llm.client.bodies) == 1 and "Oakfield Block Management" in json.dumps(llm.client.bodies[0])
    assert brain.hold_robot(ctx, rdb, on) is False                              # ready: dial
    rctx = loopback.robot_ctx(ctx, rdb)
    sessions = {}
    for row in (on, off):
        cid = rdb.insert("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, line, test, "
                         "state, imported_at) VALUES (?,?,?,?,?,?,?,?,datetime('now'))",
                         (f"robot-loopback-{row['id']}", "Oakfield Block Management", "Block management",
                          "property manager", "robot", "robot", 1, "ok"))
        sarah = rdb.insert("INSERT INTO voice_calls(consent_id, token, transport, provider_ref, test, state, "
                           "started_at) VALUES (?,?,?,?,?,?,datetime('now'))",
                           (cid, row["token"], "sip", "robot", 1, "in_call"))
        brain.bind_robot(ctx, row, sarah)
        sessions[row["id"]] = CallSession(rctx, sarah)
    assert "About this firm:" in sessions[on["id"]]._system()
    assert brain.HEAD not in sessions[off["id"]]._system()
    assert ctx.db.scalar("SELECT COUNT(*) FROM voice_brain_briefs WHERE src='robot' AND call_id IS NOT NULL") == 2
    assert rdb.one("SELECT name FROM sqlite_master WHERE name='voice_brain_briefs'") is None   # main database only


def test_robot_dial_round_waits_for_the_brief_without_dialling(ctx, monkeypatch):
    from tests.test_loopback import ENV, FakeVoice
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    jobs = []
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: opus([BRIEF_JSON]))
    monkeypatch.setattr(brain, "_spawn", lambda fn, name: jobs.append(fn))
    monkeypatch.setattr(brain, "cfg", lambda ctx: {**brain.DEFAULTS, "ab": False})
    calls.ensure(ctx.db)                                                        # no live call on the line
    ids, why = loopback.queue(ctx, ["hello_first"], "local", n=1)
    assert ids and why is None
    placed = []

    def fake_originate(row, token, env=None):
        placed.append(token)
        return "chan-1"
    assert loopback.dial_round(ctx, originate_fn=fake_originate, voice_fn=lambda n: FakeVoice()) == 0
    assert placed == [] and len(jobs) == 1                                      # Opus writing: not dialled yet
    jobs.pop()()                                                                # the brief is written
    assert loopback.dial_round(ctx, originate_fn=fake_originate, voice_fn=lambda n: FakeVoice()) == 1
    rdb = loopback.robot_db(ctx)
    sarah = rdb.scalar("SELECT sarah_call_id FROM voice_robot_calls WHERE id=?", (ids[0],))
    assert ctx.db.scalar("SELECT call_id FROM voice_brain_briefs WHERE robot_row=?", (ids[0],)) == sarah


# ---------------------------------------------------------------- the report + the diag allowlist
def test_report_counts_briefs_notes_cost_and_the_ab(ctx, monkeypatch):
    llm = opus([BRIEF_JSON, COACH_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    (done,) = _talked(ctx, monkeypatch)
    nxt = _queued(ctx, ctx.db.scalar("SELECT consent_id FROM voice_calls WHERE id=?", (done,)))
    brain.hold(ctx, _qrow(ctx, nxt), spawn=sync)
    _answered(ctx, nxt)
    CallSession(ctx, nxt)._system()
    brain.coach_after(ctx, done, llm=llm)
    rep = brain.report(ctx)
    assert rep["briefs"]["ready"] == 1 and rep["briefs"]["ready_before_answer"] == 1.0
    assert rep["coach"]["reviews"] == 1 and rep["coach"]["carry_live"]
    assert rep["usd_per_call"] and rep["per_day"][0]["requests"] == 2
    text = brain.report_text(rep)
    assert "ready before answer 1.0" in text and "[objections]" in text
    for bit in ("Jane", "Example", "+995"):
        assert bit not in text


def test_diag_allows_the_brain_report_and_nothing_else():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "updater"))
    import core
    assert core.parse_request("leadbot voice.brain --report --since-id 400\n")[0].args == \
        ["voice.brain", "--report", "--since-id", "400"]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot voice.brain --report --run\n")


def test_the_ab_control_arm_stops_with_the_brain_arm_at_the_cap(ctx, monkeypatch):
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: opus([BRIEF_JSON]))
    rdb = loopback.robot_db(ctx)
    off = _robot_row(rdb, 1)
    assert brain.hold_robot(ctx, rdb, off, spawn=sync) is False
    assert ctx.db.scalar("SELECT state FROM voice_brain_briefs WHERE robot_row=?", (off["id"],)) == "control"
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES ('opus_brain', 1, 999.99, 'x')")
    off2, on = _robot_row(rdb, 1), _robot_row(rdb, 0)
    assert brain.hold_robot(ctx, rdb, off2, spawn=sync) is False and brain.hold_robot(ctx, rdb, on, spawn=sync) is False
    assert [r["state"] for r in ctx.db.all("SELECT state FROM voice_brain_briefs WHERE robot_row IN (?, ?) ORDER BY "
                                           "robot_row", (min(off2["id"], on["id"]), max(off2["id"], on["id"])))] \
        == ["skipped", "skipped"]


def test_the_same_firm_again_reuses_its_brief_at_once_and_spends_nothing(ctx, monkeypatch):
    llm = opus([BRIEF_JSON, BRIEF_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    cid = _test_phone_row(ctx, monkeypatch)
    first, second = _queued(ctx, cid), _queued(ctx, cid)
    assert brain.hold(ctx, _qrow(ctx, first), spawn=sync) is True
    assert brain.hold(ctx, _qrow(ctx, second), spawn=lambda fn: pytest.fail("asked Opus again")) is False   # no hold
    a, b = (ctx.db.one("SELECT * FROM voice_brain_briefs WHERE call_id=?", (x,)) for x in (first, second))
    assert b["state"] == "ready" and b["brief"] == a["brief"] and b["why"] == f"reused #{a['id']}" and b["usd"] == 0
    assert len(llm.client.bodies) == 1
    _answered(ctx, second)
    assert b["brief"] in CallSession(ctx, second)._system()
    _cfg(monkeypatch, brief_reuse_h=0)                                         # off: Opus every time
    third = _queued(ctx, cid)
    assert brain.hold(ctx, _qrow(ctx, third), spawn=sync) is True and len(llm.client.bodies) == 2


def test_the_coach_sees_the_brief_used_and_says_whether_she_followed_it(ctx, monkeypatch):
    llm = opus([BRIEF_JSON, json.dumps({**json.loads(COACH_JSON), "brief": "followed"})])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    (done,) = _talked(ctx, monkeypatch)
    ctx.db.execute("UPDATE voice_calls SET state='dialing' WHERE id=?", (done,))
    brain.hold(ctx, _qrow(ctx, done), spawn=sync)
    _answered(ctx, done)
    CallSession(ctx, done)._system()                                            # the brief is used on the call
    ctx.db.execute("UPDATE voice_calls SET state='done' WHERE id=?", (done,))
    assert brain.coach_after(ctx, done, llm=llm)["brief"] == "followed"
    assert "before-and-after photos" in llm.client.bodies[1]["messages"][0]["content"]
    assert brain.report(ctx)["coach"]["brief_use"] == {"followed": 1}


def test_carry_notes_seen_on_several_calls_beat_a_one_off(ctx):
    brain.ensure(ctx.db)
    common, odd = "Answer what they asked before any pitch.", "Keep the first turn under twelve words."
    for i in range(3):                                                          # older, raised by 3 reviews
        ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES "
                       "('robot', ?, 'ok', ?, datetime('now', '-2 hours'))", (i + 1, json.dumps({"carry": [common]})))
    ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES ('robot', 9, 'ok', ?, "
                   "datetime('now'))", (json.dumps({"carry": [odd]}),))       # newest, one odd call
    assert brain.carry_notes(ctx, {**brain.DEFAULTS, "carry_notes": 1}) == [common]
    assert brain.carry_notes(ctx, {**brain.DEFAULTS, "carry_notes": 2}) == [common, odd]


def test_briefs_learn_from_the_coach_per_firm_type(ctx, monkeypatch):
    llm = opus([json.dumps({**json.loads(BRIEF_JSON), "watch_for": "Answer their question before any pitch."}),
                BRIEF_JSON])
    monkeypatch.setattr(brain, "model", lambda ctx, c, timeout_s=60.0: llm)
    brain.ensure(ctx.db)
    cid = _test_phone_row(ctx, monkeypatch)
    for i, kind in enumerate(("pitched before answering", "pitched before answering", "repeated a line",
                              "monologue or list")):                      # earlier reviewed calls to block managers
        ctx.db.execute("INSERT INTO voice_brain_briefs(src, call_id, firm_type, state, requested_at) VALUES "
                       "('robot', ?, 'block_manager', 'control', datetime('now'))", (900 + i,))
        ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES "
                       "('robot', ?, 'ok', ?, datetime('now'))",
                       (900 + i, json.dumps({"faults": [{"turn": 3, "kind": kind, "what": "pitched first"}]})))
    assert brain.type_faults(ctx.db, "block_manager") == [("pitched before answering", 2, "pitched first")]
    call_id = _queued(ctx, cid)
    brain.hold(ctx, _qrow(ctx, call_id), spawn=sync)
    sent = llm.client.bodies[0]["messages"][0]["content"]
    assert "What went wrong on her recent calls to this kind of firm" in sent
    assert "pitched before answering (x2)" in sent
    b = ctx.db.one("SELECT * FROM voice_brain_briefs WHERE call_id=?", (call_id,))
    assert "- Watch for: Answer their question before any pitch." in b["brief"]
    ctx.db.execute("INSERT INTO voice_brain_briefs(src, call_id, firm_type, state, requested_at) VALUES "
                   "('robot', 950, 'block_manager', 'control', datetime('now'))")
    ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES "
                   "('robot', 950, 'ok', ?, datetime('now'))",
                   (json.dumps({"faults": [{"turn": 2, "kind": "repeated a line", "what": "x"}]}),))
    again = _queued(ctx, cid)                                                   # a new pattern: a new brief, not reuse
    assert brain.hold(ctx, _qrow(ctx, again), spawn=sync) is True and len(llm.client.bodies) == 2


def test_rays_test_call_review_gets_its_naturalness_score_and_waits_for_it(ctx, monkeypatch):
    from leadbot.voice import robot_natural as rn
    llm = opus([COACH_JSON])
    (done,) = _talked(ctx, monkeypatch)
    ctx.db.execute("UPDATE voice_calls SET metrics=? WHERE id=?", (json.dumps({"turn_detector": "smart"}), done))
    rdb = loopback.robot_db(ctx)
    naps = []

    def nap(s):                                     # the judge's score lands while the coach waits
        naps.append(s)
        rdb.kv_set(rn.TEST_KEY, json.dumps({rn.JUDGE_VERSION: {str(done): {
            "natural": 12, "weakest": "repetition", "fix": "Answer 'why email you?' instead of repeating the line"}}}))
    brain._ready_wait(ctx, done, robot=False, sleep=nap)
    assert len(naps) == 1                                                       # waited once, then the score was there
    out = brain.coach_after(ctx, done, llm=llm)
    assert out["natural"] == 12
    sent = llm.client.bodies[0]["messages"][0]["content"]
    assert '"naturalness_judge": {"natural": 12, "weakest": "repetition"' in sent


def test_robot_calls_are_paced_over_the_uk_day_but_rays_test_calls_never_are(ctx, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(ctx, "now", lambda: datetime(2026, 12, 18, 5, 30, tzinfo=ZoneInfo("Europe/London")))
    ctx.db.execute("INSERT INTO spend(provider, units, cost_usd, note, ts) VALUES ('opus_brain', 1, 3.0, 'x', "
                   "'2026-12-18 03:00:00')")                                   # $3 of $10 by 05:30 (allowed 6/24)
    c = {**brain.DEFAULTS}
    assert brain._reserve(ctx, c, "coach", paced=True) is False                 # robots wait for the day to catch up
    assert brain._reserve(ctx, c, "coach", paced=False) is True                 # Ray's test call: the full cap
    brain._release(ctx, "coach")
    assert brain._reserve(ctx, {**c, "pace": False}, "coach", paced=True) is True
    brain._release(ctx, "coach")


def test_lead_garbled_notes_never_reach_her_prompt(ctx):
    brain.ensure(ctx.db)
    brain._NOTES.clear()
    for n, note in enumerate(["When a line is garbled, ask <app-password?> instead of guessing.",
                              "End each answer with one short question."]):
        ctx.db.execute("INSERT INTO voice_brain_coach(src, call_id, state, notes, created) VALUES "
                       "('robot', ?, 'ok', ?, datetime('now'))", (900 + n, json.dumps({"carry": [note]})))
    notes = brain.carry_notes(ctx, {"carry_notes": 5})
    assert notes == ["End each answer with one short question."]
