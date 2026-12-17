"""Live tab: real-time feed + today's counters (read-only, owner-only, never cached, indexed time filters)."""
import json

import pytest
from datetime import datetime

from leadbot.webapp import data, live
from leadbot.webapp.data import UK
from tests.test_webapp import TOKEN, get, init_data, live as live_server, limits  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UK)          # Tuesday, window 08:00-17:30


def seed(ctx):
    db, dd = ctx.db, ctx.settings.data_dir
    shots = dd / "screenshots" / "forms" / "2026-12-15"
    shots.mkdir(parents=True, exist_ok=True)
    png = shots / "1-acme-after.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)

    def firm(name, dom, status="contacted"):
        return db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                         (name, dom, f"https://{dom}/", "test", status))

    def msg(fid, channel, kind, status, t, reason=None, shot=None, subject=None):
        return db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, sent_at, created_at, "
                         "screenshot_path, subject) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (fid, channel, kind, "SECRET-BODY", status, reason, t if status != "dry_run" else None, t,
                          shot, subject))
    a, b, c, d = (firm(n, f"live-{n.split()[0].lower()}.co.uk") for n in
                  ("Acme Blocks Ltd", "Beta Lettings Ltd", "Gamma Homes Ltd", "Delta Ltd"))
    ids = {"proof": msg(a, "form", "first", "sent", "2026-12-15 14:50:00", shot=str(png)),
           "rot": msg(b, "form", "rotation", "sent", "2026-12-15 14:40:00"),
           "unconf": msg(c, "form", "first", "failed", "2026-12-15 14:30:00", "no success message seen"),
           "fail": msg(d, "form", "first", "failed", "2026-12-15 14:20:00", "error or validation message"),
           "email": msg(b, "email", "first", "sent", "2026-12-15 13:00:00", subject="Repairs contractor for Beta"),
           "old": msg(a, "form", "first", "sent", "2026-12-13 10:00:00"),
           "dry": msg(d, "form", "first", "dry_run", "2026-12-15 12:00:00")}
    for fid, cat, t in ((c, "approved", "2026-12-15 14:55:00"), (a, "autoack", "2026-12-15 14:51:00")):
        db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, snippet, received_at) VALUES (?,?,?,?,?,?)",
                  (fid, "sales@constfix.co.uk", "x@y.co.uk", cat, "We've added you" if cat == "approved" else "Thanks", t))
    for typ, fid, data_, t in (("verified", a, {"channel": "form"}, "2026-12-15 09:00:00"),
                               ("verified", b, {"channel": "email"}, "2026-12-15 09:01:00"),
                               ("verified", d, {"channel": "none"}, "2026-12-15 09:02:00"),
                               ("approved", c, {"why": "reply"}, "2026-12-15 14:55:01"),
                               ("opt_out", d, {}, "2026-12-15 11:00:00"),
                               ("paused", None, None, "2026-12-15 10:00:00"),
                               ("resumed", None, None, "2026-12-15 10:05:00"),
                               ("golive", None, None, "2026-12-15 08:30:00"),
                               ("job_failed", None, {"job": "x"}, "2026-12-15 12:00:00")):
        db.execute("INSERT INTO events(type, firm_id, source, data, ts) VALUES (?,?,?,?,?)",
                   (typ, fid, "sales@constfix.co.uk" if typ == "placement_spam" else None,
                    json.dumps(data_) if data_ is not None else None, t))
    for res, t in (("inbox", "2026-12-15 12:30:00"), ("spam", "2026-12-15 12:31:00")):
        db.insert("INSERT INTO placement_tests(mailbox, seed, token, sent_at, checked_at, result) VALUES (?,?,?,?,?,?)",
                  ("sales@constfix.co.uk", "adzopank@gmail.com", f"CF{res}", t, t, res))
    return ids


def test_feed_and_counters(ctx):
    ids = seed(ctx)
    d = live.live(data.connect_ro(ctx.settings.db_path), limits(ctx), NOW, False, ctx.settings.data_dir)
    c = d["counters"]
    cap = limits(ctx)["email"]["sales_mailbox"]["per_weekday"][NOW.weekday()]     # Ray 16 Dec: 80 a weekday
    assert (c["forms"], c["forms_target"], c["emails"], c["emails_cap"]) == (3, 500, 1, cap)   # sent + unconfirmed
    assert c["email_window"] == "08:00–12:00" and c["email_window_open"] is False       # 15:00: emails done for today
    assert c["window_open"] is True and c["window"] == "08:00–17:30"
    items = d["items"]
    texts = [i["text"] for i in items]
    assert texts[:2] == ["Crossed off: Gamma Homes Ltd approved us", "Reply: Gamma Homes Ltd approved us"]  # newest first
    first_form = next(i for i in items if i["text"] == "Form sent: Acme Blocks Ltd")
    assert first_form["proof_id"] == ids["proof"] and first_form["time"] == "14:50" and first_form["site"].startswith("https")
    assert next(i for i in items if i["text"] == "Form sent: Beta Lettings Ltd")["sub"] == "2-week rotation"
    assert "not confirmed" in next(i for i in items if i["text"] == "Form sent: Gamma Homes Ltd")["sub"]
    assert next(i for i in items if i["text"] == "Form failed: Delta Ltd")["grey"] is True
    assert next(i for i in items if i["text"].startswith("Email sent: Beta"))["sub"] == "Repairs contractor for Beta"
    auto = next(i for i in items if "automatic reply" in i["text"])
    assert auto["grey"] is True
    assert "Ready for a form: Acme Blocks Ltd" in texts and "Ready for email: Beta Lettings Ltd" in texts
    assert not any("Delta" in t and t.startswith("Ready") for t in texts)                # channel none: not shown
    assert {"Bot paused", "Bot resumed", "Went live: forms and emails really go out"} <= set(texts)
    assert "Crossed off: Delta Ltd asked us to stop" in texts
    assert {"Spam check: inbox", "Spam check: spam"} <= set(texts)
    assert sum(1 for i in items if i["text"] == "Form sent: Acme Blocks Ltd") == 1        # 13 Dec one is too old
    assert not any("dry run" in t.lower() for t in texts if t.startswith("Form"))          # live mode: no dry-run rows
    body = json.dumps(d)
    assert "SECRET-BODY" not in body and "adzopank@gmail.com" not in body and "adz***@gmail.com" in body
    assert "job_failed" not in body and str(ctx.settings.data_dir) not in body


