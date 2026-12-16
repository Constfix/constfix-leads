"""FIND1 (Ray 16 Dec 13:55 Tbilisi 'make it faster finding forms'): honest 'no contact form found' misses.

Live 3 days (diag 20261216-fnd1-a/b): of ~1,880 firms that passed every other check, ~390 got 'no form'. The browser
only followed links it could see on its start page, so a contact page the crawl had read (by its link words or the
usual /contact-us address) was never looked at with JavaScript (properblocks.co.uk, varosilettings.com,
masellacoupe.co.uk: crawl read /contact(-us), browser home page only); ~45% of the no-form sites had only their home
page read; a look that ran out of time was reported as 'no form'; and 'why no form' was not kept anywhere.
Offline: MockTransport web (test_checker) and a local http.server + Chromium (test_forms)."""
import json
import sys
import types
from types import SimpleNamespace

import leadbot.forms.captcha  # noqa: F401  (site.py needs it; test_checker's web fixture stubs the leadbot.forms package)
from leadbot.checker import check_firm, site as SITE
from leadbot.forms import inspect as I
from tests.test_checker import ABOUT, CH_ACME, CONTACT, HOME, _no_fact_fallback, add_firm, firm, web  # noqa: F401
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures

HOME_NO_LINK = HOME.replace('<a href="/contact-us">Contact</a>', "")
SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://acmeblocks.co.uk/post-sitemap.xml</loc></sitemap>
<sitemap><loc>https://acmeblocks.co.uk/page-sitemap.xml</loc></sitemap></sitemapindex>"""
PAGE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://acmeblocks.co.uk/</loc></url><url><loc>https://acmeblocks.co.uk/report-a-repair-contact/</loc></url>
<url><loc>https://acmeblocks.co.uk/careers-contact/</loc></url><url><loc>https://acmeblocks.co.uk/contact-us-2/</loc></url>
<url><loc>https://elsewhere.example.com/contact/</loc></url></urlset>"""


def _ev(ctx, fid, typ):
    r = ctx.db.one("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC LIMIT 1", (typ, fid))
    return json.loads(r["data"]) if r else None


# ---------------------------------------------------------------- the checker: sitemap, hints, timings, record
def test_sitemap_names_the_contact_page_the_crawl_could_not_find(ctx, web):
    """No contact link on the home page and none of the usual addresses exists: the site's own sitemap names
    /contact-us-2/ - read like a contact page, its plain form makes the firm a form lead (no browser needed). Wrong-
    purpose addresses (repairs, careers) and other sites in the sitemap are never used."""
    ctx.budget.set_cap(100)
    web["sites"]["acmeblocks.co.uk"] = {"/": HOME_NO_LINK, "/about-us": ABOUT, "/sitemap.xml": SITEMAP_INDEX,
                                        "/page-sitemap.xml": PAGE_SITEMAP, "/contact-us-2/": CONTACT}
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["channel"] == "form" and f["form_url"] == "https://acmeblocks.co.uk/contact-us-2/"
    ev = _ev(ctx, fid, "verified")
    assert ev["sitemap_contact"] == ["https://acmeblocks.co.uk/contact-us-2/"]
    assert ev["form"]["how"] == "static" and ev["form"]["found"] is True
    calls = [c for c in web["calls"] if "acmeblocks.co.uk" in c]
    assert "https://acmeblocks.co.uk/page-sitemap.xml" in calls and "https://acmeblocks.co.uk/post-sitemap.xml" not in calls
    assert not any("report-a-repair" in c or "careers" in c or "elsewhere" in c for c in calls)


def test_checker_event_keeps_seconds_per_step(ctx, web):
    """Checker step timing comes from the events: seconds per step and the whole check, verified or rejected."""
    ctx.budget.set_cap(100)
    web["sites"]["acmeblocks.co.uk"] = {"/": HOME, "/about-us": ABOUT, "/contact-us": CONTACT}
    web["ch"]["08123456"] = CH_ACME
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    secs = _ev(ctx, fid, "verified")["secs"]
    assert {"crawl", "area", "corporate", "activity", "contacts", "form", "total"} <= set(secs)
    assert all(isinstance(v, (int, float)) and v >= 0 for v in secs.values())
    assert secs["total"] >= max(v for k, v in secs.items() if k != "total") - 0.1
    web["sites"]["far.co.uk"] = {"/": HOME.replace("E8 1AA", "LS1 4AP").replace("Hackney", "Leeds")
                                 .replace("Islington", "Leeds").replace("Haringey", "Leeds")}
    fid2 = add_firm(ctx, "Far Block Management", "far.co.uk")
    assert check_firm(ctx, fid2) == "rejected"
    secs2 = _ev(ctx, fid2, "rejected")["secs"]
    assert "crawl" in secs2 and "total" in secs2 and "form" not in secs2


