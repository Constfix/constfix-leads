"""Agent 7: dedupe + group-owned exclusion + touch consistency (leadbot/hygiene.py)."""
import json
import random
import time
from datetime import date, datetime

import httpx

from leadbot import hygiene
from leadbot.checker.gate import touches
from leadbot.context import UK
from leadbot.http import Page


def add(ctx, name, domain, status="found", **kw):
    cols = {"name": name, "domain": domain, "website": f"https://{domain}/", "source": "test", "status": status, **kw}
    return ctx.db.insert(f"INSERT INTO firms({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         list(cols.values()))


def st(ctx, fid):
    return ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,))


def sent_form(ctx, fid, day):
    ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at) VALUES (?,?,?,?,?,?)",
                  (fid, "form", "first", "x", "sent", f"{day} 10:00:00"))


def no_net(ctx, monkeypatch):
    """No network in tests: homepage fetches say 'no redirect', Companies House is off unless a test mocks it."""
    monkeypatch.setattr(ctx.fetcher, "get", lambda url, use_cache=True: Page(url, url, 200, "<html></html>"))
    ctx.settings.companies_house_key = None


def test_same_company_number_keeps_best_lead(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    a = add(ctx, "Acme Block Management Ltd", "acmeblocks.co.uk", "verified", company_no="08123456", channel="form",
            score=0.9)
    b = add(ctx, "Acme Lettings", "acme-lettings.co.uk", "found", company_no="8123456")
    out = hygiene.dedupe(ctx)
    assert out["marked_dup"] == 1 and st(ctx, a) == "verified" and st(ctx, b) == "dup"
    assert hygiene.dup_of(ctx, b) == a
    assert "same company number 08123456" in ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (b,))
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='dup' AND firm_id=?", (b,)) == 1
    assert hygiene.dedupe(ctx)["marked_dup"] == 0                          # idempotent


