"""Agent 4, task 4: safe HTML sends, fixed outcome buttons, Ray's confirm-first controls, /top_keywords,
/worst_keywords, /firm, and the 13:00 'forms behind pace' ping."""
import json
from datetime import datetime

import httpx

from leadbot.report import firm_text, keywords_text, midday_ping
from leadbot.telegram_bot import TelegramBot, TelegramNotifier, split_html
from tests.test_core_runtime import UK, msg
from tests.test_report import NOW, firm, msg_row

WED_1300 = datetime(2026, 12, 16, 13, 0, tzinfo=UK)


def bot(ctx, status=200, refuse_html=False):
    posts = []

    def handler(req):
        if req.url.path.endswith("/sendMessage"):
            body = json.loads(req.content)
            posts.append(body)
            if refuse_html and body.get("parse_mode") == "HTML":
                return httpx.Response(400, json={"ok": False, "description": "Bad Request: can't parse entities"})
        return httpx.Response(status, json={"ok": status == 200, "result": []})
    n = TelegramNotifier("TESTTOKEN", ctx.db, client=httpx.Client(transport=httpx.MockTransport(handler)))
    ctx.notifier = n
    ctx.db.kv_set("telegram_owner_id", "111")
    return TelegramBot(ctx, n, claim_code="x"), posts


def tap(b, posts, label="✅ Yes"):
    data = next(btn["callback_data"] for row in posts[-1]["reply_markup"]["inline_keyboard"] for btn in row
                if btn["text"] == label)
    b.handle_update({"update_id": 2, "callback_query": {"id": "q", "from": {"id": 111}, "data": data}})
    return posts[-1]["text"]


# ---------------------------------------------------------------- (1) reviewer findings
def test_split_html_keeps_pre_blocks_and_entities_whole():
    body = "\n".join(f"line {i} &amp; more &lt;text&gt; " + "x" * 60 for i in range(200))
    parts = split_html(f"<b>Title</b>\n<pre>{body}</pre>")
    assert len(parts) > 1 and all(len(p) <= 4000 for p in parts)
    for p in parts:
        assert p.count("<pre>") == p.count("</pre>")
        assert not p.rstrip("</pre>").endswith("&") and "&am\n" not in p
    one = split_html("<pre>" + "&amp;" * 1500 + "</pre>")          # one over-long line: cut between entities
    assert all(len(p) <= 4000 for p in one) and all(p.count("&") == p.count("&amp;") for p in one)


def test_html_refused_is_retried_as_plain_text(ctx):
    ctx.now = lambda: NOW
    b, posts = bot(ctx, refuse_html=True)
    ctx.notifier.send("<b>Acme &amp; Co</b>\n<pre>Hello &lt;Ray&gt;</pre>", html=True, buttons=[[("OK", "qdone:1")]])
    assert posts[0]["parse_mode"] == "HTML"
    assert "parse_mode" not in posts[1] and posts[1]["text"] == "Acme & Co\nHello <Ray>"
    assert posts[1]["reply_markup"]                                  # buttons kept on the retry


def test_outcome_buttons_only_accept_the_fixed_list(ctx):
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    fid = firm(ctx, "Out Ltd", "out.co.uk")
    for data in (f"outcome:{fid}:hacked", f"outcome:{fid}:interested;drop", "outcome:x:job", "outcome:99999:job"):
        b.handle_callback(data)
    assert ctx.db.scalar("SELECT COUNT(*) FROM outcomes") == 0
    b.handle_callback(f"outcome:{fid}:wrong_contact")
    b.handle_callback(f"outcome:{fid}:approved")
    assert [r["outcome"] for r in ctx.db.all("SELECT outcome FROM outcomes ORDER BY id")] == ["wrong_contact", "approved"]
    assert ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "approved"
    assert posts[-1]["text"] == "Noted: approved us (crossed off)."


