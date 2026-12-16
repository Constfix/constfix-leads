"""B6 (16 Dec, research R3 round 5 ALERT): the director rule (never a director's email) skipped every place word, so
victoria@brentviewestates.co.uk (#1355, #28 in the 17 Dec order), victoria@montaguesproperty.com (#4031) and
victoria@dovesmanagement.co.uk (#4255) were never checked against Companies House officers. A word that is a place
AND a common first name is now checked like a name (held when the officers can't be checked: fail closed). Role words
(greetings@, justask@, connect@, cs@ ...) and our area's districts (wendover@, gideapark@ ...) never need a call."""
import pytest

from leadbot.checker import officers as O
from leadbot.checker import rules as R


def _firm(ctx, name="Brentview Estates Limited", domain="brentviewestates.co.uk", no="07009811"):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, company_no) "
                        "VALUES (?,?,?,?,?,?,?)", (name, domain, f"https://{domain}/", "test", "verified", "email", no))
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


@pytest.mark.parametrize("email", ["victoria@brentviewestates.co.uk", "victoria@montaguesproperty.com",
                                   "victoria@dovesmanagement.co.uk", "chelsea@x.co.uk", "hope@x.co.uk",
                                   "kingston@x.co.uk"])
def test_a_place_that_is_a_first_name_is_checked_like_a_name(email):
    assert O.person_tokens(email, R.place_names.__defaults__ or ()) == [email.split("@")[0]]


@pytest.mark.officers_real
def test_victoria_is_held_when_the_officers_cant_be_checked_and_sent_when_no_officer_has_the_name(ctx, monkeypatch):
    firm = _firm(ctx)
    c = {"email": "victoria@brentviewestates.co.uk"}
    why = O.director_hold(ctx, c, firm, lookup=False)              # nothing cached, no look-up: fail closed
    assert why and "can't be checked" in why
    monkeypatch.setattr(O, "officers", lambda c_, no, lookup=True: [{"surname": "smith", "forenames": ["john"],
                                                                     "role": "director", "resigned": False}])
    assert O.director_hold(ctx, c, firm) is None                   # checked: no officer called Victoria
    monkeypatch.setattr(O, "matches_officer", lambda toks, offs: {"role": "director"})
    assert "officer (director" in O.director_hold(ctx, c, firm)    # an officer called Victoria: held


@pytest.mark.officers_real
@pytest.mark.parametrize("email", ["greetings@sachascott.co.uk", "justask@talbies.co.uk", "wewillhelp@jlea.co.uk",
                                   "hey@paradisus.co.uk", "cs@fairview.co.uk", "csinfo@csha.org.uk",
                                   "connect@letnex.co.uk", "wendover@christopherpallet.co.uk",
                                   "gideapark@luxhomes.co.uk", "blackstock@davidandrew.co.uk",
                                   "eastcote@bennettholmes.co.uk", "marshalswick@bh.co.uk", "abbots@x.co.uk"])
def test_role_words_and_our_districts_never_need_a_companies_house_call(ctx, monkeypatch, email):
    assert O.person_tokens(email) == []
    monkeypatch.setattr(O, "officers", lambda *a, **k: pytest.fail("no Companies House call for " + email))
    assert O.director_hold(ctx, {"email": email}, _firm(ctx), lookup=False) is None


def test_greetings_still_read_such_words_as_places_and_real_names_are_unchanged():
    assert R.not_a_person("victoria") and R.not_a_person("chelsea")     # 'Hello,' rather than 'Hi Victoria,'
    assert O.person_tokens("john.smith@x.co.uk") == ["john", "smith"] and O.person_tokens("info@x.co.uk") == []
    assert O.person_tokens("kensington@x.co.uk") == []                  # a place, not a common first name
    assert not (R.FORENAMES & R.NEVER_A_NAME)
