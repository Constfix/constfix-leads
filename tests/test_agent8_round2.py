"""Agent 8 round 2: form message versions + retirement, plain-English check, firm types to drop / rank low."""
import json
from types import SimpleNamespace

import pytest

from leadbot import facts
from leadbot import variant_review as VR
from leadbot.checker import firm_types as FT
from leadbot.outreach_mail import writer as W

FACT = "I saw that Acme Block Management manages 40 blocks across Hackney and Islington."
VALS = {"fact": FACT, "intro": W.INTRO, "who": f"{W.INTRO}, already working for {W.CLIENTS}",
        "fixes": "fire doors, damp and mould and roofs"}


# ---------------------------------------------------------------- 1. the three new versions
@pytest.mark.parametrize("label", ["form-approved-4", "form-approved-5", "form-approved-6"])
def test_new_versions_are_honest_short_plain_and_named(label):
    p1, p2 = W.FORM_VARIANTS["approved_contractor"][label]
    body = W.compose("Sam", [p1.format(**VALS), p2.format(**VALS)], "form")
    chk = facts.check_form_message(body)
    assert chk.ok, chk.problems
    assert W.words_before_signoff(body) <= W.FORM_MAX_WORDS
    assert facts.reading_grade(facts._main_text(body)) <= 10
    assert "?" in p2 and label in W.VARIANT_NAMES


def test_writer_rotates_all_six_and_skips_retired(ctx):
    labels = list(W.FORM_VARIANTS["approved_contractor"])
    assert len(labels) == 6
    assert VR.active(ctx, labels) == labels
    ctx.db.kv_set(VR.KV, json.dumps(["form-approved-2", "form-approved-5"]))
    assert VR.active(ctx, labels) == ["form-approved-1", "form-approved-3", "form-approved-4", "form-approved-6"]
    ctx.db.kv_set(VR.KV, json.dumps(labels[:5]))                 # never fewer than 2 in use
    assert VR.active(ctx, labels) == labels


def _firm(ctx, i):
    return ctx.db.insert("INSERT INTO firms(name, domain, source, status, channel, is_corporate) VALUES (?,?,?,?,?,1)",
                         (f"Firm {i:04d} Estates Ltd", f"firm{i}.co.uk", "test", "contacted", "form"))


def _send(ctx, fid, variant, when="2026-12-10 10:00:00"):
    return ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, body, status, sent_at, variant) "
                         "VALUES (?,?,?,?,?,?,?)", (fid, "form", "first", "Hello", "sent", when, variant))


def _reply(ctx, fid, mid, category="interested", when="2026-12-11 09:00:00"):
    ctx.db.insert("INSERT INTO replies(firm_id, message_id, mailbox, subject, snippet, category, received_at) "
                  "VALUES (?,?,?,?,?,?,?)", (fid, mid, "sales@constfix.co.uk", "Re: x", "", category, when))


def _load(ctx, plan):
    """plan: {variant: (firms, real replies, auto replies)}"""
    i = 0
    for v, (n, real, auto) in plan.items():
        for k in range(n):
            i += 1
            fid = _firm(ctx, i)
            mid = _send(ctx, fid, v)
            if k < real:
                _reply(ctx, fid, mid)
            elif k < real + auto:
                _reply(ctx, fid, mid, category="autoack")


def test_stats_count_real_replies_only(ctx):
    _load(ctx, {"form-approved-1": (10, 2, 3), "form-approved-4": (5, 0, 1)})
    st = VR.stats(ctx, ["form-approved-1", "form-approved-4"])
    assert st["form-approved-1"] == {"sent": 10, "firms": 10, "replied": 2}
    assert st["form-approved-4"] == {"sent": 5, "firms": 5, "replied": 0}


def test_reply_credited_to_the_last_form_before_it(ctx):
    fid = _firm(ctx, 1)
    _send(ctx, fid, "form-approved-1", "2026-12-01 10:00:00")
    mid = _send(ctx, fid, "rot-2", "2026-12-15 10:00:00")         # the 2-week rotation came after
    _reply(ctx, fid, mid, when="2026-12-15 12:00:00")
    st = VR.stats(ctx, ["form-approved-1"])
    assert st["form-approved-1"]["replied"] == 0                 # the rotation message got that reply


