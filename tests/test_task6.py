"""Agent 4, task 6: blockers in plain words, '➕ Also:' line (report stays short), portals, /portal_done, /warm,
and the go-live check after /golive's restart."""
import json

import leadbot.telegram_bot as TB
from leadbot.report import daily_report, forms_blockers_today, forms_text, warm_text
from tests.test_controls import bot
from tests.test_core_runtime import msg
from tests.test_report import NOW, SALES, firm, seed


def ev(ctx, typ, data, ts="2026-12-16 15:00:00"):
    ctx.db.insert("INSERT INTO events(ts, type, source, data) VALUES (?,?,?,?)", (ts, typ, "forms", json.dumps(data)))


def test_blockers_from_forms_runs_in_plain_words(ctx, monkeypatch):
    seed(ctx)
    ctx.settings.dry_run = False
    ev(ctx, "forms_run", {"blocked_by": {"captcha": 9, "property_address": 5, "who_are_you": 3, "file_upload": 1}})
    ev(ctx, "forms_run", {"blocked_by": {"property_address": 2, "privacy_tick": 4}})
    ev(ctx, "forms_run", {"blocked_by": {"property_address": 50}}, ts="2026-12-15 10:00:00")     # yesterday
    assert forms_blockers_today(ctx) == [("property address", 7), ("privacy tick box", 4),
                                         ("'are you a landlord/tenant' choice", 3)]
    r = daily_report(ctx)
    assert "   Blocked by: property address 7, privacy tick box 4, 'are you a landlord/tenant' choice 3" in r
    assert "Blocked by: property address 7" in forms_text(ctx)
    import leadbot.forms.submit as S                                   # agent 2's helper wins when it exists
    monkeypatch.setattr(S, "forms_blockers", lambda c, days: {"multi_step": 6, "captcha": 99}, raising=False)
    assert forms_blockers_today(ctx) == [("multi-step form", 6)]


def test_report_stays_short_with_every_optional_line(ctx, monkeypatch):
    import leadbot.deliverability as D
    import leadbot.hygiene as H
    import leadbot.portals as P
    seed(ctx)
    ctx.settings.dry_run = False
    ctx.db.kv_set("paused", "1")
    ctx.db.kv_set("forms_paused", "1")
    monkeypatch.setattr(D, "report_line", lambda c: "📬 Deliverability: SPF ✓ DKIM ✓ DMARC ✓ · spam checks 14d: 9 inbox")
    monkeypatch.setattr(H, "summary", lambda c, days=1: "🧹 Duplicates: 4 merged (+1 new)\n   detail")
    monkeypatch.setattr(P, "summary", lambda c: "🏛 Supplier portals: 2 registered, 1 waiting for you\n   Waiting: X")
    ev(ctx, "form_given_up", {"reason": "gave up: form failed twice (no success message seen)"})
    ev(ctx, "forms_run", {"blocked_by": {"postcode": 2}})
    health = {"overall": "amber", "lights": {SALES: "amber"}, "caps_tomorrow_total": 55,
              "mailboxes": {SALES: {"cap_today": 50}}}
    r = daily_report(ctx, health=health)
    lines = r.splitlines()
    assert len(lines) <= 25, len(lines)
    also = lines[-1]
    assert also.startswith("➕ Also: ") and "🧹 Duplicates: 4 merged (+1 new)" in also and "detail" not in r
    assert "🏛 Supplier portals: 2 registered, 1 waiting for you" in also and "Waiting: X" not in r
    assert "next sending day's email cap 55" in also and "gave up on 1 forms" in also
    assert "📬 Deliverability: SPF ✓" in also                         # all fine -> folded into Also
    assert "Email health: amber" in r and "⏸ Bot is PAUSED (/resume) · Forms are paused (/resume_forms)" in r
    monkeypatch.setattr(D, "report_line", lambda c: "📬 Deliverability: SPF ✗ DKIM ✓ DMARC ⚠ · listed on 1")
    r = daily_report(ctx, health=health)
    assert any(l.startswith("📬 Deliverability: SPF ✗") for l in r.splitlines()[:-1])   # problems get their own line


