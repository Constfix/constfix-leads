"""Email address quality (agent 12). Live 15 Dec: sales@ got Office 365 bounces for addresses like
'2300enquiries@newagelettings.co.uk' — a phone number ending 2300 glued to 'enquiries@' when page text was joined
without spaces. Each snippet below is a realistic contact-page shape."""
import json

import pytest

from leadbot.checker import rules
from leadbot.checker.check import contact_sendable
from leadbot.checker.email_cleanup import main as cleanup_main, scan
from leadbot.checker.site import Site, _parse, text_emails

D = "acme.co.uk"


def emails(html, kind="contact", url=f"https://{D}/contact-us"):
    site = Site(domain=D, domains={D})
    _parse(site, url, f"<html><body>{html}</body></html>", kind)
    return site


def cf(email, key=0x42):
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


# (html snippet, expected addresses)
CASES = [
    # the live bug: phone and email in neighbouring inline elements
    ("<p><span>020 8123 2300</span><span>enquiries@acme.co.uk</span></p>", {"enquiries@acme.co.uk"}),
    ("<p>Tel 020 8123 2300enquiries@acme.co.uk</p>", {"enquiries@acme.co.uk"}),
    ("<div>T: 020 7946 0000<a>info@acme.co.uk</a></div>", {"info@acme.co.uk"}),
    ("<li><i class='icon-phone'></i>020 7946 0000</li><li><i class='icon-mail'></i>office@acme.co.uk</li>",
     {"office@acme.co.uk"}),
    ("<p>E: info@acme.co.uk</p>", {"info@acme.co.uk"}),
    ("<p>Email:enquiries@acme.co.uk</p>", {"enquiries@acme.co.uk"}),
    ("<p>Email: <strong>lettings@acme.co.uk</strong></p>", {"lettings@acme.co.uk"}),
    ("<p>Contact us at INFO@ACME.CO.UK.</p>", {"info@acme.co.uk"}),
    ("<p>Write to (hello@acme.co.uk), or call.</p>", {"hello@acme.co.uk"}),
    ("<p>info@acme.co.ukTel 020 7946 0000</p>", {"info@acme.co.uk"}),
    ("<p>Jane: jane.smith@acme.co.uk; Bob: bob.jones@acme.co.uk</p>", {"jane.smith@acme.co.uk", "bob.jones@acme.co.uk"}),
    ("<a href='mailto:Info@Acme.co.uk?subject=Enquiry'>Email us</a>", {"info@acme.co.uk"}),
    ("<a href='mailto:sales@acme.co.uk,lettings@acme.co.uk'>Email</a>", {"sales@acme.co.uk", "lettings@acme.co.uk"}),
    (f"<a href='/cdn-cgi/l/email-protection#{cf('blocks@acme.co.uk')}'>[email protected]</a>", {"blocks@acme.co.uk"}),
    (f"<span class='__cf_email__' data-cfemail='{cf('pm@acme.co.uk')}'>[email protected]</span>", {"pm@acme.co.uk"}),
    ("<p>info [at] acme [dot] co.uk</p>", {"info@acme.co.uk"}),
    ("<img src='/img/logo@2x.png'><p>Logo</p>", set()),
    ("<p>For example: name@example.com</p>", set()),
    ("<p>Mobile 07700 900123 or 07700900123jane@acme.co.uk</p>", set()),      # name glued to digits: drop
    ("<p>2300enquiries2@acme.co.uk</p>", set()),
    ("<p>tel:info@acme.co.uk</p>", {"info@acme.co.uk"}),                       # ':' is a clean boundary
    ("<p>telinfo@acme.co.uk</p>", set()),                                       # label glued on: drop
    ("<p>wwwinfo@acme.co.uk</p>", set()),
    ("<p>info@acme.couk</p>", set()),                                           # typo
    ("<p>bob@gmail.com</p>", set()),                                            # personal webmail: never
    ("<a href='mailto:acmelettings@gmail.com'>Email</a>", set()),               # not even as a link (Ray's rule)
    ("<p>info@acme..co.uk</p>", set()),
    ("<p>Our address<br>12 High St<br>info@acme.co.uk<br>020 7946 0000</p>", {"info@acme.co.uk"}),
    ("<table><tr><td>Phone</td><td>0207 946 0000</td></tr><tr><td>Email</td><td>reception@acme.co.uk</td></tr></table>",
     {"reception@acme.co.uk"}),
]


