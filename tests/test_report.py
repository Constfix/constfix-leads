"""Agent 4: Ray's daily report, /today, /forms, /approved + /unapproved (15 Dec)."""
import json
from datetime import datetime

from leadbot.config import Mailbox
from leadbot.report import _reason_key, daily_report, forms_text, rotation_due_count
from tests.test_core_runtime import UK, make_bot, msg
from leadbot.config import ROOT as _ROOT
from leadbot.limits import Limits as _Limits
FORMS_CAP = int(_Limits(_ROOT / "config" / "limits.yaml").get("forms", "start_per_day"))  # Ray 15 Dec: 500 a day

SALES = "sales@constfix.co.uk"
NOW = datetime(2026, 12, 16, 18, 0, tzinfo=UK)          # Wednesday 18:00 (UTC+0 in December)


def firm(ctx, name, domain, **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "test", "status": "contacted",
            "is_corporate": 1, "channel": "form", "form_url": f"https://{domain}/contact", **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))


def msg_row(ctx, fid, channel, kind, status, when):
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at) VALUES (?,?,?,?,?,?,?)",
                  (fid, channel, kind, "x", status, when if status in ("sent", "failed") else None, when))


def seed(ctx):
    db = ctx.db
    ctx.now = lambda: NOW
    ctx.settings.sales_mailbox = Mailbox(SALES, "smtp.gmail.com", 587, "imap.gmail.com", 993, SALES, "pw", "sales")
    ctx.settings.seed_inboxes = [Mailbox("seed@x.com", "s", 587, "i", 993, "seed@x.com", "pw", "seed")]
    ids = [firm(ctx, f"Firm {i} Ltd", f"firm{i}.co.uk") for i in range(8)]
    for i in range(3):
        msg_row(ctx, ids[i], "form", "first", "sent", "2026-12-16 10:0%d:00" % i)
    msg_row(ctx, ids[3], "form", "rotation", "sent", "2026-12-16 11:00:00")
    msg_row(ctx, ids[4], "form", "first", "failed", "2026-12-16 12:00:00")
    msg_row(ctx, ids[5], "form", "first", "sent", "2026-12-15 12:00:00")           # yesterday: not counted
    for i in range(2):
        msg_row(ctx, ids[6], "email", "first", "sent", "2026-12-16 09:1%d:00" % i)
    msg_row(ctx, ids[7], "email", "followup", "sent", "2026-12-16 09:30:00")
    for r in ("send_gate: contacted on 2026-12-10 by form (14-day form rotation)",
              "send_gate: contacted on 2026-12-11 by form (14-day form rotation)", "no form", "no_solicitation"):
        db.insert("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
                  ("2026-12-16 13:00:00", "form_skipped", ids[0], "forms", json.dumps({"reason": r})))
    db.queue_for_ray("captcha_form", "CAPTCHA form: Firm 1 Ltd")
    db.queue_for_ray("tickbox_form", "Tick box form: Firm 2 Ltd")
    for cat in ("interested", "price", "stop", "bounce", "approved"):
        db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
                  (ids[6], SALES, f"a@{cat}.co.uk", cat, "2026-12-16 14:00:00"))
    db.insert("INSERT INTO events(ts, type, firm_id, source, data) VALUES (?,?,?,?,?)",
              ("2026-12-16 14:00:00", "approved", ids[6], "reply", "{}"))
    for res in ("inbox", "inbox"):
        db.insert("INSERT INTO placement_tests(mailbox, seed, token, sent_at, result) VALUES (?,?,?,?,?)",
                  (SALES, "seed@x.com", f"T{db.scalar('SELECT COUNT(*) FROM placement_tests', (), 0)}",
                   "2026-12-16 09:00:00", res))
    db.insert("INSERT INTO spend(provider, units, cost_usd) VALUES ('brave', 40, 0)")
    db.insert("INSERT INTO spend(provider, units, cost_usd) VALUES ('llm', 1, 1.25)")
    # rotation: one firm last touched 2 Dec (due 16 Dec), one 3 Dec (due tomorrow 17 Dec)
    r1, r2 = firm(ctx, "Rot One Ltd", "rotone.co.uk"), firm(ctx, "Rot Two Ltd", "rottwo.co.uk")
    msg_row(ctx, r1, "form", "first", "sent", "2026-12-02 10:00:00")
    msg_row(ctx, r2, "form", "first", "sent", "2026-12-03 10:00:00")
    return ids


