"""B4 16 Dec: AI phone calls to firms that agreed to hear from ConstFix (Ray 16 Dec 20:46 Tbilisi) - BUILT OFF.
Consent list upload (numbers only in the live database, mobiles held), every gate (switch, wording approval, line,
budget, window, attempts, do-not-contact), the conversation rules (opt-out first -> do-not-call at once; the script
filter on every reply), the SIP (Asterisk) and Twilio transports, the Twilio relay's WebSocket, the hand-off to sales@
and Telegram, test mode. Fake Twilio / Asterisk / Claude clients only: nothing leaves the machine."""
import base64
import importlib.util
import json
import socket
import sys
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import yaml

from leadbot import app_api
from leadbot.finder.store import Store
from leadbot.voice import agent, calls, consent, handoff, relay, script, transports
from leadbot.voice.session import CallSession

ROOT = Path(__file__).resolve().parents[1]
UK = ZoneInfo("Europe/London")
WED = datetime(2027, 1, 6, 10, 0, tzinfo=UK)              # a Wednesday inside the call window

LIST = ("Number,What they do,Company,Who to call,consent\n"
        "020 7946 0000,Block management,Oak Block Management Ltd,Jane,yes\n"
        "07700 900123,Lettings,Birch Lettings Ltd,Tom,Yes\n"
        "020 7946 0001,Lettings,Cedar Homes Ltd,Sam,no\n"
        "12345,Lettings,Junk Ltd,Kim,yes\n"
        "+44 (0)20 7946 0002,Block management,Elm Estates Ltd,Ann,y\n")


class _Lim:
    def __init__(self, base, **voice):
        self.base, self.voice = base, voice

    def get(self, *keys, default=None):
        if keys and keys[0] == "voice":
            v = {**(self.base.get("voice", default={}) or {}), **self.voice}
            for k in keys[1:]:
                if not isinstance(v, dict) or k not in v:
                    return default
                v = v[k]
            return v
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


class FakeLine:
    name = "sip"

    def __init__(self, ready=None, fail=None):
        self.calls, self._ready, self.fail = [], ready, fail

    def ready(self):
        return self._ready

    def place(self, number, token):
        if self.fail:
            raise transports.TransportError(self.fail)
        self.calls.append((number, token))
        return "chan-1"


def load_list(ctx, text=LIST):
    return consent.import_rows(ctx, consent.rows_from_upload("list.csv", text.encode()))


def switch_on(ctx, monkeypatch, **more):
    more.setdefault("test_only", False)                                   # firms allowed (the lead's later switch)
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=20, **more)
    monkeypatch.setattr(script, "WORDING_APPROVED", True)
    ctx.now = lambda: WED


# ---------------------------------------------------------------- the consent list
def test_upload_keeps_consented_rows_mobiles_held_numbers_never_logged(ctx, caplog):
    out = load_list(ctx)
    assert out == {"rows": 5, "imported": 3, "updated": 0, "held_mobiles": 1, "no_consent": 1, "bad_number": 1,
                   "withdrawn_kept": 0, "team_briefed": 0}
    rows = {r["company"]: r for r in ctx.db.all("SELECT * FROM call_consent")}
    assert set(rows) == {"Oak Block Management Ltd", "Birch Lettings Ltd", "Elm Estates Ltd"}
    assert rows["Oak Block Management Ltd"]["number"] == "+442079460000" and rows["Oak Block Management Ltd"]["state"] \
        == "ok"
    assert rows["Birch Lettings Ltd"]["state"] == "held" and rows["Birch Lettings Ltd"]["line"] == "mobile"
    assert rows["Elm Estates Ltd"]["number"] == "+442079460002"
    assert {r["consent_source"] for r in rows.values()} == {"Ray confirmed 16 Dec 2026 (partner list)"}
    dump = " ".join(r["data"] or "" for r in ctx.db.all("SELECT data FROM events")) + caplog.text
    assert "7946" not in dump and "900123" not in dump                   # never a number in events or logs
    assert load_list(ctx)["updated"] == 3                                 # the same list again: updates, no copies


def test_app_upload_shows_masked_numbers_and_ray_marks_rows(ctx):
    code, res = app_api.post(ctx, "voice/upload", {"name": "list.csv", "data": base64.b64encode(LIST.encode())
                                                   .decode()}, {"id": 1, "first_name": "Ray"})
    assert code == 200 and res["imported"] == 3 and "1 mobiles held" in res["text"]
    code, view = app_api.get(ctx, "voice", "")
    text = json.dumps(view, ensure_ascii=False)
    assert code == 200 and "7946" not in text and "900123" not in text and "•123" in text
    assert "voice calls are OFF" in view["why_off"]
    mob = next(r for r in view["rows"] if r["line"] == "mobile")
    code, out = app_api.post(ctx, "voice/mark", {"id": mob["id"], "what": "company_line", "value": True}, None)
    assert code == 200 and out["row"]["state"] == "ok"
    code, out = app_api.post(ctx, "voice/mark", {"id": mob["id"], "what": "test", "value": True}, None)
    assert out["row"]["test"] is True
    assert app_api.post(ctx, "voice/upload", {"name": "x.csv", "data": base64.b64encode(b"a,b\n1,2\n").decode()},
                        None)[0] == 400


