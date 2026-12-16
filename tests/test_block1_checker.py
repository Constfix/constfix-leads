"""BLOCK1 (Ray 16 Dec 11:34 UK): the checker on a self-managed residents' block company's OWN website (source
rmc_self). A block company orders its own repairs, so agents' firm-type drops and the competitor drop don't fit it;
a site that names its managing agent hands the AGENT to the agent path; contact only through its own site form or an
address on its own website domain - never a free-mail address (a director's personal mailbox: PECR)."""
import json

import pytest

from leadbot.checker import blocks, check, check_firm
from leadbot.checker.check import base_sendable
from tests.test_checker import add_firm, firm, page, web  # noqa: F401  fixtures

NO = "01234567"
CH = {"company_name": "ARCHER COURT MANAGEMENT COMPANY LIMITED", "company_number": NO, "company_status": "active",
      "type": "private-limited-guarant-nsc", "registered_office_address": {"postal_code": "NW3 1AA"},
      "date_of_creation": "1988-01-01"}
FOOT = (f"<p>Archer Court Management Company Limited. Registered in England No. {NO}. "
        "Registered office: Flat 1 Archer Court, 1 High Road, London NW3 1AA.</p>")
FORM = ("<form action='/send' method='post'><input name='name'><input name='email'><textarea name='message'></textarea>"
        "<button>Send</button></form>")
GMAIL = "archercourtdirectors@gmail.com"
OWN = "info@archercourt.co.uk"            # review A1 (16 Dec): directors@ is the residents' own inbox - never used
DIRECTORS = "directors@archercourt.co.uk"


def block_site(body: str, contact: str = "") -> dict:
    return page("Archer Court", body + FOOT,
                f"<h2>Contact the directors</h2><p>Email {OWN}, {DIRECTORS} or {GMAIL}</p>{FORM}{contact}")


def add_block(ctx):
    return add_firm(ctx, "ARCHER COURT MANAGEMENT COMPANY LIMITED", "archercourt.co.uk", source="rmc_self",
                    segment="core", firm_type=blocks.FIRM_TYPE, company_no=NO, postcode="NW3 1AA",
                    corporate_evidence=json.dumps({"from": "rmc_self", "company_no": NO, "proof": "company_no"}))


@pytest.fixture
def block(ctx, web):
    web["ch"][NO] = CH
    return ctx, web


def _ev(ctx, fid, kind):
    return json.loads(ctx.db.scalar("SELECT data FROM events WHERE type=? AND firm_id=? ORDER BY id DESC", (kind, fid)))


def test_block_with_flats_for_sale_is_not_dropped_as_a_sales_agent(block):
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = block_site(
        "<h1>Welcome to Archer Court</h1><p>Archer Court is a block of 40 flats in Hampstead. The company is owned "
        "by the flat owners.</p><p>Properties for sale in Archer Court: ask the selling owner.</p>")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "verified", firm(ctx, fid)["reject_reason"]      # old code: 'sales-only estate agent'
    f = firm(ctx, fid)
    assert (f["segment"], f["firm_type"], f["channel"], f["company_no"]) == ("core", blocks.FIRM_TYPE, "form", NO)
    assert f["form_url"] == "https://archercourt.co.uk/contact-us"
    ev = _ev(ctx, fid, "verified")
    assert blocks.KEEP_WHY in ev["firm_type_kept"] and ev["segment_from"].startswith("residents' block company")
    assert ev["corporate_evidence"]["register"] == "profile" and f["company_type"] == "private-limited-guarant-nsc"


def test_free_mail_address_is_never_stored_or_sent(block):
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = block_site("<p>Archer Court is a block of 40 flats in Hampstead.</p>")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "verified"
    stored = {c["email"] for c in ctx.db.all("SELECT email FROM contacts WHERE firm_id=?", (fid,))}
    assert stored == {OWN}                       # old code stored the gmail address (and directors@) too
    # even an address put in by hand / another path: a block firm only ever gets its own domain
    ctx.db.execute("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                   "mx_ok, verify_status) VALUES (?,?,0,'https://archercourt.co.uk/contact-us','own_site',1,1,'good')",
                   (fid, GMAIL))
    ctx.db.execute("UPDATE contacts SET mx_ok=1, verify_status='good' WHERE firm_id=?", (fid,))
    c = {r["email"]: r for r in ctx.db.all("SELECT * FROM contacts WHERE firm_id=?", (fid,))}
    assert base_sendable(ctx, c[OWN]) and not base_sendable(ctx, c[GMAIL])
    assert blocks.contact_ok(ctx, {"firm_id": fid, "email": "x@other-domain.co.uk"}) is False
    other = add_firm(ctx, "Acme Lettings", "acmelets.co.uk")                       # not a block firm: unchanged
    assert blocks.contact_ok(ctx, {"firm_id": other, "email": GMAIL}) is True


