"""B4 16 Dec - Ray APPROVED the call wording (16 Dec 2026 23:23 Tbilisi): exactly the texts in
research/voice-script-draft.md. These tests pin every approved text word for word: a later change to any of them fails
here AND makes script.wording_approved() False (no call is placed) until Ray approves the new text. Live: voice ON
for TEST CALLS ONLY (voice.test_only, cap 5: test_live_voice_config); pinned OFF in the other tests (conftest).
Also: Sarah's persona (warm, light humour, short turns, British English) with knowledge only from approved bot copy,
the in-code replacements (a personal life, a job title, a price, a client), and the caps (5-minute call, 'Goodbye.'
after 15 s of silence following the close, Twilio TimeLimit)."""
import json
import socket
import threading
from pathlib import Path

import pytest

from leadbot import facts
from leadbot.limits import Limits, thaw
from leadbot.voice import calls, consent, relay, script, session, transports
from leadbot.voice.session import CallSession

ROOT = Path(__file__).resolve().parents[1]
LIVE = Limits(ROOT / "config" / "limits.yaml")
ADDR = "71 to 75 Shelton Street, London WC2H 9JQ"
APPROVED = {
    "opening, team briefed":
        # Ray 17 Dec 2026 05:09 Tbilisi: 'Hi, it's Sarah from ConstFix' (signed contracts; AI confirmed if asked);
        # Ray 14:44 (his own prompt, step 1): who she is + have you got two minutes, then let them talk
        "Hi, it's Sarah from ConstFix, have you got two minutes?",
    "opening, not briefed":
        "Hi, it's Sarah, ConstFix's virtual assistant, calling on behalf of the management team. We're calling to tell "
        "you about our repairs and maintenance services, and to ask whether you'd like to add us to your contractors "
        "list. We work right through Christmas, including the 31st. Would that be of interest?",
    # Ray 17 Dec 2026 (~10:30 UK, option A; 10:35 'dont say ray say ur self')
    "truth when asked":
        "Yes, I am. I'm ConstFix's AI assistant, calling about getting us onto your contractor list. Happy to carry on, "
        "or I can get one of the team to ring you if you'd rather?",
    "truth when asked if a person":
        "I'm ConstFix's automated calling assistant, not a person. If you'd prefer, I can get one of the team to ring "
        "you.",
    "email read back": "So that's maintenance, at, oak blocks, dot co dot uk. Is that right?",
    "recorded?": "No, the call isn't being recorded.",
    "written down?": "Our system keeps a written note of what we say, so we can follow up properly.",
    "gas": "We don't do gas or boiler work, but we cover pretty much everything else in maintenance and repairs.",
    "answerer who doesn't know ConstFix":
        "I'm ConstFix's automated calling assistant, not a person. ConstFix is a London repairs and maintenance "
        "company, and I'm calling on behalf of the management team to ask whether you'd like to add us to your "
        "contractors list. If you'd rather we didn't call, just say so.",
    # Ray 17 Dec 2026 15:10 UK ('yes short version much better'; 15:18 UK the lawyer: no address unless asked) - the
    # email said out loud; the address only when asked ('address when asked')
    "close":
        "You can email us at sales at constfix dot co dot uk, and if you'd rather we didn't call again, just say and "
        "we'll take you off our list. Thanks, bye.",
    "close with the address (limits voice.close_with_address)":
        f"Thanks for your time. You can reach us at sales@constfix.co.uk or {ADDR}. If you'd rather we didn't call "
        "again, just say and we'll take you off our list.",
    "address when asked": f"You can reach us at sales@constfix.co.uk or {ADDR}.",
    "goodbye": "Goodbye.",
    "fallback": "The team will confirm that for you.",                     # Ray 14:44: 'say the team will confirm'
    "silence": "Hello? You still there?",                                   # Ray 14:44
    # BRAIN3 (Ray 17 Dec 15:18 UK, 'no address unless asked', applied to every ending): his opt-out / line-failure
    # words with the email alone
    "do-not-call close":
        "Of course. I'm sorry to have troubled you. We won't call again. You can email us at sales at constfix dot co "
        "dot uk. Goodbye.",
    "line failure": "Sorry, I'm having trouble on this line. You can email us at sales at constfix dot co dot uk. Goodbye.",
    "do-not-call close with the address (limits voice.close_with_address)":
        f"Of course. I'm sorry to have troubled you. We won't call again. You can reach us at sales@constfix.co.uk or "
        f"{ADDR}. Goodbye.",
    "line failure with the address (limits voice.close_with_address)":
        f"Sorry, I'm having trouble on this line. You can reach us at sales@constfix.co.uk or {ADDR}. Goodbye.",
    "voicemail, team briefed":
        "Hello, this is Sarah, ConstFix's assistant, calling on behalf of the management team about our repairs and "
        f"maintenance services. Please call us on 020 3290 8568, or write to us at {ADDR}. Thank you.",
    "voicemail, not briefed":
        "Hello, this is Sarah, ConstFix's virtual assistant, calling on behalf of the management team about our "
        f"repairs and maintenance services. Please call us on 020 3290 8568, or write to us at {ADDR}. Thank you.",
    "email taken": "Thank you, we'll email the details to that address.",
    "email: named address":
        "Thank you. Is there a general company address for contractors, such as contractors@ or maintenance@ your "
        "company? We send details to company addresses.",
    "email: free-mail":
        "Sorry, we can only send it to a company email address, such as contractors@ or maintenance@ your company. Is "
        "there one?",
    "email: not caught": "Sorry, I didn't catch that address. Could you say it again, slowly?",
    # SIM 17 Dec (coordinator, Ray's step 1 + first fact): 'who is this?' on a briefed call
    "who is calling, team briefed":
        "It's Sarah from ConstFix, we're a London repairs and maintenance company. Have you got two minutes?",
}


