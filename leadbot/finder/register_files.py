"""Shared helpers for open-data register FILES used as firm sources (BLOCKB 16 Dec: the Charity Commission register
extract, finder/charities.py, and Co-operatives UK's open data, finder/coops.py).

- download(): one file over the bot's normal HTTP client with its honest user agent; robots.txt obeyed
  (ctx.fetcher.allowed); a refusal (401 / 403 / 429) is logged and stops (no retry tricks); only when the file
  changed (ETag / Last-Modified kept in kv); never bigger than max_bytes; written to a temp name, then moved.
- rows(): the rows of a CSV / tab-separated file, or of the first such file inside a ZIP, streamed (never all in
  memory); the delimiter is sniffed from the header line when not given.
- columns(): header names -> column index for the fields a source reads. The names come from the source's config
  (tunable), so a renamed column is a config change, not a code change; a missing required column raises
  ValueError naming it (the --measure command prints that).
"""
from __future__ import annotations

import collections.abc
import csv
import io
import re
import sys
import zipfile
from pathlib import Path

import httpx

TEXT_EXT = (".txt", ".csv", ".tsv")
REFUSED = (401, 403, 429)


def norm_header(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower().lstrip("﻿")).strip("_")


def columns(header: list[str], want: collections.abc.Mapping, required=()) -> dict[str, int]:
    """want: {our field: header name (or a list of accepted names)} -> {our field: index}. Matching ignores case and
    punctuation. A required field that is not in the header -> ValueError('missing columns: ...')."""
    idx = {norm_header(h): i for i, h in enumerate(header)}
    out: dict[str, int] = {}
    for field, names in want.items():
        for n in ([names] if isinstance(names, str) else list(names or ())):
            if norm_header(n) in idx:
                out[field] = idx[norm_header(n)]
                break
    missing = [f for f in required if f not in out]
    if missing:
        raise ValueError("missing columns: " + ", ".join(f"{f} ({want.get(f)})" for f in missing))
    return out


def cell(row: list[str], cols: dict[str, int], field: str) -> str:
    i = cols.get(field)
    return (row[i] if i is not None and i < len(row) else "").strip()


def rows(path: Path, delimiter: str | None = None):
    """Rows (lists of strings) of a text file, or of the first text file inside a ZIP, header first."""
    csv.field_size_limit(min(sys.maxsize, 1 << 30))      # free-text columns (charity activities) can be long
    if zipfile.is_zipfile(path):
        zf = zipfile.ZipFile(path)
        member = next((n for n in zf.namelist() if n.lower().endswith(TEXT_EXT)), None)
        if member is None:
            raise ValueError("the ZIP holds no text / CSV file")
        raw = zf.open(member)
    else:
        raw = open(path, "rb")
    with raw:
        text = io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline="")
        first = text.readline()
        if delimiter is None:
            delimiter = "\t" if first.count("\t") > first.count(",") else ","
        yield next(csv.reader([first], delimiter=delimiter), [])
        yield from csv.reader(text, delimiter=delimiter)


def download(ctx, url: str, dest: Path, source: str, max_bytes: int, kv_prefix: str | None = None,
             force: bool = False) -> tuple[Path | None, str]:
    """-> (path, why). path None: not changed (why 'unchanged'), refused, too big or failed (logged as source_error
    unless kv_prefix is None, the read-only measure). kv_prefix: '<source>:<file>' keeps ETag / Last-Modified so an
    unchanged file is not fetched again."""
    log = kv_prefix is not None
    fetcher = getattr(ctx, "fetcher", None)
    try:
        if fetcher is not None and not fetcher.allowed(url):
            if log:
                ctx.db.log_event("source_error", source=source, data={"error": "robots.txt disallows", "url": url})
            return None, "robots.txt disallows"
    except Exception:                                    # noqa: BLE001 - robots unreadable = allowed (RFC 9309)
        pass
    client = fetcher.client if fetcher is not None else httpx.Client(follow_redirects=True)
    headers = {}
    if log and not force and ctx.db.kv_get(f"{kv_prefix}:url") == url:
        if ctx.db.kv_get(f"{kv_prefix}:etag"):
            headers["If-None-Match"] = ctx.db.kv_get(f"{kv_prefix}:etag")
        if ctx.db.kv_get(f"{kv_prefix}:modified"):
            headers["If-Modified-Since"] = ctx.db.kv_get(f"{kv_prefix}:modified")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with client.stream("GET", url, headers=headers, timeout=httpx.Timeout(60.0, read=300.0)) as r:
            if r.status_code == 304:
                return None, "unchanged"
            if r.status_code != 200:
                why = f"HTTP {r.status_code}" + (" (refused: stopped)" if r.status_code in REFUSED else "")
                if log:
                    ctx.db.log_event("source_error", source=source, data={"status": r.status_code, "url": url})
                return None, why
            size = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    size += len(chunk)
                    if size > max_bytes:
                        tmp.unlink(missing_ok=True)
                        if log:
                            ctx.db.log_event("source_error", source=source, data={"error": "file too big", "url": url})
                        return None, f"bigger than {max_bytes // 1_000_000} MB"
                    f.write(chunk)
            etag, modified = r.headers.get("etag"), r.headers.get("last-modified")
    except (httpx.HTTPError, httpx.InvalidURL, OSError) as e:
        tmp.unlink(missing_ok=True)
        if log:
            ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__, "url": url})
        return None, type(e).__name__
    tmp.replace(dest)
    if log:
        ctx.db.kv_set(f"{kv_prefix}:url", url)
        ctx.db.kv_set(f"{kv_prefix}:etag", etag or "")
        ctx.db.kv_set(f"{kv_prefix}:modified", modified or "")
    return dest, f"{size:,} bytes"


def config(ctx, key: str, defaults: dict) -> dict:
    """tunables finder.<key> over the defaults (a bare true / false is the switch; live values are read-only
    mappings, so nested mappings are copied as plain dicts)."""
    try:
        v = ctx.tunables.get("finder", key, default=None)
    except Exception:                                    # noqa: BLE001 - tests / a fresh install
        v = None
    out = {k: (dict(val) if isinstance(val, collections.abc.Mapping) else val) for k, val in defaults.items()}
    if isinstance(v, collections.abc.Mapping):
        for k in v:
            val = v[k]
            if isinstance(val, collections.abc.Mapping) and isinstance(out.get(k), dict):
                out[k] = {**out[k], **{kk: val[kk] for kk in val}}
            else:
                out[k] = val
    elif v is not None:
        out["enabled"] = v
    return out


def is_on(v) -> bool:
    return v is not False and v is not None and str(v).lower() not in ("false", "off", "0", "no", "none", "")


def website(raw: str | None) -> str | None:
    """'www.example.org.uk' / 'http://example.org.uk/home' -> 'https://www.example.org.uk/...'; nothing that is not
    a web address (an email, 'n/a', a phone number)."""
    s = (raw or "").strip().strip("'\"")
    if not s or "@" in s or " " in s or "." not in s:
        return None
    if not re.match(r"(?i)https?://", s):
        s = "https://" + s.lstrip("/")
    return s
