"""Still-alive check (agent 6, Ray 16 Dec 02:18): no dead or forgotten companies, no non-English sites."""
import json
from datetime import date, datetime

import pytest

from leadbot.checker import activity as A
from leadbot.checker import apis, check_firm
from leadbot.checker.site import Site, SitePage
from tests.test_checker import ACME, CH_ACME, add_firm, firm, web  # noqa: F401

TODAY = date(2026, 12, 16)


def site(*texts, kind="home", portals=None):
    s = Site(domain="x.co.uk")
    for i, t in enumerate(texts):
        s.pages.append(SitePage(url=f"https://x.co.uk/{i}", kind=kind if i == 0 else "about", text=t, blocks=[t]))
    s.portals = portals or {}
    return s


ENGLISH = ("We are an independent letting and property management agent in Hackney. Our team looks after landlords "
           "and tenants across East London, from finding the right tenant to managing repairs and service charges. "
           "Contact us today to talk about your property and how we can help you. ") * 3


# ---------------------------------------------------------------- Companies House
@pytest.mark.parametrize("raw,why", [
    ({"company_status_detail": "active-proposal-to-strike-off"}, "proposal to strike"),
    ({"has_insolvency_history": True}, "insolvency"),
    ({"accounts": {"overdue": True}}, "accounts overdue"),
    ({"confirmation_statement": {"overdue": True}}, "confirmation statement overdue"),
    ({"date_of_creation": "2019-03-01", "accounts": {"last_accounts": {"type": "dormant"}}}, "dormant"),
])
def test_companies_house_drops(raw, why):
    drop, signs, _ = A.ch_signals(raw, TODAY)
    assert drop and why in drop and not signs


def test_companies_house_signs_of_life():
    drop, signs, _ = A.ch_signals({"date_of_creation": "2025-11-01",
                                   "accounts": {"last_accounts": {"type": "dormant"}}}, TODAY)
    assert drop is None and signs == ["new company (formed Nov 2025)"]          # young + dormant: not dropped
    drop, signs, _ = A.ch_signals({"date_of_creation": "2010-01-01",
                                   "confirmation_statement": {"last_made_up_to": "2026-06-30", "overdue": False},
                                   "accounts": {"overdue": False}}, TODAY)
    assert drop is None and signs == ["filed at Companies House (Jun 2026)"]
    assert A.ch_signals(None, TODAY) == (None, [], {})


# ---------------------------------------------------------------- the website
def test_years_from_copyright_and_dated_content():
    assert A.years("© 2019 - 2021 Acme Lettings Ltd", 2026) == (2021, None)
    assert A.years("Copyright 2018. News: 12 March 2025 - we moved office. Posted 2026-11-02", 2026) == (2018, 2026)
    assert A.years("Copyright © 2031 Acme", 2026) == (None, None)               # future years are ignored
    assert A.years("Established 1998. Viewings 03/10/2024", 2026) == (None, 2024)


@pytest.mark.parametrize("text", [
    "Just another WordPress site. Hello world!",
    "Contact us. Online enquiries are not available yet. No message has been sent. Please use the email link.",
    "Our contact form is currently disabled, please call us.",
    "Lorem ipsum dolor sit amet. About us. Lorem ipsum again.",
])
def test_placeholder_sites_are_dropped(text):
    assert A.placeholder(site(text + " " + ENGLISH))


def test_real_sites_are_not_placeholders():
    assert A.placeholder(site(ENGLISH)) is None
    assert A.placeholder(site(ENGLISH * 4 + " New homes coming soon to Hackney.")) is None   # not 'website coming soon'
    assert A.placeholder(site("Website coming soon. Call 020 7123 4567.")) is not None        # thin home page
    long_with_one = ENGLISH * 6 + " Lorem ipsum dolor sit amet."                             # one leftover block
    assert A.placeholder(site(long_with_one)) is None


def test_language():
    russian = ("Свяжитесь с нами. Напишите или позвоните, чтобы обсудить ваш объект в Лондоне. Мы управляем "
               "недвижимостью и помогаем владельцам. ") * 6
    assert A.language(site(russian)).startswith(A.NOT_ENGLISH) and "Cyrillic" in A.language(site(russian))
    polish = ("Jesteśmy firmą zarządzającą nieruchomościami w Londynie. Oferujemy usługi dla właścicieli oraz "
              "najemców, w tym naprawy i obsługę mieszkań. Zapraszamy do kontaktu z nami w sprawie wynajmu i "
              "zarządzania. ") * 7
    assert A.language(site(polish)).startswith(A.NOT_ENGLISH)
    assert A.language(site(ENGLISH)) is None
    assert A.language(site(ENGLISH + " Мы говорим по-русски.")) is None        # mostly English: fine