GROUP = {"approved_contractor": ["form-approved-1", "form-approved-2", "form-approved-3"]}


def test_no_retirement_before_150_sends(ctx):
    _load(ctx, {"form-approved-1": (149, 10, 0), "form-approved-2": (149, 0, 0), "form-approved-3": (149, 5, 0)})
    assert VR.review(ctx, GROUP) == []
    assert VR.retired(ctx) == set()


def test_clearly_weaker_version_retired_after_150(ctx):
    _load(ctx, {"form-approved-1": (160, 12, 0), "form-approved-2": (160, 2, 0), "form-approved-3": (160, 10, 0)})
    d = VR.review(ctx, GROUP)
    assert [x["variant"] for x in d] == ["form-approved-2"]
    assert VR.retired(ctx) == {"form-approved-2"}
    ev = ctx.db.one("SELECT data FROM events WHERE type='variant_retired'")
    assert json.loads(ev["data"])["best"] == "form-approved-1"
    assert VR.review(ctx, GROUP) == []                          # 2 left in use: nothing more retired


def test_small_gaps_never_retire(ctx):
    _load(ctx, {"form-approved-1": (150, 2, 0), "form-approved-2": (150, 0, 0), "form-approved-3": (150, 1, 0)})
    assert VR.review(ctx, GROUP) == []                          # 0 vs 2 replies is noise


def test_report_lines(ctx):
    _load(ctx, {"form-approved-6": (20, 1, 0)})
    lines = VR.lines(ctx)
    assert any("£120 call-out + interest ask: 1 of 20 firms replied (5.0%) · judging" in x for x in lines)


# ---------------------------------------------------------------- 2. plain English
def test_reading_grade_blocks_only_very_hard_text():
    easy = W.compose("Sam", [f"{FACT} {W.INTRO}.", "Could we be added to your approved contractor list?"], "form")
    assert facts.check_form_message(easy).ok
    hard_fact = ("I saw that Keystone Residential Management Incorporated provides comprehensive multidisciplinary "
                 "leasehold administration, regulatory compliance consultancy, sophisticated financial "
                 "reconciliation and institutional portfolio optimisation methodologies for residential "
                 "management corporations throughout metropolitan conurbations.")
    hard = W.compose("Sam", [f"{hard_fact} {W.INTRO}.", "Could we be added to your approved contractor list?"], "form")
    chk = facts.check_form_message(hard)
    assert not chk.ok and any("reads at grade" in p for p in chk.problems)


def test_every_existing_form_version_passes_with_a_typical_fact():
    for angle, group in W.FORM_VARIANTS.items():
        for label, (p1, p2) in group.items():
            body = W.compose("Sam", [p1.format(**VALS), p2.format(**VALS)], "form")
            assert facts.reading_grade(facts._main_text(body)) <= facts.FORM_MAX_GRADE, label


# ---------------------------------------------------------------- 3. firm types
CTX = SimpleNamespace(tunables=SimpleNamespace(get=lambda *k, default=None: default))

DROP = [
    ("Barnes Homes Estate Agents", "Barnes Homes | Homes for sale in Putney",
     "Thinking of selling? Book a free valuation. View our properties for sale in Putney and Wandsworth.",
     "sales-only estate agent"),
    ("Thamesview Developments Ltd", "Thamesview Developments", "Award-winning housebuilder. Our new homes in Kent.",
     "developer / housebuilder"),
    ("Prime Property Sourcing Ltd", "Prime Property Sourcing", "BMV deals and rent-to-rent for investors.",
     "property sourcing / investment deals"),
    ("London Property Auctions Ltd", "Property auctions", "Our next auction and the auction catalogue.",
     "property auction house"),
    ("Clearview Mortgages Ltd", "Clearview Mortgages", "Independent mortgage advice and remortgaging.",
     "mortgage broker / conveyancer"),
    ("Tick Inventories Ltd", "Inventory clerks London", "Check-in and check-out reports and tenant referencing.",
     "inventory clerk / referencing / relocation"),
    ("City Company Secretarial Services Ltd", "Company secretarial services", "Registered office address service.",
     "company secretary / registered office service"),
]