def test_browser_gets_the_contact_pages_the_crawl_read(ctx, web, monkeypatch):
    """The crawl read /contact-us (no static form there: a JavaScript form) - the browser is given that page, and
    'why no form' is kept in the event even though the firm row keeps no notes."""
    ctx.budget.set_cap(100)
    js_contact = CONTACT.split("<form")[0] + "<div id='app'></div></body></html>"
    web["sites"]["acmeblocks.co.uk"] = {"/": HOME, "/about-us": ABOUT, "/contact-us": js_contact}
    web["ch"]["08123456"] = CH_ACME
    seen = []

    def inspect_form(c, fid, *, browser=None, hints=None):
        seen.append(hints)
        return {"has_form": False, "reason": "no general enquiry form found", "pages": hints + ["https://x/"],
                "seen": [{"u": "/contact-us", "forms": 0, "ta": 0, "ifr": 0, "emb": "", "links": 0, "form": False}]}
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(inspect_form=inspect_form))
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"                  # email lead (the browser found no form)
    assert seen == [["https://acmeblocks.co.uk/contact-us"]]
    f = firm(ctx, fid)
    assert f["channel"] == "email" and f["form_notes"] is None
    form = _ev(ctx, fid, "verified")["form"]
    assert form["how"] == "browser" and form["reason"] == "no general enquiry form found" and form["found"] is False
    assert form["pages"][0] == "https://acmeblocks.co.uk/contact-us" and form["seen"][0]["u"] == "/contact-us"


def test_older_inspect_stand_ins_still_work(ctx, web, monkeypatch):
    ctx.budget.set_cap(100)
    web["sites"]["acmeblocks.co.uk"] = {"/": HOME, "/about-us": ABOUT,
                                        "/contact-us": CONTACT.split("<form")[0] + "</body></html>"}
    web["ch"]["08123456"] = CH_ACME
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(
        inspect_form=lambda c, f: {"has_form": True, "form_url": "https://acmeblocks.co.uk/enquiry", "captcha": False,
                                   "usable": True}))
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified" and firm(ctx, fid)["channel"] == "form"


# ---------------------------------------------------------------- sitemap reading rules
class _Fetch:
    def __init__(self, pages, blocked=()):
        self.pages, self.blocked, self.calls = pages, set(blocked), []

    def get(self, url, use_cache=True):
        self.calls.append(url)
        from leadbot.http import Page
        if url in self.blocked:
            return Page(url, url, 403, "", blocked=True, block_why="HTTP 403")
        return Page(url, url, 200, self.pages[url]) if url in self.pages else Page(url, url, 404, "nope")


def _site(url="https://acmeblocks.co.uk/"):
    s = SITE.Site(domain="acmeblocks.co.uk", domains={"acmeblocks.co.uk"})
    s.pages.append(SITE.SitePage(url=url, kind="home", text="", blocks=[]))
    return s


def test_sitemap_rules():
    f = _Fetch({"https://acmeblocks.co.uk/sitemap.xml": PAGE_SITEMAP})
    assert SITE.sitemap_contacts(f, _site()) == ["https://acmeblocks.co.uk/contact-us-2/"]
    f = _Fetch({}, blocked={"https://acmeblocks.co.uk/sitemap.xml"})          # a refusal ends it
    assert SITE.sitemap_contacts(f, _site()) == [] and len(f.calls) == 1
    f = _Fetch({"https://acmeblocks.co.uk/sitemap.xml": SITEMAP_INDEX})        # at most 2 reads
    assert SITE.sitemap_contacts(f, _site()) == [] and len(f.calls) == 2
    s = _site()
    s.pages.append(SITE.SitePage(url="https://acmeblocks.co.uk/contact", kind="contact", text="", blocks=[]))
    f = _Fetch({"https://acmeblocks.co.uk/sitemap.xml": PAGE_SITEMAP})
    assert SITE.read_sitemap_contact(f, s) == [] and f.calls == []            # a contact page was read already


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


