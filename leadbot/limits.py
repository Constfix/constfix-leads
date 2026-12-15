"""Locked limits (read-only) and tunables (brain-editable, stored in the DB)."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml


def _freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return MappingProxyType({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(_freeze(v) for v in obj)
    return obj


class Limits:
    """Read-only view of config/limits.yaml. Any attempt to change it raises."""

    def __init__(self, path: Path):
        raw = path.read_bytes()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self._data = _freeze(yaml.safe_load(raw))

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self._data
        for k in keys:
            try:
                cur = cur[k]
            except (KeyError, TypeError, IndexError):
                return default
        return cur

    def __setattr__(self, key, value):
        if key in ("sha256", "_data") and key not in self.__dict__:
            object.__setattr__(self, key, value)
            return
        raise AttributeError("limits are locked")


class Tunables:
    """Brain-editable settings. Starts from config/tunable.yaml, live copy in DB table `tunables`."""

    def __init__(self, db, path: Path):
        self.db = db
        self.path = path
        row = db.one("SELECT value FROM tunables WHERE key='all'")
        file_data = yaml.safe_load(path.read_text())
        if row:
            self._data = json.loads(row["value"])
            if int(file_data.get("version", 0)) > int(self._data.get("version", 0)):
                self._data = file_data
                self.save(f"new starting point v{file_data.get('version')}")
        else:
            self._data = file_data
            self.save("initial load")

    def get(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self._data
        for k in keys:
            try:
                cur = cur[k]
            except (KeyError, TypeError):
                return default
        return copy.deepcopy(cur)

    def set(self, keys: list[str], value: Any, reason: str) -> None:
        cur = self._data
        for k in keys[:-1]:
            cur = cur.setdefault(k, {})
        old = cur.get(keys[-1])
        cur[keys[-1]] = value
        self.save(reason)
        self.db.log_event("tunable_change", data={"keys": keys, "old": old, "new": value, "reason": reason})

    def save(self, reason: str) -> None:
        self.db.execute(
            "INSERT INTO tunables(key, value, updated_at, reason) VALUES('all', ?, datetime('now'), ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, reason=excluded.reason",
            (json.dumps(self._data), reason),
        )
