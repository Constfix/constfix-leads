"""Tenders: Contracts Finder + Find a Tender OCDS (saved real-shape samples, mocked HTTP) and Stotles emails via a
fake read-only IMAP. Agent 10 (15 Dec): value bands, deadlines in working days, buyer types, open-to-new-supplier
routes, ranking, cross-site dedupe, live-checked notice links."""
import json
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import httpx
import pytest

from leadbot.config import Mailbox
from leadbot.context import UK
from leadbot.finder import run_tenders, tenders

FIX = Path(__file__).parent / "fixtures" / "ocds"


def load(name):
    return json.loads((FIX / name).read_text())


@pytest.fixture
def tctx(ctx):
    ctx.now = lambda: datetime(2026, 12, 15, 7, 0, tzinfo=UK)
    return ctx


EMPTY = {"releases": [], "links": {}}


def setup(ctx, cf_pages, fts, calls=None, cf_planning=None, fts_planning=None):
    def handler(req):
        if calls is not None:
            calls.append(str(req.url))
        stage = req.url.params.get("stages", "tender")
        assert stage in ("tender", "planning")
        if req.url.host == "www.contractsfinder.service.gov.uk":
            if stage == "planning":
                return httpx.Response(200, json=cf_planning or EMPTY)
            return httpx.Response(200, json=cf_pages[1] if "cursor" in str(req.url) else cf_pages[0])
        if req.url.host == "www.find-tender.service.gov.uk":
            return httpx.Response(200, json=(fts_planning or EMPTY) if stage == "planning" else fts)
        return httpx.Response(404)
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))


def test_ranked_plain_english_queue(tctx):
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    assert run_tenders(tctx) == 5
    rows = tctx.db.all("SELECT * FROM ray_queue WHERE kind='tender' ORDER BY id")
    titles = [r["title"] for r in rows]
    # best first: open framework from a London housing association, then the borough's small repairs contract,
    # then the national DPS open to new suppliers, then the Kent housing framework
    assert titles == ["Supply Chain Partners (Trades) Framework (Wandle Housing Association Limited)",
                      "Responsive repairs and void works to council homes (minor works) (London Borough of Hackney)",
                      "Responsive Repairs, Voids and Associated Works (E,W NI) Dynamic Purchasing System "
                      "(Procurement for Housing)",
                      "Building works framework (Kent Housing Group)",
                      # scores higher than Kent but needs £2m PI (we have £100k): no-blocker tenders go first
                      "Responsive repairs and voids to Islington homes (Islington Council)"]
    assert rows[4]["detail"].startswith("⚠️ Blockers: needs £2m professional indemnity (we have £100k)")
    hackney = rows[1]
    assert hackney["url"] == "https://www.contractsfinder.service.gov.uk/Notice/7eeb3a8e-8f79-46c3-92bf-a032bedc89d7"
    d = hackney["detail"]
    assert d.startswith("✅ No blockers found")
    # 25 Dec, 28 Dec (Boxing Day substitute) and 1 Jan are bank holidays: 26 weekdays, 23 working days
    assert "Buyer: London Borough of Hackney (council)" in d and "Closes Wed 20 Jan 2027 (23 working days left)" in d
    assert "About £250k" in d and "SME-friendly" in d and "responsive repairs" in d and "[Contracts Finder]" in d
    assert "decide by Fri 15 Jan 2027" in d
    wandle = rows[0]
    assert wandle["url"] == "https://www.find-tender.service.gov.uk/Notice/071605-2025"
    assert "Open to new suppliers (Supply Chain Partners)" in wandle["detail"] and "(housing association)" in wandle["detail"]
    assert "Covers all of England" in rows[2]["detail"]
    # Swindon (not near London), the 3-working-day academy job, the £42m single-contractor deal, software and
    # the Scottish health board are all left out; the Hackney notice on Find a Tender is the same tender
    assert not any("Swindon" in t or "schools" in t or "term contract" in t or "Software" in t or "NHSDG" in t
                   for t in titles)
    assert run_tenders(tctx) == 0                                  # nothing queued twice
    tctx.db.execute("UPDATE ray_queue SET status='dismissed'")
    assert run_tenders(tctx) == 0                                  # dismissed by Ray: stays dismissed
    tctx.db.kv_set("paused", "1")
    assert run_tenders(tctx) == 0
    ev = json.loads(tctx.db.one("SELECT data FROM events WHERE type='tenders_run' ORDER BY id LIMIT 1")["data"])
    assert ev == {"queued": 5, "checked": 11, "matched": 5}


