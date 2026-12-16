import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import httpx
from leadbot.telegram_bot import TelegramBot, TelegramNotifier
from leadbot import main as M

UK = ZoneInfo("Europe/London")

def make_bot(ctx, sent):
    def handler(req):
        if req.url.path.endswith("/sendMessage"):
            sent.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": []})
    n = TelegramNotifier("TESTTOKEN", ctx.db, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ctx.notifier = n
    return TelegramBot(ctx, n, claim_code="blue-lamp-42")

def msg(user, text):
    return {"update_id": 1, "message": {"text": text, "from": {"id": user}, "chat": {"id": user}}}

def test_claim_and_ignore_strangers(ctx):
    sent = []
    bot = make_bot(ctx, sent)
    bot.handle_update(msg(999, "/start wrong"))
    assert ctx.db.kv_get("telegram_owner_id") is None
    bot.handle_update(msg(111, "/start blue-lamp-42"))
    assert ctx.db.kv_get("telegram_owner_id") == "111"
    bot.handle_update(msg(999, "/pause"))          # stranger ignored
    assert not ctx.paused

def test_pause_stops_jobs_within_a_tick(ctx):   # launch test (h)
    sent = []
    bot = make_bot(ctx, sent)
    ctx.db.kv_set("telegram_owner_id", "111")
    ran = []
    job = M.Job("x", lambda c: ran.append(1), every=timedelta(seconds=1))
    ctx.now = lambda: datetime(2026, 12, 16, 10, 0, tzinfo=UK)
    assert job.due(ctx)
    bot.handle_update(msg(111, "/pause"))
    assert ctx.paused and not job.due(ctx)
    assert all(not j.due(ctx) for j in M.jobs() if j.pausable)
    bot.handle_update(msg(111, "/resume"))
    assert not ctx.paused

def test_stop_domain_and_budget(ctx):
    sent = []
    bot = make_bot(ctx, sent)
    ctx.db.kv_set("telegram_owner_id", "111")
    bot.handle_update(msg(111, "/stop https://www.acme-blocks.co.uk/contact"))
    assert ctx.db.is_suppressed("domain", "acme-blocks.co.uk")
    bot.handle_update(msg(111, "/budget 50"))
    assert ctx.budget.cap_usd == 50
    bot.handle_update(msg(111, "/budget 5000"))
    assert ctx.budget.cap_usd == 300     # hard ceiling from locked limits

def test_daily_report_and_brain_empty(ctx):
    from leadbot.report import daily_report
    from leadbot.brain import weekly, source_trial_report
    ctx.now = lambda: datetime(2026, 12, 16, 18, 0, tzinfo=UK)
    r = daily_report(ctx)
    assert "DRY RUN" in r and "Leads today:" in r
    assert "Weekly learning" in weekly(ctx)
    assert "Paid vs free" in source_trial_report(ctx)

def test_send_window(ctx):
    ctx.now = lambda: datetime(2026, 12, 19, 10, 0, tzinfo=UK)   # Saturday
    assert not M._in_window(ctx)
    ctx.now = lambda: datetime(2026, 12, 16, 7, 59, tzinfo=UK)
    assert not M._in_window(ctx)
    ctx.now = lambda: datetime(2026, 12, 16, 9, 0, tzinfo=UK)
    assert M._in_window(ctx)


def test_forms_job_follows_the_forms_window_email_keeps_send_window(ctx):
    """Ray 15 Dec 17:40: forms 24/7. The forms job is gated by forms.window; warm by send_window; cold email
    (send/prospects) by email.cold_window, which falls back to send_window when unset."""
    from leadbot.forms.submit import forms_window
    win = forms_window(ctx)
    by_name = {j.name: j for j in M.jobs()}
    assert by_name["forms"].when is M._in_forms_window
    for name in ("send", "prospects"):                    # IMP4 (Ray 16 Dec): cold email 08:00-12:00 (email.cold_window)
        assert by_name[name].when is M._in_email_window, name
    assert by_name["warm"].when is M._in_window
    for when in (datetime(2026, 12, 19, 10, 0, tzinfo=UK), datetime(2026, 12, 16, 3, 0, tzinfo=UK),
                 datetime(2026, 12, 16, 23, 59, tzinfo=UK), datetime(2026, 12, 16, 9, 0, tzinfo=UK)):
        ctx.now = lambda when=when: when
        inside = when.weekday() in win["days"] and win["start"] <= f"{when:%H:%M}" < win["end"]
        assert M._in_forms_window(ctx) == inside, when
        assert not M._in_window(ctx) or (when.weekday() < 5 and "08:00" <= f"{when:%H:%M}" <= "17:30")