# ---------------------------------------------------------------- the gates
def test_off_in_git_and_every_gate(ctx, monkeypatch):
    load_list(ctx)
    line = FakeLine()
    assert calls.run(ctx, transport=line) == {"placed": 0, "why": "voice calls are OFF (limits voice.enabled)"}
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=20)
    ctx.now = lambda: WED
    assert "test-only mode" in calls.gate(ctx, transport=line)              # lead 16 Dec: test numbers only first
    ctx.limits = _Lim(ctx.limits.base, enabled=True, monthly_cap_gbp=20, test_only=False)
    monkeypatch.setattr(script, "WORDING_APPROVED", False)
    assert "wording is not approved" in calls.gate(ctx, transport=line)
    monkeypatch.setattr(script, "WORDING_APPROVED", True)
    monkeypatch.setattr(script, "OPENING_BODY", script.OPENING_BODY + " Lovely.")       # a changed text: not approved
    monkeypatch.setattr(script, "APPROVED_TEXTS", (script.OPENING_BODY,) + script.APPROVED_TEXTS[3:])
    assert "wording is not approved" in calls.gate(ctx, transport=line, now=WED)
    monkeypatch.undo()
    ctx.limits = _Lim(ctx.limits.base if isinstance(ctx.limits, _Lim) else ctx.limits, enabled=True,
                      monthly_cap_gbp=20, test_only=False)
    ctx.now = lambda: WED
    for when, why in ((datetime(2027, 1, 9, 10, 0, tzinfo=UK), "not a call day"),
                      (datetime(2027, 1, 6, 17, 5, tzinfo=UK), "outside 09:30-17:00"),
                      (datetime(2027, 1, 6, 9, 0, tzinfo=UK), "outside 09:30-17:00"),
                      (datetime(2027, 12, 24, 11, 0, tzinfo=UK), "closed 24 Dec - 1 Jan"),
                      (datetime(2027, 5, 31, 11, 0, tzinfo=UK), "bank holiday")):
        assert why in calls.gate(ctx, transport=line, now=when), when
    assert calls.gate(ctx, transport=FakeLine(ready="SIP line not set up"), now=WED) == "SIP line not set up"
    ctx.limits = _Lim(ctx.limits.base, enabled=True, monthly_cap_gbp=0, test_only=False)
    assert "£0" in calls.gate(ctx, transport=line, now=WED)
    assert line.calls == []


def test_dialer_one_call_at_a_time_two_attempts_and_never_the_held_or_suppressed(ctx, monkeypatch):
    load_list(ctx)
    switch_on(ctx, monkeypatch)
    line = FakeLine()
    ctx.db.suppress("phone", "442079460002", "said no before", "test")               # Elm: on our list
    res = calls.run(ctx, transport=line, now=WED)
    assert res["placed"] == 1 and [n for n, _ in line.calls] == ["+442079460000"]    # Oak (Birch held, Elm DNC)
    call = ctx.db.one("SELECT * FROM voice_calls")
    assert call["state"] == "dialing" and call["token"] == line.calls[0][1] and call["transport"] == "sip"
    assert calls.run(ctx, transport=line, now=WED)["why"] == "another call is in progress"
    ctx.db.execute("UPDATE voice_calls SET state='done', outcome='no_answer'")
    assert calls.run(ctx, transport=line, now=WED)["why"].startswith("nobody to call")   # Oak: already tried today
    tomorrow = datetime(2027, 1, 7, 10, 0, tzinfo=UK)
    ctx.now = lambda: tomorrow
    assert calls.run(ctx, transport=line, now=tomorrow)["placed"] == 1
    ctx.db.execute("UPDATE voice_calls SET state='done', outcome='no_answer'")
    later = datetime(2027, 1, 8, 10, 0, tzinfo=UK)
    ctx.now = lambda: later
    assert calls.run(ctx, transport=line, now=later)["why"].startswith("nobody to call")  # tried twice: never again
    assert all(n == "+442079460000" for n, _ in line.calls)
    dump = " ".join(r["data"] or "" for r in ctx.db.all("SELECT data FROM events"))
    assert "7946" not in dump


