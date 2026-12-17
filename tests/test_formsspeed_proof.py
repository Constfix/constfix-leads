"""FORMS-SPEED (17 Dec): forms the site really accepted were logged as failed or 'not sure', and forms it did NOT take
were logged 'not sure' - each case from a live proof picture (diag fspd-r3):
  #985 / #1031 hatterspropertyservices: 'Your enquiry has been sent successfully' read as FAILED because a Google map
       on their answer page says 'Report a map error' - and the enquiry was sent a second time the next day;
  #1097 divinewillestates (Netlify): their answer page 'Thank you! Your form submission has been received.' was 'not
       sure' (their contact page already says 'thank you' / 'get back to you', so counting words saw nothing new);
  #914 lion-insurance: their page came back with 'Please indicate the type of cover...' - not sent, was 'not sure';
  #824 fspm: an image CAPTCHA after Send ('please enter the above text') - not sent, was 'not sure';
  #1093 askestates: their PHP program shown as text instead of running - not sent, was 'not sure'.
Local test server only; nothing outside 127.0.0.1."""
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

import leadbot.forms.submit as S
from leadbot.forms import proof as P
from leadbot.forms import submit_due_forms
from leadbot.forms import unblock as U
from tests.test_forms import FIX, Handler, add_firm, browser, fctx  # noqa: F401  fixtures

FORM_PAGE = ("<h1>Contact us</h1><form method='post'><p><label for='n'>Your name *</label><input id='n' "
             "name='your-name' required></p><p><label for='e'>Email *</label><input id='e' type='email' "
             "name='your-email' required></p><p><label for='m'>Message *</label><textarea id='m' name='message' "
             "required></textarea></p><button type='submit'>Send</button></form>")
LONG_HOME = ("<h1>Acme Lettings</h1><h2>Property management, handled with precision</h2>"
             + "<p>" + "We look after homes across north London for landlords who want a quiet life. " * 25 + "</p>"
             + "<p>We'll get back to you about any property question.</p>")

ANSWERS = {
    # Netlify's own success page, served at the same address
    "netlify": "<html><body><div class='card'><h1>Thank you!</h1><p>Your form submission has been received.</p>"
               "<a href='/'>Back to our site</a></div></body></html>",
    # their page again: the thank-you, and a Google map (its own 'Report a map error' link)
    "map": "<html><body><h2>Get in touch</h2><div class='notice-box'>Your enquiry has been sent successfully. We'll get "
           "back to you as soon as possible.</div><div id='map'>Map data &copy;2026 Google Terms Report a map error"
           "</div>" + FORM_PAGE + "</body></html>",
    # the form sent back with their complaint
    "indicate": "<html><body><div class='notice'><ul><li>Please indicate the type of cover you are looking for.</li>"
                "</ul></div>" + FORM_PAGE + "</body></html>",
    # an image CAPTCHA after Send
    "imgcaptcha": "<html><body><h1>Contact Us</h1><img alt='' width='200' height='80'><p>To identify this submission as "
                  "a genuine enquiry, please enter the above text and click proceed:</p><form method='post'>"
                  "<input name='code'><button>PROCEED</button></form></body></html>",
    # their server shows the form's program instead of running it
    "php": "<html><body><p>&lt;?php require __DIR__ . '/smtp_helper.php'; $ok = smtp_send($config, $subject, $body); "
           "if($ok){ header('Location: thank-you.html'); } exit;</p><p>&copy; 2025 Acme Lettings Limited. "
           "<a href='/terms'>Terms</a></p></body></html>",
    # not a confirmation: a pleasantry heading, and a long page with 'get back to you' in its body text
    "pleasantry": "<html><body><h1>Thanks for visiting Acme Lettings</h1><p>Browse our homes to let.</p></body></html>",
    "longhome": "<html><body>" + LONG_HOME + "</body></html>",
}


class FspdHandler(Handler):
    """The contact page lives at /fspd/contact (an address that can take a post, like the live sites' /contact)."""
    def do_GET(self):
        if urlparse(self.path).path == "/fspd/contact":
            return self._send(200, (FIX / "fspd.html").read_text())
        return super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/fspd/contact":
            return super().do_POST()
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        Handler.posts.append((self.path, {k: v[0] for k, v in parse_qs(raw).items()}))
        p = parse_qs(u.query).get("p", [""])[0]
        return self._send(200, ANSWERS[p])


@pytest.fixture(scope="module")
def site():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FspdHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "QUIET_GIVE_UP_S", 3.0)
    monkeypatch.setattr(S, "RESUBMIT_WAIT_S", 3.0)
    return fctx


def _go(ctx, site, browser, p, busy=True):
    fid = add_firm(ctx, site, f"fspd/contact?p={p}" + ("&busy=1" if busy else ""), key=f"fspd_{p}")
    counts = submit_due_forms(ctx, 5, browser=browser, sleep=lambda s: None)
    m = ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    return fid, counts, m


# ---------------------------------------------------------------- no browser
def test_a_maps_report_link_is_no_error_words():
    t = P._quiet("Kent TN1 2HN Office Location: Map data ©2026 Google Terms Report a map error Contact form")
    assert not P.ERROR.search(t)
    assert P.ERROR.search(P._quiet("There was an error sending your message"))      # their own errors still count


def test_please_indicate_is_their_complaint():
    assert P.new_error({"all": "Type of cover"}, {"all": "Please indicate the type of cover you are looking for."})


@pytest.mark.parametrize("words", [
    "To identify this submission as a genuine enquiry, please enter the above text and click proceed:",
    "Please type the characters shown in the image",
    "Enter the code above to continue"])
