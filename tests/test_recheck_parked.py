"""SUPPLY-RECHECK (17 Dec; Ray's goal 1,000 accepted forms a day, supply dry): the ~4,100 parked firms - rejected,
verified 'email', verified 'none' - sorted by what was recorded; one more look only where the record says detection
may have been wrong; CAPTCHA forms stay skipped whenever anything shows a person-check (Ray's rule)."""
import json
from contextlib import contextmanager

import pytest

from leadbot.forms import captcha_audit as AUD
from leadbot.forms import hosted as H
from leadbot.forms import parked as P
from tests.test_captcha_classify import _firm as audit_firm
from tests.test_forms import Handler, browser, fctx, site  # noqa: F401  fixtures

def _row(status="verified", channel="email", notes=None, reason=None, last_skip=None, last_form_ev=None, looked=0):
    return {"id": 1, "status": status, "channel": channel, "reject_reason": reason,
            "form_notes": json.dumps(notes) if notes is not None else None, "last_skip": last_skip,
            "last_form_ev": last_form_ev, "looked": looked}


class _R(dict):
    def keys(self):
        return super().keys()


NC = P.NO_CHANNEL


@pytest.mark.parametrize("row,decision,words", [
    (_row("rejected", None, None, NC), P.RECHECK, "no form seen"),
    (_row("rejected", None, {"captcha": True, "captcha_kind": ["browser", "recaptcha"]}, NC + " (form has a CAPTCHA: "
          "browser, recaptcha)"), P.PARKED, "real CAPTCHA"),
    (_row("rejected", None, None, NC + " (form has a CAPTCHA: browser)"), P.PARKED, "no notes"),
    (_row("rejected", None, {"captcha": True, "captcha_kind": ["captcha"]}, NC + " (form has a CAPTCHA: captcha)"),
     P.RECHECK, "without evidence"),
    (_row("rejected", None, None, NC + " (site says no sales approaches)"), P.PARKED, "no sales"),
    (_row("rejected", None, None, "site unreachable or blocks bots (ConnectTimeout)"), P.OTHER_JOB, "network"),
    (_row("rejected", None, None, "site unreachable or blocks bots (blocked)"), P.PARKED, "refused"),
    (_row("rejected", None, None, "site unreachable or blocks bots (HTTP 202)"), P.PARKED, "refused"),
    (_row("rejected", None, None, "not confirmed corporate (PECR)"), P.PARKED, "PECR"),
    (_row("rejected", None, None, "no target segment fit (site doesn't show a target type)"), P.RULES, "targeting"),
    (_row("rejected", None, None, "not a firm type that hires contractors (inventory clerk / referencing)"), P.RULES,
     "targeting"),
    (_row("rejected", None, None, "segment check failed (AI error), retry later"), P.OTHER_JOB, "retry"),
    # verified: a person-check seen live / after Send / learned stays parked - reCAPTCHA v3 too
    (_row(notes={"captcha": True, "captcha_kind": ["recaptcha"], "captcha_type": "recaptcha_v3",
                 "captcha_signals": ["form:reCAPTCHA token field in the form"]}), P.PARKED, "real CAPTCHA"),
    (_row(notes={"captcha": True, "captcha_kind": ["human check"], "human_check": ["wix_forms"],
                 "captcha_signals": ["Wix form verification"]}), P.PARKED, "real CAPTCHA"),
    (_row(notes={"captcha": True, "captcha_kind": ["recaptcha"], "captcha_type": "recaptcha_v2_checkbox",
                 "captcha_evidence": ["reCAPTCHA tick box in the form"]}), P.PARKED, "real CAPTCHA"),
    (_row(notes={"captcha": True, "captcha_kind": ["recaptcha"], "captcha_signals": [
        "https://www.google.com/recaptcha/api2/anchor?ar=1"]}), P.PARKED, "real CAPTCHA"),
    # an old page-wide label: nothing in or bound to the form, nothing the live page stored
    (_row(notes={"captcha": True, "captcha_kind": ["captcha"], "captcha_signals": [], "inspected": True}), P.RECHECK,
     "without evidence"),
    (_row(notes={"captcha": True, "captcha_kind": ["captcha", "recaptcha"], "captcha_signals": [],
                 "captcha_evidence": ["CAPTCHA field outside the forms on the page"]}), P.RECHECK, "without evidence"),
    (_row(notes={"has_form": False, "reason": "no general enquiry form found"}, looked=1), P.PARKED, "looked at"),
    (_row(notes=None), P.OTHER_JOB, "refind / relook"),
    (_row(notes={"has_form": True, "form_kind": "valuation"}), P.PARKED, "valuation"),
    (_row(notes={"no_solicitation_site": "https://x/"}), P.PARKED, "no sales"),
    (_row(notes={"form_problem": "this form only opens an email program; nothing goes to them"}), P.PARKED,
     "email app"),
    (_row(channel="none", notes={"form_problem": "their website's email is broken"}), P.OTHER_JOB, "broken"),
    (_row(notes={"has_form": True, "usable": True, "platform_widget": True}), P.ROUTING, "platform"),
    (_row(notes={"has_form": True, "usable": True}), P.ROUTING, "routed to email"),
    (_row(channel="none", notes={"has_form": True, "usable": True}, last_form_ev="form_failed"), P.OTHER_JOB,
     "failed after Send"),
    (_row(channel="none", notes={"has_form": True, "usable": True, "transient": True}), P.RECHECK, "didn't load"),
])
def test_every_parked_firm_gets_one_bucket(row, decision, words):
    pool, reason, dec = P.bucket(_R(row), bool(row["looked"]))
    assert dec == decision and words.lower() in reason.lower(), (pool, reason, dec)


