"""Agent 10 (Ray 16 Dec 02:11: "why are we finding leads that have problems, can you not make filters for this?"):
form signals at check time, hard filters before the lane, the nightly success predictor and the queue order."""
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

from leadbot.audit import RODB
from leadbot.checker import check as CK
from leadbot.checker import gate as G
from leadbot.checker.site import Site, choose_form
from leadbot.context import UK
from leadbot.forms import prefilter as P
from leadbot.forms import signals as SG

CF7_V3_VAPTCHA = """<html><head><meta name="generator" content="WordPress 6.4">
<script src="/wp-content/plugins/contact-form-7/includes/js/index.js"></script>
<script src="https://www.google.com/recaptcha/api.js?render=6LcABCDEFGHIJKLMNOPQRSTUVWXYZ12345"></script>
<script src="/wp-content/plugins/vaptcha-human-verification/x.js"></script></head><body>
<form class="wpcf7-form" action="/contact/#wpcf7-f1"><input name="your-name"><textarea name="msg"></textarea></form>
</body></html>"""
MAILTO = "<html><body><form action='mailto:info@acme.co.uk' enctype='text/plain'><textarea></textarea></form></body></html>"
TENANT = ("<html><body><form action='https://api.web3forms.com/submit'><h3>Book a viewing</h3><input name='move_in'>"
          "<textarea></textarea></form></body></html>")
WIX = "<html><head><script src='https://static.parastorage.com/x.js'></script></head><body><form></form></body></html>"
PHP = "<html><body><form action='sendmail.php' method='post'><textarea></textarea></form></body></html>"
TURN = ("<html><body><form action=''><textarea></textarea><div class='cf-turnstile' data-sitekey='0x4AAA'></div>"
        "</form><script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script></body></html>")
CLEAN = ("<html><head><script src='/wp-content/plugins/cleantalk-spam-protect/js/apbct-public-bundle.min.js'></script>"
         "</head><body><form><input type='hidden' name='ct_checkjs'><textarea></textarea></form></body></html>")


@pytest.fixture
def pctx(ctx):
    ctx.now = lambda: datetime(2026, 12, 16, 3, 0, tzinfo=UK)
    P.ensure_columns(ctx.db)
    return ctx


def firm(ctx, name, notes=None, channel="form", status="verified", score=0.5, form_url=None):
    dom = name.lower().replace(" ", "") + ".co.uk"
    return ctx.db.execute(
        "INSERT INTO firms(name, domain, website, source, status, channel, form_url, form_notes, score, is_corporate, "
        "fact_quote, fact_url) VALUES (?,?,?,?,?,?,?,?,?,1,'q','https://x')",
        (name, dom, f"https://{dom}/", "test", status, channel, form_url or f"https://{dom}/contact",
         json.dumps(notes) if notes is not None else None, score)).lastrowid


def msg(ctx, fid, state, text="", status=None, tool=None, variant=None):
    st = status or ("sent" if state in ("accepted", "submitted") else "failed")
    return ctx.db.execute(
        "INSERT INTO messages(firm_id, channel, kind, body, status, track_state, provider, blocked_reason, variant) "
        "VALUES (?, 'form', 'first', 'x', ?, ?, ?, ?, ?)", (fid, st, state, tool, text or None, variant)).lastrowid


# ---------------------------------------------------------------- signals
def test_signals_from_the_page():
    s = SG.from_html(CF7_V3_VAPTCHA, "https://www.acme.co.uk/contact/")
    assert s["tool"] == "Contact Form 7" and s["builder"] == "wordpress" and s["action_host"] == "own"
    assert s["human_check"] == ["recaptcha_v3", "vaptcha"]
    assert s["plugins"] == ["contact-form-7", "vaptcha-human-verification"] and not s["mailto"]
    m = SG.from_html(MAILTO, "https://acme.co.uk/contact")
    assert m["mailto"] and m["action_host"] == "mailto"
    t = SG.from_html(TENANT, "https://acme.co.uk/contact")
    assert t["tenant_only"] and t["action_host"] == "api.web3forms.com"
    assert SG.from_html(WIX, "https://acme.co.uk/")["builder"] == "wix"
    assert SG.from_html(PHP, "https://acme.co.uk/")["builder"] == "static_php"
    assert SG.from_html(TURN, "https://acme.co.uk/")["human_check"] == ["turnstile"]
    assert SG.from_html(CLEAN, "https://acme.co.uk/")["human_check"] == ["cleantalk"]
    assert SG.from_html("<html><form><textarea></textarea></form></html>", "https://a.co.uk/")["human_check"] == []