class _WithAddress:
    """LIVE limits with voice.close_with_address on (the earlier approved close)."""
    def get(self, *keys, default=None):
        return True if keys == ("voice", "close_with_address") else LIVE.get(*keys, default=default)


def rendered():
    return {
        "opening, team briefed": script.opening(True), "opening, not briefed": script.opening(False),
        "truth when asked": script.AI_DISCLOSURE, "answerer who doesn't know ConstFix": script.unbriefed_line(),
        "truth when asked if a person": script.AI_TRUTH, "email read back": script.read_back("maintenance@oak blocks.co.uk"),
        "recorded?": script.RECORDING_NO, "written down?": script.NOTES_KEPT, "gas": script.GAS_LINE,
        "close": script.close(LIVE), "goodbye": script.GOODBYE, "fallback": script.FALLBACK,
        "close with the address (limits voice.close_with_address)": script.close(_WithAddress()),
        "address when asked": script.contact_line(LIVE),
        "do-not-call close with the address (limits voice.close_with_address)": script.opt_out_close(_WithAddress()),
        "line failure with the address (limits voice.close_with_address)": script.error_close(_WithAddress()),
        "silence": script.STILL_THERE,
        "do-not-call close": script.opt_out_close(LIVE), "line failure": script.error_close(LIVE),
        "voicemail, team briefed": script.voicemail(True, LIVE),
        "voicemail, not briefed": script.voicemail(False, LIVE),
        "email taken": script.EMAIL_THANKS, "email: named address": script.EMAIL_ROLE_ASK,
        "email: free-mail": script.EMAIL_FREEMAIL, "email: not caught": script.EMAIL_UNCLEAR,
        "who is calling, team briefed": script.briefed_who_line()}


# ---------------------------------------------------------------- the approved texts, pinned
@pytest.mark.parametrize("which", sorted(APPROVED))
def test_every_approved_text_word_for_word(which):
    assert rendered()[which] == APPROVED[which], f"'{which}' changed: Ray must approve the new text first"


def test_approved_in_code_and_tied_to_the_texts(monkeypatch):
    assert script.WORDING_APPROVED is True and script.wording_approved() is True
    assert script.texts_sha() == script.APPROVED_SHA
    assert "Ray approved 16 Dec 2026 23:23 Tbilisi" in (ROOT / "leadbot" / "voice" / "script.py").read_text()
    monkeypatch.setattr(script, "APPROVED_TEXTS", script.APPROVED_TEXTS[:-1] + ("Sorry, say that again?",))
    assert script.wording_approved() is False                     # one changed line: not approved any more
    draft = " ".join(x.strip("> ").strip() for x in (ROOT.parent / "research" / "voice-script-draft.md").read_text()
                     .splitlines()) if (ROOT.parent / "research" / "voice-script-draft.md").exists() else None
    if draft:                                                     # the text Ray read is the text in the code
        for text in APPROVED.values():
            assert text in draft, text[:60]