def test_queue_cap_per_run(tctx, monkeypatch):
    monkeypatch.setattr(tenders, "MAX_QUEUE_PER_RUN", 2)
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    assert run_tenders(tctx) == 2
    assert run_tenders(tctx) == 2                                  # the rest next run, still best first
    assert run_tenders(tctx) == 1
    assert run_tenders(tctx) == 0


def test_bank_holidays_feed_cached_monthly_with_fallback(tctx):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if req.url.host == "www.gov.uk":
            return httpx.Response(200, json={"england-and-wales": {"division": "england-and-wales", "events": [
                {"title": "Christmas Day", "date": "2026-12-25", "notes": "", "bunting": True},
                {"title": "Made-up extra day", "date": "2027-02-15", "notes": "", "bunting": False}]},
                "scotland": {"events": [{"title": "St Andrew's Day", "date": "2026-11-30"}]}})
        return httpx.Response(404)
    tctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))
    h = tenders.bank_holidays(tctx)
    assert date(2027, 2, 15) in h and date(2026, 12, 28) in h            # feed + built-in list
    assert date(2026, 11, 30) not in h                                    # Scotland only
    tenders.bank_holidays(tctx)
    assert len(calls) == 1                                               # cached for a month
    tctx.now = lambda: datetime(2027, 1, 20, 7, 0, tzinfo=UK)
    tenders.bank_holidays(tctx)
    assert len(calls) == 2
    tctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    tctx.now = lambda: datetime(2027, 3, 1, 7, 0, tzinfo=UK)
    h = tenders.bank_holidays(tctx)
    assert date(2027, 2, 15) in h and date(2027, 3, 26) in h            # last good copy + fallback
    assert tenders.working_days(date(2026, 12, 22), date(2026, 12, 29), h) == 3     # 23, 24, 29
    assert tenders.minus_working_days(date(2026, 12, 29), 3, h) == date(2026, 12, 22)


def test_fit_blockers_from_memory_facts():
    f = tenders.fit({"title": "Responsive repairs to homes",
                     "description": "Bidders must hold Constructionline Gold. Professional indemnity insurance of £2m "
                                    "is required. Public liability £5m. Employer's liability £10 million. Minimum "
                                    "annual turnover of £1.5m. Contractors must be CHAS accredited.",
                     "selectionCriteria": {"criteria": [{"description": "ISO 9001 is desirable"}]}})
    assert f["blockers"] == ["needs Constructionline (we don't have it)",
                             "needs £2m professional indemnity (we have £100k)"]
    assert "ISO 9001/14001/45001 preferred" in f["checks"] and "turnover £1.5m asked" in f["checks"]
    assert "£5m public liability ✓" in f["pluses"] and "asks for SSIP/CHAS/SafeContractor ✓" in f["pluses"]
    gas = tenders.fit({"title": "Gas servicing and boiler replacements", "description": "Gas Safe registered required"})
    assert gas["blockers"] == ["gas work (needs Gas Safe, not on file)"]
    doors = tenders.fit({"title": "Fire door replacement", "description": "Supply FD60 and FD90 doors. Third-party "
                                                                         "certification (BM TRADA Q-Mark) required."})
    assert len(doors["blockers"]) == 2
    ok = tenders.fit({"title": "Void works", "description": "SSIP (CHAS or SafeContractor) required. PL £2m. "
                                                            "EL £10m. PI £100,000."})
    assert ok["blockers"] == [] and tenders.fit_line(ok).startswith("✅ No blockers found (£100k professional")
    elite = tenders.fit({"title": "Repairs", "description": "Contractors must hold CHAS Elite."})
    assert elite["blockers"] == ["needs CHAS Elite / Premium Plus (we have standard CHAS)"]


def test_weekly_digest(tctx):
    assert tenders.weekly_digest(tctx) == "📑 Tenders: none open in your queue right now."
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    run_tenders(tctx)
    tctx.now = lambda: datetime(2027, 1, 18, 8, 0, tzinfo=UK)               # Monday report
    lines = tenders.weekly_digest(tctx).splitlines()
    assert lines[0] == "📑 Tenders: 5 open in your queue · 3 close by Fri 22 Jan"
    assert lines[1].startswith("   • Supply Chain Partners (Trades) Framework") and "closes Fri 29 Jan" in lines[1]
    assert "closes Wed 20 Jan (2 working days)" in lines[2]
    assert lines[5].endswith("⚠️ needs £2m professional indemnity (we have £100k)")
    tctx.now = lambda: datetime(2027, 1, 25, 8, 0, tzinfo=UK)               # a week later: 3 have closed
    assert tenders.weekly_digest(tctx).splitlines()[0] == "📑 Tenders: 2 open in your queue · 1 close by Fri 29 Jan"