# ---------------------------------------------------------------- the verdict
class Ctx:
    def __init__(self, ctx, raw=None, err=False):
        self.db, self.settings, self.now = ctx.db, ctx.settings, lambda: datetime(2026, 12, 16, 3, 0)
        self._raw, self._err = raw, err


@pytest.fixture
def ch(monkeypatch):
    state = {"raw": None, "err": False}

    def fake(ctx, number):
        if state["err"]:
            raise apis.APIError("Companies House HTTP 503")
        return state["raw"]
    monkeypatch.setattr(apis, "ch_profile_raw", fake)
    return state


def test_stale_site_with_no_sign_of_life_is_dropped(ctx, ch):
    c = Ctx(ctx)
    c.settings.companies_house_key = "k"
    f = {"id": 1}
    v = A.verdict(c, f, site("© 2019 Acme Lettings Ltd. " + ENGLISH), "08123456")
    assert v.drop and v.reason.startswith(A.INACTIVE) and "2019" in v.reason


def test_stale_site_with_a_recent_filing_is_only_ranked_low(ctx, ch):
    c = Ctx(ctx)
    c.settings.companies_house_key = "k"
    ch["raw"] = {"date_of_creation": "2008-01-01", "confirmation_statement": {"last_made_up_to": "2026-09-01"}}
    v = A.verdict(c, {"id": 1}, site("© 2019 Acme Lettings Ltd. " + ENGLISH), "08123456")
    assert not v.drop and v.factor == 0.6 and "filed at Companies House" in v.reason


def test_two_years_old_ranks_a_little_lower_and_current_sites_pass(ctx, ch):
    c = Ctx(ctx)
    c.settings.companies_house_key = None
    assert A.verdict(c, {"id": 1}, site("© 2024 Acme. " + ENGLISH), None).factor == 0.8
    v = A.verdict(c, {"id": 1}, site("© 2026 Acme. " + ENGLISH), None)
    assert not v.drop and v.factor == 1.0
    v = A.verdict(c, {"id": 1}, site(ENGLISH), None)                       # no dates at all: no judgement
    assert not v.drop and v.factor == 1.0


def test_portal_team_and_news_are_signs_of_life(ctx, ch):
    c = Ctx(ctx)
    c.settings.companies_house_key = None
    v = A.verdict(c, {"id": 1}, site("© 2018 Acme. " + ENGLISH, portals={"fixflo": "https://acme.fixflo.com"}), None)
    assert not v.drop and "Fixflo repair portal" in v.signs[0]
    v = A.verdict(c, {"id": 1}, site("© 2018. Jane Smith, Director. " + ENGLISH), None)
    assert not v.drop and v.signs == ["names its current team"]
    v = A.verdict(c, {"id": 1}, site("© 2018. News 2 November 2026: new office. " + ENGLISH), None)
    assert not v.drop and v.signs == ["dated news or listings from 2026"]


def test_companies_house_down_never_rejects(ctx, ch):
    c = Ctx(ctx)
    c.settings.companies_house_key = "k"
    ch["err"] = True
    v = A.verdict(c, {"id": 1}, site("© 2026 Acme. " + ENGLISH), "08123456")
    assert not v.drop


def test_switch_off(ctx, ch, monkeypatch):
    from leadbot.checker import fixflags
    monkeypatch.setitem(fixflags.ON, "activity", False)
    assert not A.verdict(Ctx(ctx), {"id": 1}, site("Just another WordPress site"), None).drop


# ---------------------------------------------------------------- in the checker
def test_checker_drops_a_company_with_overdue_accounts(ctx, web):
    web["sites"]["acmeblocks.co.uk"] = ACME
    web["ch"]["08123456"] = {**CH_ACME, "accounts": {"overdue": True}}
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    f = firm(ctx, fid)
    assert f["reject_reason"] == "looks inactive: accounts overdue at Companies House"


