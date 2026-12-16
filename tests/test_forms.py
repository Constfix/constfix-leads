"""Agent 5 (contact forms). Local fixtures only: a threaded http.server on 127.0.0.1 serves tests/fixtures/forms."""
import json
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

import leadbot.checker
import leadbot.outreach_mail
from leadbot.context import UK
from leadbot.facts import OPT_OUT_LINE, SIGN_OFF
from leadbot.forms import wording as W
from leadbot.forms import forms_cap_today, inspect_form, on_complaint, submit_due_forms
from leadbot.forms import browser as B
from leadbot.forms.inspect import classify, no_solicitation

FIX = Path(__file__).parent / "fixtures" / "forms"
TUESDAY_10AM = datetime(2026, 12, 15, 10, 0, tzinfo=UK)
BODY = ("Hello,\n\nI saw on your website that you look after 40 blocks in Hackney. ConstFix Ltd is a London repairs and "
        "maintenance contractor for managing agents. Could we be added to your approved contractor list?\n\n"
        f"{OPT_OUT_LINE}\n\n{SIGN_OFF}\nRay")


class Handler(BaseHTTPRequestHandler):
    posts: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        path = self.path.split("?")[0].lstrip("/")
        if path == "blocked.html":
            return self._send(403, "<title>Access denied</title>Access denied")
        f = FIX / path
        if path and f.is_file():
            return self._send(200, f.read_text(), "application/javascript" if path.endswith(".js") else "text/html")
        self._send(404, "not found")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if self.path == "/api/app":                        # INV1: an app posting its own JSON state (samsonhousing)
            body = json.loads(raw or "{}")
            Handler.posts.append((self.path, body))
            user = body.get("user") or {}
            if not (user.get("email") or user.get("mobile")):
                return self._send(400, json.dumps({"ok": False, "message": "user.email or user.mobile is required"}),
                                  "application/json")
            return self._send(200, json.dumps({"ok": True}), "application/json")
        data = parse_qs(raw)
        Handler.posts.append((self.path, {k: v[0] for k, v in data.items()}))
        if self.path == "/submit":
            return self._send(303, "", headers=[("Location", "/thanks.html")])
        if self.path == "/api/enquiry":
            return self._send(200, json.dumps({"ok": True}), "application/json")
        if self.path == "/api/silent":                     # took it, says nothing (grey zone)
            return self._send(200, "", "text/html")
        if self.path.startswith("/wp-json/contact-form-7/v1/contact-forms/5/feedback"):   # proof.html: CF7 REST
            st = parse_qs(self.path.split("?", 1)[-1]).get("st", ["mail_sent"])[0]
            if st == "nonce":                              # a cached page's expired WordPress nonce
                return self._send(403, json.dumps({"code": "rest_cookie_invalid_nonce", "message": "Cookie check failed",
                                                   "data": {"status": 403}}), "application/json")
            return self._send(200, json.dumps({"status": st, "message": "msg", "into": "#wpcf7-f5"}), "application/json")
        if self.path.startswith("/wp-admin/admin-ajax.php"):                              # proof.html: Elementor
            ok = parse_qs(self.path.split("?", 1)[-1]).get("ok", ["1"])[0] == "1"
            return self._send(200, json.dumps({"success": ok, "data": {"message": "Your submission failed because "
                                                                                   "of an error." if not ok else "ok"}}),
                              "application/json")
        if self.path == "/api/forbidden":                  # a firewall's block page
            return self._send(403, "<title>Access denied</title><h1>Sorry, you have been blocked</h1>")
        if self.path == "/api/mailfail":                   # their mail plugin is broken
            return self._send(200, json.dumps({"success": False, "message": "Sorry, your request could not be sent. "
                                               "Please email hello@mailbroken.test"}), "application/json")
        if self.path == "/api/slow":                       # their server takes its time, then says yes
            import time as _t
            _t.sleep(7)
            return self._send(200, json.dumps({"success": True}), "application/json")
        if self.path.startswith("/formmail"):              # an old PHP / FormMail script: posts, then redirects (INV1)
            to = parse_qs(self.path.split("?", 1)[-1]).get("to", ["home"])[0]
            loc = {"ok": "/landing.html", "err": "/home.html?error=1", "home": "/home.html"}[to]
            return self._send(302, "", headers=[("Location", loc)])
        if self.path == "/static-thanks.html":             # a static host serving a plain page to a POST (INV1)
            return self._send(200, "<html><body><h1>Thank you for your message</h1></body></html>")
        if self.path.startswith("/api/status/"):           # BUG1: answers with the status named in the address
            code = int(self.path.rsplit("/", 1)[-1] or 200)
            return self._send(code, f"<html><body><h1>{code}</h1></body></html>")
        if self.path == "/api/broken":                     # the site's server falls over
            return self._send(500, "Internal Server Error", "text/html")
        self._send(200, (FIX / "error.html").read_text().replace("<form", "<p class='error'>There was a problem sending "
                                                                  "your message. Please try again.</p><form", 1))


