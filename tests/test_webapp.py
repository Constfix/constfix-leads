"""Ray's Telegram dashboard (Mini App): Telegram sign-in check, read-only data, numbers, no secrets, the server."""
import json
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

import pytest
import yaml

from leadbot.webapp import auth, data, server
from leadbot.webapp.data import UK
from leadbot.config import ROOT as _ROOT
from leadbot.limits import Limits as _Limits
FORMS_CAP = int(_Limits(_ROOT / "config" / "limits.yaml").get("forms", "start_per_day"))  # Ray 15 Dec: 500 a day

TOKEN = "123456789:AAFakeTokenForTestsOnly_abcdefghijklmnop"
OWNER = 777000111
NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UK)          # Tuesday


def init_data(user_id=OWNER, token=TOKEN, age_s=60, extra=None):
    fields = {"auth_date": str(int(time.time()) - age_s), "query_id": "AAH123",
              "user": json.dumps({"id": user_id, "first_name": "Ray"}, separators=(",", ":"))}
    fields.update(extra or {})
    return auth.sign(fields, token)


# ------------------------------------------------------------------ Telegram initData
def test_init_data_validation():
    assert auth.validate(init_data(), TOKEN, OWNER)["id"] == OWNER
    assert auth.validate(init_data(extra={"signature": "abc"}), TOKEN, str(OWNER))["first_name"] == "Ray"
    bad = [
        (init_data(token="999:other-bot-token"), "bad signature"),           # signed for another bot
        (init_data().replace("Ray", "Bob"), "bad signature"),                # tampered
        (init_data(age_s=25 * 3600), "expired"),                             # older than 24 h
        (init_data(age_s=-3600), "expired"),                                 # from the future
        (init_data(user_id=42), "not the owner"),                            # someone else's Telegram
        ("", "open this from the Telegram bot"),
        ("hash=abc", "bad signature"),
        ("a=1&a=2&hash=x", "bad initData"),
        ("not a query string", "bad initData"),
    ]
    for s, why in bad:
        with pytest.raises(auth.AuthError, match=why):
            auth.validate(s, TOKEN, OWNER)
    with pytest.raises(auth.AuthError, match="no owner"):
        auth.validate(init_data(), TOKEN, None)
    with pytest.raises(auth.AuthError, match="not set up"):
        auth.validate(init_data(), None, OWNER)


