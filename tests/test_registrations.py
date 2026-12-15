"""Agent 7: contractor / supplier registration forms. Local fixtures only (tests/fixtures/registrations)."""
import io
import json
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import leadbot.checker
from leadbot.context import UK
from leadbot.forms import browser as B
from leadbot.registrations import discover, profile, run as R
from leadbot.registrations.fields import classify_registration, values_for
from leadbot.registrations.store import ensure_table, upsert

FIX = Path(__file__).parent / "fixtures" / "registrations"
TUESDAY_11AM = datetime(2026, 12, 15, 11, 0, tzinfo=UK)
SECRET_SORT, SECRET_ACC, SECRET_UTR = "40-11-62", "71234568", "1234567891"


def _docx_pqq() -> bytes:
    import docx
    d = docx.Document()
    d.add_paragraph("Contractor pre-qualification questionnaire")
    t = d.add_table(rows=0, cols=2)
    for label in ("Company name", "Company registration number", "VAT number", "Bank sort code", "Account number",
                  "Public liability insurance", "Email address", "Signature", "Unique Taxpayer Reference (UTR)"):
        r = t.add_row().cells
        r[0].text = label
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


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
        self.wfile.write(body if isinstance(body, bytes) else body.encode())

    def do_GET(self):
        path = self.path.split("?")[0].lstrip("/")
        if path == "robots.txt":
            return self._send(404, "")
        if path == "contractor-pqq.docx":
            return self._send(200, _docx_pqq(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        if path == "thanks.html":
            return self._send(200, "<h1>Thank you</h1><p>Your registration has been received.</p>")
        f = FIX / path
        if path and f.is_file():
            return self._send(200, f.read_text())
        self._send(404, "not found")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        Handler.posts.append((self.path, self.headers.get("Content-Type", ""), self.rfile.read(n)))
        return self._send(303, "", headers=[("Location", "/thanks.html")])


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
def rctx(ctx, monkeypatch):
    ctx.now = lambda: TUESDAY_11AM
    Handler.posts.clear()
    calls = []

    def send_gate(c, firm_id, channel, kind="first", **kw):
        calls.append((firm_id, channel, kind))
        return (c.db.kv_get(f"gate_block_{firm_id}") is None, "test gate")

    monkeypatch.setattr(leadbot.checker, "send_gate", send_gate, raising=False)
    ctx.gate_calls = calls
    ensure_table(ctx.db)
    return ctx


def add_firm(ctx, site, name="Acme"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate) "
                         "VALUES (?,?,?,?,?,?,?,1)", (f"{name} Ltd", f"{name.lower()}.test", f"{site}/home.html",
                                                      "test", "verified", "form", 1.0))


def add_reg(ctx, fid, url, kind="form"):
    return upsert(ctx.db, {"firm_id": fid, "url": url, "kind": kind, "link_text": "Become a supplier", "fields": []})


def _analyse(browser, url):
    page = B.new_page(browser)
    try:
        B.goto(page, url)
        info = B.analyse(page)
        return info, R.pick_form(info["forms"])
    finally:
        B.close_page(page)


# ---------------------------------------------------------------- profile + never-stored values
def test_profile_facts_and_wrong_company_number_never_used(ctx):
    p = profile.get_profile(ctx)
    assert p["company_number"] == "12550743" and p["contact_email"] == "sales@constfix.co.uk"
    assert p["contact_phone"] == "020 3290 8568"
    flat = json.dumps(values_for(p))
    assert "07618138" not in flat and "8144 8113" not in flat and "info@constfix" not in flat
    ctx.db.kv_set(profile.KV_KEY, json.dumps({"company_number": "07618138"}))
    assert profile.get_profile(ctx)["company_number"] == "12550743"
    docs = profile.documents()
    assert set(docs) == {"insurance", "chas", "capability"}           # SafeContractor cert (wrong number) not attached


@pytest.mark.parametrize("text,field,bad", [
    ("40-11-62", "", True), ("71234568", "", True), ("sort code 401162", "", True), ("1234567891", "", True),
    ("QQ 12 34 56 C", "", True), ("my password is hunter2", "", True), ("born 04/07/1985", "", True),
    ("GB29 NWBK 6016 1331 9268 19", "", True), ("12550743", "company_number", False), ("GB123456789", "vat_number", False),
    ("020 3290 8568", "contact_phone", False), ("35", "staff_count", False), ("2020", "year_established", False),
    ("Emergencies same day where possible", "response_time", False)])
def test_sensitive_values_refused(text, field, bad):
    assert (profile.sensitive_problem(text, field) is not None) is bad


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **kw):
        self.sent.append(text)


