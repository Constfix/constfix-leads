"""Fact quality (no regulatory / boilerplate openers), estate-agency platform widgets (prefer email), and check speed
(fewer pages, no browser for plain forms, several firms at once)."""
import json
import sys
import threading
import time

import httpx
import pytest

from leadbot import main as M
from leadbot.checker import check_firm, rules
from leadbot.checker.site import SitePage, crawl
from leadbot.http import PoliteFetcher
from tests.test_checker import ABOUT, ACME, CH_ACME, CONTACT, HOME, add_firm, firm, web  # noqa: F401

BOILERPLATE = [
    "Gardiner Resi Ltd is covered by the Propertymark Client Money Protection scheme for all 300 landlords.",
    "We are members of the Property Redress Scheme and ARLA Propertymark since 2010.",
    "We are a member of The Property Ombudsman and follow their code of practice for 20 years.",
    "Our client money is protected by the Client Money Protection scheme run by safeagent since 2015.",
    "We are registered with the ICO under the Data Protection Act 2018 for our 500 landlords.",
    "Registered office: 10 Mare Street, London E8 1AA, registered in England No. 08123456.",
    "Acme Lettings Ltd is registered in England and Wales, company number 08123456, since 2001.",
    "All rights reserved by Acme Lettings Limited 2024 and all 40 branches.",
    "Our complaints procedure is available on request for all 300 tenants and landlords.",
    "Tenant fees: holding deposit of one week's rent applies to all 200 homes we let.",
    "We hold professional indemnity insurance with Hiscox for all 150 blocks we manage.",
    "Our deposits are protected by the Tenancy Deposit Scheme for all 400 tenancies since 2007.",
    "We are accredited by NALS and UKALA and have been trading for 25 years.",
    "We are regulated by RICS and have managed blocks in Hackney since 1998.",
    "We use cookies to give our 2,000 visitors the best experience since 2019.",
    "Acme is authorised and regulated by the FCA for 30 years of property lending.",
    "Website design by Pixel Ltd for our 12 London branches since 2020.",
    "We are a member of the PRS and TPO redress schemes covering 90 blocks.",
]
GOOD = [
    "We manage over 200 blocks across North London.",
    "Founded in 1998, we now manage 140 blocks across Hackney, Islington and Haringey.",
    "We look after 1,200 homes for 300 landlords in Croydon and Sutton.",
    "We have been managing residential developments in Kent since 1985.",
    "Our portfolio includes 60 HMOs and student homes across East London.",
    "We specialise in block management for 80 developments in South West London.",
    "We have let and managed homes in Ealing and Acton for over 25 years.",
]


def _page(text, kind="about"):
    return SitePage(url="https://a.co.uk/about", kind=kind, text=text, blocks=[text])


@pytest.mark.parametrize("s", BOILERPLATE)
def test_boilerplate_is_never_a_fact(s):
    assert rules.pick_facts([_page(s)], ["Hackney", "Croydon"]) == []
    assert rules.bad_fact(s)


@pytest.mark.parametrize("s", GOOD)
def test_good_facts_are_kept(s):
    assert rules.pick_facts([_page(s)], ["Hackney", "Croydon"]) != [] and not rules.bad_fact(s)


def test_good_fact_beats_boilerplate_on_the_same_page():
    text = " ".join(BOILERPLATE[:5] + [GOOD[1]])
    assert rules.pick_facts([_page(text)], ["Hackney"])[0][0] == GOOD[1]


def test_llm_boilerplate_fact_is_refused(ctx, web):
    class FakeLLM:
        available = True

        def json(self, system, user, **kw):
            assert "client money protection" in system.lower()          # the prompt says so too
            return {"fact": "Acme Block Management is covered by the Propertymark Client Money Protection scheme",
                    "quote": "Founded in 1998, we now manage 140 blocks across Hackney, Islington and Haringey.",
                    "url": "https://acmeblocks.co.uk/"}
    ctx.llm = FakeLLM()
    web["ch"]["08123456"] = CH_ACME
    web["sites"]["acmeblocks.co.uk"] = ACME
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    assert "Client Money" not in firm(ctx, fid)["fact_text"]                # fell back to the site's own sentence
    assert "140 blocks" in firm(ctx, fid)["fact_text"]


# ---------------------------------------------------------------- estate-agency platform widgets
REAPIT_CONTACT = """<html><head><script src="https://cdn.reapit.net/forms.js"></script></head><body>
<h2>Contact us</h2><p>Email <a href="mailto:info@platformagents.co.uk">info@platformagents.co.uk</a></p>
<form action="/reapit/enquiry" class="reapit-form"><select name="department"><option>Sales</option><option>Lettings
</option></select><input name="name"><textarea name="message"></textarea><button>Send</button></form></body></html>"""