@pytest.mark.parametrize("snippet,expected", CASES)
def test_extraction_snippets(snippet, expected):
    assert set(emails(snippet).emails) == expected


def test_mailto_beats_glued_text_in_either_order():
    a = emails("<p>2300enquiries@acme.co.uk</p><a href='mailto:enquiries@acme.co.uk'>mail</a>")
    assert set(a.emails) == {"enquiries@acme.co.uk"} and a.email_kinds["enquiries@acme.co.uk"] == "mailto"
    b = Site(domain=D, domains={D})
    _parse(b, f"https://{D}/", "<a href='mailto:enquiries@acme.co.uk'>mail</a>", "home")
    _parse(b, f"https://{D}/contact", "<p>Tel 2300enquiries@acme.co.uk</p>", "contact")
    assert set(b.emails) == {"enquiries@acme.co.uk"}


def test_page_text_for_quotes_unchanged():
    site = Site(domain=D, domains={D})
    page = _parse(site, f"https://{D}/about", "<p><span>We manage</span><span>40 blocks</span></p>", "about")
    assert "We manage40 blocks" in page.text          # quote text keeps its old joining (facts are verified on it)


@pytest.mark.parametrize("addr,why", [
    ("2300enquiries@newagelettings.co.uk", "digits"), ("telinfo@x.co.uk", "label"), ("phoneoffice@x.co.uk", "label"),
    ("faxinfo@x.co.uk", "label"), ("www.info@x.co.uk", "label"), ("emailenquiries@x.co.uk", "label"),
    ("logo@2x.png", "file"), ("info@x.couk", "typo"), ("a@gmial.com", "typo"), ("info@x.con", "typo"),
    ("x..y@x.co.uk", "dots"), (".x@x.co.uk", "dots"), ("info@x.co.uktel", "glued"), ("you@example.com", "placeholder"),
    ("605a7b@sentry-next.wixpress.com", "placeholder"), ("info@", "syntax"), ("in fo@x.co.uk", "syntax"),
])
def test_email_problem_rejects(addr, why):
    p = rules.email_problem(addr)
    assert p and why in p.replace("phone number", "digits").replace("file name", "file").replace("glued on", "label") \
        .replace("placeholder or system", "placeholder").replace("bad syntax", "syntax syntax").replace("(dots)", "dots"), p


@pytest.mark.parametrize("addr", ["info@acme.co.uk", "jane.smith@acme.co.uk", "24hr@acme.co.uk", "stella@acme.co.uk",
                                  "hotels@acme.com", "eric@acme.london", "a@x.com", "lettings+web@acme.co.uk",
                                  "info@lettings.acme.co.uk", "o'brien@acme.co.uk".replace("'", "")])
def test_email_problem_accepts(addr):
    assert rules.email_problem(addr) is None


LIVE_BAD = ["7554info@blakestanley.co.uk", "7722propertymanagement@empirechase.co.uk", "1888info@humphreyandbrand.co.uk",
            "0002hello@truuli.co.uk", "0444info@verulamsurveyors.co.uk", "6545callan@abelsresidential.com",
            "460222info@aldertonassociates.co.uk", "349040info@armadillo-safety.co.uk", "033info@eamessurvey.co.uk",
            "3642info@j7fire.co.uk", "8072info@aihpg.com", "192@parkheath.com", "2300enquiries@newagelettings.co.uk",
            "33info@acme.co.uk", "nisaralvi347@gmail.com", "someone@hotmail.co.uk", "x@outlook.com", "y@btinternet.com",
            "z@icloud.com", "w@yahoo.co.uk", "v@aol.com"]


@pytest.mark.parametrize("addr", LIVE_BAD)
def test_live_bad_addresses_rejected(addr):
    assert rules.email_problem(addr), addr


def test_mailto_allows_digits_and_freemail_domain_rules():
    assert rules.email_problem("123lettings@acme.co.uk") and not rules.email_problem("123lettings@acme.co.uk", in_mailto=True)
    assert rules.email_problem("bob@gmail.com", {D}) and rules.email_problem("bob@gmail.com", {D}, True)   # never
    assert rules.email_problem("info@other.co.uk", {D}) == "not the firm's own domain"
    assert rules.email_problem("info@mail.acme.co.uk", {D}) is None
    assert rules.email_class("2300enquiries@acme.co.uk", {D}) is None and rules.email_class("info@acme.co.uk", {D}) == "own"