@pytest.mark.parametrize("name,strong,text,label", DROP)
def test_drop_list(name, strong, text, label):
    v = FT.verdict(CTX, name, strong, text)
    assert v.drop and v.reason == f"not a firm type that hires contractors ({label})"


KEEP = [
    ("Barnes Lettings & Property Management", "Barnes | Sales, Lettings and Property Management",
     "Homes for sale and to let. Free valuation. Fully managed lettings for landlords; tenants can report a repair."),
    ("Harbour Block Management Ltd", "Block management in Hackney",
     "We manage residential developments for RMC and RTM companies, service charges and major works."),
    ("Riverside Homes Lettings Ltd", "Riverside Homes Lettings", "Letting agent for landlords in Croydon."),
    ("Keystone Estates", "Estate management", "Leasehold management and property management across London."),
]


@pytest.mark.parametrize("name,strong,text", KEEP)
def test_real_targets_are_kept_at_full_score(name, strong, text):
    v = FT.verdict(CTX, name, strong, text)
    assert not v.drop and v.factor == 1.0 and v.reason is None


def test_rank_low_list():
    v = FT.verdict(CTX, "Mayfair Commercial Ltd", "Commercial property agents",
                   "Office space to let and retail units across central London.")
    assert not v.drop and v.factor == 0.3 and "commercial-only agent" in v.reason
    v = FT.verdict(CTX, "Rent Easy Online Ltd", "Online letting agents", "Tenant find only from £299. No high street fees.")
    assert v.factor == 0.4
    v = FT.verdict(CTX, "Stay London Ltd", "Short lets", "Airbnb management and holiday lets for hosts.")
    assert v.factor == 0.5
    v = FT.verdict(CTX, "Mayfair Commercial & Residential", "Commercial property agents",
                   "Office space to let. Residential block management for RTM companies.")
    assert v.factor == 1.0                                       # residential management rescues it


def test_config_from_tunables_and_bad_regex_is_skipped():
    cfg = {"drop": [{"key": "x", "label": "test", "name": "("}, {"key": "y", "label": "yard", "name": r"\byard\b"}],
           "rank_low": []}
    c = SimpleNamespace(tunables=SimpleNamespace(get=lambda *k, default=None: cfg))
    assert FT.verdict(c, "Big Yard Ltd", "", "").reason == "not a firm type that hires contractors (yard)"
    assert not FT.verdict(c, "Acme Ltd", "", "").drop


def test_tunable_yaml_matches_code_defaults():
    import yaml
    from pathlib import Path
    d = yaml.safe_load(Path("config/tunable.yaml").read_text())
    assert d["firm_types"] == FT.DEFAULTS


def test_checker_hook_rejects_with_the_reason(ctx, monkeypatch):
    """The hook runs after the segment test: a site that looks like a target (lettings / property management words)
    but is really a deal sourcer is dropped with the plain reason; a sales-only agent already fails the segment test."""
    from leadbot.checker import check as C
    text = ("Property sourcing for landlords and investors: below market value deals and rent-to-rent. "
            "We also offer a property management service for landlords with tenants in Croydon.")
    page = SimpleNamespace(url="https://www.acmesourcing.co.uk/", kind="home", text=text)
    site = SimpleNamespace(pages=[page], strong="Acme Property Sourcing | Landlords and property management",
                           domains={"acmesourcing.co.uk"}, phones=set(), scan=text, error=None, text=text)
    monkeypatch.setattr(C, "crawl", lambda *a, **k: site)
    firm = {"name": "Acme Property Sourcing Ltd", "domain": "acmesourcing.co.uk", "firm_type": None,
            "website": "https://www.acmesourcing.co.uk/", "segment": None}
    with pytest.raises(C.Reject, match=r"not a firm type that hires contractors \(property sourcing / investment deals\)"):
        C._check(ctx, firm, {})
