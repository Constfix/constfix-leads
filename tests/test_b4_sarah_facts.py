"""B4 17 Dec (lead), release 13. A) Ray approved (17 Dec 2026 00:32 Tbilisi) two additions to Sarah's knowledge on
calls: the call-out price word for word (no other amount, rate, day rate or discount ever - replaced in code) and naming
approved clients from facts.MAY_NAME_CLIENTS only (never another firm, never details of the work for them).
B) REVIEW1 re-review: R1 inbound calls refused as busy (never 603) and the registration optional; R2 while test_only
is on, test calls go only to Ray's own phone from the Settings page; (R3 is in tests/test_updater_voice.py)."""
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from leadbot import facts as F, settings_page
from leadbot.limits import thaw
from leadbot.voice import calls, consent, script

ROOT = Path(__file__).resolve().parents[1]
UK = ZoneInfo("Europe/London")
APPROVED = ("£120 + VAT call-out to attend, investigate, find the problem and quote; every job quoted before work "
            "starts")


# ---------------------------------------------------------------- A1: the approved call-out, nothing else
def test_the_approved_call_out_is_sarahs_one_price():
    # Ray 17 Dec 2026 14:44 (his own prompt): no price at all on a call - 'it depends on the job, the team quotes
    # properly once they know what's needed, and every job comes with an itemised invoice'
    assert script.CALL_OUT == APPROVED and script.PRICES_ON_CALLS is False
    p = script.system_prompt("Oak Ltd", None)
    assert APPROVED not in p and "never give any price" in p and "the team quotes properly" in p
    assert script.wording_approved()                                               # the pinned approved texts


@pytest.mark.parametrize("reply", [
    "Our call-out is £120 + VAT to attend, investigate, find the problem and quote; every job quoted before work "
    "starts.",
    "It's £120 + VAT for the call-out, and every job is quoted before work starts.",
    "The call-out is £120 plus VAT.",
])
def test_120_plus_vat_may_be_said(reply):
    assert script.check_reply(reply) == (script.FALLBACK, "price")                 # Ray 14:44: no price at all now


@pytest.mark.parametrize("reply", [
    "Our call-out is £150 + VAT.",
    "It's £95 a visit.",
    "£120 + VAT, and £60 an hour after that.",
    "About 300 pounds for a day.",
    "Our call-out is £120.",                                                       # never without '+ VAT'
    "We charge a day rate for bigger jobs.",
    "Our hourly rate is very fair.",
    "We work per hour on those.",
    "There's a fixed price for that.",
    "We can do a discount for regular work.",
    "The quote visit is free.",
])
def test_any_other_amount_rate_or_discount_is_replaced(reply):
    words, why = script.check_reply(reply)
    assert words == script.FALLBACK and why in ("price", "terms")


# ---------------------------------------------------------------- A2: approved clients only, no work details
def test_the_approved_clients_are_in_her_facts_and_only_them():
    # coordinator 17 Dec (Ray, ~14:30 Tbilisi): no client names on CALLS at all (the email lane keeps its list)
    assert F.MAY_NAME_CLIENTS == ["Urang", "Crabtree", "IPM", "Rendall & Rittner", "HML Group",
                                  "Fexco Property Services", "Encore"]
    assert script.NAME_CLIENTS_ON_CALLS is False
    assert not any(c in script.FACTS for c in F.MAY_NAME_CLIENTS)
    assert "Petty" not in script.FACTS and "Arrow" not in script.FACTS
    assert "Never name a client" in script.system_prompt(None, None)


@pytest.mark.parametrize("reply", [
    "Our clients include some of the big managing agents.",
    "We work with lots of London managing agents.",
])
def test_naming_approved_clients_is_allowed(reply):           # 17 Dec: nameless only, on calls
    assert script.check_reply(reply) == (reply, None)


@pytest.mark.parametrize("reply", [
    "We already work with managing agents like Urang, Crabtree and Rendall & Rittner.",
    "Yes - we already work with managing agents like IPM, HML Group, Fexco Property Services and Encore.",
    "Urang have used us for years.",
])
def test_no_client_is_named_on_a_call(reply):
    assert script.check_reply(reply) == (script.FALLBACK, "client named")


@pytest.mark.parametrize("reply", [
    "We already work with managing agents like Foxtons and Savills.",              # not on the list
    "We work with Urang and Savills.",                                             # one approved, one not
    "Foxtons are great to work with.",
    "Petty Son & Prestwich use us.",                                               # never named
    "Arrow Leasehold is one of ours.",
    "We look after all of Urang's blocks.",                                        # details of the work: never
    "We did a refurb for Crabtree last year.",
    "We handle the repairs for HML Group.",
    "We do a lot for Encore.",
])
def test_a_client_outside_the_list_or_work_details_are_replaced(reply):
    assert script.check_reply(reply) == (script.FALLBACK, "client named")


def test_the_firm_on_the_line_may_be_named():
    ask = "Does Oak Ltd work with any contractors for repairs at the moment?"
    assert script.check_reply(ask, "Oak Ltd") == (ask, None)
    assert script.check_reply(ask)[1] == "client named"                           # any other firm: replaced


