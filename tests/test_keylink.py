"""AI KEY LINK 22 Dec: the one-time page where Ray pastes the AI key (leadbot/keylink.py)."""
import hashlib
import logging
import os
import stat
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from test_b4_app_voice_keys import TOKEN, api, raw_call, web  # noqa: F401 - the two servers

from leadbot import keylink, settings_page

CODE = "t3st-link-code_0123456789abcdefghijklmnopq"
AI = "sk-ant-api03-" + "FAKE_0123456789-abcdef" * 4


@pytest.fixture(autouse=True)
def link(monkeypatch):
    monkeypatch.setattr(keylink, "LINK_SHA256", hashlib.sha256(CODE.encode()).hexdigest())
    monkeypatch.setattr(keylink, "EXPIRES", datetime.now(timezone.utc) + timedelta(hours=1))


def page(url, value=None):
    data = urllib.parse.urlencode({"k": value}).encode() if value is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=20) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace"), e.headers


def saved(ctx):
    return settings_page.read_secrets(ctx.settings.data_dir / "secrets.env")


def test_paste_once_and_it_is_saved_and_never_seen_again(web, ctx, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    code, txt, head = page(f"{web}/key/{CODE}")
    assert code == 200 and "type=password" in txt and "keep-me" not in txt
    assert head["Cache-Control"] == "no-store" and "script" not in head["Content-Security-Policy"]
    code, done, _ = page(f"{web}/key/{CODE}", f" {AI}\n")
    path = ctx.settings.data_dir / "secrets.env"
    assert code == 200 and "Saved" in done and saved(ctx)["LLM_KEY"] == AI and saved(ctx)["TELEGRAM_TOKEN"] == TOKEN
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    events = " ".join(str(dict(r)) for r in ctx.db.all("SELECT * FROM events"))
    assert not any(AI in x or CODE in x for x in (caplog.text, events)) and AI not in done
    code, again, _ = page(f"{web}/key/{CODE}", AI.replace("FAKE", "EVIL"))        # the link works once
    assert code == 404 and "used" in again and saved(ctx)["LLM_KEY"] == AI


@pytest.mark.parametrize("bad", ["", "hello", "sk-ant-", AI + " " + AI, "sk-proj-0123456789012345678901234567"])
def test_a_wrong_or_half_key_is_refused_and_the_link_still_works(web, ctx, bad):  # noqa: F811
    code, txt, _ = page(f"{web}/key/{CODE}", bad)
    assert code == 400 and "type=password" in txt and saved(ctx)["LLM_KEY"] == "keep-me"
    assert page(f"{web}/key/{CODE}", AI)[0] == 200 and saved(ctx)["LLM_KEY"] == AI


@pytest.mark.parametrize("path", ["/key/", "/key/short", f"/key/{CODE}x", f"/key/{CODE[:-1]}", f"/key/{CODE}/x", "/key/" + "a" * 43])
def test_any_other_address_is_a_missing_page(web, ctx, path):  # noqa: F811
    assert page(web + path)[0] == 404 and page(web + path, AI)[0] == 404 and saved(ctx)["LLM_KEY"] == "keep-me"


def test_it_runs_out_and_an_empty_hash_opens_nothing(web, ctx, monkeypatch):  # noqa: F811
    monkeypatch.setattr(keylink, "EXPIRES", datetime.now(timezone.utc) - timedelta(seconds=1))
    assert page(f"{web}/key/{CODE}")[0] == 404 and page(f"{web}/key/{CODE}", AI)[0] == 404
    monkeypatch.setattr(keylink, "EXPIRES", datetime.now(timezone.utc) + timedelta(hours=1))
    monkeypatch.setattr(keylink, "LINK_SHA256", "")
    assert page(f"{web}/key/{CODE}")[0] == 404 and saved(ctx)["LLM_KEY"] == "keep-me"


def test_the_bot_itself_takes_it_only_from_the_dashboard(api, ctx):  # noqa: F811
    code, _ = raw_call(api + "/app/keylink", {}, {"code": CODE, "value": AI})
    assert code == 403 and saved(ctx).get("LLM_KEY") != AI if (ctx.settings.data_dir / "secrets.env").exists() else code == 403


def test_a_page_too_big_or_another_method_is_refused(web, ctx):  # noqa: F811
    assert page(f"{web}/key/{CODE}", "x" * 5000)[0] == 413
    req = urllib.request.Request(f"{web}/key/{CODE}", data=b"k=1", method="PUT")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=20)
    assert e.value.code == 405 and saved(ctx)["LLM_KEY"] == "keep-me"
