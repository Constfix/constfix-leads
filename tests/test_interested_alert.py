"""Interested-reply alert (BOARD BACKLOG, 16 Dec): when a person's reply is classified interested / positive, Ray's
Telegram alert names the firm, how we reached them (which form or which mailbox, and when), a short snippet of their
own words, and carries a one-tap "I've answered" - in the app AND on the chat line. It replaces the plain reply alert
for those replies (never a second message), and the bot still never replies to the lead."""
import json

import pytest

from leadbot import notify
from leadbot.outreach_mail import replies as R
from tests.test_autoack import formed, last_reply, poll  # noqa: F401  (fixture)
from tests.test_imp5_app import APP, OWNER, tg_bot
from tests.test_mail import OUT, SALES, FakeIMAP, FakeSMTP, inbound, m, sent  # noqa: F401  fixtures

LONG = ("Hi Ray,\n\nThanks for getting in touch. We are interested in adding another contractor for our blocks in "
        "Hackney and Islington, as our current one has been slow over the last few months. Could you send your "
        "public liability insurance certificate and your CHAS certificate, and let me know which areas you cover? "
        "We manage about forty blocks and most of the work is leaks, damp and communal repairs.\n\nKind regards,\nJane")


def alerts(m):
    return [(t, kw) for t, kw in m.notifier.sent if not t.startswith(("[file]", "📎"))]


def test_interested_form_reply_alert_names_firm_form_snippet_and_answered_button(m, formed):
    smtp_before = len(FakeSMTP.sent)
    FakeIMAP.add(SALES, inbound("Jane Smith <jane@acmeblocks.co.uk>", "Your contact form message", LONG))
    assert poll(m)["lead"] == 1
    r = last_reply(m)
    assert r["category"] in R.POSITIVE
    (text, kw), = alerts(m)                                              # one alert, not the plain one as well
    lines = text.split("\n")
    assert "🔥" in lines[0] and "Acme Blocks Ltd (acmeblocks.co.uk)" in lines[0]                     # firm
    assert "jane@acmeblocks.co.uk" in lines[1] and SALES in lines[1]                                # who, where
    assert lines[2] == "We reached them by our contact form (https://acmeblocks.co.uk/contact), 14 Dec"
    snip = lines[3]
    assert snip.startswith("“Hi Ray, Thanks for getting in touch. We are interested") and snip.endswith("…”")
    assert len(snip) <= R.SNIPPET_MAX + 2 and "\n" not in snip                                      # short, one line
    assert "never replies" in text and "I've answered" in text
    answered = ("✅ I've answered", f"warm_done:{r['id']}")
    assert kw["kind"] == "reply" and kw["buttons"][-1] == [answered] and kw["quick"] == [answered]
    assert kw["buttons"][0] == [("Interested", f"outcome:{formed}:interested"), ("Job", f"outcome:{formed}:job")]
    assert len(FakeSMTP.sent) == smtp_before                                                     # nothing to the lead
    assert not m.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='reply' AND status IN ('sent','drafted')")


def test_interested_email_reply_says_which_mailbox_reached_them(m, sent):
    fid, _, mid, subj = sent
    FakeIMAP.add(SALES, inbound("Sarah Jones <sarah@acmeblocks.co.uk>", f"Re: {subj}",
                                "Yes, we're interested. Please send details of your services.", mid))
    poll(m)
    text, kw = [(t, k) for t, k in alerts(m) if "🔥" in t][-1]
    assert "Interested from Acme Blocks Ltd (acmeblocks.co.uk)" in text
    assert f"We reached them by our email from {OUT}, 16 Dec" in text
    assert "“Yes, we're interested. Please send details of your services.”" in text
    rid = m.db.scalar("SELECT id FROM replies WHERE category='interested'")
    assert kw["quick"] == [("✅ I've answered", f"warm_done:{rid}")]


