"""ENH-B3 (17 Dec, live resadore.com: a Framer form answered HTTP 201 to the request that carried our message, the bot
read nothing on the page -> 'no confirmation and the form is unchanged' -> the form was sent AGAIN the next day):
  - Framer's form endpoint (api.framer.com), EmailJS and Formspark are read as form services: their yes is 'sent',
    their no is a strong refusal (it never reached them, nothing to retry blindly);
  - Framer's page-view counter (events.framer.com) is never the form;
  - whatever the host, the request that carried OUR details answered 2xx / 3xx with nothing refused, broken or still
    out -> 'sent_unconfirmed' (counted as sent, never retried), never 'failed'; a plain .html page is no proof.
Fake requests only: nothing leaves the machine."""
import leadbot.forms.submit as S
from leadbot.forms import proof as P
from tests.test_bug1_carrier import H, OURS, _net

FRAMER = "https://api.framer.com/forms/v1/forms/0b1c2d3e/submit"


def cls(url, status, body="", ctype="application/json"):
    return P.classify_response(url, "POST", status, ctype, body, page_host=H)


def test_framer_form_endpoint_is_read():
    assert cls(FRAMER, 201)["verdict"] == "accept" and "Framer forms" in cls(FRAMER, 201)["note"]
    r = cls(FRAMER, 400, '{"error": "Invalid email"}')
    assert r["verdict"] == "reject" and r["strong"] is True and "Framer forms refused it (HTTP 400" in r["note"]
    assert cls(FRAMER, 200, '{"success": false}')["verdict"] == "reject"
    assert cls("https://api.framer.com/web/v1/projects/x", 200) is None              # another Framer call
    assert cls("https://events.framer.com/anonymous", 200) is None                    # their page-view counter
    assert P.carrier_name(FRAMER, H) == "Framer forms"


def test_emailjs_and_formspark_are_read():
    ok = cls("https://api.emailjs.com/api/v1.0/email/send", 200, "OK", "text/plain")
    assert ok["verdict"] == "accept" and "EmailJS" in ok["note"]
    no = cls("https://api.emailjs.com/api/v1.0/email/send", 412, "The Public Key is invalid", "text/plain")
    assert no["verdict"] == "reject" and no["strong"] is True and "EmailJS refused it (HTTP 412" in no["note"]
    assert cls("https://submit-form.com/AbCdEf", 200, '{"ok": true}')["verdict"] == "accept"


class _NL:
    """A network log stand-in: who carried our message and how everything that left was answered."""

    def __init__(self, carrier, answers=None):
        self._c, self._a = carrier, answers or {"ok": 1, "refused": [], "error": [], "failed": 0, "pending": 0}

    def carrier(self):
        return self._c

    def answers(self):
        return self._a


def verdict(nl, net=None):
    return S._taken_verdict({"net": nl}, net or {"rejected": [], "accepted": [], "posted": []})


def test_a_taken_carrier_is_sent_unconfirmed_never_failed(monkeypatch):
    monkeypatch.setattr(S, "_proof", lambda *a, **k: None)
    st, why = verdict(_NL({"who": "Framer forms", "status": 201}))
    assert st == S.UNCONFIRMED and "Framer forms, which took it (HTTP 201)" in why and "never sent twice" in why
    assert verdict(_NL({"who": "crm.example.net", "status": 302}))[0] == S.UNCONFIRMED      # any host, 3xx too


def test_no_proof_without_a_taken_carrier(monkeypatch):
    monkeypatch.setattr(S, "_proof", lambda *a, **k: None)
    assert verdict(_NL(None)) is None                                                   # nothing carried ours
    assert verdict(_NL({"who": "their site", "status": 0})) is None                     # failed in the browser
    assert verdict(_NL({"who": "their site", "status": None})) is None                  # no answer yet
    assert verdict(_NL({"who": "their site", "status": 422})) is None                   # refused
    assert verdict(_NL({"who": "their site", "status": 200, "static": True})) is None   # thank-you.html: no proof
    busy = {"ok": 1, "refused": [403], "error": [], "failed": 0, "pending": 0}
    assert verdict(_NL({"who": "Framer forms", "status": 201}, busy)) is None           # something else said no
    out = {"ok": 1, "refused": [], "error": [], "failed": 0, "pending": 1}
    assert verdict(_NL({"who": "Framer forms", "status": 201}, out)) is None            # something still out
    no = {"rejected": [{"verdict": "reject", "strong": True}], "accepted": [], "posted": []}
    assert verdict(_NL({"who": "their site", "status": 200}), no) is None               # CF7 'validation_failed' 200


def test_the_real_network_log_finds_framers_carrier():
    nl = _net((FRAMER, '{"fields":{"email":"sales@constfix.co.uk","message":"Hello from ConstFix"}}', 201, ""),
              ("https://events.framer.com/anonymous", '{"event":"published_site_pageview"}', None, ""))
    assert nl.carrier() == {"who": "Framer forms", "status": 201}
    a = nl.answers()
    assert a["pending"] == 0 and a["ok"] == 1           # the page-view counter still out never blocks the proof
    assert S._carried_and_taken({"net": nl}) == {"who": "Framer forms", "status": 201}
    st = _net((f"https://{H}/thanks.html", OURS, 200, ""))
    assert st.carrier() == {"who": "their site", "status": 200, "static": True}
    assert S._carried_and_taken({"net": st}) is None


def test_a_wordpress_heartbeat_is_never_the_carrier():
    nl = _net((f"https://{H}/wp-admin/admin-ajax.php", "action=heartbeat&" + OURS, 200, ""))
    assert nl.carrier() is None and S._carried_and_taken({"net": nl}) is None
    nl = _net((f"https://{H}/wp-admin/admin-ajax.php", "action=elementor_pro_forms_send_form&" + OURS, 200, ""))
    assert nl.carrier() == {"who": "their site", "status": 200}
