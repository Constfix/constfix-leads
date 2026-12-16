"""Did the form really reach them? (agent 2, 15 Dec: Ray's 'proof shows no thank-you' and 'maybe our submissions are
not going in'). Network evidence, stricter thank-you reading, phone-sized proof pictures, the wrong-form guard,
auto-reply confirmation, the dashboard / Telegram wording and the read-only proof audit."""
import json
from datetime import timedelta
from pathlib import Path

import pytest

import leadbot.forms.submit as S
from leadbot.forms import proof as P
from leadbot.forms import submit_due_forms
from leadbot.proof_words import caption, level_of
from tests.test_forms import BODY, TUESDAY_10AM, Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)            # 3 s for a result, no extra wait (fast tests)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    return fctx


def _run(ctx, browser):
    return submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))


# ---------------------------------------------------------------- network answers (no browser)
H = "www.acme.co.uk"


@pytest.mark.parametrize("st,verdict,words", [
    ("mail_sent", "accept", "Contact Form 7: mail_sent"),
    ("spam", "reject", "spam filter"),
    ("mail_failed", "reject", "they never got it"),
    ("validation_failed", "reject", "field was wrong"),
    ("aborted", "reject", "stopped it")])
def test_cf7_rest_answers(st, verdict, words):
    r = P.classify_response(f"https://{H}/wp-json/contact-form-7/v1/contact-forms/12/feedback", "POST", 200,
                            "application/json", json.dumps({"status": st, "message": "x"}), page_host=H)
    assert r["verdict"] == verdict and words in r["note"] and r["kind"] == "cf7"
    assert r["strong"] is (verdict == "reject")


def test_cf7_rest_route_form_and_http_error():
    r = P.classify_response(f"https://{H}/?rest_route=/contact-form-7/v1/contact-forms/3/feedback", "POST", 200,
                            "application/json", '{"status":"mail_sent"}', page_host=H)
    assert r["verdict"] == "accept"
    r = P.classify_response(f"https://{H}/wp-json/contact-form-7/v1/contact-forms/3/feedback", "POST", 403,
                            "text/html", None, page_host=H)
    assert r["verdict"] == "reject" and r["strong"] and "HTTP 403" in r["note"]


def test_admin_ajax_only_for_form_actions():
    url = f"https://{H}/wp-admin/admin-ajax.php"
    ok = P.classify_response(url, "POST", 200, "application/json", '{"success":true,"data":{}}',
                             action="elementor_pro_forms_send_form", page_host=H)
    assert ok["verdict"] == "accept" and ok["note"] == "Elementor: success"
    no = P.classify_response(url, "POST", 200, "application/json",
                             '{"success":false,"data":{"message":"Your submission failed because of an error."}}',
                             action="elementor_pro_forms_send_form", page_host=H)
    assert no["verdict"] == "reject" and no["strong"] and "submission failed" in no["note"]
    assert P.classify_response(url, "POST", 200, "application/json", '{"success":true}', action="heartbeat",
                               page_host=H) is None
    assert P.classify_response(url, "POST", 200, "application/json", '{"success":true}', action="",
                               page_host=H) is None
    nf = P.classify_response(url, "POST", 200, "application/json", '{"data":{},"errors":[]}', action="nf_ajax_submit",
                             page_host=H)
    assert nf["verdict"] == "accept"
    nf = P.classify_response(url, "POST", 200, "application/json", '{"errors":{"fields":{"3":"This is required"}}}',
                             action="nf_ajax_submit", page_host=H)
    assert nf["verdict"] == "reject"
    assert P._ajax_action("your-name=Ray&action=wpforms_submit&x=1") == "wpforms_submit"
    assert P._ajax_action('--b\r\nContent-Disposition: form-data; name="action"\r\n\r\nfrm_entries_create\r\n') == \
        "frm_entries_create"