def test_other_replies_keep_the_plain_alert_and_the_switch(m, formed, monkeypatch):
    FakeIMAP.add(SALES, inbound("Tom Brown <tom@acmeblocks.co.uk>", "Re: Repairs",
                                "Thank you for your email, we'll keep your details on file.\n\nTom"))
    poll(m)
    (text, kw), = alerts(m)
    assert last_reply(m)["category"] == "keep_on_file"
    assert "🔥" not in text and "Keep on file from Acme Blocks Ltd" in text and "quick" not in kw
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: False if k == (
        "contact_rules", "interested_alert") else real(self, *k, default=default))
    m.notifier.sent.clear()
    FakeIMAP.add(SALES, inbound("Jane Smith <jane@acmeblocks.co.uk>", "Re: Repairs", LONG))
    poll(m)
    (text, kw), = alerts(m)
    assert "🔥" not in text and "quick" not in kw and "from Acme Blocks Ltd" in text      # switched off: as before


def test_live_config_switch_is_on(ctx):
    assert ctx.limits.get("contact_rules", "interested_alert") is True


def test_answered_tap_in_the_chat_records_it_and_closes_the_app_copy(ctx, monkeypatch):
    monkeypatch.setenv("WEBAPP_URL", APP)
    bot, posts = tg_bot(ctx)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, status, source, channel) VALUES "
                        "('Acme Blocks Ltd', 'acmeblocks.co.uk', 'replied', 'test', 'form')")
    rid = ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, snippet, received_at) VALUES "
                        "(?, ?, 'jane@acmeblocks.co.uk', 'interested', 'Please send details', '2026-12-16 10:00:00')",
                        (fid, SALES))
    answered = ("✅ I've answered", f"warm_done:{rid}")
    ctx.notifier.alert("🔥 Interested from Acme Blocks Ltd (acmeblocks.co.uk)\nFrom: Jane <jane@acmeblocks.co.uk>",
                       kind="reply", buttons=[[("Interested", f"outcome:{fid}:interested")], [answered]],
                       quick=[answered])
    p = posts[-1]                                                         # the chat line: Open + one tap
    kb = p["reply_markup"]["inline_keyboard"]
    assert p["text"].startswith("⚠️ 🔥 Interested from Acme Blocks Ltd") and "disable_notification" not in p
    assert kb[0][0]["text"] == "Open" and kb[1] == [{"text": "✅ I've answered", "callback_data": f"warm_done:{rid}"}]
    mid = ctx.db.scalar("SELECT MAX(id) FROM app_inbox")
    assert ["✅ I've answered", f"warm_done:{rid}"] in notify.item(ctx.db, mid)["buttons"]
    bot.handle_update({"update_id": 2, "callback_query": {"id": "cq1", "from": {"id": OWNER},
                                                          "data": f"warm_done:{rid}"}})
    assert ctx.db.kv_get(f"warm_answered:{rid}")
    ev = ctx.db.one("SELECT firm_id, data FROM events WHERE type='reply_answered'")
    assert ev["firm_id"] == fid and json.loads(ev["data"]) == {"reply_id": rid}
    it = notify.item(ctx.db, mid)
    assert it["done"] and it["buttons"] == [] and "I've answered" in it["done_note"]
    from leadbot import warm
    assert warm.stage_of(ctx, fid)["waiting_on"] == "them"                # the 2-hour hot reminder won't come
    assert warm.handle_callback(ctx, f"warm_done:{rid}") == "Already noted: answered."
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='reply_answered'") == 1


def test_without_an_app_the_full_alert_carries_the_button(ctx, monkeypatch):
    monkeypatch.delenv("WEBAPP_URL", raising=False)
    bot, posts = tg_bot(ctx)
    ctx.notifier.alert("🔥 Interested from X\nline", kind="reply", buttons=[[("✅ I've answered", "warm_done:7")]],
                       quick=[("✅ I've answered", "warm_done:7")])
    p = posts[-1]
    assert p["text"].endswith("line") and p["reply_markup"]["inline_keyboard"] == [
        [{"text": "✅ I've answered", "callback_data": "warm_done:7"}]]


@pytest.mark.parametrize("text,want", [
    ("short words", "short words"),
    ("a  b\n\nc", "a b c"),
    ("word " * 100, None),
])
def test_snippet(text, want):
    s = R.snippet_of(text)
    if want is not None:
        assert s == want
    else:
        assert len(s) <= R.SNIPPET_MAX and s.endswith("…") and not s.endswith(" …")
