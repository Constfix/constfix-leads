"""Agent 4, task 2: queue tap-buttons, push of new form items, 4096-char safety, weekly report, CAPTCHA as a count."""
import json
from datetime import datetime

import httpx

from leadbot.report import daily_report, queue_text, weekly_report
from leadbot.telegram_bot import (MAX_PUSH_PER_DAY, TelegramBot, TelegramNotifier, form_item_action,
                                  release_skipped, split_text)
from tests.test_core_runtime import UK, msg
from tests.test_report import NOW, firm, msg_row, seed
from leadbot.config import ROOT as _ROOT
from leadbot.limits import Limits as _Limits
FORMS_CAP = int(_Limits(_ROOT / "config" / "limits.yaml").get("forms", "start_per_day"))  # Ray 15 Dec: 500 a day

BODY = "Hello,\n\nI saw that Acme Blocks manages 40 blocks. <Ray> & co.\n\nKind regards"


def bot_with_posts(ctx):
    posts = []

    def handler(req):
        if req.url.path.endswith("/sendMessage"):
            posts.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": []})
    n = TelegramNotifier("TESTTOKEN", ctx.db, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", "111")
    return TelegramBot(ctx, n, claim_code="x"), posts


def queued_form(ctx, name, domain, kind="tickbox_form", draft=True, **kw):
    fid = firm(ctx, name, domain, status="verified", channel="ray", **kw)
    if draft:
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                      (fid, "form", "first", BODY, "drafted"))
    qid = ctx.db.queue_for_ray(kind, f"Tick box form: {name}", f"Form: https://{domain}/contact\n\n{BODY}",
                               url=f"https://{domain}/contact", firm_id=fid)
    return fid, qid