def test_tenant_only_form_used_only_when_there_is_no_other():
    site = Site(domain="acme.co.uk")
    base = {"kind": "general", "page_kind": "contact", "captcha_kinds": [], "url": "https://acme.co.uk/contact"}
    site.forms = [{**base, "index": 0, "signals": {"tenant_only": True}},
                  {**base, "index": 1, "url": "https://acme.co.uk/enquiry", "signals": {"tenant_only": False}}]
    url, flags = choose_form(site)
    assert url == "https://acme.co.uk/enquiry" and flags["signals"] == {"tenant_only": False}
    site.forms = site.forms[:1]
    url, flags = choose_form(site)
    assert url == "https://acme.co.uk/contact" and flags["signals"]["tenant_only"] is True


# ---------------------------------------------------------------- at check time
def test_at_check_hard_human_mailto_soft_and_learned(pctx):
    n = P.at_check(pctx, 1, {"form_kind": "general", "captcha": False, "signals": {"human_check": ["turnstile"]}})
    assert n["human_check"] == ["turnstile"] and n["captcha"] and "human check" in n["captcha_kind"]
    assert not CK.usable_form({**n, "inspected": False})
    v3 = P.at_check(pctx, 1, {"form_kind": "general", "captcha": False, "signals": {"human_check": ["recaptcha_v3"]}})
    assert "human_check" not in v3 and not v3["captcha"]                  # reCAPTCHA v3 alone: predictor signal only
    m = P.at_check(pctx, 1, {"form_kind": "general", "signals": {"mailto": True}})
    assert m["mailto"] and not CK.usable_form(m) and P.channel_for(m) == "ray"
    pctx.db.kv_set(P.KV_RATES, json.dumps({"learned_slugs": ["humancheck-pro"]}))
    lp = P.at_check(pctx, 1, {"form_kind": "general", "signals": {"plugins": ["humancheck-pro"], "human_check": []}})
    assert lp["human_check"] == ["plugin:humancheck-pro"] and lp["signals"]["human_check"] == ["plugin:humancheck-pro"]
    pctx.db.kv_set(P.KV_RATES, json.dumps({"demoted": ["hc:recaptcha_v3"]}))   # v3 proven near zero: now hard
    assert P.at_check(pctx, 1, {"form_kind": "general", "signals": {"human_check": ["recaptcha_v3"]}})["human_check"]
    assert P.at_check(pctx, 1, {"form_kind": "repair", "signals": {"human_check": ["turnstile"]}}).get("human_check") \
        is None                                                           # not a general form: nothing to route


def test_hard_list_is_tunable(pctx, monkeypatch):
    real = pctx.tunables.get
    monkeypatch.setattr(pctx.tunables, "get", lambda *k, default=None: ["vaptcha"] if k == ("forms_filter", "hard_human")
                        else real(*k, default=default))
    assert P.hard_human_keys(pctx) == {"vaptcha"}
    assert not P.at_check(pctx, 1, {"form_kind": "general", "signals": {"human_check": ["cleantalk"]}}).get("human_check")


