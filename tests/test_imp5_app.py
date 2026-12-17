"""IMP5 (Ray 16 Dec 03:36: "keep everything over to the web app"): the Telegram chat is a launcher, notifications are
one short line + an Open button (full text in the app's Messages), and the app has Settings (whitelisted, validated,
audited, undoable), Reports, Quotes and a Reply kit page."""
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

import httpx
import pytest

from leadbot import app_api, appsettings, notify
from leadbot import main as M
from leadbot.assist import server as asrv
from leadbot.context import UK
from leadbot.telegram_bot import TelegramBot, TelegramNotifier
from leadbot.webapp import app_view, auth, server
from leadbot.webapp.page import JS

TOKEN = "123456789:AAFakeTokenForTestsOnly_abcdefghijklmnop"
OWNER = 777000111
APP = "https://srv2272028.hstgr.cloud/"


def init_data(user_id=OWNER):
    fields = {"auth_date": str(int(time.time()) - 60), "query_id": "AAH1",
              "user": json.dumps({"id": user_id, "first_name": "Ray"}, separators=(",", ":"))}
    return auth.sign(fields, TOKEN)


def call(url, headers=None, body=None, method=None):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except ValueError:
            return e.code, {"raw": raw.decode(errors="replace")}


@pytest.fixture
def api(ctx):
    ctx.settings.telegram_token = TOKEN
    ctx.db.kv_set("telegram_owner_id", str(OWNER))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), asrv.make_handler(ctx, mgr=object()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


GOOD = {"X-Assist-Token": asrv.internal_token(TOKEN), "X-Telegram-Init-Data": ""}


def good():
    return {**GOOD, "X-Telegram-Init-Data": init_data()}


@pytest.fixture
def web(api, ctx, monkeypatch):
    (ctx.settings.data_dir / "secrets.env").write_text(f"TELEGRAM_TOKEN={TOKEN}\nDRY_RUN=1\n")
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.setenv("ASSIST_URL", api)
    cfg = server.Config(ctx.settings.data_dir, ctx.settings.limits_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cfg))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", cfg
    srv.shutdown()


