"""YAML 1.1 reads a bare `on:` / `off:` / `yes:` / `no:` KEY as a boolean (True / False), so `on: false` becomes
{True: False} and a switch can't be found or switched off (found overnight 16 Dec: finder.ctlog could not be turned
off). Every such key in our config must be quoted ("on":)."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
BAD = re.compile(r"^\s*(?:on|off|yes|no|y|n|true|false):(?:\s|$)", re.I | re.M)


def _keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _keys(v)
    elif isinstance(o, list):
        for v in o:
            yield from _keys(v)


def test_no_bare_boolean_keys_in_config():
    for f in sorted((ROOT / "config").glob("*.yaml")):
        text = f.read_text()
        assert not BAD.search(text), f"{f.name}: quote boolean-looking keys, e.g. \"on\":"
        assert not any(isinstance(k, bool) for k in _keys(yaml.safe_load(text))), f.name


def test_switches_keep_their_values():
    lim = yaml.safe_load((ROOT / "config" / "limits.yaml").read_text())
    tun = yaml.safe_load((ROOT / "config" / "tunable.yaml").read_text())
    assert isinstance(lim["checker"]["rejudge"]["on"], bool)          # ON since 16 Dec ~03:45 UTC (lead, dry run read)
    assert lim["forms"]["proof_rejudge"]["on"] is False
    assert tun["finder"]["ctlog"]["enabled"] is False     # FIND1 16 Dec: crt.sh refuses us (robots.txt) - OFF


class _NoDupLoader(yaml.SafeLoader):
    """Review B5: yaml.safe_load keeps the LAST of two equal keys without a word (two top-level `finder:` blocks from
    three branches would silently drop one finder's switches). This loader refuses duplicates."""


def _no_dups(loader, node, deep=False):
    seen = set()
    for k, _v in node.value:
        key = loader.construct_object(k, deep=deep)
        assert key not in seen, f"duplicate key {key!r} (line {k.start_mark.line + 1})"
        seen.add(key)
    return loader.construct_mapping(node, deep)


_NoDupLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_dups)


def test_no_duplicate_keys_in_config():
    for f in sorted((ROOT / "config").glob("*.yaml")):
        yaml.load(f.read_text(), Loader=_NoDupLoader)
    with pytest.raises(AssertionError):
        yaml.load("finder:\n  a: 1\nllm: 2\nfinder:\n  b: 2\n", Loader=_NoDupLoader)