def test_links_and_rules():
    cf = load("cf_page1.json")["releases"][0]
    no_doc = {**cf, "tender": {**cf["tender"], "documents": []}}
    assert tenders._cf_link(no_doc) == "https://www.contractsfinder.service.gov.uk/Notice/7eeb3a8e-8f79-46c3-92bf-a032bedc89d7"
    assert tenders._cf_link({"id": "nonsense", "ocid": "ocds-b5fd17-x"}) is None
    assert tenders._fts_link({"id": "ocds-h6vhtk-07790c-1", "ocid": "ocds-h6vhtk-07790c"}) == \
        "https://www.find-tender.service.gov.uk/procurement/ocds-h6vhtk-07790c"
    assert tenders.working_days(date(2026, 12, 15), date(2026, 12, 22)) == 5
    assert tenders.working_days(date(2026, 12, 18), date(2026, 12, 21)) == 1
    base = load("cf_page1.json")["releases"][0]

    def with_title(t, **kw):
        return {**base, "tender": {**base["tender"], "title": t, **kw}}
    today = "2026-12-15"
    assert tenders.judge(with_title("Architect-led design consultancy for repairs"), today) is None
    assert tenders.judge(with_title("Lift maintenance contract"), today) is None
    assert tenders.judge(with_title("Repairs DPS", value={"amount": 3_000_000}), today)        # DPS: big is fine
    assert tenders.judge(with_title("Repairs to homes", value={"amount": 3_000_000},
                                    suitability={"sme": False}), today) is None
    lots = [{"id": "1"}, {"id": "2"}]
    assert tenders.judge(with_title("Repairs to homes", value={"amount": 3_000_000}, lots=lots), today)  # SME lots
    assert tenders.judge(with_title("Repairs to homes", value={"amount": 30_000_000}, lots=lots), today) is None


def test_retry_after_once(tctx, monkeypatch):
    slept, n = [], {"cf": 0}
    monkeypatch.setattr(tenders, "_sleep", slept.append)

    def handler(req):
        if req.url.host == "www.contractsfinder.service.gov.uk":
            n["cf"] += 1
            if n["cf"] == 1:
                return httpx.Response(429, headers={"Retry-After": "3"})
            return httpx.Response(200, json={"releases": []})
        return httpx.Response(503, headers={"Retry-After": "120"})      # too long: give up quietly
    tctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))
    assert run_tenders(tctx) == 0
    assert slept == [3] and n["cf"] == 3                 # 429 -> wait 3 s -> tender page; then the planning page
    assert tctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error'") == 1      # FTS once, not twice


def test_tenders_api_errors_are_quiet(tctx):
    tctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text="slow down")))
    assert run_tenders(tctx) == 0                                  # no sales mailbox configured either
    # one error per site: a refused site isn't called again for the heads-up (planning) notices in the same run
    assert tctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error'") == 2


class FakeIMAP:
    instances = []

    def __init__(self, host, port):
        self.calls, self.readonly = [], None
        FakeIMAP.instances.append(self)
        msg = MIMEMultipart("alternative")
        msg["From"], msg["Date"] = "alerts@stotles.com", "Mon, 14 Dec 2026 08:00:00 +0000"
        msg.attach(MIMEText("Responsive repairs framework - Hackney Council\n", "plain"))
        msg.attach(MIMEText(
            '<a href="https://app.stotles.com/records/1">Responsive repairs and voids framework - Hackney Council</a>'
            '<a href="https://app.stotles.com/records/2">Software maintenance contract for the council</a>'
            '<a href="https://app.stotles.com/settings">Manage your alert settings</a>'
            '<a href="https://app.stotles.com/unsub">Unsubscribe from maintenance alerts</a>', "html"))
        self.raw = msg.as_bytes()

    def login(self, user, pw):
        self.calls.append("login")

    def select(self, box, readonly=False):
        self.calls.append("select")
        self.readonly = readonly
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        self.calls.append(("search",) + criteria)
        return "OK", [b"1"]

    def fetch(self, num, spec):
        self.calls.append(("fetch", spec))
        return "OK", [(b"1 (BODY[] {100}", self.raw), b")"]

    def logout(self):
        self.calls.append("logout")


def test_stotles_emails_read_only(tctx):
    tctx.settings.sales_mailbox = Mailbox("sales@example.test", "smtp", 587, "imap", 993, "u", "pw", "sales")
    assert tenders.read_stotles(tctx, imap_factory=FakeIMAP) == 1
    m = FakeIMAP.instances[-1]
    assert m.readonly is True
    assert all("PEEK" in c[1] for c in m.calls if c[0] == "fetch")
    assert m.calls[-1] == "logout" and ("search", "FROM", "stotles") == m.calls[2][:3]
    row = tctx.db.one("SELECT * FROM ray_queue WHERE kind='tender'")
    assert row["url"] == "https://app.stotles.com/records/1" and row["title"].startswith("Stotles: Responsive")
    assert tenders.read_stotles(tctx, imap_factory=FakeIMAP) == 0