def test_third_party_services_and_noise():
    hs = P.classify_response("https://api.hsforms.com/submissions/v3/integration/submit/1/abc", "POST", 200,
                             "application/json", '{"inlineMessage":"Thanks"}', page_host=H)
    assert hs["verdict"] == "accept" and "HubSpot" in hs["note"]
    hs = P.classify_response("https://forms.hsforms.com/submissions/v3/public/submit/formsnext/multipart/1/2", "POST",
                             400, "application/json", '{"errors":[{"message":"Email is invalid"}]}', page_host=H)
    assert hs["verdict"] == "reject" and "Email is invalid" in hs["note"]
    fs = P.classify_response("https://formspree.io/f/xyz", "POST", 200, "application/json", '{"ok":true}', page_host=H)
    assert fs["verdict"] == "accept"
    wix = P.classify_response(f"https://{H}/_api/wix-forms/v1/submit-form", "POST", 200, "application/json", "{}",
                              page_host=H)
    assert wix["verdict"] == "accept"
    # never the form: analytics, other sites, GETs, beacons
    for url in ("https://www.google-analytics.com/g/collect?v=2", "https://region1.google-analytics.com/g/collect",
                "https://www.facebook.com/tr/", "https://other-site.com/api/contact",
                f"https://{H}/cdn-cgi/rum?x", f"https://{H}/wp-json/wp/v2/posts"):
        assert P.classify_response(url, "POST", 200, "application/json", '{"ok":true}', page_host=H) is None, url
    assert P.classify_response(f"https://{H}/api/contact", "GET", 200, "application/json", '{"ok":true}',
                               page_host=H) is None


def test_generic_answers():
    g = lambda code, ctype, body, **kw: P.classify_response(f"https://{H}/api/contact", "POST", code, ctype, body,  # noqa: E731
                                                             page_host="acme.co.uk", **kw)
    assert g(200, "application/json", '{"status":"success"}')["verdict"] == "accept"
    no = g(200, "application/json", '{"success":false,"message":"Invalid email"}')
    assert no["verdict"] == "reject" and no["strong"] and "Invalid email" in no["note"]
    assert g(200, "text/html", None, rtype="document")["note"] == "the page took the form (HTTP 200)"
    assert g(303, "", None, rtype="document", location="/thanks/")["note"] == "the page took the form (HTTP 303 → /thanks/)"
    e = g(500, "text/html", None)
    assert e["verdict"] == "reject" and not e["strong"]                 # a bare HTTP error is weak evidence


def test_a_server_message_that_repeats_our_text_is_never_kept():
    body = json.dumps({"success": False, "data": {"message": "Hello, I saw that Acme Lettings was founded in 2017"}})
    r = P.classify_response(f"https://{H}/api/contact", "POST", 200, "application/json", body, page_host=H,
                            echo="name=Ray&message=Hello, I saw that Acme Lettings was founded in 2017 by people")
    assert r["verdict"] == "reject" and "Acme" not in r["note"] and "2017" not in r["note"]


def test_new_success_is_strict_about_weak_words_and_cookie_banners():
    before = {"all": "Contact us Opening hours", "near": "Your name Email Message Send"}
    far = {"all": "Contact us Opening hours. Planning applications received.", "near": before["near"],
           "added": "Planning applications received."}
    assert not P.new_success(before, far)                               # 'received' far from the form
    near = {"all": before["all"] + " Message received.", "near": before["near"] + " | Message received.",
            "added": "Message received."}
    assert P.new_success(before, near)
    thanks = {"all": before["all"] + " Thanks, we'll be in touch.", "near": before["near"], "added": ""}
    assert P.new_success(before, thanks)                                 # 'thank you' counts anywhere new
    assert not P.new_success(before, {**before, "added": ""})


def test_levels_and_captions():
    assert level_of("sent", None, None) == "page"
    assert level_of("sent", "sent_unconfirmed: form cleared, no confirmation and no error") == "unconfirmed"
    assert level_of("failed", "no success message seen") == "unconfirmed"            # older builds
    assert level_of("failed", "error shown: cf7:invalid") == "failed"
    assert level_of("sent", None, "email") == "email"
    assert caption("server", None, "Contact Form 7: mail_sent") == ("good", "Server accepted (Contact Form 7: mail_sent)")
    assert caption("page", "Thanks, we'll be in touch", "") == ("good", "Site confirmed: 'Thanks, we'll be in touch'")
    tone, c = caption("unconfirmed", None, "", "sent_unconfirmed: form cleared, no confirmation and no error")
    assert tone == "warn" and c == "No thank-you shown – form cleared, may not have arrived"
    tone, c = caption("email", "Thanks", "email: acme.co.uk 'Automatic reply: Enquiry'; Contact Form 7: mail_sent")
    assert tone == "good" and c.startswith("Confirmed by email from acme.co.uk")
    assert caption("failed", None, "", "the site's spam filter rejected it (Contact Form 7: spam)")[0] == "bad"