def test_a_failed_line_is_not_an_attempt(ctx, monkeypatch):
    load_list(ctx)
    switch_on(ctx, monkeypatch)
    res = calls.run(ctx, transport=FakeLine(fail="Asterisk refused the call (HTTP 503)"), now=WED)
    assert res["placed"] == 0 and "refused" in res["why"]
    assert ctx.db.scalar("SELECT attempts FROM call_consent WHERE company='Oak Block Management Ltd'") == 0


def test_test_mode_calls_only_the_rows_ray_marked(ctx):
    load_list(ctx)
    ctx.limits = _Lim(ctx.limits, monthly_cap_gbp=5)                    # OFF: even a test call needs the switch
    line = FakeLine()
    assert calls.test_calls(ctx, 1, transport=line, wait_s=0) == [
        {"placed": 0, "why": "voice calls are OFF (limits voice.enabled)"}]       # lead 16 Dec 23:31
    ctx.limits = _Lim(ctx.limits.base, monthly_cap_gbp=5, enabled=True, per_day=0,     # per_day 0: tests still go
                      test_only=False)                                    # (test_only: only the Settings phone)
    ctx.now = lambda: datetime(2027, 1, 9, 21, 0, tzinfo=UK)            # Saturday night: tests may still run
    assert calls.test_calls(ctx, 10, transport=line, wait_s=0) == [
        {"placed": 0, "why": "nobody to call now (no row marked 'test')"}]
    mob = ctx.db.one("SELECT id FROM call_consent WHERE line='mobile'")["id"]
    consent.mark(ctx, mob, "test", True)                                  # Ray's own phone (held mobile is fine)
    out = calls.test_calls(ctx, 10, transport=line, wait_s=0)
    assert out[0]["placed"] == 1 and [n for n, _ in line.calls] == ["+447700900123"]
    assert ctx.db.scalar("SELECT test FROM voice_calls") == 1
    assert calls.run(ctx, transport=line)["placed"] == 0                  # outside the window: the real dialer waits


# ---------------------------------------------------------------- the conversation
def _call(ctx, company="Oak Block Management Ltd"):
    cid = ctx.db.scalar("SELECT id FROM call_consent WHERE company=?", (company,))
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, f"tok{cid}", "twilio", "dialing"))


