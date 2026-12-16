"""TPO and RICS member directories are OFF live (16 Dec 2026, R1 round 13): TPO's copyright notice forbids copying,
downloading or storing its content without written permission; the RICS terms ban text/data mining, scraping and bots.
"""
import pytest

from leadbot.finder import directories

pytestmark = pytest.mark.live_directories


def _cfg(name):
    return next(c for c in directories.DIRECTORIES if c["name"] == name)


def test_tpo_and_rics_are_off_live():
    assert _cfg("tpo")["enabled"] is False
    assert _cfg("rics")["enabled"] is False


def test_live_directory_list_has_neither(ctx):
    names = [c["name"] for c in directories.configs(ctx)]
    assert "tpo" not in names and "rics" not in names
    assert "tpi" in names                      # the others stay as they were


def test_a_tunables_copy_that_still_says_enabled_is_ignored(ctx):
    copy = [dict(c, enabled=True) for c in directories.DIRECTORIES if c["name"] in ("tpo", "rics", "tpi")]
    ctx.tunables.set(["directories"], copy, "test")
    assert [c["name"] for c in directories.configs(ctx)] == ["tpi"]


def test_cannot_be_switched_back_on_by_a_setting(ctx):
    assert directories.enable(ctx, "tpo") is False and directories.enable(ctx, "rics") is False
    assert "tpo" not in [c["name"] for c in directories.configs(ctx)]


def test_manual_tools_refuse_to_read_them(ctx, capsys):
    from leadbot.tools import dircheck, sitepolicy
    assert dircheck._source(ctx, "tpo") == 2
    assert dircheck._profile(ctx, "rics", "https://www.ricsfirms.com/office/1/x") == 2
    assert "never read" in capsys.readouterr().out
    assert "never read" in sitepolicy.report(ctx.db, "tpo")


def test_every_dircheck_source_mode_refuses_them(capsys):
    # REVIEW1 S5: --calls opened tpos.co.uk in the headless browser; --anchors read its first listing page
    from leadbot.tools import dircheck
    for name in ("tpo", "rics"):
        for extra in ([], ["--calls"], ["--anchors"]):
            assert dircheck.main(["--source", name, *extra]) == 2
    assert "never read" in capsys.readouterr().out


def test_diag_allowlist_no_longer_offers_them():
    from deploy.updater import core
    assert "tpo" not in core.DIRECTORY_NAMES and "rics" not in core.DIRECTORY_NAMES
    assert "tpi" in core.DIRECTORY_NAMES