def _contact(ctx, email, **kw):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                        ("Acme Ltd", D, f"https://{D}/", "test", "verified"))
    cols = {"firm_id": fid, "email": email, "source_url": f"https://{D}/contact", "source_kind": "own_site",
            "published_on_own_site": 1, "mx_ok": 1, **kw}
    cid = ctx.db.insert(f"INSERT INTO contacts({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values()))
    return ctx.db.one("SELECT * FROM contacts WHERE id=?", (cid,))


def test_send_guard_refuses_glued_address(ctx):
    ctx.settings.dry_run = True
    assert not contact_sendable(ctx, _contact(ctx, "2300enquiries@acme.co.uk", verify_status="good"))


def test_send_guard_refuses_webmail(ctx):
    ctx.settings.dry_run = True
    assert not contact_sendable(ctx, _contact(ctx, "nisaralvi347@gmail.com", verify_status="good"))


def test_cleanup_flags_every_live_case(ctx, capsys):
    fid = ctx.db.insert("INSERT INTO firms(name, domain, source, status) VALUES ('X','x.co.uk','t','verified')")
    for e in LIVE_BAD:
        ctx.db.insert("INSERT INTO contacts(firm_id, email, source_url, source_kind, published_on_own_site, mx_ok) "
                      "VALUES (?,?,?,?,1,1)", (fid, e, "https://x.co.uk/c", "own_site"))
    res = scan(ctx)
    assert {b["email"] for b in res["bad"]} == set(LIVE_BAD)
    cleanup_main([], ctx=ctx)
    out = capsys.readouterr().out
    assert all(e in out for e in LIVE_BAD)


def test_cleanup_is_read_only_until_apply(ctx, capsys):
    bad = _contact(ctx, "2300enquiries@newagelettings.co.uk")
    ok = ctx.db.insert("INSERT INTO contacts(firm_id, email, source_url, source_kind, published_on_own_site, mx_ok) "
                       "VALUES (?,?,?,?,1,1)", (bad["firm_id"], "info@acme.co.uk", f"https://{D}/c", "own_site"))
    assert cleanup_main([], ctx=ctx) == 0
    out = capsys.readouterr().out
    assert "2300enquiries@newagelettings.co.uk" in out and "starts with digits" in out and "read-only" in out
    assert ctx.db.scalar("SELECT verify_status FROM contacts WHERE id=?", (bad["id"],)) is None   # nothing changed
    cleanup_main(["--apply"], ctx=ctx)
    assert ctx.db.scalar("SELECT verify_status FROM contacts WHERE id=?", (bad["id"],)) == "bad"
    assert ctx.db.scalar("SELECT verify_status FROM contacts WHERE id=?", (ok,)) is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM contacts") == 2                                       # never deletes
    assert not contact_sendable(ctx, ctx.db.one("SELECT * FROM contacts WHERE id=?", (bad["id"],)))
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='email_cleanup'"))
    assert ev["marked_bad"] == 1


def test_cleanup_trusts_a_cached_mailto(ctx):
    c = _contact(ctx, "123lettings@acme.co.uk")
    cp = ctx.fetcher._cache_path(c["source_url"])
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps({"url": c["source_url"], "final_url": c["source_url"], "status": 200,
                              "text": "<a href='mailto:123lettings@acme.co.uk'>mail</a>"}))
    assert scan(ctx)["bad"] == []


def test_text_emails_helper():
    assert text_emails("Tel 020 8123 2300enquiries@newagelettings.co.uk") == ["enquiries@newagelettings.co.uk"]
    assert text_emails("x info@a.co.ukTel") == ["info@a.co.uk"]


def test_a_mailto_forms_address_is_read_like_a_mailto_link():
    """Live 16 Dec (pulat, protecfiresafety): a form whose Send only opens the email program names its address only in
    action="mailto:..." - published on their own page, so the checker reads it like a mailto link."""
    a = emails("<form action='mailto:Lettings@acme.co.uk?subject=Enquiry' method='post'><input name='n'></form>")
    assert set(a.emails) == {"lettings@acme.co.uk"} and a.email_kinds["lettings@acme.co.uk"] == "mailto"