def test_site_naming_its_managing_agent_hands_the_agent_on(block):
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = block_site(
        "<p>Archer Court is a block of 40 flats in Hampstead.</p><p>Our managing agent is Pinewood Block Management "
        "Ltd, who look after repairs and the service charge.</p>")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"] == blocks.AGENT_REJECT
    ev = _ev(ctx, fid, "rejected")
    assert ev["block_agent"]["agent"] == "Pinewood Block Management Ltd" and ev["block_agent"]["handed"] is True
    from leadbot.finder import rmc_self
    row = ctx.db.one("SELECT * FROM rmc_self WHERE company_no=?", (NO,))
    assert (row["state"], row["agent"], row["via"]) == ("agent", "Pinewood Block Management Ltd", rmc_self.SITE_VIA)
    # never counted as 'listed care of it at Companies House' (the agents' block-count line must stay true)
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='ch_bulk'") is None or \
        ctx.db.one("SELECT 1 FROM ch_bulk WHERE company_no=?", (NO,)) is None


def test_hand_off_to_an_agent_already_looked_up_is_counted_not_left_waiting(ctx):
    from leadbot.finder import agents, new_blocks
    ctx.db.kv_set("ch_agent:oak block management", "1")                           # looked up before
    assert new_blocks.hand_to_agent(ctx, "B1", "1 ASH COURT LTD", "N1 1AA", "London", "OAK BLOCK MANAGEMENT LTD")
    assert new_blocks.hand_to_agent(ctx, "B2", "2 ASH COURT LTD", "N1 1AA", "London", "NEW AGENT ESTATES LTD")
    rows = {r["company_no"]: r for r in ctx.db.all("SELECT * FROM ch_bulk")}
    assert (rows["B1"]["state"], rows["B1"]["skipped"]) == ("done", "agent seen") and rows["B1"]["done_at"]
    assert (rows["B2"]["state"], rows["B2"]["skipped"]) == ("new", None)        # a new agent: the existing look-up
    assert not new_blocks.hand_to_agent(ctx, "B1", "1 ASH COURT LTD", "N1 1AA", "London", "OTHER LTD")   # kept as is
    agents.refresh(ctx, force=True)
    assert ctx.db.scalar("SELECT blocks FROM ch_agents WHERE key='oak block management'") == 1


def test_unnamed_agent_or_repair_portal_rejects_without_hand_off_and_self_managed_wins(block):
    ctx, web = block
    from leadbot.finder import ch_bulk
    ch_bulk.ensure_table(ctx)
    web["sites"]["archercourt.co.uk"] = block_site("<p>Archer Court flats. For repairs contact our managing agent.</p>")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "rejected" and firm(ctx, fid)["reject_reason"] == blocks.AGENT_REJECT
    assert ctx.db.one("SELECT 1 FROM ch_bulk WHERE company_no=?", (NO,)) is None
    site = block_site("<p>Archer Court is a self-managed block of 40 flats: we no longer have a managing agent and "
                      "the directors (all flat owners) arrange repairs.</p>")
    web["sites"]["archercourt.org.uk"] = {k: v.replace("archercourt.co.uk", "archercourt.org.uk") for k, v in site.items()}
    fid = add_firm(ctx, "ARCHER COURT MANAGEMENT COMPANY LIMITED", "archercourt.org.uk", source="rmc_self",
                   segment="core", firm_type=blocks.FIRM_TYPE, company_no=NO, postcode="NW3 1AA")
    assert check_firm(ctx, fid) == "verified", firm(ctx, fid)["reject_reason"]
    assert "self-managed" in _ev(ctx, fid, "verified")["block_self_managed"]


def test_contractor_words_on_a_thin_block_site_are_no_competitor(block):
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = page(
        "Archer Court - maintenance company and maintenance contractor news",
        "<p>Our maintenance contractor visits monthly. Property maintenance updates. Maintenance services.</p>" + FOOT,
        f"<p>Email {OWN}</p>{FORM}")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "verified", firm(ctx, fid)["reject_reason"]   # old: competitor / no segment fit


