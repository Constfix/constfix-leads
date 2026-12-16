"""Lead 16 Dec (research R3 round 7): #3305 'Arcadia Law Ltd' sat in tomorrow's first 40 at client_fit 3 as a block /
estate manager - the checker's AI typed it 'managing agent' and its site's text about residents' management companies
read as 'manages ~9 blocks/developments'. Law, accountancy and company-secretarial firms act FOR block companies
(registered office, company secretary, lease work); they never get block-manager credit (client_fit +2, the big-group
point from block counts, the checker's 1.4 boost, the big-manager email lane, 'the blocks you manage', the Companies
House block line, the potential score's block count). They keep the rest of their fit."""
import json

import pytest

from leadbot.checker import activity as A
from leadbot.checker import big_managers as bm
from leadbot.checker import potential as P
from leadbot.checker import rules
from leadbot.checker.pro_firms import firm_reason, pro_reason
from leadbot.finder import value as V
from leadbot.outreach_mail import client_fit as CF
from leadbot.outreach_mail import writer as w
from leadbot.outreach_mail.sender import candidates
from tests.test_send_order import firm, live  # noqa: F401  fixtures

ARCADIA_WHY = "manages ~9 blocks/developments · active: filed at Companies House (May 2026)"


def _set(ctx, fid, **cols):
    ctx.db.execute(f"UPDATE firms SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), fid))


def _row(ctx, fid):
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def _strict_agent(ctx, fid, n, label):
    from leadbot.finder import agents
    agents.ensure_table(ctx)
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, state, firm_id, link_how) VALUES (?,?,?,?,?,?)",
                   (agents.akey(label), label, n, "done", fid, "company number (check)"))


# ---------------------------------------------------------------- who counts
@pytest.mark.parametrize("name, ftype, sics", [
    ("Arcadia Law Ltd", "managing agent", ()),
    ("Smith & Co Solicitors LLP", "", ()),
    ("Burgess Chartered Accountants", "block manager", ()),
    ("Property Law Partners Ltd", "", ()),
    ("XYZ Company Secretarial Services Ltd", "", ()),
    ("Fortress Registrars Ltd", None, ()),
    ("Prime Formations Ltd", "", ()),
    ("Acme Ltd", "managing agent", ["69102"]),
    ("Acme Ltd", "", ["69201"]),
    ("Acme Ltd", "registered office services", ["82990"]),
    ("Acme Ltd", "legal services", ()),
])
def test_law_accountancy_and_secretarial_firms_are_recognised(name, ftype, sics):
    assert pro_reason(name, ftype, sics)


@pytest.mark.parametrize("name, ftype, sics", [
    ("Residential Block Management Ltd", "block management", ()),
    ("ABC Block Management & Company Secretarial Ltd", "block management", ()),   # block managers do RMC cosec
    ("Law & Co Estate Management", "block management", ()),
    ("Lawrence Property Management", "managing agent", ()),
    ("Knight Frank LLP", "managing agent", ()),
    ("Hurford Salvi Carr", "managing agent", ["68320"]),
    ("Acme Ltd", "", ["82990"]),                                                     # 82990 alone: no
    ("Acme Lettings Ltd", "registered office services", ["82990", "68320"]),
])
def test_real_managing_agents_are_not(name, ftype, sics):
    assert pro_reason(name, ftype, sics) is None


# ---------------------------------------------------------------- client_fit (the live #3305)
def test_arcadia_law_gets_no_block_manager_credit_but_keeps_its_other_fit():
    f = {"name": "Arcadia Law Ltd", "firm_type": "managing agent", "potential_why": ARCADIA_WHY, "year": 2016,
         "check_score": 0.812, "ch_blocks": 0, "big_blocks": None, "portals": set(), "sic68320": False}
    fit, parts = CF.score(f)
    assert fit == 1 and "block / estate manager" not in parts          # old: 3 (+2 block / estate manager)
    assert "incorporated 2016" in parts and any(p.startswith("not a block manager") for p in parts)
    real = dict(f, name="Arcadia Block Management Ltd")
    assert CF.score(real)[0] == 3 and "block / estate manager" in CF.score(real)[1]


def test_an_accountant_care_of_block_companies_gets_no_block_or_big_group_points():
    f = {"name": "Rayner Essex Chartered Accountants", "firm_type": "", "ch_blocks": 25, "big_blocks": 25,
         "check_score": 0.9, "portals": set()}
    fit, parts = CF.score(f, big_min=20)
    assert fit == 0 and "Ray's big group" not in parts                 # old: 3 (+2 block, +1 big group)
    assert CF.score(dict(f, portals={"fixflo"}), big_min=20)[1].count("Ray's big group") == 1   # a portal still counts


