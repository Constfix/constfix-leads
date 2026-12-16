"""BLOCKB 16 Dec (research): form-ready per checked firm 27% for companies incorporated 2025+, 22% 2017-24, 17%
before 2017. Younger incorporations are looked up first (bulk queue + Companies House year slices) - a pure ORDER
factor 1.2 / 1.0 / 0.85: the same rows and slices are kept, only their turn changes."""
from datetime import date, datetime

import pytest

from leadbot.context import UK
from leadbot.finder import ch_bulk, keywords
from leadbot.finder.companies_house import slice_age_factor

TODAY = date(2026, 12, 16)


@pytest.mark.parametrize("inc,f", [("01/03/2025", 1.2), ("2026-01-05", 1.2), ("15/06/2017", 1.0),
                                   ("2024-12-31", 1.0), ("31/12/2016", 0.85), ("01/01/1998", 0.85), ("", 1.0),
                                   (None, 1.0), ("unknown", 1.0)])
def test_age_bands(inc, f):
    assert ch_bulk.age_factor(inc, TODAY) == f


@pytest.mark.parametrize("q,f", [("sic:68320 London ~2025", 1.2), ("sic:68320 London ~2026", 1.2),
                                 ("sic:68310 London ~2020", 1.0), ("sic:68320 London ~2016", 0.85),
                                 ("sic:68320 London ~pre1990", 0.85), ("sic:68320 Croydon", 1.0),
                                 ("sic:98000 London ~2025", 1.0), ("rubbish", 1.0)])
def test_slice_age(q, f):
    assert slice_age_factor(q, TODAY) == f


def _rows(ctx, rows):
    ch_bulk.ensure_table(ctx)
    ctx.db.conn.executemany("INSERT INTO ch_bulk(company_no, name, sic, segment, area, score, state, incorporated) "
                            "VALUES (?,?,?,?,?,?,'new',?)", rows)


def test_younger_incorporations_are_looked_up_first(ctx):
    _rows(ctx, [("01", "A OLD LETTINGS LTD", "68320", "core", "E", 4, "01/01/2010"),
                ("02", "B MID LETTINGS LTD", "68320", "core", "E", 4, "01/01/2020"),
                ("03", "C NEW LETTINGS LTD", "68320", "core", "E", 4, "01/03/2025"),
                ("04", "D NEW ESTATES LTD", "68320", "core", "N", 4, "2026-02-01"),    # another group
                ("05", "E UNDATED LTD", "68320", "core", "N", 4, "")])
    order = [r["company_no"] for r in ch_bulk.next_batch(ctx.db, [], 10, today=TODAY)]
    assert order == ["03", "04", "02", "05", "01"]           # old code: 01 02 03 04 05 (by number)


def test_it_is_an_order_factor_not_a_rule(ctx):
    """A much better name / place still goes first; no row is dropped or added; stored scores are unchanged."""
    _rows(ctx, [("10", "OLD BLOCK MANAGEMENT LTD", "68320", "core", "E", 6, "01/01/2001"),   # 6 x 0.85 = 5.1
                ("11", "NEW HOMES LTD", "68320", "core", "E", 4, "01/06/2025"),               # 4 x 1.2  = 4.8
                ("12", "OLD LETTINGS LTD", "68320", "core", "E", 5, "01/01/2001")])            # 5 x 0.85 = 4.25
    batch = ch_bulk.next_batch(ctx.db, [], 10, today=TODAY)
    assert [r["company_no"] for r in batch] == ["10", "11", "12"]
    assert [r["score"] for r in batch] == [6, 4, 5]


def test_a_young_row_deep_in_its_group_still_comes_first(ctx):
    """Only the best `limit` rows of each group are read: the age must be inside that ranking, not after it."""
    _rows(ctx, [(f"2{i}", f"OLD {i} LETTINGS LTD", "68320", "core", "E", 5, "01/01/2005") for i in range(5)]
          + [("29", "YOUNG LETTINGS LTD", "68320", "core", "E", 5, "01/02/2026")])
    assert [r["company_no"] for r in ch_bulk.next_batch(ctx.db, [], 1, today=TODAY)] == ["29"]


def test_companies_house_picks_young_year_slices_first(ctx, monkeypatch):
    ctx.now = lambda: datetime(2026, 12, 16, 10, 0, tzinfo=UK)

    class Even:                                   # the same draw for every slice: the order is the score's
        def __init__(self, *a):
            pass

        def random(self):
            return 0.5
    monkeypatch.setattr(keywords.random, "Random", Even)
    ctx.db.execute("DELETE FROM keywords WHERE source='companies_house'")
    for y in ("2005", "2019", "2025"):                       # inserted oldest first: old code keeps this order
        keywords.ensure(ctx, f"sic:68320 London ~{y}", "companies_house", "core", "London", 1.0)
    keywords.ensure(ctx, "sic:68320 Croydon", "companies_house", "core", "Croydon", 1.0)
    got = [r["query"] for r in keywords.pick(ctx, "companies_house", 4)]
    assert got[0] == "sic:68320 London ~2025" and got[-1] == "sic:68320 London ~2005"
    assert set(got) == {"sic:68320 London ~2005", "sic:68320 London ~2019", "sic:68320 London ~2025",
                        "sic:68320 Croydon"}                 # every slice still runs