def test_voids_disrepair_damp_and_mould_are_watched():
    for title in ("Void property works framework", "Housing disrepair works", "Damp and mould remediation",
                  "Damp & mould surveys and works", "Condensation and mould treatment", "Empty property repairs"):
        assert tenders.WORK.search(title) and tenders.STRONG.search(title), title
    base = load("cf_page1.json")["releases"][0]
    rel = {**base, "tender": {**base["tender"], "title": "Damp & mould surveys and works to council homes",
                              "description": "Damp & mould works.", "classification": {"id": "45000000"},
                              "additionalClassifications": [], "documents": []}}
    info = tenders.judge(rel, "2026-12-15")
    assert info and "Work: damp & mould" in info["detail"]


def test_sweep_is_read_only_unless_queue(tctx, capsys):
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    before = (tctx.db.kv_get("tenders_since"), tctx.db.scalar("SELECT COUNT(*) FROM events"),
              tctx.db.scalar("SELECT COUNT(*) FROM ray_queue"), tctx.db.scalar("SELECT COUNT(*) FROM kv"))
    rows = tenders.sweep(tctx, days=30, top=15)
    assert [r["buyer"] for r in rows] == ["Wandle Housing Association Limited", "London Borough of Hackney",
                                         "Procurement for Housing", "Kent Housing Group", "Islington Council"]
    assert rows[-1]["blockers"] and rows[1]["url"].startswith("https://www.contractsfinder.service.gov.uk/Notice/")
    assert (tctx.db.kv_get("tenders_since"), tctx.db.scalar("SELECT COUNT(*) FROM events"),
            tctx.db.scalar("SELECT COUNT(*) FROM ray_queue"), tctx.db.scalar("SELECT COUNT(*) FROM kv")) == before
    text = tenders.format_sweep(rows, date(2026, 12, 15))
    assert text.splitlines()[0].startswith("Top 5 open opportunities (no blockers first")
    assert "BLOCKED: needs £2m professional indemnity (we have £100k)" in text and "about £250k" in text
    assert len(tenders.sweep(tctx, top=2)) == 2
    queued = tenders.sweep(tctx, queue=True)
    assert all(r["queued"] for r in queued)
    assert tctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE kind='tender'") == 5
    assert not any(r["queued"] for r in tenders.sweep(tctx, queue=True))         # never twice
    assert tenders.format_sweep([], date(2026, 12, 15)).startswith("No open opportunities")


def test_sweep_command_line(tctx, capsys, monkeypatch):
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    import leadbot.context as lc
    monkeypatch.setattr(lc, "build_context", lambda: tctx)
    queue_before = tctx.db.scalar("SELECT COUNT(*) FROM ray_queue")
    text = tenders.main(["sweep", "--top", "3"])
    out = capsys.readouterr().out
    assert out.startswith("Top 3 open opportunities") and text.strip() == out.strip()
    assert tctx.db.scalar("SELECT COUNT(*) FROM ray_queue") == queue_before        # read-only without --queue
    from leadbot.finder import tender_sweep
    assert tender_sweep.main(["--top", "2"]).startswith("Top 2 open opportunities")
    with pytest.raises(SystemExit):
        tenders.main(["nonsense"])


# ---------------------------------------------------------------- heads-ups: pipeline / early engagement / planned
def all_fixtures(ctx, calls=None):
    setup(ctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"), calls=calls,
          cf_planning=load("cf_planning.json"), fts_planning=load("fts_planning.json"))