def test_an_image_captcha_after_send_is_a_captcha(words):
    assert U.new_captcha_refusal({"all": "Contact us"}, {"all": words, "near": "", "added": words})


def test_pleasantries_are_no_confirmation():
    for s in ("Thanks for visiting Acme Lettings", "Thank you for your patience", "Thank you for choosing Acme"):
        assert P.PLEASANTRY.search(s)
    assert not P.PLEASANTRY.search("Thank you for your enquiry")
    assert not P.PLEASANTRY.search("Thank you for contacting us")


# ---------------------------------------------------------------- in the browser
def test_a_new_thank_you_page_counts_even_when_the_contact_page_said_thanks(live, site, browser):
    fid, c, m = _go(live, site, browser, "netlify")
    assert c["sent"] == 1, (c, m["blocked_reason"])
    assert m["status"] == "sent" and m["proof_level"] == "page"
    assert "has been received" in (m["proof_text"] or "") or "Thank you" in (m["proof_text"] or "")


def test_a_map_on_their_answer_page_is_not_their_error(live, site, browser):
    fid, c, m = _go(live, site, browser, "map", busy=False)
    assert c["sent"] == 1, (c, m["blocked_reason"])
    assert m["status"] == "sent" and m["proof_level"] == "page"
    assert live.db.kv_get(f"form_retry:{fid}") != "1"                     # never queued to be sent again


def test_their_complaint_on_a_reloaded_page_is_a_failure_not_not_sure(live, site, browser):
    fid, c, m = _go(live, site, browser, "indicate", busy=False)      # live: their contact page had no such words
    assert c["failed"] == 1, (c, m["blocked_reason"])
    assert m["status"] == "failed" and "Please indicate the type of cover" in m["blocked_reason"]


def test_an_image_captcha_after_send_is_never_counted_or_typed(live, site, browser):
    fid, c, m = _go(live, site, browser, "imgcaptcha")
    assert m["status"] == "failed", (c, m["blocked_reason"])
    assert m["blocked_reason"].startswith("CAPTCHA refused"), m["blocked_reason"]
    assert m["proof_level"] == "failed"


def test_their_program_shown_as_text_is_broken_and_never_retried(live, site, browser):
    fid, c, m = _go(live, site, browser, "php")
    assert m["status"] == "failed", (c, m["blocked_reason"])
    assert m["blocked_reason"].startswith(S.SOURCE_SHOWN_PREFIX), m["blocked_reason"]
    assert "not tried again" in m["blocked_reason"]
    assert live.db.kv_get(f"form_retry:{fid}") == "0"
    assert live.db.one("SELECT channel FROM firms WHERE id=?", (fid,))["channel"] == "none"


@pytest.mark.parametrize("p", ["pleasantry", "longhome"])
def test_a_new_page_without_a_confirmation_stays_not_sure(live, site, browser, p):
    fid, c, m = _go(live, site, browser, p)
    assert c["sent_unconfirmed"] == 1, (c, m["blocked_reason"])
    assert m["proof_level"] == "unconfirmed"


# ---------------------------------------------------------------- a page that hangs after Send
# our message leaves for their server (which takes it, HTTP 200, and says nothing), then the attempt dies before a
# verdict - live: 'time limit hit (site hung)' x14 and 'Locator.dispatch_event: Timeout 15000ms' after Send, every
# one stored as 'result unknown' with no proof at all
HANG_PAGE = ("<html><body>" + FORM_PAGE + "<script>document.querySelector('form').addEventListener('submit', e => {"
             " e.preventDefault(); fetch('/api/silent', {method: 'POST', body: new URLSearchParams(new FormData(e.target))});"
             " });</script></body></html>")


class HangHandler(FspdHandler):
    def do_GET(self):
        if urlparse(self.path).path == "/fspd/hang":
            return self._send(200, HANG_PAGE)
        return super().do_GET()


@pytest.fixture(scope="module")
def hang_site():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), HangHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_a_hang_after_send_keeps_what_their_server_had_answered(live, hang_site, browser, monkeypatch):
    import json

    def hung(page, before):
        raise TimeoutError("Locator.dispatch_event: Timeout 15000ms exceeded.")     # their page locked up
    monkeypatch.setattr(S, "_grey_zone", hung)
    fid = add_firm(live, hang_site, "fspd/hang", key="fspd_hang")
    c = submit_due_forms(live, 5, browser=browser, sleep=lambda s: None)
    assert c["sent_unconfirmed"] == 1, c
    m = live.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC LIMIT 1", (fid,))
    assert m["status"] == "sent" and m["blocked_reason"].startswith("sent_unconfirmed: result unknown"), \
        m["blocked_reason"]                                                        # the outcome is unchanged
    assert m["proof_level"] == "unconfirmed"
    assert (m["proof_net"] or "").startswith("carrier: their site (HTTP 200)"), m["proof_net"]     # was empty
    ev = json.loads(live.db.one("SELECT data FROM events WHERE type='form_error' AND firm_id=?", (fid,))["data"])
    assert ev["after_click"] and ev["phase"] == "other" and ev["secs"] > 0
    assert "127.0.0.1: " in ev["net_after_send"] and "POST" in ev["net_after_send"]
    ev2 = json.loads(live.db.one("SELECT data FROM events WHERE type='form_sent_unconfirmed' AND firm_id=?", (fid,))["data"])
    assert ev2["net"].startswith("carrier: their site (HTTP 200)")
