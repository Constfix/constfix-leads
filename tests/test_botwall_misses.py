"""Review of LEAD3's card B (48b5bd3, lead 16 Dec): bot walls guess.captcha_kind() missed. On 48b5bd3 a Cloudflare
'Performing security verification' Turnstile page and a 'please wait while we check your browser' gate read as
'script', an hCaptcha 'complete the security check' gate as 'form_widget' (both KEPT once finder.keep_captcha_sites is
on), and Sucuri's JS redirect, Wordfence's 'access limited' page, AWS WAF and SiteGround's sgcaptcha page as no CAPTCHA
at all (a normal site: kept whatever the switch, if the page carried proof). A bot wall is a refusal: never kept, never
emailed (Ray's rule). Normal pages with a CAPTCHA widget or script stay 'form_widget' / 'script'."""
import json
from pathlib import Path

import httpx
import pytest

from leadbot.finder import guess as G

FIX = Path(__file__).parent / "fixtures"
WALLS = sorted((FIX / "botwall").glob("*.html"))

NORMAL_HOME = ("<html><head><title>Oakmere Lettings | Lettings and block management in Enfield</title></head><body>"
               "<nav><a href='/'>Home</a> <a href='/landlords'>Landlords</a> <a href='/blocks'>Block management</a> "
               "<a href='/contact'>Contact</a></nav><h1>Oakmere Lettings</h1><p>Independent letting and block "
               "management in Enfield, Edmonton and Palmers Green since 2011. We look after landlords' homes and "
               "residents' management companies, arrange repairs and keep service charge accounts.</p><h2>Contact "
               "us</h2><p>Please tick 'I'm not a robot' before you send your message - we reply the same working "
               "day.</p><form action='/send' method='post'><input name='email'><textarea name='m'></textarea>"
               "<div class='g-recaptcha' data-sitekey='x'></div><button>Send</button></form><footer>Oakmere Lettings "
               "Ltd, company number 08123456, 12 Church Street, Enfield EN2 6AA.</footer></body></html>")
NORMAL_V3 = NORMAL_HOME.replace("<div class='g-recaptcha' data-sitekey='x'></div>", "") + \
    "<script src='https://www.google.com/recaptcha/api.js?render=6Lc'></script>"


@pytest.mark.parametrize("path", WALLS, ids=[p.stem for p in WALLS])
def test_every_bot_wall_is_a_challenge_and_never_kept(path):
    html = path.read_text()
    assert G.captcha_kind(html) == "challenge"
    h = G.site_hints(html)
    assert h.get("bot_wall") is True and h.get("captcha") is True and not G.captcha_site_ok(h)


def test_normal_pages_stay_widget_or_script():
    assert G.captcha_kind(NORMAL_HOME) == "form_widget" and G.captcha_site_ok(G.site_hints(NORMAL_HOME))
    assert G.captcha_kind(NORMAL_V3) == "script" and G.captcha_site_ok(G.site_hints(NORMAL_V3))
    for f in sorted((FIX / "captcha").glob("*.html")):              # the checker's realistic form pages
        assert G.captcha_kind(f.read_text()) != "challenge", f.name


@pytest.mark.parametrize("wall", ["wordfence_200", "sucuri_js", "cf_perf"])
@pytest.mark.parametrize("keep", [False, True])
def test_bulk_never_stores_a_wall_page_even_with_the_firms_number_on_it(ctx, monkeypatch, wall, keep):
    from tests.test_lead3_legal_relook import _bulk_discover
    from tests.test_lead3_name_proof_hardening import Net

    def web_(sites):
        n = Net(sites)
        monkeypatch.setattr(G, "resolves", n.resolves)
        return n, httpx.Client(transport=httpx.MockTransport(n.handler), follow_redirects=True)
    html = (FIX / "botwall" / f"{wall}.html").read_text().replace(
        "<body>", "<body><h1>Strawberry Star Lettings</h1>", 1)     # _bulk_discover adds the company number after </h1>
    f, run = _bulk_discover(ctx, monkeypatch, web_, html, keep)
    assert f is None and run.get("captcha_challenge") == 1, (wall, keep, json.dumps(run)[:300])