def test_queue_buttons_sent_skip_notafit(ctx):
    ctx.now = lambda: NOW
    bot, posts = bot_with_posts(ctx)
    db = ctx.db
    a, qa = queued_form(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk")
    b, qb = queued_form(ctx, "Beta Homes Ltd", "betahomes.co.uk")
    c, qc = queued_form(ctx, "Gamma Lets Ltd", "gammalets.co.uk", draft=False)
    db.queue_for_ray("tender", "Tender: Hackney repairs", url="https://example.gov.uk/t")
    bot.handle_update(msg(111, "/queue"))
    assert "Tender: Hackney repairs" in posts[0]["text"] and "Forms only you can send: 3" in posts[0]["text"]
    item = posts[1]
    assert item["parse_mode"] == "HTML" and "<pre>" in item["text"] and "&lt;Ray&gt; &amp; co." in item["text"]
    assert "https://acmeblocks.co.uk/contact" in item["text"] and "Acme Blocks Ltd" in item["text"]
    labels = [b["text"] for b in item["reply_markup"]["inline_keyboard"][0]]
    assert labels == ["✅ I sent it", "⏭ Skip this time", "🚫 Not a fit"]
    assert all(len(p["text"]) <= 4096 for p in posts)

    # ✅ I sent it: the drafted message becomes a real 'first' form send; rotation clock starts
    assert "Recorded" in form_item_action(ctx, "qsent", qa)
    m = db.one("SELECT * FROM messages WHERE firm_id=? AND channel='form'", (a,))
    assert (m["status"], m["kind"], m["variant"], m["blocked_reason"]) == ("sent", "first", "ray", "submitted by Ray")
    assert m["proof_level"] == "unconfirmed"          # BUG1: Ray's own send has no bot proof - never shown 'confirmed'
    assert m["sent_at"] == "2026-12-16 18:00:00" and m["body"] == BODY
    assert db.scalar("SELECT status FROM firms WHERE id=?", (a,)) == "contacted"
    assert db.scalar("SELECT status FROM ray_queue WHERE id=?", (qa,)) == "done"
    assert "already dealt with" in form_item_action(ctx, "qsent", qa)
    # contacted before -> 'rotation'; no draft -> a new row with the queue's message text
    msg_row(ctx, c, "form", "first", "sent", "2026-12-01 10:00:00")
    form_item_action(ctx, "qsent", qc)
    m = db.one("SELECT * FROM messages WHERE firm_id=? AND status='sent' ORDER BY id DESC", (c,))
    assert m["kind"] == "rotation" and m["body"] == BODY
    # ⏭ Skip: done, nothing recorded; a first-time firm comes back after 14 days
    assert "Skipped" in form_item_action(ctx, "qskip", qb)
    assert not db.one("SELECT 1 FROM messages WHERE firm_id=? AND status='sent'", (b,))
    assert db.scalar("SELECT status FROM ray_queue WHERE id=?", (qb,)) == "done"
    assert release_skipped(ctx) == 0
    ctx.now = lambda: datetime(2026, 12, 31, 9, 0, tzinfo=UK)
    assert release_skipped(ctx) == 1 and db.scalar("SELECT channel FROM firms WHERE id=?", (b,)) == "form"
    # 🚫 Not a fit: do-not-contact for good
    d, qd = queued_form(ctx, "Delta Estates Ltd", "deltaestates.co.uk")
    bot.handle_callback(f"qnofit:{qd}")
    assert db.is_suppressed("domain", "deltaestates.co.uk")
    assert db.one("SELECT reason, source FROM suppression WHERE value='deltaestates.co.uk'")[0] == "Ray: not a fit"
    assert db.scalar("SELECT status FROM firms WHERE id=?", (d,)) == "dnc"
    assert "off the list" in posts[-1]["text"]
    assert form_item_action(ctx, "qsent", 99999) == "That item isn't in your queue any more."


def test_new_form_items_are_pushed_with_a_daily_cap(ctx):
    ctx.now = lambda: NOW
    bot, posts = bot_with_posts(ctx)
    queued_form(ctx, "Old One Ltd", "oldone.co.uk")
    bot.tick()                                     # first run: backlog stays in /queue, nothing pushed
    assert posts == []
    queued_form(ctx, "New One Ltd", "newone.co.uk")
    bot.tick()
    assert len(posts) == 1 and "New One Ltd" in posts[0]["text"] and posts[0]["reply_markup"]
    for i in range(MAX_PUSH_PER_DAY + 3):
        queued_form(ctx, f"Firm{i} Ltd", f"firmx{i}.co.uk")
    for _ in range(12):
        bot.tick()
    pushed = [p for p in posts if "reply_markup" in p]
    assert len(pushed) == MAX_PUSH_PER_DAY
    assert sum("waiting in /queue" in p["text"] for p in posts) == 1


def test_long_messages_are_split_and_queue_list_is_trimmed(ctx):
    ctx.now = lambda: NOW
    bot, posts = bot_with_posts(ctx)
    long = "\n".join(f"line {i} " + "x" * 90 for i in range(120)) + "\n" + "y" * 9000
    ctx.notifier.send(long, buttons=[[("OK", "qdone:1")]])
    assert len(posts) >= 4 and all(len(p["text"]) <= 4096 for p in posts)
    assert "reply_markup" in posts[-1] and not any("reply_markup" in p for p in posts[:-1])
    assert "".join(p["text"] for p in posts).replace("\n", "") == long.replace("\n", "")
    assert split_text("a\nb") == ["a\nb"] and split_text("") == [""]
    for i in range(60):
        ctx.db.queue_for_ray("idea", f"Idea {i} " + "z" * 300, url="https://example.com/" + "p" * 300)
    text, buttons = queue_text(ctx)
    assert len(text) <= 4096 and 5 <= len(buttons) <= 15 and f"…and {61 - len(buttons)} more" in text


def test_captcha_is_a_skipped_count_not_a_todo(ctx):
    seed(ctx)
    ctx.settings.dry_run = False
    for reason in ("captcha", "CAPTCHA on the form (we never solve them)"):
        ctx.db.insert("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                      ("2026-12-16 15:00:00", "form_skipped", 1, "forms", json.dumps({"reason": reason})))
    ctx.db.insert("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                  ("2026-12-16 15:01:00", "form_queued_for_ray", 1, "forms", json.dumps({"kind": "captcha_form"})))
    r = daily_report(ctx)
    assert "skipped – CAPTCHA: 3" in r and f"Forms sent (no CAPTCHA): 4 of {FORMS_CAP}" in r
    assert "CAPTCHA 2" not in r                                       # not mixed into the other skip reasons


def test_weekly_report(ctx):
    seed(ctx)
    ctx.settings.dry_run = False
    db = ctx.db
    db.execute("UPDATE firms SET segment='core' WHERE name LIKE 'Firm%'")
    for i in range(44):                              # subject A/B with enough emails to judge
        fid = firm(ctx, f"Mail {i} Ltd", f"mail{i}.co.uk", channel="email", segment="core")
        v = "A" if i % 2 else "B"
        db.insert("INSERT INTO messages(firm_id, channel, kind, subject, body, variant, status, sent_at) "
                  "VALUES (?,?,?,?,?,?,?,?)", (fid, "email", "first", f"Subject {v}", "x", v, "sent",
                                                 "2026-12-14 10:00:00"))
        if i in (1, 3, 5):
            db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
                      (fid, "sales@constfix.co.uk", f"x@mail{i}.co.uk", "interested", "2026-12-15 10:00:00"))
    for reason in ("no target segment fit", "no target segment fit", "not confirmed corporate (PECR)"):
        db.insert("INSERT INTO events(ts, type, data) VALUES (?,?,?)",
                  ("2026-12-15 10:00:00", "rejected", json.dumps({"reason": reason})))
    r = weekly_report(ctx)
    lines = r.splitlines()
    assert len(lines) <= 25 and len(r) <= 4096
    assert lines[0].startswith("📅 Week to Wed 16 Dec") and "DRY RUN" not in r
    assert "📝 Forms (no CAPTCHA): 5 · 4 new, 1 rotation" in r
    assert "✉️ Emails: 47 · 46 new, 1 follow-ups, 0 prospects" in r
    assert "💬 Replies: 7 (" in r and "4 interested" in r
    assert "📈 Reply rate: forms " in r and "emails " in r and "By type: core" in r
    assert "🏷 Best subject: A" in r and '"Subject A"' in r
    assert "✅ Approved us: 1" in r and "2 × no target segment fit" in r
    assert "📬 Spam checks: 2 · 2 inbox, 0 spam ✅" in r
    ctx.settings.dry_run = True
    assert "DRY RUN" in weekly_report(ctx)
    bot, posts = bot_with_posts(ctx)
    bot.handle_update(msg(111, "/week"))
    assert posts[-1]["text"].startswith("📅 Week to")


def test_captcha_label_forms_run_figures_and_unconfirmed(ctx):
    from leadbot.report import _friendly, forms_text
    seed(ctx)
    ctx.settings.dry_run = False
    assert _friendly("captcha form (we only use forms without a CAPTCHA)") == "CAPTCHA form, skipped"
    assert _friendly("site blocks the bot") == "site blocks bots"
    for d in ({"skipped_captcha": 3, "queued_captcha": 0, "forms_found": 10, "per_hour": 28.0},
              {"skipped_captcha": 2, "queued_captcha": 0, "forms_found": 10, "per_hour": 31.5}):
        ctx.db.insert("INSERT INTO events(ts, type, source, data) VALUES (?,?,?,?)",
                      ("2026-12-16 16:00:00", "forms_run", "forms", json.dumps(d)))
    fid = firm(ctx, "Unconf Ltd", "unconf.co.uk")
    msg_row(ctx, fid, "form", "first", "sent", "2026-12-16 16:30:00")
    ctx.db.execute("UPDATE messages SET status='sent_unconfirmed' WHERE firm_id=?", (fid,))      # older builds
    g = firm(ctx, "Grey Ltd", "grey.co.uk")
    msg_row(ctx, g, "form", "first", "sent", "2026-12-16 16:40:00")                              # agent 2's marker
    ctx.db.execute("UPDATE messages SET blocked_reason='sent_unconfirmed: no message seen' WHERE firm_id=?", (g,))
    r = daily_report(ctx)
    assert f"Forms sent (no CAPTCHA): 6 of {FORMS_CAP} ({round(600 / FORMS_CAP)}%) · 5 new, 1 rotation" in r
    assert "   of which sent (unconfirmed): 2 (no thank-you page seen; counted as sent)" in r
    assert "skipped – CAPTCHA: 5 (75% of forms found had no CAPTCHA)" in r
    f = forms_text(ctx)
    assert "Of which sent (unconfirmed): 2" in f and "about 31.5/hour" in f and "no-CAPTCHA rate 75%" in f
    assert "Unconf Ltd (unconf.co.uk) · sent (unconfirmed)" in f and "Grey Ltd (grey.co.uk) · sent (unconfirmed)" in f
    assert "Forms (no CAPTCHA): 7 ·" in weekly_report(ctx)


def test_deliverability_line_and_mailcheck(ctx, monkeypatch):
    import leadbot.deliverability as D
    ctx.now = lambda: NOW
    monkeypatch.setattr(D, "report_line", lambda c: "📬 Deliverability: SPF ✓ DKIM ✓ DMARC ✓ · test")
    ran = []
    monkeypatch.setattr(D, "run_daily", lambda c: ran.append(1) or {})
    r = daily_report(ctx)
    assert "📬 Deliverability: SPF ✓ DKIM ✓ DMARC ✓ · test" in r and len(r.splitlines()) <= 25
    bot, posts = bot_with_posts(ctx)
    bot.handle_update(msg(111, "/mailcheck"))
    assert ran == [1] and posts[-1]["text"].startswith("📬 Deliverability:")
    monkeypatch.setattr(D, "run_daily", lambda c: (_ for _ in ()).throw(OSError("no dns")))
    bot.handle_update(msg(111, "/mailcheck"))
    assert "couldn't run (OSError)" in posts[-1]["text"]
    monkeypatch.setattr(D, "report_line", lambda c: 1 / 0)
    assert "Deliverability: not available (ZeroDivisionError)" in daily_report(ctx)
    bot.handle_update(msg(111, "/help"))
    assert "/mailcheck" in posts[-1]["text"]