# ---------------------------------------------------------------- CAPTCHA audit: a cached copy never clears a live one
def test_audit_never_clears_a_captcha_the_live_page_saw(ctx):
    """captcha_audit's --apply turned a 'false flag' into a form lead when the CACHED page looked clean - even when
    the LIVE page's own per-form verdict (inspect: 'form:' / 'page:' signals) or Wix's check after Send said
    otherwise (a widget JavaScript adds, a check after Send). Those stay CAPTCHA forms."""
    clean = "fp_cookie_banner.html"
    live = audit_firm(ctx, "Live Tick", "verified", "email", {
        "has_form": True, "inspected": True, "usable": False, "form_kind": "general", "captcha": True,
        "captcha_kind": ["browser", "recaptcha"], "captcha_signals": ["form:reCAPTCHA tick box in the form"]}, clean)
    wix = audit_firm(ctx, "Wix Check", "verified", "email", {
        "has_form": True, "inspected": True, "usable": False, "form_kind": "general", "captcha": True,
        "captcha_kind": ["human check"], "human_check": ["wix_forms"], "captcha_signals": ["Wix form verification"]},
        clean)
    old = audit_firm(ctx, "Old Label", "verified", "email", {
        "has_form": True, "inspected": True, "usable": False, "form_kind": "general", "captcha": True,
        "captcha_kind": ["recaptcha"], "captcha_signals": ["www.google.com/recaptcha/api.js"]}, clean)
    out = {it["id"]: it["verdict"] for it in AUD.scan(ctx, 50)["items"]}
    assert out[live] == "live_only" and out[wix] == "live_only"
    assert out[old] == "false_flag"                      # the old page-wide script list is still judged from HTML
    AUD.apply(ctx, AUD.scan(ctx, 50))
    assert ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (live,)) == "email"
    assert ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (wix,)) == "email"


