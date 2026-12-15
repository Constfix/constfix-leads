"""INV4 (15 Dec 403 case): form messages in plain wording must not match the website-firewall (OWASP CRS) rules that
our current wording matched at paranoia level 2+. The patterns are copied from CRS (tests/fixtures/waf)."""
import json
import re
from pathlib import Path

from leadbot.facts import OPT_OUT_LINE, SAFE_OPT_OUT
from leadbot.forms import submit as S
from leadbot.forms import wording as W
from leadbot.outreach_mail import writer

RX = {k: re.compile(v, re.S) for k, v in json.loads(
    (Path(__file__).parent / "fixtures" / "waf" / "crs_patterns.json").read_text())["patterns"].items()}
FACT = "I saw that Nestlet London's portfolio includes urban apartments and family homes."


def _bodies():
    for grp in writer.FORM_VARIANTS.values():
        for label, (p1, p2) in grp.items():
            p2 = p2.replace("{fixes}", "fire doors and damp")
            yield label, (f"Hello,\n\n{FACT} {writer.INTRO}.\n\n{p2}\n\n{OPT_OUT_LINE}\n\n"
                          f"Kind regards,\nRay, ConstFix Ltd")


def _hits(text):
    low = text.lower()
    return [k for k, rx in RX.items() if rx.search(low) or rx.search(text)]


def test_current_wording_matches_the_firewall_rules():
    hit = {label: _hits(b) for label, b in _bodies()}
    assert all("942521" in h for h in hit.values())                 # every message: an apostrophe + a word


def test_plain_wording_matches_none():
    for label, b in _bodies():
        safe = W.waf_safe(b)
        assert _hits(safe) == [], (label, _hits(safe), safe)
        assert SAFE_OPT_OUT in safe and "'" not in safe and "24/7" not in safe


def test_meaning_kept():
    t = W.waf_safe(f"I'm Ray. We're accredited, 24/7. You can't miss it. Would you like a back-up team?\n\n{OPT_OUT_LINE}")
    assert t.startswith("I am Ray. We are accredited, round-the-clock. You cannot miss it. Would it help to have a")
    assert "reply no thanks and we will not contact you again" in t
    assert W.waf_safe("Nestlet London's portfolio") == "Nestlet London’s portfolio"
    assert W.has_opt_out(t) and W.has_opt_out(OPT_OUT_LINE) and not W.has_opt_out("hello")


def test_fit_message_keeps_the_plain_opt_out():
    body = W.waf_safe(f"Hello,\n\nI'm Ray from ConstFix Ltd. One. Two. Three.\n\n{OPT_OUT_LINE}\n\nKind regards,\nRay, ConstFix Ltd")
    short = S.fit_message(body, len(body) - 5)
    assert short is not None and SAFE_OPT_OUT in short
