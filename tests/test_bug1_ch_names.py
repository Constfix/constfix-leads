"""BUG1 16 Dec: read-only report of the Companies House names the name rule skips (finder.ch_names) and its
diagnostics allowlist entry."""
import importlib.util
import sys
from pathlib import Path

import pytest

from leadbot.finder import ch_names
from leadbot.finder import companies_house as ch


def test_report_lists_skipped_names_with_reasons_and_stores_nothing(ctx):
    ctx.settings.companies_house_key = "k"
    ch._seed(ctx)
    asked = []

    def get(params):
        asked.append(params)
        return {"hits": 3, "items": [{"company_name": "KINGSBURY MANAGEMENT LTD"},
                                     {"company_name": "12 ELM ROAD MANAGEMENT LIMITED"},
                                     {"company_name": "ACME CLEANING SERVICES LTD"}]}
    before = ctx.db.scalar("SELECT COUNT(*) FROM kv")
    out = ch_names.report(ctx.db, get, code="68320", pages=2)
    assert len(asked) == 2 and all(p["sic_codes"] == "68320" and p["start_index"] == 0 for p in asked)
    assert "kept 2, skipped 4" in out
    assert "12 ELM ROAD MANAGEMENT LIMITED" in out and "other trade / competitor" in out
    assert "KINGSBURY MANAGEMENT LTD" in out.split("Kept names")[1]
    assert ctx.db.scalar("SELECT COUNT(*) FROM kv") == before


def test_one_slice_from_a_start_index(ctx):
    ch._seed(ctx)
    kw = ctx.db.scalar("SELECT id FROM keywords WHERE query='sic:68320 London ~2023'")
    asked = []
    ch_names.report(ctx.db, lambda p: asked.append(p) or {}, kw=kw, start=2000)
    assert [(p["start_index"], p["incorporated_from"]) for p in asked] == [(2000, "2023-01-01")]


def test_allowlisted_with_safe_options_only():
    spec = importlib.util.spec_from_file_location("upd_core_bug1n", Path(__file__).parents[1] / "deploy/updater/core.py")
    core = importlib.util.module_from_spec(spec)
    sys.modules["upd_core_bug1n"] = core
    spec.loader.exec_module(core)
    assert core.parse_request("leadbot finder.ch_names --code 68320 --pages 3\n")
    assert core.parse_request("leadbot finder.ch_names --kw 4463 --start 2000\n")
    for bad in ("leadbot finder.ch_names --code 12345\n", "leadbot finder.ch_names --code 68320 --pages 9\n",
                "leadbot finder.ch_names --kw 1 --start 20000\n"):
        with pytest.raises(core.RequestRejected):
            core.parse_request(bad)
