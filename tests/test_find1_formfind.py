"""FIND1 (Ray 16 Dec 13:55 Tbilisi 'make it faster finding forms'): honest 'no contact form found' misses.

Live 3 days (diag 20261216-fnd1-a/b): of ~1,880 firms that passed every other check, ~390 got 'no form'. The browser
only followed links it could see on its start page, so a contact page the crawl had read (by its link words or the
usual /contact-us address) was never looked at with JavaScript (properblocks.co.uk, varosilettings.com,
masellacoupe.co.uk: crawl read /contact(-us), browser home page only); ~45% of the no-form sites had only their home
page read; a look that ran out of time was reported as 'no form'; and 'why no form' was not kept anywhere.
Offline: MockTransport web (test_checker) and a local http.server + Chromium (test_forms)."""
from types import SimpleNamespace

from leadbot.forms import inspect as I
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures


# ---------------------------------------------------------------- the browser: hints, crawl hints, notes
def _js_firm(ctx, site):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, is_corporate) "
        "VALUES ('Northgate Lettings Ltd','northgate.test',?, 'test','verified','email',1.0,NULL,1)",
        (f"{site}/find1_home.html",))


def test_browser_looks_at_the_crawls_contact_page(fctx, site, browser):
    """Home page with no link the browser can follow; the contact page draws its form with JavaScript."""
    fid = _js_firm(fctx, site)
    notes = I.inspect_form(fctx, fid, browser=browser)                     # nothing known: home page only
    assert not notes["has_form"] and notes["reason"] == "no general enquiry form found"
    assert notes["seen"][0]["u"] == "/find1_home.html" and notes["seen"][0]["forms"] == 0 and "hints" not in notes
    notes = I.inspect_form(fctx, fid, browser=browser, hints=[f"{site}/find1_contact.html", "https://other.test/c"])
    assert notes["has_form"] and notes["usable"] and notes["via_hint"], notes
    assert notes["form_url"].endswith("/find1_contact.html")


def test_re_looks_use_the_last_crawls_contact_pages(fctx, site, browser):
    fid = _js_firm(fctx, site)
    fctx.db.log_event("rejected", fid, "checker", {"pages": [f"{site}/find1_home.html", f"{site}/find1_contact.html",
                                                             f"{site}/report-a-repair"], "reason": "x"})
    assert I.crawl_hints(fctx, fid) == [f"{site}/find1_contact.html"]
    notes = I.inspect_form(fctx, fid, browser=browser)
    assert notes["has_form"] and notes["form_url"].endswith("/find1_contact.html")


def test_hint_urls_rules():
    start = "https://www.acme.co.uk/"
    assert I.hint_urls(start, ["https://acme.co.uk/contact#x", "https://www.acme.co.uk/", "http://evil.test/contact",
                               "https://acme.co.uk/contact", "https://acme.co.uk/get-in-touch", "https://acme.co.uk/c3"]) \
        == ["https://acme.co.uk/contact", "https://acme.co.uk/get-in-touch"]
    assert I.hint_urls(start, None) == []


# ---------------------------------------------------------------- a look that runs out of time is not 'no form'
def test_out_of_time_with_pages_left_is_transient_not_no_form(ctx, monkeypatch):
    clock = {"t": 1000.0}
    info = {"url": "https://slow.test/", "title": "", "h1": "", "text": "", "iframes": [], "scripts": [],
            "cap_nodes": [], "inline_captcha": [], "forms": [],
            "links": [["https://slow.test/contact", "Contact"], ["https://slow.test/enquiries", "Enquiries"]]}

    def goto(page, url, timeout_ms=0):
        clock["t"] += 25                                          # a slow site: 25 s a page
        return 200, False, None
    monkeypatch.setattr(I, "time", SimpleNamespace(monotonic=lambda: clock["t"]))
    monkeypatch.setattr(I.B, "goto", goto)
    monkeypatch.setattr(I.B, "wake", lambda page: None)
    monkeypatch.setattr(I.B, "analyse", lambda page: dict(info))
    monkeypatch.setattr(I.B, "open_form_triggers", lambda page, f: None)
    monkeypatch.setattr(ctx.fetcher, "allowed", lambda url: True)
    row = {"id": 1, "form_url": None, "website": "https://slow.test/", "domain": "slow.test"}
    notes, form, _ = I.inspect_page(ctx, row, object(), clock["t"] + 40)
    assert form is None and notes["transient"] and notes["unfinished"]
    assert notes["reason"] == "site too slow to look through in time (2 page(s) read)"
    assert notes["pages"] == ["https://slow.test/", "https://slow.test/contact"]       # /enquiries never looked at
    clock["t"] = 1000.0                                           # enough time: every page looked at -> 'no form'
    notes, form, _ = I.inspect_page(ctx, row, object(), clock["t"] + 400)
    assert notes["reason"] == "no general enquiry form found" and not notes.get("transient")
