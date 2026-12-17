"""RATES1 17 Dec: business-rates files about money owed / owing (arrears, write-backs, credits, debts) are never read,
whatever the licence; councils looked at and not cleared are recorded (no re-check blind). Fake URLs only."""
from leadbot.finder import rates


def test_distress_files_are_never_listed_or_picked():
    for bad in ("https://x.example/Transparency/NDR/arrears.xls", "https://x.example/NDR/write_backs.xls",
                "https://x.example/NDR/credits.xls", "https://x.example/business-rates-accounts-in-credit.csv",
                "https://x.example/nndr%20write%20offs.xlsx", "https://x.example/NNDR-debts-2026.csv",
                "https://x.example/liability-orders.csv"):
        assert rates.distress(bad), bad
    for ok in ("https://data.brent.gov.uk/NNDR_Brent_31_10_2026.xlsx",
               "https://www.sutton.gov.uk/Full%20list%20of%20business%20rates%20accounts%20as%20at%20310526.csv",
               "https://blob.datopian.com/r/NNDR%20QUARTERLY%20REPORT%20%40JAN%2026-iwF3JX.csv",
               "https://x.example/empties.xlsx", "https://x.example/no_relief.xlsx"):
        assert not rates.distress(ok), ok


def test_page_file_skips_distress_links():
    class Page:
        ok, error, block_why, status, final_url = True, None, None, 200, "https://www.sutton.gov.uk/nndr"
        text = ('<a href="/f/accounts-in-credit-2026.csv">Accounts in credit</a>'
                '<a href="/f/full-list-of-business-rates-accounts.csv">Full list of business rates accounts</a>')

    class F:
        def allowed(self, u):
            return True

        def get(self, u, use_cache=False):
            return Page()
    f = {"url": "", "page": "https://www.sutton.gov.uk/nndr", "match": None, "council": "Sutton"}
    u, why, _ = rates.page_file(F(), f)
    assert why is None and u.endswith("full-list-of-business-rates-accounts.csv")


class _Lim:
    def __init__(self, base, files):
        self.base, self.files = base, files

    def get(self, *keys, default=None):
        if keys[:3] == ("finder", "rates", "files"):
            return self.files
        return self.base.get(*keys, default=default)

    def __getattr__(self, name):
        return getattr(self.base, name)


def test_listed_distress_file_is_ignored(ctx):
    ctx.limits = _Lim(ctx.limits, ({"council": "Sutton", "url": "https://www.sutton.gov.uk/f/nndr-arrears.csv"},
                                   {"council": "Sutton", "url": "https://www.sutton.gov.uk/f/full-list.csv"}))
    got = [f["url"] for f in rates.files(ctx)]
    assert got == ["https://www.sutton.gov.uk/f/full-list.csv"]


def test_not_cleared_councils_stay_out_and_never_includes_barnet_camden():
    for k in rates.NOT_CLEARED:
        assert rates.cleared(k) is None, k
    assert set(rates.CLEARED) == {"brent", "sutton", "hounslow"}
    assert rates.never("Barnet") and rates.never("https://www.camden.gov.uk/x.csv")
