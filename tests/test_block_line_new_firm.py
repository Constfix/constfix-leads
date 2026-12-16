"""BLOCKLINE (research R1 round 8, bug note 1): Fowler & Spenceley (3 block companies, form-pro-1, 16 Dec 13:45 UTC) got
no "Companies House lists N residents' block companies ..." line. The firm was created 57 s before its form was
written and the agent -> firm link (ch_agents.firm_id) was only made by the next agents run ~70 minutes later, so the
writer's firm-id lookup found nothing. That hits every new firm (0 of 431 sends carried the line).

Now: the checker links the agent right after its corporate step (finder/agent_relink.link_at_check), and the writer
falls back to the same strict matcher when no link exists yet - company number (the agent's own register row), or
exact name + the agent's office postcode (where its block companies are registered care of it). A name alone never
links and never states a number. Rotation forms may carry the line under the same rules (switch, OFF by default)."""
import datetime as dt
import json

import pytest

from leadbot.checker import check_firm
from leadbot.facts import check_form_message
from leadbot.finder import agent_relink as R
from leadbot.finder import agents, ch_bulk
from leadbot.outreach_mail import writer as w
from tests.test_namepostcode import CH_NO, DOM, add, event, row, site, web  # noqa: F401  (web: fixture)

pytestmark = [pytest.mark.email_live, pytest.mark.pro_messages, pytest.mark.quotes_off]
LINE = "Companies House lists {n} residents' block companies with you as managing agent."
AGENT = "FOWLER & SPENCELEY PROPERTY MANAGEMENT LTD"
KEY = "fowler spenceley property management"
NO, PC = "09876543", "KT1 1AA"


def blocks(ctx, care_of, n, postcode, prefix="B"):
    """n residents' block companies registered care of the agent at `postcode`."""
    ch_bulk.ensure_table(ctx)
    for i in range(n):
        ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, care_of, state) "
                       "VALUES (?,?,?,?,?,?,?,?)", (f"{prefix}{i:06d}", f"{i} {prefix} COURT RTM LTD", f"{i} court rtm",
                                                    "98000", "core", postcode, care_of, "done"))


def register(ctx, no, name, postcode, sic="68320"):
    """A company's own register row (not a block company)."""
    ch_bulk.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, state) VALUES "
                   "(?,?,?,?,?,?,?)", (no, name, agents.akey(name), sic, "core", postcode, "done"))


def agent(ctx, label, n, firm_id=None, state="done"):
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id) VALUES (?,?,?,?,?)",
                   (agents.akey(label), label, n, state, firm_id))
    return agents.akey(label)


def firm(ctx, name="Fowler & Spenceley Property Management", domain="fowlerspenceley.test", company_no=NO,
         postcode=PC):
    """A firm found, verified and ready for its first form a minute ago (directory:tpo), not linked to its agent."""
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, segment, firm_type, channel, is_corporate, form_url, "
        "score, company_no, postcode) VALUES (?,?,?,'directory:tpo','verified','core','block manager','form',1,?,0.8,?,?)",
        (name, domain, f"https://{domain}/", f"https://{domain}/contact", company_no, postcode))


def f(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def first_form(ctx, fid):
    return ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "first", "form"),))


def linked(ctx, key=KEY):
    return ctx.db.scalar("SELECT firm_id FROM ch_agents WHERE key=?", (key,))


@pytest.fixture
def dec16(monkeypatch):
    monkeypatch.setattr(w, "now_uk", lambda c: dt.datetime(2026, 12, 16, 13, 45))


# ---------------------------------------------------------------- the bug: a new firm, its agent not linked yet
def test_new_firm_gets_the_line_by_company_number_before_the_agents_job(ctx, dec16):
    blocks(ctx, AGENT, 3, PC)
    register(ctx, NO, AGENT, PC)                       # the agent's own register row has the firm's number
    agent(ctx, AGENT, 3)                               # firm_id NULL: the agents job hasn't run since the firm came
    fid = firm(ctx)
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=3)          # old: None (firm id link only)
    m = first_form(ctx, fid)
    assert m["status"] == "drafted", m["blocked_reason"]
    assert m["personal_line"] == 1 and "Companies House lists 3 residents' block companies" in m["body"]
    assert w.words_before_signoff(m["body"]) <= w.FORM_MAX_WORDS_WITH_LINE and check_form_message(m["body"]).ok
    assert linked(ctx) is None                         # the writer only reads; the checker makes the link


