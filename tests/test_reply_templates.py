"""Reply draft templates A-I (agent 9): MEMORY 6.4 lead-handling guide, house style, and the approved-list asks."""
import re

import pytest

from leadbot.facts import SIGN_OFF, SIGNATURE, check_text
from leadbot.outreach_mail.replies import CONTRACTOR_PACK, TEMPLATE_FOR, TEMPLATES, pick_template
from leadbot.outreach_mail.writer import APOLOGY, greeting

ASKS = {   # what each template must ask for / say (lower-case substrings)
    "A": ["£120 + vat", "quoted before work starts", "same price every day", "address", "supplier form",
          "approved contractor list"],
    "B": ["safecontractor and chas accredited", "fully insured", "ssip portal", CONTRACTOR_PACK.lower(),
          "capability statement", "supplier form", "approved contractor list"],
    "C": ["keeping our details on file", "back-up contractor", "who is the best person", "supplier form",
          "24/7 emergency call-out", CONTRACTOR_PACK.lower()],
    "D": ["property address and flat number", "description of the problem", "photos", "access details",
          "purchase order", "£120 + vat", "supplier form"],
    "E": ["calendar invite", "my number is below"],
    "F": [APOLOGY.lower()],
    "G": ["come back to you", "supplier form"],
    "H": ["approved contractor list", "how you'll send jobs", "quotes and invoices", "purchase order"],
    "I": ["approved contractor list", "supplier form", "who looks after contractor appointments",
          "how you usually send out jobs", CONTRACTOR_PACK.lower()],
}


def body(tpl, first="Jane"):
    return "\n\n".join([greeting(first), *TEMPLATES[tpl]]) + f"\n\n{SIGN_OFF}\n{SIGNATURE}"


def test_every_template_is_covered():
    assert set(TEMPLATES) == set(ASKS) == set("ABCDEFGHI")
    assert set(TEMPLATE_FOR.values()) <= set(TEMPLATES)


@pytest.mark.parametrize("tpl", sorted(ASKS))
def test_template_passes_checker_and_house_style(tpl):
    for first in ("Jane", None):
        b = body(tpl, first)
        r = check_text(b, "", first_email=False, require_opt_out=False, max_words=None)
        assert r.ok, (tpl, r.problems)
        assert b.startswith("Hi Jane," if first else "Hello,")
        assert b.endswith(f"{SIGN_OFF}\n{SIGNATURE}")
    paras = TEMPLATES[tpl]
    if tpl == "F":
        assert paras == [APOLOGY]                                   # one apology, nothing else
    else:
        assert 3 <= len(paras) <= 6, (tpl, len(paras))              # 3-6 short paragraphs
        assert all(len(p.split()) <= 60 for p in paras), tpl        # short
    text = " ".join(paras)
    assert "!" not in text
    prices = re.findall(r"£\s?(\d[\d,]*)", text)
    assert all(p == "120" for p in prices), (tpl, prices)           # only the call-out price
    if prices:
        assert tpl in ("A", "D")                                    # where MEMORY's guide uses it
    assert "attached" not in text.lower() and "attach" not in text.lower()   # "Send draft" sends text only
    for bad in ("info@", "8144", "same day", "same-day", "response time", "discount", "price list"):
        assert bad not in text.lower(), (tpl, bad)
    assert not re.search(r"within\s+\d", text, re.I)                 # no promised times


@pytest.mark.parametrize("tpl", sorted(ASKS))
def test_template_has_its_asks(tpl):
    text = " ".join(TEMPLATES[tpl]).lower()
    for ask in ASKS[tpl]:
        assert ask in text, (tpl, ask)


def test_every_template_moves_towards_the_approved_list():
    for tpl in "ABCDGI":                        # H = already approved, E = a call, F = apology
        t = " ".join(TEMPLATES[tpl]).lower()
        assert "supplier form" in t or "approved contractor list" in t, tpl


def test_pick_template():
    assert pick_template("price") == "A"
    assert pick_template("certs") == "B"
    assert pick_template("interested", "Yes, sounds good, tell me more") == "I"
    assert pick_template("interested", "Please send your insurance and CHAS certificates") == "B"
    assert pick_template("question", "Do you have a PQQ we can see?") == "B"
    assert pick_template("other", "Could you complete our supplier form?") == "B"
    assert pick_template("keep_on_file", "We'll keep your insurance details on file") == "C"   # category wins
    assert pick_template("job", "Leak at flat 3, certificate needed after") == "D"
    assert pick_template("call") == "E"
    assert pick_template("approved") == "H"
    assert pick_template("question", "Where are you based?") == "G"
    assert pick_template("something_new") == "G"


def test_facts_are_memory_facts():
    from pathlib import Path
    memory = Path(__file__).resolve().parents[1].joinpath("docs", "MEMORY.md").read_text()
    assert CONTRACTOR_PACK.removeprefix("https://") in memory
    assert 'SSIP Portal search "Constfix"' in memory
    assert "£120 + VAT" in memory and "24/7 emergency call-out" in memory
    assert "same price every day, including evenings, weekends, bank holidays" in memory
