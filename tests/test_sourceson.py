"""SOURCES-ON 17 Dec (Ray 14:26 UK: "switch on" the new firm sources; 14:28 UK "approve" to the subcontract text).

- Property Redress Scheme ON (tunables v23): the call its own agent-finder page makes (probe diag prs4),
  GetMemberByAPI?companyName=&postcode={q}%20&status=&page={page}, walked by postcode district - the API's postcode
  filter matches anywhere in the postcode, so the district goes with a trailing space ('SE1 ' = SE1 only). 10 members
  a page, a short page is the last; a district cut off by the run's call limit goes on from its next page next run.
  Kept: name, postcode, the register's id, the Companies House number; never people, addresses, emails or phones; a
  sole trader whose 'company name' is the person's own name is skipped.
- CQC care homes ON (tunables v23); independent schools + academies ON, subcontract lane ON (limits).
Offline: a fake fetcher (no network, no httpx MockTransport)."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
import yaml
from pathlib import Path

from leadbot.finder import guess, member_search as MS
from leadbot.finder.guess import Guess
from leadbot.finder.store import Store
from leadbot.http import Page

PROBE_CALL = "https://www.portal.propertyredress.co.uk/propertyagent/GetMemberByAPI?companyName=&postcode=&status=&page=1"


def prs(i, company, pc, co=None, first="Zebedee", last="Example"):
    """One record the way the PRS API answers (fake values; the person fields are there and must never be kept)."""
    return {"fdId": i, "fdOrganisationType": 0, "fdCompanyName": company, "fdTitle": "Mrs.", "fdFirstName": first,
            "fdLastName": last, "fdCorrespondanceAddressLine1": "1 Example Road", "fdCorrespondanceAddressLine2": None,
            "fdPostCode": pc, "fdTelephoneNo": "020 7946 0001", "fdEmail": f"{first.lower()}@example.com",
            "fdRegisteredCoNo": co, "fdDisplayAddress": "1 Example Road", "TradingName": None,
            "MemberStatus": "Active", "fdIsPastMember": False, "PageSize": 0}


class FakeFetcher:
    """GET answers keyed by (postcode param as the server decodes it, page)."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, **_kw):
        self.calls.append(url)
        q = parse_qs(urlparse(url).query, keep_blank_values=True)
        key = (q["postcode"][0], int(q["page"][0]))
        return Page(url, url, 200, json.dumps(self.answers.get(key, [])))


def repo_prs(ctx) -> dict:
    return MS.cfg(ctx, "prs")


# ---------------------------------------------------------------- the switches Ray turned on
def test_prs_is_on_with_the_call_its_own_search_page_makes(ctx):
    c = repo_prs(ctx)
    assert MS.enabled(ctx, "prs") and c["places"] == "postcode_districts" and c["page_size"] == 10
    probe, tpl = urlparse(PROBE_CALL), urlparse(c["search"])
    assert (tpl.scheme, tpl.netloc, tpl.path) == (probe.scheme, probe.netloc, probe.path)
    assert sorted(parse_qs(tpl.query, keep_blank_values=True)) == sorted(parse_qs(probe.query, keep_blank_values=True))
    assert "postcode={q}%20" in c["search"] and "page={page}" in c["search"]
    assert int(c["calls_per_run"]) <= 60 and int(c["max_pages"]) >= 30
    assert not any(k in json.dumps(c).lower() for k in ("firstname", "lastname", "email", "telephone"))


def test_cqc_schools_academies_and_subcontract_lane_are_on(ctx):
    from leadbot.checker import subcontract
    from leadbot.finder import cqc, schools
    assert cqc.enabled(ctx) is True
    live = yaml.safe_load(Path("config/limits.yaml").read_text())
    assert live["finder"]["schools"]["enabled"] is True and live["finder"]["schools"]["academies"] is True
    assert schools.enabled(ctx) is True and schools.kinds(schools.cfg(ctx)) and \
        "academy" in set(schools.kinds(schools.cfg(ctx)).values())
    assert live["contact_rules"]["subcontract_lane"] is True and subcontract.lane_on(ctx)
    assert live["finder"]["keyword_bank"]["new_segments"] is False         # the other new segments stay off


