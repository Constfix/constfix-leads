"""BLOCKB 16 Dec (R2 round 4): #3959 David Andrew Estates had 'troudgreen@davidandrew.co.uk' stored for its Stroud
Green branch (siblings archway@, highbury@, blackstock@ on the same home page) - cut short, a sure bounce on sales@'s
restart day (3% limit).
- the crawl reads an address only where a word starts: never the tail of a word split by inline tags
  ('<span>S</span>troudgreen@'), never after an HTML entity left in the text ('&#115;troudgreen@' is read whole);
- a stored one-word mailbox that is a place / branch word minus its first letter is held from cold email, so the
  firm is emailed at another address from its own site (or not at all);
- stored addresses are re-checked against their cached page with the fixed rule; cut ones are marked 'bad' (kept)."""
import json

import pytest

from leadbot.checker import rules
from leadbot.checker.check import contact_sendable
from leadbot.checker.email_cleanup import cut_short, recheck_cut, scan
from leadbot.checker.site import Site, _parse, page_emails, text_emails
from leadbot.outreach_mail.address_rules import static_hold
from leadbot.outreach_mail.common import pick_contact

D = "davidandrew.co.uk"
HOME = f"https://www.{D}/"


def emails(html):
    site = Site(domain=D, domains={D, f"www.{D}"})
    _parse(site, HOME, f"<html><body>{html}</body></html>", "home")
    return set(site.emails)


@pytest.mark.parametrize("snippet,expected", [
    # a first letter in its own inline element: the page reads 'Stroudgreen@', our spaced text 'S troudgreen@'
    ("<p>Stroud Green: <span class='dropcap'>S</span>troudgreen@davidandrew.co.uk</p>", set()),
    ("<p><b>S</b><span>troudgreen</span>@davidandrew.co.uk</p>", set()),
    # an entity left in the text (a page that escaped it twice): read whole
    ("<p>Stroud Green: &amp;#115;troudgreen@davidandrew.co.uk</p>", {"stroudgreen@davidandrew.co.uk"}),
    ("<a href='mailto:&amp;#115;troudgreen@davidandrew.co.uk'>Email</a>", {"stroudgreen@davidandrew.co.uk"}),
    # the siblings, written plainly, are untouched
    ("<p>Archway: archway@davidandrew.co.uk | Highbury: highbury@davidandrew.co.uk</p>",
     {"archway@davidandrew.co.uk", "highbury@davidandrew.co.uk"}),
    ("<p>E: <span>blackstock@davidandrew.co.uk</span></p>", {"blackstock@davidandrew.co.uk"}),
    ("<p><span>020 7263 1234</span><span>enquiries@davidandrew.co.uk</span></p>", {"enquiries@davidandrew.co.uk"}),
])
def test_an_address_starts_where_a_word_starts(snippet, expected):
    assert emails(snippet) == expected
    assert page_emails(f"<html><body>{snippet}</body></html>") == expected


def test_text_rule_never_starts_inside_a_word_or_after_an_escape():
    assert text_emails("Stroud Green\\nstroudgreen@davidandrew.co.uk") == []          # dropped, not cut
    assert text_emails("x=info@acme.co.uk") == []
    assert text_emails("Email:info@acme.co.uk") == ["info@acme.co.uk"]
    assert text_emails("(info@acme.co.uk)") == ["info@acme.co.uk"]


@pytest.mark.parametrize("local,word", [("troudgreen", "stroudgreen"), ("ighbury", "highbury"),
                                        ("nquiries", "enquiries"), ("ettings", "lettings")])   # live: #4128 ettings@
def test_place_or_role_word_minus_its_first_letter_is_cut(local, word):
    assert rules.cut_place(f"{local}@{D}") == word


@pytest.mark.parametrize("local", ["stroudgreen", "archway", "highbury", "blackstock", "info", "james", "sarah",
                                   "peter.wood", "david", "rachel", "emma", "oliver", "holly", "jo",
                                   # live 16 Dec: housing@karibu.org.uk was read as 'ahousing' cut short (the -ing rule)
                                   "housing", "funding", "billing", "booking", "parking", "accounting"])
def test_whole_mailboxes_and_peoples_names_are_not_cut(local):
    assert rules.cut_place(f"{local}@{D}") is None


