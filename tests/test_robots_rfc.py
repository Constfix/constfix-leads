"""ENH2 (16 Dec): robots.txt read as RFC 9309 says, whatever Python the server runs. Python 3.12's robotparser
ignores '*' / '$' (Propertymark's 'Disallow: /*?searchQuery=' counted as allowed). No network."""
import subprocess
import sys
from pathlib import Path

from leadbot.http import USER_AGENT, PoliteFetcher
from leadbot.robots import Robots

PM = """# Propertymark-style
User-agent: GPTBot
Disallow: /

User-agent: *
Disallow: /*?searchQuery=
Disallow: /search.html?sortBy=
Disallow: /*.pdf$
Allow: /private/open
Disallow: /private
Sitemap: https://www.pm.test/sitemap.xml
"""


def rb(text):
    r = Robots()
    r.parse(text.splitlines())
    return r


def test_wildcards_end_anchor_and_longest_match():
    r = rb(PM)
    ok = lambda path: r.can_fetch(USER_AGENT, "https://www.pm.test" + path)  # noqa: E731
    assert not ok("/find-an-expert.html?searchQuery=London")
    assert not ok("/search.html?searchQuery=SE1&x=1") and not ok("/search.html?sortBy=name&page=2")
    assert ok("/find-an-expert.html") and ok("/find-an-expert.html?page=2") and ok("/company/oak-1.html")
    assert not ok("/files/a.pdf") and ok("/files/a.pdf?download=1")               # '$' anchors the end
    assert ok("/private/open/x") and not ok("/private/x")                         # longest rule wins
    assert ok("/robots.txt")


def test_groups_our_agent_else_star_and_ties():
    r = rb("User-agent: *\nDisallow: /\n\nUser-agent: ConstFixLeadBot\nUser-agent: other\nDisallow: /admin\n")
    assert r.can_fetch(USER_AGENT, "https://x.test/page") and not r.can_fetch(USER_AGENT, "https://x.test/admin/1")
    assert not r.can_fetch("SomeoneElse/1.0", "https://x.test/page")
    r = rb("User-agent: *\nDisallow: /a\nAllow: /a\n")
    assert r.can_fetch(USER_AGENT, "https://x.test/a/b")                           # tie: Allow wins
    r = rb("User-agent: *\nDisallow:\n")
    assert r.can_fetch(USER_AGENT, "https://x.test/anything")                      # empty Disallow = all allowed
    r = rb("User-agent: ConstFixLeadBot\nDisallow:\n\nUser-agent: *\nDisallow: /\n")
    assert r.can_fetch(USER_AGENT, "https://x.test/x")                             # our own group, no rules
    assert rb("Disallow: /\n").can_fetch(USER_AGENT, "https://x.test/x")           # rule before any user-agent
    assert not rb("User-agent: *\nDisallow: /caf%C3%A9\n").can_fetch(USER_AGENT, "https://x.test/café/menu")


def test_polite_fetcher_uses_it(tmp_path):
    class C:
        def get(self, url):
            return type("R", (), {"status_code": 200, "text": PM})()
    f = PoliteFetcher(tmp_path, client=C())
    assert not f.allowed("https://www.pm.test/find-an-expert.html?searchQuery=London")
    assert f.allowed("https://www.pm.test/find-an-expert.html")


def test_python_312_parser_really_misses_it():
    py = Path("/usr/bin/python3.12")
    if not py.exists():
        return
    code = ("import urllib.robotparser as r; p=r.RobotFileParser(); p.parse(open(0).read().splitlines()); "
            "print(p.can_fetch('ConstFixLeadBot/1.0', 'https://www.pm.test/find-an-expert.html?searchQuery=London'))")
    out = subprocess.run([str(py), "-I", "-c", code], input=PM, capture_output=True, text=True, timeout=30).stdout
    assert out.strip() == "True"                     # why leadbot.robots exists (the server image is Python 3.12)
    assert sys.version_info >= (3, 11)