def test_checker_score_is_scaled_by_predicted_success(pctx):
    out = CK._queue_score(pctx, 0.5, {"signals": {"tool": "Contact Form 7"}})
    assert out["score"] == 0.5 and out["check_score"] == 0.5 and out["form_pred"] == P.DEFAULT_RATE   # no data yet
    pctx.db.kv_set(P.KV_RATES, json.dumps({"overall": {"n": 100, "ok": 60, "rate": 0.6},
                                           "groups": {"tool:Wix": {"n": 40, "ok": 2, "rate": 0.05}},
                                           "demoted": ["tool:Wix"]}))
    w = CK._queue_score(pctx, 0.5, {"signals": {"tool": "Wix"}})
    assert w["score"] == pytest.approx(0.005) and w["check_score"] == 0.5 and "tool:Wix: 2/40" in w["form_pred_why"]


# ---------------------------------------------------------------- filters + the send gate
def test_mark_routes_and_the_gate_blocks_the_lane(pctx):
    hc = firm(pctx, "Human Lettings", notes={"form_kind": "general"})
    br = firm(pctx, "Broken Lettings")
    assert P.mark(pctx, pctx.db.one("SELECT * FROM firms WHERE id=?", (hc,)), "human_check", "Please confirm you're human")
    f = pctx.db.one("SELECT channel, form_notes FROM firms WHERE id=?", (hc,))
    assert f["channel"] == "assist" and json.loads(f["form_notes"])["captcha"] is True
    assert P.mark(pctx, pctx.db.one("SELECT * FROM firms WHERE id=?", (br,)), "broken", "SMTP Error: Could not authenticate")
    assert pctx.db.scalar("SELECT channel FROM firms WHERE id=?", (br,)) == "ray"
    q = pctx.db.one("SELECT * FROM ray_queue WHERE firm_id=? AND kind='form_by_hand'", (br,))
    assert q and q["status"] == "open" and "SMTP" in json.loads(q["detail"])["why"]
    assert not P.mark(pctx, pctx.db.one("SELECT * FROM firms WHERE id=?", (br,)), "broken", "again")      # idempotent
    assert pctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE firm_id=?", (br,)) == 1
    ok, why = G.send_gate(pctx, br, "form", "rotation")
    assert not ok and "mail is broken" in why
    assert "human check" in P.gate_block(pctx, hc) and P.gate_block(pctx, hc, assist=True) is None
    assert P.gate_block(pctx, br, assist=True)                            # broken: not for Ray's CAPTCHA helper either
    pctx.now = lambda: datetime(2027, 3, 1, 3, 0, tzinfo=UK)              # 60 days later: tried again
    assert P.gate_block(pctx, br) is None


def test_after_verify_files_mailto_and_human_check(pctx):
    m = firm(pctx, "Mail Lettings", notes={"mailto": True}, channel="ray")
    h = firm(pctx, "Check Lettings", notes={"human_check": ["turnstile"], "captcha": True}, channel="assist")
    assert P.after_verify(pctx, m) == "mailto" and P.after_verify(pctx, h) == "human_check"
    assert P.filtered(pctx.db, m)["kind"] == "mailto" and P.filtered(pctx.db, h)["kind"] == "human_check"
    assert pctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='form_by_hand'") == 1


def test_sweep_failures(pctx):
    a = firm(pctx, "Ledra Lettings")
    b = firm(pctx, "Smtp Lettings")
    c = firm(pctx, "Gone Lettings")
    d = firm(pctx, "Ours Lettings")
    msg(pctx, a, "rejected", "error or validation message: 'Verification Please confirm you're human.'")
    msg(pctx, b, "rejected", "error shown: Email sending is not configured")
    msg(pctx, c, "rejected", "the site's server refused it (Contact Form 7, HTTP 404)")
    msg(pctx, d, "populated", "browser validation stopped the form: Email*")
    msg(pctx, d, "rejected", "verification failed", variant="assist")     # Ray's own CAPTCHA helper: not ours to filter
    out = P.sweep_failures(pctx)
    assert out == {"human_check": 1, "broken": 1, "notfound": 1}
    assert P.filtered(pctx.db, d) is None
    assert P.sweep_failures(pctx) == {"human_check": 0, "broken": 0, "notfound": 0}


