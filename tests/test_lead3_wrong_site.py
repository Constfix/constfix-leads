"""LEAD3 16 Dec (research R2 round 3, rules R6 / R7): wrong websites the finder guessed.

Live audit: #1859 FALCON ESTATES (AYLESBURY) LTD -> falcontaxis.co.uk (a taxi firm at the same registered office) and
#2941 SOUTH DOWNS REAL ESTATE LIMITED -> nyetimber.com (a wine estate), both proved only by 'registered postcode +
name'; #2955 R S FIRE PROTECTION UK LTD -> rsfireprotectioncouk.kinsta.cloud (a hosting staging copy).
R6: a postcode-only proof is held when the domain carries a word the company name doesn't explain (with the firm's
own name word in the domain: only another business's word); the company number on the site still proves it.
R7: a hosting platform / staging address is never a firm's website. Existing rows: a one-off sweep, no web request.
Names below are live firms (diag lead3-r-6) unless marked."""
import hashlib
import json

import httpx
import pytest

from leadbot.finder import guess, wrong_site
from leadbot.finder.store import Store, site_blocked, staging_host
from tests.test_finder_supply import mock, page


@pytest.mark.parametrize("domain,name,word", [
    ("falcontaxis.co.uk", "FALCON ESTATES (AYLESBURY) LTD.", "taxis"),
    ("nyetimber.com", "SOUTH DOWNS REAL ESTATE LIMITED", "nyetimber"),
    ("ellistransport.co.uk", "STAR LANE PROPERTY MANAGEMENT LTD", "ellistransport"),
    ("zedwellhotels.com", "ZEDWELL GREENWICH LTD", "hotels"),
])
def test_r6_flags_another_business_at_the_same_address(domain, name, word):
    assert word in guess.r6_words(domain, name)


@pytest.mark.parametrize("domain,name", [
    ("fernbuildingsurveyors.com", "FERN BUILDING SURVEYORS LIMITED"), ("rise4.co.uk", "RISE4 LTD"),
    ("m1llionestates.com", "M1LLION ESTATES LIMITED"), ("amashouseshares.com", "AMAS HMOS LTD."),
    ("grantmillswood.com", "GRANT & PARTNERS LIMITED"), ("smartlinkestates.com", "SLE MANAGEMENT LTD"),
    ("wixamsholidaylets.com", "WIXAMS HOLIDAYS LETS LTD"), ("neildouglas.co.uk", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED"),
    ("ndbm.co.uk", "NEIL DOUGLAS BLOCK MANAGEMENT LIMITED"),                       # (made-up: initials)
    ("falconestates.co.uk", "FALCON ESTATES (AYLESBURY) LTD."), ("unit3dpropertypartners.com", "UNIT3D PROPERTY PARTNERS LTD"),
])
def test_r6_leaves_the_firms_own_domains_alone(domain, name):
    assert guess.r6_words(domain, name) == []


def test_r6_only_for_postcode_type_proofs():
    assert guess.r6_hold("postcode", "falcontaxis.co.uk", "FALCON ESTATES (AYLESBURY) LTD") == ["taxis"]
    assert guess.r6_hold("officer_postcode", "nyetimber.com", "SOUTH DOWNS REAL ESTATE LIMITED")
    assert guess.r6_hold("company_no", "falcontaxis.co.uk", "FALCON ESTATES (AYLESBURY) LTD") == []


def test_r7_staging_and_platform_hosts():
    for d in ("rsfireprotectioncouk.kinsta.cloud", "guileless-biscuit-9c1b24.netlify.app", "acme.wpengine.com",
              "staging.acmeblocks.co.uk", "dev.acmeblocks.co.uk", "acme-lettings.vercel.app", "acme.pages.dev"):
        assert staging_host(d) and site_blocked(d), d
    for d in ("acmeblocks.co.uk", "test.co.uk", "devonlettings.co.uk", "lettings.acme.co.uk", "developments.co.uk"):
        assert not staging_host(d), d


def test_store_never_adds_a_staging_address(ctx):
    s = Store(ctx)
    assert s.add(name="R S FIRE PROTECTION UK LTD", website="https://rsfireprotectioncouk.kinsta.cloud/",
                 source="ch_bulk") is None                                            # old: added
    assert s.add(name="R S FIRE PROTECTION UK LTD", website="https://rsfireprotection.co.uk/", source="ch_bulk")


def _redirecting_web(extra_html=""):
    taxis = page("<h1>Falcon Taxis Aylesbury</h1><p>Falcon Estates (Aylesbury) Ltd, 1 Market Square, Aylesbury "
                 "HP20 1TN</p>" + extra_html)

    def handler(req):
        host = req.url.host
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if host in ("falconestatesaylesbury.co.uk", "www.falconestatesaylesbury.co.uk"):  # its first candidate
            return httpx.Response(301, headers={"Location": "https://falcontaxis.co.uk/"})
        if host == "falcontaxis.co.uk":
            return httpx.Response(200, html=taxis)
        return httpx.Response(404)
    return handler


def test_guess_holds_a_postcode_proof_on_another_business_site(ctx, monkeypatch):
    from leadbot.http import USER_AGENT
    monkeypatch.setattr(guess, "resolves", lambda h: h.endswith("falconestatesaylesbury.co.uk"))
    mock(ctx, _redirecting_web())
    trace = []
    g = guess.guess(ctx.fetcher.client, USER_AGENT, "FALCON ESTATES (AYLESBURY) LTD", "09999999", "HP20 1TN",
                    trace=trace)
    assert g.site is None                                                  # old: https://falcontaxis.co.uk/
    assert any("(R6)" in str(t.get("result")) for t in trace)
    mock(ctx, _redirecting_web("<p>Company No. 09999999</p>"))              # the number on the site: it is theirs
    g = guess.guess(ctx.fetcher.client, USER_AGENT, "FALCON ESTATES (AYLESBURY) LTD", "09999999", "HP20 1TN")
    assert g.site == "https://falcontaxis.co.uk/" and g.proof == "company_no"


# ---------------------------------------------------------------- the one-off sweep over existing rows
def _firm(ctx, name, domain, status="verified", channel="email", source="ch_bulk", company_no="01234567"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, company_no) "
                         "VALUES (?,?,?,?,?,?,?)", (name, domain, f"https://{domain}/", source, status, channel,
                                                    company_no))


