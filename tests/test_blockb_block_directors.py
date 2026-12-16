"""Review A1 (16 Dec, BLOCKER): a self-managed residents' block company's directors, chair, secretary, board and
committee are residents - private persons (Ray's rule: never directors' or private persons' emails). Live: #4039
Plymouth Wharf Residents Association Ltd (source rmc_self) was verified for email with only directors@ - the cold email
would have gone to the residents' own inboxes on 17 Dec. Only the block's office mailboxes count now; stored contacts
that fail are marked 'bad' (kept, never deleted) and are never sendable."""
import pytest

from leadbot.checker import blocks
from leadbot.checker.check import base_sendable, contact_sendable
from tests.test_checker_gate import gctx, mk  # noqa: F401  (fixture)

D = "plymouthwharf.com"


def _block(ctx, email, source="rmc_self", domain=D, firm_type=blocks.FIRM_TYPE, name=None, company_no=None):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, segment, "
                        "firm_type, company_no) VALUES (?,?,?,?, 'verified', 'email', 1, 'core', ?, ?)",
                        (name or "PLYMOUTH WHARF RESIDENTS ASSOCIATION LIMITED", domain, f"https://{domain}/", source,
                         firm_type, company_no))
    cid = ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, "
                        "published_on_own_site, mx_ok) VALUES (?,?,1,?, 'own_site', 1, 1)",
                        (fid, email, f"https://{domain}/contact"))
    return fid, cid


def _c(ctx, cid):
    return ctx.db.one("SELECT * FROM contacts WHERE id=?", (cid,))


@pytest.mark.parametrize("local", ["directors", "director", "the.directors", "chair", "chairman", "secretary",
                                   "company.secretary", "board", "theboard", "treasurer", "committee", "rtm",
                                   "residents", "leaseholders", "12", "flat12", "john.smith"])
def test_office_holders_numbers_and_people_never_count(local):
    assert not blocks.role_address(f"{local}@{D}", {D})


@pytest.mark.parametrize("local", ["info", "enquiries", "enquiry", "office", "contact", "hello", "plymouthwharf"])
def test_the_blocks_office_mailboxes_do(local):
    assert blocks.role_address(f"{local}@{D}", {D})


def test_4039_directors_address_is_never_sendable_and_is_marked(ctx):
    ctx.settings.dry_run = False
    fid, cid = _block(ctx, f"directors@{D}")
    assert not blocks.contact_ok(ctx, _c(ctx, cid))
    assert not base_sendable(ctx, _c(ctx, cid)) and not contact_sendable(ctx, _c(ctx, cid))
    from leadbot.outreach_mail.common import pick_contact
    assert pick_contact(ctx, fid) is None
    assert blocks.recheck_contacts(ctx, apply=False) == [{"id": cid, "firm_id": fid, "email": f"directors@{D}"}]
    assert _c(ctx, cid)["verify_status"] is None                       # read-only run changes nothing
    blocks.recheck_contacts(ctx)
    assert _c(ctx, cid)["verify_status"] == "bad"
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts WHERE id=?", (cid,)) == 1   # kept, never deleted
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='block_contacts_marked'") == 1
    assert blocks.recheck_contacts(ctx) == []


def test_a_blocks_info_address_still_works_and_other_firms_are_unchanged(ctx):
    ctx.settings.dry_run = False
    fid, cid = _block(ctx, f"info@{D}")
    assert blocks.contact_ok(ctx, _c(ctx, cid)) and base_sendable(ctx, _c(ctx, cid))
    other, ocid = _block(ctx, "directors@acmelettings.co.uk", source="directory:tpo", domain="acmelettings.co.uk",
                         firm_type="managing agent (12 block companies care of it)", name="Acme Lettings Ltd")
    assert blocks.contact_ok(ctx, _c(ctx, ocid))                       # a managing agent's firm: not a block
    assert blocks.recheck_contacts(ctx) == []


def test_block_rule_fails_closed_on_a_database_error(ctx, monkeypatch):
    """Review A8: 'database is locked' must not skip the block rule (a stub database without tables still passes)."""
    import sqlite3

    class Locked:
        def one(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    class Stub:
        def one(self, *a, **k):
            raise sqlite3.OperationalError("no such table: firms")
    from types import SimpleNamespace
    c = {"firm_id": 1, "email": "directors@x.co.uk"}
    assert blocks.contact_ok(SimpleNamespace(db=Locked()), c) is False
    assert blocks.contact_ok(SimpleNamespace(db=Stub()), c) is True


def test_gate_refuses_a_blocks_form_on_another_website(gctx):
    """Review A8: whatever later re-look set form_url to, a residents' block is only ever sent its OWN site's form."""
    import json
    from leadbot.checker import send_gate
    notes = json.dumps({"fields": ["name", "email", "message"], "kind": "general"})
    away = mk(gctx, "QUAY 430 MANAGEMENT LIMITED", "quay430.co.uk", email="info@quay430.co.uk", source="rmc_self",
              channel="form", form_url="https://www.some-agent.co.uk/contact", form_notes=notes)
    ok, why = send_gate(gctx, away, "form")
    assert not ok and "only a form on its own website" in why
    home = mk(gctx, "ARCHER COURT MANAGEMENT COMPANY LIMITED", "archercourt.co.uk", email="info@archercourt.co.uk",
              source="rmc_self", channel="form", form_url="https://archercourt.co.uk/contact", form_notes=notes)
    assert "only a form on its own website" not in send_gate(gctx, home, "form")[1]


# ---------------------------------------------------------------- lead 16 Dec: any residents' block company
@pytest.mark.parametrize("how", ["firm_type", "sic_98000"])
def test_a_block_company_from_another_source_gets_the_same_rule(ctx, how):
    """Live #1758 ST PAUL'S COURT LIMITED (source companies_house, 'resident-owned estate management company (RMC-style,
    freehold owner)'): estateoffice@ / opsmanager@ were in the first 40 for 17 Dec - the A1 rule now applies."""
    ctx.settings.dry_run = False
    if how == "firm_type":
        fid, cid = _block(ctx, "estateoffice@stpaulscourt.co.uk", source="companies_house", domain="stpaulscourt.co.uk",
                          firm_type="resident-owned estate management company (RMC-style, freehold owner)",
                          name="ST PAUL'S COURT LIMITED", company_no="01513010")
    else:
        from leadbot.finder.ch_bulk import ensure_table
        ensure_table(ctx)
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, sic, state) VALUES ('01513010', 'ST PAUL''S COURT "
                       "LIMITED', '98000', 'done')")
        fid, cid = _block(ctx, "estateoffice@stpaulscourt.co.uk", source="companies_house", domain="stpaulscourt.co.uk",
                          firm_type="property / block management (SIC 68320)", name="ST PAUL'S COURT LIMITED",
                          company_no="01513010")
    assert not blocks.contact_ok(ctx, _c(ctx, cid)) and not base_sendable(ctx, _c(ctx, cid))
    assert [x["id"] for x in blocks.recheck_contacts(ctx, apply=False)] == [cid]
    info = ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, "
                         "published_on_own_site, mx_ok) VALUES (?,?,1,?, 'own_site', 1, 1)",
                         (fid, "info@stpaulscourt.co.uk", "https://stpaulscourt.co.uk/contact"))
    assert blocks.contact_ok(ctx, _c(ctx, info))


def test_a_letting_agent_with_residential_in_its_type_is_not_a_block():
    for t in ("residential letting and management company", "independent residential estate agent with lettings",
              "managing agent (12 block companies care of it)", "block manager"):
        assert not blocks.BLOCK_FIRM_TYPE.search(t), t
