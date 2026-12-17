"""ENH-A 17 Dec - firms that are no lead, from Ray's 16 Dec sales@ inbox (fake names / pages only):
  - a security / guarding firm labelled 'housing association' (H&T EXPERTS, SIC 68320) -> rejected (oddities 'security');
  - a firm in Alton (GU34, Hampshire) passed as 'near' because GU is a postcode area we cover -> Hampshire / Oxfordshire /
    Suffolk districts inside our postcode areas are outside (rules.OUT_DISTRICTS);
  - building / home-buyer surveyors: OPEN DECISION, the rule is built OFF (fixflags 'drop_surveyors');
  - what the lead plan targets on purpose stays: fire risk assessors, asbestos / damp surveyors, serviced accommodation
    operators (finders / operators segments), estates in Berkshire; home-care agencies and the Royal Parks were already
    dropped by earlier rules (kept here as regressions)."""
import pytest

from leadbot.checker import firm_types, fixflags, oddities, rules


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(fixflags, "ON", dict(fixflags.ON))


def judge(name, head="", seg="core", ftype="housing association"):
    return oddities.judge(name, head, seg, ftype)[0]


# ---------------------------------------------------------------- security / guarding firms
@pytest.mark.parametrize("name,head", [
    ("H&T EXAMPLE LIMITED", "H&T Example | Professional Security Services in London | Manned Guarding"),
    ("ACME SECURITY SERVICES LTD", ""),
    ("OAK GUARDING LTD", "Door supervisors, mobile patrols and keyholding across London"),
    ("ELM PROTECT LTD", "SIA-licensed security officers for construction sites"),
])
def test_security_firms_are_not_leads(name, head):
    assert judge(name, head) == "reject"
    act, why, _s, _t = oddities.judge(name, head, "core", "housing association")
    assert "security" in why


@pytest.mark.parametrize("name,head", [
    ("SECURE BLOCK MANAGEMENT LTD", "Block management in Croydon"),
    ("OAK PROPERTY MANAGEMENT LTD", "Property management, lettings and site security for our blocks"),
    ("SECURUS LETTINGS LTD", "Letting agent in Enfield"),
])
def test_property_managers_with_security_words_stay(name, head):
    assert judge(name, head, "core", "property management firm") != "reject"


def test_security_rule_has_its_own_switch():
    fixflags.ON["security_firms"] = False
    assert judge("ACME SECURITY SERVICES LTD") != "reject"


# ---------------------------------------------------------------- surveyors: OPEN DECISION, OFF
@pytest.mark.parametrize("name,head", [
    ("EXAMPLE SURVEYING LTD", "Chartered building surveyors in London"),
    ("LIMA EXAMPLE SURVEYS LTD", "Home buyer surveys and RICS Level 2 reports"),
    ("OLIVER EXAMPLE SURVEYORS", ""),
])
def test_surveyors_stay_leads_until_ray_decides(name, head):
    assert fixflags.ON["drop_surveyors"] is False
    assert judge(name, head, "finders", "building surveyor") != "reject"
    fixflags.ON["drop_surveyors"] = True
    assert judge(name, head, "finders", "building surveyor") == "reject"


@pytest.mark.parametrize("name,head", [("EXAMPLE DAMP SURVEYS LTD", "Damp and mould surveys"),
                                       ("EXAMPLE ASBESTOS SURVEYS LTD", "Asbestos surveys and management"),
                                       ("EXAMPLE DRAINAGE LTD", "CCTV drain surveys")])
def test_finder_surveyors_are_never_dropped_by_the_surveyor_switch(name, head):
    fixflags.ON["drop_surveyors"] = True
    assert judge(name, head, "finders", "damp surveyor") != "reject"


# ---------------------------------------------------------------- districts outside Ray's area
@pytest.mark.parametrize("pc", ["GU34 1AA", "GU341AA", "gu34 1aa", "GU14 6AB", "GU51 3XY", "RG21 4AA", "RG27 9ZZ",
                                "RG9 1AB", "CO10 2AB", "GU34"])
def test_hampshire_oxfordshire_suffolk_districts_are_outside(pc):
    assert rules.postcode_closeness(pc) == 0.0 and rules.out_district(pc)


