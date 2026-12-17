"""SUPPLY1 16 Dec: the live bot keeps its own copy of config/tunable.yaml (table `tunables`) and takes the file again
ONLY when the file's `version` is higher. 140 lines were added after v9 without a bump, so live stayed on v9 all day:
the Companies House allowance stayed at the code default 2,500 (used up by ~08:00 UTC, 485 search slices never run)
instead of the 8,000 in the file. These tests make a silent edit impossible and prove v10 reaches a v9 live copy."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import yaml

from leadbot.db import DB
from leadbot.limits import Tunables, _load_text

ROOT = Path(__file__).resolve().parents[1]
TUN = ROOT / "config" / "tunable.yaml"
# version -> fingerprint of the file's settings (everything but `version`). Changed config/tunable.yaml? Raise
# `version` and add the new line here (the failure message prints it) - otherwise the live bot never sees the change.
FINGERPRINTS = {
    10: "9b65f882c631caa8",
    11: "6923f41b40275bdf",       # FIND1: finder.ctlog enabled false
    12: "fa7c1dc8d43c6237",       # lead: finder.safeagent on (probe clean, no terms of use published)
    14: "98df19a7275a8540",       # SOURCE1: finder.guess_workers 8 -> 16 (v13 is BLOCK1's)
    15: "6f8a6240d300ddd7",       # SOURCE1 (optional): finder.directory_pages_per_day 600 -> 1800
    16: "60d02e3c8cfdc3e6",       # BLOCK1: finder.rmc_self (self-managed residents' block companies, own website)
    18: "2ea363699ff1f073",       # LEAD3: Brave templates by measured yield + trial client-profile phrases (v17 BLOCKB)
    19: "7f0b5bb13b5236db",       # LEAD3: ICO backlog runs 20 min / 900 Companies House searches
    21: "18cda837d49dc88b",       # BLOCKLINE: finder.rmc_self.lookups_per_day 3000 -> 200 (1 form-capable / 2,153)
    22: "4f68caab799206d6",       # VALUE1: finder.ico_ch_requests_backlog 900 -> 400 (CH allowance used up 16 Dec)
}


def _fingerprint(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def test_every_tunables_change_comes_with_a_version_bump():
    data = _load_text(TUN.read_text())
    v = int(data.pop("version"))
    fp = _fingerprint(data)
    if FINGERPRINTS.get(v) != fp:
        hint = (f"config/tunable.yaml changed but its version is still {v}: the live bot keeps its v{v} copy and never "
                f"sees the change. Set 'version: {max(FINGERPRINTS) + 1}' and add {max(FINGERPRINTS) + 1}: \"<fp>\" to "
                f"FINGERPRINTS in this test (fp of that file).") if v in FINGERPRINTS else (
                f"new version {v}: add {v}: \"{fp}\" to FINGERPRINTS in this test")
        raise AssertionError(hint)
    assert v == max(FINGERPRINTS), "the file's version must be the newest recorded one"


def _v9_live_copy(db) -> None:
    """What the live database held on 16 Dec (v9 + the brain's osm change): no Companies House allowance key."""
    v9 = {"version": 9, "sources": {"osm": 0.3, "ch_bulk": 1.5}, "finder": {"guess_workers": 8},
          "email": {"send_hours_weights": {"8": 1, "9": 2}}}
    db.execute("INSERT INTO tunables(key, value, updated_at, reason) VALUES('all', ?, datetime('now'), 'v9')",
               (json.dumps(v9),))


def test_a_v9_live_copy_takes_the_file_and_its_8000_companies_house_allowance(tmp_path):
    db = DB(tmp_path / "t.sqlite3")
    _v9_live_copy(db)
    tun = Tunables(db, TUN)
    assert int(tun.get("version")) > 9
    assert tun.get("finder", "ch_requests_per_day") == 8000
    assert tun.get("finder", "ch_requests_per_run") == 300
    assert tun.get("sources", "osm") == 0.3            # the brain's one live change is carried, not undone
    from leadbot.finder.store import Store
    store = Store(SimpleNamespace(tunables=tun, db=db, paused=False))
    assert store.daily["ch_requests"] == 8000 and store.caps["ch_requests"] == 300
    # the database now holds the new starting point, so the next start reads the same
    row = db.one("SELECT value FROM tunables WHERE key='all'")
    assert json.loads(row["value"])["finder"]["ch_requests_per_day"] == 8000


def test_the_file_keeps_every_switch_it_had_at_v9():
    """The bump must not drop anything the live v9 copy had (it replaces the copy as a whole)."""
    v10 = yaml.safe_load(TUN.read_text())

    def keys(o, p=()):
        if isinstance(o, dict):
            for k, v in o.items():
                yield p + (k,)
                yield from keys(v, p + (k,))
    import subprocess
    try:
        old = subprocess.run(["git", "show", "6384a68:config/tunable.yaml"], cwd=ROOT, capture_output=True, text=True,
                             timeout=30).stdout
    except Exception:                       # noqa: BLE001 - no git history here: nothing to compare
        old = ""
    if not old:
        return
    v9 = yaml.safe_load(old)
    missing = [".".join(map(str, k)) for k in keys(v9) if k not in set(keys(v10))]
    assert not missing, missing