# ---------------------------------------------------------------- hosted forms (links to the firm's own form)
@pytest.mark.parametrize("links,want", [
    ([("https://share.hsforms.com/1AbCdEf", "Contact us")], ["https://share.hsforms.com/1AbCdEf"]),
    ([("https://form.jotform.com/231234567890", "Send us a message")], ["https://form.jotform.com/231234567890"]),
    ([("https://acme.typeform.com/to/xYz12", "Get in touch")], ["https://acme.typeform.com/to/xYz12"]),
    ([("https://docs.google.com/forms/d/e/1FAIpQL/viewform", "Enquiry form")],
     ["https://docs.google.com/forms/d/e/1FAIpQL/viewform"]),
    ([("https://hobdays.web.lifesycle.co.uk/form/1t8YBR1Ghj", "Contact us")],
     ["https://hobdays.web.lifesycle.co.uk/form/1t8YBR1Ghj"]),
    ([("https://share.hsforms.com/1AbCdEf", "Book a valuation")], []),           # wrong purpose: never
    ([("https://form.jotform.com/231234567890", "Report a repair")], []),
    ([("https://acme.typeform.com/to/xYz12", "Apply for a job")], []),
    ([("https://share.hsforms.com/1AbCdEf", "Newsletter")], []),                  # words don't say contact
    ([("https://calendly.com/acme/meeting", "Contact us")], []),                 # booking tool: not a form host
    ([("https://acme.fixflo.com/issue", "Contact us")], []),                     # tenants' portal: never
    ([("https://www.rightmove.co.uk/estate-agents/agent/x/contact", "Contact us")], []),   # directory: never
])
def test_hosted_links_are_form_builder_contact_links_only(links, want):
    assert H.from_links(links) == want


def test_hosted_links_from_cached_html():
    html = ('<html><body><a href="https://share.hsforms.com/1AbC">Contact us</a>'
            '<a href="https://share.hsforms.com/2Val">Free valuation</a><a href="/about">About</a></body></html>')
    assert H.from_html(html, "https://acme.co.uk/contact") == ["https://share.hsforms.com/1AbC"]


def test_hosted_switch_is_off_as_built(ctx):
    assert H.on(ctx) is False
    assert P.enabled(ctx) is False and P.due(ctx) is False


# ---------------------------------------------------------------- the report: read-only, no web request
def _cache(ctx, url, html):
    ctx.fetcher._cache_path(url).write_text(json.dumps(
        {"url": url, "final_url": url, "status": 200, "text": html, "blocked": False, "error": None}))


def _add(ctx, key, status, channel, notes=None, reason=None, form_url=None, score=1.0):
    dom = f"{key}.co.uk"
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, form_url, form_notes, reject_reason, "
        "is_corporate, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,datetime('now'))",
        (f"{key.title()} Ltd", dom, f"https://{dom}/", "test", status, channel, score, form_url,
         json.dumps(notes) if notes is not None else None, reason))


PLAIN_CONTACT = ("<html><head><title>Contact us</title></head><body><h1>Contact us</h1><form action='/send' method='post'>"
                 "<input name='name'><input type='email' name='email'><textarea name='message'></textarea>"
                 "<button>Send</button></form></body></html>")
HOSTED_HOME = ("<html><body><h1>Oak Lettings</h1><p>Lettings and block management in Hackney.</p>"
               "<a href='https://share.hsforms.com/1OakForm'>Contact us</a></body></html>")


def test_report_counts_every_pool_and_reads_the_cache_only(ctx, monkeypatch):
    calls = []
    monkeypatch.setattr(ctx.fetcher, "get", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError))
    a = _add(ctx, "plainform", "rejected", None, reason=P.NO_CHANNEL)
    _cache(ctx, "https://plainform.co.uk/contact-us", PLAIN_CONTACT)
    b = _add(ctx, "oak", "verified", "email", {"has_form": False, "reason": "no general enquiry form found"})
    ctx.db.kv_set(f"refind:{b}", "2026-12-16")
    _cache(ctx, "https://oak.co.uk/", HOSTED_HOME)
    _add(ctx, "tick", "verified", "email", {"captcha": True, "captcha_kind": ["browser", "recaptcha"],
                                           "captcha_signals": ["form:reCAPTCHA tick box in the form"]})
    _add(ctx, "pecr", "rejected", None, reason="not confirmed corporate (PECR)")
    _add(ctx, "seg", "rejected", None, reason="no target segment fit (site doesn't show a target type)")
    before = [tuple(r) for r in ctx.db.all("SELECT id, status, channel, form_notes FROM firms")]
    out = P.report(ctx)
    assert "rejected: 3" in out and "verified/email: 2" in out, out
    assert "[recheck] no channel: no form seen (passed every other rule)" in out
    assert "[parked] real CAPTCHA / human check on the form" in out
    assert "[rules] targeting rule: no target segment fit" in out
    assert "recheck: usable static form now" in out and f"#{a} plainform.co.uk" in out
    assert "no-form (looked): link to its own hosted form" in out and "share.hsforms.com/1OakForm" in out
    assert not calls                                                      # no web request
    assert [tuple(r) for r in ctx.db.all("SELECT id, status, channel, form_notes FROM firms")] == before


