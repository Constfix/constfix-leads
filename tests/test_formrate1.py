"""FORMRATE1 17 Dec: forms whose page acted as if sent (a thank-you, moved on, emptied) while no request was seen are
never tried again on unchanged code (live: 7 firms tried twice in 3 days - each second try either repeats nothing or
sends twice); a request that leaves a moment after the thank-you is waited for (live krisleakdetection: LeadConnector
POST 200 after the thank-you); GoHighLevel / LeadConnector is a form service. Fake data only."""
from leadbot.forms import proof as P
from leadbot.forms import retry_gate, submit
from leadbot.tools.failure_report import classify

NOT_CONNECTED = ("nothing was sent: their page showed a thank-you (success message seen) but no request left the "
                 "browser - their form isn't connected to anything")
MOVED = "nothing was sent: their page went to another page, but no request left the browser"
EMPTIED = "nothing was sent: their page emptied the form, but no request left the browser"


def test_page_reacted_but_nothing_seen_is_classified_and_parked(ctx):
    assert classify(NOT_CONNECTED)[0] == "their_not_connected"
    assert classify(MOVED)[0] == "page_moved_no_request" and classify(EMPTIED)[0] == "page_moved_no_request"
    for i, d in enumerate((NOT_CONNECTED, MOVED, EMPTIED), start=1):
        rec = retry_gate.on_failure(ctx, 9000 + i, d)
        assert rec is not None and retry_gate.parked(ctx, 9000 + i)["cls"] == rec["cls"]
    assert retry_gate.on_failure(ctx, 9100, "the site's server refused it (HTTP 403)") is None   # unchanged


class _Net:
    def __init__(self, after: int | None):
        self.calls, self.after = 0, after

    def any_posts(self):
        self.calls += 1
        return 1 if self.after is not None and self.calls > self.after else 0

    def static_posts(self):
        return 0


class _Page:
    def __init__(self):
        self.waited = 0

    def wait_for_timeout(self, ms):
        self.waited += ms


def test_a_request_that_leaves_after_the_thank_you_is_waited_for():
    page = _Page()
    assert submit._late_request(page, {"net": _Net(after=3)}, wait_s=5) is True and page.waited >= 1000
    page2 = _Page()
    assert submit._late_request(page2, {"net": _Net(after=None)}, wait_s=0) is False       # nothing ever left


def test_leadconnector_is_a_form_service():
    for host in ("backend.leadconnectorhq.com", "api.leadconnectorhq.com", "link.msgsndr.com"):
        assert P.FORM_HOSTS.search(host), host
    assert not P.FORM_HOSTS.search("www.example.co.uk")
