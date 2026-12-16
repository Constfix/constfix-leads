"""B6 (16 Dec, REVIEW1 S2 + N1): director-rule gaps after 9c79ee0. Never a director's email: an address that may be
a person is checked against the Companies House officers and held when they can't be checked (fail closed).
- an initial + a surname that is a place (j.hayes@, s.walton@, r.holloway@, j.sutton@ ...): the single letter was
  skipped, so the place surname decided - now an initial / word next to a word is always a person;
- place words that are also first names (brent@, angel@, kenton@, langley@, harlow@, leyton@, richmond@);
- cs / hi only as the whole mailbox are a role (cs.smith@ may be Chris Smith)."""
import pytest

from leadbot.checker import officers as O


def _firm(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, company_no) VALUES "
                        "('Brentwood Lettings Ltd', 'brentwood-lettings.co.uk', 'https://brentwood-lettings.co.uk/', "
                        "'test', 'verified', 'email', '01234567')")
    return ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))


PERSONS = ["j.hayes@x.co.uk", "s.walton@x.co.uk", "r.holloway@x.co.uk", "m.bedford@x.co.uk", "p.crawley@x.co.uk",
           "t.langley@x.co.uk", "c.windsor@x.co.uk", "a.ashford@x.co.uk", "j.sutton@x.co.uk", "hayes.j@x.co.uk",
           "brent@x.co.uk", "angel@x.co.uk", "kenton@x.co.uk", "langley@x.co.uk", "harlow@x.co.uk",
           "leyton@x.co.uk", "richmond@x.co.uk", "cs.smith@x.co.uk"]


@pytest.mark.officers_real
@pytest.mark.parametrize("email", PERSONS)
def test_may_be_a_person_so_checked_and_held_when_the_officers_cant_be_checked(ctx, email):
    assert O.person_tokens(email)
    why = O.director_hold(ctx, {"email": email}, _firm(ctx), lookup=False)
    assert why                                  # held: officers can't be checked (or the name is the firm's own)


@pytest.mark.officers_real
@pytest.mark.parametrize("email", ["cs@x.co.uk", "hi@x.co.uk", "lettings.team@x.co.uk", "sales.lettings@x.co.uk",
                                   "greetings@x.co.uk", "info@x.co.uk"])
def test_role_mailboxes_need_no_check(ctx, monkeypatch, email):
    monkeypatch.setattr(O, "officers", lambda *a, **k: pytest.fail("no Companies House call for " + email))
    assert O.person_tokens(email) == [] and O.director_hold(ctx, {"email": email}, _firm(ctx), lookup=False) is None
