"""B4 17 Dec (Ray 01:06 Tbilisi): the AI-calls line and voice keys can be saved from the Mini App's Settings tab (Ray
can't reach the localhost settings page from his phone). Owner-only (Telegram's signed initData, checked by the
dashboard and again by the bot with its internal token), written like settings_page.py (secrets.env, 600, atomic), a
saved value is never sent back, never logged, never in an event."""
import json
import logging
import os
import stat
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from leadbot import app_api, settings_page
from leadbot.assist import server as asrv
from leadbot.webapp import auth, server
from leadbot.webapp.page import JS

TOKEN = "123456789:AAFakeTokenForTestsOnly_abcdefghijklmnop"
OWNER = 777000111
SECRET_VALUES = {"SIP_SERVER": "sip.fakeprovider.example", "SIP_USER": "constfixtrialuser",
                 "SIP_PASSWORD": "Pw&|x/y\\z;Q9-long", "SIP_CALLER_ID": "+1 202 555 0123", "ELEVENLABS_API_KEY": "sk_el_FAKE_0123456789abcdefABCDEF",
                 "CARTESIA_API_KEY": "sk_car_FAKE_9876543210", "DEEPGRAM_API_KEY": "dg_FAKE_abcdef0123456789",
                 "ASTERISK_ARI_PASSWORD": "ari-FAKE-long-random-text-0001", "VOICE_TEST_NUMBER": "+995 555 12 34 56"}
NEVER_BACK = list(SECRET_VALUES.values()) + ["5551234", "2025550123", "fakeprovider"]


def init_data(user_id=OWNER, age=60):
    fields = {"auth_date": str(int(time.time()) - age), "query_id": "AAH1",
              "user": json.dumps({"id": user_id, "first_name": "Ray"}, separators=(",", ":"))}
    return auth.sign(fields, TOKEN)


def raw_call(url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


@pytest.fixture
def api(ctx):
    ctx.settings.telegram_token = TOKEN
    ctx.db.kv_set("telegram_owner_id", str(OWNER))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), asrv.make_handler(ctx, mgr=object()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def web(api, ctx, monkeypatch):
    (ctx.settings.data_dir / "secrets.env").write_text(f"TELEGRAM_TOKEN={TOKEN}\nDRY_RUN=1\nLLM_KEY=keep-me\n")
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("ASSIST_URL", api)
    cfg = server.Config(ctx.settings.data_dir, ctx.settings.limits_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cfg))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def ray():
    return {"X-Telegram-Init-Data": init_data()}


def secrets_of(ctx):
    return settings_page.read_secrets(ctx.settings.data_dir / "secrets.env")


def test_a_saved_secret_is_never_sent_back_and_the_file_is_600(web, ctx, caplog):
    caplog.set_level(logging.DEBUG)
    sp = ctx.settings.data_dir / "secrets.env"
    os.utime(sp, (time.time() - 3600, time.time() - 3600))
    before = sp.stat().st_mtime
    code, text = raw_call(web + "/api/app/voice/keys", ray(), {"values": {**SECRET_VALUES, "SIP_TRANSPORT": "TCP"}})
    assert code == 200, text
    got = secrets_of(ctx)
    for k, v in SECRET_VALUES.items():
        assert got[k] == v, k                                                 # stored verbatim
    assert got["SIP_TRANSPORT"] == "tcp"
    assert got["TELEGRAM_TOKEN"] == TOKEN and got["LLM_KEY"] == "keep-me"     # the other keys kept
    assert stat.S_IMODE(sp.stat().st_mode) == 0o600
    assert sp.stat().st_mtime > before        # the restart signal: the bot (main loop) and the updater watch this
    assert not [p for p in sp.parent.iterdir() if p.name.endswith(".tmp")]
    code2, view = raw_call(web + "/api/app/voice", ray())
    assert code2 == 200
    for body in (text, view):
        for v in NEVER_BACK:
            assert v not in body, v                                           # never echoed to the phone
    keys = {k["key"]: k for k in json.loads(view)["keys"]}
    assert all(keys[k]["set"] for k in SECRET_VALUES)
    assert keys["SIP_CALLER_ID"]["ends"] == "123" and keys["VOICE_TEST_NUMBER"]["ends"] == "456"
    assert keys["SIP_TRANSPORT"]["value"] == "tcp" and keys["SIP_TRANSPORT"]["choices"] == ["udp", "tcp"]
    assert not any("value" in k for k in keys.values() if k["input"] != "choice")
    assert {keys[k]["input"] for k in ("SIP_PASSWORD", "SIP_USER", "ELEVENLABS_API_KEY", "ASTERISK_ARI_PASSWORD")} \
        == {"password"}
    ev = ctx.db.all("SELECT type, data FROM events WHERE type='voice_keys_saved'")
    assert len(ev) == 1 and "SIP_PASSWORD" in ev[0]["data"]
    everything = " ".join(str(e["data"]) for e in ctx.db.all("SELECT data FROM events")) + caplog.text
    for v in NEVER_BACK:
        assert v not in everything, v                                         # never logged, never in an event