def test_questionnaire_once_refuses_bank_details_and_completes(ctx):
    from leadbot.registrations import telegram as T
    n = FakeNotifier()
    first = T.command(ctx, n, "/profile", "")
    assert "VAT number" in first and ctx.db.kv_get(T.KV_PENDING) == "vat_number"
    assert T.handle_text(ctx, n, "sort code 40-11-62 acc 71234568")           # refused, nothing saved
    assert "Not saved" in n.sent[-1] and "vat_number" not in profile.answers(ctx.db)
    for answer in ("GB 123 4567 89", "2020", "35", "ok", "ok", "Emergencies: same day where possible.", "ok",
                   "skip", "skip", "none"):
        assert T.handle_text(ctx, n, answer)
    assert "Profile complete" in n.sent[-1]
    p = profile.get_profile(ctx)
    assert p["vat_number"] == "GB123456789" and p["year_established"] == "2020" and p["staff_count"] == "35"
    assert not profile.missing_questions(ctx.db) and not ctx.db.kv_get(T.KV_PENDING)
    assert not T.handle_text(ctx, n, "hello")                                 # no question open: not an answer
    dump = json.dumps([dict(r) for r in ctx.db.all("SELECT * FROM kv")] + [dict(r) for r in ctx.db.all("SELECT * FROM events")])
    for secret in ("40-11-62", "71234568"):
        assert secret not in dump


# ---------------------------------------------------------------- discovery
class FakeFetcher:
    def __init__(self, base):
        self.base = base

    def get(self, url, use_cache=True):
        from leadbot.http import Page
        path = url.replace(self.base, "").lstrip("/").split("?")[0]
        f = FIX / path
        return Page(url, url, 200, f.read_text()) if f.is_file() else Page(url, url, 404, "")


def test_discovery_finds_registration_pages_not_careers(rctx, site):
    fid = add_firm(rctx, site)
    rctx.fetcher = FakeFetcher(site)
    out = discover.run(rctx, limit=5)
    rows = {r["url"].rsplit("/", 1)[-1]: r for r in rctx.db.all("SELECT * FROM registrations WHERE firm_id=?", (fid,))}
    assert "simple.html" in rows and "careers.html" not in rows and out["found"] >= 2
    assert rows["simple.html"]["kind"] == "form" and rows["pqq.html"]["kind"] == "document"
    asked = json.loads(rows["simple.html"]["fields"])
    assert any("Company name" in f["label"] for f in asked)
    assert discover.run(rctx, limit=5)["looked"] == 0                            # looked at once per 60 days
    assert discover.kind_of("https://in-tendhost.co.uk/acme/aspx/Home", "<html></html>")[0] == "portal"
    assert discover.kind_of(f"{site}/account.html", (FIX / "account.html").read_text())[0] == "portal"


# ---------------------------------------------------------------- classification (live DOM)
def test_simple_form_is_automatic_optional_bank_boxes_blank(rctx, site, browser):
    info, form = _analyse(browser, f"{site}/simple.html")
    notes, plan = classify_registration(info, form, profile.get_profile(rctx), profile.documents())
    assert notes["auto"], notes
    vals = {st["label"]: st.get("value") for st in plan if st["act"] == "fill"}
    flat = json.dumps(plan)
    assert any(v == "12550743" for v in vals.values()) and "07618138" not in flat
    assert any(v == "WC2H 9JQ" for v in vals.values()) and any(v == "sales@constfix.co.uk" for v in vals.values())
    assert any((v or "").startswith("£5,000,000") or v == "5000000" for v in vals.values())
    labels = " ".join(st["label"] for st in plan)
    assert "Sort code" not in labels and "Account number" not in labels and "news" not in labels.lower()
    assert len(notes["sensitive_optional_blank"]) == 2
    ticks = [st["label"] for st in plan if st["act"] == "tick"]
    assert any("Plumbing" in t for t in ticks) and any("Electrical" in t for t in ticks) and not any("Gas" in t for t in ticks)
    assert any(st["act"] == "upload" and st["doc"] == "insurance" for st in plan)