# ---------------------------------------------------------------- in the browser
def test_server_said_yes_without_any_message_is_server_level(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=cf7rest", key="pr_cf7")
    assert _run(live, browser)["sent"] == 1
    m = _msg(live, fid)
    assert m["status"] == "sent" and m["blocked_reason"] is None
    assert m["proof_level"] == "server" and "Contact Form 7: mail_sent" in m["proof_net"]
    assert BODY[:30] not in (m["proof_net"] or "") and "Ray" not in (m["proof_net"] or "")   # never the request body
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?", (fid,))["data"])
    assert ev["detail"] == "server accepted (Contact Form 7: mail_sent)" and ev["proof"] == "server"


def test_server_rejection_beats_a_thank_you_on_the_page(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=cf7spam_thanks", key="pr_spam")
    assert _run(live, browser)["failed"] == 1
    m = _msg(live, fid)
    assert m["status"] == "failed" and m["sent_at"] is None and "spam filter" in m["blocked_reason"]
    assert m["proof_level"] == "failed"
    assert live.db.kv_get(f"form_retry:{fid}") == "1"                   # one more try another day, as before


@pytest.mark.parametrize("p,words", [("cf7mailfailed", "email is broken"), ("elementor_no", "submission failed"),
                                     ("broken", "HTTP 500")])
def test_the_site_saying_no_is_a_failure(live, site, browser, p, words):
    fid = add_firm(live, site, f"proof.html?p={p}", key=f"pr_{p}")
    assert _run(live, browser)["failed"] == 1
    assert words in _msg(live, fid)["blocked_reason"]


def test_elementor_yes_is_server_level(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=elementor_yes", key="pr_ely")
    assert _run(live, browser)["sent"] == 1
    assert _msg(live, fid)["proof_level"] == "server"


def test_server_took_it_but_said_nothing_is_unconfirmed(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=silent", key="pr_silent")
    c = _run(live, browser)
    assert c["sent_unconfirmed"] == 1, c
    m = _msg(live, fid)
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed: the site's server took it")
    assert m["proof_level"] == "unconfirmed"
    live.now = lambda: TUESDAY_10AM + timedelta(days=15)                               # rotates like a send
    assert fid in [r["id"] for r in S.rotation_due(live, 10)]


@pytest.mark.parametrize("p", ["cookie_thanks", "far_weak", "heartbeat_only"])
def test_cookie_banners_far_words_and_wordpress_noise_never_count(live, site, browser, p):
    fid = add_firm(live, site, f"proof.html?p={p}", key=f"pr_{p}")
    assert _run(live, browser)["failed"] == 1
    assert _msg(live, fid)["blocked_reason"].startswith("no confirmation and the form is unchanged")


def test_weak_word_next_to_the_form_counts(live, site, browser):
    fid = add_firm(live, site, "proof.html?p=near_weak", key="pr_near")
    assert _run(live, browser)["sent"] == 1
    m = _msg(live, fid)
    assert m["proof_level"] == "page" and m["proof_text"] == "Message received."


def test_proof_picture_is_a_phone_sized_crop_on_the_thank_you(live, site, browser):
    from PIL import Image
    fid = add_firm(live, site, "proof.html?p=cf7rest_msg", key="pr_pic")
    assert _run(live, browser)["sent"] == 1
    m = _msg(live, fid)
    assert m["proof_text"] == "Thank you for your message. It has been sent."
    assert m["proof_level"] == "server" and "mail_sent" in m["proof_net"]
    crop, full = Path(m["screenshot_path"]), Path(m["full_shot_path"])
    assert crop.suffix == ".jpg" and full.suffix == ".png" and crop != full and crop.exists() and full.exists()
    ci, fi = Image.open(crop).convert("RGB"), Image.open(full)
    assert ci.size == (1280, 900) and fi.size[1] > 2500                 # the close-up, and the whole page
    px = ci.load()
    red = sum(1 for x in range(0, 1280, 4) for y in range(0, 900, 4) if px[x, y][0] > 200 and px[x, y][1] < 60
              and px[x, y][2] < 60)
    assert red > 20                                                      # the thank-you is outlined in red
    assert px[640, 880] != (51, 51, 51) and px[20, 890] != (51, 51, 51)  # the fixed cookie bar is hidden
    filled = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent' AND firm_id=?",
                                    (fid,))["data"])["filled_shot"]
    assert filled.endswith("-filled-proof.jpg") and Image.open(filled).size == (1280, 900)


# ---------------------------------------------------------------- wrong form (Westbridge, 15 Dec)
def test_residents_version_of_the_contact_page_moves_to_the_general_form(live, site, browser):
    fid = add_firm(live, site, "westbridge.html?type=re", key="westbridge")
    assert _run(live, browser)["sent"] == 1
    post = dict(Handler.posts)["/submit"]
    assert post["who"] == "other" and not post.get("flat")                              # 'Something else', no flat no.
    f = live.db.one("SELECT form_url, form_notes FROM firms WHERE id=?", (fid,))
    assert f["form_url"].endswith("/westbridge.html")                                   # the general page from now on
    notes = json.loads(f["form_notes"])
    assert notes["toggle"] == "Something else" and not notes.get("wrong_form")


def test_i_am_buttons_pick_something_else_not_resident(live, site, browser):
    fid = add_firm(live, site, "westbridge.html?type=re&hero=plain", key="westbridge2")
    assert _run(live, browser)["sent"] == 1
    assert dict(Handler.posts)["/submit"]["who"] == "other"
    assert json.loads(live.db.scalar("SELECT form_notes FROM firms WHERE id=?", (fid,)))["toggle"] == "Something else"


def test_contact_links_put_residents_and_jobs_last():
    from leadbot.forms.inspect import _alternatives, _contact_links, wrong_form
    info = {"links": [["https://w.co.uk/contact?type=re", "Residents: report an issue"],
                      ["https://w.co.uk/careers/contact", "Contact our recruiters"],
                      ["https://w.co.uk/contact", "Contact"]]}
    assert _contact_links(info, "https://w.co.uk/")[0] == "https://w.co.uk/contact"
    assert _alternatives(info, "https://w.co.uk/contact?type=re") == ["https://w.co.uk/contact"]
    form = {"heading": "Get in touch", "text": "Name Email Message", "id": "", "cls": ""}
    assert wrong_form({"url": "https://w.co.uk/contact", "h1": "Report an issue with your building", "title": ""},
                      form, {}) == "residents' repair page"
    assert wrong_form({"url": "https://w.co.uk/valuation", "h1": "Book a valuation", "title": ""}, form, {}) == \
        "valuation / viewing / payment / newsletter form"
    assert wrong_form({"url": "https://w.co.uk/contact", "h1": "Contact us", "title": "Contact"}, form, {}) is None


def test_who_buttons_words():
    import re
    from leadbot.forms.browser import TOGGLE_BAD, TOGGLE_GOOD
    for t in ("A resident reporting an issue", "Looking for a managing agent", "Landlord", "I'm a tenant", "Buyer"):
        assert re.search(TOGGLE_BAD, t, re.I), t
    for t in ("Something else", "Other", "Supplier / contractor", "Business enquiry"):
        assert re.search(TOGGLE_GOOD, t, re.I) and not re.search(TOGGLE_BAD, t, re.I), t


# ---------------------------------------------------------------- auto-reply = proof by email
def test_auto_reply_from_the_firm_upgrades_the_form_to_email(ctx):
    from leadbot.outreach_mail.replies import confirm_form_by_email
    ctx.now = lambda: TUESDAY_10AM
    fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel) VALUES "
                        "('Acme Ltd','acme.co.uk','test','contacted','form')")
    mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, proof_level, proof_net) "
                        "VALUES (?,?,?,?,?,?,?,?)", (fid, "form", "first", "x", "sent", "2026-12-15 09:30:00",
                                                     "unconfirmed", "the page took the form (HTTP 200)"))
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert confirm_form_by_email(ctx, firm, None, "noreply@other.com", "Thanks", "autoack") is None   # not theirs
    assert confirm_form_by_email(ctx, firm, None, "info@acme.co.uk", "Automatic reply: Your enquiry", "autoack") == mid
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["proof_level"] == "email" and m["proof_net"].startswith("email: acme.co.uk 'Automatic reply: Your enquiry'")
    assert m["status"] == "sent"
    ev = json.loads(ctx.db.one("SELECT data FROM events WHERE type='form_confirmed_email'")["data"])
    assert ev == {"message_id": mid, "by": "autoack", "from_domain": "acme.co.uk"}
    assert confirm_form_by_email(ctx, firm, None, "info@acme.co.uk", "again", "ooo") is None        # once is enough
    ctx.now = lambda: TUESDAY_10AM + timedelta(days=4)                                              # too late
    ctx.db.execute("UPDATE messages SET proof_level='page' WHERE id=?", (mid,))
    assert confirm_form_by_email(ctx, firm, None, "info@acme.co.uk", "Re", "reply") is None


