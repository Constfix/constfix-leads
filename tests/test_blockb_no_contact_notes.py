"""R3 round 4 (16 Dec, SAFETY): 7 email-lane firms had a 'no sales approaches' note from their own site (#687, #870,
#2164, #2168, #3424, #3551, #4159) and #694's site blocks bots - nothing on the email path read those notes. Now the
send gate refuses every channel for them, the checker gives them channel 'none', and an hourly reversible sweep moves
any still on a contact channel to 'none' (nothing deleted)."""
import json

import pytest

from leadbot.checker import send_gate
from leadbot.checker.check import stop_note
from leadbot.checker.recheck import sweep_no_contact, undo_no_contact
from tests.test_checker_gate import gctx, mk  # noqa: F401  (fixture)

NO_SALES = {"has_form": True, "no_solicitation": True, "usable": False}
BLOCKED = {"inspected": True, "browser_blocked": True, "usable": False, "inspect_reason": "blocked (HTTP 403)"}
BUSY = {"blocked": True, "transient": True, "reason": "busy (HTTP 429)", "has_form": False}


def test_stop_note():
    assert "no sales" in stop_note(NO_SALES)
    assert "blocks bots" in stop_note(BLOCKED)
    assert "blocks bots" in stop_note({"blocked": True, "reason": "blocked (HTTP 403)"})
    assert stop_note(BUSY) is None and stop_note({}) is None and stop_note(None) is None


@pytest.mark.parametrize("notes,channel", [(NO_SALES, "email"), (BLOCKED, "email"), (NO_SALES, "form"),
                                           (BLOCKED, "form")])
def test_gate_refuses_every_channel(gctx, notes, channel):
    fid = mk(gctx, "Vista Hive Lettings", "vistahive.co.uk", channel=channel, form_notes=json.dumps(notes),
             form_url="https://vistahive.co.uk/contact")
    ok, why = send_gate(gctx, fid, channel)
    assert not ok and "never contacted" in why                # old code: email passed


def test_a_busy_site_is_not_a_stop(gctx):
    fid = mk(gctx, "Remanco Ltd", "remanco.co.uk", form_notes=json.dumps(BUSY))
    assert send_gate(gctx, fid, "email")[0]


def test_sweep_moves_them_to_none_reversibly(gctx):
    db = gctx.db
    a = mk(gctx, "Porchlight Ltd", "porchlight.org.uk", form_notes=json.dumps(NO_SALES))
    b = mk(gctx, "Appointmoor Estates", "appointmoor.co.uk", form_notes=json.dumps(BLOCKED))
    c = mk(gctx, "Clean Estates", "cleanestates.co.uk", form_notes=json.dumps(BUSY))
    preview = sweep_no_contact(gctx, apply=False)
    assert {x["id"] for x in preview} == {a, b} and db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "email"
    sweep_no_contact(gctx)
    assert [db.scalar("SELECT channel FROM firms WHERE id=?", (i,)) for i in (a, b, c)] == ["none", "none", "email"]
    assert sweep_no_contact(gctx) == []
    assert db.scalar("SELECT COUNT(*) FROM events WHERE type='channel_changed' AND json_extract(data,'$.to')='none'") == 2
    assert undo_no_contact(gctx, a) and db.scalar("SELECT channel FROM firms WHERE id=?", (a,)) == "email"
    assert not undo_no_contact(gctx, a)


# ---------------------------------------------------------------- REVIEW1 S1 / N2 / N4 (16 Dec)
from leadbot.checker import check_firm  # noqa: E402
from leadbot.checker.check import NO_SALES_KV, firm_stop  # noqa: E402
from tests.test_checker import add_firm, firm, page, web  # noqa: E402,F401  (fixtures)

BODY = ("<p>Sanford has run its 14 shared houses and six flats on Sanford Walk since 1974.</p>"
        "<p>Registered Society No. 21234R. London SE14 6NB. Email office@sanford.coop</p>")


