"""Locked limits (read-only) and tunables (brain-editable, stored in the DB)."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import time
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

log = logging.getLogger("leadbot.limits")


def _freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return MappingProxyType({k: _freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(_freeze(v) for v in obj)
    return obj


def thaw(obj: Any) -> Any:
    """A plain, editable copy of a frozen view (dicts and lists)."""
    if isinstance(obj, (dict, MappingProxyType)):
        return {k: thaw(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [thaw(v) for v in obj]
    return obj


_PARSED: dict[str, Any] = {}       # file sha256 -> parsed + frozen view (immutable, so safe to share)
_PARSED_TEXT: dict[str, Any] = {}  # tunable.yaml text -> parsed (handed out as deep copies)


def _frozen_file(sha: str, raw: bytes):
    """The same file parsed once per process (APP1: the test suite builds ~1,000 contexts; YAML parsing was ~40%
    of each). The view is read-only, so every Limits can share it."""
    v = _PARSED.get(sha)
    if v is None:
        v = _freeze(yaml.safe_load(raw) or {})
        if len(_PARSED) > 32:
            _PARSED.clear()
        _PARSED[sha] = v
    return v


def _load_text(text: str):
    """yaml.safe_load(text), parsed once per distinct text; a fresh deep copy each call (callers may edit it)."""
    v = _PARSED_TEXT.get(text)
    if v is None:
        v = yaml.safe_load(text)
        if len(_PARSED_TEXT) > 32:
            _PARSED_TEXT.clear()
        _PARSED_TEXT[text] = v
    return copy.deepcopy(v)


class Limits:
    """Read-only view of config/limits.yaml. Any attempt to change it raises.

    IMP5 (16 Dec): Ray's Settings page in the Mini App can override a short WHITELIST of these values (forms target,
    email volume and window, ...; leadbot/appsettings.py REGISTRY). attach_overlay() merges those overrides into the
    view, re-read every few seconds, so a change applies to the running bot without a restart. Nothing else can be
    overridden: the rules (no CAPTCHA solving, corporate only, ...) are not in the whitelist. sha256 stays the file's."""

    def __init__(self, path: Path):
        raw = path.read_bytes()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self._base = _frozen_file(self.sha256, raw)
        self._data = self._base
        self._ov = None

    def attach_overlay(self, rows_fn, apply_fn, every_s: float = 5.0) -> None:
        """rows_fn() -> [(setting id, value)] (Ray's live overrides); apply_fn(plain dict, rows) edits a copy of the
        file's values in place. Re-read at most every `every_s` seconds; a failed read keeps the last good view."""
        object.__setattr__(self, "_ov", {"rows": rows_fn, "apply": apply_fn, "every": every_s, "at": -1e18,
                                         "sig": None})
        self.refresh()

    def refresh(self) -> None:
        ov = self._ov
        if not ov:
            return
        ov["at"] = time.monotonic()
        try:
            rows = list(ov["rows"]() or [])
            sig = json.dumps(rows, sort_keys=True, default=str)
            if sig == ov["sig"]:
                return
            merged = thaw(self._base)
            ov["apply"](merged, rows)
            object.__setattr__(self, "_data", _freeze(merged))
            ov["sig"] = sig
        except Exception as e:                    # never let a bad override stop the bot: keep the last good view
            log.warning("settings overlay not applied: %s", type(e).__name__)

    def _view(self):
        ov = self._ov
        if ov is not None and time.monotonic() - ov["at"] >= ov["every"]:
            self.refresh()
        return self._data

    def __getitem__(self, key: str) -> Any:
        return self._view()[key]

    def get(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self._view()
        for k in keys:
            try:
                cur = cur[k]
            except (KeyError, TypeError, IndexError):
                return default
        return cur

    def base(self, *keys: str, default: Any = None) -> Any:
        """The file's own value (before Ray's overrides)."""
        cur: Any = self._base
        for k in keys:
            try:
                cur = cur[k]
            except (KeyError, TypeError, IndexError):
                return default
        return cur

    def __setattr__(self, key, value):
        if key in ("sha256", "_data", "_base", "_ov") and key not in self.__dict__:
            object.__setattr__(self, key, value)
            return
        raise AttributeError("limits are locked")


class Tunables:
    """Brain-editable settings. Starts from config/tunable.yaml, live copy in DB table `tunables`."""

    def __init__(self, db, path: Path):
        self.db = db
        self.path = path
        row = db.one("SELECT value FROM tunables WHERE key='all'")
        file_data = _load_text(path.read_text())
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
