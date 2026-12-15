"""Checker form finding (Ray, 15 Dec: only form leads without a CAPTCHA matter). Saved HTML samples per CAPTCHA
type and per form type, the crawl's choice of form, and the form-first channel."""
import json
import sys
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup

from leadbot.checker import check_firm
from leadbot.checker.check import usable_form
from leadbot.checker.site import Site, analyse_form, choose_form, crawl, form_captcha_kinds, page_captcha_kinds, _parse
from leadbot.http import PoliteFetcher
from tests.test_checker import ACME, CH_ACME, HOME, ABOUT, add_firm, firm, web  # noqa: F401

FIX = Path(__file__).parent / "fixtures" / "checker_forms"


def html(name):
    return (FIX / name).read_text()


def parse_one(name, url="https://acme.co.uk/contact-us", kind="contact"):
    site = Site(domain="acme.co.uk", domains={"acme.co.uk"})
    _parse(site, url, html(name), kind)
    return site


CAPTCHAS = {
    "captcha_recaptcha_v2.html": "recaptcha", "captcha_recaptcha_v3.html": "recaptcha",
    "captcha_recaptcha_invisible.html": "recaptcha", "captcha_recaptcha_enterprise.html": "recaptcha",
    "captcha_cf7_recaptcha.html": "recaptcha", "captcha_wpforms_recaptcha.html": "recaptcha",
    "captcha_gravity_recaptcha.html": "recaptcha", "captcha_hcaptcha.html": "hcaptcha",
    "captcha_turnstile.html": "turnstile", "captcha_friendly.html": "friendly_captcha",
    "captcha_mtcaptcha.html": "mtcaptcha", "captcha_arkose.html": "arkose", "captcha_aws_waf.html": "aws_waf",
    "captcha_maths.html": "question", "captcha_maths_words.html": "question", "captcha_really_simple.html": "captcha",
}


@pytest.mark.parametrize("name,kind", sorted(CAPTCHAS.items()))
def test_each_captcha_kind_is_caught(name, kind):
    site = parse_one(name)
    url, flags = choose_form(site)
    assert url and flags["captcha"] is True and kind in flags["captcha_kind"], (name, flags)
    assert not usable_form(flags)


@pytest.mark.parametrize("name", ["nocaptcha_plain.html", "nocaptcha_honeypot.html", "nocaptcha_akismet_jetpack.html",
                                  "nocaptcha_disabled_config.html", "nocaptcha_price_maths.html"])
def test_not_a_captcha(name):
    url, flags = choose_form(parse_one(name))
    assert url and flags["captcha"] is False and flags["form_kind"] == "general", (name, flags)
    assert usable_form(flags)


@pytest.mark.parametrize("name,kind", [
    ("kind_repair.html", "repair"), ("kind_careers.html", "careers"), ("kind_newsletter.html", "newsletter"),
    ("kind_valuation.html", "valuation"), ("kind_login.html", "login"), ("kind_search.html", "search"),
    ("kind_callback_no_message.html", "other"), ("kind_general_no_textarea.html", "general"),
    ("nocaptcha_plain.html", "general"),
])
def test_form_kinds(name, kind):
    soup = BeautifulSoup(html(name), "lxml")
    title = soup.title.get_text() if soup.title else ""
    assert analyse_form(soup.find("form"), "https://acme.co.uk/x", title)["kind"] == kind


def test_only_unusable_kinds_are_never_usable():
    for name in ("kind_repair.html", "kind_careers.html", "kind_valuation.html", "kind_newsletter.html",
                 "kind_login.html", "kind_callback_no_message.html"):
        url, flags = choose_form(parse_one(name))
        assert not usable_form(flags), name


@pytest.mark.parametrize("name,vendor", [("js_hubspot.html", "hubspot"), ("js_typeform.html", "typeform"),
                                         ("js_jotform.html", "jotform"), ("js_wix.html", "wix")])
def test_js_only_forms_are_unknown_not_rejected(name, vendor):
    url, flags = choose_form(parse_one(name))
    assert url == "https://acme.co.uk/contact-us" and flags["unknown_js"] is True and vendor in flags["js_vendors"]
    assert flags["captcha"] is False and usable_form(flags)            # the forms lane's browser decides


def test_captcha_helpers_directly():
    assert page_captcha_kinds('<script src="https://www.google.com/recaptcha/api.js"></script>') == ["recaptcha"]
    assert page_captcha_kinds('<script>var c={"recaptcha":false};</script>') == []
    form = BeautifulSoup("<form><label>What is 3 + 4?</label><input name='a'></form>", "lxml").form
    assert form_captcha_kinds(form) == ["question"]


# ---------------------------------------------------------------- the crawl picks the right form
def fetch_site(pages: dict[str, str]):
    def handler(req):
        path = req.url.path
        if path == "/robots.txt":
            return httpx.Response(404, text="")
        return httpx.Response(200, html=pages[path]) if path in pages else httpx.Response(404, text="nope")
    return PoliteFetcher(Path("/tmp/cf-test-cache") / str(abs(hash(tuple(pages)))), per_host_delay=0, cache_days=0,
                         client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))