def _live(ctx):
    ctx.settings.companies_house_key = None
    ctx.settings.millionverifier_key = None
    ctx.settings.dry_run = False


def test_s1_no_form_but_the_contact_page_says_no_sales(ctx, web):
    """No form anywhere; the contact page says 'we do not accept sales calls' - old code: channel email."""
    _live(ctx)
    web["sites"]["sanford.coop"] = page("Sanford Housing Co-operative", BODY,
                                        "<p>Write to us. We do not accept sales calls or marketing emails.</p>")
    fid = add_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["channel"] == "none" and json.loads(f["form_notes"])["no_solicitation_site"].endswith("/contact-us")
    assert ctx.db.kv_get(f"{NO_SALES_KV}{fid}")


def test_s1_a_home_footer_form_is_not_used_when_the_contact_page_says_no_sales(ctx, web):
    _live(ctx)
    footer = "<form action='/send'><input name='name'><textarea name='message'></textarea><button>Send</button></form>"
    web["sites"]["sanford.coop"] = page("Sanford Housing Co-operative", BODY + footer,
                                        "<p>Please note: no sales approaches.</p>")
    fid = add_firm(ctx, "Sanford Housing Co-operative", "sanford.coop")
    assert check_firm(ctx, fid) == "verified"
    f = firm(ctx, fid)
    assert f["channel"] == "none"                                # old code: 'form' (the home page's footer form)
    assert json.loads(f["form_notes"])["no_solicitation"] is True


def test_s1_a_privacy_page_saying_unsolicited_is_not_a_notice(ctx, web):
    from leadbot.checker.site import Site, SitePage, site_no_solicit
    s = Site(domain="x.co.uk")
    s.pages = [SitePage("https://x.co.uk/privacy", "legal", "", []), SitePage("https://x.co.uk/", "home", "", [])]
    s.page_no_solicit = {"https://x.co.uk/privacy": True, "https://x.co.uk/": False}
    assert site_no_solicit(s) is None
    s.page_no_solicit["https://x.co.uk/"] = True
    assert site_no_solicit(s) == "https://x.co.uk/"


@pytest.mark.parametrize("notes,stop", [
    ({"blocked": True, "reason": "robots.txt disallows", "has_form": False}, False),        # contact page only
    ({"browser_blocked": True, "inspect_reason": "blocked (HTTP 401)"}, False),           # a login page
    ({"browser_blocked": True, "inspect_reason": "blocked (HTTP 403)"}, True),            # the site's bot wall
    ({"blocked": True, "reason": "blocked (HTTP 403)"}, True),
    ({"browser_blocked": True}, True),                                                    # can't tell: stop
])
def test_n2_only_whole_site_bot_blocks_stop_email(notes, stop):
    assert bool(stop_note(notes)) is stop


def test_n2_the_registration_gate_reads_the_stop_too(gctx):
    from leadbot.checker.gate import _registration_gate
    fid = mk(gctx, "Joy Homes London", "joyhomeslondon.co.uk", form_notes=json.dumps(NO_SALES))
    ok, why = _registration_gate(gctx, fid)
    assert not ok and "no sales approaches" in why                    # old code: a supplier registration went


def test_n4_the_notice_stays_once_seen(gctx):
    """A later look that rewrites form_notes without the notice never makes the firm contactable again."""
    db = gctx.db
    fid = mk(gctx, "Remanco Ltd", "remanco.co.uk", form_notes=json.dumps({"has_form": True, "form_kind": "general"}))
    db.kv_set(f"{NO_SALES_KV}{fid}", "https://remanco.co.uk/contact")
    assert "no sales" in firm_stop(db, db.one("SELECT * FROM firms WHERE id=?", (fid,)))
    ok, why = send_gate(gctx, fid, "email")
    assert not ok and "no sales" in why
    assert [x["id"] for x in sweep_no_contact(gctx)] == [fid]          # the hourly sweep picks it up
    assert db.scalar("SELECT channel FROM firms WHERE id=?", (fid,)) == "none"