# ------------------------------------------------------------------ data
def seed(ctx):
    db = ctx.db
    db.kv_set("telegram_owner_id", str(OWNER))

    def firm(name, dom, status="contacted", segment="core", **kw):
        cols = {"name": name, "domain": dom, "website": f"https://{dom}/", "source": "test", "status": status,
                "segment": segment, "is_corporate": 1, **kw}
        return db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         list(cols.values()))

    def msg(fid, channel, kind, status, sent_at, variant=None):
        db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, created_at, variant) "
                  "VALUES (?,?,?,?,?,?,?,?)", (fid, channel, kind, "SECRET-BODY-TEXT", status, sent_at, sent_at, variant))

    a = firm("Acme Blocks Ltd", "acmeblocks.co.uk", form_url="https://acmeblocks.co.uk/contact")
    b = firm("Beta Lettings Ltd", "betalettings.co.uk", segment="finders")
    c = firm("Gamma Homes Ltd", "gammahomes.co.uk", status="approved")
    old = firm("Rota Estates Ltd", "rotaestates.co.uk", form_url="https://rotaestates.co.uk/contact")
    firm("Delta Ltd", "delta.co.uk", status="rejected", reject_reason="no target segment fit (site doesn't show a target type)",
         checked_at="2026-12-15 09:00:00")
    firm("Ready Form Ltd", "readyform.co.uk", status="verified", channel="form")
    firm("Ready Mail Ltd", "readymail.co.uk", status="verified", channel="email")
    msg(a, "form", "first", "sent", "2026-12-15 09:10:00")
    msg(old, "form", "rotation", "sent", "2026-12-15 10:10:00")
    msg(b, "email", "first", "sent", "2026-12-15 11:00:00", "A")
    msg(c, "email", "first", "sent", "2026-12-14 11:00:00", "B")
    msg(old, "form", "first", "sent", "2026-11-20 10:00:00")
    msg(a, "form", "first", "failed", "2026-12-15 12:00:00")
    msg(firm("Rot Due Ltd", "rotdue.co.uk", form_url="https://rotdue.co.uk/c"), "form", "first", "sent",
        "2026-11-30 10:00:00")                                                       # 15 days ago: due now
    msg(firm("Rot Tomorrow Ltd", "rottomorrow.co.uk", form_url="https://rottomorrow.co.uk/c"), "form", "first",
        "sent", "2026-12-02 10:00:00")                                               # due tomorrow
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, snippet, category, received_at) "
              "VALUES (?,?,?,?,?,?,?)", (b, "sales@constfix.co.uk", "jo@betalettings.co.uk", "Re: Repairs",
                                         "Please send your insurance certificates", "certs", "2026-12-15 12:30:00"))
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, subject, snippet, category, received_at) "
              "VALUES (?,?,?,?,?,?,?)", (c, "sales@constfix.co.uk", "al@gammahomes.co.uk", "Re: Repairs",
                                         "We've added you to our approved contractor list", "approved",
                                         "2026-12-15 13:00:00"))
    db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category, received_at) VALUES (?,?,?,?,?)",
              (a, "sales@constfix.co.uk", "mailer-daemon@x", "bounce", "2026-12-15 13:30:00"))
    db.execute("INSERT INTO events(type, firm_id, ts) VALUES ('approved', ?, '2026-12-15 13:00:05')", (c,))
    db.execute("INSERT INTO events(type, ts) VALUES ('opt_out', '2026-12-15 14:00:00')")
    for res, t in (("inbox", "2026-12-15 11:58:03"), ("inbox", "2026-12-15 11:54:49"), ("spam", "2026-12-10 10:00:00")):
        db.insert("INSERT INTO placement_tests(mailbox, seed, token, sent_at, result) VALUES (?,?,?,?,?)",
                  ("sales@constfix.co.uk", "adzopank@gmail.com", f"CF{t[-5:]}{res}", t, res))
    db.queue_for_ray("captcha_form", "CAPTCHA form: Epsilon Ltd", url="https://epsilon.co.uk/contact")
    db.queue_for_ray("idea", "javascript link", url="javascript:alert(1)")
    db.insert("INSERT INTO spend(provider, units, cost_usd, ts) VALUES ('brave', 60, 0, '2026-12-15 10:00:00')")
    db.insert("INSERT INTO spend(provider, units, cost_usd, ts) VALUES ('llm', 1, 0.42, '2026-12-15 10:00:00')")
    db.kv_set("job_last:check", "2026-12-15T14:59:00+00:00")
    return {"a": a, "b": b, "c": c}


def limits(ctx):
    d = yaml.safe_load(ctx.settings.limits_path.read_text())
    d.setdefault("forms", {})["rotation_days"] = 14      # lead 16 Dec: live is 7 (Ray); these numbers were built for 14
    return d


