"""TRADES1 17 Dec: trade contractors (electricians, plumbers, builders, maintenance / installation firms ...) are
ConstFix's competitors, not leads - live: 'Primelectrics Limited' (claude_ws) was verified as a 'managing agent' and sat
in the 17 Dec 08:00 cold-email order. oddities 'trade' rejects by the firm's NAME (switch fixflags trade_names, ON);
finders / sellers and firms whose name or headline says they let / manage property are kept; the one-time re-judge
(v4) applies it to verified, never-contacted firms and the send gate holds a trade name until the re-judge KEPT it.
Fake firms only."""
import pytest

from leadbot.checker import fixflags, oddities, rejudge, send_gate
from leadbot.checker.gate import trade_name_hold

from test_checker_gate import gctx, mk  # noqa: F401 - the gate test fixtures (fake firm + Gmail-free context)

REASON = "trade contractor (competitor): not a lead"


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(fixflags, "ON", dict(fixflags.ON))


@pytest.mark.parametrize("name,head", [
    ("Primexample Electrics Limited", "Electrical contractors for landlords and letting agents"),
    ("Sparkelectric Ltd", ""),
    ("The Example Electrical Group Limited", "Electrical services | working with managing agents, landlords"),
    ("BTX (INSTALLATION & MAINTENANCE) LIMITED", ""),
    ("Example Plumbing & Heating Ltd", "Plumbers serving property managers in London"),
    ("Example Builders Ltd", ""),
    ("Example Construction Ltd", ""),
    ("Example Roofing Services Ltd", ""),
    ("Example Decorators Ltd", ""),
    ("Example Locksmiths", ""),
    ("ICX Cleaning", ""),
    ("Example Maintenance Ltd", "Reactive repairs for block managers"),
])
def test_trade_names_are_not_leads(name, head):
    assert oddities.judge(name, head, "core", "managing agent")[:2] == ("reject", REASON)


@pytest.mark.parametrize("name,head", [
    ("Example Electric Avenue Lettings", ""),                  # a lettings firm, whatever the street
    ("Oak Estates Maintenance Ltd", ""),                      # estates
    ("Example Maintenance Ltd", "Block management and maintenance in London"),   # its headline: it manages
    ("Sparks Electrical Ltd", "Lettings and property management in Barnet"),
    ("Example Property Maintenance & Management Ltd", ""),
    ("Oak Block Management Ltd", ""),
    ("Example Residential Lettings Ltd", ""),
])
def test_firms_that_let_or_manage_property_stay(name, head):
    assert oddities.judge(name, head, "core", "managing agent")[0] is None


@pytest.mark.parametrize("seg,ft", [("finders", "EICR testing firm"), ("finders", "damp and leak detection firm"),
                                    ("sellers", "estate agent")])
def test_finders_and_sellers_are_never_judged_by_the_trade_rule(seg, ft):
    for name in ("Safe Example Electrics Ltd", "Example Damp Proofing Ltd", "Example Drainage Ltd"):
        assert oddities.judge(name, "", seg, ft)[0] != "reject"
        assert oddities.trade_name(name, seg) is None


def test_switch_off_keeps_them():
    fixflags.ON["trade_names"] = False
    assert oddities.judge("Primexample Electrics Limited", "", "core", "managing agent")[0] is None
    assert oddities.trade_name("Primexample Electrics Limited", "core") is None


def test_trade_name_helper():
    assert oddities.trade_name("Primexample Electrics Limited", "core") == "electric"
    assert oddities.trade_name("Example Builders Ltd", "core") == "builders"
    assert oddities.trade_name("Oak Block Management Ltd", "core") is None
    assert oddities.trade_name("Example Lettings & Maintenance", "core") is None


def test_rejudge_version_reruns_for_the_new_rule():
    assert rejudge.VERSION == "4" and rejudge.KV == "rejudge:4:"


# ---------------------------------------------------------------- the send gate: held until the re-judge kept it
@pytest.mark.parametrize("channel,kind", [("email", "first"), ("form", "first"), ("form", "rotation")])
def test_trade_name_is_held_for_every_cold_kind(gctx, channel, kind):  # noqa: F811
    fid = mk(gctx, "Primexample Electrics Limited", "primexample.co.uk", segment="core", firm_type="managing agent",
             channel=channel, form_url="https://primexample.co.uk/contact")
    ok, why = send_gate(gctx, fid, channel, kind)
    assert not ok and "trade contractor" in why and "'electric'" in why


def test_kept_by_the_rejudge_is_not_held(gctx):  # noqa: F811
    fid = mk(gctx, "Example Maintenance Ltd", "example-mnt.co.uk", segment="core")
    firm = gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert trade_name_hold(gctx, firm)
    gctx.db.kv_set(f"{rejudge.KV}{fid}", "kept")                   # its own headline: block management
    assert trade_name_hold(gctx, firm) is None


def test_not_held_for_rays_own_form_firms_finders_or_property_names(gctx):  # noqa: F811
    a = mk(gctx, "ICX Cleaning", "icx.co.uk", segment="core", source="forms_used")
    b = mk(gctx, "Safe Example Electrics Ltd", "safe-ex.co.uk", segment="finders", firm_type="EICR testing firm")
    c = mk(gctx, "Oak Block Management Ltd", "oakblock.co.uk", segment="core")
    for fid in (a, b, c):
        assert trade_name_hold(gctx, gctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))) is None
