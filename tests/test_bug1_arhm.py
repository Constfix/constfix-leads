"""BUG1 16 Dec (live dircheck, diag 20261216-bug1-dir4): ARHM's member list shares its page with site menu links,
and every member page has the h1 'Member Details'. The config reads only member pages and names them from the
listing link. It stays OFF: ARHM's terms allow personal, non-commercial use only (and ATaC's need a licence)."""
from leadbot.finder import directories as d

MEMBER = ("<html><body><h1>Member Details</h1><p>Retirement housing across the South East.</p>"
          "<a href='https://www.bamptonsmanagement.co.uk'>Website</a></body></html>")
MENU = "<html><body><h1>How to Join</h1><p>Membership is open to ...</p><a href='http://www.tpas.org.uk/'>TPAS</a></body></html>"


def cfg():
    return next(c for c in d.DIRECTORIES if c["name"] == "arhm")


def test_member_page_is_named_from_the_listing_and_menu_pages_are_dropped(ctx):
    m = d.profile_details(ctx, cfg(), MEMBER, "https://www.arhm.org/bamptons", "www.arhm.org", "Bamptons")
    assert m["name"] == "Bamptons" and m["why"] is None and "bamptonsmanagement.co.uk" in m["website"]
    x = d.profile_details(ctx, cfg(), MENU, "https://www.arhm.org/forming-a-residents-association",
                          "www.arhm.org", "Forming a Residents Association")
    assert x["why"] is not None                      # live: TPAS was 'kept' from this page before
    assert not d.name_ok(cfg(), "How to Join") and not d.name_ok(cfg(), "Partner Organisations")
    assert d.name_ok(cfg(), "Bamptons") and d.name_ok(cfg(), "Blue Cedar Homes Management Company")


def test_other_configs_still_name_profiles_from_their_heading(ctx):
    tpo = next(c for c in d.DIRECTORIES if c["name"] == "tpo")
    html = "<html><body><main><h1>Acme Lettings Ltd</h1><p>Lettings, property management. N1 1AA</p></main></body></html>"
    assert d.profile_details(ctx, tpo, html, "https://www.tpos.co.uk/business-search/acme/", "www.tpos.co.uk",
                             "acme")["name"] == "Acme Lettings Ltd"


def test_arhm_and_atac_stay_off_because_of_their_terms():
    on = {c["name"]: c.get("enabled", True) for c in d.DIRECTORIES}
    assert on["arhm"] is False and on["atac"] is False
