"""Agent 7: read-only data-quality audit (python -m leadbot.audit)."""
import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from leadbot import audit

TODAY = date(2026, 12, 15)          # a Tuesday
GOOD_PAGE = "<html><body><h1>Oak Block Management</h1><p>" + "We manage blocks of flats across north London. " * 20 \
            + "</p></body></html>"


def add(ctx, name, domain, status="verified", **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "test", "status": status,
            "is_corporate": 1, **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         list(cols.values()))


def cache(ctx, url, html):
    d = ctx.settings.cache_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / (hashlib.sha256(url.encode()).hexdigest() + ".json")).write_text(
        json.dumps({"url": url, "final_url": url, "status": 200, "text": html, "blocked": False, "error": None}))


def ray_rows(ctx, days_ago_counts: dict[int, int]):
    for days_ago, n in days_ago_counts.items():
        d = (TODAY - timedelta(days=days_ago)).isoformat()
        for i in range(n):
            ctx.db.insert("INSERT INTO contact_history(domain, channel, contacted_on, source) VALUES (?,?,?,?)",
                          (f"ray{days_ago}-{i}.co.uk", "email_ray", d, "ray_sent"))


FORM_OK = '{"has_form": true, "form_kind": "general", "captcha": false}'


def clean(ctx):
    add(ctx, "Oak Block Management Ltd", "oakblocks.co.uk", channel="form", form_url="https://oakblocks.co.uk/contact",
        form_notes=FORM_OK, fact_text="Oak Block Management manages 40 blocks across Hackney",
        fact_quote="We manage 40 blocks across Hackney.", company_no="08111111", phones='["442079460001"]')
    cache(ctx, "https://oakblocks.co.uk/", GOOD_PAGE)
    ray_rows(ctx, {1: 120, 2: 150, 5: 140, 6: 160, 7: 90})
    ctx.db.kv_set("ray_sync:ok_at", datetime.now(timezone.utc).isoformat())
    ctx.db.kv_set("ray_inbox:ok_at", datetime.now(timezone.utc).isoformat())


def results(ctx):
    db = audit.RODB(ctx.settings.db_path)
    return {r.n: r for r in audit.run(db, ctx.settings.cache_dir, TODAY)}


def test_all_pass_on_clean_data(ctx):
    clean(ctx)
    res = results(ctx)
    assert [n for n, r in res.items() if r.is_warn] == []
    text = audit.report(list(res.values()))
    assert "Summary: 8 PASS, 0 WARN" in text and "[PASS] 5." in text and "14/12:120" in text