def test_portal_done_command(ctx):
    import leadbot.portals as P
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    key = P.PORTALS[0].key
    b.handle_update(msg(111, f"/portal_done {key}"))
    assert posts[-1]["text"].startswith(f"✅ {P.PORTALS[0].name}: marked as registered")
    assert ctx.db.kv_get(f"portal_done:{key}")
    b.handle_update(msg(111, "/portal_done nope"))
    assert posts[-1]["text"].startswith("Send it like: /portal_done") and key in posts[-1]["text"]


def test_warm_command_lists_by_stage_with_buttons(ctx):
    ctx.now = lambda: NOW
    db = ctx.db
    a = firm(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk")
    c = firm(ctx, "Gamma Lets Ltd", "gammalets.co.uk")
    for fid, cat, when in ((a, "certs", "2026-12-16 09:00:00"), (c, "interested", "2026-12-10 09:00:00")):
        db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, snippet, category, received_at) "
                  "VALUES (?,?,?,?,?,?,?)", (fid, SALES, "x@y.co.uk", "Re: repairs", "Please send your insurance", cat,
                                             when))
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
              (c, "email", "reply", "x", "sent", "2026-12-10 10:00:00"))
    text, cards = warm_text(ctx)
    assert text.startswith("🤝 Warm leads: 2")
    assert len(cards) == 2 and all(any(b[1].startswith("warm_stage:") for row in bs for b in row) for _, bs in cards)
    first_rows = [b for row in cards[0][1] for b in row]
    assert any(d.startswith("warm_done:") or d.startswith("warm_draft:") for _, d in first_rows)
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/warm"))
    assert posts[-3]["text"].startswith("🤝 Warm leads: 2") and posts[-1]["reply_markup"]
    data = posts[-1]["reply_markup"]["inline_keyboard"][-1][0]["callback_data"]
    b.handle_update({"update_id": 9, "callback_query": {"id": "q", "from": {"id": 111}, "data": data}})
    assert posts[-1]["text"].startswith("Marked approved")


def test_golive_check_runs_once_after_the_restart(ctx, monkeypatch):
    import leadbot.golive_check as G
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    ctx.settings.data_dir = ctx.settings.data_dir           # secrets.env goes in the test data dir
    b.handle_update(msg(111, "/golive"))
    assert "Going LIVE" in posts[-1]["text"]
    runs = []
    monkeypatch.setattr(G, "run", lambda c=None: runs.append(1) or [
        ("1 live mode", "PASS", "dry_run=False"), ("3 spam check today", "WARN", "none yet"),
        ("6 no info@ / 020 8144 8113", "PASS", "0 messages")])
    b.tick()
    assert runs == []                                       # same process as the /golive: waits for the restart
    monkeypatch.setattr(TB, "BOOT", "newproc1")             # the restarted process
    b.tick()
    b.tick()
    assert runs == [1]
    out = posts[-1]["text"]
    assert out.startswith("🚀 Go-live check:") and "✅ PASS 1 live mode" in out and "⚠️ WARN 3 spam check" in out
    assert out.endswith("ALL GOOD")
    b.handle_update(msg(111, "/dryrun"))
    assert ctx.db.kv_get("golive_check_pending") == ""


def test_weekly_has_win_report_and_survives_its_errors(ctx, monkeypatch):
    import leadbot.warm as W
    from leadbot.report import weekly_report
    seed(ctx)
    monkeypatch.setattr(W, "win_report", lambda c, days=7, compact=False:
                        f"🏆 Approved us this week: 2 (Acme, Beta) compact={compact}\n   Replies → approved (90 days): 2 of 9 (22%)")
    r = weekly_report(ctx)
    assert "🏆 Approved us this week: 2 (Acme, Beta) compact=True" in r and "2 of 9 (22%)" in r
    assert len(r.splitlines()) <= 25
    monkeypatch.setattr(W, "win_report", lambda c, days=7, compact=False: 1 / 0)
    assert weekly_report(ctx).startswith("📅 Week to")