def test_new_firm_gets_the_line_by_exact_name_and_office_postcode(ctx, dec16):
    blocks(ctx, AGENT + " SUITE 4 MARKET HOUSE", 12, PC)        # care-of label with the address after the name
    agent(ctx, AGENT, 12)
    fid = firm(ctx, company_no=None)                   # no number known; its postcode is the agent's office
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=12)
    fid2 = firm(ctx, domain="fowler2.test", company_no="11111111", postcode="SW1A 1AA")
    register(ctx, "11111111", "F AND S HOLDINGS LIMITED", PC)          # its company is registered at the office
    assert w.block_count_line(ctx, f(ctx, fid2)) == LINE.format(n=12)       # the registered postcode counts too
    assert [h for _, h in R.strict_agents(ctx.db, f(ctx, fid2))] == [R.STRICT_POSTCODE]


def test_exact_name_and_the_agents_own_registered_postcode(ctx, dec16):
    blocks(ctx, AGENT, 7, "N1 9ZZ")                    # its block companies are registered at another address
    register(ctx, NO, AGENT, PC)                       # its own company, registered at the firm's postcode
    agent(ctx, AGENT, 7)
    fid = firm(ctx, company_no=None)                   # number unknown: exact name + registered postcode
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=7)
    assert [h for _, h in R.strict_agents(ctx.db, f(ctx, fid))] == [R.STRICT_REGISTERED]
    elsewhere = firm(ctx, domain="fowler9.test", company_no=None, postcode="E1 1AA")
    assert w.block_count_line(ctx, f(ctx, elsewhere)) is None                  # same name, another postcode
    register(ctx, "66666666", "FOWLER AND SPENCELEY PROPERTY MANAGEMENT LIMITED", "M1 1AA")   # a second such company:
    assert w.block_count_line(ctx, f(ctx, fid)) is None                        # which one is the agent? no line


# ---------------------------------------------------------------- never a name alone
def test_same_name_elsewhere_gets_no_line(ctx, dec16):
    blocks(ctx, AGENT, 12, PC)
    register(ctx, NO, AGENT, PC)
    agent(ctx, AGENT, 12)
    fid = firm(ctx, company_no="22222222", postcode="N1 9ZZ")       # same name, another number, another postcode
    assert w.block_count_line(ctx, f(ctx, fid)) is None
    m = first_form(ctx, fid)
    assert m["personal_line"] == 0 and "Companies House" not in m["body"]
    nothing = firm(ctx, domain="fowler3.test", company_no=None, postcode=None)   # the name only
    assert w.block_count_line(ctx, f(ctx, nothing)) is None
    assert R.link_at_check(ctx, f(ctx, fid), "22222222", [AGENT], ["N1 9ZZ"]) == [] and linked(ctx) is None
    assert R.link_at_check(ctx, f(ctx, nothing), None, [AGENT], []) == [] and linked(ctx) is None


def test_virtual_office_postcode_is_no_proof(ctx, dec16):
    blocks(ctx, AGENT, 12, "WC2H 9JQ")                 # 71-75 Shelton Street: thousands of companies
    agent(ctx, AGENT, 12)
    fid = firm(ctx, company_no=None, postcode="WC2H 9JQ")
    assert w.block_count_line(ctx, f(ctx, fid)) is None


def test_two_companies_with_the_agents_name_only_the_one_at_its_office(ctx, dec16):
    blocks(ctx, AGENT, 12, PC)
    register(ctx, NO, AGENT, PC)
    register(ctx, "33333333", "FOWLER AND SPENCELEY PROPERTY MANAGEMENT LIMITED", "M1 1AA")    # same key, Manchester
    agent(ctx, AGENT, 12)
    other = firm(ctx, domain="fowler-north.test", company_no="33333333", postcode="M1 1AA")
    assert w.block_count_line(ctx, f(ctx, other)) is None
    ours = firm(ctx, postcode=None)
    assert w.block_count_line(ctx, f(ctx, ours)) == LINE.format(n=12)