# ---------------------------------------------------------------- places: postcode districts
def test_postcode_districts_cover_our_areas_with_central_londons_lettered_ones():
    d = MS.postcode_districts()
    assert len(d) == len(set(d)) > 550
    for x in ("SE1", "SE28", "E20", "E1W", "N1C", "CR0", "HA0", "KT24", "RG45", "SW1A", "W1A", "EC1A", "WC2R", "TN40"):
        assert x in d, x
    for x in ("W1", "SW1", "E19", "EC1", "WC1", "LS1"):                    # no plain W1 / SW1 / EC1 / WC1 exists
        assert x not in d, x
    assert {MS.area_of(x + " 1AA") for x in d} <= guess.OUR_AREAS


# ---------------------------------------------------------------- reading the PRS answer
def test_company_number_kept_people_never_and_a_persons_own_name_is_no_firm():
    recs = MS.records_from_json([
        prs(1, "Oak Example Lettings Ltd", "SE1 7PB", co="8994516"),
        prs(2, "Keziah Example", "CR7 8AH", first="Keziah", last="Example"),          # the person's own name
        prs(3, "Mrs K Example", "CR7 8AH", first="Keziah", last="Example"),            # ... with title / initial
        prs(4, "Example Lettings", "N1 7GU", co="not given", first="Lee", last="Example"),   # a trading name
        prs(5, "SC Example Homes", "E8 1AA", co="SC123456")], ("propertyredress.co.uk",))
    by = {r["mid"]: r for r in recs}
    assert set(by) == {"1", "4", "5"}
    assert by["1"]["company_no"] == "08994516" and by["5"]["company_no"] == "SC123456"
    assert by["4"]["company_no"] is None and by["4"]["name"] == "Example Lettings"
    dump = repr(recs)
    for never in ("Zebedee", "Keziah", "Lee", "Mrs", "Example Road", "@", "020 7946"):
        assert never not in dump, never


def test_items_in_counts_the_answers_list():
    assert MS.items_in("[1, 2, 3]") == 3 and MS.items_in('{"results": [1]}') == 1
    assert MS.items_in("<html></html>") is None


# ---------------------------------------------------------------- the walk
def test_walk_by_district_short_page_ends_it_and_a_cut_district_goes_on_next_run(ctx):
    c = repo_prs(ctx)
    ctx.tunables.set(["finder", "member_search"], {"prs": {**c, "calls_per_run": 3}}, "test")
    first, second = sorted(MS.postcode_districts())[:2]                     # 'AL1', 'AL10'
    page = lambda n, pc: [prs(n * 100 + i, f"Firm {n}-{i} Lettings Ltd", pc) for i in range(10)]   # noqa: E731
    f = FakeFetcher({(first + " ", 1): page(1, "AL1 1AA"), (first + " ", 2): page(2, "AL1 2AA"),
                     (first + " ", 3): page(3, "AL1 3AA")[:4],              # short page: the last one
                     (second + " ", 1): page(4, "AL10 9AB")[:2]})
    ctx.fetcher = f
    out = MS.crawl(ctx, "prs")
    assert out["calls"] == 3 and "stopped" not in out                       # pages 1-3 of the first district
    assert ctx.db.scalar("SELECT done FROM member_search_terms WHERE register='prs' AND term=?", (first,)) == 1
    assert ctx.db.scalar("SELECT pages FROM member_search_terms WHERE register='prs' AND term=?", (first,)) == 3
    assert out["kept"] == 24 and out["new"] == 24                           # 10 + 10 + 4, no empty call after page 3
    assert f.calls[0].endswith(f"postcode={first}%20&status=&page=1")       # the trailing space: that district only
    out = MS.crawl(ctx, "prs")                                              # next run: the next district
    assert out["kept"] == 2 and f.calls[3].endswith(f"postcode={second}%20&status=&page=1")