@pytest.mark.parametrize("who", ["stranger", "no_telegram", "expired", "bad_hash", "no_internal_token"])
def test_only_ray_can_save_keys(web, api, ctx, who):
    before = (ctx.settings.data_dir / "secrets.env").read_text()
    body = {"values": {"SIP_PASSWORD": "attacker-pw"}}
    if who == "no_internal_token":                                            # straight at the bot's API
        code, _ = raw_call(api + "/app/voice/keys", {"X-Telegram-Init-Data": init_data()}, body)
    else:
        hdr = {"stranger": {"X-Telegram-Init-Data": init_data(42)}, "no_telegram": {},
               "expired": {"X-Telegram-Init-Data": init_data(age=2 * 24 * 3600)},
               "bad_hash": {"X-Telegram-Init-Data": init_data()[:-4] + "0000"}}[who]
        code, _ = raw_call(web + "/api/app/voice/keys", hdr, body)
        code2, _ = raw_call(api + "/app/voice/keys", {"X-Assist-Token": asrv.internal_token(TOKEN), **hdr}, body)
        assert code2 == 403                                                   # the bot checks again by itself
    assert code == 403
    assert (ctx.settings.data_dir / "secrets.env").read_text() == before
    code, view = raw_call(web + "/api/app/voice", {"X-Telegram-Init-Data": init_data(42)})
    assert code == 403 and "keys" not in view


@pytest.mark.parametrize("values,err", [
    ({"SIP_TRANSPORT": "sctp"}, "choose udp or tcp"),
    ({"SIP_CALLER_ID": "020 8144 8113"}, "never used"),
    ({"SIP_CALLER_ID": "+44 (0)20 8144 8113"}, "never used"),
    ({"SIP_CALLER_ID": "Ray's number"}, "country code"),
    ({"VOICE_TEST_NUMBER": "555 12 34"}, "country code"),
    ({"SIP_SERVER": "sip.telnyx.com\n[evil]"}, "line break"),
    ({"SIP_SERVER": "https://sip.telnyx.com/x"}, "server name only"),
    ({"SIP_PASSWORD": "a\rb"}, "line break"),
    ({"ELEVENLABS_API_KEY": "x" * 301}, "too long"),
    ({"SIP_PASSWORD": ""}, "Nothing to save"),
])
def test_values_are_checked_on_the_server(web, ctx, values, err):
    before = (ctx.settings.data_dir / "secrets.env").read_text()
    code, text = raw_call(web + "/api/app/voice/keys", ray(), {"values": values})
    assert code == 400 and err in json.loads(text)["error"], text
    assert (ctx.settings.data_dir / "secrets.env").read_text() == before


@pytest.mark.parametrize("values", [{"TELEGRAM_TOKEN": "x"}, {"LLM_PROVIDER": "openai"}, {"OUTREACH_1_PASSWORD": "x"},
                                    {"DRY_RUN": "0"}, {"SIP_PASSWORD": 123}])
def test_only_the_ai_calls_keys_can_be_written_from_the_app(web, ctx, values):
    before = (ctx.settings.data_dir / "secrets.env").read_text()
    code, _ = raw_call(web + "/api/app/voice/keys", ray(), {"values": values})
    assert code == 400
    assert (ctx.settings.data_dir / "secrets.env").read_text() == before
    code, _ = raw_call(web + "/api/app/voice/keys", ray(), {"values": {}, "generate": ["TELEGRAM_TOKEN"]})
    assert code == 400