# ---------------------------------------------------------------- the job: built OFF; what moves and what doesn't
def _no_browser():
    @contextmanager
    def make():
        yield None
    return make


class _Lim:
    """The real limits, with the two switches of this task turned on."""
    def __init__(self, real, hosted):
        self.real, self.hosted = real, hosted

    def get(self, *keys, default=None):
        if keys == ("forms", "parked_recheck"):
            return {"enabled": True, "per_run": 10, "per_day": 50, "budget_s": 240, "max_waiting": 20}
        if keys == ("forms", "follow_hosted_forms"):
            return self.hosted
        return self.real.get(*keys, default=default)

    def __getattr__(self, k):
        return getattr(self.real, k)


def _on(ctx, monkeypatch, hosted=False):
    monkeypatch.setattr(ctx, "limits", _Lim(ctx.limits, hosted))


FORM = {"has_form": True, "usable": True, "form_url": "https://x.co.uk/contact", "captcha": False,
        "captcha_type": "none", "fields": [], "pages": ["https://x.co.uk/contact"]}


def test_off_as_built_does_nothing(ctx):
    _add(ctx, "plainform", "rejected", None, reason=P.NO_CHANNEL)
    assert P.run(ctx, session_factory=_no_browser()) == {}


def test_moves_only_clean_forms_and_never_a_live_captcha(ctx, monkeypatch):
    _on(ctx, monkeypatch)
    nc = _add(ctx, "nochannel", "rejected", None, reason=P.NO_CHANNEL, score=5)
    old = _add(ctx, "oldlabel", "verified", "email", {"captcha": True, "captcha_kind": ["captcha"],
                                                     "captcha_signals": [], "inspected": True}, score=4)
    v3 = _add(ctx, "elsewhere", "verified", "email", {"captcha": True, "captcha_kind": ["captcha"],
                                                     "captcha_signals": [], "inspected": True}, score=3)
    live = _add(ctx, "livetick", "verified", "email", {"captcha": True, "captcha_kind": ["browser", "recaptcha"],
                                                      "captcha_signals": ["form:reCAPTCHA tick box in the form"]})
    answers = {
        "nochannel": {**FORM, "form_url": "https://nochannel.co.uk/contact"},
        "oldlabel": {**FORM, "form_url": "https://oldlabel.co.uk/contact"},
        # the live look finds no CAPTCHA on OUR form, but one runs on the page for another form: stays skipped
        "elsewhere": {**FORM, "form_url": "https://elsewhere.co.uk/contact",
                      "captcha_elsewhere": ["reCAPTCHA belongs to the newsletter form"]},
    }
    monkeypatch.setattr(P, "look_one", lambda c, s, cand, d: dict(answers[cand["row"]["domain"].split(".")[0]]))
    monkeypatch.setattr("leadbot.forms.relook.move_to_forms",
                        lambda c, row, merged: bool(c.db.execute(
                            "UPDATE firms SET channel='form', form_url=? WHERE id=?", (merged["form_url"], row["id"]))))
    res = P.run(ctx, session_factory=_no_browser())
    assert res["looked"] == 3 and res["moved"] == 2, res
    assert ctx.db.one("SELECT status, reject_reason FROM firms WHERE id=?", (nc,))["status"] == "found"
    assert ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (old,)) == "form"
    assert ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (v3,)) == "email"
    assert ctx.db.scalar("SELECT channel FROM firms WHERE id=?", (live,)) == "email"     # never even looked at
    assert ctx.db.kv_get(P.KEY + str(live)) is None
    assert P.run(ctx, session_factory=_no_browser()) == {"looked": 0}                     # once per firm
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type=?", (P.EVENT_MOVED,)) == 2
    u = P.undo(ctx, apply=True)
    assert u["restored"] >= 1
    assert ctx.db.one("SELECT status, reject_reason FROM firms WHERE id=?", (nc,))["status"] == "rejected"