def test_script_filter_and_opt_out(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    asked = []
    replies = iter(["We can be there within 2 hours.", "That would be £90 for the visit.",
                    "I'll book you in for Tuesday morning.", "Our gas engineers can look at the boiler.",
                    "All our fire doors are certified.",
                    "Our call-out is £120 + VAT to attend, investigate and quote.",
                    "Thank you, that's all from me. [END]"])

    def llm(system, user):
        asked.append((system, user))
        return next(replies)
    s = CallSession(ctx, _call(ctx), llm=llm)
    first = s.opening()
    assert first == ("Hi, it's Sarah, ConstFix's virtual assistant, calling on behalf of the management team. We're "
                     "calling to tell you about our repairs and maintenance services, and to ask whether you'd like "
                     "to add us to your contractors list. We work right through Christmas, including the 31st. Would "
                     "that be of interest?")
    assert "record" not in first.lower()                                    # recording is OFF and never mentioned
    for i in range(5):                     # Ray 17 Dec ~14:25: gas gets his gas line, not the fallback
        assert s.hear("When can you come?") == (script.GAS_LINE if i == 3 else script.FALLBACK, False)
    assert s.hear("What do you charge?") == (script.FALLBACK, False)       # Ray 14:44: no price at all now
    # Ray 17 Dec 00:32: the approved call-out may be said; any other amount is still replaced (the £90 above)
    close = s.hear("Maybe, let me think about it.")
    # PECR reg 24 + opt-out before hanging up; BRAIN2: her own 'Thank you, that's all from me.' is not said before
    # Ray's close (it ends 'Thanks, bye.' - never thanks twice), and no second goodbye after it
    assert close == (script.close(ctx.limits), False)
    assert s.hear("No, that's fine.") == ("", True)
    assert s.outcome == "talked" and s.done
    assert not any("7946" in a + b for a, b in asked)                    # never a number in a prompt
    t = json.loads(ctx.db.scalar("SELECT transcript FROM voice_calls WHERE id=?", (s.call_id,)))
    assert t[2]["note"] == "replaced (time or date)" and sum(1 for x in t if x["who"] == "them") == 8
    assert t[4]["note"] == "replaced (price)"

    s2 = CallSession(ctx, _call(ctx, "Elm Estates Ltd"), llm=lambda *a: pytest.fail("no model after an opt-out"))
    s2.opening()
    bye = s2.hear("We never agreed to this, take us off your list.")
    # BRAIN3 (Ray 17 Dec 15:18 UK: no address unless asked): who we are and our email, said out loud
    assert bye == (script.opt_out_close(ctx.limits), True) and "sales at constfix dot co dot uk" in bye[0] and \
        "Shelton Street" not in bye[0] and "We won't call again." in bye[0]
    row = ctx.db.one("SELECT * FROM call_consent WHERE company='Elm Estates Ltd'")
    assert row["state"] == "withdrawn" and row["withdrawn_at"]
    assert ctx.db.is_suppressed("phone", "442079460002") and ctx.db.is_suppressed("phone", "02079460002")
    assert Store(ctx).name_blocked("Elm Estates Ltd")                     # no form / email to them either
    assert calls.why_not(ctx, row, False, WED.date()) == "consent withdrawn"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='voice_consent_withdrawn'") == 1      # logged
    load_list(ctx)                                                         # a new upload never brings it back
    assert ctx.db.scalar("SELECT state FROM call_consent WHERE company='Elm Estates Ltd'") == "withdrawn"


@pytest.mark.parametrize("said", ["don't call us again", "Please remove us from your list", "Stop calling",
                                  "we didn't agree to any calls", "not interested, thanks",
                                  "I'd rather you didn't call", "Yes - we'd rather not be called",
                                  "no more calls please",
                                  "We don't want these calls"])
def test_every_opt_out_phrase(said):
    assert script.wants_out(said)


def test_opt_out_words_do_not_fire_on_a_normal_answer():
    for said in ("Yes, we manage 40 blocks in Croydon", "The leak is in flat 3", "Call Jane about it"):
        assert not script.wants_out(said)


def test_voicemail_and_twiml(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    vm = relay.twiml_voicemail()
    assert "020 3290 8568" in vm and "8144" not in vm and "<Hangup/>" in vm
    cid = _call(ctx)
    code, body = relay.answer(ctx, f"tok{ctx.db.scalar('SELECT consent_id FROM voice_calls WHERE id=?', (cid,))}",
                              {"AnsweredBy": "machine_end_beep"}, "https://voice.example")
    assert code == 200 and "Please call us on 020 3290 8568, or write to us at 71 to 75 Shelton Street" in body
    assert ctx.db.scalar("SELECT outcome FROM voice_calls WHERE id=?", (cid,)) == "voicemail"
    cid2 = _call(ctx, "Elm Estates Ltd")
    tok2 = ctx.db.scalar("SELECT token FROM voice_calls WHERE id=?", (cid2,))
    code, body = relay.answer(ctx, tok2, {"AnsweredBy": "human"}, "https://voice.example")
    assert 'url="wss://voice.example/voice/relay?t=' in body and "ConversationRelay" in body
    assert "virtual assistant, calling on behalf of the management team" in body
    assert relay.answer(ctx, "nope", {}, "https://voice.example")[0] == 404


def test_twilio_signature():
    sig = relay.twilio_signature("secret", "https://x/voice/answer?t=a", {"CallSid": "CA1", "AnsweredBy": "human"})
    assert relay.signature_ok("secret", "https://x/voice/answer?t=a", {"AnsweredBy": "human", "CallSid": "CA1"}, sig)
    assert not relay.signature_ok("secret", "https://x/voice/answer?t=b", {"CallSid": "CA1", "AnsweredBy": "human"},
                                  sig)
    assert not relay.signature_ok("", "https://x", {}, sig) and not relay.signature_ok("secret", "https://x", {}, None)


def _frame(obj) -> bytes:
    data, mask = json.dumps(obj).encode(), b"\x01\x02\x03\x04"
    head = bytes([0x81, 0x80 | len(data)]) if len(data) < 126 else bytes([0x81, 0x80 | 126]) + len(data).to_bytes(2,
                                                                                                                  "big")
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def _read_frame(f):
    op, data = relay.ws_read(f)
    return op, json.loads(data)


def test_relay_websocket_end_to_end(ctx, monkeypatch):
    load_list(ctx)
    calls.ensure(ctx.db)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    cid = _call(ctx)
    tok = ctx.db.scalar("SELECT token FROM voice_calls WHERE id=?", (cid,))
    srv = relay.serve(ctx, port=0, llm=lambda s, u: "We look after blocks across London. Is there a repair now?")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5)
        key = base64.b64encode(b"0123456789abcdef").decode()
        s.sendall((f"GET /voice/relay?t={tok} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        f = s.makefile("rb")
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += f.read(1)
        assert b"101" in head.split(b"\r\n")[0] and relay.ws_accept(key).encode() in head
        s.sendall(_frame({"type": "setup", "callSid": "CA1"}))
        s.sendall(_frame({"type": "prompt", "voicePrompt": "Yes, Jane speaking.", "last": True}))
        # streamed: each sentence as soon as it is written (last=false), then the end of the utterance
        assert [_read_frame(f)[1] for _ in range(3)] == [
            {"type": "text", "token": "We look after blocks across London. ", "last": False},
            {"type": "text", "token": "Is there a repair now? ", "last": False},
            {"type": "text", "token": "", "last": True}]
        s.sendall(_frame({"type": "prompt", "voicePrompt": "Please remove us, we never agreed.", "last": True}))
        assert _read_frame(f)[1]["token"] == script.opt_out_close(ctx.limits) + " "
        assert _read_frame(f)[1] == {"type": "text", "token": "", "last": True}
        assert _read_frame(f)[1]["type"] == "end"
        s.close()
    finally:
        srv.shutdown()
    assert ctx.db.scalar("SELECT state FROM call_consent WHERE company='Oak Block Management Ltd'") == "withdrawn"
    assert ctx.db.scalar("SELECT outcome FROM voice_calls WHERE id=?", (cid,)) == "opted_out"


def test_relay_refuses_unsigned_requests_and_unknown_tokens(ctx, monkeypatch):
    calls.ensure(ctx.db)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    srv = relay.serve(ctx, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        assert httpx.post(base + "/voice/answer?t=x", data={"AnsweredBy": "human"}).status_code == 403
        assert httpx.get(base + "/voice/relay?t=x", headers={"Upgrade": "websocket", "Sec-WebSocket-Key": "a"}
                         ).status_code == 404
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- the transports
def test_twilio_and_sip_transports(ctx, monkeypatch):
    sent = []

    def handler(req):
        sent.append(req)
        if req.url.host == "api.twilio.com":
            return httpx.Response(201, json={"sid": "CA123"})
        return httpx.Response(200, json={"id": "chan-9"})
    http = httpx.Client(transport=httpx.MockTransport(handler))
    ctx.limits = _Lim(ctx.limits, public_url="https://voice.example")
    tw = transports.TwilioTransport(ctx, http)
    assert "TWILIO_ACCOUNT_SID" in tw.ready()
    for k, v in (("TWILIO_ACCOUNT_SID", "AC1"), ("TWILIO_AUTH_TOKEN", "t"), ("TWILIO_FROM", "+442032908568")):
        monkeypatch.setenv(k, v)
    assert tw.ready() is None and tw.place("+442079460000", "tok") == "CA123"
    body = dict(httpx.QueryParams(sent[-1].content.decode()))
    assert body["To"] == "+442079460000" and body["From"] == "+442032908568" and body["MachineDetection"] == \
        "DetectMessageEnd" and body["Url"] == "https://voice.example/voice/answer?t=tok" and body["Record"] == "false"
    monkeypatch.setenv("TWILIO_FROM", "020 8144 8113")
    assert "never used" in tw.ready()

    sip = transports.SipTransport(ctx)
    assert "SIP_SERVER" in sip.ready()
    for k in transports.SipTransport.KEYS:
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("SIP_CALLER_ID", "02032908568")
    assert "not running" in sip.ready()                                   # no agent heartbeat yet
    agent.heartbeat(ctx)
    assert sip.ready() is None and sip.place("+442079460000", "tok") == "queued"
    assert transports.ari_originate("+442079460000", "tok", http) == "chan-9"
    req = sent[-1]
    assert req.url.params["endpoint"] == "PJSIP/+442079460000@switchboard" and req.url.params["context"] == \
        "constfix-ai" and req.url.host == "127.0.0.1" and json.loads(req.content) == {"variables": {"CALL_TOKEN":
                                                                                                    "tok"}}
    monkeypatch.setenv("SIP_CALLER_ID", "+44 20 8144 8113")
    with pytest.raises(transports.TransportError):
        transports.ari_originate("+442079460000", "tok", http)


def test_agent_dials_queued_calls_and_measures_the_turn_gap(ctx, monkeypatch):
    load_list(ctx)
    switch_on(ctx, monkeypatch)
    for k in transports.SipTransport.KEYS:
        monkeypatch.setenv(k, "x")
    agent.heartbeat(ctx)
    assert calls.run(ctx, now=WED)["placed"] == 1                         # the real SIP transport: queued
    got = []
    assert agent.dial_queued(ctx, originate=lambda n, t: got.append((n, t)) or "chan-7") == 1
    assert got[0][0] == "+442079460000" and agent.dial_queued(ctx, originate=lambda n, t: "x") == 0
    import itertools                           # answered, caller stopped, model asked, cap check, reply ready, speech
    tick = itertools.chain([0.0, 0.0, 0.5, 0.6, 1.5, 1.9], itertools.repeat(1.9))
    b = agent.TurnBridge(ctx, got[0][1], amd="HUMAN", llm=lambda s, u: "Could you give me the postcode?",
                         clock=lambda: next(tick))
    assert b.first_words()[1] is False
    b.caller_stopped()
    assert b.heard("We have a leak.") == ("Could you give me the postcode?", False)
    b.closed()
    m = json.loads(ctx.db.scalar("SELECT metrics FROM voice_calls"))
    assert m["turn_gap_s"] == 1.9 and m["turns"] == 1
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                  "(1, 'tokvm', 'sip', 'dialing', datetime('now'))")
    vm = agent.TurnBridge(ctx, "tokvm", amd="MACHINE", amd_why="MAXWORDLENGTH",    # HUMAN-A: only a clear machine,
                          cfg={"leave_voicemail": True})                          # and only with voicemail on
    assert vm.first_words() == (script.VOICEMAIL, True)
    assert ctx.db.scalar("SELECT outcome FROM voice_calls WHERE token='tokvm'") == "voicemail"


# ---------------------------------------------------------------- hand-off
def test_handoff_to_sales_and_telegram(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                        ("Oak Block Management Ltd", "oakblock.co.uk", "https://oakblock.co.uk/", "tpo", "verified"))
    s = CallSession(ctx, _call(ctx), llm=lambda *a: "Who looks after your contractors?")
    s.opening()
    s.hear("Yes, that could be useful, Jane handles our contractors.")
    s.hear("Send it to contractors at oakblock dot co dot uk")
    s.hung_up()
    mails = []
    res = handoff.hand_off(ctx, s.call_id, llm=lambda sys_, text: {"who_looks_after_contractors": "Jane",
                                                                    "interested": "yes"},
                           send=lambda c, subj, body: mails.append((subj, body)) or True)
    assert res["sent"] and mails[0][0] == "AI call: Oak Block Management Ltd - talked"
    body = mails[0][1]
    assert "who looks after contractors" not in body and "Them: Yes, that could be useful" in body   # NDA: no name
    assert "Email for contractors: contractors@oakblock.co.uk (company / role address: OK to send the details)" in body
    assert "quoted no price and booked nothing" in body
    assert "Number called: +442079460000" in body                         # Ray needs it; sales@ only
    alert = ctx.notifier.sent[-1][0]
    assert "Oak Block Management Ltd" in alert and "7946" not in alert
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "replied"
    assert handoff.hand_off(ctx, s.call_id, send=lambda *a: pytest.fail("twice"))["sent"] is False
    assert handoff._send_mail(ctx, "x", "y") is False                       # dry run: never mailed
    dump = " ".join(r["data"] or "" for r in ctx.db.all("SELECT data FROM events"))
    assert "7946" not in dump


# ---------------------------------------------------------------- wiring and switches in git
def test_wired_and_allowlisted(ctx):
    import leadbot.main as m
    from leadbot.limits import Limits
    from leadbot.settings_page import FIELDS
    lim = Limits(ROOT / "config" / "limits.yaml")      # voice pinned OFF in tests (conftest); the live switch:
    assert script.wording_approved() is True and lim.get("voice", "record") is False      # test_live_voice_config
    names = {j.name for j in m.jobs()}
    assert {"voice_calls", "voice_handoff"} <= names
    comp = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert comp["asterisk"]["profiles"] == ["voice"] and comp["voice-agent"]["profiles"] == ["voice"]
    assert comp["voice-relay"]["profiles"] == ["voice-twilio"]
    assert comp["asterisk"]["cpus"] + comp["voice-agent"]["cpus"] <= 3.0
    keys = {f[0]: f[3] for f in FIELDS}
    assert keys["SIP_PASSWORD"] == "secret" and keys["TWILIO_AUTH_TOKEN"] == "secret"
    spec = importlib.util.spec_from_file_location("upd_core_b4voice", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4voice"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot voice.calls --report\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot voice.calls --test-calls 1\n")
    import re
    for f in list((ROOT / "leadbot" / "voice").glob("*.py")) + list((ROOT / "deploy" / "voice").rglob("*")):
        if f.is_file():
            text = f.read_text()
            nums = [n for n in re.findall(r"\b0\d{2,4}[ ]?\d{3,4}[ ]?\d{3,4}\b", text) if "2032908568" not in
                    n.replace(" ", "") and "2081448113" not in n.replace(" ", "")]
            assert not nums, (f, nums)                                     # no phone number in git but Ray's line
    assert calls.report(ctx.db).startswith("AI calls")



# ------------------------------------------------- 'Sarah' always tells the truth when asked (lead 16 Dec, Ray 23:16)
@pytest.mark.parametrize("asked", ["Am I talking to a real person?", "Are you a robot?", "Is this a recording?",
                                   "Are you human?", "You sound like a robot", "Who am I speaking to?", "Is this AI?"])
def test_asked_if_human_sarah_always_says_she_is_automated_without_asking_the_model(ctx, asked):
    load_list(ctx)
    calls.ensure(ctx.db)
    s = CallSession(ctx, _call(ctx), llm=lambda *a: pytest.fail("the disclosure never comes from the model"))
    s.opening()
    reply, end = s.hear(asked)
    assert (reply, end) == (script.disclosure_for(asked), False)          # Ray 17 Dec: both say she's an AI
    assert ("automated calling assistant" in reply and "not a person" in reply) or \
        reply.startswith("Yes, I am. I'm ConstFix's AI assistant")
    assert "one of the team to ring you" in reply and "Ray" not in reply


def test_a_reply_claiming_to_be_a_person_or_inventing_a_life_is_replaced_by_the_truth():
    for bad in ("Yes, I'm a real person.", "I'm not a robot, don't worry.", "My name is Emma."):
        assert script.check_reply(bad) == (script.AI_TRUTH, "claimed to be a person / personal details"), bad
    # HUMAN2 17 Dec: a life of her own (age, home, family) is not said at all - the session says her next sentence,
    # or the truth line / an honest 'I'm an AI, so ...' if nothing is left (tests/test_human2_social.py)
    for bad in ("I'm 28 and live in Croydon.", "My kids love that area.", "I'm based in Kent, near the office."):
        assert script.check_reply(bad) == ("", "human life"), bad
    assert script.check_reply("Our call-out is £120 + VAT to attend, investigate and quote.")[1] == "price"  # 14:44
    assert script.check_reply("Our call-out is £150 + VAT.") == (script.FALLBACK, "price")
    for ok in ("I'm Sarah, ConstFix's automated calling assistant.",
               "I'm 100% sure we'll email you about that.", "Could you give me the postcode?"):
        assert script.check_reply(ok)[1] is None, ok
    assert not script.asks_if_human("Is it a real problem?") and not script.asks_if_human("The leak is in flat 3")
    sp = script.system_prompt("Oak Ltd", "Jane")
    assert "Sarah" in sp and "Never claim to be human" in sp and "Never invent a personal life" in sp
    assert script.VOICEMAIL.startswith("Hello, this is Sarah, ConstFix's virtual assistant") and "020 3290 8568" in \
        script.VOICEMAIL
    assert "virtual assistant" in script.OPENING_UNBRIEFED and script.wording_approved() is True


# ---------------------------------------------------------------- LIVE 17 Dec: voice-agent crash-loop diagnostics
def test_selftest_runs_without_pipecat_and_logs_no_secrets(caplog):
    import logging as _logging
    caplog.set_level(_logging.INFO)
    lines = agent.selftest()                                   # never raises, even with pipecat absent
    assert any(line.startswith("versions:") for line in lines)
    assert any("pipecat-ai" in line for line in lines)
    joined = " ".join(lines)
    for secretish in ("password", "api_key", "sk-", "Bearer"):
        assert secretish.lower() not in joined.lower()          # names/versions only, never a key
    agent._configure_logging()                                  # must not raise


def test_resolve_transport_tries_candidates_and_reports_when_none_found():
    import pytest as _pytest
    with _pytest.raises(ImportError) as ei:
        agent.resolve_transport("nope.module:Missing")
    msg = str(ei.value)
    assert "--selftest" in msg and "nope.module:Missing" in msg   # the configured path is tried first
    assert "pipecat_asterisk:AsteriskWebSocketServerTransport" in msg   # then the candidates


def test_resolve_transport_returns_the_first_importable(monkeypatch):
    import types
    mod = types.ModuleType("pipecat_asterisk")

    class AsteriskTransport:                                     # one of the candidate names
        pass
    mod.AsteriskTransport = AsteriskTransport
    monkeypatch.setitem(sys.modules, "pipecat_asterisk", mod)
    path, cls = agent.resolve_transport("not_installed.x:Y")     # configured one fails -> falls through
    assert cls is AsteriskTransport and path == "pipecat_asterisk:AsteriskTransport"


# ---------------------------------------------------------------- VOICE-A 17 Dec: AMD, greeting over the opening
def _vcall(ctx, token, test=0, company="Oak Block Management Ltd"):
    cid = ctx.db.scalar("SELECT id FROM call_consent WHERE company=?", (company,))
    ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at, test) VALUES "
                  "(?,?,?,?,datetime('now'),?)", (cid, token, "sip", "dialing", test))


def test_silence_alone_never_leaves_a_voicemail_and_test_calls_are_never_machines(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    _vcall(ctx, "tsil")                                                 # Ray's 12:56 case on a real call
    b = agent.TurnBridge(ctx, "tsil", amd="MACHINE", amd_why="INITIALSILENCE", llm=lambda *a: "Okay.")
    first, end = b.first_words()
    assert not end and first == script.opening(b.session.briefed())
    _vcall(ctx, "ttest", test=1)                                        # Ray's own test call: never a machine
    t = agent.TurnBridge(ctx, "ttest", amd="MACHINE", amd_why="LONGGREETING", llm=lambda *a: "Okay.")
    assert t.first_words()[1] is False
    _vcall(ctx, "tlong")                     # HUMAN-A 17 Dec (Ofcom): a long greeting is how receptionists answer
    p = agent.TurnBridge(ctx, "tlong", amd="MACHINE", amd_why="LONGGREETING", llm=lambda *a: "Okay.")
    assert p.first_words()[1] is False                                  # a person: Sarah speaks
    _vcall(ctx, "tvm")                                                  # one unbroken tone: a clear machine
    vm = agent.TurnBridge(ctx, "tvm", amd="MACHINE", amd_why="MAXWORDLENGTH", cfg={"leave_voicemail": True})
    assert vm.first_words() == (script.VOICEMAIL, True)
    _vcall(ctx, "toff")                      # Ray 17 Dec: voicemail off (the default) - AMD alone never ends a call
    off = agent.TurnBridge(ctx, "toff", amd="MACHINE", amd_why="MAXWORDLENGTH", llm=lambda *a: "Okay.")
    assert off.leave_voicemail is False and off.first_words()[1] is False
    for amd, why, test, want in [("MACHINE", None, False, False), ("MACHINE", "MAXWORDS", False, False),
                                 ("MACHINE", "LONGGREETING", False, False), ("MACHINE", "MAXWORDLENGTH", False, True),
                                 ("MACHINE", "INITIALSILENCE", False, False), ("NOTSURE", "TOOLONG", False, False),
                                 ("HUMAN", "HUMAN", False, False), ("MACHINE", "MAXWORDLENGTH", True, False)]:
        assert agent.is_machine(amd, why, test=test) is want, (amd, why, test)


def test_asterisks_cause_is_read_as_a_plain_word():
    assert agent.call_params({"token": "t", "amd": "MACHINE", "amdwhy": "INITIALSILENCE-2500-2500"}) == \
        {"token": "t", "amd": "MACHINE", "amd_why": "INITIALSILENCE"}
    assert agent.call_params({"token": "t", "amdwhy": ""})["amd_why"] is None


def test_hello_over_the_opening_gets_the_opening_again(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    _vcall(ctx, "thello", test=1)
    b = agent.TurnBridge(ctx, "thello", amd="HUMAN", llm=lambda *a: "Model reply.")
    first, _ = b.first_words()
    b.audio_started()
    b.caller_started()                                                   # 'Hello?' over Sarah's opening: cut
    said, end = b.heard("Hello?")
    assert said == first and not end                                     # who is calling, again (approved text)
    said2, _ = b.heard("Hello?")                                         # not repeated forever: the model answers
    assert said2.endswith("Model reply.")                                # (a filler like 'Right.' may lead)
    for g in ("Hello?", "yes?", "Hi there", "Speaking.", "hello hello", "Good morning"):
        assert script.just_greeting(g), g
    for g in ("Hello, who is this?", "We have a leak", "No thanks"):
        assert not script.just_greeting(g), g


def test_hanging_up_mid_sentence_ends_the_call_with_the_right_outcome(ctx):
    load_list(ctx)
    calls.ensure(ctx.db)
    _vcall(ctx, "tgone1", test=1)
    b = agent.TurnBridge(ctx, "tgone1", amd="HUMAN", llm=lambda *a: "Could you give me the postcode?")
    b.first_words()
    b.audio_started()
    b.closed()                                                           # gone while Sarah was still speaking
    r = ctx.db.one("SELECT state, outcome FROM voice_calls WHERE token='tgone1'")
    assert (r["state"], r["outcome"]) == ("done", "no_conversation")
    _vcall(ctx, "tgone2", test=1, company="Elm Estates Ltd")
    b2 = agent.TurnBridge(ctx, "tgone2", amd="HUMAN", llm=lambda *a: "Could you give me the postcode?")
    b2.first_words()
    b2.heard("Yes, go on.")
    b2.audio_started()
    b2.closed()
    r2 = ctx.db.one("SELECT state, outcome FROM voice_calls WHERE token='tgone2'")
    assert (r2["state"], r2["outcome"]) == ("done", "talked")