def test_voice_is_pinned_off_in_tests(ctx):
    """conftest _voice_off_in_tests: these tests see voice OFF (enabled false, cap 0), not the live switch."""
    assert ctx.limits.get("voice", "enabled") is False and ctx.limits.get("voice", "monthly_cap_gbp") == 0
    assert calls.gate(ctx) == "voice calls are OFF (limits voice.enabled)"


@pytest.mark.live_voice
def test_live_voice_config():
    """The live switch (lead 17 Dec): ON for TEST CALLS ONLY - only numbers marked 'test' (Ray's own phone) are called,
    with a small budget, on the SIP line, with the wording Ray approved."""
    v = thaw(Limits(ROOT / "config" / "limits.yaml").get("voice"))
    assert v["enabled"] is True and v["test_only"] is True
    assert 0 < float(v["monthly_cap_gbp"]) <= 5 and v["transport"] == "sip"
    assert script.WORDING_APPROVED is True and script.wording_approved() is True


# ---------------------------------------------------------------- persona, knowledge only from approved copy
def test_persona_and_knowledge_only_from_approved_copy():
    sp = script.system_prompt("Oak Block Management Ltd", "Jane", True)
    # Ray 17 Dec 2026 14:44 Tbilisi: his own prompt (how she sounds, how a call goes, pushback, what she knows)
    for want in ("Friendly, relaxed and switched on", "one or two sentences", "British English",
                 "React to what they actually said", "One question at a time", "# How a call goes", "# Pushback",
                 "We don't do gas or boiler work", "# What you know about ConstFix", "Insured with Zurich",
                 "Has its own van", "Not CIS registered (only mention if asked)", "Email: sales@constfix.co.uk",
                 "Anything not here, don't guess. Say the team will confirm.",
                 "Never claim to be human", "Never give yourself a job title", "Never invent a personal life",
                 "never give any price", "Never book, schedule", "Never discuss gas or boilers",
                 "Never claim fire-door certification", "Never promise an arrival or response time"):
        assert want in sp, want
    assert "info at constfix" not in sp and "info@constfix" not in sp               # Ray 10:46: our email is sales@
    assert "£" not in script.RAY_FACTS and "warranty" not in script.RAY_FACTS     # only his list
    # coordinator 17 Dec (Ray, ~14:30 Tbilisi): no client names on calls - the list is not in her facts any more
    assert "Urang" not in sp and "Never name a client or any other firm" in sp
    assert "we work right through Christmas, including the 31st" in script.FACTS
    src = (ROOT / "leadbot" / "voice" / "script.py").read_text()
    for f in ("leadbot/facts.py", "leadbot/outreach_mail/writer.py", "config/company_profile.yaml"):
        assert f in src                                             # the knowledge sources, listed in a comment


@pytest.mark.parametrize("bad,why", [
    ("Ha, my husband says the same!", "human life"),              # HUMAN2 17 Dec: a life of her own is not
    ("I live just round the corner from you, actually.", "human life"),   # said at all (the sentence goes)
    ("My kids would love that.", "human life"),
    ("I had a lovely weekend, thanks for asking.", "human life"),
    ("I'm at my desk, so I'll note that down.", "claimed to be a person / personal details"),
    ("As a manager I can tell you we're very reliable.", "claimed to be a person / personal details"),
    ("I've been busy all morning!", "human life"),
    ("It's £95 for a visit.", "price"),
    ("Our day rate is £300.", "price"),
    ("We charge per hour for that.", "price"),
    ("We do a lot for Urang and Crabtree.", "client named"),
    ("We already work with managing agents like Foxtons.", "client named"),
    ("We look after all of Urang's blocks in Camden.", "client named"),
    ("Petty Son & Prestwich use us.", "client named"),
])
def test_in_code_replacements(bad, why):
    spoken, got = script.check_reply(bad)
    assert got == why and spoken == (script.AI_TRUTH if why.startswith("claimed") else "" if why == "human life"
                                     else script.FALLBACK)


@pytest.mark.parametrize("ok", ["Oh, lovely! Who looks after your contractors?", "Ah, I'm sorry to hear that.",
                                "Ha, fair enough - Christmas is busy for everyone!", "We're SafeContractor and CHAS "
                                "accredited.", "I'm calling from ConstFix."])
def test_warm_natural_reactions_pass(ok):
    assert script.check_reply(ok)[1] is None


# ---------------------------------------------------------------- caps: 5 minutes, 15 s of silence after the close
LIST = "Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Jane,yes\n"


