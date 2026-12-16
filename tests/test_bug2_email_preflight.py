"""BUG2 email pre-flight (16 Dec, before the 08:00 UK cold emails): live data showed branch / department inboxes stored
as people - castles.london tottenham@ / hackney@ / enfield@ ('Hi Tottenham,'), britishland.com investor.relations@
('Hi Investor,'). Coordinator's rules: a first name only when it is a real person's (in doubt 'Hello,'); pick a real
named person, else the firm's general inbox, never a branch inbox as if a person; British Land and quick-lettings.co.uk
held for Ray (never deleted); twins of an excluded domain are excluded."""
import pytest

from leadbot.checker import rules
from leadbot.checker.gate import held_for_ray, send_gate
from leadbot.outreach_mail.common import pick_contact
from leadbot.outreach_mail.writer import write_message


@pytest.mark.parametrize("name,email,want", [
    ("Tottenham", "tottenham@castles.london", None), ("Hackney", "hackney@castles.london", None),
    ("Enfield", "enfield@castles.london", None), ("Investor", "investor.relations@britishland.com", None),
    ("Lettings", "lettings@x.co.uk", None), ("Sales", None, None), ("Accounts", None, None), ("Office", None, None),
    ("Info", None, None), ("Team", None, None), ("Manager", None, None), ("Richard", "richard@engeljacobs.co.uk", "Richard"),
    ("george", "george@castles.london", "George"), ("Emma", "emma.forshaw@x.co.uk", "Emma"), ("Greg", None, "Greg"),
    ("Stephen", "muswellhill@castles.london", None),            # a person's name on a branch inbox: in doubt, no name
    ("Victoria", "victoria.whitlock@x.co.uk", "Victoria"), ("Victoria", "victoria@x.co.uk", None),   # live 16 Dec
    ("Peter", "peter.wood@x.co.uk", "Peter"), ("Richmond", "richmond.sales@x.co.uk", None), ("Quality", "quality@x", None),
    ("Leeds", "leeds@coseyhomes.co.uk", None), ("Epsom", "epsom@eastons.co.uk", None), ("Florence", None, "Florence")])
def test_a_first_name_is_only_ever_a_real_persons(name, email, want):
    assert rules.person_first_name(name, email) == want


def test_borough_and_town_names_from_the_tunables_count_too(ctx):
    places = rules.place_names(ctx)
    assert rules.person_first_name("Havering", "havering@x.co.uk", places) is None
    assert rules.person_first_name("Sevenoaks", None, places) is None


def test_the_checker_never_stores_a_place_or_department_as_a_first_name():
    assert rules.first_name_for("tottenham@castles.london", "Visit our Tottenham Hale branch") is None
    assert rules.first_name_for("investor.relations@bl.com", "Contact Investor Relations") is None
    assert rules.first_name_for("jane@x.co.uk", "Call Jane Smith today") == "Jane"
    assert rules.first_name_for("harry@x.co.uk", "Harry Station Road") is None     # 'X Road' is a place, not a surname


@pytest.mark.parametrize("email", ["muswellhill@c.london", "walthamcross@c.london", "headoffice@c.london",
                                   "stokenewington@c.london", "investor.relations@bl.com", "boundsgreen@c.london"])
def test_branch_and_department_inboxes(email):
    assert rules.branch_inbox(email)


@pytest.mark.parametrize("email", ["george@c.london", "davidm@c.london", "sandro@c.london", "emma.forshaw@bl.com"])
def test_people_inboxes_are_not_branches(email):
    assert not rules.branch_inbox(email)


