"""BUG1 16 Dec: dircheck --source <name> --anchors shows every link's container and which match the profile pattern
(ARHM read its site menu as members; ATaC's London page gave 0 profile links)."""
import importlib.util
import sys
from pathlib import Path

from leadbot.tools import dircheck

PAGE = """<html><body><nav id="menu"><a href="/news">News</a><a href="/publications">Publications</a></nav>
<main><div class="member-list"><ul><li class="member"><a href="/housing-21">Housing 21</a> Tel 0121 000 0000</li>
<li class="member"><a href="/peabody">Peabody</a> SE1 7PB</li></ul></div>
<p>Email us: info@x.org</p><a href="https://twitter.com/x">t</a></main></body></html>"""


def test_anchors_show_where_profile_links_live():
    out = dircheck.anchors(PAGE, "https://www.arhm.org/member-search/", r"^/[a-z0-9-]{3,}/?$")
    assert out[0] == "5 links; matching the profile pattern 4"
    assert any("profile links under [main > div.member-list > ul > li.member]: 2" in o for o in out)
    assert any("profile links under [nav#menu]: 2" in o for o in out)
    assert any("blocks with an email / postcode / phone" in o for o in out)
    assert any(o.startswith("  P site Housing 21") for o in out)


def test_allowlisted():
    spec = importlib.util.spec_from_file_location("upd_core_bug1a", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_bug1a"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot tools.dircheck --source arhm --anchors\n")