@pytest.fixture(scope="module")
def site():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    if not os.environ.get("CHROME_PATH") and Path("/usr/bin/google-chrome").exists():
        os.environ["CHROME_PATH"] = "/usr/bin/google-chrome"
    with B.browser_session() as b:
        yield b


@pytest.fixture
def fctx(ctx, monkeypatch):
    ctx.now = lambda: TUESDAY_10AM
    Handler.posts.clear()
    gate_calls = []

    def send_gate(c, firm_id, channel, kind="first"):
        gate_calls.append((firm_id, channel))
        return (c.db.kv_get(f"gate_block_{firm_id}") is None, "test gate")

    def write_message(c, firm_id, kind="first", channel="email"):
        assert channel == "form"
        return c.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status) VALUES (?,?,?,?,?)",
                           (firm_id, channel, kind, BODY, "drafted"))

    monkeypatch.setattr(leadbot.checker, "send_gate", send_gate, raising=False)
    monkeypatch.setattr(leadbot.outreach_mail, "write_message", write_message, raising=False)
    ctx.gate_calls = gate_calls
    return ctx


def add_firm(ctx, site, page, score=1.0, form_url=True, key=None):
    name = key or page.split(".")[0]
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
        "VALUES (?,?,?,?,?,?,?,?,1)",
        (f"{name.title()} Ltd", f"{name}.test", f"{site}/home.html", "test", "verified", "form", score,
         f"{site}/{page}" if form_url else None))


# ---------------------------------------------------------------- inspection
def test_inspect_finds_contact_page_and_stores_notes(fctx, site, browser):
    fid = add_firm(fctx, site, "contact.html", form_url=False)
    notes = inspect_form(fctx, fid, browser=browser)
    assert notes["has_form"] and notes["usable"], notes
    assert notes["form_url"].endswith("/contact.html")
    assert not (notes["captcha"] or notes["tickbox"] or notes["no_solicitation"] or notes["resident_repair_form"])
    assert notes["marketing_optins"] == 1
    roles = {f["role"] for f in notes["fields"]}
    assert {"name", "email", "phone", "company", "message"} <= roles and "hp_website" not in json.dumps(notes)
    row = fctx.db.one("SELECT form_url, form_notes FROM firms WHERE id=?", (fid,))
    assert row["form_url"].endswith("/contact.html") and json.loads(row["form_notes"])["has_form"]


@pytest.mark.parametrize("page,flag", [("recaptcha.html", "captcha"), ("tickbox.html", "tickbox"),
                                       ("nosales.html", "no_solicitation"), ("resident.html", "resident_repair_form")])
def test_inspect_flags(fctx, site, browser, page, flag):
    notes = inspect_form(fctx, add_firm(fctx, site, page), browser=browser)
    assert notes["has_form"] and notes[flag], notes
    others = {"captcha", "tickbox", "no_solicitation", "resident_repair_form"} - {flag}
    assert not any(notes[k] for k in others), notes


def test_inspect_blocked_site_is_skipped(fctx, site, browser):
    assert inspect_form(fctx, add_firm(fctx, site, "blocked.html"), browser=browser)["blocked"] is True


