"""Tenders: Contracts Finder + Find a Tender OCDS (mocked) and Stotles emails via a fake read-only IMAP."""
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

from leadbot.config import Mailbox
from leadbot.finder import run_tenders, tenders


def rel(title, *, region="London", end="2027-01-20T12:00:00Z", status="active", desc="", cpv="", ocid="ocds-b5fd17-a1"):
    return {"ocid": ocid, "id": "012345-2026", "buyer": {"name": "Camden Council"},
            "parties": [{"roles": ["buyer"], "address": {"region": region}}],
            "tender": {"title": title, "description": desc, "status": status, "tenderPeriod": {"endDate": end},
                       "classification": {"id": cpv}, "value": {"amount": 250000, "currency": "GBP"}}}


def setup(ctx, cf_pages, fts):
    def handler(req):
        if req.url.host == "www.contractsfinder.service.gov.uk":
            assert req.url.params.get("stages", "tender") == "tender"
            return httpx.Response(200, json=cf_pages[1] if "cursor" in str(req.url) else cf_pages[0])
        if req.url.host == "www.find-tender.service.gov.uk":
            return httpx.Response(200, json=fts)
        return httpx.Response(404)
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))


def test_contracts_finder_and_fts(ctx):
    good = rel("Responsive repairs and void works to council homes")
    page1 = {"releases": [good,
                          rel("Responsive repairs to housing", region="Greater Manchester"),
                          rel("Software maintenance and support"),
                          rel("Planned maintenance of homes", end="2026-11-01T12:00:00Z"),
                          rel("Repairs to housing blocks", status="complete")],
             "links": {"next": "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?cursor=X"}}
    page2 = {"releases": [rel("Building works framework", region="UKJ4 Kent", cpv="50700000", ocid="ocds-b5fd17-b2")]}
    fts = {"releases": [good, rel("Void property refurbishment", region="Essex", ocid="ocds-h6vhtk-0001")]}
    setup(ctx, [page1, page2], fts)
    assert run_tenders(ctx) == 3
    rows = ctx.db.all("SELECT * FROM ray_queue WHERE kind='tender' ORDER BY id")
    assert rows[0]["title"] == "Responsive repairs and void works to council homes (Camden Council)"
    assert rows[0]["url"] == "https://www.contractsfinder.service.gov.uk/Notice/a1"
    assert "closes 2027-01-20" in rows[0]["detail"] and "250000" in rows[0]["detail"]
    assert rows[2]["url"] == "https://www.find-tender.service.gov.uk/Notice/012345-2026"
    assert run_tenders(ctx) == 0                                   # nothing queued twice
    ctx.db.execute("UPDATE ray_queue SET status='dismissed'")
    assert run_tenders(ctx) == 0                                   # dismissed by Ray: stays dismissed
    ctx.db.kv_set("paused", "1")
    assert run_tenders(ctx) == 0


def test_tenders_api_errors_are_quiet(ctx):
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text="slow down")))
    assert run_tenders(ctx) == 0                                   # no sales mailbox configured either
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='source_error'") == 2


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


def test_stotles_emails_read_only(ctx):
    ctx.settings.sales_mailbox = Mailbox("sales@example.test", "smtp", 587, "imap", 993, "u", "pw", "sales")
    assert tenders.read_stotles(ctx, imap_factory=FakeIMAP) == 1
    m = FakeIMAP.instances[-1]
    assert m.readonly is True
    assert all("PEEK" in c[1] for c in m.calls if c[0] == "fetch")
    assert m.calls[-1] == "logout" and ("search", "FROM", "stotles") == m.calls[2][:3]
    row = ctx.db.one("SELECT * FROM ray_queue WHERE kind='tender'")
    assert row["url"] == "https://app.stotles.com/records/1" and row["title"].startswith("Stotles: Responsive")
    assert tenders.read_stotles(ctx, imap_factory=FakeIMAP) == 0