def test_dashboard_numbers(ctx):
    seed(ctx)
    conn = data.connect_ro(ctx.settings.db_path)
    d = data.dashboard(conn, limits(ctx), NOW, dry_run=False)
    assert not any("error" in v for v in d.values() if isinstance(v, dict)), d
    t = d["today"]
    assert (t["forms"]["new"], t["forms"]["rotation"], t["forms"]["total"], t["forms"]["failed"]) == (1, 1, 2, 1)
    cap = limits(ctx)["email"]["sales_mailbox"]["per_weekday"][NOW.weekday()]     # Ray 16 Dec: 80 a weekday
    assert t["forms"]["target"] == FORMS_CAP and t["emails"] == {"sent": 1, "cap": cap}
    assert t["replies"]["total"] == 2 and t["approvals"] == 1 and t["stops"] == 1        # the bounce isn't a reply
    assert {"type": "Approved us", "n": 1} in t["replies"]["by_type"]
    assert d["forms_by_day"][-1] == {"day": "15 Dec", "dow": "Tu", "new": 1, "rotation": 1}
    assert len(d["forms_by_day"]) == 14
    s = d["spam"]["mailboxes"][0]
    assert (s["inbox"], s["spam"], s["last_result"]) == (2, 1, "inbox")
    assert all(x["seed"] == "adz***@gmail.com" for x in d["spam"]["tests"])
    f7 = d["success"]["7d"]["channels"]
    assert f7["email"]["contacted"] == 2 and f7["email"]["replied"] == 2 and f7["email"]["approved"] == 1
    assert f7["form"]["contacted"] == 2 and f7["form"]["replied"] == 0                  # bounce doesn't count
    assert [x["variant"] for x in d["success"]["subjects"]] == ["A", "B"]
    p = d["pipeline"]
    assert p["ready_forms"] == 1 and p["ready_email"] == 1
    assert p["reject_reasons"] == [{"reason": "no target segment fit", "n": 1}]
    r = d["rotation"]
    assert (r["due_today"], r["due_tomorrow"], r["sent_today"]) == (1, 1, 1)
    assert r["crossed_off"]["approved"] == 1
    q = {x["title"]: x for x in d["leads"]["queue"]}
    assert q["CAPTCHA form: Epsilon Ltd"]["url"] == "https://epsilon.co.uk/contact"
    assert q["javascript link"]["url"] == ""                                           # only http(s) links
    assert d["leads"]["replies"][0]["type"] == "Approved us"
    assert d["costs"]["brave_left"] == 940 and d["costs"]["ai_usd"] == 0.42
    assert d["costs"]["ai_cap_usd"] == float(limits(ctx)["llm"]["monthly_cap_usd"])     # Ray 15 Dec: $50
    assert d["meta"]["dry_run"] is False and d["meta"]["generated"].startswith("Tue 15 Dec")


def test_dry_run_counts_would_have_sent(ctx):
    seed(ctx)
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, created_at) VALUES (1,'form','first',"
                  "'x','dry_run','2026-12-15 14:00:00')")
    d = data.dashboard(data.connect_ro(ctx.settings.db_path), limits(ctx), NOW, dry_run=True)
    assert d["meta"]["dry_run"] is True and d["today"]["forms"]["total"] == 1
    assert "dry run" in d["today"]["counting"]


def test_read_only_connection(ctx):
    seed(ctx)
    conn = data.connect_ro(ctx.settings.db_path)
    for sql in ("INSERT INTO kv(key, value) VALUES ('x','y')", "UPDATE firms SET status='dnc'", "DELETE FROM firms",
                "CREATE TABLE z(a)"):
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(sql)
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='dnc'") == 0


def test_sections_fail_alone(ctx, tmp_path):
    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).execute("CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT)").connection.commit()
    d = data.dashboard(data.connect_ro(empty), {}, NOW, dry_run=True)
    assert "error" in d["today"] and d["meta"]["dry_run"] is True                      # no crash


# ------------------------------------------------------------------ server
@pytest.fixture
def live(ctx, monkeypatch):
    seed(ctx)
    secrets = ctx.settings.data_dir / "secrets.env"
    secrets.write_text(f"TELEGRAM_TOKEN={TOKEN}\nSALES_PASSWORD=abcd-efgh-SALESPW\nLLM_KEY=sk-ant-SECRETKEY\n"
                       f"BRAVE_KEY=BRAVESECRET123\nDRY_RUN=1\n")
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    cfg = server.Config(ctx.settings.data_dir, ctx.settings.limits_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cfg, now=lambda: NOW))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", cfg
    srv.shutdown()