def test_form_on_another_website_is_never_used(block, monkeypatch):
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = block_site("<p>Archer Court is a block of 40 flats in Hampstead.</p>")
    monkeypatch.setattr(check, "_form", lambda ctx, fid, site, ev=None: (
        "https://agent-portal.example.co.uk/contact", {"has_form": True, "form_kind": "general", "captcha": False}))
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["channel"] == "email" and f["form_url"] is None                     # its own-domain address instead
    assert _ev(ctx, fid, "verified")["form_offsite"] == "https://agent-portal.example.co.uk/contact"


def test_other_sources_keep_the_old_rules(block):
    """A letting agent's own sales page still drops it: the block rules are for source rmc_self only."""
    ctx, web = block
    web["sites"]["salesonly.co.uk"] = page("Smith Homes", "<p>Properties for sale in Hampstead. Free valuation.</p>")
    fid = add_firm(ctx, "Smith Homes Ltd", "salesonly.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert "sales-only" in firm(ctx, fid)["reject_reason"] or "segment" in firm(ctx, fid)["reject_reason"]


def test_agent_name_reading():
    j = blocks.judge
    assert j("Our managing agent is Acme Block Management Contact Us About").agent == "Acme Block Management"
    assert j("Kinleigh Property Management are our managing agents.").agent == "Kinleigh Property Management"
    assert j("The building is managed by Pinewood Estates Limited on behalf of the company.").agent == \
        "Pinewood Estates Limited"
    assert j("Managing Agent: Hurford Salvi Carr").agent_run and j("Managing Agent: Hurford Salvi Carr").agent is None
    assert j("The block is managed by the directors, all leaseholders.").self_managed
    assert not j("What does a managing agent do? They collect service charges.").agent_run
    assert j("Flats", portals={"fixflo": "https://x.fixflo.com"}).agent_run
    assert blocks.own_host("https://www.archercourt.co.uk/contact", {"archercourt.co.uk"})
    assert not blocks.own_host("https://archercourt.co.uk.evil.com/x", {"archercourt.co.uk"})


NAMED = "john.smith@archercourt.co.uk"


def test_a_named_persons_address_on_the_blocks_own_domain_is_never_stored_or_sent(block):
    """Ray's rule (PECR): block directors are residents - never their personal contact details, not even on the
    block's own domain. Only the company's office mailboxes (info@, enquiries@, office@, contact@, hello@, <its
    name>@) - review A1: directors@ / secretary@ / chair@ / rtm@ / flat numbers are residents' own inboxes."""
    ctx, web = block
    web["sites"]["archercourt.co.uk"] = block_site(
        "<p>Archer Court is a block of 40 flats in Hampstead.</p>",
        f"<p>Chair: John Smith {NAMED}, flat 12: flat12@archercourt.co.uk, secretary@archercourt.co.uk</p>")
    fid = add_block(ctx)
    assert check_firm(ctx, fid) == "verified"
    stored = {c["email"] for c in ctx.db.all("SELECT email FROM contacts WHERE firm_id=?", (fid,))}
    assert stored == {OWN}                       # old code stored john.smith@, flat12@, secretary@ and directors@
    ctx.db.execute("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, published_on_own_site, "
                   "mx_ok, verify_status) VALUES (?,?,0,'https://archercourt.co.uk/contact-us','own_site',1,1,'good')",
                   (fid, NAMED))
    c = ctx.db.one("SELECT * FROM contacts WHERE email=?", (NAMED,))
    assert not base_sendable(ctx, c) and not blocks.contact_ok(ctx, c)     # old code: sendable (own domain)
    for ok in ("info@archercourt.co.uk", "enquiries@archercourt.co.uk", "enquiry@archercourt.co.uk",
               "office@archercourt.co.uk", "contact@archercourt.co.uk", "hello@archercourt.co.uk",
               "archercourt@archercourt.co.uk", "archer-court@archercourt.co.uk"):
        assert blocks.contact_ok(ctx, {"firm_id": fid, "email": ok}), ok
    for bad in ("john@archercourt.co.uk", "jsmith@archercourt.co.uk", "flat12@archercourt.co.uk",
                "mary.jones.chair@archercourt.co.uk", "directors@archercourt.co.uk", "the-directors@archercourt.co.uk",
                "director@archercourt.co.uk", "chair@archercourt.co.uk", "chairman@archercourt.co.uk",
                "secretary@archercourt.co.uk", "company.secretary@archercourt.co.uk", "cosec@archercourt.co.uk",
                "board@archercourt.co.uk", "treasurer@archercourt.co.uk", "committee@archercourt.co.uk",
                "rtm@archercourt.co.uk", "residents@archercourt.co.uk", "12@archercourt.co.uk"):
        assert not blocks.contact_ok(ctx, {"firm_id": fid, "email": bad}), bad
