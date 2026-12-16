"""BUG1 16 Dec (re-judge dry run, live): V&M LETTINGS LTD - a North London letting agent with a landlord-services page -
was dropped by the 'property sourcing' rule on words on its pages. A firm whose own NAME says it lets / manages
property is not dropped by the page words of the sourcing / inventory rules (unless its name says that trade too).
The checker and the waiting-lead re-judge share this decision (firm_types.judged)."""
from types import SimpleNamespace

from leadbot.checker import firm_types
from leadbot.checker import rejudge as RJ

VM_HEAD = "V&M Lettings | Letting agent in Enfield and Haringey"
VM_TEXT = ("We work with landlords across North London, including Enfield and Haringey. Rent-to-rent and "
           "investment deals for portfolio landlords. Tenant referencing and inventories included.")


def test_letting_agent_by_name_is_not_dropped_as_a_deal_sourcer(ctx):
    v, skip, kept = firm_types.judged(ctx, "V&M LETTINGS LTD", VM_HEAD, VM_TEXT, {"vmlettings.uk"})
    assert not v.drop
    assert "sourcing" in skip and any("its name says it lets / manages property" in k for k in kept)


def test_same_pages_without_the_name_are_still_dropped(ctx):
    v, _skip, _kept = firm_types.judged(ctx, "V&M HOLDINGS LTD", "V&M | Property investment", VM_TEXT, {"vm.uk"})
    assert v.drop and v.key == "sourcing"


def test_a_name_that_also_says_sourcing_is_still_a_sourcer(ctx):
    v, _skip, _kept = firm_types.judged(ctx, "ACE PROPERTY SOURCING & LETTINGS LTD", "Property sourcing", VM_TEXT,
                                        {"ace.uk"})
    assert v.drop and v.key == "sourcing"


def test_inventory_page_words_spare_a_firm_named_lettings_but_not_an_inventory_firm(ctx):
    text = "Landlords: tenant referencing, check-in and check-out reports, rent collection in Croydon."
    ok, _s, kept = firm_types.judged(ctx, "CROYDON LETTINGS LIMITED", "Croydon Lettings", text, {"cl.uk"})
    assert not ok.drop and kept
    bad, _s, _k = firm_types.judged(ctx, "KWEENZ INVENTORY LETTINGS LTD", "Inventory clerks", text, {"kw.uk"})
    assert bad.drop and bad.key == "inventory"


def test_other_drop_rules_still_apply_to_a_lettings_name(ctx):
    v, _s, _k = firm_types.judged(ctx, "SMITH LETTINGS AUCTIONS LTD", "Property auctions", "next auction catalogue",
                                  {"s.uk"})
    assert v.drop and v.key == "auction"


def test_waiting_lead_rejudge_keeps_vm_lettings(ctx):
    firm = {"id": 1, "name": "V&M LETTINGS LTD", "domain": "vmlettings.uk", "website": "https://vmlettings.uk/",
            "segment": "core", "firm_type": "letting agent that manages property", "postcode": "EN1 1AA",
            "company_no": None, "source": "ch_bulk", "status": "verified"}
    site = SimpleNamespace(pages=[1], strong=VM_HEAD.lower(), scan=VM_TEXT, postcodes=["EN1 1AA"],
                           domains={"vmlettings.uk"}, pc_more={})
    assert RJ.verdict(ctx, firm, site) == (None, None)


def test_switch_off_gives_the_old_decision(ctx, monkeypatch):
    from leadbot.checker import fixflags
    monkeypatch.setitem(fixflags.ON, "lettings_name", False)
    v, _skip, _kept = firm_types.judged(ctx, "V&M LETTINGS LTD", VM_HEAD, VM_TEXT, {"vmlettings.uk"})
    assert v.drop and v.key == "sourcing"