# ---------------------------------------------------------------- dashboard, Telegram, audit
def _seed_levels(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel) VALUES "
                        "('Acme Ltd','acme.co.uk','test','contacted','form')")
    rows = [("sent", None, "server", "Thank you for your message.", "Contact Form 7: mail_sent", "09:10"),
            ("sent", None, "email", None, "email: acme.co.uk 'Auto'; Elementor: success", "09:20"),
            ("sent", "sent_unconfirmed: form cleared, no confirmation and no error", "unconfirmed", None, "", "09:30"),
            ("failed", "the site's spam filter rejected it (Contact Form 7: spam)", "failed", None, "", "09:40"),
            ("sent", None, None, None, None, "09:50")]                                       # an older send
    for st, why, lv, txt, net, hm in rows:
        t = f"2026-12-15 {hm}:00"
        ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, blocked_reason, sent_at, created_at, "
                      "proof_level, proof_text, proof_net, mailbox, clicked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (fid, "form", "first", "x", st, why, t if st == "sent" else None, t, lv, txt, net,
                       "https://acme.co.uk/contact", t))      # LEAD3: every row here is a real Send click
    ctx.db.log_event("form_sent", fid, "forms", {"message_id": 5, "detail": "success message seen"})
    return fid


def test_dashboard_counts_and_captions(ctx):
    from leadbot.webapp import data, live
    from zoneinfo import ZoneInfo
    from datetime import datetime
    _seed_levels(ctx)
    now = datetime(2026, 12, 15, 10, 0, tzinfo=ZoneInfo("Europe/London"))
    conn = data.connect_ro(ctx.settings.db_path)
    lim = {"forms": {"start_per_day": 250}}
    F = data.forms_tab(conn, lim, now, False, ctx.settings.data_dir)
    assert (F["sent"], F["unconfirmed"], F["failed"], F["by_email"], F["done"]) == (3, 1, 1, 1, 3)   # Ray 02:41:
    assert F["counts"] == "accepted" and F["tried"] == 5      # done = accepted only; tried = every click
    caps = {r["level"]: (r["tone"], r["caption"]) for r in F["recent"]}
    assert caps["server"] == ("good", "Site confirmed: 'Thank you for your message.' · server accepted "
                                      "(Contact Form 7: mail_sent)")
    assert caps["email"][1].startswith("Confirmed by email from acme.co.uk")
    assert caps["unconfirmed"] == ("warn", "No thank-you shown – form cleared, may not have arrived")
    assert caps["failed"][0] == "bad" and "spam filter" in caps["failed"][1]
    c = live.counters(conn, lim, now, False)
    assert (c["forms"], c["forms_confirmed"], c["forms_unconfirmed"], c["forms_failed"]) == (4, 3, 1, 1)
    items = live.feed(conn, lim, now, False, ctx.settings.data_dir)
    forms = [i for i in items if i["kind"] in ("form", "form_failed")]
    assert [i["icon"] for i in forms] == ["📝", "❌", "🟡", "✉️", "✅"]
    assert "not confirmed by their site" in forms[2]["sub"] and forms[1]["text"] == "Form failed: Acme Ltd"