def test_platform_widget_prefers_email(ctx, web):
    web["ch"]["08123456"] = CH_ACME
    home = HOME.replace("acmeblocks", "platformagents")
    web["sites"]["platformagents.co.uk"] = {"/": home, "/about-us": ABOUT, "/contact-us": REAPIT_CONTACT}
    fid = add_firm(ctx, "Acme Block Management", "platformagents.co.uk")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    notes = json.loads(f["form_notes"])
    assert notes["platform_widget"] is True and notes["platform"] == "reapit" and f["channel"] == "email"
    # no email on the site: the (CAPTCHA-free) widget is still used
    no_mail = REAPIT_CONTACT.split("<p>Email")[0] + "<form" + REAPIT_CONTACT.split("<form", 1)[1]
    web["sites"]["platformagents2.co.uk"] = {"/": home, "/about-us": ABOUT, "/contact-us": no_mail}
    fid2 = add_firm(ctx, "Acme Block Management", "platformagents2.co.uk")
    assert check_firm(ctx, fid2) == "verified" and firm(ctx, fid2)["channel"] == "form"


def test_plain_site_is_not_a_platform(ctx, web):
    web["ch"]["08123456"] = CH_ACME
    web["sites"]["acmeblocks.co.uk"] = ACME
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified"
    notes = json.loads(firm(ctx, fid)["form_notes"])
    assert not notes.get("platform_widget") and firm(ctx, fid)["channel"] == "form"


# ---------------------------------------------------------------- speed
def _site_fetcher(pages, log, delay=0.0, latency=0.0):
    def handler(req):
        log.append(str(req.url))
        if latency:
            time.sleep(latency)
        if req.url.path == "/robots.txt":
            return httpx.Response(404, text="")
        p = pages.get(req.url.path)
        return httpx.Response(200, html=p) if p else httpx.Response(404, text="no")
    return PoliteFetcher(__import__("pathlib").Path(f"/tmp/cf-speed-{id(log)}"), per_host_delay=delay, cache_days=0,
                         client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))


def test_typical_site_needs_few_pages():
    log = []
    many = HOME.replace("<nav>", "<nav><a href='/about/team'>Team</a><a href='/our-story'>Our story</a>"
                                 "<a href='/get-in-touch'>Get in touch</a>")
    pages = {"/": many, "/about-us": ABOUT, "/contact-us": CONTACT, "/about/team": ABOUT, "/our-story": ABOUT,
             "/get-in-touch": CONTACT}
    site = crawl(_site_fetcher(pages, log), "https://acmeblocks.co.uk/", "acmeblocks.co.uk")
    page_fetches = [u for u in log if not u.endswith("/robots.txt")]
    assert site.form_url and len(page_fetches) <= 4, page_fetches      # home + 1 contact (form found) + 2 about


def test_check_lane_runs_firms_side_by_side(ctx, web, monkeypatch):
    """4 workers: 8 firms on 8 different sites take well under half the time of one at a time."""
    web["ch"]["08123456"] = CH_ACME
    calls = []
    orig = web["handler"] if "handler" in web else None
    for i in range(16):
        dom = f"acme{i}.co.uk"
        web["sites"][dom] = {k: v.replace("acmeblocks.co.uk", dom) for k, v in ACME.items()}
    real = ctx.fetcher.client._transport.handler

    def slow(req):
        time.sleep(0.15)
        return real(req)
    ctx.fetcher.client._transport.handler = slow
    ids = [add_firm(ctx, "Acme Block Management", f"acme{i}.co.uk") for i in range(16)]
    ctx.db.execute(f"UPDATE firms SET status='found' WHERE id IN ({','.join('?' * 16)})", ids)
    t = time.monotonic()
    M.job_check(ctx, workers=1)
    serial = time.monotonic() - t
    done = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('verified','rejected')")
    assert done == 16
    # same again, side by side (new sites so the page cache doesn't help)
    for i in range(16, 32):
        dom = f"acme{i}.co.uk"
        web["sites"][dom] = {k: v.replace("acmeblocks.co.uk", dom) for k, v in ACME.items()}
    ids2 = [add_firm(ctx, "Acme Block Management", f"acme{i}.co.uk") for i in range(16, 32)]
    t = time.monotonic()
    M.job_check(ctx, workers=4)
    parallel = time.monotonic() - t
    st = [r["status"] for r in ctx.db.all(f"SELECT status FROM firms WHERE id IN ({','.join('?' * 16)})", ids2)]
    assert st.count("found") == 0 and st.count("checking") == 0
    assert parallel < serial / 2.2, (serial, parallel)
