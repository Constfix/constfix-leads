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


def _block(ctx, email, source="rmc_self", domain=D):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate, segment, "
                        "firm_type) VALUES (?,?,?,?, 'verified', 'email', 1, 'core', ?)",
                        ("PLYMOUTH WHARF RESIDENTS ASSOCIATION LIMITED", domain, f"https://{domain}/", source,
                         blocks.FIRM_TYPE))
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
    other, ocid = _block(ctx, "directors@acmelettings.co.uk", source="directory:tpo", domain="acmelettings.co.uk")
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
