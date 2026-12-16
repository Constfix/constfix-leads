"""BUG1 (Ray 16 Dec 04:26: "the proof 80% correct but like 20% has issues"). Live sample of the last 169 form sends
(messages #358-#534, diag 20261216-bug1-a + 98 proof pictures): one test group per kind of wrong proof found.

- false accepted: #432 ecolionhousing 'Success!' (the Send link's own label) while their server answered HTTP 405;
  #403 leawayservices FormSubmit 'This form needs Activation' counted as server-accepted
- no evidence: a form builder's success box / a tracker's sendBeacon ping counted as 'something was sent'
- wrong side: #444 'Internal Server Error', #472 PHP mail() error, #440 'error sending your message', #429 HTTP 410
  counted as the bot's fault; mail-app forms (#502 #451 #394 #368 #367) counted as our 'Send did nothing'
- pictures: #441 / #445 pure white, #463 / #410 caught mid fade-in, failed sends whose picture missed the site's error
- Ray's own sends (12 'sent by hand by Ray' rows, 00:03-00:06 UTC) shown as 'Site showed a thank-you' until backfilled
Never anything that gets past a site's checks: only how their own answer is read."""
import json
import time
from pathlib import Path

import pytest

import leadbot.forms.submit as S
from leadbot.forms import proof as P
from leadbot.forms import submit_due_forms
from leadbot.proof_words import caption, level_of, side
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures

H = "www.acme.co.uk"


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)     # APP1 suite speed: local fixture sites answer within 1 s
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)     # (live: 8 s each)
    monkeypatch.setattr(S, "PENDING_WAIT_S", 4, raising=False)
    return fctx


def _run(ctx, browser, n=5):
    return submit_due_forms(ctx, n, browser=browser, sleep=lambda s: None)


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


# ---------------------------------------------------------------- false accepted: their server refused it
@pytest.mark.parametrize("v", ["panel", "link"])
def test_a_thank_you_while_their_server_refused_the_message_is_a_failure(live, site, browser, v):
    fid = add_firm(live, site, f"bug1_refused.html?st=405&v={v}", key=f"refused_{v}")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 0, (c, m["blocked_reason"])
    assert m["status"] == "failed" and m["proof_level"] == "failed"
    assert "HTTP 405" in m["blocked_reason"], m["blocked_reason"]
    assert side(m["blocked_reason"]) == "theirs"
    if v == "panel":
        assert "refused the message" in m["blocked_reason"] and "never reached them" in m["blocked_reason"]


def test_a_thank_you_while_their_server_crashed_is_not_sure(live, site, browser):
    fid = add_firm(live, site, "bug1_refused.html?st=500&v=panel", key="crashed")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 1, (c, m["blocked_reason"])
    assert m["proof_level"] == "unconfirmed" and "HTTP 500" in m["blocked_reason"], m["blocked_reason"]


def test_the_send_links_own_new_label_is_never_their_thank_you(live, site, browser):
    """#432's other half: their server took it (200) but the only 'Success!' was the Send link's own label."""
    fid = add_firm(live, site, "bug1_refused.html?st=200&v=link", key="label200")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 1, (c, m["blocked_reason"])
    assert m["proof_level"] == "unconfirmed" and "Success" not in (m["proof_text"] or "")


def test_a_thank_you_after_their_server_took_it_still_counts(live, site, browser):
    fid = add_firm(live, site, "bug1_refused.html?st=200&v=panel", key="took200")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 1, (c, m["blocked_reason"])
    assert m["proof_level"] == "page" and "Thank you" in (m["proof_text"] or "")


# ---------------------------------------------------------------- no evidence: nothing left the browser
@pytest.mark.parametrize("v", ["builder", "beacon"])
def test_a_success_box_with_nothing_sent_is_not_a_send(live, site, browser, v):
    fid = add_firm(live, site, f"bug1_nothing_sent.html?v={v}", key=f"nothing_{v}")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 0, (c, m["blocked_reason"])
    assert m["status"] == "failed" and m["proof_level"] == "failed"
    assert "nothing was sent" in m["blocked_reason"] and "no request left the browser" in m["blocked_reason"]


class _Req:
    def __init__(self, url, method="POST", rtype="fetch", post=""):
        self.url, self.method, self.resource_type, self.post_data, self.failure = url, method, rtype, post, "x"


class _Resp:
    def __init__(self, req, status, body="", ctype="text/html"):
        self.request, self.status, self._body = req, status, body
        self.headers = {"content-type": ctype}

    def text(self):
        return self._body


