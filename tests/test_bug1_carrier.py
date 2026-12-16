"""BUG1 (16 Dec, own backlog: 13 of 45 'thank-you on the page' proofs didn't say WHAT took the message): a thank-you
proof names the request that carried our message and who answered it - their own site or a form service - with its
status (proof_net 'carrier: ...', never a request body); the proof line shows it. A thank-you with no request carrying
our details is 'not sure' (sent_unconfirmed), never accepted."""
import pytest

import leadbot.forms.submit as S
from leadbot.forms import proof as P
from leadbot.forms import submit_due_forms
from leadbot.forms.tracking import provider_of
from leadbot.proof_words import caption, carrier_words
from tests.test_forms import Handler, add_firm, browser, fctx, site  # noqa: F401  fixtures

H = "www.acme.co.uk"


@pytest.fixture
def live(fctx, monkeypatch):
    fctx.settings.dry_run = False
    monkeypatch.setattr(S, "SUBMIT_BUDGET_S", 18)
    monkeypatch.setattr(S, "PENDING_WAIT_S", 4, raising=False)
    return fctx


def _msg(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE firm_id=? ORDER BY id DESC", (fid,))


# ---------------------------------------------------------------- in the browser
def test_a_thank_you_after_our_message_went_to_their_site_names_it(live, site, browser):
    fid = add_firm(live, site, "bug1_refused.html?st=200&v=panel", key="carried")
    c = submit_due_forms(live, 5, browser=browser, sleep=lambda s: None)
    m = _msg(live, fid)
    assert c["sent"] == 1 and m["proof_level"] == "page", (c, m["blocked_reason"])
    assert m["proof_net"].startswith("carrier: their site (HTTP 200)"), m["proof_net"]
    assert "constfix" not in m["proof_net"].lower()                    # never the request body
    assert caption(m["proof_level"], m["proof_text"], m["proof_net"])[1].endswith("· sent to their site (HTTP 200)")


def test_a_thank_you_with_no_request_carrying_our_message_is_not_sure(live, site, browser):
    fid = add_firm(live, site, "bug1_noours.html", key="noours")
    c = submit_due_forms(live, 5, browser=browser, sleep=lambda s: None)
    m = _msg(live, fid)
    assert c["sent"] == 0 and c["sent_unconfirmed"] == 1, (c, m["blocked_reason"])
    assert m["status"] == "sent" and m["proof_level"] == "unconfirmed"
    assert m["proof_net"].startswith("carrier: none"), m["proof_net"]
    assert "no request carried our message" in m["blocked_reason"]
    tone, line = caption(m["proof_level"], m["proof_text"], m["proof_net"], m["blocked_reason"])
    assert tone == "warn" and "no request carried our message" in line and "not sure" in line


# ---------------------------------------------------------------- who answered (no browser)
class _Req:
    def __init__(self, url, body, rtype="fetch"):
        self.url, self.method, self.resource_type, self.post_data, self.failure = url, "POST", rtype, body, "x"


class _Resp:
    def __init__(self, req, status, server=""):
        self.request, self.status, self.headers = req, status, {"content-type": "text/html", "server": server}

    def text(self):
        return ""


class _Page:
    url = f"https://{H}/contact"

    def __init__(self):
        self.h = {}

    def on(self, ev, fn):
        self.h[ev] = fn

    def remove_listener(self, ev, fn):
        pass


def _net(*sends, email="sales@constfix.co.uk"):
    pg = _Page()
    nl = P.NetLog(pg)
    nl.email = email
    nl.arm()
    for url, body, status, server in sends:
        rq = _Req(url, body)
        pg.h["request"](rq)
        if status is not None:
            pg.h["response"](_Resp(rq, status, server))
    return nl


OURS = "name=Ray&email=sales%40constfix.co.uk&message=Hello"


@pytest.mark.parametrize("url,server,who", [
    ("https://formspree.io/f/xyz", "", "Formspree"), ("https://getform.io/f/abc", "", "Getform"),
    ("https://forms.hsforms.com/submissions/v3/integration/submit/1/2", "", "HubSpot"),
    ("https://submit.jotform.com/submit/123", "", "Jotform"), ("https://usebasin.com/f/abc", "", "Basin"),
    ("https://formsubmit.co/ajax/info@acme.co.uk", "", "FormSubmit"),
    ("https://docs.google.com/forms/d/e/1/formResponse", "", "Google Forms"),
    ("https://api.web3forms.com/submit", "", "Web3Forms"), ("https://api.emailjs.com/api/v1.0/email/send", "", "EmailJS"),
    (f"https://{H}/_api/form-submission-service/v4/submissions", "", "Wix forms"),
    (f"https://{H}/contact", "Netlify", "Netlify Forms"), (f"https://{H}/wp-json/x", "nginx", "their site"),
    ("https://hooks.zapier.com/hooks/catch/1/2", "", "Zapier"), ("https://crm.example.net/lead", "", "crm.example.net")])
def test_who_took_our_message(url, server, who):
    nl = _net((url, OURS, 200, server))
    assert nl.carried() is True and nl.carrier() == {"who": who, "status": 200}
    level, net = P.with_carrier("page", "x", nl)
    assert level == "page" and net.startswith(f"carrier: {who} (HTTP 200)")


def test_the_request_that_carried_our_message_is_the_one_named():
    nl = _net((f"https://{H}/api/event", '{"event":"click"}', 200, ""),           # their tracker: not ours
              ("https://formspree.io/f/xyz", '{"email":"sales@constfix.co.uk"}', 200, ""))
    assert nl.carrier()["who"] == "Formspree"
    nl = _net((f"https://{H}/a", OURS, 500, ""), ("https://formspree.io/f/xyz", OURS, 200, ""))
    assert nl.carrier() == {"who": "Formspree", "status": 200}               # an answered one first
    nl = _net(("https://formspree.io/f/xyz", OURS, None, ""))
    assert P.carrier_note(nl.carrier()) == "carrier: Formspree (no answer yet)"


def test_no_request_with_our_details_and_unreadable_requests():
    nl = _net((f"https://{H}/api/submit", '{"event":"form_submit"}', 200, ""))
    assert nl.carried() is False and nl.carrier() is None
    assert P.with_carrier("page", "the site took the form (HTTP 200)", nl) == \
        ("unconfirmed", "carrier: none (no request carried our message); the site took the form (HTTP 200)")
    assert P.with_carrier("server", "Elementor: success", nl)[0] == "server"   # a server's own yes stands
    nl = _net((f"https://{H}/api/x", None, 200, ""))                          # no body we could read
    assert nl.carried() is None and P.with_carrier("page", "", nl) == \
        ("page", "carrier: unknown (the requests' contents couldn't be read)")
    assert P.with_carrier("page", "s", None) == ("page", "s")                 # older callers: unchanged


def test_proof_lines_and_providers():
    assert carrier_words("carrier: their site (HTTP 200); x") == "sent to their site (HTTP 200)"
    assert carrier_words("carrier: Formspree (HTTP 200)") == "via Formspree (HTTP 200)"
    assert carrier_words("carrier: none (no request carried our message)") == ""
    assert caption("page", None, "carrier: Formspree (HTTP 200)")[1] == "Thank-you page · via Formspree (HTTP 200)"
    assert caption("page", "Thanks", "carrier: their site (HTTP 302)")[1] == \
        "Site confirmed: 'Thanks' · sent to their site (HTTP 302)"
    assert caption("page", None, "the site took the form (HTTP 200)")[1] == "Site showed a thank-you"   # older rows
    assert provider_of("carrier: Netlify Forms (HTTP 200)") == "Netlify Forms"
    assert provider_of("carrier: Getform (HTTP 200)") == "Getform"
