"""SOURCES-ON2 17 Dec (live 'finder.cqc --measure' after release 1849): the CQC source kept national care-home chains
split into several provider companies (Bupa, Signature, Bondcare, Porthaven, Avery ...), because 'groups of 10+' was
counted per provider and only over its homes in our area. A group is now counted over all its care homes in England -
by provider, by CQC Brand ID and by the group's website domain; providers waiting from an earlier load that the new
rules drop are closed (never deleted, never added)."""
import pytest

from leadbot.finder import cqc as Q
from tests.test_blockb_cqc import ods

HEAD = ["Location ID", "Care home?", "Care homes beds", "Location Postal Code", "Location Web Address", "Brand ID",
        "Provider ID", "Provider Name", "Provider Type/Sector", "Provider Ownership Type",
        "Provider Companies House Number", "Provider Charity Number", "Provider HQ Postal Code",
        "Provider Web Address"]


def loc(lid, pid, name, pc="SE1 7PB", web=None, brand="-", co="01234567", beds="40"):
    web = web if web is not None else f"www.{name.lower().replace(' ', '')}.co.uk"
    return [lid, "Y", beds, pc, "", brand, pid, name, "Social Care Org", "Organisation", co, "", pc, web]


ROWS = (
    [loc("A1", "P1", "Rosewood Care"), loc("A2", "P1", "Rosewood Care")]                         # independent: kept
    # a national provider: 3 homes here, 9 more in the north -> 12 in all
    + [loc(f"N{i}", "P2", "National Care Ltd", pc="SE5 9AA" if i < 3 else "LS1 4DY") for i in range(12)]
    # one chain, two provider companies, one website: 6 + 5 homes, all in our area
    + [loc(f"S{i}", "P3", "Chain Opco 1 Ltd", web="www.chaincare.co.uk", co="01111111") for i in range(6)]
    + [loc(f"T{i}", "P4", "Chain Opco 2 Ltd", web="www.chaincare.co.uk", co="02222222") for i in range(5)]
    # one brand, two provider companies with their own sites: 7 + 4 homes
    + [loc(f"B{i}", "P5", "Brand Homes North Ltd", brand="BD123", co="03333333") for i in range(7)]
    + [loc(f"C{i}", "P6", "Brand Homes South Ltd", brand="BD123", co="04444444") for i in range(4)]
)


@pytest.fixture
def file(tmp_path):
    p = tmp_path / "locations.ods"
    p.write_bytes(ods([HEAD] + ROWS))
    return p


def test_chains_are_counted_over_all_their_homes_by_provider_brand_and_website(ctx, file):
    counts, skipped = [0] * len(Q.STEPS), {}
    kept = Q.read(file, Q.cfg(ctx), counts, skipped)
    assert [k["name"] for k in kept] == ["Rosewood Care"]            # old code: all five providers kept
    assert kept[0]["homes"] == 2 and kept[0]["group_homes"] == 2
    assert skipped["groups of 10+ care homes"] == 5
    assert skipped["of which a brand / website group of several providers"] == 4   # P2 is one provider of 12


def test_a_reload_with_new_rules_closes_waiting_chain_providers(ctx, file, monkeypatch):
    Q.ensure_table(ctx)
    for pid, name in (("P1", "Rosewood Care"), ("P3", "Chain Opco 1 Ltd")):      # waiting from the first load
        ctx.db.execute("INSERT INTO cqc_providers(provider_id, name, company_no, area, web, homes, beds) "
                       "VALUES (?,?,?,?,?,?,?)", (pid, name, "01234567", "SE", "https://x.co.uk/", 2, 80))
    ctx.db.kv_set("cqc_loaded_on", ctx.now().date().isoformat())                 # loaded today with the old rules
    assert Q._due(ctx, Q.cfg(ctx)) is True                                        # new rules: read once more
    monkeypatch.setattr(Q, "file_url", lambda ctx, c: ("https://www.cqc.org.uk/x.ods", "test"))
    got = {}

    def dl(ctx, url, dest, source, max_bytes, kv_prefix=None, force=False):
        got["force"] = force
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(file.read_bytes())
        return dest, "ok"
    monkeypatch.setattr(Q.rf, "download", dl)
    out = Q.load(ctx)
    assert "kept" in out, out
    assert got["force"] is True and out["kept"] == 1                              # an unchanged file is read too
    st = {r["provider_id"]: (r["state"], r["result"]) for r in ctx.db.all("SELECT * FROM cqc_providers")}
    assert st["P1"][0] == "new"
    assert st["P3"][0] == "done" and "group of 10+" in st["P3"][1]                # closed, not deleted
    assert Q._due(ctx, Q.cfg(ctx)) is False                                       # once


# ---------------------------------------------------------------- subcontract judge: policy pages are no invitation
def test_a_supplier_code_of_conduct_is_not_a_subcontractor_page():
    from leadbot.checker import subcontract as S
    text = "Planned maintenance nationwide. Plumbing, electrical, roofing and carpentry."
    policy = '<a href="/supplier-code-of-conduct">Supplier Code of Conduct</a><a href="/modern-slavery">Modern Slavery</a>'
    v = S.judge("Nine Example Ltd", "", text, [("https://nine.example/", policy)])
    assert not any(s.startswith("subcontract page") for s in v.signals) and not v.lead      # old code: a lead
    invite = '<a href="/subcontractors">Become a subcontractor</a>'
    v = S.judge("Nine Example Ltd", "", text, [("https://nine.example/", invite)])
    assert v.lead and any(s.startswith("subcontract page") for s in v.signals)


# ---------------------------------------------------------------- switched on: the first load does not wait 12 hours
def test_switched_on_sources_are_urgent_until_their_first_load(ctx):
    import leadbot.main as m
    from leadbot.finder import schools
    assert Q.enabled(ctx) and schools.enabled(ctx)                     # both on in the repo's files
    assert Q.pending(ctx) is True and schools.pending(ctx) is True      # never loaded -> urgent (old code: False)
    assert m._cqc_urgent(ctx) and m._schools_urgent(ctx)
    today = ctx.now().date().isoformat()
    ctx.db.kv_set("cqc_loaded_on", today)
    ctx.db.kv_set("cqc_rules", Q.RULES_VERSION)
    ctx.db.kv_set("schools_loaded_on", today)
    Q.ensure_table(ctx)
    schools.ensure_table(ctx)
    assert Q.pending(ctx) is False and schools.pending(ctx) is False   # loaded, nothing waiting: not urgent
    ctx.tunables.set(["finder", "cqc"], {"enabled": False}, "test")
    ctx.db.kv_set("cqc_loaded_on", "")
    assert Q.pending(ctx) is False                                      # off: never urgent
