"""TESTPHONE 17 Dec: test call #16 (17:32 UK) ended 'opted_out' - Ray read Sarah's own line back to her ('It said you
can email us at sales@... And then it said, "If you'd rather we didn't call again ..."'). The do-not-call went on his
test phone's number AND the name 'Ray (test phone)', so 'Call my test number' answered 'nobody to call now' - also for
a new Settings number (same name). Ray's own Settings phone is not a firm: an opt-out heard on it plays the ending but
blocks nothing, and an old block on it is lifted (marked cleared, never deleted). Firms' opt-outs are unchanged.
Fake numbers only (Ofcom drama range / made-up +995)."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from leadbot.finder.store import Store
from leadbot.limits import thaw
from leadbot.voice import calls, consent, script
from leadbot.voice.session import CallSession

UK = ZoneInfo("Europe/London")
OLD = "+995555123456"
NEW = "+995555654321"
QUOTED = ("Yeah. It said you can email us at sales@constfix.co.uk. And then it said, \"If you'd rather we didn't "
          "call again, just say and we'll take you off our list.\"")


class FakeLine:
    name = "sip"

    def __init__(self):
        self.calls = []

    def ready(self):
        return None

    def place(self, number, token):
        self.calls.append(number)
        return "queued"


class _Lim:
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if keys and keys[0] == "voice":
            v = {**(thaw(self.base.get("voice", default={})) or {}), **self.voice}
            for k in keys[1:]:
                if not isinstance(v, dict) or k not in v:
                    return default
                v = v[k]
            return v
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


@pytest.fixture
def live(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", OLD)
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=5)
    ctx.now = lambda: datetime(2027, 1, 9, 21, 0, tzinfo=UK)
    return ctx


def _call_on(ctx, rid):
    calls.ensure(ctx.db)
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, test, state, started_at) VALUES "
                         "(?, ?, 'sip', 1, 'dialing', datetime('now'))", (rid, f"tok{rid}x"))


def _blocks(ctx):
    return ctx.db.all("SELECT kind, value, cleared FROM suppression WHERE source='voice' ORDER BY id")


# ---------------------------------------------------------------- 1. what happened on call #16 can't happen again
def test_reading_her_opt_out_line_back_on_his_own_phone_blocks_nothing(live):
    rid = calls.sync_test_phone(live)
    s = CallSession(live, _call_on(live, rid), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s.opening()
    reply, end = s.hear(QUOTED)
    assert end and reply == script.opt_out_close(live.limits)          # the ending still plays: he can test it
    assert live.db.one("SELECT outcome FROM voice_calls WHERE consent_id=?", (rid,))["outcome"] == "opted_out"
    assert live.db.one("SELECT state FROM call_consent WHERE id=?", (rid,))["state"] == "ok"
    assert _blocks(live) == []                                           # no number, no name blocked
    assert live.db.one("SELECT 1 FROM events WHERE type='voice_test_optout_kept'")
    live.db.execute("UPDATE voice_calls SET state='done'")
    line = FakeLine()
    assert calls.test_call_now(live, transport=line)["placed"] == 1 and line.calls == [OLD]


def test_a_firms_opt_out_still_blocks_number_and_name(live):
    consent.import_rows(live, consent.rows_from_upload(
        "l.csv", b"Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Office,yes\n"))
    oak = live.db.one("SELECT * FROM call_consent WHERE company='Oak Ltd'")
    s = CallSession(live, _call_on(live, oak["id"]), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s.opening()
    _, end = s.hear("Please take us off your list, don't call again.")
    assert end and live.db.one("SELECT state FROM call_consent WHERE id=?", (oak["id"],))["state"] == "withdrawn"
    assert {(b["kind"], b["cleared"]) for b in _blocks(live)} == {("phone", None), ("name", None)}
    calls.sync_test_phone(live)                                          # Ray's phone lifts only its own blocks
    assert {(b["kind"], b["cleared"]) for b in _blocks(live)} == {("phone", None), ("name", None)}


# ---------------------------------------------------------------- 2. the live state now: lifted, and a new number works
def _as_on_17_dec(ctx):
    """The live database after call #16: his row withdrawn, his number and 'Ray (test phone)' on the list."""
    rid = calls.sync_test_phone(ctx)
    consent.withdraw(ctx, rid, f"said on the call: {QUOTED[:80]}")
    return rid


def test_the_old_block_is_lifted_marked_never_deleted(live):
    rid = _as_on_17_dec(live)
    assert calls.why_not(live, live.db.one("SELECT * FROM call_consent WHERE id=?", (rid,)), True,
                         live.now().date()) == "consent withdrawn"     # what Ray saw: 'nobody to call now'
    line = FakeLine()
    assert calls.test_call_now(live, transport=line)["placed"] == 1 and line.calls == [OLD]
    rows = _blocks(live)
    assert len(rows) == 2 and all(b["cleared"] == consent.TEST_LIFT_MARK for b in rows)   # kept, marked lifted
    r = live.db.one("SELECT * FROM call_consent WHERE id=?", (rid,))
    assert r["state"] == "ok" and r["withdrawn_at"] is None and r["withdrawn_why"].startswith("said on the call")
    ev = live.db.one("SELECT data FROM events WHERE type='voice_test_phone_unblocked'")
    assert ev and OLD.lstrip("+") not in ev["data"] and OLD not in ev["data"]          # never the number


def test_a_new_settings_number_works_although_the_name_was_blocked(live, monkeypatch):
    _as_on_17_dec(live)
    monkeypatch.setenv("VOICE_TEST_NUMBER", NEW)                        # Ray's other phone, saved in Settings
    line = FakeLine()
    assert calls.test_call_now(live, transport=line)["placed"] == 1 and line.calls == [NEW]
    old = live.db.one("SELECT state FROM call_consent WHERE number=?", (OLD,))
    assert old["state"] == "withdrawn"                                  # the number no longer in Settings: untouched
    assert live.db.one("SELECT cleared FROM suppression WHERE kind='phone'")["cleared"] is None


def test_the_name_block_had_blocked_firms_with_ray_in_their_name_too(live):
    _as_on_17_dec(live)
    assert Store(live).name_blocked("Ray Property Management Ltd")      # the side effect of the name block
    calls.sync_test_phone(live)
    assert not Store(live).name_blocked("Ray Property Management Ltd")


def test_a_firm_row_is_never_his_test_phone(live, monkeypatch):
    consent.import_rows(live, consent.rows_from_upload(
        "l.csv", b"Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Office,yes\n"))
    oak = live.db.one("SELECT * FROM call_consent WHERE company='Oak Ltd'")
    monkeypatch.setenv("VOICE_TEST_NUMBER", "")
    assert not consent.own_test_phone(oak)
    assert consent.lift_test_phone_blocks(live, oak) == []