def test_dry_run_window_and_limit(ctx):
    seed(ctx)
    conn = data.connect_ro(ctx.settings.db_path)
    d = live.live(conn, limits(ctx), NOW, True, None)
    assert d["counters"]["forms"] == 1 and d["counters"]["dry_run"] is True
    assert any(i["text"] == "Form filled (dry run): Delta Ltd" for i in d["items"])
    assert not any(i["text"].startswith("Form sent") for i in d["items"])
    assert live.counters(conn, limits(ctx), datetime(2026, 12, 15, 18, 0, tzinfo=UK), False)["window_open"] is False
    assert live.counters(conn, limits(ctx), datetime(2026, 12, 19, 10, 0, tzinfo=UK), False)["window_open"] is False
    for i in range(80):
        ctx.db.execute("INSERT INTO events(type, firm_id, data, ts) VALUES ('verified', 1, ?, ?)",
                       (json.dumps({"channel": "form"}), f"2026-12-15 13:{i % 60:02d}:00"))
    assert len(live.feed(conn, limits(ctx), NOW, False)) == 60


def test_queries_use_time_indexes(ctx):
    conn = data.connect_ro(ctx.settings.db_path)
    for sql, p in (("SELECT * FROM messages m WHERE m.status IN ('sent','failed') AND m.sent_at>=? "
                    "ORDER BY m.sent_at DESC LIMIT 60", ("2026-12-14",)),
                   ("SELECT * FROM replies r WHERE r.received_at>=? ORDER BY r.received_at DESC LIMIT 60", ("2026-12-14",)),
                   ("SELECT * FROM events e WHERE e.type IN ('verified','approved') AND e.ts>=? "
                    "ORDER BY e.ts DESC LIMIT 60", ("2026-12-14",))):
        plan = " ".join(str(tuple(r)) for r in conn.execute("EXPLAIN QUERY PLAN " + sql, p))
        assert "USING INDEX" in plan or "USING COVERING INDEX" in plan, plan


def test_live_route_owner_only_and_never_cached(live_server, ctx):
    base, _ = live_server
    seed(ctx)
    assert get(base + "/api/live")[0] == 403
    h = {"X-Telegram-Init-Data": init_data()}
    code, hdr, body = get(base + "/api/live", h)
    assert code == 200 and hdr["Cache-Control"] == "no-store" and TOKEN not in body
    n = len(json.loads(body)["items"])
    ctx.db.execute("INSERT INTO events(type, ts) VALUES ('forms_paused', '2026-12-15 14:59:00')")
    d = json.loads(get(base + "/api/live", h)[2])
    assert d["items"][0]["text"] == "Forms paused" and len(d["items"]) == min(60, n + 1)   # fresh every call


def test_live_tab_renders_headless(live_server, ctx):
    """Real page in headless Chromium: Live tab first while the window is open, feed + counters, no page errors."""
    pw = pytest.importorskip("playwright.sync_api")
    base, _ = live_server
    seed(ctx)
    ctx.db.queue_for_ray("portal", "Register: London Tenders Portal", "Free. Copy-ready answers: send /sheet ltp.",
                         "https://www.londontenders.org/")
    ctx.db.kv_set("portal_sheet:ltp", "ConstFix Ltd\nCompany no. 12550743")
    stub = ("window.Telegram={WebApp:{initData:%s,ready(){},expand(){},colorScheme:'dark',openLink(){},"
            "themeParams:{}}};" % json.dumps(init_data()))
    errors = []
    try:
        p = pw.sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as e:                                       # no browser in this environment
        pytest.skip(f"no headless browser: {e}")
    try:
        page = browser.new_page(viewport={"width": 360, "height": 740})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/telegram-web-app.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=stub))
        page.goto(base + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".hero", timeout=15000)
        # DESIGNER 17 Dec: the app opens on Home (today's accepted forms first); Live is a tab in the bottom bar
        assert page.locator("#tabs button > span:not(.badge)").all_inner_texts() == ["Home", "Live", "Leads", "Calls", "More"]
        page.wait_for_selector(".hero .n b", timeout=15000)
        page.locator("#tabs button", has_text="Live").click()
        page.wait_for_selector(".feed li", timeout=15000)
        text = page.locator("#main").inner_text()
        low = text.lower()                                        # card titles are upper-cased by CSS
        assert "forms today" in low and "/ 500" in text and "emails today" in low
        assert "Crossed off: Gamma Homes Ltd approved us" in text and "refreshes every 15 s" in text
        assert page.locator(".feed li").count() >= 10
        page.locator("#tabs button", has_text="Leads").click()
        page.wait_for_timeout(300)
        assert "warm leads" in page.locator("#main").inner_text().lower()
        page.locator("[data-lseg=tenders]").click()                 # DESIGNER: Leads is split into Warm / Replies /
        page.wait_for_timeout(200)                                  # Suppliers / Tenders
        page.locator("summary", has_text="Copy-ready answers").click()
        assert "Company no. 12550743" in page.locator("details pre").first.inner_text()
        assert not errors, errors
    finally:
        browser.close()
        p.stop()