def test_an_empty_box_keeps_the_saved_value_and_the_phone_box_password_can_be_made(web, ctx):
    assert raw_call(web + "/api/app/voice/keys", ray(), {"values": {"SIP_PASSWORD": "first"}})[0] == 200
    code, text = raw_call(web + "/api/app/voice/keys", ray(),
                          {"values": {"SIP_PASSWORD": "", "SIP_USER": "u1"}, "generate": ["ASTERISK_ARI_PASSWORD"]})
    assert code == 200
    got = secrets_of(ctx)
    assert got["SIP_PASSWORD"] == "first" and got["SIP_USER"] == "u1"
    assert len(got["ASTERISK_ARI_PASSWORD"]) == 32 and got["ASTERISK_ARI_PASSWORD"] not in text
    sp = ctx.settings.data_dir / "secrets.env"
    os.utime(sp, (1, 1))
    code, text = raw_call(web + "/api/app/voice/keys", ray(), {"values": {"SIP_USER": "u1"}})
    assert code == 200 and "No change" in json.loads(text)["text"] and sp.stat().st_mtime == 1   # no needless restart


def test_the_localhost_settings_page_still_writes_the_same_file(tmp_path):
    p = tmp_path / "secrets.env"
    settings_page.write_secrets({"SIP_USER": "a", "EMPTY": ""}, p)
    assert settings_page.read_secrets(p) == {"SIP_USER": "a"} and stat.S_IMODE(p.stat().st_mode) == 0o600
    assert settings_page.SECRETS.name == "secrets.env" and "SIP_PASSWORD" in {f[0] for f in settings_page.FIELDS}
    assert [f.name for f in tmp_path.iterdir()] == ["secrets.env"]


def test_the_app_page_never_shows_a_saved_key():
    assert "voice/keys" in app_api.POST_OPS and "function vKeys()" in JS
    i = JS.index("function vKeys()")
    card = JS[i:JS.index("function vVoice()")]
    assert 'autocomplete="off"' in card and 'type="${k.input === "password" ? "password" : "text"}"' in card
    assert "KDRAFT[k.key]" in card and "k.value" in card                  # only typed text / a udp-tcp choice
    assert "set ✓" in card and "not set" in card


# ------------------------------------------------------------------ AI KEY 22 Dec: the AI key from the app (write-only)
AI = "sk-ant-api03-" + "FAKE_0123456789-abcdef" * 4


def test_the_ai_key_is_saved_and_never_comes_back(web, ctx, caplog):
    caplog.set_level(logging.DEBUG)
    path = ctx.settings.data_dir / "secrets.env"
    code, txt = raw_call(web + "/api/app/voice/keys", ray(), {"values": {"LLM_KEY": f"  {AI} "}, "generate": []})
    got = settings_page.read_secrets(path)
    assert code == 200 and got["LLM_KEY"] == AI and got["TELEGRAM_TOKEN"] == TOKEN
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    code2, view = raw_call(web + "/api/app/voice", ray())
    item = next(k for k in json.loads(view)["keys"] if k["key"] == "LLM_KEY")
    assert code2 == 200 and item["set"] is True and item["input"] == "password" and "value" not in item
    events = " ".join(str(dict(r)) for r in ctx.db.all("SELECT * FROM events"))
    assert not any(AI in x for x in (txt, view, caplog.text, events))


@pytest.mark.parametrize("bad", ["sk-ant-", "hello", "sk-proj-0123456789012345678901234567", AI + " " + AI, "x" * 90])
def test_a_half_copied_ai_key_is_refused_and_the_saved_one_stays(web, ctx, bad):
    code, txt = raw_call(web + "/api/app/voice/keys", ray(), {"values": {"LLM_KEY": bad}, "generate": []})
    assert code == 400 and "Copy it again" in txt and bad not in txt.replace("sk-ant-. Copy", "") or bad == "sk-ant-"
    assert settings_page.read_secrets(ctx.settings.data_dir / "secrets.env")["LLM_KEY"] == "keep-me"


def test_only_the_owner_can_save_the_ai_key(web, ctx):
    code, _ = raw_call(web + "/api/app/voice/keys", {"X-Telegram-Init-Data": init_data(user_id=5)},
                       {"values": {"LLM_KEY": AI}, "generate": []})
    assert code in (401, 403)
    assert settings_page.read_secrets(ctx.settings.data_dir / "secrets.env")["LLM_KEY"] == "keep-me"