@pytest.mark.parametrize("page,why", [("account.html", "account"), ("bank.html", "bank"),
                                      ("declaration.html", "declaration")])
def test_forms_needing_ray_are_never_automatic(rctx, site, browser, page, why):
    info, form = _analyse(browser, f"{site}/{page}")
    notes, plan = classify_registration(info, form, profile.get_profile(rctx), profile.documents())
    assert not notes["auto"] and why in (notes["why_not_auto"] + json.dumps(notes["left_for_ray"])).lower()
    for st in plan:                                     # never typed or ticked
        assert not any(w in st["label"].lower() for w in ("sort code", "account number", "utr", "password", "declare",
                                                          "code of conduct", "username"))


def test_privacy_tick_only_when_allowed_and_uploads_mapped(rctx, site, browser):
    info, form = _analyse(browser, f"{site}/upload.html")
    prof, docs = profile.get_profile(rctx), profile.documents()
    notes, _ = classify_registration(info, form, prof, docs, allow_privacy_tick=None)
    assert not notes["auto"] and "privacy" in notes["why_not_auto"]
    notes, plan = classify_registration(info, form, prof, docs, allow_privacy_tick=True)
    assert notes["auto"], notes
    up = {st["doc"] for st in plan if st["act"] == "upload"}
    assert up == {"insurance", "chas"}                  # H&S policy: not on file, left (optional)


# ---------------------------------------------------------------- end to end (forms lane)
def test_simple_form_sent_with_proof_and_no_secrets(rctx, site, browser):
    rctx.settings.dry_run = False
    fid = add_firm(rctx, site)
    rid = add_reg(rctx, fid, f"{site}/simple.html")
    out = R.run(rctx, browser=browser)
    assert out["sent"] == 1, out
    reg = rctx.db.one("SELECT * FROM registrations WHERE id=?", (rid,))
    assert reg["status"] == "sent" and reg["message_id"]
    msg = rctx.db.one("SELECT * FROM messages WHERE id=?", (reg["message_id"],))
    assert msg["kind"] == "registration" and msg["status"] == "sent" and msg["proof_level"] in ("page", "server")
    assert rctx.gate_calls == [(fid, "registration", "registration")]
    path, ctype, body = Handler.posts[-1]
    text = body.decode(errors="replace")
    assert "12550743" in text and "07618138" not in text
    assert "sort_code=&" in text and "account_number=&" in text           # optional bank boxes sent empty
    assert "hp_website=&" in text or "hp_website=" not in text.split("hp_website=")[-1][:1]
    assert "news=" not in text                                            # marketing box never ticked
    # second run: once per firm (found rows only)
    assert R.run(rctx, browser=browser)["sent"] == 0


def test_ray_forms_queued_with_left_boxes_and_nothing_sent(rctx, site, browser):
    rctx.settings.dry_run = False
    fid = add_firm(rctx, site, "Bankco")
    rid = add_reg(rctx, fid, f"{site}/bank.html")
    out = R.run(rctx, browser=browser)
    assert out["waiting_ray"] == 1 and not Handler.posts
    reg = rctx.db.one("SELECT * FROM registrations WHERE id=?", (rid,))
    left = json.loads(reg["left_json"])
    assert {"Sort code *", "Account number *", "UTR *"} <= {x["label"] for x in left}
    q = rctx.db.one("SELECT * FROM ray_queue WHERE kind='registration'")
    assert q and "Sort code" in q["detail"] and "12550743" in q["detail"]
    assert not rctx.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='registration'")


def test_gate_refusal_skips(rctx, site, browser):
    fid = add_firm(rctx, site, "Blocked")
    rctx.db.kv_set(f"gate_block_{fid}", "1")
    rid = add_reg(rctx, fid, f"{site}/simple.html")
    assert R.run(rctx, browser=browser)["skipped"] == 1
    assert rctx.db.one("SELECT status FROM registrations WHERE id=?", (rid,))["status"] == "skipped"
    assert not Handler.posts


