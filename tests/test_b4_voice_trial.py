"""B4 16 Dec (lead): Ray tests Sarah on a trial SIP line (Telnyx credential connection; Plivo as fallback) while his
switchboard's SIP server is pending. Provider-agnostic SIP (any registrar, digest auth, UDP or TCP, any caller ID),
Ray's own phone (any country) as the test number from the Settings page, test-only mode (voice.test_only: only test
numbers, even with voice.enabled + a cap, until the lead flips it), and a natural hosted voice when Ray saved its key
(Cartesia / ElevenLabs / Deepgram), else Piper. Fakes only: nothing leaves the machine."""
import json
import subprocess
from pathlib import Path

import pytest

from leadbot import settings_page
from leadbot.limits import Limits, thaw
from leadbot.voice import calls, consent, naturalness as N, transports

ROOT = Path(__file__).resolve().parents[1]
LIVE = Limits(ROOT / "config" / "limits.yaml")


def render(tmp_path, secrets: str) -> str:
    """Run deploy/voice/asterisk/entrypoint.sh's rendering on the PJSIP template (paths moved into tmp_path)."""
    tpl, out = tmp_path / "tpl", tmp_path / "out"
    tpl.mkdir()
    out.mkdir()
    (tpl / "pjsip.conf.tmpl").write_text((ROOT / "deploy/voice/asterisk/pjsip.conf.tmpl").read_text())
    (tmp_path / "secrets.env").write_text(secrets)
    script = (ROOT / "deploy/voice/asterisk/entrypoint.sh").read_text()
    script = (script.replace("/run/constfix/secrets.env", str(tmp_path / "secrets.env"))
              .replace("/etc/asterisk-templates/*.conf.tmpl", str(tpl) + "/*.conf.tmpl")
              .replace('out="/etc/asterisk/', f'out="{out}/')
              .replace("for f in /etc/asterisk-templates/*.conf; do cp \"$f\" /etc/asterisk/; done", "")
              .replace("exec asterisk -f -U asterisk -G asterisk 2>/dev/null || exec asterisk -f", "exit 0")
              .replace("sleep 3600; ", ""))
    (tmp_path / "run.sh").write_text(script)
    r = subprocess.run(["sh", str(tmp_path / "run.sh")], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return (out / "pjsip.conf").read_text()


TELNYX = ("SIP_SERVER=sip.telnyx.com\nSIP_USER=constfixtrial\nSIP_PASSWORD=Ab&c|d\\e/f\nSIP_CALLER_ID=+12025550123\n"
          "ASTERISK_ARI_PASSWORD=x&y\n")


def test_a_telnyx_credential_connection_over_tcp_renders(tmp_path):
    conf = render(tmp_path, TELNYX + "SIP_TRANSPORT=TCP\n")
    assert "server_uri=sip:sip.telnyx.com;transport=tcp" in conf
    assert "client_uri=sip:constfixtrial@sip.telnyx.com;transport=tcp" in conf
    assert "contact=sip:sip.telnyx.com;transport=tcp" in conf
    assert conf.count("transport=transport-tcp") == 2                     # registration + endpoint
    assert "password=Ab&c|d\\e/f" in conf                                  # special characters survive
    assert "callerid=<+12025550123>" in conf and "from_domain=sip.telnyx.com" in conf
    assert "@SIP_" not in conf


def test_udp_is_the_default_and_a_uk_switchboard_still_renders(tmp_path):
    conf = render(tmp_path, TELNYX.replace("sip.telnyx.com", "sip.provider.co.uk"))
    assert "transport=transport-udp" in conf and ";transport=tcp" not in conf
    assert "server_uri=sip:sip.provider.co.uk\n" in conf


def test_dial_formats():
    assert transports.dial_string("+995555123456") == "+995555123456"            # Telnyx / most trunks: E.164
    assert transports.dial_string("+442079460000", "national") == "02079460000"  # some UK switchboards
    assert transports.dial_string("+995555123456", "national") == "+995555123456"  # national only for UK numbers
    assert transports.dial_string("+442079460000", "intl00") == "00442079460000"


@pytest.mark.parametrize("raw,want", [("+995 555 12 34 56", "+995555123456"), ("00995555123456", "+995555123456"),
                                      ("07700 900123", "+447700900123"), ("+1 202 555 0123", "+12025550123"),
                                      ("+44 20 8144 8113", "+442081448113"), ("995555123456", None), ("", None)])
def test_rays_test_phone_any_country(raw, want):
    assert consent.norm_any_number(raw) == want
    assert consent.norm_number("+995555123456") is None                    # firms on the list stay UK numbers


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


LIST = "Number,What they do,Company,Who to call,consent\n020 7946 0000,Block management,Oak Ltd,Jane,yes\n"


def test_test_only_mode_calls_only_rays_phone(ctx, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    assert LIVE.get("voice", "test_only") is True                          # in git: test numbers only
    consent.import_rows(ctx, consent.rows_from_upload("l.csv", LIST.encode()))
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995 555 12 34 56")
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=5)
    ctx.now = lambda: datetime(2027, 1, 6, 10, 0, tzinfo=ZoneInfo("Europe/London"))    # a call day, in the window
    line = FakeLine()
    assert calls.run(ctx, transport=line) == {"placed": 0, "why": "test-only mode (limits voice.test_only): only the "
                                                                  "numbers marked 'test' are called"}
    res = calls.test_call_now(ctx, transport=line)
    assert res["placed"] == 1 and line.calls == ["+995555123456"]           # Ray's phone (a Telnyx-verified number)
    r = ctx.db.one("SELECT * FROM call_consent WHERE number='+995555123456'")
    assert r["test"] == 1 and r["line"] == "test" and r["company"] == "Ray (test phone)"
    assert ctx.db.scalar("SELECT test FROM voice_calls") == 1
    dump = " ".join(e["data"] or "" for e in ctx.db.all("SELECT data FROM events"))
    assert "995555" not in dump and "7946" not in dump                     # never a number in an event
    # the lead flips test_only: firms may be called - and Ray's phone is never one of them
    ctx.db.execute("UPDATE voice_calls SET state='done', outcome='talked'")
    ctx.limits = _Lim(ctx.limits.base, enabled=True, monthly_cap_gbp=5, test_only=False)
    assert calls.why_not(ctx, r, False, ctx.now().date()) == "Ray's own test phone: test calls only"
    assert [x["company"] for x in calls.eligible(ctx, False, ctx.now().date())] == ["Oak Ltd"]


def test_test_calls_need_the_switch_and_a_budget(ctx, monkeypatch):
    monkeypatch.setenv("VOICE_TEST_NUMBER", "+995555123456")
    assert calls.test_call_now(ctx, transport=FakeLine())["why"] == "voice calls are OFF (limits voice.enabled)"
    ctx.limits = _Lim(ctx.limits, enabled=True, monthly_cap_gbp=0)
    assert "£0" in calls.test_call_now(ctx, transport=FakeLine())["why"]


def test_a_natural_hosted_voice_when_its_key_is_saved_else_piper():
    c = thaw(LIVE.get("voice"))
    assert N.tts_choice(c, {})["provider"] == "piper"                      # no key: the built-in voice
    assert N.tts_choice(c, {"DEEPGRAM_API_KEY": "k", "ELEVENLABS_API_KEY": "k"}) == {
        "provider": "elevenlabs", "voice": c["elevenlabs_voice"], "key_env": "ELEVENLABS_API_KEY"}
    assert N.tts_choice(c, {"CARTESIA_API_KEY": "k"})["voice"] == c["cartesia_voice"]
    assert N.tts_choice({**c, "tts_provider": "deepgram"}, {"CARTESIA_API_KEY": "k", "DEEPGRAM_API_KEY": "k"})[
        "provider"] == "deepgram"
    assert N.tts_choice({**c, "tts_provider": "piper"}, {"CARTESIA_API_KEY": "k"})["provider"] == "piper"
    src = (ROOT / "leadbot/voice/agent.py").read_text()
    assert "CartesiaTTSService" in src and "ElevenLabsTTSService" in src and "DeepgramTTSService" in src
    assert "cartesia,elevenlabs,deepgram" in (ROOT / "deploy/voice/Dockerfile.agent").read_text()


def test_settings_page_has_the_trial_fields():
    f = {x[0]: x for x in settings_page.FIELDS}
    for k in ("CARTESIA_API_KEY", "ELEVENLABS_API_KEY", "DEEPGRAM_API_KEY", "SIP_PASSWORD"):
        assert f[k][3] == "secret", k                                      # never shown back
    assert f["SIP_TRANSPORT"][3] == "choice:|udp|tcp" and "sip.telnyx.com" in f["SIP_SERVER"][2]
    assert "VOICE_TEST_NUMBER" in f and "+" in f["VOICE_TEST_NUMBER"][2]
    assert json.dumps(settings_page.FIELDS).count("2081448113") == 0


# TC1 17 Dec: Ray's first test call (Telnyx) never rang. From's user was the SIP username, which Telnyx shows as the
# caller ID (403 D35); the caller ID could also carry spaces from the Settings page.
def test_telnyx_from_user_is_the_caller_id_in_e164(tmp_path):
    conf = render(tmp_path, TELNYX.replace("SIP_CALLER_ID=+12025550123", "SIP_CALLER_ID=+44 20 3290 8568"))
    assert "from_user=+442032908568" in conf and "callerid=<+442032908568>" in conf
    assert "from_user=constfixtrial" not in conf
    assert "client_uri=sip:constfixtrial@sip.telnyx.com" in conf            # the login still registers the line


def test_a_switchboard_can_keep_its_login_in_from(tmp_path):
    conf = render(tmp_path, TELNYX + "SIP_FROM_USER=username\n")
    assert "from_user=constfixtrial" in conf


@pytest.mark.parametrize("raw,want", [("+44 20 3290 8568", "+442032908568"), ("0044 20 3290 8568", "+442032908568"),
                                      ("020 3290 8568", "+442032908568"), ("+1 (202) 555-0123", "+12025550123")])
def test_caller_id_is_sent_as_e164(tmp_path, raw, want):
    assert transports.e164_caller(raw) == want
    conf = render(tmp_path, TELNYX.replace("SIP_CALLER_ID=+12025550123", f"SIP_CALLER_ID={raw}"))
    assert f"callerid=<{want}>" in conf and f"from_user={want}" in conf


def test_ari_originate_sends_the_e164_caller_id(monkeypatch):
    monkeypatch.setenv("SIP_CALLER_ID", "+44 20 3290 8568")
    monkeypatch.setenv("ASTERISK_ARI_PASSWORD", "x")
    seen = {}

    class R:
        status_code = 200

        def json(self):
            return {"id": "c1"}

    class H:
        def post(self, url, params=None, **k):
            seen.update(params)
            return R()
    assert transports.ari_originate("+447700900123", "tok", http=H()) == "c1"
    assert seen["callerId"] == "+442032908568"


def test_sulkhans_phone_may_be_the_test_phone_but_never_a_caller_id_or_a_firm():
    """Ray 17 Dec 12:57: 020 8144 8113 (Sulkhan's phone) as the TEST phone only."""
    assert consent.norm_any_number("020 8144 8113") == "+442081448113"
    assert "2081448113" in transports.NEVER_CALLER_ID