def home_with(links: str, extra: str = "") -> str:
    return f"<html><head><title>Acme Lettings</title></head><body><nav>{links}</nav>{extra}</body></html>"


def test_general_form_beats_repair_and_newsletter():
    pages = {"/": home_with('<a href="/report-a-repair">Report a repair</a><a href="/contact-us">Contact</a>',
                            html("kind_newsletter.html")),
             "/contact-us": html("nocaptcha_plain.html"), "/report-a-repair": html("kind_repair.html")}
    site = crawl(fetch_site(pages), "https://acme.co.uk/", "acme.co.uk")
    assert site.form_url == "https://acme.co.uk/contact-us" and site.form_flags["form_kind"] == "general"


def test_no_captcha_form_preferred_over_captcha_form():
    pages = {"/": home_with('<a href="/contact-us">Contact</a>', html("nocaptcha_plain.html").split("<body>")[1]),
             "/contact-us": html("captcha_recaptcha_v2.html")}
    site = crawl(fetch_site(pages), "https://acme.co.uk/", "acme.co.uk")
    assert site.form_url == "https://acme.co.uk/" and site.form_flags["captcha"] is False    # the footer form


def test_fallback_paths_landlords_and_one_more_level():
    # no contact link on the home page: /contact-us, /contact, /get-in-touch are tried in turn
    pages = {"/": home_with(""), "/get-in-touch": html("nocaptcha_plain.html")}
    site = crawl(fetch_site(pages), "https://acme.co.uk/", "acme.co.uk")
    assert site.form_url == "https://acme.co.uk/get-in-touch"
    # contact page has no form, but links to the enquiry page; landlords page only checked when needed
    pages = {"/": home_with('<a href="/contact-us">Contact</a><a href="/landlords">Landlords</a>'),
             "/contact-us": "<html><body><p>Call us.</p><a href='/enquire-now'>Send us an enquiry</a></body></html>",
             "/landlords": html("kind_valuation.html"), "/enquire-now": html("nocaptcha_plain.html")}
    site = crawl(fetch_site(pages), "https://acme.co.uk/", "acme.co.uk")
    assert site.form_url == "https://acme.co.uk/enquire-now" and site.form_flags["form_kind"] == "general"


# ---------------------------------------------------------------- channel: form first, then email, else reject
def test_form_first_then_email_then_reject(ctx, web):
    web["ch"]["08123456"] = CH_ACME
    captcha_contact = ACME["/contact-us"].replace("<form ", '<script src="https://www.google.com/recaptcha/api.js">'
                                                           '</script><form ')
    no_mail = ('<html><body><script src="https://www.google.com/recaptcha/api.js"></script>'
               '<form action="/send"><input name="name"><textarea name="message"></textarea></form></body></html>')
    sites = {"acmeblocks.co.uk": ACME,                                         # usable form + emails -> form
             "acmeblocks2.co.uk": {**ACME, "/contact-us": captcha_contact},   # CAPTCHA form + emails -> email
             "acmeblocks3.co.uk": {**ACME, "/contact-us": no_mail}}           # CAPTCHA form, no email -> reject
    for dom, pages in sites.items():
        web["sites"][dom] = {k: v.replace("acmeblocks.co.uk", dom) for k, v in pages.items()}
    a = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, a) == "verified" and firm(ctx, a)["channel"] == "form"
    b = add_firm(ctx, "Acme Block Management", "acmeblocks2.co.uk")
    assert check_firm(ctx, b) == "verified" and firm(ctx, b)["channel"] == "email"
    notes = json.loads(firm(ctx, b)["form_notes"])
    assert notes["captcha"] is True and notes["captcha_kind"] == ["recaptcha"]
    c = add_firm(ctx, "Acme Block Management", "acmeblocks3.co.uk")
    assert check_firm(ctx, c) == "rejected"
    assert firm(ctx, c)["reject_reason"].startswith("no usable form without CAPTCHA, no email (form has a CAPTCHA")


def test_plain_static_form_skips_the_browser(ctx, web, monkeypatch):
    import types
    called = []
    web["ch"]["08123456"] = CH_ACME
    web["sites"]["acmeblocks.co.uk"] = ACME
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(
        inspect_form=lambda c, f: called.append(f) or {"has_form": True, "captcha": False}))
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified" and firm(ctx, fid)["channel"] == "form" and called == []
    assert json.loads(firm(ctx, fid)["form_notes"])["inspect_skipped"]


HUB = '''<script src="//js-eu1.hsforms.net/forms/embed/v2.js"></script><script>hbspt.forms.create({portalId:"1"});</script>'''