def test_facts_read_the_name_and_the_stored_sic_codes(live):
    law = firm(live, "Arcadia Law Ltd", "arcadialaw.test", pot=0.7, check=0.812, score=0.812)
    _set(live, law, firm_type="managing agent", potential_why=ARCADIA_WHY)
    plain = firm(live, "Harwood Partners Ltd", "harwood.test", pot=0.7, check=0.812, score=0.812)
    _set(live, plain, firm_type="managing agent", potential_why=ARCADIA_WHY)
    live.db.log_event("verified", plain, "checker", {"activity": {"signs": ["x"], "ch": {"created": "2016-03-01",
                                                                                          "sic": ["69102"]}}})
    block = firm(live, "Pineflat Block Management", "pineflat.test", pot=0.5, check=0.6, score=0.6)
    _set(live, block, firm_type="block management")
    fx = CF.facts(live, [law, plain, block])
    assert fx[law]["name"] == "Arcadia Law Ltd" and fx[plain]["sics"] == ["69102"]
    assert [CF.score(fx[i])[0] for i in (law, plain, block)] == [0, 1, 2]   # old: 2, 3, 2
    order = [fid for fid, _ in candidates(live, 10)]
    assert order.index(block) < order.index(law) and order.index(block) < order.index(plain)


# ---------------------------------------------------------------- block counts / the big-manager lane / wording
@pytest.mark.email_live                                           # live settings: 20+ blocks = big manager
def test_block_count_ignores_a_law_firms_site_text_and_its_block_companies(ctx):
    text = "We manage 40 blocks of flats for residents' management companies across London."
    law = ctx.db.insert("INSERT INTO firms(source, name, domain, status, firm_type, big_blocks) VALUES "
                        "('test','Arcadia Law Ltd','arcadialaw.test','verified','managing agent', 30)")
    real = ctx.db.insert("INSERT INTO firms(source, name, domain, status, firm_type) VALUES "
                         "('test','Quillbrook Block Management Ltd','quillbrook.test','verified','block management')")
    _strict_agent(ctx, law, 30, "ARCADIA LAW LTD")
    _strict_agent(ctx, real, 30, "QUILLBROOK BLOCK MANAGEMENT LTD")
    assert bm.block_count(ctx.db, _row(ctx, law), text) == (0, "")            # old: 40 from its site
    assert bm.block_count(ctx.db, _row(ctx, real), text)[0] == 40
    assert bm.ch_blocks(ctx.db, _row(ctx, law)) == 0 and bm.ch_blocks(ctx.db, _row(ctx, real)) == 30
    assert not bm.is_big(ctx, _row(ctx, law)) and bm.is_big(ctx, dict(_row(ctx, real), big_blocks=30))
    assert not bm.manages_blocks(ctx, _row(ctx, law)) and bm.manages_blocks(ctx, _row(ctx, real))


def test_sic_from_the_stored_company_profile_counts(ctx):
    fid = ctx.db.insert("INSERT INTO firms(source, name, domain, status, firm_type, company_no) VALUES "
                        "('test','Harwood Partners Ltd','harwood.test','verified','managing agent','10043933')")
    assert firm_reason(ctx.db, _row(ctx, fid)) is None
    ctx.db.log_event("verified", fid, "checker", {"activity": {"ch": {"sic": ["69102"]}}})
    assert firm_reason(ctx.db, _row(ctx, fid))
    assert bm.block_count(ctx.db, _row(ctx, fid), "We manage 40 blocks of flats.") == (0, "")