# ---------------------------------------------------------------- the predictor
def _history(ctx):
    sig_cf7 = {"tool": "Contact Form 7", "builder": "wordpress", "action_host": "own", "human_check": [],
               "plugins": ["contact-form-7"]}
    sig_wix = {"tool": "Wix", "builder": "wix", "action_host": "js", "human_check": [], "plugins": []}
    sig_vap = {"tool": "Elementor", "builder": "wordpress", "action_host": "own", "human_check": [],
               "plugins": ["elementor", "vaptcha-human-verification"]}
    for i in range(12):
        f = firm(ctx, f"Cf{i} Lettings", notes={"signals": sig_cf7})
        msg(ctx, f, "accepted" if i < 9 else "rejected")
    for i in range(22):
        f = firm(ctx, f"Wx{i} Lettings", notes={"signals": sig_wix})
        msg(ctx, f, "accepted" if i < 1 else "no_effect")
    for i in range(3):
        f = firm(ctx, f"Vp{i} Lettings", notes={"signals": sig_vap})
        msg(ctx, f, "rejected", "error or validation message: 'Verification Please confirm you're human.'")
    f = firm(ctx, "Skip Lettings", notes={"signals": sig_cf7})
    msg(ctx, f, "skipped", status="blocked")                              # never tried: not counted


def test_learn_rates_demotes_and_learns_plugins(pctx):
    _history(pctx)
    r = P.learn(pctx)
    assert r["overall"] == {"n": 37, "ok": 10, "rate": round(10 / 37, 3)}
    assert r["groups"]["tool:Contact Form 7"] == {"n": 12, "ok": 9, "rate": 0.75}
    assert r["groups"]["tool:Wix"]["n"] == 22 and r["demoted"] == ["builder:wix", "posts:js", "tool:Wix"]
    assert r["learned_slugs"] == ["vaptcha-human-verification"]           # elementor is too common to be learned
    pred, why, demoted = P.predict(pctx, {"tool": "Contact Form 7", "builder": "wordpress", "action_host": "own"})
    assert 0.5 < pred < 0.75 and not demoted
    assert P.predict(pctx, {"tool": "Wix"})[2] is True
    assert P.predict(pctx, {"tool": "Jotform"})[1] == "overall rate"     # no group with enough tries


def test_apply_scores_orders_the_queue_without_compounding(pctx):
    from leadbot.forms import submit
    _history(pctx)
    good = firm(pctx, "Good Lettings", score=0.4, notes={"signals": {"tool": "Contact Form 7", "builder": "wordpress"}})
    bad = firm(pctx, "Wixy Lettings", score=0.9, notes={"signals": {"tool": "Wix", "builder": "wix"}})
    P.learn(pctx)
    P.apply_scores(pctx)
    s1 = {r["id"]: r for r in pctx.db.all("SELECT * FROM firms WHERE id IN (?,?)", (good, bad))}
    assert s1[bad]["score"] == pytest.approx(0.009) and s1[bad]["check_score"] == 0.9
    assert s1[good]["score"] > s1[bad]["score"]
    P.apply_scores(pctx)                                                  # nightly again: same numbers
    s2 = {r["id"]: r["score"] for r in pctx.db.all("SELECT id, score FROM firms WHERE id IN (?,?)", (good, bad))}
    assert s2 == {good: s1[good]["score"], bad: s1[bad]["score"]}
    order = [r["id"] for r in submit.pick_firms(pctx, 200) if r["id"] in (good, bad)]
    assert order == [good, bad]                                           # demoted firm last, never dropped