def test_checker_keeps_a_healthy_company(ctx, web):
    web["sites"]["acmeblocks.co.uk"] = ACME
    web["ch"]["08123456"] = {**CH_ACME, "date_of_creation": "2004-05-01",
                             "confirmation_statement": {"last_made_up_to": "2026-05-01", "overdue": False}}
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified", firm(ctx, fid)["reject_reason"]
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=?", (fid,)))
    assert "filed at Companies House" in " ".join(ev["activity"]["signs"])


def test_checker_drops_a_site_not_in_english(ctx, web):
    russian = ("<p>Свяжитесь с нами. Напишите или позвоните, чтобы обсудить ваш объект в Лондоне. Мы управляем "
               "недвижимостью и помогаем владельцам квартир.</p>") * 6
    web["sites"]["mlprop.co.uk"] = {k: v.replace("<h1>Block management for leaseholders</h1>", russian)
                                    for k, v in ACME.items()}
    fid = add_firm(ctx, "M-L Property", "mlprop.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"].startswith(A.NOT_ENGLISH)


# ---------------------------------------------------------------- the sweep
def _verified(ctx, name, domain, company_no="08123456", score=0.8):
    fid = add_firm(ctx, name, domain)
    ctx.db.execute("UPDATE firms SET status='verified', company_no=?, score=?, channel='form' WHERE id=?",
                   (company_no, score, fid))
    return fid


def test_sweep_drops_dead_firms_never_touches_contacted_ones_and_runs_once(ctx, web):
    web["sites"]["acmeblocks.co.uk"] = ACME
    web["sites"]["acmesent.co.uk"] = ACME
    web["sites"]["stale.co.uk"] = {k: v.replace("</footer>", "<p>© 2019</p></footer>") for k, v in ACME.items()}
    web["ch"]["08123456"] = {**CH_ACME, "accounts": {"overdue": True}}
    web["ch"]["08999999"] = {**CH_ACME, "company_number": "08999999",
                             "confirmation_statement": {"last_made_up_to": "2026-10-01"}}
    dead = _verified(ctx, "Acme Block Management", "acmeblocks.co.uk")
    sent = _verified(ctx, "Acme Sent", "acmesent.co.uk")
    ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, status, body) VALUES (?, 'form', 'first', 'sent', 'x')",
                   (sent,))
    stale = _verified(ctx, "Stale Lettings", "stale.co.uk", company_no="08999999")
    dry = A.sweep(ctx, apply=False)
    assert dry["dropped"] == 1 and dry["ranked_low"] == 1 and firm(ctx, dead)["status"] == "verified"
    res = A.sweep(ctx, apply=True)
    assert res["looked"] == 2 and res["dropped"] == 1 and res["ranked_low"] == 1
    assert firm(ctx, dead)["status"] == "rejected" and firm(ctx, dead)["reject_reason"].startswith(A.INACTIVE)
    assert firm(ctx, sent)["status"] == "verified"                       # contacted: never touched
    assert firm(ctx, stale)["status"] == "verified" and firm(ctx, stale)["score"] == pytest.approx(0.48)
    assert A.sweep(ctx, apply=True) is None                              # this version is done
    since = "2000-01-01 00:00:00"
    line = A.report_line(ctx, since)
    assert line.startswith("🪦 Dropped as inactive or not a fit today: 1") and "accounts overdue" in line
    rep = A.report(ctx)
    assert "Sweep of verified firms nobody has contacted: finished" in rep


# ---------------------------------------------------------------- diagnostics + dashboard
def test_diagnostics_allow_the_report_only():
    from deploy.updater import core
    ok = core.parse_request("leadbot checker.activity --report\n")
    assert ok and ok[0].kind == "module"
    with pytest.raises(Exception):
        core.parse_request("leadbot checker.activity --apply\n")


def test_dashboard_shows_inactive_today(ctx):
    from datetime import timezone
    from leadbot.webapp import data
    ctx.db.log_event("rejected", None, "checker", {"reason": "looks inactive: accounts overdue at Companies House"})
    ctx.db.log_event("rejected", None, "checker", {"reason": "site isn't in English (mostly Cyrillic script)"})
    ctx.db.log_event("rejected", None, "checker", {"reason": "outside area"})
    q = data.lead_quality(ctx.db.conn, None, datetime.now(timezone.utc), False)
    assert q["inactive_today"]["n"] == 2
    assert {x["reason"] for x in q["inactive_today"]["top"]} == {"accounts overdue at Companies House",
                                                                  "not in English"}