@pytest.mark.email_live
def test_sweep_leaves_a_law_firm_care_of_block_companies_in_the_form_lane(ctx, monkeypatch):
    law = ctx.db.insert("INSERT INTO firms(source, name, domain, status, channel, firm_type, score) VALUES "
                        "('test','Weightmans Solicitors LLP','weightmans.test','verified','form','managing agent',0.8)")
    real = ctx.db.insert("INSERT INTO firms(source, name, domain, status, channel, firm_type, score) VALUES ('test',"
                         "'Quillbrook Block Management Ltd','quillbrook.test','verified','form','block management',0.8)")
    _strict_agent(ctx, law, 60, "WEIGHTMANS")
    _strict_agent(ctx, real, 25, "QUILLBROOK BLOCK MANAGEMENT LTD")
    for fid, dom in ((law, "weightmans.test"), (real, "quillbrook.test")):
        ctx.db.insert("INSERT INTO contacts(firm_id, email, is_generic, source_url, source_kind, "
                      "published_on_own_site, mx_ok) VALUES (?,?,1,?,'own_site',1,1)",
                      (fid, f"info@{dom}", f"https://{dom}/"))
    monkeypatch.setattr("leadbot.checker.contact_sendable", lambda c, x: True)
    res = bm.sweep(ctx)
    assert res["moved"] == 1 and res["looked"] == 1 and res["pro_firm"] == 1
    assert (_row(ctx, law)["channel"], _row(ctx, law)["big_blocks"]) == ("form", None)   # old: email, 60
    assert _row(ctx, real)["channel"] == "email"


def test_no_companies_house_block_line_for_a_law_firm(ctx):
    law = ctx.db.insert("INSERT INTO firms(source, name, domain, status, firm_type) VALUES "
                        "('test','D S Burge & Co Solicitors','dsburge.test','verified','managing agent')")
    real = ctx.db.insert("INSERT INTO firms(source, name, domain, status, firm_type) VALUES "
                         "('test','Quillbrook Block Management Ltd','quillbrook.test','verified','block management')")
    _strict_agent(ctx, law, 12, "D S BURGE & CO")
    _strict_agent(ctx, real, 12, "QUILLBROOK BLOCK MANAGEMENT LTD")
    assert w.block_count_line(ctx, _row(ctx, law)) is None                    # old: "Companies House lists 12 ..."
    assert "12 residents' block companies" in (w.block_count_line(ctx, _row(ctx, real)) or "")


# ---------------------------------------------------------------- the checker: boost and potential
def test_checker_boost_and_potential_skip_a_law_firm(ctx):
    ctx.db.execute("INSERT INTO firms(source, id, name, domain, status) VALUES "
                   "('test', 3305, 'Arcadia Law Ltd', 'arcadialaw.test', 'verified')")
    ctx.db.execute("INSERT INTO firms(source, id, name, domain, status) VALUES "
                   "('test', 3306, 'Arcadia Block Management Ltd', 'arcadiablocks.test', 'verified')")
    assert rules.block_manager_factor(ctx, "core", "managing agent", "", "", name="Arcadia Law Ltd") == 1.0
    assert rules.block_manager_factor(ctx, "core", "managing agent", "", "", name="Arcadia Block Management") > 1.0
    text = "We look after residents' management companies and manage 9 developments across Surrey."
    _, why_law = P.score(ctx.db, 3305, text)
    _, why_real = P.score(ctx.db, 3306, text)
    assert not any("blocks/developments" in r for r in why_law)              # old: 'manages ~9 blocks/developments'
    assert any("manages ~9 blocks/developments" in r for r in why_real)


def test_value_kind_and_profile_sic_codes():
    assert V.kind_of("managing agent", "core", name="Arcadia Law Ltd") != "block"
    assert V.kind_of("managing agent", "core", ch_blocks=5, name="Arcadia Law Ltd") != "block"
    assert V.kind_of("managing agent", "core", name="Arcadia Block Management") == "block"
    _, _, facts = A.ch_signals({"date_of_creation": "2016-03-01", "sic_codes": ["69102"]}, A.date(2026, 12, 16))
    assert facts["sic"] == ["69102"] and json.dumps(facts)


def test_the_ai_managing_agent_type_does_not_save_a_secretarial_name():
    assert pro_reason("XYZ Company Secretarial Services Ltd", "managing agent")
    assert pro_reason("Acme Lettings Ltd", "company secretarial services") is None


def test_a_law_type_on_a_property_name_is_the_ais_guess_not_proof():
    # live 16 Dec: 'LESTER DOMINIC ESTATE MANAGEMENT LTD', 'G PEERS PROPERTY LTD' typed 'probate solicitor'
    assert pro_reason("LESTER DOMINIC ESTATE MANAGEMENT LTD", "probate solicitor") is None
    assert pro_reason("WRENMORE ESTATES LTD", "conveyancing firm") is None
    assert pro_reason("MORGAN REED LIMITED", "probate solicitor")              # a neutral name: the type decides
    assert pro_reason("Lamberts Chartered Surveyors", "block manager") is None  # surveyors manage blocks
