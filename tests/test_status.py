"""Agent 4, task 5: hygiene line + /dups, unconfirmed / given-up / blocking-field lines, /status, grouped /help."""
import json

from leadbot.report import _blocking_fields, ch_bulk_line, daily_report, forms_text, status_text
from tests.test_controls import bot
from tests.test_core_runtime import msg
from tests.test_report import NOW, firm, seed
from leadbot.config import ROOT as _ROOT
from leadbot.limits import Limits as _Limits
FORMS_CAP = int(_Limits(_ROOT / "config" / "limits.yaml").get("forms", "start_per_day"))  # Ray 15 Dec: 500 a day


def ev(ctx, typ, data, ts="2026-12-16 15:00:00"):
    ctx.db.insert("INSERT INTO events(ts, type, source, data) VALUES (?,?,?,?)", (ts, typ, "forms", json.dumps(data)))


def test_hygiene_line_and_dups(ctx, monkeypatch):
    import leadbot.hygiene as H
    calls = []
    monkeypatch.setattr(H, "summary", lambda c, days=1: calls.append(days) or
                        f"🧹 Duplicates: 4 firms merged (+1 new) · days={days}\n   Acme → same as Acme Lettings")
    ctx.now = lambda: NOW
    r = daily_report(ctx)
    assert "🧹 Duplicates: 4 firms merged (+1 new) · days=1" in r and "same as Acme Lettings" not in r
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/dups"))
    assert calls[-1] == 7 and "same as Acme Lettings" in posts[-1]["text"]
    monkeypatch.setattr(H, "summary", lambda c, days=1: 1 / 0)
    assert "Forms filled" in daily_report(ctx)                   # a broken hook never blocks the report


def test_given_up_and_blocking_fields(ctx):
    seed(ctx)
    ctx.settings.dry_run = False
    for reason in ("required fields we can't fill honestly: Property address, Are you a landlord or tenant? "
                   "(no fitting option: Landlord, Tenant), Postcode",
                   "required fields we can't fill honestly: Your address",
                   "required fields we can't fill honestly: I am a... (no fitting option: Buyer, Seller)",
                   "required fields we can't fill honestly: Budget"):
        ev(ctx, "form_skipped", {"reason": reason})
    ev(ctx, "form_skipped", {"reason": "x", "fields": ["Upload your CV"]})
    ev(ctx, "forms_run", {"field_skips": {"Property address": 2}})
    for detail in ("no success message seen", "no success message seen", "error message shown"):
        ev(ctx, "form_given_up", {"reason": f"gave up: form failed twice ({detail})"})
    r = daily_report(ctx)
    assert "   Blocked by: required property address 4, landlord/tenant-only dropdown 2, budget / price 1" in r
    assert "gave up on 3 forms (failed twice: no success message seen 2, failed twice: error message shown 1)" in r
    f = forms_text(ctx)
    assert "Blocked by: required property address 4" in f and "Gave up on: 3" in f
    assert _blocking_fields({"reason": "no form"}) == []


def test_status_shows_mode_tickbox_cap_rate_supply_and_sources(ctx):
    ctx.now = lambda: NOW
    db = ctx.db
    ctx.settings.allow_privacy_tickbox = True
    for _ in range(30):
        db.execute("INSERT INTO events(ts, type) VALUES (datetime('now','-5 minutes'), 'verified')")
    db.execute("INSERT INTO events(ts, type) VALUES (datetime('now','-40 minutes'), 'rejected')")
    for i in range(3):
        firm(ctx, f"Ready {i} Ltd", f"ready{i}.co.uk", status="verified")
    s = status_text(ctx)
    lines = s.splitlines()
    assert lines[0] == "⚙️ Running · 🧪 DRY RUN: nothing really sent · forms on"
    assert "Privacy tick-boxes: YES: privacy-consent boxes only, never marketing" in s
    assert f"Forms cap today: {FORMS_CAP} · done so far: 0" in s and "Checking: 2.0 firms a minute (last 15 min)" in s
    assert "Form-ready firms waiting: 3 new + about 0 rotation due" in s
    assert "CH bulk file: not loaded yet" in s
    src_line = next(l for l in lines if l.startswith("Sources on: "))
    for name, w in (ctx.tunables.get("sources") or {}).items():
        assert (f"{name} {float(w):g}" in src_line) if float(w or 0) > 0 else (name in src_line.split("off: ")[1])
    ctx.settings.dry_run = False
    ctx.settings.allow_privacy_tickbox = False
    db.kv_set("forms_paused", "1")
    s = status_text(ctx)
    assert "🟢 LIVE: really sending · forms paused (/resume_forms)" in s
    assert "NO: forms with a required tick box are skipped" in s
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/status"))
    assert posts[-1]["text"].startswith("⚙️")


def test_ch_bulk_progress_line(ctx):
    db = ctx.db
    db.kv_set("ch_bulk_load", json.dumps({"snapshot": "2026-12-01", "urls": ["a", "b", "c", "d"], "part": 1,
                                          "row": 5, "rows": 1234567, "kept": 8400}))
    assert ch_bulk_line(ctx) == "CH bulk file: loading part 2 of 4 (1,234,567 rows read, 8,400 kept)"
    db.kv_set("ch_bulk_load", "")
    db.kv_set("ch_bulk_snapshot", "2026-12-01")
    from leadbot.finder import ch_bulk
    db.kv_set(ch_bulk.NAME_RULES_KEY, ch_bulk.NAME_RULES_VERSION)   # loaded under today's name rule (no re-read)
    ch_bulk.ensure_table(ctx)
    for i in range(4):
        db.execute("INSERT INTO ch_bulk(company_no, name, state) VALUES (?,?,?)",
                   (f"0{i}", f"Co {i}", "done" if i == 0 else "new"))
    assert ch_bulk_line(ctx) == "CH bulk file: loaded (2026-12-01) · 4 companies, 1 looked up (25%)"


def test_help_is_short_and_grouped(ctx):
    """TG1 17 Dec (Ray): every command with a one-line description now (tests/test_tg1_commands.py checks that all
    are there) - still one message, grouped."""
    ctx.now = lambda: NOW
    b, posts = bot(ctx)
    b.handle_update(msg(111, "/help"))
    h = posts[-1]["text"]
    assert h.startswith("Daily") and "\nControls" in h and "\nLookups" in h and "\nCrossing off" in h
    assert len(h) < 3000 and len(h.splitlines()) <= 50
    for c in ("/today", "/forms", "/week", "/queue", "/status", "/pause_forms", "/forms_cap", "/source", "/golive",
              "/mailcheck", "/firm", "/top_keywords", "/dups", "/approved", "/unapproved", "/stop"):
        assert c in h, c