# ---------------------------------------------------------------- (2) controls, confirm first
def test_forms_cap_needs_confirmation_and_respects_locked_limits(ctx):
    ctx.now = lambda: NOW
    lo = int(ctx.limits.get("forms", "start_per_day"))           # locked floor and ceiling from config/limits.yaml
    hi = int(ctx.limits.get("forms", "hard_cap_per_day"))
    t0 = ctx.tunables.get("forms", "per_day")
    up = min(hi, lo + 30)
    b, posts = bot(ctx)
    b.handle_update(msg(111, f"/forms_cap {up}"))
    assert f"Set forms per day to {up}?" in posts[-1]["text"] and ctx.tunables.get("forms", "per_day") == t0
    assert f"Today's cap is now {up}" in tap(b, posts) and ctx.tunables.get("forms", "per_day") == up
    b.handle_update(msg(111, "/forms_cap 100"))
    assert f"locked limits make that {lo}" in posts[-1]["text"]
    assert tap(b, posts, "✖️ Cancel") == "Cancelled. Nothing changed." and ctx.tunables.get("forms", "per_day") == up
    b.handle_update(msg(111, "/forms_cap 4000"))
    assert f"locked limits make that {hi}" in posts[-1]["text"]
    assert tap(b, posts, "✖️ Cancel") == "Cancelled. Nothing changed." and ctx.tunables.get("forms", "per_day") == up
    b.handle_update(msg(111, "/forms_cap 9000"))
    assert posts[-1]["text"].startswith("Send it like: /forms_cap ") and f"between {lo} and {hi}" in posts[-1]["text"]
    b.handle_update(msg(111, f"/forms_cap {up - 10}"))
    ctx.now = lambda: datetime(2026, 12, 16, 18, 30, tzinfo=UK)      # 30 minutes later: button too old
    assert "older than 10 minutes" in tap(b, posts) and ctx.tunables.get("forms", "per_day") == up


def test_pause_and_resume_forms(ctx):
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/pause_forms"))
    assert not ctx.forms_paused
    assert "paused" in tap(b, posts) and ctx.forms_paused
    b.handle_update(msg(111, "/resume_forms"))
    assert ctx.forms_paused
    assert "back on" in tap(b, posts) and not ctx.forms_paused
    b.handle_update({"update_id": 3, "callback_query": {"id": "q", "from": {"id": 999}, "data": "cfm:deadbeef"}})
    assert not ctx.forms_paused                                      # strangers' taps are ignored


def test_source_off_and_back_on(ctx):
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    before = ctx.tunables.get("sources", "osm")
    b.handle_update(msg(111, "/source osm off"))
    assert "is off" in tap(b, posts) and ctx.tunables.get("sources", "osm") == 0
    b.handle_update(msg(111, "/source osm on"))
    assert "is on" in tap(b, posts) and ctx.tunables.get("sources", "osm") == before
    b.handle_update(msg(111, "/source nonsense on"))
    assert posts[-1]["text"].startswith("Send it like: /source osm off") and "osm (on)" in posts[-1]["text"]
    if "places" in (ctx.tunables.get("sources") or {}):
        ctx.tunables.set(["sources", "places"], 0, "test")
        b.handle_update(msg(111, "/source places on"))
        assert "won't spend anything" in tap(b, posts)


def test_keyword_lists(ctx):
    ctx.now = lambda: NOW
    db = ctx.db
    db.execute("DELETE FROM keywords")
    for q, runs, found, ver in (("block management Hackney", 3, 40, 12), ("letting agent Ealing", 2, 30, 0),
                                ("managing agent N1", 4, 10, 5)):
        db.insert("INSERT INTO keywords(query, segment, source, runs, found, verified) VALUES (?,?,?,?,?,?)",
                  (q, "core", "brave", runs, found, ver))
    top = keywords_text(ctx, best=True)
    assert top.splitlines()[1] == " 12/40 · block management Hackney [brave, core]"
    worst = keywords_text(ctx, best=False)
    assert worst.splitlines()[1] == " 0/30 (2 runs) · letting agent Ealing [brave, core]"
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/worst_keywords"))
    assert "Weakest searches" in posts[-1]["text"]


