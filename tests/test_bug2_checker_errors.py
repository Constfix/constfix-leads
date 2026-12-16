"""BUG1 backlog -> BUG2 (16 Dec): 'checker error (ValueError)' said nothing about where it happened, and #3412
primeresidentialpm.com failed twice and was never checked. A link on a template page like 'https://[your-domain]/contact'
or 'http://[object Object]' makes urljoin/urlparse raise ValueError, and one such link aborted the whole check.
Now bad links are skipped, and an unexpected checker error records its message and our file:line (redacted)."""
import json

import pytest

from leadbot.checker import check_firm
from leadbot.checker import check as checkmod
from tests.test_checker import ACME, CH_ACME, add_firm, firm, web  # noqa: F401  fixtures

BAD_LINKS = ('<a href="https://[your-domain]/contact">Contact</a> <a href="http://[object Object]/about">About</a> '
             '<a href="https://acmeblocks.co.uk:abc/x">x</a> <a href="//[::1">y</a> '
             '<iframe src="https://[portal]/report"></iframe>')


def test_a_page_with_placeholder_links_is_still_checked(ctx, web):
    ctx.budget.set_cap(100)
    web["sites"]["acmeblocks.co.uk"] = {p: html.replace("</body>", BAD_LINKS + "</body>") for p, html in ACME.items()}
    web["ch"]["08123456"] = CH_ACME
    web["mv"]["info@acmeblocks.co.uk"] = "catch_all"
    fid = add_firm(ctx, "Acme Block Management", "acmeblocks.co.uk")
    assert check_firm(ctx, fid) == "verified", firm(ctx, fid)["reject_reason"]


def test_an_unexpected_checker_error_records_what_and_where(ctx, web, monkeypatch):
    def boom(*a, **k):
        raise ValueError("token=abcdefghijklmnopqrstuvwxyz0123456789 bad thing")
    monkeypatch.setattr(checkmod, "crawl", boom)
    fid = add_firm(ctx, "Some Firm Ltd", "somefirm.co.uk")
    assert check_firm(ctx, fid) == "rejected"
    assert firm(ctx, fid)["reject_reason"] == "checker error (ValueError), retry later"     # still retried as before
    ev = json.loads(ctx.db.scalar("SELECT data FROM events WHERE type='rejected' AND firm_id=?", (fid,)))
    err = ev["error"]
    assert err["error"] == "ValueError" and "bad thing" in err["message"]
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in json.dumps(ev)                       # redacted
    assert err["where"].startswith("checker/") and err["where"].split(":")[0].endswith(".py")
