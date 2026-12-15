import sqlite3
from datetime import date

from leadbot.tools import agent_size as A


class DB:
    def __init__(self, conn):
        self.conn = conn

    def all(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchall()


def _db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE ch_bulk (company_no TEXT, name TEXT, sic TEXT, area TEXT, care_of TEXT, incorporated TEXT)")
    c.execute("CREATE TABLE firms (id INTEGER, name TEXT, domain TEXT, status TEXT, channel TEXT)")
    rows = [
        ("1", "1 ACACIA RTM COMPANY LIMITED", "98000", "London", "ACME BLOCK MANAGEMENT LTD", "2026-11-20"),
        ("2", "2 BIRCH COURT MANAGEMENT LIMITED", "98000", "London", "Acme Block Management Limited", "2015-01-01"),
        ("3", "3 CEDAR RTM COMPANY LTD", "98000", "London", "ACME BLOCK MANAGEMENT", "2026-10-01"),
        ("4", "4 DOVE HOUSE RMC LIMITED", "98000", "London", "BIG ESTATES LLP", "2010-05-05"),
        ("5", "5 ELM RMC LIMITED", "98000", "London", "BIG ESTATES LLP", "2011-05-05"),
        ("6", "6 FIR RMC LIMITED", "98000", "London", "BIG ESTATES LLP", "2012-05-05"),
        ("7", "7 GABLE RMC LIMITED", "98000", "London", "SMITH & CO CHARTERED ACCOUNTANTS", "2026-12-01"),
        ("8", "8 HAZEL LETTINGS LTD", "68310", "London", "ACME BLOCK MANAGEMENT LTD", "2026-12-01"),
        ("9", "9 IVY RMC LIMITED", "98000", "Kent", "KENT BLOCKS LTD", "2026-12-01"),
    ]
    c.executemany("INSERT INTO ch_bulk VALUES (?,?,?,?,?,?)", rows)
    c.execute("INSERT INTO firms VALUES (10, 'Acme Block Management Ltd', 'acmeblocks.co.uk', 'contacted', 'form')")
    return DB(c)


def test_rank_counts_blocks_and_new_blocks_per_agent():
    rows = A.rank(_db(), today=date(2026, 12, 15), new_days=120, area="london")
    by = {r["key"]: r for r in rows}
    acme = by["acme block management"]
    assert acme["blocks"] == 3 and acme["new_blocks"] == 2            # name variants merged; the 68310 row ignored
    assert acme["firm"]["domain"] == "acmeblocks.co.uk"
    assert by["big estates"]["blocks"] == 3 and by["big estates"]["new_blocks"] == 0
    assert rows[0]["key"] == "acme block management"                  # new blocks rank first
    assert not any("accountants" in r["key"] for r in rows)           # accountants' offices are not agents
    assert "kent blocks" not in by                                    # area filter


def test_render_flags_agents_missing_from_firms():
    text = A.render(A.rank(_db(), today=date(2026, 12, 15), area="london"), 120)
    assert "NOT in firms yet" in text and "contacted/form acmeblocks.co.uk" in text
    assert A.render([], 120).startswith("No block companies")