def _call(ctx):
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    calls.ensure(ctx.db)
    cid = ctx.db.scalar("SELECT id FROM call_consent")
    return ctx.db.insert("INSERT INTO voice_calls(consent_id, token, transport, state, started_at) VALUES "
                         "(?,?,?,?,datetime('now'))", (cid, "tok1", "twilio", "dialing"))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_the_close_by_4m15_then_goodbye_after_15s_of_silence(ctx):
    clk = Clock()
    s = CallSession(ctx, _call(ctx), llm=lambda *a: "Lovely - who looks after your contractors?", clock=clk)
    s.opening()
    clk.t = 60
    assert s.tick() is None and s.hear("Yes, maybe.")[0].startswith("Lovely")
    clk.t = session.CLOSE_AT_S + 1                                  # past 4m15: the close, not the model
    text, end = s.hear("Tell me more about the drainage work.")
    assert text == script.close(ctx.limits) and not end
    clk.t += 14
    assert s.tick() is None                                         # still waiting for 'don't call'
    clk.t += 1
    # BRAIN2: Ray's close already ends 'Thanks, bye.' - the line goes down without a second goodbye
    assert s.tick() == ("", True) and s.done and s.outcome == "talked"
    assert session.MAX_CALL_S == 300 and session.CLOSE_SILENCE_S == 15


def test_silence_alone_brings_the_close_at_the_cap(ctx):
    clk = Clock()
    s = CallSession(ctx, _call(ctx), llm=lambda *a: pytest.fail("no model"), clock=clk)
    s.opening()
    clk.t = session.CLOSE_AT_S
    assert s.tick() == (script.close(ctx.limits), False)
    clk.t += session.CLOSE_SILENCE_S
    assert s.tick() == ("", True)                                   # BRAIN2: 'Thanks, bye.' was in the close


def test_dont_call_after_the_close_still_goes_on_the_list(ctx):
    clk = Clock()
    s = CallSession(ctx, _call(ctx), llm=lambda *a: "No problem at all. [END]", clock=clk)
    s.opening()
    s.hear("Not right now, thanks, we're busy.")
    clk.t += 10
    assert s.hear("And please don't call again.") == (script.opt_out_close(ctx.limits), True)
    assert ctx.db.scalar("SELECT state FROM call_consent") == "withdrawn"


def test_twilio_cuts_the_call_at_5_minutes(ctx, monkeypatch):
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM"):
        monkeypatch.setenv(k, "x")
    sent = {}

    class Http:
        def post(self, url, data=None, auth=None):
            sent.update(data)

            class R:
                status_code = 201

                @staticmethod
                def json():
                    return {"sid": "CA1"}
            return R()
    ctx.limits = type("L", (), {"get": lambda self, *k, default=None: "https://voice.example" if k[-1:] ==
                                ("public_url",) else default})()
    t = transports.TwilioTransport(ctx, http=Http())
    assert t.place("+442079460000", "tok") == "CA1" and sent["TimeLimit"] == "300"


def test_the_relay_hangs_up_after_15s_of_silence_following_the_close(ctx, monkeypatch):
    cid = _call(ctx)
    ctx.db.execute("UPDATE voice_calls SET transcript=? WHERE id=?", (json.dumps(
        [{"who": "ai", "text": script.close(ctx.limits), "note": "close: contact details + opt-out offer"}]), cid))
    monkeypatch.setattr(session, "CLOSE_SILENCE_S", 0.05)
    a, b = socket.socketpair()
    done = threading.Event()

    def run():
        relay.converse(ctx, "tok1", a.makefile("rb"), a.makefile("wb"), llm=None, sock=a, tick_s=0.02)
        done.set()
    threading.Thread(target=run, daemon=True).start()
    assert done.wait(5), "the relay never hung up"
    got = b.recv(65536)
    assert b'"type": "end"' in got and b'"token": "Goodbye."' not in got   # BRAIN2: the close said 'Thanks, bye.'
    assert ctx.db.scalar("SELECT outcome FROM voice_calls WHERE id=?", (cid,)) == "no_conversation"
    a.close()
    b.close()


def test_the_sip_agent_ticks_too():
    src = (ROOT / "leadbot" / "voice" / "agent.py").read_text()
    # VOICE-B 17 Dec: the ticker runs bridge.tick on the call's own thread (on_lane), not on the audio loop
    assert ("bridge.tick()" in src or "on_lane(bridge.tick)" in src) and "def tick(self)" in src