# ---------------------------------------------------------------- R1: inbound = busy, registration optional
def _render(tmp_path, secrets: str) -> str:
    tpl, out = tmp_path / "tpl", tmp_path / "out"
    tpl.mkdir()
    out.mkdir()
    (tpl / "pjsip.conf.tmpl").write_text((ROOT / "deploy/voice/asterisk/pjsip.conf.tmpl").read_text())
    (tmp_path / "secrets.env").write_text(secrets)
    script_ = (ROOT / "deploy/voice/asterisk/entrypoint.sh").read_text()
    script_ = (script_.replace("/run/constfix/secrets.env", str(tmp_path / "secrets.env"))
               .replace("/etc/asterisk-templates/*.conf.tmpl", str(tpl) + "/*.conf.tmpl")
               .replace('out="/etc/asterisk/', f'out="{out}/')
               .replace("for f in /etc/asterisk-templates/*.conf; do cp \"$f\" /etc/asterisk/; done", "")
               .replace("exec asterisk -f -U asterisk -G asterisk 2>/dev/null || exec asterisk -f", "exit 0"))
    (tmp_path / "run.sh").write_text(script_)
    r = subprocess.run(["sh", str(tmp_path / "run.sh")], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return (out / "pjsip.conf").read_text()


KEYS = ("SIP_SERVER=sip.telnyx.com\nSIP_USER=constfixtrial\nSIP_PASSWORD=pw&1\nSIP_CALLER_ID=+12025550123\n"
        "ASTERISK_ARI_PASSWORD=x\n")


def test_inbound_calls_are_refused_as_busy_never_603():
    ext = (ROOT / "deploy/voice/asterisk/extensions.conf").read_text()
    inbound = ext.split("[constfix-in]", 1)[1].split("\n[", 1)[0]
    rules = [ln for ln in inbound.splitlines() if ln.startswith("exten")]
    # LOOPBACK 17 Dec: every inbound call goes through constfix-in-check, where anything but Sarah's own expected robot
    # test call (from our own number) ends at Hangup(17) - 486 Busy: other phones keep ringing
    assert rules and all(ln.endswith(",1,Goto(constfix-in-check,s,1)") for ln in rules)
    assert {ln.split(",")[0] for ln in rules} == {"exten => _X.", "exten => _+X.", "exten => s"}
    check = ext.split("[constfix-in-check]", 1)[1].split("\n[", 1)[0]
    assert "n(busy),Hangup(17)" in check
    for part in (inbound, check):
        assert "Answer" not in part and "603" not in part.replace("never 603", "")


def test_the_registration_is_kept_by_default_and_left_out_on_no(tmp_path):
    for i, extra in enumerate(("", "SIP_REGISTER=yes\n")):
        (tmp_path / f"on{i}").mkdir()
        on = _render(tmp_path / f"on{i}", KEYS + extra)
        assert "type=registration" in on and "type=endpoint" in on
    for v in ("no", "NO"):
        d = tmp_path / f"off{v}"
        d.mkdir()
        off = _render(d, KEYS + f"SIP_REGISTER={v}\n")
        assert "type=registration" not in off and "server_uri" not in off and "REG-" not in off
        assert "type=endpoint" in off and "type=auth" in off and "type=aor" in off   # outbound calls still work
        assert "outbound_auth=switchboard-auth" in off and "context=constfix-in" in off
    f ={x[0]: x for x in settings_page.FIELDS}
    assert f["SIP_REGISTER"][3] == "choice:|yes|no" and "busy" in f["SIP_REGISTER"][2]


# ---------------------------------------------------------------- R2: test-only = Ray's own phone only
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


LIST = ("Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Jane,yes\n"
        "07700 900123,Block management,Birch Block Services Ltd,Sam,yes\n")


def test_test_only_calls_only_the_settings_phone_never_a_firm_row_tapped_test(ctx, monkeypatch):
    monkeypatch.delenv("VOICE_TEST_NUMBER", raising=False)
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    oak = ctx.db.one("SELECT * FROM call_consent WHERE company='Oak Ltd'")
    consent.mark(ctx, oak["id"], "test", True)                                    # a mistaken 'test' tap
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=5)               # test_only: as in git (True)
    ctx.now = lambda: datetime(2027, 1, 9, 21, 0, tzinfo=UK)                     # Saturday night: tests may run
    line = FakeLine()
    oak = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (oak["id"],))
    assert calls.why_not(ctx, oak, True, ctx.now().date()) == \
        "test-only mode: only your own test phone (Settings), not a firm's row"
    assert calls.test_call_now(ctx, transport=line) == {
        "placed": 0, "why": "nobody to call now (test-only mode: only your own phone from the Settings page is called)"}
    assert line.calls == []                                                       # the firm was not rung
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995 555 12 34 56")                 # Ray's own phone, Settings
    assert calls.test_call_now(ctx, transport=line)["placed"] == 1 and line.calls == ["+995555123456"]
    # Ray's phone is also a row on the list (a mobile): the Settings number is still his test phone
    ctx.db.execute("UPDATE voice_calls SET state='done', outcome='talked'")
    monkeypatch.setenv("VOICE_TEST_NUMBER", "07700 900123")
    assert calls.test_call_now(ctx, transport=line)["placed"] == 1 and line.calls[-1] == "+447700900123"
    # the lead flips test_only off: a firm row tapped 'test' is a test call again
    ctx.db.execute("UPDATE voice_calls SET state='done', outcome='talked'")
    ctx.limits = _Lim(ctx.limits.base, enabled=True, monthly_cap_gbp=5, test_only=False)
    assert calls.why_not(ctx, oak, True, ctx.now().date()) is None