def test_two_blocks_flag_off_and_another_firms_agent(ctx, dec16, monkeypatch):
    blocks(ctx, AGENT, 2, PC)
    register(ctx, NO, AGENT, PC)
    agent(ctx, AGENT, 2)
    fid = firm(ctx)
    assert w.block_count_line(ctx, f(ctx, fid)) is None                    # 2 block companies: no line
    ctx.db.execute("UPDATE ch_agents SET blocks=12")
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=12)
    other = firm(ctx, name="Some Other Agents Ltd", domain="other.test", company_no="44444444", postcode="E1 1AA")
    ctx.db.execute("UPDATE ch_agents SET firm_id=?", (other,))              # linked to another company: not ours
    assert w.block_count_line(ctx, f(ctx, fid)) is None
    assert R.link_at_check(ctx, f(ctx, fid), NO, [], [PC]) == [] and linked(ctx) == other    # never taken over
    ctx.db.execute("UPDATE ch_agents SET firm_id=NULL")
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: False if k == ("contact_rules", "block_count_line")
                        else real(self, *k, default=default))
    assert w.block_count_line(ctx, f(ctx, fid)) is None                    # switch off


def test_a_name_variant_folded_into_the_agent_uses_the_agents_count(ctx, dec16):
    blocks(ctx, "COMMON GROUND", 3, PC, prefix="C")
    blocks(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT", 9, PC, prefix="D")
    main = agent(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT", 12)
    var = agent(ctx, "COMMON GROUND", 3)
    ctx.db.execute("UPDATE ch_agents SET state='merged', merged_into=? WHERE key=?", (main, var))
    fid = firm(ctx, name="Common Ground", domain="commonground.test", company_no=None)
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=12)
    assert [(a["key"], how) for a, how in R.strict_agents(ctx.db, f(ctx, fid))] == [(main, R.STRICT_POSTCODE)]


# ---------------------------------------------------------------- the checker links at its corporate step
def test_link_at_check_marks_the_agent_and_logs_it(ctx):
    blocks(ctx, AGENT, 5, PC)
    register(ctx, NO, AGENT, PC)
    agent(ctx, AGENT, 5, state="new")                  # not looked up yet: linked now, no lookup wasted later
    fid = firm(ctx, postcode=None)
    out = R.link_at_check(ctx, f(ctx, fid), NO, [], [])
    assert out == [{"key": KEY, "blocks": 5, "how": "company number"}]
    a = ctx.db.one("SELECT firm_id, state FROM ch_agents WHERE key=?", (KEY,))
    assert (a["firm_id"], a["state"]) == (fid, "done")
    ev = ctx.db.one("SELECT firm_id, data FROM events WHERE type='agent_relinked'")
    assert ev["firm_id"] == fid and json.loads(ev["data"])["how"] == "company number (check)"
    assert R.link_at_check(ctx, f(ctx, fid), NO, [], [])[0]["already"] is True       # idempotent, logged once
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='agent_relinked'") == 1
    agents.refresh(ctx, force=True)                    # the agents job keeps the link
    assert linked(ctx) == fid


ARCH = "ARCHMARK ABODES LTD"


def test_checker_links_by_company_number_and_the_first_form_carries_the_line(ctx, web, dec16):
    """Through the whole checker: 'Archmark' (Ray's list name) is proved as ARCHMARK ABODES LTD (12345678)."""
    site(web)
    register(ctx, CH_NO, ARCH, "SE1 1AA")
    key = agent(ctx, ARCH, 12)
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert linked(ctx, key) == fid                                          # old: None until the agents job ran
    assert event(ctx, fid, "verified")["ch_agent_link"] == [{"key": key, "blocks": 12, "how": "company number"}]
    m = first_form(ctx, fid)
    assert m["personal_line"] == 1 and LINE.format(n=12) in m["body"]


def test_checker_links_by_registered_name_and_office_postcode(ctx, web):
    site(web)
    blocks(ctx, ARCH + " 10 UNION STREET", 4, "SE1 1AA")    # block companies care of it at the site's postcode
    key = agent(ctx, ARCH, 4)
    fid = add(ctx)                                           # 'Archmark': the registered name is the agent's
    assert check_firm(ctx, fid) == "verified"
    assert linked(ctx, key) == fid
    assert event(ctx, fid, "verified")["ch_agent_link"][0]["how"] == R.STRICT_POSTCODE


def test_checker_never_links_a_same_name_agent_elsewhere(ctx, web):
    site(web)
    blocks(ctx, ARCH, 4, "N1 9ZZ")                            # same name, its blocks registered in Islington
    key = agent(ctx, ARCH, 4)
    fid = add(ctx)
    assert check_firm(ctx, fid) == "verified"
    assert linked(ctx, key) is None and "ch_agent_link" not in event(ctx, fid, "verified")


# ---------------------------------------------------------------- rotation forms (switch, OFF by default)
def _rotation_on(monkeypatch, on=True):
    from leadbot.limits import Limits
    real = Limits.get
    monkeypatch.setattr(Limits, "get", lambda self, *k, default=None: on if k == (
        "contact_rules", "block_count_line_rotation") else real(self, *k, default=default))


def test_rotation_carries_the_line_only_when_switched_on(ctx, dec16, monkeypatch):
    assert ctx.limits.get("contact_rules", "block_count_line_rotation") is False         # OFF: Ray's call
    blocks(ctx, AGENT, 60, PC)
    register(ctx, NO, AGENT, PC)
    agent(ctx, AGENT, 60)
    fid = firm(ctx)
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "rotation", "form"),))
    assert m["status"] == "drafted" and m["personal_line"] == 0 and "Companies House" not in m["body"]
    _rotation_on(monkeypatch)
    more = LINE.format(n="more than 50")
    seen = set()
    for _ in range(8):
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, fid, "rotation", "form"),))
        assert m["status"] == "drafted", (m["variant"], m["blocked_reason"])
        assert m["personal_line"] == 1 and more in m["body"], m["variant"]
        assert m["body"].index(more) < m["body"].index("\n\n", m["body"].index("Hello,\n\n") + 8)   # 1st paragraph
        assert w.words_before_signoff(m["body"]) <= w.FORM_MAX_WORDS_WITH_LINE and check_form_message(m["body"]).ok
        ctx.db.execute("UPDATE messages SET status='sent' WHERE id=?", (m["id"],))
        seen.add(m["variant"])
    assert seen & set(w.ROTATION_PRO_VARIANTS) and seen & set(w.ROTATION_VARIANTS)    # both sets live ('both')
    small = firm(ctx, name="Quill Lettings Ltd", domain="quill.test", company_no="55555555", postcode="E2 2BB")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (w.write_message(ctx, small, "rotation", "form"),))
    assert m["personal_line"] == 0 and "Companies House" not in m["body"]          # no blocks: as before
    assert w.words_before_signoff(m["body"]) <= w.FORM_MAX_WORDS