# ---------------------------------------------------------------- formfind (read-only re-look, diagnostics allowlist)
def test_formfind_samples_checker_no_form_firms_and_passes_crawl_hints(ctx, monkeypatch):
    from leadbot.forms import formfind as FF

    def add(domain, status, channel, form_url=None):
        return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, form_url) VALUES "
                             "(?,?,?,?,?,?,?)", (domain, domain, f"https://{domain}/", "test", status, channel, form_url))
    lane = add("lane.test", "verified", "none", "https://lane.test/contact")
    ctx.db.log_event("form_skipped", lane, "forms", {"reason": "no general enquiry form found"})
    rej = add("rej.test", "rejected", None)
    ctx.db.log_event("rejected", rej, "checker", {"reason": "no usable form without CAPTCHA, no email",
                                                  "pages": ["https://rej.test/", "https://rej.test/contact-us"]})
    mail = add("mail.test", "verified", "email")
    ctx.db.log_event("verified", mail, "checker", {"channel": "email", "pages": ["https://mail.test/"],
                                                   "form": {"how": "browser", "found": False}})
    cap = add("cap.test", "verified", "email", "https://cap.test/contact")           # a CAPTCHA form: not 'no form'
    ctx.db.log_event("verified", cap, "checker", {"channel": "email", "form": {"how": "browser", "found": False}})
    ok = add("ok.test", "verified", "form", "https://ok.test/contact")
    ctx.db.log_event("verified", ok, "checker", {"channel": "form"})
    other = add("area.test", "rejected", None)
    ctx.db.log_event("rejected", other, "checker", {"reason": "outside area"})
    rows = FF.sample(ctx, 2, 10)
    assert {r["domain"]: r["sample_why"] for r in rows} == {"lane.test": "forms lane", "rej.test": "checker",
                                                            "mail.test": "checker"}
    seen_hints = []

    def inspect_page(c, firm, page, deadline=None, hints=None):
        seen_hints.append((firm["domain"], hints))
        return {"has_form": False, "reason": "no general enquiry form found", "pages": [firm["website"]]}, None, []
    monkeypatch.setattr(I, "inspect_page", inspect_page)
    import leadbot.forms.browser as B
    monkeypatch.setattr(B, "new_page", lambda b: object())
    monkeypatch.setattr(B, "close_page", lambda p: None)
    out = FF.recheck(ctx, rows, browser=None)
    assert [o["verdict"] for o in out] == ["none"] * 3 and {o["from"] for o in out} == {"forms lane", "checker"}
    assert ("rej.test", ["https://rej.test/contact-us"]) in seen_hints
    assert FF.recheck(ctx, rows, browser=None, budget_s=10) == []          # never past the diagnostics time limit


# ---------------------------------------------------------------- the segment AI's cut-off answer
def test_segment_answer_cut_off_at_the_limit_is_asked_once_more_with_room(ctx, monkeypatch):
    """Live 24 h: 205 segment answers came back empty at 250 tokens ('stop=max_tokens, 0 chars'); 32 firms failed on
    all 4 tries and were dropped after passing area, PECR and still-alive. One immediate retry with more room."""
    from leadbot.checker import check
    from leadbot.llm import LLMError
    calls = []

    class CutOnce:
        available = True

        def json(self, system, user, max_tokens=600, purpose=""):
            calls.append(max_tokens)
            if len(calls) == 1:
                raise LLMError("no JSON in answer (stop=max_tokens, 0 chars, max_tokens=250, head='')")
            return {"segment": "core", "firm_type": "block manager", "repair_contractor": False}
    ctx.llm = CutOnce()
    site = SITE.Site(domain="acme.test", domains={"acme.test"}, strong="acme")
    seg, ftype, comp = check._llm_segment(ctx, "Acme Ltd", site, 0, "acme.test", firm_id=7)
    assert (seg, ftype) == ("core", "block manager") and calls == [250, check.SEG_RETRY_TOKENS]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='segment_llm_retry' AND firm_id=7"))
    assert ev["ok"] is True and "0 chars" in ev["first"]

    class Down:                                         # any other AI error: no second paid call, retried later
        available = True

        def json(self, system, user, max_tokens=600, purpose=""):
            calls.append(max_tokens)
            raise LLMError("anthropic 529")
    ctx.llm, calls[:] = Down(), []
    with __import__("pytest").raises(check.Reject):
        check._llm_segment(ctx, "Beta Ltd", site, 0, "beta.test", firm_id=8)
    assert calls == [250]
