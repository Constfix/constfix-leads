"""Lead 16 Dec (measure b5-src-1): the charities source stays OFF until filtered. Classification 107
'Accommodation/housing' is ticked by many charities that don't run homes - the 646 kept were topped by Action for
Children, Age UK, RNIB, CAFOD, Migrant Help. Now a housing word in the charity's NAME or its register ACTIVITIES text,
and national non-housing charities out (no housing word in the name and income >= GBP 20m or a national word in the
name); keep_names re-admits one a person checked."""
import pytest

from leadbot.finder import charities as C
from tests.test_blockb_charities import CH_HEAD, CLASS, _on, _zip, ch_row


def row(org, name, activities, income="250000"):
    r = ch_row(org, name, income=income)
    r[-1] = activities
    return r


ROWS = [
    row(1, "St Saviour's Trust", "Almshouses for older residents of the parish"),         # kept: activities
    row(2, "Example Housing Association Limited", "We let homes at social rents", income="124000694"),  # kept: name
    row(3, "National Almshouse Trust", "Grants", income="900000"),                       # kept: housing word in name
    row(4, "AGE UK LONDON", "Advice on benefits, housing and care at home"),              # national word: out
    row(5, "CENTREPOINT SOHO", "Accommodation and support for homeless young people", income="63162000"),  # GBP 20m+
    row(6, "Hackney Community Arts", "Arts workshops for young people"),                 # no housing word: out
    row(7, "THE ROYAL NATIONAL INSTITUTE OF BLIND PEOPLE", "Support, residential care homes", income="95878000"),
    row(8, "Riverside Hostel Project", "Supported living", income="21000000"),           # housing word in name: kept
]


@pytest.fixture
def files(tmp_path):
    a, b = tmp_path / "charity.zip", tmp_path / "classification.zip"
    a.write_bytes(_zip([CH_HEAD] + ROWS, "publicextract.charity.txt"))
    b.write_bytes(_zip([CLASS[0]] + [["2026-12-16", str(o), str(1100000 + o), "0", "107", "What", "Accommodation/housing"]
                                     for o in range(1, 9)], "publicextract.charity_classification.txt"))
    return {"charity": a, "classification": b}


def kept_names(ctx, files, counts=None, national=None):
    c = C.cfg(ctx)
    return [k["name"] for k in C.read(files["charity"], c, C.housing_orgs(files["classification"], c), counts, national)]


def test_housing_word_and_no_national_non_housing_charities(ctx, files):
    counts, national = [0] * len(C.STEPS), []
    assert kept_names(ctx, files, counts, national) == [
        "St Saviour's Trust", "Example Housing Association Limited", "National Almshouse Trust",
        "Riverside Hostel Project"]
    assert counts[-3:] == [8, 7, 4]                 # income step, housing word (arts out), national (3 out)
    assert sorted(n for _, n in national) == ["AGE UK LONDON", "CENTREPOINT SOHO",
                                              "THE ROYAL NATIONAL INSTITUTE OF BLIND PEOPLE"]


def test_keep_names_and_thresholds_are_config(ctx, files):
    _on(ctx, keep_names=["Centrepoint Soho"], national_income=0)
    names = kept_names(ctx, files)
    assert "CENTREPOINT SOHO" in names                                     # a person checked it
    assert "AGE UK LONDON" not in names                                    # the national word still applies
    _on(ctx, national_words=r"\bnothing\b", national_income=0)
    assert {"AGE UK LONDON", "CENTREPOINT SOHO"} <= set(kept_names(ctx, files))


def test_verdicts():
    r = C.rules_of({})
    assert C.housing_verdict("Bishopsgate Almshouses", "", 10_000_000_000, r) is None   # housing word in the name
    assert C.housing_verdict("Friends Trust", "we run a hostel", 300_000, r) is None
    assert C.housing_verdict("Friends Trust", "we run a hostel", 30_000_000, r) == "national non-housing"
    assert C.housing_verdict("Friends Trust", "help at home", 300_000, r) == "no housing word"   # 'home' alone: no
    assert C.housing_verdict("Homeless Action UK", "a night shelter", 300_000, r) == "no housing word"


def test_measure_prints_the_sample_and_the_national_drops(ctx, files):
    lines = []
    res = C.measure(ctx, out=lines.append, files=files)
    assert res["kept"] == 4 and res["national"] == 3
    text = "\n".join(lines)
    assert "housing word in the name or activities" in text and "not a national non-housing charity" in text
    assert "Dropped as national non-housing: 3; biggest: THE ROYAL NATIONAL INSTITUTE OF BLIND PEOPLE" in text
    assert "Sample of 4 kept" in text and "St Saviour's Trust" in text
    assert ctx.db.one("SELECT 1 FROM sqlite_master WHERE name='charities'") is None   # nothing stored
