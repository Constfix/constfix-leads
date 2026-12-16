"""R2 round 7 card A: a READ-ONLY dry-run count for the contractor (subcontract) lane (OFF; Ray decides). The snapshot
is streamed with the lane's own rules (SIC 81100 / 43xxx, our areas, maintenance / FM name, accounts > micro, 2+
years); nothing goes into ch_bulk or firms; a small website sample with the free finder (fake here)."""
import csv
import io
import zipfile

import pytest

from leadbot.finder import guess, sub_count

HEADER = ["CompanyName", "CompanyNumber", "RegAddress.PostTown", "RegAddress.PostCode", "CompanyCategory",
          "CompanyStatus", "IncorporationDate", "Accounts.AccountCategory", "SICCode.SicText_1", "SICCode.SicText_2",
          "SICCode.SicText_3", "SICCode.SicText_4"]
ROWS = [
    ["ACME FACILITIES MANAGEMENT LTD", "10000001", "LONDON", "E8 1AA", "Private Limited Company", "Active",
     "01/02/2015", "SMALL", "81100 - Combined facilities support activities", "", "", ""],          # kept
    ["BRIGHT PROPERTY MAINTENANCE LTD", "10000002", "CROYDON", "CR0 1AA", "Private Limited Company", "Active",
     "01/02/2018", "FULL", "43999 - Other specialised construction activities n.e.c.", "", "", ""],  # kept (big)
    ["TINY FACILITIES LTD", "10000003", "LONDON", "E8 2AA", "Private Limited Company", "Active", "01/02/2015",
     "MICRO ENTITY", "81100 - Combined facilities support activities", "", "", ""],                 # micro: out
    ["NEW FACILITIES MANAGEMENT LTD", "10000004", "LONDON", "E8 3AA", "Private Limited Company", "Active",
     "01/06/2026", "SMALL", "81100 - Combined facilities support activities", "", "", ""],          # too young
    ["NORTHERN FACILITIES LTD", "10000005", "LEEDS", "LS1 1AA", "Private Limited Company", "Active", "01/02/2015",
     "SMALL", "81100 - Combined facilities support activities", "", "", ""],                        # not our area
    ["ACME BLOCK MANAGEMENT LTD", "10000006", "LONDON", "E8 4AA", "Private Limited Company", "Active", "01/02/2015",
     "SMALL", "68320 - Management of real estate on a fee or contract basis", "", "", ""],          # not the lane
    ["ACME FACILITIES SERVICES LTD", "10000007", "LONDON", "E8 5AA", "Private Limited Company", "Dissolved",
     "01/02/2015", "SMALL", "81100 - Combined facilities support activities", "", "", ""],          # not active
    # card B: a block manager in Brighton (BN) would pass our current rules if BN were ours; one in Leeds never
    ["HOVE BLOCK MANAGEMENT LTD", "10000008", "HOVE", "BN3 1AA", "Private Limited Company", "Active", "01/02/2015",
     "SMALL", "68320 - Management of real estate on a fee or contract basis", "", "", ""],
    ["LEEDS BLOCK MANAGEMENT LTD", "10000009", "LEEDS", "LS2 1AA", "Private Limited Company", "Active", "01/02/2015",
     "SMALL", "68320 - Management of real estate on a fee or contract basis", "", "", ""],
]


@pytest.fixture
def snap(ctx, tmp_path, monkeypatch):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADER)
    w.writerows(ROWS)
    z = tmp_path / "part.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("BasicCompanyData-2026-12-16-part1_7.csv", buf.getvalue())
    monkeypatch.setattr(sub_count.ch_bulk, "latest_parts", lambda c: ("2026-12-16", ["https://x/part1.zip"]))
    monkeypatch.setattr(sub_count, "_download", lambda c, url, dest: dest.write_bytes(z.read_bytes()) or True)
    monkeypatch.setattr(ctx.settings, "data_dir", tmp_path / "data", raising=False)
    return ctx


def test_counts_with_the_lanes_rules_and_stores_nothing(snap):
    ctx = snap
    before = (ctx.db.scalar("SELECT COUNT(*) FROM firms"), ctx.db.scalar("SELECT COUNT(*) FROM sqlite_master WHERE "
                                                                          "name='ch_bulk'"))
    res = sub_count.run_part(ctx, 0)
    assert res["finished"] and res["rows"] == 9 and res["kept"] == 2 and res["card_b"] == 1
    st = sub_count._state(ctx)
    assert sorted(r["company_no"] for r in st["kept"]["0"]) == ["10000001", "10000002"]
    assert (ctx.db.scalar("SELECT COUNT(*) FROM firms"),
            ctx.db.scalar("SELECT COUNT(*) FROM sqlite_master WHERE name='ch_bulk'")) == before
    if before[1]:
        assert ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk") == 0
    assert sub_count.run_part(ctx, 0)["note"] == "already counted"                  # once per part
    text = "\n".join(sub_count.summary(ctx))
    assert "Kept with the lane's rules" in text and "2 companies" in text and "81100" in text and "43999" in text
    assert "parts counted 1/1" in text
    assert "Card B (areas MK, BN, CT, CO - NOT added; Ray decides): 1 companies" in text and "BN 1" in text


def test_small_website_sample_gives_the_estimate(snap, monkeypatch):
    ctx = snap
    sub_count.run_part(ctx, 0)
    seen = []

    def fake(client, ua, name, company_no=None, postcode=None, **k):
        seen.append(name)
        if name.startswith("ACME"):
            return guess.Guess("https://acmefm.co.uk/", 1, 0.1, "names the firm", {"wordpress": True, "cf7": True},
                               "company_no")
        return guess.Guess(None, 1, 0.1, "no site names the firm")
    monkeypatch.setattr(guess, "guess", fake)
    res = sub_count.sample(ctx, 30)
    assert res["n"] == 2 and res["sites"] == 1 and res["form_signs"] == 1 and len(seen) == 2
    text = "\n".join(sub_count.summary(ctx))
    assert "Website sample (2 random kept rows" in text and "~1 with a findable website" in text