def test_every_check_finds_its_problem(ctx):
    clean(ctx)
    # 1. a client / do-not-contact firm that slipped through as verified
    add(ctx, "R&R Block Management", "rrblocks.co.uk", channel="form", form_url="https://rrblocks.co.uk/c",
        form_notes=FORM_OK)
    add(ctx, "Neutral Name Lettings", "urang.co.uk", channel="email")                       # client domain
    # 2. unmarked duplicates
    add(ctx, "Elm Lettings", "elmlettings.co.uk", company_no="07123456", channel="email")
    add(ctx, "Elm Block Management", "elmblocks.co.uk", company_no="7123456", status="contacted", channel="form")
    # 3. form-ready but not really
    add(ctx, "No Url Lettings", "nourl.co.uk", channel="form", form_notes=FORM_OK)
    add(ctx, "Captcha Lettings", "captchalets.co.uk", channel="form", form_url="https://captchalets.co.uk/c",
        form_notes='{"has_form": true, "captcha": true, "captcha_kind": ["recaptcha"]}')
    add(ctx, "Valuation Only", "valuationonly.co.uk", channel="form", form_url="https://valuationonly.co.uk/v",
        form_notes='{"has_form": true, "form_kind": "valuation"}')
    # 4. sent but still verified
    sent = add(ctx, "Sent Already Ltd", "sentalready.co.uk", channel="email")
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (sent, "email", "first", "x", "sent", "2026-12-14 10:00:00"))
    # 6. Ray emailed a form-ready firm 3 days ago
    add(ctx, "Ray Knows Them Ltd", "rayknows.co.uk", channel="form", form_url="https://rayknows.co.uk/c",
        form_notes=FORM_OK)
    ctx.db.insert("INSERT INTO contact_history(domain, channel, contacted_on, source) VALUES (?,?,?,?)",
                  ("rayknows.co.uk", "email_ray", (TODAY - timedelta(days=3)).isoformat(), "ray_sent"))
    # 7. boilerplate fact
    add(ctx, "Gardiner Residential", "gardiners.co.uk", channel="email",
        fact_text="Gardiner Resi Ltd is covered by the Propertymark Client Money Protection scheme",
        fact_quote="Gardiner Resi Ltd is covered by the Propertymark Client Money Protection scheme.")
    # 8. parked and tiny homepages
    add(ctx, "Parked Lettings", "parkedlets.co.uk", status="found")
    cache(ctx, "https://parkedlets.co.uk/", "<html><h1>This domain is for sale!</h1><p>Buy this domain</p></html>")
    add(ctx, "Tiny Lettings", "tinylets.co.uk", status="found")
    cache(ctx, "https://tinylets.co.uk/", "<html><p>Coming</p></html>")
    res = results(ctx)
    assert res[1].count == 2 and any("R AND R" in e for e in res[1].examples) and \
        any("urang.co.uk" in e for e in res[1].examples)
    assert res[2].count == 1 and "same company 07123456" in res[2].examples[0]
    assert res[3].count == 3 and {e.split(": ")[1].split(" (")[0] for e in res[3].examples} == \
        {"no form_url", "CAPTCHA noted", "form_kind 'valuation'"}
    assert res[4].count == 1 and "Sent Already" in res[4].examples[0]
    assert not res[5].is_warn
    assert res[6].count == 1 and "Ray emailed 1×" in res[6].examples[0]
    assert res[7].count == 1 and "Client Money Protection" in res[7].examples[0]
    assert res[8].count == 2 and any("for sale" in e for e in res[8].examples) and \
        any("characters of text" in e for e in res[8].examples)
    assert "not in the cache" in res[8].note                    # the other found/verified firms had no cached page
    text = audit.report(list(res.values()))
    assert "Summary: 1 PASS, 7 WARN" in text


def test_ray_sync_stalled_warns(ctx):
    clean(ctx)
    ctx.db.execute("DELETE FROM contact_history WHERE source='ray_sent' AND contacted_on>=?",
                   ((TODAY - timedelta(days=2)).isoformat(),))
    ctx.db.kv_set("ray_sync:ok_at", (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat())
    r = results(ctx)[5]
    assert r.is_warn and any("h ago" in e for e in r.examples) and any("two weekdays" in e for e in r.examples)


def test_examples_are_capped_and_db_is_read_only(ctx):
    clean(ctx)
    for i in range(12):
        add(ctx, f"No Url {i} Lettings", f"nourl{i}.co.uk", channel="form", form_notes=FORM_OK)
    r = results(ctx)[3]
    assert r.count == 12 and len(r.examples) == 5 and "… and 7 more" in "\n".join(r.lines())
    db = audit.RODB(ctx.settings.db_path)
    with pytest.raises(sqlite3.OperationalError):
        db.conn.execute("UPDATE firms SET status='dnc'")
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='dnc'") == 0


def test_command_line(ctx):
    clean(ctx)
    add(ctx, "No Url Lettings", "nourl.co.uk", channel="form", form_notes=FORM_OK)
    root = Path(__file__).resolve().parent.parent
    args = [sys.executable, "-m", "leadbot.audit", "--db", str(ctx.settings.db_path), "--cache",
            str(ctx.settings.cache_dir)]
    p = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "[WARN] 3." in p.stdout and "No Url Lettings" in p.stdout, p.stderr
    p = subprocess.run(args + ["--strict"], cwd=root, capture_output=True, text=True, timeout=120)
    assert p.returncode == 1
