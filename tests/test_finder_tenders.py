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


def setup(ctx, cf_pages, fts, calls=None):
    def handler(req):
        if calls is not None:
            calls.append(str(req.url))
        if req.url.host == "www.contractsfinder.service.gov.uk":
            assert req.url.params.get("stages", "tender") == "tender"
            return httpx.Response(200, json=cf_pages[1] if "cursor" in str(req.url) else cf_pages[0])
        if req.url.host == "www.find-tender.service.gov.uk":
            return httpx.Response(200, json=fts)
        return httpx.Response(404)
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))


def test_ranked_plain_english_queue(tctx):
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    assert run_tenders(tctx) == 4
    rows = tctx.db.all("SELECT * FROM ray_queue WHERE kind='tender' ORDER BY id")
    titles = [r["title"] for r in rows]
    # best first: open framework from a London housing association, then the borough's small repairs contract,
    # then the national DPS open to new suppliers, then the Kent housing framework
    assert titles == ["Supply Chain Partners (Trades) Framework (Wandle Housing Association Limited)",
                      "Responsive repairs and void works to council homes (minor works) (London Borough of Hackney)",
                      "Responsive Repairs, Voids and Associated Works (E,W NI) Dynamic Purchasing System "
                      "(Procurement for Housing)",
                      "Building works framework (Kent Housing Group)"]
    hackney = rows[1]
    assert hackney["url"] == "https://www.contractsfinder.service.gov.uk/Notice/7eeb3a8e-8f79-46c3-92bf-a032bedc89d7"
    d = hackney["detail"]
    assert "Buyer: London Borough of Hackney (council)" in d and "Closes Wed 20 Jan 2027 (26 working days left)" in d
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
    assert ev == {"queued": 4, "checked": 10, "matched": 4}


def test_queue_cap_per_run(tctx, monkeypatch):
    monkeypatch.setattr(tenders, "MAX_QUEUE_PER_RUN", 2)
    setup(tctx, [load("cf_page1.json"), load("cf_page2.json")], load("fts_page1.json"))
    assert run_tenders(tctx) == 2
    assert run_tenders(tctx) == 2                                  # the rest next run, still best first
    assert run_tenders(tctx) == 0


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
    assert slept == [3] and n["cf"] == 2
    assert tctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error'") == 1


def test_tenders_api_errors_are_quiet(tctx):
    tctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text="slow down")))
    assert run_tenders(tctx) == 0                                  # no sales mailbox configured either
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