def _info(fields, **kw):
    base = {"url": "https://x.test/contact", "title": "Contact", "text": "", "links": [], "iframes": [], "scripts": [],
            "cap_nodes": [], "inline_captcha": []}
    form = {"frame": 0, "index": 0, "id": "", "cls": "", "action": "", "text": "", "heading": "Contact", "vis": True,
            "fields": [{"i": i, "tag": "input", "type": "text", "name": "", "id": "", "ph": "", "ac": "", "label": "",
                        "group": "", "value": "", "req": False, "vis": True, "maxlen": None, "options": None, **f}
                       for i, f in enumerate(fields)]}
    return {**base, **kw}, form


def test_classifier_rules():
    msg = {"tag": "textarea", "type": "textarea", "label": "Message", "req": True}
    ident = {"form_name": "Ray"}
    # invisible reCAPTCHA v3 badge and inline grecaptcha.execute both count as a CAPTCHA
    info, form = _info([msg], cap_nodes=["DIV grecaptcha-badge"])
    assert classify(info, form, ident)[0]["captcha"]
    info, form = _info([msg], inline_captcha=["grecaptcha.execute"])
    assert classify(info, form, ident)[0]["captcha"]
    info, form = _info([msg, {"label": "What is 3 + 4?", "req": True}])
    assert classify(info, form, ident)[0]["captcha"]
    # careers, required marketing box, required last name without identity, unknown required select
    info, form = _info([msg, {"type": "file", "label": "Upload your CV", "req": True}], url="https://x.test/careers/")
    notes = classify(info, form, ident)[0]
    assert notes["careers"] and notes["unfillable_required"] and not notes["usable"]
    info, form = _info([msg, {"type": "checkbox", "label": "Sign me up to marketing emails", "req": True},
                        {"label": "Surname", "req": True},
                        {"tag": "select", "type": "select-one", "label": "Branch", "req": True,
                         "options": [{"v": "", "t": "Choose"}, {"v": "n", "t": "North"}]}])
    notes, plan = classify(info, form, ident)
    # a neutral required choice (which branch) is fine to pick; marketing tick boxes and surnames never
    assert notes["unfillable_required"] == ["Sign me up to marketing emails", "Surname"]
    assert [p["value"] for p in plan if p["act"] == "select"] == ["n"]
    assert not any(p["act"] == "tick" for p in plan)
    # select prefers General / Other / Enquiry
    info, form = _info([msg, {"tag": "select", "type": "select-one", "label": "Reason", "req": True,
                              "options": [{"v": "", "t": "Please select"}, {"v": "s", "t": "Sales"},
                                          {"v": "o", "t": "Other"}, {"v": "g", "t": "General Enquiry"}]}])
    assert [p["value"] for p in classify(info, form, ident)[1] if p["act"] == "select"] == ["g"]
    assert no_solicitation("Please, no sales calls or cold calling.")
    assert no_solicitation("Unsolicited emails will be ignored.")
    assert not no_solicitation("We will never send you unsolicited marketing. Our solicitors are in London.")


# ---------------------------------------------------------------- caps and complaints
def test_caps_ramp_and_complaints(fctx):
    db = fctx.db
    start = int(fctx.limits.get("forms", "start_per_day"))        # Ray 15 Dec: 500 a day (config/limits.yaml)
    hard = int(fctx.limits.get("forms", "hard_cap_per_day"))
    assert start <= hard
    assert forms_cap_today(fctx) == start                    # the locked start from day one
    fid = add_firm(fctx, "http://x", "acme.html")
    db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
              (fid, "form", "first", "x", "sent", "2026-11-30 10:00:00"))
    assert forms_cap_today(fctx) == start                    # no weekly ramp any more
    fctx.tunables.set(["forms", "per_day"], min(hard, start + 30), "test")
    assert forms_cap_today(fctx) == min(hard, start + 30)    # brain may raise it
    fctx.tunables.set(["forms", "per_day"], hard + 100, "test")
    assert forms_cap_today(fctx) == hard                     # hard cap
    fctx.tunables.set(["forms", "per_day"], start - 50, "test")
    assert forms_cap_today(fctx) == start                    # never below the locked start
    fctx.tunables.set(["forms", "per_day"], start, "test")
    on_complaint(fctx, fid)
    assert forms_cap_today(fctx) == start // 2               # halved for the rest of the day after a complaint
    assert db.is_suppressed("domain", "acme.test") and db.is_suppressed("name", "Acme Ltd")
    assert db.scalar("SELECT status FROM firms WHERE id=?", (fid,)) == "dnc"
    assert "complaint" in fctx.notifier.sent[-1][0].lower() and not fctx.forms_paused
    on_complaint(fctx, add_firm(fctx, "http://x", "beta.html"))
    assert fctx.forms_paused and "/resume_forms" in fctx.notifier.sent[-1][0]
    assert submit_due_forms(fctx, 5)["note"].startswith("forms paused")