def test_a_district_cut_off_by_the_call_limit_resumes_from_its_next_page(ctx):
    c = repo_prs(ctx)
    ctx.tunables.set(["finder", "member_search"], {"prs": {**c, "calls_per_run": 2}}, "test")
    first = sorted(MS.postcode_districts())[0]
    page = lambda n: [prs(n * 100 + i, f"Firm {n}-{i} Ltd", "AL1 1AA") for i in range(10)]   # noqa: E731
    f = FakeFetcher({(first + " ", 1): page(1), (first + " ", 2): page(2), (first + " ", 3): page(3)[:1]})
    ctx.fetcher = f
    out = MS.crawl(ctx, "prs")
    assert out["calls"] == 2 and out["kept"] == 20
    t = ctx.db.one("SELECT * FROM member_search_terms WHERE register='prs' AND term=?", (first,))
    assert (t["done"], t["pages"], t["kept"]) == (0, 2, 20)                 # not marked done: pages 1-2 read
    out = MS.crawl(ctx, "prs")
    assert f.calls[2].endswith("page=3") and out["kept"] >= 1               # goes on at page 3, never page 1 again
    t = ctx.db.one("SELECT * FROM member_search_terms WHERE register='prs' AND term=?", (first,))
    assert (t["done"], t["pages"], t["kept"]) == (1, 3, 21)
    dump = json.dumps([dict(r) for t in ("member_search_members", "member_search_terms")
                       for r in ctx.db.all(f"SELECT * FROM {t}")])
    for never in ("Zebedee", "Example Road", "example.com", "020 7946", "Mrs"):
        assert never not in dump, never


def test_lookups_get_the_company_number_and_the_firm_keeps_it(ctx, monkeypatch):
    c = repo_prs(ctx)
    ctx.tunables.set(["finder", "member_search"], {"prs": {**c, "calls_per_run": 1}}, "test")
    first = sorted(MS.postcode_districts())[0]
    ctx.fetcher = FakeFetcher({(first + " ", 1): [prs(1, "Birch Block Management Ltd", "AL1 1AA", co="01234567")]})
    MS.crawl(ctx, "prs")
    seen = {}

    def fake_many(_ctx, items, workers=8):
        seen["items"] = items
        return [Guess("https://birchblock.co.uk/", 1, 0.1, "company number on the site", {}, "company number")
                for _ in items]
    monkeypatch.setattr(guess, "guess_many", fake_many)
    ids, stats = MS.discover(ctx, "prs", Store(ctx), 10)
    assert seen["items"] == [("Birch Block Management Ltd", "01234567", "AL1 1AA", [])]
    assert stats["added"] == 1
    f = ctx.db.one("SELECT * FROM firms WHERE id=?", (ids[0],))
    assert (f["company_no"], f["source"], f["segment"]) == ("01234567", "directory:prs", "core")


def test_an_old_members_table_gets_the_company_number_column(ctx):
    ctx.db.executescript("CREATE TABLE member_search_members (register TEXT NOT NULL, mid TEXT NOT NULL, "
                         "name TEXT NOT NULL, legal_name TEXT, postcode TEXT, area TEXT, url TEXT, first_seen TEXT, "
                         "last_seen TEXT, state TEXT NOT NULL DEFAULT 'new', result TEXT, firm_id INTEGER, "
                         "done_at TEXT, PRIMARY KEY (register, mid));")
    MS.ensure_tables(ctx)
    MS.ensure_tables(ctx)                                                  # twice: no error
    assert "company_no" in {r["name"] for r in ctx.db.all("PRAGMA table_info(member_search_members)")}