def tg_bot(ctx, ok=True):
    posts = []

    def handler(req):
        if req.url.path.endswith(("/sendMessage", "/sendDocument")):
            posts.append(json.loads(req.content) if req.url.path.endswith("/sendMessage") else {"document": True})
        return httpx.Response(200 if ok else 400, json={"ok": ok, "result": []})
    n = TelegramNotifier("TESTTOKEN", ctx.db, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", str(OWNER))
    # TG-TIDY 17 Dec: these tests check IMP5's routing itself (every kind reaches the chat as one line + Open), which
    # is Settings -> Chat 'Everything'; the default 'Calm' (routine kinds app-only, merging) is tested in
    # tests/test_tgtidy_chat.py
    appsettings.set_value(ctx, "chat_mode", "everything", "test")
    return TelegramBot(ctx, n, claim_code="x"), posts


def msg(text, user=OWNER):
    return {"update_id": 1, "message": {"text": text, "from": {"id": user}, "chat": {"id": user}}}


# ------------------------------------------------------------------ (1) sign-in
def test_app_api_needs_telegram_owner_and_internal_token(api, web):
    base_web, _ = web
    assert call(api + "/app/settings", {"X-Assist-Token": GOOD["X-Assist-Token"]})[0] == 403          # no Telegram
    assert call(api + "/app/settings", {**GOOD, "X-Telegram-Init-Data": init_data(42)})[0] == 403     # not Ray
    assert call(api + "/app/settings", {"X-Telegram-Init-Data": init_data()})[0] == 403             # not the dashboard
    code, out = call(api + "/app/settings", good())
    assert code == 200 and out["groups"] and TOKEN not in json.dumps(out)
    assert call(api + "/app/settings/set", {**GOOD, "X-Telegram-Init-Data": init_data(42)},
                {"id": "forms_target", "value": 10})[0] == 403
    assert call(api + "/app/nope", good())[0] == 404
    # through the dashboard: checked there first, then again by the bot
    assert call(base_web + "/api/app/settings")[0] == 403
    assert call(base_web + "/api/app/settings", {"X-Telegram-Init-Data": init_data(42)})[0] == 403
    code, out = call(base_web + "/api/app/settings", {"X-Telegram-Init-Data": init_data()})
    assert code == 200 and any(g["name"] == "Forms" for g in out["groups"])
    assert call(base_web + "/api/app/inbox?m=1;drop", {"X-Telegram-Init-Data": init_data()})[0] == 400
    assert call(base_web + "/api/app/settings/set", {"X-Telegram-Init-Data": init_data()}, b"{" + b" " * 3000 + b"}")[0] == 413
    assert call(base_web + "/api/app/other", {"X-Telegram-Init-Data": init_data()})[0] == 404


# ------------------------------------------------------------------ (2) validation
def test_out_of_range_and_locked_values_are_refused(api, ctx):
    bad = [("forms_target", 5000), ("forms_target", -1), ("forms_target", "12abc"), ("forms_target", True),
           ("forms_target", 12.5), ("forms_attempts", 10), ("ai_cap", 1000), ("ai_cap", -5), ("ai_cap", "NaN"),
           ("repeat_set", "everything"), ("subject_test", 1), ("pause_forms", "maybe"),
           ("email_start", 999), ("never_solve_captcha", False), ("forms.never_solve_captcha", False),
           ("corporate_only", False), ("REPLIES_TO_LEADS", True), ("", 1)]
    for key, value in bad:
        code, out = call(api + "/app/settings/set", good(), {"id": key, "value": value})
        assert code == 400 and out["error"], (key, value)
    assert ctx.db.scalar("SELECT COUNT(*) FROM app_settings_log") == 0
    # the target can't go above the attempts ceiling
    code, out = call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 950})
    assert code == 400 and "ceiling" in out["error"]
    # rules are shown read-only, never as settings
    snap = appsettings.snapshot(ctx)
    ids = {it["id"] for g in snap["groups"] for it in g["items"]}
    assert not ids & {"never_solve_captcha", "corporate_only", "replies_to_leads"}
    assert len(snap["locked"]) >= 5 and all(r["on"] for r in snap["locked"])
    titles = " ".join(r["title"] for r in snap["locked"])
    assert "CAPTCHA" in titles and "evasion" in titles and "Corporate" in titles and "never replies" in titles


def test_rows_stored_outside_the_whitelist_never_reach_the_config(ctx):
    db = ctx.db
    for key, val in (("forms.never_solve_captcha", False), ("never_solve_captcha", False),
                     ("corporate_only", False), ("forms_target", 99999), ("ai_cap", "lots")):
        db.execute("INSERT INTO app_settings(key, value) VALUES (?, ?)", (key, json.dumps(val)))
    ctx.limits.refresh()
    assert ctx.limits.get("forms", "never_solve_captcha") is True
    assert ctx.limits.get("contact_rules", "corporate_only") is True
    assert ctx.limits.get("forms", "start_per_day") == ctx.limits.base("forms", "start_per_day")   # invalid: skipped
    assert ctx.limits.get("llm", "monthly_cap_usd") == ctx.limits.base("llm", "monthly_cap_usd")
    with pytest.raises(AttributeError):
        ctx.limits.x = 1