# ---------------------------------------------------------------- submitting
class Override:
    """ctx.limits with some keys replaced: Override(ctx.limits, {("forms", "tick_required_consents"): False})."""

    def __init__(self, base, values: dict):
        self._base, self._values = base, values

    def get(self, *keys, default=None):
        if keys in self._values:
            return self._values[keys]
        return self._base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self._base, name)


class _FormsWindow:
    """ctx.limits with another forms.window (the live config runs forms 24/7 since Ray's 15 Dec 17:40 message)."""

    def __init__(self, base, window):
        self._base, self._window = base, window

    def get(self, *keys, default=None):
        if keys == ("forms", "window"):
            return self._window
        return self._base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self._base, name)


def test_submit_respects_window_pause_and_routing(fctx, site, browser, monkeypatch):
    from leadbot.forms.submit import _not_now, forms_window
    win = forms_window(fctx)
    for when in (datetime(2026, 12, 19, 10, 0, tzinfo=UK), datetime(2026, 12, 15, 18, 0, tzinfo=UK),
                 datetime(2026, 12, 20, 3, 0, tzinfo=UK)):                # Saturday, weekday evening, Sunday night
        fctx.now = lambda when=when: when
        inside = when.weekday() in win["days"] and win["start"] <= f"{when:%H:%M}" < win["end"]
        assert (_not_now(fctx) is None) == inside
    live = fctx.limits
    fctx.limits = _FormsWindow(live, {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:30"})
    fctx.now = lambda: datetime(2026, 12, 19, 10, 0, tzinfo=UK)          # Saturday
    assert submit_due_forms(fctx, 5, browser=browser)["note"] == "not a forms day"
    fctx.now = lambda: datetime(2026, 12, 15, 18, 0, tzinfo=UK)
    assert submit_due_forms(fctx, 5, browser=browser)["note"] == "outside send window"
    fctx.limits = live
    fctx.now = lambda: TUESDAY_10AM
    fctx.db.kv_set("paused", "1")
    assert submit_due_forms(fctx, 5, browser=browser)["note"] == "paused"
    fctx.db.kv_set("paused", "0")

    # before Ray's 23:53 yes to consent boxes (forms.tick_required_consents off): an undecided privacy tick skips
    fctx.limits = Override(live, {("forms", "tick_required_consents"): False})
    cap = add_firm(fctx, site, "recaptcha.html", score=9)
    tick = add_firm(fctx, site, "tickbox.html", score=8)
    nos = add_firm(fctx, site, "nosales.html", score=7)
    gated = add_firm(fctx, site, "contact.html", score=6)
    fctx.db.kv_set(f"gate_block_{gated}", "1")
    assert fctx.settings.allow_privacy_tickbox is None
    c = submit_due_forms(fctx, 5, browser=browser, sleep=lambda s: None)
    # Ray (15 Dec): CAPTCHA forms are skipped, not queued (no-CAPTCHA forms only)
    # privacy tick box with no decision from Ray: skipped (not queued), the firm stays a form lead
    assert (c["skipped_captcha"], c["queued_captcha"], c["queued_tickbox"], c["skipped"], c["dry_run"]) == \
        (1, 0, 0, 3, 0), c
    q = {r["kind"]: r for r in fctx.db.all("SELECT * FROM ray_queue WHERE status='open'")}
    assert "captcha_form" not in q and "tickbox_form" not in q
    tick_ev = fctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (tick,))
    assert json.loads(tick_ev["data"])["reason"].startswith("needs privacy tick (Ray to decide)")
    ch = {r["id"]: r["channel"] for r in fctx.db.all("SELECT id, channel FROM firms")}
    # coordinator (15 Dec live audit): a CAPTCHA form lead leaves the form queue (email if sendable, else none)
    assert ch[cap] == "assist" and ch[tick] == "form" and ch[nos] == "none" and ch[gated] == "none"
    assert json.loads(fctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (cap,)))["captcha"] is True
    skip = fctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (cap,))
    assert json.loads(skip["data"])["captcha"] is True and "captcha" in json.loads(skip["data"])["reason"]
    assert gated in [g[0] for g in fctx.gate_calls]                 # send_gate runs before the page is loaded
    assert not Handler.posts

    fctx.db.kv_set("forms_captcha_to_ray", "1")                     # old behaviour, behind a switch (default off)
    cap2 = add_firm(fctx, site, "recaptcha.html?2", score=4, key="recaptcha2")
    assert submit_due_forms(fctx, 5, browser=browser)["queued_captcha"] == 1
    assert fctx.db.one("SELECT firm_id FROM ray_queue WHERE kind='captcha_form'")["firm_id"] == cap2
    assert OPT_OUT_LINE in fctx.db.one("SELECT detail FROM ray_queue WHERE kind='captcha_form'")["detail"]
    fctx.db.kv_set("forms_captcha_to_ray", "0")

    fctx.settings.allow_privacy_tickbox = False                     # Ray said no: skip, don't queue
    t2 = add_firm(fctx, site, "tickbox.html?b", score=5, key="tickbox2")
    assert submit_due_forms(fctx, 5, browser=browser)["skipped"] == 1
    assert fctx.db.scalar("SELECT channel FROM firms WHERE id=?", (t2,)) == "form"           # kept for later
    ev = fctx.db.one("SELECT data FROM events WHERE type='form_skipped' AND firm_id=?", (t2,))
    assert json.loads(ev["data"])["reason"].startswith("required tick box (Ray said no)")