class _Page:
    url = f"https://{H}/contact"

    def __init__(self):
        self.h = {}

    def on(self, ev, fn):
        self.h[ev] = fn

    def remove_listener(self, ev, fn):
        pass


def _netlog(*exchanges):
    """A NetLog fed with (url, rtype, status | None) exchanges, no browser."""
    pg = _Page()
    nl = P.NetLog(pg).arm()
    for url, rtype, status in exchanges:
        rq = _Req(url, rtype=rtype)
        pg.h["request"](rq)
        if status is None:
            continue
        if status == 0:
            pg.h["requestfailed"](rq)
        else:
            pg.h["response"](_Resp(rq, status))
            pg.h["requestfinished"](rq)
    return nl


def test_tracker_pings_and_click_trackers_are_never_our_message():
    nl = _netlog((f"https://{H}/api/ev", "ping", 200), ("https://us.i.posthog.com/e/?ip=1", "fetch", 200),
                 ("https://api2.amplitude.com/2/httpapi", "xhr", 200), (f"https://{H}/_vercel/speed-insights/vitals", "fetch", 200))
    assert nl.any_posts() == 0 and nl.posts() == 0 and nl.refusal() is None
    nl = _netlog((f"https://{H}/api/ev", "ping", 200), ("https://api.emailjs.com/api/v1.0/email/send-form", "xhr", 200))
    assert nl.any_posts() == 1 and nl.answers()["ok"] == 1 and nl.refusal() is None


def test_refusal_reads_every_answer():
    assert _netlog((f"https://{H}/send", "fetch", 405)).refusal() == ("refused", 405)
    assert _netlog((f"https://{H}/send", "fetch", 502)).refusal() == ("error", 502)
    assert _netlog(("https://hooks.example.net/x", "fetch", 0)).refusal() == ("failed", 0)
    assert _netlog((f"https://{H}/send", "fetch", 405), ("https://api.emailjs.com/send", "xhr", 200)).refusal() is None
    assert _netlog((f"https://{H}/send", "fetch", None)).refusal() is None          # still on its way: wait
    assert _netlog((f"https://{H}/thanks.html", "document", 200)).refusal() is None   # a plain page: decided elsewhere


# ---------------------------------------------------------------- false accepted: a form service holding the message
FS = "https://formsubmit.co/info@leaway.test"
ACTIVATE = ("<html><head><style>h1{x:y}</style></head><body><h1>Check Your Email</h1><p>This form needs Activation. "
            "We've sent you an email containing an 'Activate Form' link. Just click it and your form will be activated!"
            "</p><p>You are using FormSubmit</p></body></html>")


def test_formsubmit_activation_page_is_not_accepted():
    r = P.classify_response(FS, "POST", 200, "text/html; charset=UTF-8", ACTIVATE, page_host=H, rtype="document")
    assert r["verdict"] == "reject" and r["strong"], r
    assert "isn't switched on" in r["note"] and "FormSubmit" in r["note"]
    assert side(r["note"]) == "theirs"
    j = json.dumps({"success": "false", "message": "This form needs Activation. We've sent you an email containing "
                                                  "an 'Activate Form' link."})
    r = P.classify_response("https://formsubmit.co/ajax/info@leaway.test", "POST", 200, "application/json", j, page_host=H)
    assert r["verdict"] == "reject" and r["strong"]


def test_formsubmit_captcha_page_and_real_thanks():
    cap = "<html><body><h2>Please verify you are human</h2><div class='g-recaptcha'></div>captcha</body></html>"
    r = P.classify_response(FS, "POST", 200, "text/html", cap, page_host=H, rtype="document")
    assert r["verdict"] == "reject" and r["note"].startswith("CAPTCHA refused")
    ok = "<html><body><h1>Thanks!</h1><p>The form was submitted successfully.</p></body></html>"
    assert P.classify_response(FS, "POST", 200, "text/html", ok, page_host=H, rtype="document")["verdict"] == "accept"
    assert P.classify_response("https://api.web3forms.com/submit", "POST", 200, "application/json",
                               '{"success": true, "message": "Email sent successfully!"}', page_host=H)["verdict"] == "accept"