def test_pulse_and_live_show_confirmed_no_thanks_failed(ctx):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from leadbot.report import live_text, pulse_line
    ctx.settings.dry_run = False
    _seed_levels(ctx)
    uk = ZoneInfo("Europe/London")
    ctx.now = lambda: datetime(2026, 12, 15, 10, 0, tzinfo=uk)
    line = pulse_line(ctx, datetime(2026, 12, 15, 9, 0, tzinfo=uk), datetime(2026, 12, 15, 10, 0, tzinfo=uk))
    assert "4 forms sent (✅ 3 confirmed · 🟡 1 no thank-you · ❌ 1 failed)" in line, line
    t = live_text(ctx).splitlines()
    assert t[1].endswith("📝 form → Acme Ltd") and "🟡 form → Acme Ltd · no thank-you (probably sent)" in t[2]
    assert "✉️ form → Acme Ltd · confirmed by email" in t[3] and "✅ form → Acme Ltd · confirmed" in t[4]


def test_proof_audit_reads_new_and_old_rows(ctx, capsys):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from leadbot.forms.proof_audit import audit, main
    ctx.now = lambda: datetime(2026, 12, 15, 16, 0, tzinfo=ZoneInfo("Europe/London"))
    fid = _seed_levels(ctx)
    ctx.db.execute("UPDATE firms SET form_notes=? WHERE id=?", (json.dumps({"wrong_form": "residents' repair page"}), fid))
    res = audit(ctx, 1)
    assert [r["level"] for r in res["rows"]] == ["server", "email", "unconfirmed", "failed", "page"]
    old = res["rows"][-1]
    assert old["old"] and "not recorded" in old["net"]
    assert res["totals"]["wrong_form"] == 5 and res["totals"]["old"] == 1
    assert main(["--days", "1"], ctx=ctx) == 0
    out = capsys.readouterr().out
    assert "SERVER ✅" in out and "NO-THANKS 🟡" in out and "wrong form? residents' repair page" in out
    assert "Totals: EMAIL ✉️ 1 · SERVER ✅ 1 · PAGE ✅ 1 · NO-THANKS 🟡 1 · FAILED ❌ 1" in out