def test_launch_g_fill_three_then_submit_controlled_form(fctx, site, browser):
    """Launch test (g): fill 3 forms without submitting (screenshots), then really submit forms we control."""
    fctx.settings.allow_privacy_tickbox = True
    ids = [add_firm(fctx, site, p, score=s) for p, s in (("contact.html", 3), ("tickbox.html", 2), ("ajax.html", 1))]
    c = submit_due_forms(fctx, 10, browser=browser)
    assert c["dry_run"] == 3 and c["sent"] == 0, c
    rows = fctx.db.all("SELECT * FROM messages WHERE channel='form' AND status='dry_run'")
    assert len(rows) == 3 and all(Path(r["screenshot_path"]).stat().st_size > 1000 for r in rows)
    assert not Handler.posts                                         # nothing submitted in dry run
    assert all(fctx.db.scalar("SELECT status FROM firms WHERE id=?", (i,)) == "verified" for i in ids)

    fctx.settings.dry_run = False
    fctx.db.execute("UPDATE firms SET channel='none' WHERE id=?", (ids[1],))
    err = add_firm(fctx, site, "error.html", score=0)
    sleeps = []
    c = submit_due_forms(fctx, 10, browser=browser, sleep=sleeps.append)
    assert (c["sent"], c["failed"]) == (2, 1), c
    assert sum(sleeps) == 0          # SPEED1 (Ray 16 Dec 'every 5 second'): forms.min_seconds_between 0, no own wait
    posted = dict(Handler.posts)
    form = posted["/submit"]
    assert form["your-name"] == "Ray" and form["company"] == "ConstFix Ltd" and form["type"] == "general"
    assert form["your-email"] == "sales@constfix.co.uk" and form["phone"] == "020 3290 8568"
    assert form["message"].replace("\r\n", "\n") == W.waf_safe(BODY) and "news" not in form and not form.get("hp_website")
    assert posted["/api/enquiry"]["subject"] == "Repairs and maintenance contractor"
    assert "info@" not in json.dumps(Handler.posts) and "8144" not in json.dumps(Handler.posts)
    st = {r["firm_id"]: r for r in fctx.db.all("SELECT * FROM messages WHERE status IN ('sent','failed')")}
    assert st[ids[0]]["status"] == "sent" and st[ids[2]]["status"] == "sent" and st[err]["status"] == "failed"
    assert all(Path(r["screenshot_path"]).exists() and r["mailbox"].startswith(site) for r in st.values())
    assert fctx.db.scalar("SELECT status FROM firms WHERE id=?", (ids[0],)) == "contacted"