def test_string_booleans_and_webflow():
    url = f"https://{H}/api/contact"
    assert P.classify_response(url, "POST", 200, "application/json", '{"success": "true"}', page_host=H)["verdict"] == "accept"
    r = P.classify_response(url, "POST", 200, "application/json", '{"success": "false", "message": "Mail failed"}',
                            page_host=H)
    assert r["verdict"] == "reject"
    wf = "https://webflow.com/api/v1/form/5f1234"
    assert P.classify_response(wf, "POST", 200, "application/json", '{"msg":"ok","code":200}', page_host=H)["verdict"] == "accept"
    assert P.classify_response(wf, "POST", 200, "application/json", '{"msg":"bad","code":400}', page_host=H)["verdict"] == "reject"


def test_a_form_service_page_is_read_before_it_is_judged():
    pg = _Page()
    nl = P.NetLog(pg).arm()
    rq = _Req(FS, rtype="document")
    pg.h["request"](rq)
    pg.h["response"](_Resp(rq, 200, ACTIVATE, "text/html; charset=UTF-8"))
    pg.h["requestfinished"](rq)
    ev = nl.evaluate()
    assert not ev["accepted"] and ev["rejected"] and "isn't switched on" in ev["summary"], ev


# ---------------------------------------------------------------- wrong side: their site's own breakage
@pytest.mark.parametrize("reason", [
    "error or validation message: 'Internal Server Error The server encountered an internal error or misco'",   # 444
    "error or validation message: 'A PHP Error was encountered Severity: Warning Message: mail()'",              # 472
    "the site said no: 'There was an error sending your message. Please try again or'",                          # 440
    "the site's server refused it (HTTP 410)",                                                                    # 429
    "error shown: generic:Email configuration is incomplete. Please contact the site administrator.",             # 356
    "error shown: generic:Error! There was an error sending your message. Server Error 403 Forbidden You d",      # 348
    "error or validation message: 'Server Error 404 Page Not Found This page either doesn't exist'",              # 346
    "their form only opens an email program with a draft (their words: 'Your email app should open') - nothing "
    "goes to their website",
    "their page showed a thank-you ('Success!') but their server refused the message (HTTP 405) - it never reached them",
    "their form service (FormSubmit) isn't switched on yet: it holds messages until the site owner activates it"])
def test_their_breakage_is_their_side(reason):
    assert side(reason) == "theirs", reason


@pytest.mark.parametrize("reason", [
    "error or validation message: 'Please select an interest'", "no confirmation and the form is unchanged",
    "browser validation stopped the form: Survey Type: ('Please select an item in the list.')",
    "the site said a field was wrong (Contact Form 7: validation_failed)",
    "error or validation message: 'be submitted due to the problems detailed below. Please correct these problems'",
    "error or validation message: 'This field is required.'", None])
def test_our_mistakes_stay_ours(reason):
    assert side(reason) == "ours", reason


@pytest.mark.parametrize("v", ["text", "button"])
def test_a_form_that_only_opens_a_mail_app_says_so(live, site, browser, v):
    fid = add_firm(live, site, f"bug1_mailapp.html?v={v}", key=f"mailapp_{v}")
    c = _run(live, browser)
    m = _msg(live, fid)
    assert c["sent"] == 0 and m["status"] == "failed", (c, m["blocked_reason"])
    assert "only opens an email program" in m["blocked_reason"], m["blocked_reason"]
    assert ("email app should open" if v == "text" else "Prepare email enquiry") in m["blocked_reason"]
    assert side(m["blocked_reason"]) == "theirs"
    from leadbot.tools.failure_report import classify
    assert classify(m["blocked_reason"])[0] == "mailto"


def test_mail_app_words():
    t = {"near": "Message | Your email app should open with the enquiry ready to send. | Privacy", "added": "", "all": ""}
    assert P.mail_app_words(t) == "their words: 'Your email app should open with the enquiry ready to send'"
    t = {"near": "This opens a draft in your email app. You review and send it there.", "added": "", "all": ""}
    assert "opens a draft in your email app" in P.mail_app_words(t)
    assert P.mail_app_words({"near": "", "added": ""}, "Prepare enquiry email") == "its button says 'Prepare enquiry email'"
    assert P.mail_app_words({"near": "Thanks, we will reply by email", "added": "", "all": "Email us at info@x"}, "Send") == ""


# ---------------------------------------------------------------- Ray's own sends
def test_rays_own_sends_are_never_shown_as_confirmed():
    assert level_of("sent", "sent by hand by Ray") == "unconfirmed"
    assert level_of("sent", "submitted by Ray") == "unconfirmed"
    assert level_of("sent", None) == "page"                                  # older bot rows unchanged
    tone, cap = caption("unconfirmed", None, None, "sent by hand by Ray")
    assert tone == "none" and cap.startswith("Sent by hand by Ray")