def test_heads_up_notices_queued_after_open_tenders(tctx):
    calls = []
    all_fixtures(tctx, calls)
    assert run_tenders(tctx) == 9
    assert any("stages=planning" in c and "contractsfinder" in c for c in calls)
    assert any("stages=planning" in c and "find-tender" in c for c in calls)
    rows = tctx.db.all("SELECT * FROM ray_queue WHERE kind='tender' ORDER BY id")
    titles = [r["title"] for r in rows]
    # open tenders without blockers first, then the heads-ups (best first), then the blocked open tender
    assert not any(t.startswith("Coming up") for t in titles[:4])
    assert titles[4:8] == [
        "Coming up: Responsive Repairs and Voids Dynamic Purchasing System (DPS) (London Borough of Lewisham)",
        "Coming up: Housing repairs and maintenance framework (London) (Clarion Housing Association Limited)",
        "Coming up: Minor works and multi-trades framework (Peabody Trust)",
        "Coming up: Preliminary market engagement: voids and responsive repairs "
        "(London Borough of Hammersmith and Fulham)"]
    assert titles[8] == "Responsive repairs and voids to Islington homes (Islington Council)"
    lew, clarion, peabody, hf = rows[4:8]
    assert lew["detail"].startswith("📅 Coming up (planned procurement): opens on Mon 15 Feb 2027 · ✅ No blockers")
    assert "About £400k" in lew["detail"]                                   # from the planning budget
    assert "Heads-up only: register on the buyer's portal now" in lew["detail"]
    assert "from Mon 15 Feb 2027" in lew["detail"] and "[Contracts Finder]" in lew["detail"]
    assert lew["url"] == "https://www.contractsfinder.service.gov.uk/Notice/3b1c9d2e-1111-4a2b-8c3d-4e5f6a7b8c9d"
    assert clarion["url"] == "https://www.find-tender.service.gov.uk/Notice/118500-2026"
    assert "opens on Mon 1 Mar 2027" in clarion["detail"] and "[Find a Tender]" in clarion["detail"]
    assert "They ask for expressions of interest now" in peabody["detail"]
    assert hf["detail"].startswith("📅 Coming up (early market engagement): opening date not given yet")
    # left out: the Amey notice whose date passed in November, the 2028 programme (too far ahead), Glasgow, and
    # the bereavement services notice
    assert not any("Region East" in t or "2028" in t or "Glasgow" in t or "Bereavement" in t for t in titles)
    meta = json.loads(tctx.db.kv_get(f"tender_meta:{lew['id']}"))
    assert meta["planned"] is True and meta["opens"] == "2027-02-15" and meta["end"] == ""
    assert run_tenders(tctx) == 0                                            # nothing twice


def test_heads_up_and_the_real_tender_are_both_queued():
    rel = load("cf_planning.json")["releases"][0]
    planned = tenders.judge(rel, "2026-12-15")
    opened = json.loads(json.dumps(rel))
    opened["tag"], opened["tender"]["status"] = ["tender"], "active"
    opened["tender"]["tenderPeriod"] = {"endDate": "2027-03-15T12:00:00Z"}
    real = tenders.judge(opened, "2027-02-16")
    assert planned["planned"] and not real["planned"]
    assert planned["key"] == real["key"] + ":planned"                       # different keys: Ray hears both times
    assert real["detail"].startswith("✅ No blockers") and "Closes Mon 15 Mar 2027" in real["detail"]
    # the heads-up goes stale a week after its opening date (the tender notice takes over)
    assert tenders.judge(rel, "2027-02-21") and tenders.judge(rel, "2027-02-23") is None


def test_heads_ups_capped_per_run(tctx, monkeypatch):
    monkeypatch.setattr(tenders, "MAX_PLANNED_PER_RUN", 2)
    all_fixtures(tctx)
    assert run_tenders(tctx) == 7
    assert tctx.db.scalar("SELECT COUNT(*) FROM ray_queue WHERE title LIKE 'Coming up:%'") == 2


def test_digest_and_sweep_show_opening_dates(tctx):
    all_fixtures(tctx)
    run_tenders(tctx)
    tctx.now = lambda: datetime(2027, 1, 18, 8, 0, tzinfo=UK)
    text = tenders.weekly_digest(tctx, top=12)
    lines = text.splitlines()
    assert lines[0] == "📑 Tenders: 5 open in your queue · 3 close by Fri 22 Jan · 4 coming up"
    assert any(ln.startswith("   • 📅 Responsive Repairs and Voids Dynamic Purchasing System (DPS) (London")
               and ln.endswith("– opens Mon 15 Feb") for ln in lines)
    assert any(ln.startswith("   • 📅 Preliminary market engagement") and "opening date not given" in ln for ln in lines)
    assert not any("Coming up:" in ln for ln in lines)
    tctx.now = lambda: datetime(2027, 2, 23, 8, 0, tzinfo=UK)               # Lewisham opened 8 days ago: gone
    assert not any("Voids Dynamic Purchasing System (DPS) (London" in ln
                   for ln in tenders.weekly_digest(tctx, top=12).splitlines())
    tctx.now = lambda: datetime(2026, 12, 15, 7, 0, tzinfo=UK)
    out = tenders.format_sweep(tenders.sweep(tctx, top=15), date(2026, 12, 15))
    assert "COMING UP: opens on Mon 15 Feb 2027" in out and "COMING UP: opening date not given yet" in out