def get(url, headers=None, method="GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode(errors="replace")


def test_server_page_auth_and_no_secrets(live):
    base, cfg = live
    code, h, body = get(base + "/")
    assert code == 200 and "telegram-web-app.js" in body and "/app.js" in body
    assert "frame-ancestors" in h["Content-Security-Policy"] and h["X-Content-Type-Options"] == "nosniff"
    assert get(base + "/app.js")[0] == 200
    assert get(base + "/healthz")[2] == "ok"
    for path in ("/settings", "/../data/secrets.env", "/secrets.env", "/api/other"):
        assert get(base + path)[0] == 404
    assert get(base + "/api/dashboard", method="POST")[0] == 405
    code, _, body = get(base + "/api/dashboard")
    assert code == 403 and "Not allowed" in body
    assert get(base + "/api/dashboard", {"X-Telegram-Init-Data": init_data(user_id=42)})[0] == 403
    code, h, body = get(base + "/api/dashboard", {"X-Telegram-Init-Data": init_data()})
    assert code == 200 and h["Cache-Control"] == "no-store"
    d = json.loads(body)
    assert d["meta"]["dry_run"] is True and d["today"]["forms"]["target"] == FORMS_CAP
    for secret in (TOKEN, TOKEN.split(":")[1], "SALESPW", "sk-ant", "BRAVESECRET", "SECRET-BODY-TEXT",
                   "adzopank@gmail.com"):
        assert secret not in body
    assert set(cfg._secrets()) <= {"TELEGRAM_TOKEN", "DRY_RUN"}                       # reads nothing else


def test_failed_sign_ins_are_limited(live):
    base, _ = live
    lim = server.FailLimiter(per_minute=3)
    for _ in range(3):
        lim.fail()
    assert lim.blocked()
    lim = server.FailLimiter(per_minute=3, max_clients=10)
    for _ in range(3):
        lim.fail("1.2.3.4")
    assert lim.blocked("1.2.3.4") and not lim.blocked("5.6.7.8")       # per client
    for i in range(50):
        lim.fail(f"10.0.0.{i}")
    assert len(lim.hits) <= 10                                            # bounded memory


def test_someone_elses_failures_never_lock_ray_out(live):
    """Review fix: the limiter used to be global and checked before the signature, so 30 bad requests a minute
    from anyone locked the owner out (429). Now valid owner requests always pass and failures count per client."""
    base, _ = live
    for _ in range(40):
        code, _, _ = get(base + "/api/dashboard", {"X-Telegram-Init-Data": "hash=bad", "X-Forwarded-For": "6.6.6.6"})
    assert code == 429                                                    # the attacker is slowed down
    code, _, _ = get(base + "/api/dashboard", {"X-Telegram-Init-Data": init_data(), "X-Forwarded-For": "7.7.7.7"})
    assert code == 200                                                    # Ray still gets in


def test_menu_button(monkeypatch):
    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"ok": True}

    class Client:
        def post(self, url, json=None, timeout=None):
            calls.append((url, json))
            return Resp()

    assert server.set_menu_button(TOKEN, str(OWNER), "https://srv2272028.hstgr.cloud/", client=Client())
    url, body = calls[0]
    assert url.endswith("/setChatMenuButton") and body == {
        "chat_id": OWNER, "menu_button": {"type": "web_app", "text": "ConstFix Leads",          # IMP5
                                          "web_app": {"url": "https://srv2272028.hstgr.cloud/"}}}
    monkeypatch.setenv("WEBAPP_URL", "http://insecure.example/")
    assert server.dashboard_url() is None                                              # Telegram needs HTTPS
    monkeypatch.setenv("WEBAPP_URL", "https://srv2272028.hstgr.cloud/")
    assert server.dashboard_url() == "https://srv2272028.hstgr.cloud/"
    monkeypatch.delenv("WEBAPP_URL")
    monkeypatch.setenv("WEBAPP_TUNNEL_METRICS", "tunnel:2000")
    monkeypatch.setattr(server, "tunnel_url", lambda m: f"https://abc-def.trycloudflare.com/" if m == "tunnel:2000" else None)
    assert server.dashboard_url() == "https://abc-def.trycloudflare.com/"


def test_compose_and_setup_files():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    comp = yaml.safe_load((root / "docker-compose.yml").read_text())
    s = comp["services"]
    assert s["webapp"]["profiles"] == ["webapp"] and "ports" not in s["webapp"]
    assert "./data-run:/data:ro" in s["webapp"]["volumes"] and s["webapp"]["read_only"] is True
    assert s["settings"]["ports"] == ["127.0.0.1:8765:8765"]                          # settings page stays local
    assert s["caddy"]["profiles"] == ["webapp-caddy"] and s["tunnel"]["profiles"] == ["webapp-tunnel"]
    for f in ("Caddyfile", "Caddyfile.altport"):
        txt = (root / "deploy" / f).read_text()
        assert "reverse_proxy webapp:8080" in txt and "8765" not in txt and "settings" not in txt
    assert "set -euo pipefail" in (root / "deploy" / "webapp-setup.sh").read_text()


