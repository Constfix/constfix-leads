"""REVIEW1 B5 (16 Dec): three branches each added a top-level 'finder:' to config/limits.yaml; YAML silently keeps
only the last one, which dropped Ray's Claude-search settings. Any duplicate key at any level fails here."""
import collections
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _dups(path):
    found = []

    class _L(yaml.SafeLoader):
        pass

    def _map(loader, node, deep=False):
        keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
        found.extend(k for k, n in collections.Counter(keys).items() if n > 1)
        return yaml.SafeLoader.construct_mapping(loader, node, deep)

    _L.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _map)
    yaml.load(path.read_text(), Loader=_L)
    return found


def test_config_files_have_no_duplicate_keys():
    for name in ("limits.yaml", "tunable.yaml"):
        assert _dups(ROOT / "config" / name) == [], name


def test_claude_search_settings_survive():
    d = yaml.safe_load((ROOT / "config" / "limits.yaml").read_text())
    assert d["finder"]["claude_search"]["monthly_cap_usd"] == 17
    assert d["finder"]["claude_sites"]["monthly_cap_usd"] == 0
    assert d["finder"]["mojeek"]["plan"] == ""
    # B4 16 Dec: the business-rates lists R3 cleared (OGL v3.0) - those three councils only
    assert [f["council"] for f in d["finder"]["rates"]["files"]] == ["Brent", "Sutton", "Hounslow"]