# ---------------------------------------------------------------- which address, which greeting
def _firm(ctx, domain="castles.london", name="Castles Estate Agents", firm_type="letting agent that manages property"):
    return ctx.db.insert(
        "INSERT INTO firms(name, domain, website, source, status, channel, score, is_corporate, firm_type, segment, "
        "company_type, company_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (name, domain, f"https://{domain}/", "test", "verified", "email", 1.0, 1, firm_type, "core", "ltd", "active"))


def _contact(ctx, fid, email, first=None, generic=0, url="https://castles.london/"):
    return ctx.db.insert(
        "INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind, published_on_own_site, "
        "mx_ok, verify_status) VALUES (?,?,?,?,?,?,?,?,?)", (fid, email, first, generic, url, "own_site", 1, 1, "good"))


def test_a_real_named_person_first_then_their_general_inbox_never_a_branch_as_a_person(ctx):
    fid = _firm(ctx)
    for town in ("tottenham", "hackney", "enfield"):                      # live: lowest ids, stored as 'people'
        _contact(ctx, fid, f"{town}@castles.london", town.capitalize())
    hello = _contact(ctx, fid, "hello@castles.london", generic=1)
    assert pick_contact(ctx, fid)["email"] == "hello@castles.london"        # no person: their general inbox
    _contact(ctx, fid, "george@castles.london", "George", url="https://castles.london/meet-the-team")
    assert pick_contact(ctx, fid)["email"] == "george@castles.london"       # a real person first
    ctx.db.execute("UPDATE contacts SET dead=1 WHERE id IN (?, (SELECT id FROM contacts WHERE email=?))",
                   (hello, "george@castles.london"))
    assert pick_contact(ctx, fid)["email"] == "tottenham@castles.london"    # only branches left: one, but no 'Hi Tottenham'


def test_the_email_never_greets_a_place(ctx):
    fid = _firm(ctx)
    _contact(ctx, fid, "tottenham@castles.london", "Tottenham")
    mid = write_message(ctx, fid, "first", "email")
    body = ctx.db.scalar("SELECT body FROM messages WHERE id=?", (mid,))
    assert body.startswith("Hello,") and "Tottenham" not in body.split("\n")[0]


# ---------------------------------------------------------------- held for Ray, twins of excluded domains
@pytest.mark.parametrize("domain,why", [("britishland.com", "held for Ray: FTSE-100 landlord"),
                                        ("quick-lettings.co.uk", "held for Ray: looks like excluded client "
                                                                 "quicklettings.co.uk")])
def test_held_firms_get_no_cold_message_with_a_clear_reason(ctx, domain, why):
    fid = _firm(ctx, domain=domain, name="Held Firm Ltd")
    _contact(ctx, fid, f"info@{domain}", generic=1, url=f"https://{domain}/")
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert held_for_ray(ctx, firm) == why
    ok, reason = send_gate(ctx, fid, "email", "first")
    assert not ok and reason == why
    assert ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE id=?", (fid,)) == 1       # held, never deleted


def test_hyphen_and_www_twins_of_an_excluded_domain_are_excluded(ctx):
    ctx.db.execute("INSERT OR IGNORE INTO suppression(kind, value, reason, source) VALUES "
                   "('domain', 'quicklettings.co.uk', 'excluded client', 'test'), "
                   "('domain', 'jar-ltd.co.uk', 'excluded client', 'test')")
    assert rules.suppressed_domain(ctx.db, "quick-lettings.co.uk") == "quicklettings.co.uk"
    assert rules.suppressed_domain(ctx.db, "www.quick-lettings.co.uk") == "quicklettings.co.uk"
    assert rules.suppressed_domain(ctx.db, "jarltd.co.uk") == "jar-ltd.co.uk"
    assert rules.suppressed_domain(ctx.db, "quick-lettings-london.co.uk") is None
    assert rules.suppressed_domain(ctx.db, "britishland.com") is None


@pytest.mark.parametrize("name,want", [("LANDMARK CONCEPTS LIMITED", "Landmark Concepts"),
                                       ("PPR ESTATES LIMITED", "PPR Estates"), ("FRASER CRE LIMITED", "Fraser CRE"),
                                       ("BARKING AND DAGENHAM HOMES LTD", "Barking and Dagenham Homes"),
                                       ("O'BRIEN PROPERTY LTD", "O'Brien Property"),
                                       ("IDM Property Management LLP", "IDM Property Management"),
                                       ("Castles Estate Agents", "Castles Estate Agents"), ("ABC LTD", "ABC")])
def test_a_companies_house_name_in_capitals_is_not_shouted_in_the_subject(name, want):
    """'Repairs contractor for LANDMARK CONCEPTS' (live 16 Dec, the 'new' email lane): normal case; short letter
    groups (IDM, PPR) and names the firm writes in mixed case stay as they are."""
    from leadbot.outreach_mail.writer import short_name
    assert short_name(name) == want


@pytest.mark.email_live
def test_a_big_block_manager_put_on_email_before_big_blocks_existed_still_gets_rays_big_manager_email(ctx):
    """CRAIG SHEEHAN LIMITED (live 16 Dec): 32 block companies care of it at Companies House, channel email, big_blocks
    never recorded -> it would have had the ordinary email today instead of Ray's big-manager email."""
    from leadbot.checker.big_managers import ensure_columns, lane
    from leadbot.finder.agents import ensure_table
    from leadbot.outreach_mail.sender import candidates
    ensure_columns(ctx.db)
    ensure_table(ctx)
    fid = _firm(ctx, domain="craigsheehan.co.uk", name="CRAIG SHEEHAN LIMITED", firm_type="property management firm")
    _contact(ctx, fid, "info@craigsheehan.co.uk", generic=1, url="https://craigsheehan.co.uk/")
    ctx.db.execute("INSERT INTO ch_agents(key, label, blocks, firm_id, state, link_how) VALUES ('craig sheehan',"
                   "'CRAIG SHEEHAN',32,?,'done','company number (check)')", (fid,))     # a strict link: the line may say it
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    assert firm["big_blocks"] is None and lane(ctx, firm) == "big"
    mid = write_message(ctx, fid, "first", "email")
    m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
    assert m["body_variant"] == "email-big-1" and "Companies House lists 32 residents' block companies" in m["body"]
    ctx.db.execute("DELETE FROM messages WHERE id=?", (mid,))         # test DB only: the queue sees it again
    assert (fid, "first") in candidates(ctx, 10)


def test_golive_caps_check_uses_rays_limits_not_the_old_ones(ctx):
    """Live 16 Dec 02:39: 'FAIL 4 caps ... forms cap 500' -> 'send /pause in Telegram' - only because the check still
    held the 15 Dec limits (sales@ <= 70, forms <= 300). Ray's limits now: forms 500 (hard cap 550), sales@ up to 200."""
    from leadbot import golive_check
    res = {name: (st, detail) for name, st, detail in golive_check.run(ctx)}
    assert res["4 caps"][0] == "PASS", res["4 caps"]