def test_transient_browser_keeps_the_crawled_form(ctx, web, monkeypatch):
    import types
    web["ch"]["08123456"] = CH_ACME
    web["sites"]["acmeblocks.co.uk"] = {**ACME, "/contact-us": ACME["/contact-us"].split("<form")[0] + HUB + "</body></html>"}
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(
        inspect_form=lambda c, f: {"has_form": False, "transient": True, "reason": "site not loading (Timeout)"}))
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    notes = json.loads(f["form_notes"])
    assert f["channel"] == "form" and f["form_url"] == "https://acmeblocks.co.uk/contact-us"
    assert notes["inspect_transient"] is True and notes["inspected"] is False and notes["unknown_js"] is True
    # the browser (not transient) finding no form at all wins over the crawl: email, since it has addresses
    monkeypatch.setitem(sys.modules, "leadbot.forms", types.SimpleNamespace(
        inspect_form=lambda c, f: {"has_form": False, "reason": "no general enquiry form found"}))
    assert check_firm(ctx, fid) == "verified" and firm(ctx, fid)["channel"] == "email"
    assert json.loads(firm(ctx, fid)["form_notes"])["usable"] is False


def test_rotation_needs_a_usable_no_captcha_form(ctx):
    from datetime import datetime
    from leadbot.checker import send_gate
    from leadbot.context import UK
    from tests.test_checker_gate import mk, sent
    ctx.now = lambda: datetime(2026, 12, 28, 10, 0, tzinfo=UK)
    cap = mk(ctx, "Captcha Lettings", "captchalettings.co.uk", channel="form", status="contacted",
             form_url="https://captchalettings.co.uk/contact",
             form_notes='{"has_form": true, "form_kind": "general", "captcha": true, "captcha_kind": ["recaptcha"]}')
    ok_ = mk(ctx, "Plain Lettings", "plainlettings.co.uk", channel="form", status="contacted",
             form_url="https://plainlettings.co.uk/contact",
             form_notes='{"has_form": true, "form_kind": "general", "captcha": false}')
    for f in (cap, ok_):
        sent(ctx, f, "2026-12-09", channel="form")
    ok, why = send_gate(ctx, cap, "form", "rotation")
    assert not ok and "CAPTCHA" in why
    assert send_gate(ctx, ok_, "form", "rotation")[0]


# ---------------------------------------------------------------- the firm's own name / links never count
def test_own_domain_or_link_text_with_captcha_is_not_a_captcha():
    from leadbot.checker.site import page_captcha_kinds
    own = {"nocaptcha-lettings.co.uk"}
    html = ('<html><head><title>NoCaptcha Lettings</title>'
            '<script src="https://nocaptcha-lettings.co.uk/wp-content/themes/nocaptcha-lettings/app.js"></script>'
            '<link rel="preload" href="https://www.nocaptcha-lettings.co.uk/fonts/x.woff2">'
            '<script>var site = "https://nocaptcha-lettings.co.uk/";</script></head><body>'
            '<a href="https://nocaptcha-lettings.co.uk/contact">Captcha-free enquiries</a>'
            '<p>Email hello@nocaptcha-lettings.co.uk. No captcha, no fuss.</p>'
            '<form><input name="name"><textarea name="message"></textarea></form></body></html>')
    assert page_captcha_kinds(html, own) == []
    with_widget = html.replace("</head>", '<script src="https://www.google.com/recaptcha/api.js"></script></head>')
    assert page_captcha_kinds(with_widget, own) == ["recaptcha"]          # a real widget still counts
    own_module = html.replace("</head>", '<script src="/wp-content/plugins/contact-form-7/modules/recaptcha/index.js">'
                                         '</script></head>')
    assert page_captcha_kinds(own_module, own) == ["recaptcha"]           # CF7's reCAPTCHA module on their own site


def test_crawl_of_a_captcha_named_firm_finds_a_usable_form():
    log = []
    home = ('<html><head><title>NoCaptcha Lettings</title></head><body><a href="/contact-us">Contact</a>'
            '<p>NoCaptcha Lettings manages 200 homes.</p></body></html>')
    contact = ('<html><body><h2>Contact us</h2><a href="https://nocaptcha-lettings.co.uk/captcha-free">Captcha-free'
               '</a><form><input name="name"><textarea name="message"></textarea></form></body></html>')
    import httpx as _h
    from leadbot.http import PoliteFetcher as _PF

    def handler(req):
        log.append(str(req.url))
        p = {"/": home, "/contact-us": contact}.get(req.url.path)
        return _h.Response(200, html=p) if p else _h.Response(404, text="")
    f = _PF(Path(f"/tmp/cf-nocap-{id(log)}"), per_host_delay=0, cache_days=0,
            client=_h.Client(transport=_h.MockTransport(handler), follow_redirects=True))
    site = crawl(f, "https://nocaptcha-lettings.co.uk/", "nocaptcha-lettings.co.uk")
    assert site.form_url == "https://nocaptcha-lettings.co.uk/contact-us" and site.form_flags["captcha"] is False
