"""NET1 17 Dec (live 15-16 Dec: 159 firms rejected 'ConnectError' / 'ConnectTimeout', 20 'HTTP 404 / 5xx' in two days;
the other spellings were only tried 7 days later by the second chance): when the STORED address fails for a reason
that says nothing about the firm, the checker tries the same site's other spellings at once - its home page, www <->
no www, then http - with the same honest client. A refusal (401 / 403 / 429 / challenge / robots.txt) is never
retried this way. Local mock transport only, no network; fake sites."""
import httpx
import pytest

from leadbot.checker import fixflags
from leadbot.checker import site as S
from leadbot.checker.site import crawl, home_alternates
from tests.test_finder import mock

HOME = "<html><head><title>Oak Blocks</title></head><body>" + "Block management in London. " * 20 + "</body></html>"


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(fixflags, "ON", dict(fixflags.ON))


def _handler(answers: dict, seen: list):
    """answers: 'scheme://host' -> status | 'connect' (ConnectError) | 'timeout' (ConnectTimeout); default 200."""
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        key = f"{req.url.scheme}://{req.url.host}"
        seen.append(f"{key}{req.url.path}")
        a = answers.get(key, 200)
        if a == "connect":
            raise httpx.ConnectError("name or service not known", request=req)
        if a == "timeout":
            raise httpx.ConnectTimeout("timed out", request=req)
        if isinstance(a, int) and a != 200:
            return httpx.Response(a, html="<p>nope</p>")
        return httpx.Response(200, html=HOME)
    return handler


def test_alternates_are_the_same_site_only():
    assert home_alternates("https://oakblocks.test/", "oakblocks.test") == [
        "https://www.oakblocks.test/", "http://oakblocks.test/", "http://www.oakblocks.test/"]
    assert home_alternates("https://www.oakblocks.test/", "oakblocks.test")[0] == "https://oakblocks.test/"
    assert home_alternates("https://oakblocks.test/about-us/team", "oakblocks.test")[0] == "https://oakblocks.test/"
    assert home_alternates("http://www.oakblocks.test/", "oakblocks.test") == [          # https first for http
        "https://www.oakblocks.test/", "https://oakblocks.test/", "http://oakblocks.test/"]
    assert len(home_alternates("https://oakblocks.test/x", "oakblocks.test")) == S.ALT_TRIES
    assert home_alternates("https://localhost/", "localhost") == []                 # not a public site name
    for u in home_alternates("https://oakblocks.test/", "oakblocks.test"):
        assert u.split("://")[1].removeprefix("www.").startswith("oakblocks.test/")


@pytest.mark.parametrize("stored,answers,landed", [
    ("https://oakblocks.test/", {"https://oakblocks.test": "connect"}, "https://www.oakblocks.test/"),
    ("https://www.oakblocks.test/", {"https://www.oakblocks.test": "timeout"}, "https://oakblocks.test/"),
    ("https://oakblocks.test/", {"https://oakblocks.test": "connect", "https://www.oakblocks.test": "connect"},
     "http://oakblocks.test/"),
    ("https://oakblocks.test/old/page.html", {}, "https://oakblocks.test/"),          # 404 on a deep address below
    ("https://oakblocks.test/", {"https://oakblocks.test": 503}, "https://www.oakblocks.test/"),
    ("http://www.oakblocks.test/", {"http://www.oakblocks.test": "connect"}, "https://www.oakblocks.test/"),
])
def test_a_network_error_or_404_tries_the_other_spellings_at_once(ctx, stored, answers, landed):
    seen = []
    if stored.endswith("page.html"):
        base = _handler(answers, seen)

        def handler(req):
            if req.url.path == "/old/page.html":
                seen.append("deep")
                return httpx.Response(404, html="<p>gone</p>")
            return base(req)
        mock(ctx, handler)
    else:
        mock(ctx, _handler(answers, seen))
    site = crawl(ctx.fetcher, stored, "oakblocks.test")
    assert site.pages and site.pages[0].url == landed, seen
    assert site.alt_from and site.alt_from[0] == stored


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_is_never_retried_under_another_spelling(ctx, status):
    seen = []
    mock(ctx, _handler({"https://oakblocks.test": status}, seen))
    site = crawl(ctx.fetcher, "https://oakblocks.test/", "oakblocks.test")
    assert not site.pages and site.error == f"blocked HTTP {status}"
    assert seen == ["https://oakblocks.test/"]                       # nothing else asked


def test_a_challenge_page_is_never_retried(ctx):
    seen = []

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append(str(req.url))
        return httpx.Response(503, html="<title>Just a moment...</title> cf-chl challenge-platform")
    mock(ctx, handler)
    site = crawl(ctx.fetcher, "https://oakblocks.test/", "oakblocks.test")
    assert site.error == "blocked challenge page" and seen == ["https://oakblocks.test/"]


def test_the_other_spelling_refusing_stops_there(ctx):
    seen = []
    mock(ctx, _handler({"https://oakblocks.test": "connect", "https://www.oakblocks.test": 403}, seen))
    site = crawl(ctx.fetcher, "https://oakblocks.test/", "oakblocks.test")
    assert not site.pages and site.error == "ConnectError"
    assert seen == ["https://oakblocks.test/", "https://www.oakblocks.test/"]   # no http try after a refusal


def test_all_spellings_down_keeps_the_first_reason(ctx):
    seen = []
    mock(ctx, _handler({k: "connect" for k in ("https://oakblocks.test", "https://www.oakblocks.test",
                                               "http://oakblocks.test", "http://www.oakblocks.test")}, seen))
    site = crawl(ctx.fetcher, "https://oakblocks.test/", "oakblocks.test")
    assert not site.pages and site.error == "ConnectError" and site.alt_from is None
    assert len(seen) == 1 + S.ALT_TRIES


def test_switch_off_tries_only_the_stored_address(ctx):
    fixflags.ON["home_alternates"] = False
    seen = []
    mock(ctx, _handler({"https://oakblocks.test": "connect"}, seen))
    site = crawl(ctx.fetcher, "https://oakblocks.test/", "oakblocks.test")
    assert not site.pages and site.error == "ConnectError" and seen == ["https://oakblocks.test/"]


def test_the_working_address_is_saved_on_the_firm(ctx, monkeypatch):
    """check._check stores what answered, so the forms / email lanes use it (and the event says what changed)."""
    from leadbot.checker import check as C
    seen = []
    mock(ctx, _handler({"https://oakblocks.test": "connect"}, seen))
    fid = ctx.db.insert("INSERT INTO firms(name, domain, website, source, status) VALUES (?,?,?,?,?)",
                        ("Oak Blocks Ltd", "oakblocks.test", "https://oakblocks.test/", "test", "checking"))
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
    ev: dict = {}
    try:
        C._check(ctx, firm, ev)
    except Exception:                       # noqa: BLE001 - later checks may reject a fake site; not this test's point
        pass
    assert ctx.db.scalar("SELECT website FROM firms WHERE id=?", (fid,)) == "https://www.oakblocks.test/"
    assert ev["website_fixed"] == {"was": "https://oakblocks.test/", "why": "ConnectError",
                                   "now": "https://www.oakblocks.test/"}
