"""Lead 16 Dec: the OpenStreetMap source never calls Overpass in production (its robots.txt disallows /api/)."""
from pathlib import Path

import pytest

from leadbot.finder import osm

ROOT = Path(__file__).resolve().parents[1]


class _Ctx:
    def __init__(self, limits):
        self.limits = limits

    def __getattr__(self, name):
        raise AssertionError(f"osm touched ctx.{name}")


class _Boom:
    def __getattr__(self, name):
        raise AssertionError(f"osm touched store.{name}")


@pytest.mark.live_osm
def test_osm_is_off_in_the_live_limits_and_never_fetches():
    from leadbot.limits import Limits
    lim = Limits(ROOT / "config" / "limits.yaml")
    assert not lim.get("finder", "osm_enabled", default=False)
    ctx = _Ctx(lim)
    assert osm.discover(ctx, _Boom(), 50) == []
    assert osm.prefetch_job(ctx) is None
    assert "robots" in osm.OFF_REASON
