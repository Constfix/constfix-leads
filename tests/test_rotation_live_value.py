"""Ray 16 Dec 15:14 UK: 'lets do 7 day rotation' - the live limits file rotates forms every 7 days."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.live_rotation
def test_live_forms_rotation_is_seven_days():
    from leadbot.limits import Limits
    lim = Limits(ROOT / "config" / "limits.yaml")
    assert int(lim.get("forms", "rotation_days")) == 7
    # the safety brakes on repeat contact stay on
    assert lim.get("forms", "complaint_halves_cap") is True
    assert int(lim.get("forms", "complaints_to_stop")) == 2