# ------------------------------------------------------------------ Forms tab, lead quality, health, proof screenshots
def forms_setup(ctx):
    ids = seed(ctx)
    db, dd = ctx.db, ctx.settings.data_dir
    shots = dd / "screenshots" / "forms" / "2026-12-15"
    shots.mkdir(parents=True, exist_ok=True)
    png = shots / "1-acme-after.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 2000)
    (shots / "note.txt").write_text("not a picture")

    def m(fid, status, reason, sent_at, shot=None, kind="first"):
        return db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, sent_at, created_at, "
                         "screenshot_path) VALUES (?,?,?,?,?,?,?,?,?)",
                         (fid, "form", kind, "x", status, reason, sent_at, sent_at, shot))
    out = {
        "proof": m(ids["a"], "sent", None, "2026-12-15 14:30:00", str(png)),
        "unconf": m(ids["b"], "failed", "no success message seen", "2026-12-15 14:40:00", str(shots / "gone.png")),
        "failed": m(ids["c"], "failed", "error or validation message", "2026-12-15 14:50:00", str(shots / "note.txt")),
        "outside": m(ids["a"], "sent", None, "2026-12-15 13:00:00", str(dd / "secrets.env")),
        "dotdot": m(ids["a"], "sent", None, "2026-12-15 12:00:00", str(shots / ".." / ".." / "secrets.env")),
    }
    for d in ({"sent": 3, "failed": 1, "dry_run": 0, "skipped_captcha": 2, "queued_captcha": 0, "forms_found": 6,
               "secs": 900.0},
              {"sent": 2, "failed": 0, "dry_run": 0, "skipped_captcha": 1, "queued_captcha": 0, "forms_found": 3,
               "secs": 600.0}):
        db.execute("INSERT INTO events(type, source, data, ts) VALUES ('forms_run','forms',?, '2026-12-15 14:00:00')",
                   (json.dumps(d),))
    db.execute("INSERT INTO events(type, data, ts) VALUES ('job_failed', ?, '2026-12-15 12:00:00')",
               (json.dumps({"job": "check", "error": "TimeoutError"}),))
    db.kv_set("job_last:forms", "2026-12-15T14:58:00+00:00")
    db.kv_set("job_last:discovery", "2026-12-15T13:00:00+00:00")
    for src, seg in (("companies_house", "core"), ("osm", "core"), ("forms_used", None), ("directory:arma", "core")):
        db.insert("INSERT INTO firms(name, domain, source, segment, status, created_at) VALUES (?,?,?,?,?,?)",
                  (f"{src} firm", f"{src.replace(':', '-')}.example.co.uk", src, seg, "found", "2026-12-15 08:00:00"))
    return out