def test_report_dry_run_and_live(ctx):
    seed(ctx)
    r = daily_report(ctx)
    assert "DRY RUN" in r and f"Forms filled (no CAPTCHA): 0 of {FORMS_CAP}" in r            # dry run counts fills only
    ctx.settings.dry_run = False
    r = daily_report(ctx, caps={SALES: 50})
    lines = r.splitlines()
    assert len(lines) <= 25 and "DRY RUN" not in r
    assert f"📝 Forms sent (no CAPTCHA): 4 of {FORMS_CAP} ({round(400 / FORMS_CAP)}%) · 3 new, 1 rotation" in r
    assert "Not sent: 1 failed, 4 skipped (not due yet 2, no form 1, site says no sales 1) · skipped – CAPTCHA: 0" in r
    assert "Waiting for you: 1 tick-box forms (/queue)" in r and "1 CAPTCHA" not in r
    assert "✉️ Emails sent: 3 of 50 · 2 new, 1 follow-ups · 1 bounced" in r
    assert "💬 Replies: 4 (" in r and "1 approved us" in r and "1 interested" in r
    assert "✅ Approved us: 1 · 🚫 Stops: 1 · ⚠️ Complaints: 0" in r
    assert "📬 Spam check (sales@): 2 in inbox ✅" in r
    assert "🔁 Rotation due tomorrow: about 2 firms" in r
    assert "free Brave searches left 960 of 1000" in r and "AI $1.25 of $5" in r
    assert "paid data" not in r                                                    # free mode: no paid bit
    assert r.splitlines()[-1].startswith("➕ Also: ")
    assert "TESTTOKEN" not in r and "pw" not in r.split()


def test_spam_line_warns_and_report_paused(ctx):
    seed(ctx)
    ctx.db.insert("INSERT INTO placement_tests(mailbox, seed, token, sent_at, result) VALUES (?,?,?,?,?)",
                  (SALES, "seed@x.com", "TSPAM", "2026-12-16 11:00:00", "spam"))
    ctx.db.kv_set("paused", "1")
    r = daily_report(ctx, so_far=True)
    assert "so far (18:00)" in r and "PAUSED" in r
    assert "⚠️ Spam check (sales@): 1 landed in SPAM, 2 in inbox. Cold email held." in r
    ctx.settings.seed_inboxes = []
    assert "📬 Spam check: not set up" in daily_report(ctx)


def test_rotation_due_count_skips_suppressed(ctx):
    seed(ctx)
    assert rotation_due_count(ctx, 0) == 1 and rotation_due_count(ctx, 1) == 2
    ctx.db.suppress("domain", "rotone.co.uk", "approved", "approved")
    assert rotation_due_count(ctx, 1) == 1


def test_reason_grouping():
    from leadbot.report import _friendly
    assert _friendly("send_gate: they replied before: never cold-message") == "they replied before"
    assert _friendly("required fields we can't fill honestly: budget") == "fields we can't fill"
    assert _friendly("something new 123") == "something new #"
    assert _reason_key("send_gate: contacted on 2026-12-10 by form (14-day form rotation)") == "contacted on # by form"
    assert _reason_key("required fields we can't fill honestly: 'budget'") .startswith("required fields")


def test_forms_command_today_and_unapproved(ctx):
    seed(ctx)
    ctx.settings.dry_run = False
    sent = []
    bot = make_bot(ctx, sent)
    ctx.db.kv_set("telegram_owner_id", "111")
    bot.handle_update(msg(111, "/forms"))
    out = sent[-1]["text"]
    assert out.startswith(f"📝 Forms sent today (no CAPTCHA): 4 of {FORMS_CAP} · 3 new, 1 rotation")
    assert "Last 5:" in out and "16 Dec 11:00 Firm 3 Ltd (firm3.co.uk) · rotation" in out
    assert "Next rotation batch: about 1 firms due now" in out and "about 2 tomorrow" in out
    bot.handle_update(msg(111, "/today"))
    assert "so far" in sent[-1]["text"] and f"Forms sent (no CAPTCHA): 4 of {FORMS_CAP}" in sent[-1]["text"]
    # /approved then /unapproved: only the approval rows go; a separate stop stays
    bot.handle_update(msg(111, "/approved rotone.co.uk"))
    assert ctx.db.is_suppressed("domain", "rotone.co.uk")
    assert ctx.db.scalar("SELECT status FROM firms WHERE domain='rotone.co.uk'") == "approved"
    bot.handle_update(msg(111, "/unapproved https://www.rotone.co.uk/"))
    assert "no longer marked as approved" in sent[-1]["text"]
    assert not ctx.db.is_suppressed("domain", "rotone.co.uk")
    assert ctx.db.scalar("SELECT status FROM firms WHERE domain='rotone.co.uk'") == "contacted"
    bot.handle_update(msg(111, "/stop rottwo.co.uk"))
    bot.handle_update(msg(111, "/unapproved rottwo.co.uk"))
    assert "wasn't marked as approved" in sent[-1]["text"] and ctx.db.is_suppressed("domain", "rottwo.co.uk")
    bot.handle_update(msg(111, "/help"))
    assert "/forms" in sent[-1]["text"] and "/unapproved" in sent[-1]["text"]
    assert not any("TESTTOKEN" in m["text"] for m in sent)


def test_report_survives_empty_db(ctx):
    ctx.now = lambda: NOW
    r = daily_report(ctx)
    assert f"Forms filled (no CAPTCHA): 0 of {FORMS_CAP}" in r and "Rotation due tomorrow: about 0" in r
    assert "None yet today." in forms_text(ctx)
