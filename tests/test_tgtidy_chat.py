"""TG-TIDY 17 Dec: a calm chat. Ray found the app hard going and the chat noisy - live 16-17 Dec: 59 and 46 bot
messages a day, 59 of them '🤖 ConstFix Leads started' and 17 hourly pulses, while only 5-6 a day needed him.

Settings -> Chat 'Calm' (default): routine kinds (pulse, report, failures, supply, everything else) go to the app only
(Messages / Home / Live); what Ray must act on or know at once still reaches the chat as one line + Open; the same
message twice within an hour reaches the chat once. Ray's own per-kind choice always wins. 'Everything' = as before.
Safety messages never go quiet: complaints, stops and pauses, problems that stop work, voice down, credits 80/95%.
"""
import pytest

from leadbot import appsettings, notify
from leadbot.telegram_bot import TelegramNotifier

APP = "https://dash.example/"
OWNER = 777000111


class _Resp:
    status_code = 200

    def json(self):
        return {"ok": True, "result": {}}


class _Client:
    def __init__(self):
        self.posts = []

    def post(self, url, json=None, **kw):
        if url.endswith("/sendMessage"):
            self.posts.append(json)
        return _Resp()


@pytest.fixture
def chat(ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    c = _Client()
    ctx.notifier = TelegramNotifier("TESTTOKEN", ctx.db, client=c)
    ctx.db.kv_set("telegram_owner_id", str(OWNER))
    return c


def _last_mode(ctx):
    return ctx.db.scalar("SELECT mode FROM app_inbox ORDER BY id DESC LIMIT 1")


def test_calm_is_the_default_and_keeps_routine_messages_in_the_app(ctx, chat):
    assert appsettings.calm(ctx.db) is True
    for kind, text in (("pulse", "⏱ 10:00-11:00: 12 forms sent"), ("report", "📊 Wed 16 Dec · end of day"),
                       ("failures", "🧯 Form failures, last 24 h: 12 of 40"), ("supply", "⚠️ Forms: about 84 of 1000"),
                       ("info", "🤖 ConstFix Leads started.")):
        ctx.notifier.send(text, kind=kind)
        assert _last_mode(ctx) == "app", kind                   # in the app's Messages, in full
    ctx.notifier.send("🤖 ConstFix Leads started.")              # no kind = 'everything else'
    assert chat.posts == [] and _last_mode(ctx) == "app"
    assert ctx.db.scalar("SELECT COUNT(*) FROM app_inbox") == 6


def test_what_ray_must_act_on_or_know_still_reaches_the_chat(ctx, chat):
    sends = [("reply", "⚠️ Reply from Acme Blocks Ltd: interested", [[("✅ I've answered", "warm_done:1")]]),
             ("complaint", "🚫 Complaint from Beta Lettings: added to do-not-contact", None),
             ("spam_stop", "⚠️ Email health: stopped cold email from sales@", None),
             ("problem", "⚠️ The 'forms' job has failed 3 times in a row", None),
             ("alert", "⚠️ ElevenLabs: 80% of this month's voice credits used", None),
             ("ai", "⚠️ AI spend at 95% of the cap", None),
             ("morning", "☀️ Morning digest · Wed 16 Dec", [[("🧭 Answer decisions", "dec_list")]]),
             ("byhand", "📝 1 supplier form needs you", None), ("warm", "⏰ Acme has waited 1 working day", None),
             ("kit", "📎 Reply kit for Acme", None), ("captcha", "🧩 3 CAPTCHA forms ready", None),
             ("rotation", "⚠️ Rotation watch: 3 stops per 100", None)]
    for kind, text, buttons in sends:
        if kind in ("reply", "complaint", "spam_stop", "alert", "problem"):
            ctx.notifier.alert(text, kind=kind, buttons=buttons)
        else:
            ctx.notifier.send(text, kind=kind, buttons=buttons)
        assert _last_mode(ctx) in ("ping", "silent"), kind
    assert len(chat.posts) == len(sends)
    assert all(p["reply_markup"]["inline_keyboard"][0][0]["text"] == "Open" for p in chat.posts)
    assert "disable_notification" not in chat.posts[0]          # a reply still pings


def test_voice_down_and_document_expiry_are_urgent_not_everything_else(ctx, chat):
    from leadbot.voice import voicelock
    assert voicelock.alert_ray(ctx, "Sarah's voice", "quota_exceeded") is True
    row = ctx.db.one("SELECT kind, mode, body FROM app_inbox ORDER BY id DESC LIMIT 1")
    assert (row["kind"], row["mode"]) == ("alert", "ping") and "No calls start" in row["body"] and len(chat.posts) == 1
    src = (__import__("pathlib").Path(__file__).resolve().parents[1] / "leadbot" / "portals.py").read_text()
    assert 'ctx.notifier.send(text, kind="alert")' in src       # 'insurance expires in 14 days' stays in the chat


def test_the_same_message_within_an_hour_reaches_the_chat_once(ctx, chat):
    ctx.notifier.alert("⚠️ Live check: forms 0 in 2h", kind="problem")
    ctx.notifier.alert("⚠️ Live check: forms 0 in 3h", kind="problem")        # numbers aside: the same message
    assert len(chat.posts) == 1 and _last_mode(ctx) == "merged"
    assert ctx.db.scalar("SELECT COUNT(*) FROM app_inbox WHERE kind='problem'") == 2   # both kept in the app
    ctx.notifier.alert("⚠️ The page cache is 2558.5 MB", kind="problem")      # a different message: sent
    assert len(chat.posts) == 2
    ctx.notifier.alert("⚠️ Reply from Acme", kind="reply", buttons=[[("✅ I've answered", "warm_done:1")]])
    ctx.notifier.alert("⚠️ Reply from Acme", kind="reply", buttons=[[("✅ I've answered", "warm_done:2")]])
    assert len(chat.posts) == 4                                  # other buttons = another thing to act on: sent
    ctx.notifier.alert("🚫 Complaint from Beta Lettings", kind="complaint")
    ctx.notifier.alert("🚫 Complaint from Gamma Homes", kind="complaint")      # another firm: sent
    assert len(chat.posts) == 6
    # an hour later the same message reaches the chat again
    ctx.db.execute("UPDATE app_inbox SET ts=datetime('now','-61 minutes') WHERE kind='problem'")
    ctx.notifier.alert("⚠️ Live check: forms 0 in 4h", kind="problem")
    assert len(chat.posts) == 7 and _last_mode(ctx) == "silent"
    assert notify.same_key("Live check: forms 0 in 2h") == notify.same_key("Live check: forms 12 in 3h")
    assert notify.same_key("Complaint from Beta") != notify.same_key("Complaint from Gamma")


def test_rays_own_choice_wins_and_everything_switches_back(ctx, chat):
    appsettings.set_value(ctx, "notify.pulse", "silent", "Ray (1)")           # he asked for pulses
    ctx.notifier.send("⏱ 10:00-11:00: 12 forms sent", kind="pulse")
    assert len(chat.posts) == 1 and chat.posts[-1]["disable_notification"] is True
    appsettings.set_value(ctx, "notify.reply", "app", "Ray (1)")              # ... and replies app-only
    ctx.notifier.alert("⚠️ Reply from Acme", kind="reply")
    assert len(chat.posts) == 1 and _last_mode(ctx) == "app"
    r = appsettings.set_value(ctx, "chat_mode", "everything", "Ray (1)")
    assert r["changed"] and appsettings.calm(ctx.db) is False
    ctx.notifier.send("📊 Wed 16 Dec · end of day", kind="report")
    ctx.notifier.send("🤖 ConstFix Leads started.")
    ctx.notifier.send("🤖 ConstFix Leads started.")                          # Everything: no merging, as before
    assert len(chat.posts) == 4 and _last_mode(ctx) == "silent"
    appsettings.undo(ctx, r["log_id"], "Ray (1)")
    assert appsettings.calm(ctx.db) is True


def test_settings_page_shows_the_chat_switch_and_what_calm_does(ctx):
    snap = appsettings.snapshot(ctx)
    names = [g["name"] for g in snap["groups"]]
    assert names.index("Chat") < names.index("Notifications")
    item = next(i for g in snap["groups"] if g["name"] == "Chat" for i in g["items"])
    assert item["id"] == "chat_mode" and item["value"] == "calm" and item["choices"] == [["calm", "Calm"],
                                                                                         ["everything", "Everything"]]
    notif = {i["id"]: i for g in snap["groups"] if g["name"] == "Notifications" for i in g["items"]}
    assert notif["notify.pulse"]["value"] == "app" and notif["notify.info"]["value"] == "app"   # what really happens
    assert notif["notify.reply"]["value"] == "ping" and notif["notify.problem"]["value"] == "silent"
    appsettings.set_value(ctx, "chat_mode", "everything", "Ray (1)")
    notif = {i["id"]: i for g in appsettings.snapshot(ctx)["groups"] if g["name"] == "Notifications" for i in g["items"]}
    assert notif["notify.pulse"]["value"] == "silent"
    with pytest.raises(appsettings.SettingError):
        appsettings.set_value(ctx, "chat_mode", "loud", "Ray (1)")


def test_without_an_app_address_everything_still_arrives_in_full(ctx, chat, monkeypatch):
    monkeypatch.delenv("WEBAPP_URL")
    ctx.notifier.send("⏱ 10:00-11:00: 12 forms sent", kind="pulse")       # nowhere else to read it: sent in full
    assert len(chat.posts) == 1 and chat.posts[0]["text"].startswith("⏱")