def test_forms_tab_quality_and_health(ctx):
    forms_setup(ctx)
    d = data.dashboard(data.connect_ro(ctx.settings.db_path), limits(ctx), NOW, False, ctx.settings.data_dir)
    F = d["forms"]
    # today: seed() sent 2 (one new, one rotation) + proof + outside + dotdot sent; 1 unconfirmed; failed 1 (+ seed's)
    assert (F["sent"], F["unconfirmed"]) == (5, 1) and F["failed"] >= 1 and F["target"] == FORMS_CAP
    assert F["done"] == F["sent"] and F["counts"] == "accepted"          # Ray 02:41: the 500 counts accepted forms
    assert F["tried"] == F["sent"] + F["unconfirmed"] + F["failed_all"]
    assert F["per_hour"] == round(6 * 3600 / 1500, 1) and F["captcha_skipped"] == 3
    assert F["no_captcha_rate"] == round(100 * 6 / 9, 1) and F["window"] == "open" and F["projected"] >= F["done"]
    assert F["last_hour"] >= 3
    rec = {r["id"]: r for r in F["recent"]}
    assert len(F["recent"]) <= 20 and F["recent"][0]["when"] == "15 Dec 14:50"
    proofs = [r for r in F["recent"] if r["proof"]]
    assert len(proofs) == 1 and proofs[0]["firm"] == "Acme Blocks Ltd" and proofs[0]["site"].startswith("https://")
    assert {r["state"] for r in F["recent"]} >= {"sent", "unconfirmed", "failed"}
    assert {r["kind"] for r in F["recent"]} == {"new", "rotation"}
    Q = d["quality"]["7d"]
    src = {r["name"]: r for r in Q["sources"]}
    assert {"companies_house", "osm", "forms_used", "directories", "test"} <= set(src)
    t = src["test"]
    assert t["found"] >= 7 and t["sent"] >= 2 and t["approved"] == 1 and 0 < t["verified_pct"] <= 100
    assert Q["reject_reasons"][0]["reason"] == "no target segment fit"
    H = d["health"]
    jobs = {j["job"]: j["mins_ago"] for j in H["jobs"]}
    assert jobs["forms"] == 2 and jobs["discovery"] == 120
    assert H["failed_24h"] == 1 and H["failures"][0]["job"] == "check"
    assert 0 < H["disk_used_pct"] <= 100 and H["db_mb"] > 0


def test_proof_screenshot_route(live):
    base, cfg = live
    ctxdir = cfg.data_dir
    import sqlite3 as _s
    rw = _s.connect(ctxdir / "leadbot.sqlite3")
    rw.row_factory = _s.Row
    shots = ctxdir / "screenshots" / "forms" / "2026-12-15"
    shots.mkdir(parents=True, exist_ok=True)
    png = shots / "9-acme-after.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nPROOF")
    (ctxdir / "screenshots" / "link.png").symlink_to(ctxdir / "secrets.env")
    fid = rw.execute("SELECT id FROM firms LIMIT 1").fetchone()[0]

    def msg(path, channel="form"):
        cur = rw.execute("INSERT INTO messages(firm_id, channel, kind, body, status, screenshot_path, sent_at) "
                         "VALUES (?,?,?,?,?,?,?)", (fid, channel, "first", "x", "sent", path, "2026-12-15 14:00:00"))
        rw.commit()
        return cur.lastrowid
    good = msg(str(png))
    bad = {"secrets": msg(str(ctxdir / "secrets.env")), "dotdot": msg(str(shots / ".." / ".." / ".." / "secrets.env")),
           "symlink": msg(str(ctxdir / "screenshots" / "link.png")), "db": msg(str(ctxdir / "leadbot.sqlite3")),
           "relative": msg("../secrets.env"), "email": msg(str(png), channel="email"), "none": msg(None)}
    h = {"X-Telegram-Init-Data": init_data()}
    assert get(f"{base}/api/shot/{good}")[0] == 403                                   # owner only
    assert get(f"{base}/api/shot/{good}", {"X-Telegram-Init-Data": init_data(user_id=5)})[0] == 403
    code, hdr, body = get(f"{base}/api/shot/{good}", h)
    assert code == 200 and hdr["Content-Type"] == "image/png" and "PROOF" in body and "no-store" in hdr["Cache-Control"]
    for name, mid in bad.items():
        code, _, body = get(f"{base}/api/shot/{mid}", h)
        assert code == 404 and TOKEN not in body, name
    for path in ("/api/shot/abc", "/api/shot/../../secrets.env", "/api/shot/999999", f"/api/shot/{good}/x"):
        assert get(base + path, h)[0] in (403, 404)
    (ctxdir / "secrets.env").write_text(f"TELEGRAM_TOKEN={TOKEN}\nDRY_RUN=0\n")          # live: real sends listed
    code, _, body = get(base + "/api/dashboard", h)
    d = json.loads(body)
    assert d["meta"]["dry_run"] is False
    assert any(r["proof"] for r in d["forms"]["recent"]) and str(ctxdir) not in body   # no server paths sent


