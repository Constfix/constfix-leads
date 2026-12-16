"""B4 16 Dec (R2 round 5, #335 Mylako): its only address valuations@mylako.com was stored with first name 'Valuations',
so it ranked as a named person and a repairs pitch was due to go into a valuations inbox. Role words are never a first
name; a valuations / sales / new-homes / careers / accounts inbox ranks below every other address and is held from
cold email (a firm with only such an inbox waits); stored names are re-checked nightly (moved aside, never deleted)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from leadbot.checker import contact_names as CN, rules
from leadbot.checker.check import _store, contact_sendable
from leadbot.outreach_mail import address_rules as A
from leadbot.outreach_mail.common import contact_rank, pick_contact

ROOT = Path(__file__).resolve().parents[1]


def firm(ctx, domain, name="Mylako Ltd"):
    return ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, score, checked_at) "
                         "VALUES (?,?,?,?,?,?,?,datetime('now'))", (name, domain, f"https://{domain}/", "tpo",
                                                                     "verified", "email", 0.5))


def contact(ctx, fid, email, first=None, generic=None):
    cid = ctx.db.insert("INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind, "
                        "published_on_own_site, mx_ok) VALUES (?,?,?,?,?,?,?,?)",
                        (fid, email, first, int(rules.is_generic(email)) if generic is None else generic,
                         f"https://{email.split('@')[1]}/contact", "own_site", 1, 1))
    ctx.db.execute("UPDATE contacts SET seen_at=datetime('now') WHERE id=?", (cid,))
    return ctx.db.one("SELECT * FROM contacts WHERE id=?", (cid,))


def test_role_words_are_never_a_first_name():
    for word, email in (("Valuations", "valuations@mylako.com"), ("Newhomes", "newhomes@acme.co.uk"),
                        ("Sales", "sales@acme.co.uk"), ("Careers", "careers@acme.co.uk"),
                        ("Lettings", "lettings@acme.co.uk"), ("Accounts", "accounts@acme.co.uk"),
                        ("Reception", "reception@acme.co.uk"), ("Marketing", "marketing@acme.co.uk")):
        assert rules.person_first_name(word, email) is None, word
        assert rules.not_a_person(word), word
    assert rules.person_first_name("Jane", "jane.smith@acme.co.uk") == "Jane"
    assert rules.person_first_name("Harry", "harry@acme.co.uk") == "Harry"


def test_department_inboxes_that_are_never_the_door_for_a_repairs_pitch():
    for e in ("valuations@mylako.com", "sales@acme.co.uk", "sales1@acme.co.uk", "new.homes@acme.co.uk",
              "newhomes@acme.co.uk", "careers@acme.co.uk", "jobs@acme.co.uk", "accounts@acme.co.uk",
              "sales.london@acme.co.uk", "marketing@acme.co.uk"):
        assert rules.wrong_department(e), e
    for e in ("info@acme.co.uk", "lettings@acme.co.uk", "maintenance@acme.co.uk", "john.sales@acme.co.uk",
              "sales.lettings@acme.co.uk", "propertymanagement@acme.co.uk", "jane@acme.co.uk"):
        assert not rules.wrong_department(e), e


def test_a_valuations_inbox_ranks_below_every_other_address(ctx):
    fid = firm(ctx, "acme.co.uk", "Acme Lettings Ltd")
    sales = contact(ctx, fid, "sales@acme.co.uk")                          # stored first (lower id)
    val = contact(ctx, fid, "valuations@acme.co.uk", first="Valuations")   # the live #335 row
    branch = contact(ctx, fid, "tottenham@acme.co.uk", generic=0)
    info = contact(ctx, fid, "info@acme.co.uk")
    pm = contact(ctx, fid, "propertymanagement@acme.co.uk")
    ranks = {c["email"]: contact_rank(c) for c in (sales, val, branch, info, pm)}
    assert ranks["valuations@acme.co.uk"] == 4 and ranks["sales@acme.co.uk"] == 4
    assert max(ranks[e] for e in ("info@acme.co.uk", "propertymanagement@acme.co.uk", "tottenham@acme.co.uk")) < 4
    assert pick_contact(ctx, fid, for_send=False)["email"] == "info@acme.co.uk"


def test_only_a_valuations_inbox_holds_the_firm_from_email(ctx):
    fid = firm(ctx, "mylako.com")
    val = contact(ctx, fid, "valuations@mylako.com", first="Valuations", generic=0)
    why = A.static_hold(ctx, val)
    assert why and "valuations / sales / new-homes" in why
    assert contact_sendable(ctx, val) is False
    assert pick_contact(ctx, fid) is None                                  # held: no repairs pitch to valuations@
    info = contact(ctx, fid, "info@mylako.com")
    assert A.static_hold(ctx, info) is None and contact_sendable(ctx, info) is True


def test_a_stored_role_word_no_longer_counts_as_a_person_for_the_branch_rule(ctx):
    fid = firm(ctx, "acme.co.uk", "Acme Lettings Ltd")
    contact(ctx, fid, "info@acme.co.uk")
    branch = contact(ctx, fid, "tottenham@acme.co.uk", first="Tottenham", generic=0)
    assert (A.static_hold(ctx, branch) or "").startswith("a branch / department mailbox while the firm's main address")
    person = contact(ctx, fid, "jane.smith@acme.co.uk", first="Jane", generic=0)
    assert A.static_hold(ctx, person) is None


def test_a_role_word_is_never_stored_as_a_first_name(ctx):
    fid = firm(ctx, "acme.co.uk", "Acme Lettings Ltd")
    _store(ctx.db, fid, "valuations@acme.co.uk", "https://acme.co.uk/", "hunter", False, "Valuations")
    _store(ctx.db, fid, "jane.smith@acme.co.uk", "https://acme.co.uk/", "hunter", False, "Jane")
    got = {r["email"]: r["first_name"] for r in ctx.db.all("SELECT * FROM contacts WHERE firm_id=?", (fid,))}
    assert got == {"valuations@acme.co.uk": None, "jane.smith@acme.co.uk": "Jane"}


def test_nightly_recheck_moves_role_words_aside_never_deletes(ctx):
    fid = firm(ctx, "mylako.com")
    contact(ctx, fid, "valuations@mylako.com", first="Valuations", generic=0)
    contact(ctx, fid, "leeds@mylako.com", first="Leeds", generic=0)               # live: 'leeds' x3, 'manchester' x3
    contact(ctx, fid, "jane.smith@mylako.com", first="Jane", generic=0)
    before = ctx.db.scalar("SELECT COUNT(*) FROM contacts")
    assert "Stored first names that are not a person's (cleared tonight, kept in first_name_was): 2" in \
        CN.report(ctx.db)
    assert CN.recheck(ctx) == {"cleared": 2}
    rows = {r["email"]: (r["first_name"], r["first_name_was"]) for r in ctx.db.all("SELECT * FROM contacts "
                                                                                    "WHERE firm_id=?", (fid,))}
    assert rows == {"valuations@mylako.com": (None, "Valuations"), "leeds@mylako.com": (None, "Leeds"),
                    "jane.smith@mylako.com": ("Jane", None)}
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts") == before                # nothing deleted
    ev = [json.loads(r["data"]) for r in ctx.db.all("SELECT data FROM events WHERE type='contact_name_cleared'")]
    assert {e["was"] for e in ev} == {"Valuations", "Leeds"}
    assert CN.recheck(ctx) == {"cleared": 0}                                       # once
    assert "#%d Mylako Ltd: valuations@mylako.com, leeds@mylako.com" % fid not in CN.report(ctx.db)
    assert CN.undo(ctx) == 2 and ctx.db.scalar("SELECT first_name FROM contacts WHERE email='leeds@mylako.com'") \
        == "Leeds"


def test_report_lists_firms_held_because_their_only_inbox_is_a_department(ctx):
    fid = firm(ctx, "mylako.com")
    contact(ctx, fid, "valuations@mylako.com", first="Valuations", generic=0)
    fid2 = firm(ctx, "hi-residential.com", "Hi Residential")
    contact(ctx, fid2, "sales@hi-residential.com")
    fid3 = firm(ctx, "acme.co.uk", "Acme Lettings Ltd")
    contact(ctx, fid3, "sales@acme.co.uk")
    contact(ctx, fid3, "info@acme.co.uk")
    text = CN.report(ctx.db)
    assert f"#{fid} Mylako Ltd: valuations@mylako.com" in text and f"#{fid2} Hi Residential: sales@hi-residential.com" \
        in text
    assert "Acme" not in text
    assert "(held from cold email): 2" in text


def test_job_wired_and_report_allowlisted(ctx):
    import leadbot.main as m
    j = next(j for j in m.jobs() if j.name == "contact_names")
    assert j.at == "02:50"
    spec = importlib.util.spec_from_file_location("upd_core_b4names", ROOT / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_b4names"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot checker.contact_names --report --examples 30\n")
    with pytest.raises(core.RequestRejected):
        core.parse_request("leadbot checker.contact_names --undo\n")


def test_viewings_and_other_booking_desks_are_role_inboxes(ctx):
    """Lead 16 Dec (R2): #4032 Circle Residential was picked with viewings@circleresidential.com for 17 Dec's first 20
    cold emails. viewings / bookings / appointments / tenants / applicants / lettings-applications / invoices / billing
    inboxes: never a first name, rank last, held from cold email when they are all a firm has."""
    for e in ("viewings@circleresidential.com", "bookings@acme.co.uk", "appointments@acme.co.uk",
              "lettings-applications@acme.co.uk", "tenants@acme.co.uk", "applicants@acme.co.uk",
              "lettings.viewings@acme.co.uk", "info.bookings@acme.co.uk", "invoices@acme.co.uk", "billing@acme.co.uk",
              "valuation@acme.co.uk", "recruitment@acme.co.uk"):
        assert rules.wrong_department(e), e
        assert rules.person_first_name(e.split("@")[0].split(".")[0].split("-")[0].capitalize(), e) is None, e
    fid = firm(ctx, "circleresidential.com", "Circle Residential Ltd")
    view = contact(ctx, fid, "viewings@circleresidential.com", first="Viewings", generic=0)
    assert contact_rank(view) == 4 and "viewings" in (A.static_hold(ctx, view) or "")
    assert pick_contact(ctx, fid) is None                                   # the only inbox: held, firm waits
    book = contact(ctx, fid, "bookings@circleresidential.com")
    branch = contact(ctx, fid, "hampstead@circleresidential.com", generic=0)
    assert A.static_hold(ctx, book) and A.static_hold(ctx, branch) is None  # bookings@ is not the firm's main door
    office = contact(ctx, fid, "office@circleresidential.com")
    assert pick_contact(ctx, fid, for_send=False)["email"] == "office@circleresidential.com"
    assert contact_rank(office) < contact_rank(branch) < contact_rank(book)