def _firm_3959(ctx):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel, is_corporate) "
                        "VALUES (?,?,?,?,?,?,1)", ("David Andrew Estates Ltd", D, f"http://www.{D}/", "test",
                                                   "verified", "email"))
    ids = {}
    for local in ("troudgreen", "archway", "highbury", "blackstock"):
        ids[local] = ctx.db.insert(
            "INSERT INTO contacts(firm_id, email, source_url, source_kind, published_on_own_site, mx_ok) "
            "VALUES (?,?,?,?,1,1)", (fid, f"{local}@{D}", HOME, "own_site"))
    return fid, ids


def test_3959_is_never_emailed_at_the_cut_address(ctx):
    ctx.settings.dry_run = False
    fid, ids = _firm_3959(ctx)
    cut = ctx.db.one("SELECT * FROM contacts WHERE id=?", (ids["troudgreen"],))
    assert "cut short" in static_hold(ctx, cut)
    assert not contact_sendable(ctx, cut)
    assert contact_sendable(ctx, ctx.db.one("SELECT * FROM contacts WHERE id=?", (ids["archway"],)))
    picked = pick_contact(ctx, fid)
    assert picked is not None and picked["email"] != f"troudgreen@{D}" and picked["email"].endswith("@" + D)


class _Cache:
    """The crawl's page cache (PoliteFetcher._cache_path), without the web."""
    def __init__(self, tmp_path):
        self.dir = tmp_path

    def _cache_path(self, url):
        import hashlib
        return self.dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def put(self, url, html):
        self._cache_path(url).write_text(json.dumps({"url": url, "final_url": url, "status": 200, "text": html}))


def test_stored_addresses_are_rechecked_against_their_cached_page(ctx, tmp_path, monkeypatch):
    cache = _Cache(tmp_path)
    monkeypatch.setattr(ctx, "fetcher", cache, raising=False)
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status, channel) VALUES "
                        "('Blackstock Homes Ltd','bsh.co.uk','http://www.bsh.co.uk/','test','verified','email')")
    # cached under the URL the crawl asked for (http, the firm's website); the contact keeps the https page URL
    cache.put("http://www.bsh.co.uk/", "<html><body><p>Blackstock: <span>B</span>lackstock@bsh.co.uk</p>"
                                       "<p>Office: office@bsh.co.uk</p><p>&amp;#109;ain@bsh.co.uk</p></body></html>")
    rows = {}
    for e in ("lackstock@bsh.co.uk", "office@bsh.co.uk", "ain@bsh.co.uk", "gone@bsh.co.uk"):
        rows[e] = ctx.db.insert("INSERT INTO contacts(firm_id, email, source_url, source_kind, published_on_own_site, "
                                "mx_ok) VALUES (?,?,?,?,1,1)", (fid, e, "https://www.bsh.co.uk/", "own_site"))
    assert cut_short(ctx, "lackstock@bsh.co.uk", "https://www.bsh.co.uk/", "http://www.bsh.co.uk/")
    assert "main@bsh.co.uk" in cut_short(ctx, "ain@bsh.co.uk", "https://www.bsh.co.uk/", "http://www.bsh.co.uk/")
    assert cut_short(ctx, "office@bsh.co.uk", "https://www.bsh.co.uk/", "http://www.bsh.co.uk/") is None
    assert cut_short(ctx, "gone@bsh.co.uk", "https://www.bsh.co.uk/", "http://www.bsh.co.uk/") is None  # no verdict

    assert {b["email"] for b in scan(ctx)["bad"]} >= {"lackstock@bsh.co.uk", "ain@bsh.co.uk"}     # read-only
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts WHERE verify_status='bad'") == 0
    out = recheck_cut(ctx)
    assert {b["email"] for b in out} == {"lackstock@bsh.co.uk", "ain@bsh.co.uk"}
    bad = {r["email"] for r in ctx.db.all("SELECT email FROM contacts WHERE verify_status='bad'")}
    assert bad == {"lackstock@bsh.co.uk", "ain@bsh.co.uk"}
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts WHERE firm_id=?", (fid,)) == 4               # none deleted
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE type='cut_addresses'") == 1
    assert recheck_cut(ctx) == []


def test_nightly_recheck_marks_the_3959_address(ctx):
    _firm_3959(ctx)
    out = recheck_cut(ctx)
    assert [b["email"] for b in out] == [f"troudgreen@{D}"]
    assert ctx.db.scalar("SELECT verify_status FROM contacts WHERE email=?", (f"troudgreen@{D}",)) == "bad"