# ------------------------------------------------------------------ find a firm, today's timeline
def test_find_firm_and_timeline(ctx):
    forms_setup(ctx)
    db = ctx.db
    acme = db.scalar("SELECT id FROM firms WHERE domain='acmeblocks.co.uk'")
    db.execute("UPDATE firms SET form_notes=? WHERE id=?", (json.dumps({"captcha": False}), acme))
    db.insert("INSERT INTO replies(firm_id, mailbox, category, snippet, received_at) VALUES (?,?,?,?,?)",
              (acme, "sales@constfix.co.uk", "autoack", "Thanks for your enquiry", "2026-12-15 14:31:00"))
    db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES (?,?,?,?,?)",
              ("acmeblocks.co.uk", "Acme Blocks Ltd", "form", "2026-12-09", "forms_used:sent"))
    for i in range(25):
        db.insert("INSERT INTO firms(name, domain, source, status) VALUES (?,?,?,?)",
                  (f"Zeta {i} Ltd", f"zeta{i}.co.uk", "osm", "found"))
    conn = data.connect_ro(ctx.settings.db_path)
    lim = limits(ctx)
    r = data.find_firms(conn, lim, NOW, False, "acme", ctx.settings.data_dir)
    assert [x["name"] for x in r] == ["Acme Blocks Ltd"]
    a = r[0]
    assert a["captcha"] == "no CAPTCHA" and a["form_url"] == "https://acmeblocks.co.uk/contact"
    assert any(m["proof"] for m in a["messages"]) and any("SECRET-BODY-TEXT" in m["text"] for m in a["messages"])
    assert {m["state"] for m in a["messages"]} >= {"sent", "failed"}
    assert [x["auto"] for x in a["replies"]][0] is True                               # auto-ack shown greyed
    assert a["history"][0]["when"] == "2026-12-09" and a["next_rotation"] == "Tue 29 Dec"
    assert data.find_firms(conn, lim, NOW, False, "ACMEBLOCKS.CO", None)[0]["name"] == "Acme Blocks Ltd"
    assert len(data.find_firms(conn, lim, NOW, False, "zeta", None)) == 20            # max 20
    assert data.find_firms(conn, lim, NOW, False, "%", None) == []                     # too short
    assert data.find_firms(conn, lim, NOW, False, "%%", None) == []                    # wildcards are literal
    assert data.find_firms(conn, lim, NOW, False, "__", None) == []
    assert data.find_firms(conn, lim, NOW, False, "'; DROP TABLE firms; --", None) == []
    g = {x["name"]: x for x in data.find_firms(conn, lim, NOW, False, "ltd", None)}
    assert g["Gamma Homes Ltd"]["next_rotation"].startswith("never")
    T = data.timeline(conn, lim, NOW, False)
    hrs = {h["h"]: h for h in T["hours"]}
    win = lim["forms"].get("window") or lim["send_window"]               # forms' own window (24/7 since 15 Dec)
    hm = lambda x: int(x[:2]) + int(x[3:5]) / 60                         # noqa: E731
    first, last = hm(win["start"]), hm(win["end"])
    assert list(hrs)[0] == f"{int(first):02d}" and list(hrs)[-1] == f"{int(last - 0.01):02d}"
    assert hrs["14"]["forms"] >= 2 and hrs["11"]["emails"] == 1 and hrs["15"]["now"] is True
    target = lim["forms"]["start_per_day"]
    elapsed = NOW.hour + NOW.minute / 60 - first
    assert T["need_per_hour"] == round(target / (last - first), 1)
    assert T["expected_now"] == round(target * elapsed / (last - first))
    assert T["ahead"] == T["done"] - T["expected_now"]


def test_find_route_owner_only(live):
    base, _ = live
    assert get(base + "/api/firm?q=acme")[0] == 403
    code, _, body = get(base + "/api/firm?q=acme", {"X-Telegram-Init-Data": init_data()})
    d = json.loads(body)
    assert code == 200 and d["results"][0]["name"] == "Acme Blocks Ltd" and TOKEN not in body
    code, _, body = get(base + "/api/firm?q=a", {"X-Telegram-Init-Data": init_data()})
    assert code == 200 and json.loads(body)["results"] == []