# ---------------------------------------------------------------- lead 16 Dec: the line needs STRICT proof
def test_agents_job_links_only_by_strict_proof(ctx, dec16):
    blocks(ctx, AGENT, 5, PC)
    named = firm(ctx, company_no=None, postcode="E1 1AA")           # the agent's exact name, nothing else
    agents.refresh(ctx, force=True)
    a = ctx.db.one("SELECT firm_id, state, link_how FROM ch_agents WHERE key=?", (KEY,))
    assert a["firm_id"] is None and a["state"] == "done"            # old: linked by name; now no link, no lookup
    assert w.block_count_line(ctx, f(ctx, named)) is None
    ctx.db.execute("UPDATE firms SET postcode=? WHERE id=?", (PC, named))     # the agent's office postcode: proof
    ctx.db.kv_set("ch_agents_refreshed", "")
    agents.refresh(ctx, force=True)
    a = ctx.db.one("SELECT firm_id, link_how FROM ch_agents WHERE key=?", (KEY,))
    assert (a["firm_id"], a["link_how"]) == (named, "name + office postcode (refresh)")
    assert w.block_count_line(ctx, f(ctx, named)) == LINE.format(n=5)


def test_existing_links_are_kept_and_flagged_once(ctx, dec16):
    blocks(ctx, AGENT, 5, PC)
    register(ctx, NO, AGENT, PC)
    proved = firm(ctx, postcode=None)                                # its company number proves it
    agent(ctx, AGENT, 5, firm_id=proved)
    blocks(ctx, "RISE4", 4, "W12 7AA", prefix="R")
    rise = firm(ctx, name="RISE4 LTD", domain="rise4.test", company_no="15540914", postcode="OX29 4SX")
    agent(ctx, "RISE4", 4, firm_id=rise)                             # live 16 Dec: linked by name only
    blocks(ctx, "OAKWOOD ESTATES", 3, "SE1 1AA", prefix="O")
    other = firm(ctx, name="Some Lettings Ltd", domain="some.test", company_no=None, postcode="E9 9ZZ")
    agent(ctx, "OAKWOOD ESTATES", 3, firm_id=other)                  # linked by some other path, unprovable
    from leadbot.finder.agent_relink import flag_links
    assert flag_links(ctx, force=True) == {"strict": 1, "name_only": 1, "unproved": 1}
    hows = {r["key"]: (r["firm_id"], r["link_how"]) for r in ctx.db.all("SELECT key, firm_id, link_how FROM ch_agents")}
    assert hows[KEY] == (proved, "company number (re-proved)")
    assert hows["rise4"] == (rise, "name_only") and hows["oakwood estates"] == (other, "unproved")   # links kept
    assert w.block_count_line(ctx, f(ctx, proved)) == LINE.format(n=5)
    assert w.block_count_line(ctx, f(ctx, rise)) is None and w.block_count_line(ctx, f(ctx, other)) is None
    assert flag_links(ctx) is None                                   # once (kv flag)