# ------------------------------------------------------------------ (3) applied to the running bot
@pytest.mark.email_live          # the 16 Dec email settings are live (conftest keeps older tests on the 15 Dec ones)
def test_override_applies_to_the_running_config_and_the_dashboard(api, web, ctx):
    from leadbot.forms.caps import forms_cap_today
    base_target = ctx.limits.base("forms", "start_per_day")
    code, out = call(api + "/app/settings/set", good(), {"id": "forms_target", "value": 420})
    assert code == 200 and out["changed"] and out["text"] == "420"
    assert ctx.limits.get("forms", "start_per_day") == 420 and ctx.limits.get("forms", "hard_cap_per_day") == 420
    assert ctx.limits.base("forms", "start_per_day") == base_target                     # the file is untouched
    assert forms_cap_today(ctx) == 420
    call(api + "/app/settings/set", good(), {"id": "ai_cap", "value": 35})
    assert ctx.llm.monthly_cap_usd == 35.0                                               # the AI cap is live
    call(api + "/app/settings/set", good(), {"id": "email_start", "value": 60})
    pw = ctx.limits.get("email", "sales_mailbox", "per_weekday")
    assert all(pw[d] == 60 for d in range(5)) and pw[5] == 0 and pw[6] == 0              # weekends stay off
    call(api + "/app/settings/set", good(), {"id": "repeat_set", "value": "pro"})
    assert ctx.limits.get("forms", "rotation_set") == "pro"
    # the dashboard (read-only database) shows the same values
    _, cfg = web
    cfg._ov_at = None
    assert cfg.limits["forms"]["start_per_day"] == 420 and cfg.limits["llm"]["monthly_cap_usd"] == 35.0
    # another process (the bot's other lanes) picks it up from the table within seconds
    other = type(ctx.limits)(ctx.settings.limits_path)
    other.attach_overlay(lambda: appsettings.rows(ctx.db), appsettings.apply, every_s=0)
    assert other.get("forms", "start_per_day") == 420


def test_member_switch_and_settings_that_arrive_later(ctx, monkeypatch):
    s = appsettings.REGISTRY["fixflo_to_email"]
    raw = {"email": {"portal_users_to_email": ["fixflo", "dwellant"]}}
    appsettings.apply(raw, [("fixflo_to_email", False)])
    assert raw["email"]["portal_users_to_email"] == ["dwellant"]
    raw = {"email": {"portal_users_to_email": []}}
    appsettings.apply(raw, [("fixflo_to_email", True), ("dwellant_to_email", True)])
    assert raw["email"]["portal_users_to_email"] == ["fixflo", "dwellant"]
    raw = {"forms": {}}                                         # an older config without the key: nothing added
    appsettings.apply(raw, [("fixflo_to_email", True), ("email_window_start", "09:00")])
    assert raw == {"forms": {}}
    # shown only when the config has the value (IMP4's email window etc.)
    has = lambda *k, default=None: default if k[:2] == ("email", "cold_window") else ctx.limits.base(*k, default=default)
    assert not appsettings.available(appsettings.REGISTRY["email_window_start"], has)
    assert appsettings.available(appsettings.REGISTRY["forms_target"], has)
    assert appsettings.validate(s, "on") is True


# ------------------------------------------------------------------ (4) audit and undo
def test_audit_log_and_instant_undo(api, ctx):
    base = ctx.limits.base("forms", "max_attempts_per_day")
    code, a = call(api + "/app/settings/set", good(), {"id": "forms_attempts", "value": 700})
    assert code == 200 and a["log_id"]
    code, b = call(api + "/app/settings/set", good(), {"id": "forms_attempts", "value": 650})
    row = ctx.db.one("SELECT * FROM app_settings_log WHERE id=?", (b["log_id"],))
    assert row["by"] == f"Ray ({OWNER})" and json.loads(row["old"]) == 700 and json.loads(row["new"]) == 650 and row["ts"]
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='app_setting'") == 2
    code, out = call(api + "/app/settings/undo", good(), {"log_id": a["log_id"]})       # not the latest: refused
    assert code == 400 and "changed again" in out["error"]
    code, out = call(api + "/app/settings/undo", good(), {"log_id": b["log_id"]})
    assert code == 200 and out["value"] == 700 and ctx.limits.get("forms", "max_attempts_per_day") == 700
    assert call(api + "/app/settings/undo", good(), {"log_id": b["log_id"]})[0] == 400     # only once
    code, out = call(api + "/app/settings/undo", good(), {"log_id": a["log_id"]})
    assert code == 200 and ctx.limits.get("forms", "max_attempts_per_day") == base       # back to the file's value
    assert ctx.db.one("SELECT value FROM app_settings WHERE key='forms_attempts'")["value"] is None
    # reset to the file's value, also logged and undoable
    call(api + "/app/settings/set", good(), {"id": "forms_attempts", "value": 600})
    code, out = call(api + "/app/settings/reset", good(), {"id": "forms_attempts"})
    assert code == 200 and out["value"] == base
    code, out = call(api + "/app/settings/undo", good(), {"log_id": out["log_id"]})
    assert code == 200 and ctx.limits.get("forms", "max_attempts_per_day") == 600
    snap = call(api + "/app/settings", good())[1]
    assert snap["log"][0]["label"] == "Attempts ceiling" and snap["log"][0]["can_undo"]
    assert any(l["undone"] for l in snap["log"])


