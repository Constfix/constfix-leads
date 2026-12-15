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
    return yaml.safe_load(ctx.settings.limits_path.read_text())


def test_dashboard_numbers(ctx):
    seed(ctx)
    conn = data.connect_ro(ctx.settings.db_path)
    d = data.dashboard(conn, limits(ctx), NOW, dry_run=False)
    assert not any("error" in v for v in d.values() if isinstance(v, dict)), d
    t = d["today"]
    assert (t["forms"]["new"], t["forms"]["rotation"], t["forms"]["total"], t["forms"]["failed"]) == (1, 1, 2, 1)
    assert t["forms"]["target"] == 250 and t["emails"] == {"sent": 1, "cap": 50}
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
    assert d["costs"]["brave_left"] == 940 and d["costs"]["ai_usd"] == 0.42 and d["costs"]["ai_cap_usd"] == 5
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
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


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
    assert d["meta"]["dry_run"] is True and d["today"]["forms"]["target"] == 250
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
        "chat_id": OWNER, "menu_button": {"type": "web_app", "text": "Dashboard",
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