@pytest.mark.parametrize("pc,want", [("GU1 1AA", 0.8), ("GU12 5AB", 0.8), ("GU15 3AA", 0.8), ("GU47 0AA", 0.8),
                                     ("RG1 1AA", 0.8), ("RG14 1AA", 0.8), ("RG18 9AA", 0.8), ("RG20 7AA", 0.8),
                                     ("CO1 1AA", 0.5), ("E1 6AN", 1.0), ("SW1A 1AA", 1.0), ("GU3", 0.8)])
def test_our_districts_keep_their_closeness(pc, want):
    assert rules.postcode_closeness(pc) == want and rules.out_district(pc) is None


def test_an_alton_firm_is_outside_but_a_london_branch_keeps_it():
    assert rules.best_area(["GU34 1AA"], [], "")[0] == 0.0
    assert rules.best_area(["GU34 1AA", "SE1 7PB"], [], "")[0] == 1.0


def test_district_switch():
    fixflags.ON["area_county_districts"] = False
    assert rules.postcode_closeness("GU34 1AA") == 0.8


# ---------------------------------------------------------------- what the plan targets stays; earlier drops hold
@pytest.mark.parametrize("name,head,seg,ftype", [
    ("ORA EXAMPLE ASBESTOS MANAGEMENT LIMITED", "Asbestos surveys in Chelmsford", "finders", "asbestos surveyor"),
    ("NOOR EXAMPLE FIRE ENGINEERING LTD", "Fire risk assessments for blocks of flats", "finders", "fire risk assessor"),
    ("EXAMPLE STAYS LTD", "Serviced accommodation management", "operators", "serviced accommodation operator"),
    ("EXAMPLE ESTATES LIMITED", "A family estate: farming, village houses and cottages to let", "core",
     "estate farming and property business"),
])
def test_planned_targets_stay(name, head, seg, ftype):
    assert judge(name, head, seg, ftype) != "reject"


def test_earlier_drops_hold():
    assert judge("CITY EXAMPLE CARERS LTD", "Home care in North London") == "reject"
    v = firm_types.early(None, "THE ROYAL PARKS LIMITED", ["royalparks.org.uk"])
    assert v.drop and v.key == "public_body"


# ---------------------------------------------------------------- the one-time re-judge (v3) of verified firms
def _vfirm(ctx, name, domain, postcode=None, **kw):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, segment, firm_type, postcode, score, "
                        "channel) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (name, domain, f"https://{domain}/", "seed", "verified", kw.get("segment", "core"),
                         kw.get("firm_type", "property management firm"), postcode, 0.5, "form"))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


def _site(strong, postcodes=(), text=""):
    from types import SimpleNamespace
    return SimpleNamespace(strong=strong, scan=text or strong, postcodes=list(postcodes), pc_more={}, domains=set())


def test_rejudge_v3_drops_security_firms_and_out_of_county_firms_only(ctx):
    from leadbot.checker import rejudge as RJ
    assert RJ.VERSION >= "3"
    sec = _vfirm(ctx, "H&T EXAMPLE LIMITED", "htexample.uk", "WC2H 9JQ", firm_type="housing association")
    assert RJ.verdict(ctx, sec, _site("Security services London | Manned guarding and door supervisors"))[0] == \
        "not_property"
    alton = _vfirm(ctx, "EXAMPLE CORP LIMITED", "examplecorp.co.uk", "GU34 1AA")
    rule, why = RJ.verdict(ctx, alton, _site("Property management in Alton", ["GU34 1AA"]))
    assert rule == "out_district" and "Hampshire (GU34)" in why
    branch = _vfirm(ctx, "EXAMPLE TWO LIMITED", "exampletwo.co.uk", "GU34 1AA")
    assert RJ.verdict(ctx, branch, _site("Lettings and property management", ["GU34 1AA", "SE1 7PB"])) == (None, None)
    guildford = _vfirm(ctx, "EXAMPLE THREE LIMITED", "examplethree.co.uk", "GU1 1AA")
    assert RJ.verdict(ctx, guildford, _site("Block management in Guildford", ["GU1 1AA"])) == (None, None)
    asb = _vfirm(ctx, "EXAMPLE ASBESTOS LTD", "exampleasb.co.uk", "CM1 1AA", segment="finders",
                 firm_type="asbestos surveyor")
    assert RJ.verdict(ctx, asb, _site("Asbestos surveys in Chelmsford", ["CM1 1AA"])) == (None, None)