def test_pqq_document_filled_copy_leaves_bank_and_signature(rctx, site):
    import docx
    fid = add_firm(rctx, site, "Pqq")
    rctx.fetcher = FakeFetcher(site)
    from leadbot.http import PoliteFetcher
    real = PoliteFetcher(rctx.settings.data_dir / "fcache", per_host_delay=0)
    rctx.fetcher = real
    rid = upsert(rctx.db, {"firm_id": fid, "url": f"{site}/pqq.html", "kind": "document",
                           "doc_url": f"{site}/contractor-pqq.docx", "fields": []})
    out = R.run(rctx)
    assert out["prepared"] == 1, out
    reg = rctx.db.one("SELECT * FROM registrations WHERE id=?", (rid,))
    d = docx.Document(reg["file_path"])
    cells = {r.cells[0].text: r.cells[1].text for r in d.tables[0].rows}
    assert cells["Company name"] == "ConstFix Ltd" and cells["Company registration number"] == "12550743"
    assert cells["Bank sort code"] == "" and cells["Account number"] == "" and cells["Signature"] == ""
    assert cells["Unique Taxpayer Reference (UTR)"] == ""
    assert cells["Public liability insurance"] == "£5,000,000"


def test_gate_registration_kind_rules(ctx):
    from leadbot.checker.gate import send_gate
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) "
                        "VALUES ('Gate Ltd','gate.test','https://gate.test','test','verified','none',0)")
    ok, why = send_gate(ctx, fid, "registration", "registration")
    assert ok, why                                       # not cold marketing: no fact / channel / corporate rule
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,datetime('now'))",
                  (fid, "registration", "registration", "x", "sent"))
    ok, why = send_gate(ctx, fid, "registration", "registration")
    assert not ok and "once per firm" in why
    fid2 = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) "
                         "VALUES ('Recent Ltd','recent.test','https://recent.test','test','contacted','form',1)")
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,datetime('now'))",
                  (fid2, "form", "first", "x", "sent"))
    ok, why = send_gate(ctx, fid2, "registration", "registration")
    assert not ok and "30-day" in why


def test_report_line_and_registrations_text(rctx, site):
    from leadbot.registrations import telegram as T
    fid = add_firm(rctx, site, "Listed")
    add_reg(rctx, fid, f"{site}/simple.html")
    assert "1 found" in R.report_line(rctx)
    assert "FOUND, NOT STARTED" in T.registrations_text(rctx)


def test_dashboard_card_read_only(rctx, site):
    import sqlite3
    from leadbot.webapp.registrations_card import safe_card
    fid = add_firm(rctx, site, "Card")
    rid = add_reg(rctx, fid, f"{site}/bank.html")
    rctx.db.execute("UPDATE registrations SET status='waiting_ray', left_json=? WHERE id=?",
                    (json.dumps([{"label": "Sort code *", "why": "bank"}]), rid))
    conn = sqlite3.connect(f"file:{rctx.settings.db_path}?mode=ro", uri=True)
    try:
        c = safe_card(conn, None, TUESDAY_11AM, True)
    finally:
        conn.close()
    assert c["waiting"][0]["left"] == ["Sort code *"] and c["profile_left"]


def test_upload_form_attaches_documents_when_privacy_ticks_allowed(rctx, site, browser):
    rctx.settings.dry_run = False
    rctx.settings.allow_privacy_tickbox = True
    fid = add_firm(rctx, site, "Uploadco")
    add_reg(rctx, fid, f"{site}/upload.html")
    out = R.run(rctx, browser=browser)
    assert out["sent"] == 1, out
    _path, ctype, body = Handler.posts[-1]
    assert ctype.startswith("multipart/form-data")
    assert b"insurance_certificate_2026-27.pdf" in body and b"chas_certificate.pdf" in body
    assert b"safecontractor" not in body.lower() and b"07618138" not in body
    assert b'name="hs_policy"; filename=""' in body or b"hs_policy" not in body.split(b"filename=")[-1][:40]