@pytest.mark.parametrize("term,want", [("se1", "SE1"), ("cr0", "CR0"), ("croydon", "Croydon"), ("sw1a", "SW1A")])
def test_probe_term_a_district_stays_upper_case(term, want, monkeypatch):
    got = {}
    monkeypatch.setattr(MS, "probe", lambda name, t, **kw: got.setdefault("t", t) and 0)
    import leadbot.audit as audit
    monkeypatch.setattr(audit, "RODB", lambda path: None)
    MS.main(["--probe", "--register", "prs", "--term", term, "--no-browser"])
    assert got["t"] == want


def test_other_registers_walk_as_before_an_empty_page_ends_a_place(ctx):
    """No page_size / places set (cmp, moneyshield, a PRS-like test API): boroughs + towns + districts, pages until an
    empty one (SOURCE1's behaviour), and a place that ends is done in the same run."""
    api = "https://api.prs-members.test/v1/members?postcode={q}&page={page}"
    ctx.tunables.set(["finder", "member_search"], {"prs": {"enabled": True, "search": api, "max_pages": 3}}, "test")
    first = sorted(MS.places(ctx, MS.cfg(ctx, "prs")))[0]
    rec = lambda i, pc: {"memberId": f"P{i}", "businessName": f"Firm {i} Lettings", "postcode": pc}   # noqa: E731
    ctx.fetcher = FakeFetcher({(first, 1): [rec(1, "SE1 1AA"), rec(2, "LS1 1AA")], (first, 2): [rec(3, "ME1 1AA")]})
    out = MS.crawl(ctx, "prs", calls=4)
    assert out["calls"] == 4 and out["kept"] == 2 and out["new"] == 2 and "stopped" not in out
    assert ctx.db.scalar("SELECT COUNT(*) FROM member_search_terms WHERE done=1") == 2   # 3 calls + 1 call


def test_subcontract_firms_never_take_a_rotation_slot(ctx):
    from datetime import datetime
    from leadbot.context import UK
    from leadbot.forms.submit import rotation_due
    ctx.now = lambda: datetime(2026, 12, 23, 10, 0, tzinfo=UK)
    ids = {}
    for seg, dom in (("subcontract_partner", "brightwellfm.co.uk"), ("core", "silentlets.co.uk")):
        ids[seg] = ctx.db.insert(
            "INSERT INTO firms(name, domain, website, source, status, channel, form_url, is_corporate, score, segment) "
            "VALUES (?,?,?,?,?,?,?,1,1.0,?)", (dom.split(".")[0], dom, f"https://{dom}/", "test", "contacted", "form",
                                               f"https://{dom}/contact", seg))
        ctx.db.execute("INSERT INTO contact_history(domain, channel, contacted_on, source, replied) VALUES "
                       "(?, 'form', '2026-12-08', 'forms_used:sent', 0)", (dom,))
    due = {r["id"] for r in rotation_due(ctx, 50)}
    assert ids["core"] in due and ids["subcontract_partner"] not in due      # old code: both due


def test_subcontract_firms_never_get_an_email_follow_up_slot(ctx):
    from leadbot.outreach_mail import sender
    ids = {}
    for seg, dom in (("subcontract_partner", "brightwellfm.co.uk"), ("core", "silentlets.co.uk")):
        fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, segment) "
                            "VALUES (?,?,?,?,?,?,1,?)", (dom.split(".")[0], dom, f"https://{dom}/", "test",
                                                         "contacted", "email", seg))
        ctx.db.execute("INSERT INTO messages(firm_id, channel, kind, subject, body, status, created_at, sent_at) "
                       "VALUES (?, 'email', 'first', 's', 'b', 'sent', '2026-10-01 09:00:00', '2026-10-01 09:00:00')",
                       (fid,))
        ids[seg] = fid
    got = dict(sender.candidates(ctx, 20))
    assert got.get(ids["core"]) == "followup" and ids["subcontract_partner"] not in got     # old code: both