def test_pause_switches_including_the_new_email_pause(api, ctx):
    ctx.now = lambda: datetime(2026, 12, 16, 10, 0, tzinfo=UK)
    send = next(j for j in M.jobs() if j.name == "send")
    forms = next(j for j in M.jobs() if j.name == "forms")
    code, out = call(api + "/app/settings/set", good(), {"id": "pause_emails", "value": True})
    assert code == 200 and out["text"] == "Paused" and ctx.emails_paused
    assert not send.due(ctx)
    from leadbot.outreach_mail.sender import send_due
    assert send_due(ctx)["reason"] == "cold emails paused"
    call(api + "/app/settings/set", good(), {"id": "pause_forms", "value": True})
    assert ctx.forms_paused and ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='forms_paused'") == 1
    lid = call(api + "/app/settings/set", good(), {"id": "pause_all", "value": True})[1]["log_id"]
    assert ctx.paused and not forms.due(ctx)
    assert call(api + "/app/settings/undo", good(), {"log_id": lid})[0] == 200 and not ctx.paused
    assert call(api + "/app/settings/reset", good(), {"id": "pause_all"})[0] == 400       # switches have no default


# ------------------------------------------------------------------ (5) notifications
def test_notifications_become_one_line_with_an_open_button(ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    long = "📊 Daily report\n" + "\n".join(f"line {i}" for i in range(80))
    ctx.notifier.send(long, kind="report")
    p = posts[-1]
    assert p["text"] == "📊 Daily report" and p["disable_notification"] is True                # routine: silent
    btn = p["reply_markup"]["inline_keyboard"][0][0]
    mid = ctx.db.scalar("SELECT MAX(id) FROM app_inbox")
    assert btn["text"] == "Open" and btn["web_app"]["url"] == f"{APP}?p=inbox&m={mid}"
    assert ctx.db.one("SELECT body FROM app_inbox WHERE id=?", (mid,))["body"] == long        # full text in the app
    # urgent: a person replied -> pings, keeps its buttons in the app
    ctx.notifier.alert("Interested reply from Acme Blocks: Jo\nPlease send your insurance", kind="reply",
                       buttons=[[("Interested", "outcome:1:interested")]])
    p = posts[-1]
    assert "disable_notification" not in p and p["text"].startswith("⚠️ Interested reply from Acme Blocks")
    assert len(p["reply_markup"]["inline_keyboard"]) == 1 and "callback_data" not in p["reply_markup"]["inline_keyboard"][0][0]
    it = notify.item(ctx.db, ctx.db.scalar("SELECT MAX(id) FROM app_inbox"))
    assert it["buttons"] == [["Interested", "outcome:1:interested"]] and it["kind"] == "reply"
    # deep links to the right page
    ctx.notifier.send("🧯 Form failures, last 24 h: 3 of 9 tries", kind="failures")
    assert posts[-1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == f"{APP}?p=reports&s=failures"
    ctx.notifier.send("🧩 4 CAPTCHA forms ready", kind="captcha")
    assert posts[-1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == f"{APP}assist"
    assert "disable_notification" not in posts[-1]
    ctx.notifier.send("<b>Acme &amp; Co</b>\n<pre>x</pre>", html=True, kind="byhand")
    assert posts[-1]["text"] == "Acme & Co" and "parse_mode" not in posts[-1]
    # Ray's choice in Settings: AI warnings ping, the pulse goes to the app only
    ctx.settings.telegram_token = TOKEN
    appsettings.set_value(ctx, "notify.ai", "ping", "Ray (1)")
    appsettings.set_value(ctx, "notify.pulse", "app", "Ray (1)")
    n = len(posts)
    ctx.notifier.send("⏱ 10:00 pulse", kind="pulse")
    assert len(posts) == n and ctx.db.scalar("SELECT mode FROM app_inbox ORDER BY id DESC LIMIT 1") == "app"
    ctx.notifier.send("⚠️ AI spend at 70%", kind="ai")
    assert "disable_notification" not in posts[-1]
    assert posts[-1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == f"{APP}?p=reports&s=ai"
    assert all(len(p["text"]) <= 120 for p in posts)


def test_without_an_app_address_or_when_refused_the_full_text_still_arrives(ctx, monkeypatch):
    monkeypatch.delenv("WEBAPP_URL", raising=False)
    bot, posts = tg_bot(ctx)
    ctx.notifier.send("line 1\nline 2", kind="report")
    assert posts[-1]["text"] == "line 1\nline 2" and "reply_markup" not in posts[-1]
    monkeypatch.setenv("WEBAPP_URL", "http://not-https.example/")                       # Telegram needs https
    ctx.notifier.send("line 3\nline 4", kind="report")
    assert posts[-1]["text"] == "line 3\nline 4"
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot2, posts2 = tg_bot(ctx, ok=False)                                                 # Telegram refuses
    ctx.notifier.send("line 5\nline 6", kind="report")
    assert [p["text"] for p in posts2] == ["line 5", "line 5\nline 6"]
    assert ctx.db.scalar("SELECT mode FROM app_inbox ORDER BY id DESC LIMIT 1") == "full"


def test_chat_is_a_launcher_and_commands_still_answer_in_full(ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    bot.handle_update(msg("hello, how many forms today?"))
    p = posts[-1]
    assert p["reply_markup"]["inline_keyboard"][0][0] == {"text": "Open ConstFix Leads", "web_app": {"url": APP}}
    assert len(posts) == 1 and len(p["text"]) < 120
    bot.handle_update(msg("/start"))
    assert posts[-1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "Open ConstFix Leads"
    n = ctx.db.scalar("SELECT COUNT(*) FROM app_inbox") or 0
    bot.handle_update(msg("/status"))                                     # a command: answered in full, as before
    assert "reply_markup" not in posts[-1] and len(posts[-1]["text"]) > 40
    assert (ctx.db.scalar("SELECT COUNT(*) FROM app_inbox") or 0) == n
    bot.handle_update(msg("/pause"))
    assert ctx.paused and "Paused" in posts[-1]["text"]
    bot.handle_update(msg("hi", user=999))                                # strangers: still nothing
    assert posts[-1]["text"].startswith("⏸")
    monkeypatch.delenv("WEBAPP_URL")                                      # no app address: help text as before
    bot.handle_update(msg("hello"))
    assert "/today" in posts[-1]["text"]


def test_bot_messages_are_tagged_with_kinds(ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    from leadbot.tools import failure_report
    ctx.db.execute("INSERT INTO firms(name, domain, status, source) VALUES ('Acme Ltd', 'acme.co.uk', 'verified', 'test')")
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason) "
                   "VALUES (1, 'form', 'first', 'x', 'failed', 'no confirmation and the form is unchanged')")
    failure_report.nightly(ctx)
    assert ctx.db.scalar("SELECT kind FROM app_inbox ORDER BY id DESC LIMIT 1") == "failures"
    ctx.notifier.alert("Job x failed")                                    # an alert without a kind still pings
    assert ctx.db.scalar("SELECT kind FROM app_inbox ORDER BY id DESC LIMIT 1") == "alert"
    assert "disable_notification" not in posts[-1]


# ------------------------------------------------------------------ (6) messages, quotes, kit, the address
def test_message_buttons_work_from_the_app_and_only_their_own(api, ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, status, source) VALUES ('Acme Blocks Ltd', 'acmeblocks.co.uk', 'replied', 'test')")
    ctx.notifier.alert("Interested reply from Acme Blocks", kind="reply",
                       buttons=[[("Interested", f"outcome:{fid}:interested"), ("Job", f"outcome:{fid}:job")]])
    mid = ctx.db.scalar("SELECT MAX(id) FROM app_inbox")
    n = len(posts)
    code, out = call(api + "/app/inbox/act", good(), {"id": mid, "data": "prospects_ok"})     # not on this message
    assert code == 400 and ctx.db.kv_get("prospects_ok") is None
    code, out = call(api + "/app/inbox/act", good(), {"id": mid, "data": f"outcome:{fid}:interested"})
    assert code == 200 and "Noted" in out["text"]
    assert ctx.db.scalar("SELECT outcome FROM outcomes WHERE firm_id=?", (fid,)) == "interested"
    assert len(posts) == n                                                   # answered in the app, not the chat
    assert call(api + "/app/inbox/act", good(), {"id": mid, "data": f"outcome:{fid}:job"})[0] == 409
    code, out = call(api + "/app/inbox?m=" + str(mid), good())
    assert code == 200 and out["item"]["done"] and out["item"]["buttons"] == []


def test_quotes_in_the_app(api, ctx):
    ctx.db.execute("INSERT INTO firms(name, domain, status, source) VALUES ('Acme Blocks Ltd', 'acmeblocks.co.uk', 'contacted', 'test')")
    assert call(api + "/app/quotes/add", good(), {"firm": "acmeblocks.co.uk", "amount": "abc"})[0] == 400
    assert call(api + "/app/quotes/add", good(), {"firm": "", "amount": "100"})[0] == 400
    code, out = call(api + "/app/quotes/add", good(), {"firm": "acmeblocks.co.uk", "amount": "£1,250", "job": "leak repair"})
    assert code == 200 and out["linked"] == "Acme Blocks Ltd" and "£1,250" in out["text"]
    qid = out["id"]
    code, out = call(api + "/app/quotes", good())
    assert code == 200 and out["items"][0]["amount_text"] == "£1,250" and out["items"][0]["outcome"] == ""
    assert call(api + "/app/quotes/close", good(), {"id": qid, "outcome": "maybe"})[0] == 400
    code, out = call(api + "/app/quotes/close", good(), {"id": qid, "outcome": "lost", "reason": "too expensive"})
    assert code == 200 and "1 lost" in out["summary"]
    assert call(api + "/app/quotes/close", good(), {"id": qid, "outcome": "won"})[0] == 409
    assert ctx.db.one("SELECT outcome, reason FROM quotes WHERE id=?", (qid,))["reason"] == "too expensive"


def test_reply_kit_page_sends_documents_to_rays_own_chat_only(api, ctx, monkeypatch, tmp_path):
    from leadbot.outreach_mail import reply_kit as K
    doc = tmp_path / "insurance.pdf"
    doc.write_bytes(b"%PDF-1.4 test")
    monkeypatch.setattr(K, "documents", lambda: ([{"key": "insurance", "label": "Insurance certificate",
                                                   "path": str(doc)}], False))
    sent = []
    ctx.notifier.send_file = lambda path, caption="": sent.append((path, caption)) or True
    code, out = call(api + "/app/kit", good())
    assert code == 200 and out["docs"] == [{"key": "insurance", "label": "Insurance certificate"}]
    assert "path" not in json.dumps(out["docs"]) and out["answers"]
    assert call(api + "/app/kit/send", good(), {"key": "../../secrets.env"})[0] == 404
    code, out = call(api + "/app/kit/send", good(), {"key": "insurance"})
    assert code == 200 and sent == [(str(doc), K.caption({"label": "Insurance certificate"}))]


def test_reply_kit_waits_in_the_app_when_there_is_an_app(ctx, monkeypatch, tmp_path):
    from leadbot.outreach_mail import reply_kit as K
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    doc = tmp_path / "chas.pdf"
    doc.write_bytes(b"%PDF")
    monkeypatch.setattr(K, "documents", lambda: ([{"key": "chas", "label": "CHAS certificate", "path": str(doc)}], False))
    fid = ctx.db.insert("INSERT INTO firms(name, domain, status, source) VALUES ('Beta Homes Ltd', 'betahomes.co.uk', 'replied', 'test')")
    out = K.offer(ctx, fid, "certs", "please send your insurance", "Beta Homes Ltd")
    assert out["sent"] == 0 and [p for p in posts if p.get("document")] == []           # no files in the chat
    assert posts[-1]["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"] == f"{APP}?p=kit"
    rec = K.recent(ctx)
    assert rec[0]["who"] == "Beta Homes Ltd" and rec[0]["suggest"] == K.SUGGEST_DOCS


def test_dashboard_tells_the_bot_its_address(api, ctx):
    hello = api + "/app/hello"
    assert call(hello, {}, {"url": APP})[0] == 403
    assert call(hello, {"X-Assist-Token": GOOD["X-Assist-Token"]}, {"url": "http://x.example/"})[0] == 400
    assert call(hello, {"X-Assist-Token": GOOD["X-Assist-Token"]}, {"url": "https://a.b/\"><script>"})[0] == 400
    assert call(hello, {"X-Assist-Token": GOOD["X-Assist-Token"]}, {"url": "https://abc-def.trycloudflare.com"})[0] == 200
    assert ctx.db.kv_get("webapp_url") == "https://abc-def.trycloudflare.com/"
    assert notify.app_url(ctx.db) == "https://abc-def.trycloudflare.com/"
    cfg = type("C", (), {"token": TOKEN})()
    import os
    old = os.environ.get("ASSIST_URL")
    os.environ["ASSIST_URL"] = api
    try:
        assert app_view.announce(cfg, APP)
    finally:
        if old is None:
            os.environ.pop("ASSIST_URL", None)
        else:
            os.environ["ASSIST_URL"] = old
    assert ctx.db.kv_get("webapp_url") == APP


# ------------------------------------------------------------------ (7) menu button + command list
def test_menu_button_opens_the_app_and_the_command_list_is_cleared(monkeypatch):
    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"ok": True}

    class Client:
        def post(self, url, json=None, timeout=None):
            calls.append((url.rsplit("/", 1)[1], json))
            return Resp()

    cfg = type("C", (), {"token": TOKEN, "owner_id": lambda self: str(OWNER)})()
    monkeypatch.setenv("WEBAPP_URL", APP)
    told = []
    monkeypatch.setattr(app_view, "announce", lambda c, url: told.append(url) or True)
    server.menu_button_loop(cfg, every_s=0, rounds=2, client=Client())
    methods = [c[0] for c in calls]
    assert methods == ["setChatMenuButton", "deleteMyCommands", "deleteMyCommands", "deleteMyCommands"]  # once
    assert calls[0][1]["menu_button"] == {"type": "web_app", "text": "ConstFix Leads", "web_app": {"url": APP}}
    scopes = [c[1]["scope"] for c in calls[1:]]
    assert {"type": "default"} in scopes and {"type": "all_private_chats"} in scopes and \
        {"type": "chat", "chat_id": OWNER} in scopes
    assert told == [APP]


# ------------------------------------------------------------------ (8) the page
def test_dashboard_js_has_the_new_pages_and_parses():
    for name in ("vSettings", "vInbox", "vReports", "vQuotes", "vKit", "deepLink", '"settings","Settings"',
                 '"inbox","Messages"', "/api/app/"):
        assert name in JS
    assert "onclick=\"" not in JS                       # inline handlers are blocked by the CSP
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(JS)
    r = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
