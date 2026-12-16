"""What changed in Ray's bot, for the dashboard. Two small files written by each deploy
(deploy/write-changelog.sh), read here read-only:

- <data>/changelog.json  list of {date: "YYYY-MM-DD", time: "HH:MM" (UK), title, text, area, release?}, any order
- <data>/version.json    {version: "<git short hash>", deployed_at: "YYYY-MM-DD HH:MM" (UK), release?}

APP1 (16 Dec): whole release notes (title 160, text 1500 characters, cut only at a word), the areas release notes
really use ('checker', 'finder', 'app') mapped instead of shown as 'other', times labelled UK.

Everything is validated and cleaned (plain text only: control characters removed, lengths capped, odd fields
dropped). The page escapes it again when it draws it, so a stray '<script>' in a title can never run.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path

MAX_FILE_BYTES = 1_000_000
MAX_ENTRIES = 50
AREAS = {"forms", "leads", "email", "dashboard", "safety", "spam", "replies", "reports", "server", "other"}
ALIASES = {"checker": "leads", "finder": "leads", "supply": "leads", "quality": "leads", "app": "dashboard",
           "webapp": "dashboard", "mail": "email", "emails": "email", "reply": "replies", "report": "reports",
           "ops": "server", "deploy": "server"}
TITLE_MAX, TEXT_MAX = 160, 1500
RELEASE = re.compile(r"release-\d{8}-\d{4}(?:-\d+)?")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


def clean(value, limit: int) -> str:
    """Plain, single-paragraph text: no control or direction-override characters, at most `limit` characters."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    s = _CTRL.sub("", str(value)).replace("\r", "")
    s = re.sub(r"[ \t]+", " ", s).strip()
    s = re.sub(r"\n{3,}", "\n\n", s)
    if len(s) <= limit:
        return s
    head = s[: limit - 1]                      # cut at a word, never mid-word
    sp = head.rfind(" ")
    return (head[:sp] if sp > limit // 2 else head).rstrip(" ,;:-") + "…"


def escape(value: str) -> str:
    """HTML-escape cleaned text (for anyone rendering it outside the dashboard's own escaping)."""
    return html.escape(value or "", quote=True)


def _load(path: Path):
    try:
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _valid_date(d: str) -> bool:
    try:
        datetime.strptime(d, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def read_changelog(data_dir: Path | str, limit: int = MAX_ENTRIES) -> list[dict]:
    """Newest first, at most `limit` valid entries. A missing or broken file gives []."""
    raw = _load(Path(data_dir) / "changelog.json")
    if isinstance(raw, dict):
        raw = raw.get("entries")
    if not isinstance(raw, list):
        return []
    out = []
    for e in raw[:2000]:
        if not isinstance(e, dict):
            continue
        d = clean(e.get("date"), 10)
        t = clean(e.get("time"), 5)
        title = clean(e.get("title"), TITLE_MAX)
        if not _valid_date(d) or not title:
            continue
        if not re.fullmatch(r"\d{2}:\d{2}", t):
            t = ""
        area = clean(e.get("area"), 20).lower()
        area = ALIASES.get(area, area)
        rel = clean(e.get("release"), 30)
        out.append({"date": d, "time": t, "title": title, "text": clean(e.get("text"), TEXT_MAX),
                    "area": area if area in AREAS else "other",
                    "release": rel if RELEASE.fullmatch(rel) else ""})
    out.sort(key=lambda x: (x["date"], x["time"]), reverse=True)
    for e in out:
        e["when"] = datetime.strptime(e["date"], "%Y-%m-%d").strftime("%a %d %b") + (f" {e['time']} UK" if e["time"] else "")
    return out[: max(0, min(int(limit), MAX_ENTRIES))]


def read_version(data_dir: Path | str) -> dict:
    """{'version': short git hash or 'unknown', 'deployed': 'Tue 15 Dec 14:05 UK' or '', 'release': tag or ''}."""
    raw = _load(Path(data_dir) / "version.json")
    raw = raw if isinstance(raw, dict) else {}
    v = clean(raw.get("version"), 40)
    v = v[:12] if re.fullmatch(r"[0-9a-fA-F]{6,40}", v) else "unknown"
    dep = clean(raw.get("deployed_at"), 16)
    try:
        deployed = datetime.strptime(dep, "%Y-%m-%d %H:%M").strftime("%a %d %b %H:%M") + " UK"
    except ValueError:
        deployed = ""
    rel = clean(raw.get("release"), 30)
    return {"version": v.lower() if v != "unknown" else v, "deployed": deployed,
            "release": rel if RELEASE.fullmatch(rel) else ""}