def _cache(ctx, url, html):
    d = ctx.settings.cache_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / (hashlib.sha256(url.encode()).hexdigest() + ".json")).write_text(
        json.dumps({"url": url, "final_url": url, "status": 200, "text": html}))


def test_sweep_rejects_the_three_named_firms_once_and_keeps_proved_ones(ctx):
    falcon = _firm(ctx, "FALCON ESTATES (AYLESBURY) LTD.", "falcontaxis.co.uk", company_no="05360001")
    nyet = _firm(ctx, "SOUTH DOWNS REAL ESTATE LIMITED", "nyetimber.com", company_no="05360623")
    rsf = _firm(ctx, "R S FIRE PROTECTION UK LTD", "rsfireprotectioncouk.kinsta.cloud", "contacted", "form",
                company_no="11111111")
    ok = _firm(ctx, "FERN BUILDING SURVEYORS LIMITED", "fernbuildingsurveyors.com", company_no="22222222")
    proved = _firm(ctx, "NEIL WISE (LETTINGS) LTD", "ensumbrown.com", company_no="03333333")
    _cache(ctx, "https://ensumbrown.com/contact-us", page("<p>Neil Wise (Lettings) Ltd, company number 3333333</p>"))
    listed = _firm(ctx, "STAR LANE PROPERTY MANAGEMENT LTD", "ellistransport.co.uk", source="directory:tpo")
    replied = _firm(ctx, "ZEDWELL GREENWICH LTD", "zedwellhotels.com", "contacted", "form", company_no="44444444")
    ctx.db.execute("INSERT INTO replies(firm_id, mailbox, category, received_at) VALUES (?, 'sales', 'interested', "
                   "datetime('now'))", (replied,))
    text = "\n".join(wrong_site.report_lines(ctx.db, ctx.settings.cache_dir))        # read-only first
    assert "3 firm(s) would be rejected" in text and f"#{rsf} R7" in text
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='rejected'") == 0
    res = wrong_site.sweep(ctx)
    assert (res["rejected"], res["R6"], res["R7"]) == (3, 2, 1)
    st = {r["id"]: (r["status"], r["reject_reason"]) for r in ctx.db.all("SELECT * FROM firms")}
    assert st[falcon][0] == st[nyet][0] == st[rsf][0] == "rejected"
    assert "'taxis' in the domain" in st[falcon][1] and "(R7)" in st[rsf][1]
    assert st[ok][0] == st[proved][0] == "verified"                       # own domain / company number on its page
    assert st[listed][0] == "verified"                                    # a directory gave that site, not a guess
    assert st[replied][0] == "contacted"                                  # replied: never touched
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='wrong_site' AND firm_id=?", (rsf,)))
    assert ev["rule"] == "R7" and ev["was"] == "contacted"
    from leadbot.checker.gate import send_gate
    assert not send_gate(ctx, rsf, "form", "rotation")[0]                  # the 29 Dec rotation form never goes
    assert wrong_site.sweep(ctx) is None                                  # once per rules version


def test_sweep_job_and_report_allowlisted():
    from deploy.updater import core
    from leadbot import main
    assert core.parse_request("leadbot finder.wrong_site --report")
    assert hasattr(main, "job_wrong_site_sweep")