def test_by_hand_send_is_stored_with_its_level(fctx):
    from leadbot.forms import by_hand
    fid = add_firm(fctx, "http://x.test", "contact.html", key="byhand")
    qid = fctx.db.insert("INSERT INTO ray_queue(kind, firm_id, title, status, detail, url) VALUES (?,?,?,?,?,?)",
                         (by_hand.KIND, fid, "Byhand Ltd", "open", "{}", "http://x.test/contact.html"))
    assert by_hand.mark(fctx, qid, True)["ok"]
    m = _msg(fctx, fid)
    assert (m["status"], m["proof_level"], m["blocked_reason"]) == ("sent", "unconfirmed", "sent by hand by Ray")


# ---------------------------------------------------------------- the proof pictures
def test_the_picture_waits_for_a_fading_thank_you(browser):
    pg = browser.new_page()
    try:
        pg.set_content("<div id='w' style='opacity:0;transition:opacity 1.2s linear'><h2 data-lbconfirm='1'>Thank you"
                       "</h2></div>")
        pg.evaluate("() => setTimeout(() => { document.getElementById('w').style.opacity = '1'; }, 30)")
        pg.wait_for_timeout(250)
        t0 = time.monotonic()
        r = P.settle_view(pg, 0)
        assert r["opacity"] >= 0.95 and time.monotonic() - t0 > 0.5, r
    finally:
        pg.close()


def test_a_page_held_in_a_fixed_layer_never_gives_a_white_picture(browser, tmp_path):
    pg = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        pg.set_content("<body style='margin:0;background:#fff'><div id='app' style='position:fixed;inset:0;overflow:auto;"
                       "background:#fff'><h1 style='font-size:72px;margin:200px 100px'>Thank you</h1>"
                       "<p style='font-size:30px;margin:0 100px'>We will be in touch.</p></div></body>")
        crop, full = P.proof_shots(pg, tmp_path, {"id": 1, "domain": "fixed.test"}, "after")
        assert crop and Path(crop).exists()
        assert pg.evaluate("() => !document.getElementById('app').hasAttribute('data-lbhide')")
        Image = pytest.importorskip("PIL.Image")
        lo, hi = Image.open(crop).convert("L").getextrema()
        assert lo < 100 and hi > 200, (lo, hi)                       # dark text on white, not one flat colour
    finally:
        pg.close()


def test_a_failed_send_picture_outlines_the_sites_own_error(browser):
    pg = browser.new_page()
    try:
        pg.set_content("<form><input name=a><textarea></textarea><button>Send</button></form>"
                       "<div style='height:1800px'></div><div class='box'><p class='err'>Sorry, that did not send. "
                       "Please try again or email us.</p></div>")
        fi, words = P.mark_words(pg, "Sorry, that did not send. Please try again or email us.")
        assert fi == 0 and words.startswith("Sorry, that did not send")
        assert pg.evaluate("() => document.querySelector('[data-lbconfirm]').className") == "err"
        assert P.mark_words(pg, "generic:Sorry, that did not send.")[1].startswith("Sorry")
        assert P.mark_words(pg, "not on this page at all") is None
    finally:
        pg.close()


def test_thanks_words_picks_the_new_sentence():
    b = {"near": "Send us a message | Name Email", "all": "Home | About | Send us a message"}
    a = {"near": "Send us a message | Thank you! We will be in touch shortly.", "added": "Thank you!",
         "all": "Home | About | Send us a message | Thank you! We will be in touch shortly."}
    assert P.thanks_words(b, a) == "Thank you"


def test_the_proof_level_is_stored_before_the_pictures_are_taken(live, site, browser, monkeypatch):
    """A browser killed by the time limit while taking the pictures must not leave a 'sent' row with no level."""
    seen = []
    real = S._shot

    def shot(ctx, page, firm, stage, **kw):
        if stage == "after":
            seen.append(ctx.db.one("SELECT status, proof_level FROM messages WHERE firm_id=? ORDER BY id DESC",
                                   (firm["id"],)))
        return real(ctx, page, firm, stage, **kw)
    monkeypatch.setattr(S, "_shot", shot)
    fid = add_firm(live, site, "bug1_refused.html?st=200&v=panel", key="early")
    _run(live, browser)
    assert seen and tuple(seen[0]) == ("sent", "page"), [tuple(r) for r in seen]
    assert _msg(live, fid)["proof_level"] == "page"