def test_firm_summary(ctx):
    ctx.now = lambda: NOW
    db = ctx.db
    fid = firm(ctx, "Acme Blocks Ltd", "acmeblocks.co.uk", company_no="08123456", company_type="ltd",
               segment="core", fact_text="Acme Blocks manages 40 blocks in Hackney")
    msg_row(ctx, fid, "form", "first", "sent", "2026-12-02 10:00:00")
    msg_row(ctx, fid, "form", "rotation", "sent", "2026-12-16 10:00:00")
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
              (fid, "sales@constfix.co.uk", "noreply@reapit.net", "autoack", "2026-12-16 10:05:00"))
    t = firm_text(ctx, "https://www.acmeblocks.co.uk/contact")
    assert t.startswith("🏢 Acme Blocks Ltd (acmeblocks.co.uk)")
    assert "Status: contacted · channel: form · type: core" in t and "corporate ✓" in t
    assert "Last touches: 16 Dec form, 02 Dec form" in t and "Next rotation: Wed 30 Dec" in t
    assert "Replies: 0 · 1 automatic ignored" in t and "Fact: Acme Blocks manages 40 blocks" in t
    rej = firm(ctx, "Nope Lettings Ltd", "nope.co.uk", status="rejected", reject_reason="no target segment fit")
    assert "Why rejected: no target segment fit" in firm_text(ctx, "nope.co.uk")
    assert "Next rotation: none (rejected)" in firm_text(ctx, "nope.co.uk")
    assert firm_text(ctx, "Acme Blocks").startswith("🏢 Acme Blocks Ltd") and rej
    assert firm_text(ctx, "unknown.co.uk").startswith("Send it like")
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/firm acmeblocks.co.uk"))
    assert posts[-1]["text"].startswith("🏢 Acme Blocks Ltd")


# ---------------------------------------------------------------- (3) 13:00 ping
def test_midday_ping_only_when_behind(ctx):
    import math
    from leadbot.forms.submit import forms_window
    ctx.settings.dry_run = False
    ctx.now = lambda: WED_1300
    win = forms_window(ctx)                                      # forms run in their own window (24/7 since 15 Dec)
    t0 = int(win["start"][:2]) * 60 + int(win["start"][3:5])
    t1 = int(win["end"][:2]) * 60 + int(win["end"][3:5])
    target = int(ctx.limits.get("forms", "start_per_day"))
    ids = [firm(ctx, f"Done {i} Ltd", f"done{i}.co.uk") for i in range(62)]
    for i in ids:
        msg_row(ctx, i, "form", "first", "sent", "2026-12-16 09:00:00")
    for i in range(12):
        firm(ctx, f"Ready {i} Ltd", f"ready{i}.co.uk", status="verified")
    p = midday_ping(ctx)
    projected = round(62 * (t1 - t0) / (13 * 60 - t0))
    assert p == (f"⏱ 62 forms by 13:00, on track for ~{projected} today (target {target}). "
                 "Main limit: not enough form-ready firms (12 waiting).")
    for i in range(target):
        firm(ctx, f"More {i} Ltd", f"more{i}.co.uk", status="verified")
    ctx.db.insert("INSERT INTO events(ts, type, source, data) VALUES (?,?,?,?)",
                  ("2026-12-16 12:00:00", "forms_run", "forms", json.dumps({"per_hour": 20, "forms_found": 10})))
    assert midday_ping(ctx).endswith("Main limit: forms are slow (about 20 an hour).")
    ctx.db.kv_set("forms_paused", "1")
    assert midday_ping(ctx).endswith("Main limit: forms are paused (/resume_forms).")
    ctx.db.kv_set("forms_paused", "0")
    on_pace = math.ceil(0.9 * target * (13 * 60 - t0) / (t1 - t0))
    for i in range(on_pace - 62):                                # enough by 13:00 to be on pace: no ping
        j = firm(ctx, f"Late {i} Ltd", f"late{i}.co.uk")
        msg_row(ctx, j, "form", "first", "sent", "2026-12-16 12:30:00")
    assert midday_ping(ctx) is None
    if 5 not in win["days"]:
        ctx.now = lambda: datetime(2026, 12, 19, 13, 0, tzinfo=UK)    # Saturday
        assert midday_ping(ctx) is None


def test_midday_ping_sent_once_from_tick(ctx):
    ctx.settings.dry_run = False
    ctx.now = lambda: datetime(2026, 12, 16, 12, 59, tzinfo=UK)
    b, posts = bot(ctx)
    b.tick()                                    # first run: sets the queue marker only
    b.tick()
    assert posts == []
    ctx.now = lambda: WED_1300
    b.tick()
    b.tick()
    pings = [p for p in posts if p["text"].startswith("⏱")]
    assert len(pings) == 1 and "Main limit: not enough form-ready firms (0 waiting)" in pings[0]["text"]