def test_websites_redirects_and_shared_hosts(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    a = add(ctx, "Northbank Estates", "northbank.co.uk", "verified", channel="form")
    b = add(ctx, "Northbank Estates Hackney", "hackney.northbank.co.uk", "found")      # same registrable domain
    c = add(ctx, "Old Name Lettings", "oldnamelettings.co.uk", "verified", channel="email",
            form_url="https://www.riverside-homes.co.uk/contact")                   # crawl ended on another site
    d = add(ctx, "Riverside Homes", "riverside-homes.co.uk", "found")
    e = add(ctx, "Tiny Lets", "tinylets.wixsite.com", "found")                       # shared host: not linked
    f = add(ctx, "Small Blocks", "smallblocks.wixsite.com", "found")
    hygiene.dedupe(ctx)
    assert (st(ctx, a), st(ctx, b)) == ("verified", "dup")
    assert (st(ctx, c), st(ctx, d)) == ("verified", "dup")
    assert (st(ctx, e), st(ctx, f)) == ("found", "found")


def test_redirect_fetch_links_old_domain(ctx, monkeypatch):
    a = add(ctx, "Kestrel Property Management", "kestrelpm.co.uk", "verified", channel="form",
            form_url="https://kestrelpm.co.uk/contact")
    b = add(ctx, "Kestrel PM", "kestrel-old.co.uk", "found")

    def fake_get(url, use_cache=True):
        final = "https://www.kestrelpm.co.uk/" if "kestrel-old" in url else url
        return Page(url, final, 200, "<html></html>")
    monkeypatch.setattr(ctx.fetcher, "get", fake_get)
    assert hygiene.resolve_redirects(ctx, 10) == 1                          # only firms without a crawled URL
    assert ctx.db.kv_get(f"final_domain:{b}") == "kestrelpm.co.uk"
    hygiene.dedupe(ctx)
    assert st(ctx, b) == "dup" and hygiene.dup_of(ctx, b) == a


def test_phone_email_and_names(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    # same published phone (2 firms) -> one company; a number on 6 firms (virtual office) links nothing
    p1 = add(ctx, "Harbour Lettings", "harbourlets.co.uk", "verified", channel="form", phones='["442079460001"]')
    p2 = add(ctx, "Harbour Residential", "harbour-res.co.uk", "found", phones='["020 7946 0001"]')
    shared = [add(ctx, f"Firm {i} Lettings", f"firm{i}.co.uk", "found", phones='["442079460999"]') for i in range(6)]
    # a branch site listing an email on the head office's domain
    h = add(ctx, "Acme Lettings Hackney", "acmehackney.co.uk", "found")
    o = add(ctx, "Acme Lettings", "acmelets.co.uk", "verified", channel="form")
    ctx.db.insert("INSERT INTO contacts(firm_id, email, source_url, source_kind) VALUES (?,?,?,?)",
                  (h, "info@acmelets.co.uk", "https://acmehackney.co.uk/contact", "own_site"))
    # same name: needs the same postcode unless the name is clearly distinctive
    s1 = add(ctx, "Smith Lettings Ltd", "smithlets.co.uk", "verified", channel="form", postcode="E8 1AA")
    s2 = add(ctx, "SMITH LETTINGS LIMITED", "smith-lettings-e8.co.uk", "found", postcode="e81aa")
    s3 = add(ctx, "Smith Lettings", "smithlettings-croydon.co.uk", "found", postcode="CR0 1AA")
    r1 = add(ctx, "Rendall Kemp Partnership", "rendallkemp.co.uk", "verified", channel="form", postcode="N1 1AA")
    r2 = add(ctx, "Rendall Kemp Partnership Ltd", "rkp-lettings.co.uk", "found", postcode="SW1 1AA")
    hygiene.dedupe(ctx)
    assert (st(ctx, p1), st(ctx, p2)) == ("verified", "dup")
    assert all(st(ctx, i) == "found" for i in shared)
    assert (st(ctx, o), st(ctx, h)) == ("verified", "dup")
    assert (st(ctx, s1), st(ctx, s2), st(ctx, s3)) == ("verified", "dup", "found")
    assert (st(ctx, r1), st(ctx, r2)) == ("verified", "dup")


def test_human_outcomes_and_exclude_list_anchor_the_group(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    stop = add(ctx, "Brook Estates", "brookestates.co.uk", "dnc", company_no="07111111")
    new = add(ctx, "Brook Estates Lettings", "brook-lettings.co.uk", "verified", company_no="07111111",
              channel="form")
    cli = add(ctx, "Client Co", "clientco.co.uk", "rejected", company_no="07222222",
              reject_reason="suppressed domain clientco.co.uk (exclude/DNC/client list)")
    other = add(ctx, "Client Co Lettings", "clientco-lets.co.uk", "found", company_no="07222222")
    rej = add(ctx, "Gone Ltd", "gone.co.uk", "rejected", company_no="07333333", reject_reason="site unreachable")
    live = add(ctx, "Gone Lettings", "gone-lettings.co.uk", "found", company_no="07333333")
    hygiene.dedupe(ctx)
    assert (st(ctx, stop), st(ctx, new)) == ("dnc", "dup")
    assert (st(ctx, cli), st(ctx, other)) == ("rejected", "dup")
    assert (st(ctx, rej), st(ctx, live)) == ("rejected", "found")          # a plain reject doesn't block others


def test_contacted_twice_keeps_latest_and_mirrors_touches(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    ctx.now = lambda: datetime(2026, 12, 20, 10, 0, tzinfo=UK)
    a = add(ctx, "Elm Block Management", "elmblocks.co.uk", "contacted", company_no="06000001", channel="form")
    b = add(ctx, "Elm Lettings", "elm-lettings.co.uk", "contacted", company_no="06000001", channel="form")
    sent_form(ctx, a, "2026-12-01")
    sent_form(ctx, b, "2026-12-10")
    ctx.db.insert("INSERT INTO contact_history(domain, firm_name, channel, contacted_on, source) VALUES (?,?,?,?,?)",
                  ("elmblocks.co.uk", "Elm Block Management", "form", "2026-12-08", "forms_used:sent"))
    out = hygiene.dedupe(ctx)
    assert (st(ctx, b), st(ctx, a)) == ("contacted", "dup")                # the most recent touch is kept
    assert out["mirrored"] == 2                                           # a's message + a's 8 Dec history
    kept = ctx.db.one("SELECT * FROM firms WHERE id=?", (b,))
    days = [d for d, _ in touches(ctx, kept)[0]]
    assert days == [date(2026, 12, 1), date(2026, 12, 8), date(2026, 12, 10)]
    assert hygiene.dedupe(ctx)["mirrored"] == 0                           # no duplicate history rows
    # a reply to the dup counts as a reply for the group
    ctx.db.insert("INSERT INTO replies(firm_id, mailbox, from_addr, category) VALUES (?,?,?,?)",
                  (a, "sales@constfix.co.uk", "jo@elmblocks.co.uk", "price"))
    hygiene.dedupe(ctx)
    assert touches(ctx, kept)[1] is True


def test_restores_when_the_kept_firm_drops_out(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    a = add(ctx, "Oak Estates", "oakestates.co.uk", "verified", company_no="05000001", channel="form", score=0.9)
    b = add(ctx, "Oak Lettings", "oak-lettings.co.uk", "verified", company_no="05000001", channel="form", score=0.5)
    hygiene.dedupe(ctx)
    assert (st(ctx, a), st(ctx, b)) == ("verified", "dup")
    ctx.db.execute("UPDATE firms SET status='rejected', reject_reason='site unreachable' WHERE id=?", (a,))
    out = hygiene.dedupe(ctx)
    assert out["restored"] == 1 and st(ctx, b) == "verified" and hygiene.dup_of(ctx, b) is None
    # orphaned dup: the link itself disappears
    c = add(ctx, "Pine Homes", "pinehomes.co.uk", "found", company_no="04000001")
    d = add(ctx, "Pine Lets", "pinelets.co.uk", "found", company_no="04000001")
    hygiene.dedupe(ctx)
    dup = c if st(ctx, c) == "dup" else d
    ctx.db.execute("UPDATE firms SET company_no='04999999' WHERE id=?", (dup,))
    hygiene.dedupe(ctx)
    assert st(ctx, c) == st(ctx, d) == "found"


def ch_mock(ctx, owners: dict, calls: list):
    def handler(req):
        calls.append(req.url.path)
        no = req.url.path.split("/")[2]
        if req.url.path.endswith("persons-with-significant-control"):
            items = [{"kind": "corporate-entity-person-with-significant-control", "name": n,
                      "identification": {"registration_number": num}} for n, num in owners.get(no, [])]
            items.append({"kind": "individual-person-with-significant-control", "name": "Mr John Smith"})
            return httpx.Response(200, json={"items": items})
        return httpx.Response(200, json={"items": [{"officer_role": "director", "name": "SMITH, John"}]})
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))
    ctx.settings.companies_house_key = "chkey"


def test_group_owned_brands_excluded_and_owner_links(ctx, monkeypatch):
    monkeypatch.setattr(ctx.fetcher, "get", lambda url, use_cache=True: Page(url, url, 200, ""))
    chain_brand = add(ctx, "Kensington Lettings Ltd", "kensingtonlets.co.uk", "verified", company_no="07000001",
                      channel="form")
    parent = add(ctx, "Maple Group Ltd", "maplegroup.co.uk", "verified", company_no="09000009", channel="form",
                 score=0.9)
    child = add(ctx, "Maple Lettings Ltd", "maplelets.co.uk", "found", company_no="07000002")
    calls: list = []
    ch_mock(ctx, {"07000001": [("FOXTONS GROUP LIMITED", "01234567")],
                  "07000002": [("MAPLE GROUP LIMITED", "9000009")]}, calls)
    out = hygiene.run_nightly(ctx)
    assert out["excluded"] == 1 and st(ctx, chain_brand) == "excluded"
    assert "FOXTONS GROUP LIMITED" in ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (chain_brand,))
    assert ctx.db.is_suppressed("domain", "kensingtonlets.co.uk")
    assert (st(ctx, parent), st(ctx, child)) == ("verified", "dup")       # owned by one of our firms: one lead
    n = sum("/company/" in c for c in calls)
    assert n <= 2 * 3                                                     # PSC + officers per company
    assert all("chkey" not in json.dumps(r["data"] or "") for r in ctx.db.all("SELECT data FROM events"))
    hygiene.run_nightly(ctx)                                    # owners cached for 90 days: no new company requests
    assert sum("/company/" in c for c in calls) == n
    assert st(ctx, child) == "dup"                                        # the owner link holds on later nights
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='hygiene_run' ORDER BY id DESC LIMIT 1"))
    assert ev["groups"] >= 1 and "marked_dup" in ev


def test_owner_lookups_are_capped(ctx, monkeypatch):
    monkeypatch.setattr(ctx.fetcher, "get", lambda url, use_cache=True: Page(url, url, 200, ""))
    for i in range(10):
        add(ctx, f"Firm {i} Estates", f"firm{i}estates.co.uk", "verified", company_no=f"0800000{i}")
    calls: list = []
    ch_mock(ctx, {}, calls)
    out = hygiene.check_owners(ctx, limit=3)
    assert out["looked_up"] == 3 and len(calls) == 6                       # PSC + officers, 3 companies


def test_never_deletes_and_summary(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    for i in range(4):
        add(ctx, f"Birch Lettings {i}", f"birch{i}.co.uk", "found", company_no="03000003")
    before = ctx.db.scalar("SELECT COUNT(*) FROM firms")
    hygiene.run_nightly(ctx)
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms") == before
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='dup'") == 3
    text = hygiene.summary(ctx)
    assert text.startswith("🧹 Duplicates: 3") and "same as Birch Lettings 0" in text and len(text) < 1000


def test_dup_firms_are_never_picked_or_sent(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    from leadbot.checker import send_gate
    from leadbot.forms.submit import pick_firms
    a = add(ctx, "Cedar Estates", "cedarestates.co.uk", "verified", company_no="02000002", channel="form",
            form_url="https://cedarestates.co.uk/contact", is_corporate=1, score=0.9)
    b = add(ctx, "Cedar Lettings", "cedar-lets.co.uk", "verified", company_no="02000002", channel="form",
            form_url="https://cedar-lets.co.uk/contact", is_corporate=1, score=0.5)
    hygiene.dedupe(ctx)
    assert st(ctx, b) == "dup"
    assert b not in [r["id"] for r in pick_firms(ctx, 50)]
    ok, why = send_gate(ctx, b, "form", "first")
    assert not ok and "status is dup" in why


def test_fast_on_thousands_of_firms(ctx, monkeypatch):
    no_net(ctx, monkeypatch)
    rnd = random.Random(7)
    rows = []
    for i in range(4000):
        no = f"1{rnd.randrange(0, 3500):07d}"                 # some shared company numbers
        rows.append((f"Firm {i} Lettings", f"firm{i}.co.uk", f"https://firm{i}.co.uk/", "test",
                     rnd.choice(["found", "verified", "rejected"]), no, json.dumps([f"4420{rnd.randrange(10**7):08d}"])))
    ctx.db.conn.executemany("INSERT INTO firms(name, domain, website, source, status, company_no, phones) "
                            "VALUES (?,?,?,?,?,?,?)", rows)
    t = time.time()
    out = hygiene.dedupe(ctx)
    assert time.time() - t < 20 and out["groups"] > 100


# ------------------------------------------------------------------ client guard
def guard_ctx(ctx, monkeypatch, pages=None):
    pages = pages or {}
    monkeypatch.setattr(ctx.fetcher, "get",
                        lambda url, use_cache=True: Page(url, url, 200, pages.get(url, "<html><p>Welcome</p></html>")))
    ctx.settings.companies_house_key = None


def test_client_names_every_spelling(ctx, monkeypatch):
    guard_ctx(ctx, monkeypatch)
    g = hygiene.ClientGuard(hygiene.guard_names(ctx))       # clients, partners, exclude lists, never-cold
    hits = {
        "Rendall and Rittner Ltd": "Rendall & Rittner",
        "RENDALL & RITTNER LIMITED": "Rendall & Rittner",
        "Rendall Rittner Block Management": "Rendall & Rittner",
        "R&R Block Management": "Rendall & Rittner",
        "R and R Property Management Ltd": "Rendall & Rittner",
        "Urang Property Management": "Urang",
        "Urang Group Ltd": "Urang",
        "Crabtree PM Ltd": "Crabtree",
        "IPM Property Management": "IPM",
        "Petty, Son and Prestwich": "Petty Son & Prestwich",
        "PSP Lettings": "Petty Son & Prestwich",
        "Aldermartin Baines and Cuthbert Ltd": "ABC Estates (Aldermartin Baines & Cuthbert)",
        "Foxtons Lettings Hackney": "Foxtons",
    }
    for name, label in hits.items():
        m = g.match(name)
        assert m and m[0].lower() == label.lower(), (name, m)
    for name in ("Durango Lettings", "R and R Catering Ltd", "R&R Ltd", "Purley Lettings Ltd", "Crabtrees Garden Centre",
                 "Urangutan Toys", "Constant Estates"):
        assert g.match(name) is None, (name, g.match(name))


def test_client_guard_excludes_by_name_domain_number_owner_phone_and_homepage(ctx, monkeypatch):
    pages = {"https://kbs-london.co.uk/": "<p>Kensington Block Services is a member of the Rendall &amp; Rittner "
                                          "group of companies.</p>",
             "https://readinglets.co.uk/": "<footer>&copy; 2026 Reading Lettings Centre, a Foxtons company</footer>",
             "https://workswith.co.uk/": "<p>We work alongside Urang and other agents across London.</p>"}
    guard_ctx(ctx, monkeypatch, pages)
    by_name = add(ctx, "R&R Block Management", "rrblocks.co.uk", "verified", channel="form")
    by_domain = add(ctx, "Some Old Name", "oldname.co.uk", "found", form_url="https://www.urang.co.uk/contact-us")
    page1 = add(ctx, "Kensington Block Services", "kbs-london.co.uk", "verified", channel="form")
    page2 = add(ctx, "Reading Lettings Centre", "readinglets.co.uk", "found")
    fine = add(ctx, "Works With Lettings", "workswith.co.uk", "verified", channel="form")
    known = add(ctx, "Client Co", "clientco.co.uk", "rejected", company_no="07222222",
                reject_reason="suppressed name 'client co' (exclude/DNC/client list)", phones='["442079460123"]')
    by_no = add(ctx, "Totally Different Ltd", "different.co.uk", "found", company_no="7222222")
    by_phone = add(ctx, "Phone Twin Lettings", "phonetwin.co.uk", "found", phones='["020 7946 0123"]')
    dnc_phone = add(ctx, "WhatsApp Lettings", "walets.co.uk", "found", phones='["07943 881076"]')   # DNC list
    owned = add(ctx, "Little Lettings Ltd", "littlelets.co.uk", "verified", company_no="06666666", channel="form")
    ctx.db.kv_set("owners:06666666", json.dumps({"at": datetime.now().astimezone().isoformat(),
                                                 "owners": [{"name": "URANG GROUP LIMITED", "number": "05000005",
                                                             "kind": "psc"}]}))
    stop = add(ctx, "Urang Lettings", "urang-lettings.co.uk", "dnc")                # locked: left alone
    out = hygiene.client_guard(ctx)
    for fid in (by_name, by_domain, page1, page2, by_no, by_phone, dnc_phone, owned):
        assert st(ctx, fid) == "excluded", (fid, ctx.db.scalar("SELECT name FROM firms WHERE id=?", (fid,)))
    assert st(ctx, fine) == "verified" and st(ctx, stop) == "dnc" and st(ctx, known) == "rejected"
    assert out["excluded"] == 8 and set(out["by"]) == {"name", "domain", "homepage", "company number", "phone",
                                                        "owner"}
    why = ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (page1,))
    assert why.startswith("client guard:") and "Rendall & Rittner" in why
    assert ctx.db.is_suppressed("domain", "rrblocks.co.uk")
    # pages are looked at once a month, not every night
    assert hygiene.client_guard(ctx)["pages"] == 0


def test_client_numbers_from_companies_house(ctx, monkeypatch):
    monkeypatch.setattr(ctx.fetcher, "get", lambda url, use_cache=True: Page(url, url, 200, ""))
    calls = []

    def handler(req):
        calls.append(str(req.url))
        q = req.url.params.get("q", "").lower()
        items = []
        if q == "urang":
            items = [{"title": "URANG PROPERTY MANAGEMENT LIMITED", "company_number": "5000005",
                      "company_status": "active"},
                     {"title": "URANGUTAN TOYS LTD", "company_number": "09999999", "company_status": "active"},
                     {"title": "URANG CATERING SUPPLIES LTD", "company_number": "08888888", "company_status": "active"}]
        return httpx.Response(200, json={"items": items})
    ctx.fetcher.client = httpx.Client(transport=httpx.MockTransport(handler))
    ctx.settings.companies_house_key = "chkey"
    g = hygiene.ClientGuard(["Urang"])
    nums = hygiene.client_numbers(ctx, g, limit=5)
    assert nums == {"05000005": "Urang"}                       # name + generic words only; not Urangutan / catering
    twin = add(ctx, "UPM Services Ltd", "upmservices.co.uk", "verified", company_no="05000005", channel="form")
    monkeypatch.setattr(hygiene, "guard_names", lambda c: ["Urang"])
    hygiene.client_guard(ctx)
    assert st(ctx, twin) == "excluded"
    n = len(calls)
    hygiene.client_numbers(ctx, g, limit=5)                    # cached
    assert len(calls) == n


def test_nightly_runs_the_guard_before_dedupe(ctx, monkeypatch):
    guard_ctx(ctx, monkeypatch)
    a = add(ctx, "Urang Lettings Branch", "urang-branch.co.uk", "verified", company_no="04444444", channel="form")
    b = add(ctx, "Branch Lettings", "branch-lettings.co.uk", "found", company_no="04444444")
    out = hygiene.run_nightly(ctx)
    assert out["guard_excluded"] >= 1 and st(ctx, a) == "excluded"
    assert st(ctx, b) == "dup" and hygiene.dup_of(ctx, b) == a                     # its group follows the client