def test_backfill_signals_from_the_fetchers_cache(pctx):
    f = firm(pctx, "Cache Lettings", notes={"form_kind": "general"})
    url = pctx.db.scalar("SELECT form_url FROM firms WHERE id=?", (f,))
    path = pctx.fetcher._cache_path(url)
    path.write_text(json.dumps({"url": url, "final_url": url, "status": 200, "text": TURN, "blocked": False,
                                "error": None}))
    firm(pctx, "Nocache Lettings", notes={"form_kind": "general"})
    assert P.backfill_signals(pctx) == 1
    notes = json.loads(pctx.db.scalar("SELECT form_notes FROM firms WHERE id=?", (f,)))
    assert notes["signals"]["human_check"] == ["turnstile"] and notes["form_kind"] == "general"


def test_nightly_end_to_end(pctx):
    _history(pctx)
    out = P.nightly(pctx)
    # CONV1: the 22 Wix firms leave the forms lane first (their form's human check: the CAPTCHA-form route)
    assert out["tried"] == 37 and "tool:Wix" in out["demoted_groups"] and sum(out["wix"].values()) == 22
    assert out["firms"] >= 37 - 22
    assert pctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='form_predict'") == 1


# ---------------------------------------------------------------- words for Ray
def test_filtered_line_pulse_and_card(pctx, monkeypatch):
    assert P.filtered_line(pctx.db, "2026-12-16 00:00:00") is None
    for i, kind in enumerate(("human_check", "human_check", "mailto", "broken")):
        f = firm(pctx, f"Line{i} Lettings")
        P.mark(pctx, pctx.db.one("SELECT * FROM firms WHERE id=?", (f,)), kind, "x")
    line = P.filtered_line(pctx.db, "2000-01-01 00:00:00")
    assert line == "Filtered before sending today: 2 human-check → your CAPTCHA queue · 2 mailto/broken → send by hand"
    import sqlite3
    from leadbot.webapp import cards
    conn = sqlite3.connect(pctx.settings.db_path)
    card = cards.form_blockers(conn, pctx.limits, datetime.now(UK), False)
    assert card["filtered_line"] == line
    from leadbot import report
    monkeypatch.setattr(report, "window_counts", lambda c, a, b: {"forms": 1, "emails": 0, "replies": 0, "positive": 0,
                                                                  "complaints": 0, "failed": 0, "confirmed": 1,
                                                                  "unconfirmed": 0})
    monkeypatch.setattr(report, "forms_today", lambda c: {"done": 1, "target": 500, "confirmed": 1})
    pctx.now = lambda: datetime.now(UK)
    assert "🧹 Filtered before sending today: 2 human-check" in report.pulse_line(pctx, datetime.now(UK), datetime.now(UK))


def test_read_only_report_and_allowlist(pctx):
    assert "No rates learned yet" in P.report(RODB(pctx.settings.db_path))
    _history(pctx)
    P.nightly(pctx)
    text = P.report(RODB(pctx.settings.db_path))
    assert "tool:Wix: 1/22 = 4%" in text and "⬇ demoted (end of queue)" in text
    assert "vaptcha-human-verification" in text
    p = Path(__file__).resolve().parent.parent / "deploy" / "updater" / "core.py"
    spec = importlib.util.spec_from_file_location("upd_core_prefilter", p)
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_prefilter"] = core
    spec.loader.exec_module(core)
    assert [c.args for c in core.parse_request("leadbot forms.prefilter --report")] == [["forms.prefilter", "--report"]]
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot forms.prefilter --apply")


def test_jobs_scheduled():
    from leadbot import main
    src = Path(main.__file__).read_text()
    assert 'Job("form_predict", job_form_predict, at="02:40")' in src
    assert 'Job("form_filter", job_form_filter, every=timedelta(minutes=30))' in src
    assert '"forms.prefilter"' in src