def test_checker_proof_upgrades_a_name_only_link(ctx, dec16):
    blocks(ctx, AGENT, 6, PC)
    fid = firm(ctx, company_no=None)
    agent(ctx, AGENT, 6, firm_id=fid)
    ctx.db.execute("UPDATE ch_agents SET link_how='name_only'")
    assert R.line_blocks(ctx.db, f(ctx, fid)) == 6                   # the matcher proves it when writing anyway
    ctx.db.execute("UPDATE firms SET postcode='E1 1AA' WHERE id=?", (fid,))
    assert w.block_count_line(ctx, f(ctx, fid)) is None              # name-only link, no proof now: no line
    out = R.link_at_check(ctx, f(ctx, fid), None, [], [PC])          # the site shows the office postcode
    assert out[0]["already"] and ctx.db.scalar("SELECT link_how FROM ch_agents") == "name + office postcode (check)"
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=6)


def test_relink_name_steps_never_give_the_line(ctx, dec16):
    blocks(ctx, AGENT, 8, "N1 9ZZ")
    fid = firm(ctx, company_no=None, postcode="E1 1AA")
    agent(ctx, AGENT, 8)
    R.ensure(ctx)
    R._mark(ctx, KEY, "linked: exact name", fid)                     # LEAD3's ladder, 'exact name' step
    assert ctx.db.scalar("SELECT link_how FROM ch_agents WHERE key=?", (KEY,)) == "relink: exact name"
    assert linked(ctx) == fid and w.block_count_line(ctx, f(ctx, fid)) is None


def test_fold_carries_the_links_flag(ctx, dec16):
    from leadbot.finder import agent_fold
    blocks(ctx, "COMMON GROUND", 3, PC, prefix="C")
    blocks(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT", 9, "SE1 1AA", prefix="D")
    main = agent(ctx, "COMMON GROUND ESTATE & PROPERTY MANAGEMENT", 9)
    var = agent(ctx, "COMMON GROUND", 3)
    fid = firm(ctx, name="Common Ground", domain="cg.test", company_no=None, postcode="E1 1AA")
    ctx.db.execute("UPDATE ch_agents SET firm_id=?, link_how='name + office postcode (check)' WHERE key=?", (fid, var))
    agent_fold.apply(ctx)
    r = ctx.db.one("SELECT firm_id, link_how, blocks FROM ch_agents WHERE key=?", (main,))
    assert (r["firm_id"], r["link_how"], r["blocks"]) == (fid, "name + office postcode (check)", 12)
    assert w.block_count_line(ctx, f(ctx, fid)) == LINE.format(n=12)
