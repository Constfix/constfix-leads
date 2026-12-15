"""leadbot.tools.dircheck: suggests card selectors for a directory listing (TPI-like page, 15 Dec structure)."""
from leadbot.finder.directories import cards, own_website
from leadbot.tools.dircheck import first_card_children, suggest

ENTRY = ('<div class="member-result"><img alt="" src="/logo{i}.png"><p class="member-title">Firm {i} Ltd</p>'
         '<p class="addr">{i} High Street, London, N1 1AA</p><ul class="links">'
         '<li><a href="https://www.firm{i}.co.uk">www.firm{i}.co.uk</a></li><li><a href="tel:0200000{i}">0200000{i}</a></li>'
         '<li><a href="/cdn-cgi/l/email-protection#abc">[email protected]</a></li></ul><h3>Ombudsman</h3><p>TPO</p></div>')
PAGE = ('<html><body><header><a href="https://www.linkedin.com/company/tpi">LinkedIn</a></header><main>'
        '<p>169 members found in London</p>' + "".join(ENTRY.format(i=i) for i in range(1, 6)) +
        '<nav><a href="?region=London&page=2#page-listing">2</a><a href="?region=London&page=2#page-listing">Next</a>'
        '</nav></main></body></html>')
BASE = "https://www.tpi.org.uk/tpi-community/member-directory/?region=London&q=&services=&page=1"


def test_suggest_finds_member_card_and_name():
    best = suggest(PAGE, BASE)
    assert best and best[0] == ("div.member-result", 5)
    kids = first_card_children(PAGE, best[0][0])
    assert ("p.member-title", "Firm 1 Ltd") in kids
    got = cards(PAGE, BASE, "div.member-result", "p.member-title")
    assert [(n, own_website(cl, "www.tpi.org.uk")) for n, cl in got][:2] == [
        ("Firm 1 Ltd", "https://www.firm1.co.uk"), ("Firm 2 Ltd", "https://www.firm2.co.uk")]