# ---------------------------------------------------------------- through the real checker (crawl -> channel)
CF_HOME = """<html><head><title>Quill Block Management | Block management</title></head>
<body><nav><a href="/contact-us">Contact</a></nav><h1>Block management for leaseholders</h1>
<p>Founded in 1998, we now manage 140 blocks across Hackney, Islington and Haringey.</p>
<footer><p>Quill Block Management Ltd. Registered in England and Wales No. 07654321. Office: 10 Mare Street, London
E8 1AA.</p></footer></body></html>"""
CF_CONTACT = {
    "clean": """<html><head><script src='/wp-content/plugins/cleantalk-spam-protect/js/apbct-public-bundle.min.js'>
</script></head><body><h2>Contact us</h2><form action="/send" method="post"><input name="name">
<input type="email" name="email"><textarea name="message"></textarea><button>Send</button></form></body></html>""",
    "mailto": """<html><body><h2>Contact us</h2><form action="mailto:info@quillblocks.co.uk" enctype="text/plain">
<input name="name"><textarea name="message"></textarea><button>Send</button></form></body></html>""",
    "plain": """<html><body><h2>Contact us</h2><form action="/send" method="post"><input name="name">
<input type="email" name="email"><textarea name="message"></textarea><button>Send</button></form></body></html>""",
}


@pytest.fixture
def web(pctx, tmp_path, monkeypatch):
    import httpx
    from leadbot.checker import apis
    from leadbot.http import PoliteFetcher
    state = {"contact": "plain"}
    ch = {"company_name": "QUILL BLOCK MANAGEMENT LTD", "company_number": "07654321", "company_status": "active",
          "type": "ltd", "registered_office_address": {"postal_code": "E8 1AA"}}

    def handler(req):
        host, path = req.url.host, req.url.path
        if host == "api.company-information.service.gov.uk":
            if path.startswith("/company/"):
                return httpx.Response(200, json=ch)
            return httpx.Response(200, json={"items": []})
        if path == "/":
            return httpx.Response(200, html=CF_HOME)
        if path == "/contact-us":
            return httpx.Response(200, html=CF_CONTACT[state["contact"]])
        return httpx.Response(404, text="nope")

    pctx.fetcher = PoliteFetcher(tmp_path / "cache", per_host_delay=0,
                                 client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))
    pctx.settings.companies_house_key = "chkey"
    pctx.settings.millionverifier_key = None
    monkeypatch.setattr(apis, "mx_lookup", lambda d: True)
    return state


def _check(pctx, web, page):
    web["contact"] = page
    fid = pctx.db.execute("INSERT INTO firms(name, domain, website, source) VALUES ('Quill Block Management', "
                          "'quillblocks.co.uk', 'https://quillblocks.co.uk/', 'test')").lastrowid
    out = CK.check_firm(pctx, fid)
    return out, pctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def test_checker_plain_form_stays_in_the_lane_with_signals(pctx, web):
    out, f = _check(pctx, web, "plain")
    assert out == "verified" and f["channel"] == "form"
    notes = json.loads(f["form_notes"])
    assert notes["signals"]["action_host"] == "own" and notes["signals"]["human_check"] == []
    assert f["check_score"] is not None and f["form_pred"] is not None          # queue score from the predictor
    assert not P.filtered(pctx.db, f["id"])


def test_checker_background_human_check_goes_to_rays_queue_not_the_lane(pctx, web, monkeypatch):
    import leadbot.assist.core as AC
    monkeypatch.setattr(AC, "assist_wanted", lambda ctx, notes: bool(notes.get("captcha")))
    out, f = _check(pctx, web, "clean")
    notes = json.loads(f["form_notes"])
    assert "cleantalk" in notes["signals"]["human_check"] and notes["captcha"] is True
    assert out == "verified" and f["channel"] == "assist"
    assert P.filtered(pctx.db, f["id"])["kind"] == "human_check"
    ok, why = G.send_gate(pctx, f["id"], "form")
    assert not ok


def test_checker_mailto_form_goes_to_send_by_hand(pctx, web):
    out, f = _check(pctx, web, "mailto")
    assert out == "verified" and f["channel"] == "ray"
    assert json.loads(f["form_notes"])["mailto"] is True
    assert P.filtered(pctx.db, f["id"])["kind"] == "mailto"
    assert pctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE firm_id=? AND status='open'", (f["id"],)) == 1