# ------------------------------------------------------------------ changelog + version
def test_changelog_and_version_files(tmp_path):
    import subprocess
    from pathlib import Path
    from leadbot.webapp import changelog as cl
    root = Path(__file__).resolve().parent.parent
    script = root / "deploy" / "write-changelog.sh"
    data_dir = tmp_path / "data-run"
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "APP": str(tmp_path), "DATA": str(data_dir), "VERSION": "B05F9F5"}
    assert cl.read_changelog(data_dir) == [] and cl.read_version(data_dir) == {"version": "unknown", "deployed": "",
                                                                             "release": ""}
    r = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
    assert r.returncode == 2                                                   # a title is required
    for title, text, area in (("Forms now skip CAPTCHA sites", "You only get forms that really went in.", "forms"),
                              ("<script>alert(1)</script> Dashboard", "Find a firm\x07 search‮ added", "dashboard"),
                              ("Weird area", "", "nonsense")):
        r = subprocess.run(["bash", str(script), title, text, area], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    entries = cl.read_changelog(data_dir)
    assert [e["title"] for e in entries][0] == "Weird area" and len(entries) == 3   # newest first
    assert entries[0]["area"] == "other" and entries[2]["area"] == "forms"
    assert entries[1]["title"].startswith("<script>")                          # kept as text; the page escapes it
    assert "\x07" not in entries[1]["text"] and "‮" not in entries[1]["text"]
    assert cl.escape(entries[1]["title"]).startswith("&lt;script&gt;")
    assert set(entries[0]) == {"date", "time", "title", "text", "area", "when", "release"}    # APP1: + release
    v = cl.read_version(data_dir)
    assert v["version"] == "b05f9f5" and v["deployed"]
    env["VERSION"] = "not-a-hash; rm -rf /"
    assert subprocess.run(["bash", str(script), "--version-only"], env=env).returncode == 0
    assert cl.read_version(data_dir)["version"] == "unknown" and len(cl.read_changelog(data_dir)) == 3
    # validation: broken entries are dropped, the newest 50 are kept, oversized files are ignored
    raw = [{"date": f"2026-11-{d:02d}", "time": "09:00", "title": f"t{d}", "text": "x" * 5000, "area": "leads"}
           for d in range(1, 29)] * 3 + [{"date": "15/12/2026", "title": "bad date"}, {"date": "2026-12-01"}, "junk", 7]
    (data_dir / "changelog.json").write_text(json.dumps(raw))
    got = cl.read_changelog(data_dir)
    assert len(got) == 50 and got[0]["date"] == "2026-11-28" and len(got[0]["text"]) <= 1500   # APP1: whole notes
    assert all(e["title"] not in ("bad date",) for e in got)
    (data_dir / "changelog.json").write_text("[" + ",".join(['{"date":"2026-12-01","title":"' + "y" * 900 + '"}'] * 1200) + "]")
    assert cl.read_changelog(data_dir) == []                                    # > 1 MB: ignored
    (data_dir / "changelog.json").write_text("not json")
    assert cl.read_changelog(data_dir) == []


def test_changelog_in_dashboard_owner_only(live):
    base, cfg = live
    (cfg.data_dir / "changelog.json").write_text(json.dumps([
        {"date": "2026-12-15", "time": "14:05", "title": "Find a firm search", "text": "Search any firm.", "area": "dashboard"}]))
    (cfg.data_dir / "version.json").write_text(json.dumps({"version": "b05f9f5", "deployed_at": "2026-12-15 14:05"}))
    assert get(base + "/api/dashboard")[0] == 403
    d = json.loads(get(base + "/api/dashboard", {"X-Telegram-Init-Data": init_data()})[2])
    assert d["changelog"]["entries"][0]["title"] == "Find a firm search"
    assert d["changelog"]["entries"][0]["when"] == "Tue 15 Dec 14:05 UK"                   # APP1: times labelled UK
    assert d["health"]["version"] == {"version": "b05f9f5", "deployed": "Tue 15 Dec 14:05 UK", "release": ""}
    for path in ("/changelog.json", "/version.json", "/data/changelog.json"):
        assert get(base + path)[0] == 404                                       # only via the signed API