def test_sample_is_read_only(ctx, monkeypatch):
    nc = _add(ctx, "nochannel", "rejected", None, reason=P.NO_CHANNEL)
    monkeypatch.setattr(P, "look_one", lambda c, s, cand, d: dict(FORM))
    res = P.run(ctx, apply=False, limit=5, session_factory=_no_browser())
    assert res["looked"] == 1 and res["verdicts"] == {"form": 1}
    assert ctx.db.one("SELECT status FROM firms WHERE id=?", (nc,))["status"] == "rejected"
    assert ctx.db.kv_get(P.KEY + str(nc)) is None and not ctx.db.one(
        "SELECT 1 FROM events WHERE type IN (?, ?)", (P.EVENT_LOOK, P.EVENT_MOVED))


# ---------------------------------------------------------------- the real finder follows a hosted form link (switch)
def _firm_row(ctx, site_url):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate) "
                        "VALUES (?,?,?,?,?,?,?,1)", ("Hosted Ltd", "127.0.0.1", f"{site_url}/supply_hosted_home.html",
                                                    "test", "verified", "email", 1.0))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


@pytest.mark.parametrize("switch", [False, True])
def test_inspect_follows_a_hosted_contact_form_only_when_switched_on(fctx, site, browser, monkeypatch,  # noqa: F811
                                                                       switch):
    """The firm's own page has no form, only 'Contact us' -> its form on a form-builder's host (here: the same test
    server under another host name). Switched off (as built): 'no form', as before. On: that form is found and
    judged like any other (a general enquiry form, no CAPTCHA)."""
    from leadbot.forms import browser as B
    from leadbot.forms.inspect import inspect_page
    monkeypatch.setattr(H, "HOSTED", __import__("re").compile(r"^localhost/supply_hosted_form"))
    monkeypatch.setattr(H, "on", lambda c: switch)
    monkeypatch.setattr(fctx.fetcher, "allowed", lambda u: True)
    row = _firm_row(fctx, site)
    page = B.new_page(browser)
    try:
        notes, _form, _ = inspect_page(fctx, row, page, None)
    finally:
        B.close_page(page)
    if not switch:
        assert not notes.get("has_form"), notes
    else:
        assert notes.get("has_form") and notes.get("hosted_form") and not notes.get("captcha"), notes
        assert "localhost" in notes["form_url"] and notes["form_url"].endswith("/supply_hosted_form.html")
    assert not Handler.posts                                                     # nothing typed or sent


# ---------------------------------------------------------------- a spam trap is not a question (honeypot mislabel)
@pytest.mark.parametrize("extra,protected", [
    ("<p style='display:none'><label>Are you human? Leave this field blank</label><input name='hp'></p>", False),
    ("<div class='hp-field'><label>Are you a robot?</label><input name='x' tabindex='-1'></div>", False),
    ("<div class='gform_validation_container'><label>Are you human?</label><input name='input_9'></div>", False),
    ("<label>Are you human? Type yes</label><input name='human' required>", True),       # a real question: skipped
    ("<label>What is 3 + 4?</label><input name='sum' required>", True),
    ("<label>I am not a robot</label><input type='checkbox' name='nr' required>", True),
])
def test_a_honeypot_label_is_not_a_captcha_question(extra, protected):
    from bs4 import BeautifulSoup
    from leadbot.forms import captcha as CAP
    html = ("<html><body><form id='c' action='/c'><input name='name'><input type='email' name='email'>"
            f"<textarea name='message'></textarea>{extra}<button>Send</button></form></body></html>")
    soup = BeautifulSoup(html, "lxml")
    assert CAP.classify(soup, soup.find("form"), {"acme.co.uk"}, "https://acme.co.uk/contact")["protected"] is protected
