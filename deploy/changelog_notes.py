"""Release notes -> Ray's "What's new" entries. Used by deploy/write-changelog.sh on the server (plain python3, no bot
imports, never fails a deploy).

APP1 (16 Dec): the updater's parser cut titles at 100 characters and texts at 600, mid-word, and turned the areas the
release notes really use ('checker', 'finder', 'app') into 'other'. Five of the eleven releases of 15-16 Dec were cut.
Here the whole note is kept (cut only at a word, with '…', far above any real note), the areas are mapped, and on each
deploy every entry is filled in again from the release notes in the updater's git mirror (refs/heads/release/* and
release-* tags), with any deployed release that has no entry added from the updater's history (deploy time, UK).
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone

AREAS = ("forms", "leads", "email", "dashboard", "safety", "spam", "replies", "reports", "server", "other")
ALIASES = {"checker": "leads", "finder": "leads", "supply": "leads", "quality": "leads", "app": "dashboard",
           "webapp": "dashboard", "mini app": "dashboard", "mail": "email", "emails": "email", "reply": "replies",
           "report": "reports", "ops": "server", "deploy": "server"}
TITLE_MAX, TEXT_MAX, KEEP = 160, 1500, 200
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
TAG = re.compile(r"^release-\d{8}-\d{4}(?:-\d+)?$")


def cut(s: str, n: int) -> str:
    """At most n characters, cut at a word with '…' (never mid-word)."""
    s = " ".join(_CTRL.sub("", s or "").split())
    if len(s) <= n:
        return s
    head = s[: n - 1]
    sp = head.rfind(" ")
    return (head[:sp] if sp > n // 2 else head).rstrip(" ,;:-") + "…"


def area_of(word: str) -> str:
    w = (word or "").strip().lower()
    w = ALIASES.get(w, w)
    return w if w in AREAS else "other"


def parse(msg: str) -> dict:
    """First line = title; an 'area: x' line = area; the rest = the plain-English text (signatures dropped)."""
    lines = [ln.rstrip() for ln in (msg or "").strip().splitlines()]
    out, sig = [], False
    for ln in lines:
        if ln.startswith("-----BEGIN"):
            sig = True
        if not sig:
            out.append(ln)
        if ln.startswith("-----END"):
            sig = False
    title = (out[0].strip() if out else "") or "Update"
    area, body = "other", []
    for ln in out[1:]:
        m = re.match(r"^\s*area\s*:\s*([a-z][a-z ]{0,19})\s*$", ln, re.I)
        if m and area == "other":
            area = area_of(m.group(1))
            continue
        if re.match(r"^\s*(co-authored-by|signed-off-by)\s*:", ln, re.I):
            continue
        body.append(ln)
    return {"title": cut(title, TITLE_MAX), "text": cut(" ".join(body), TEXT_MAX), "area": area}


def _git(src: str, *args: str) -> str:
    try:
        p = subprocess.run(["git", "-C", src, *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout if p.returncode == 0 else ""


def git_notes(src: str) -> dict:
    """{release tag: note, commit sha[:12]: note} for every release branch / release tag in the mirror."""
    notes: dict = {}
    heads = _git(src, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads/release/")
    pairs = []
    for line in heads.splitlines():
        sha, _, ref = line.partition(" ")
        tag = "release-" + ref.rsplit("/", 1)[-1]
        if TAG.match(tag) and re.fullmatch(r"[0-9a-f]{40}", sha):
            pairs.append((tag, sha))
    if pairs:
        raw = _git(src, "log", "--no-walk=unsorted", "--format=%H%x00%B%x1e", *[s for _, s in pairs])
        msgs = {}
        for rec in raw.split("\x1e"):
            sha, _, body = rec.strip("\n").partition("\x00")
            if sha:
                msgs[sha.strip()] = body
        for tag, sha in pairs:
            if sha in msgs:
                n = dict(parse(msgs[sha]), release=tag, version=sha[:12])
                notes[tag] = notes[sha[:12]] = n
    tags = _git(src, "for-each-ref", "--format=%(refname:short)%00%(*objectname)%00%(objectname)%00%(contents)%1e",
                "refs/tags/")
    for rec in tags.split("\x1e"):
        parts = rec.strip("\n").split("\x00")
        if len(parts) == 4 and TAG.match(parts[0]):
            sha = parts[1] or parts[2]
            n = dict(parse(parts[3]), release=parts[0], version=sha[:12])
            notes[parts[0]] = notes[sha[:12]] = n
    return notes


def _uk(at: str):
    """'2026-12-16T01:46:27Z' -> ('2026-12-16', '01:46') in UK time."""
    try:
        t = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    try:
        from zoneinfo import ZoneInfo
        t = t.astimezone(ZoneInfo("Europe/London"))
    except Exception:
        pass
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")


def history(state_path: str) -> list[dict]:
    try:
        with open(state_path, encoding="utf-8") as f:
            h = (json.load(f) or {}).get("history") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [x for x in h if isinstance(x, dict) and x.get("result") == "deployed" and TAG.match(str(x.get("tag", "")))]


def repair(entries: list, notes: dict, deployed: list[dict]) -> list:
    """Every entry with its full release note; deployed releases with no entry added (their deploy time, UK).
    Entries that aren't releases (written by hand) are kept as they are. Newest first, at most KEEP."""
    out, seen = [], set()
    for e in entries:
        if not isinstance(e, dict):
            continue
        e = dict(e)
        n = notes.get(str(e.get("release") or "")) or notes.get(str(e.get("version") or "")[:12])
        if n:
            e.update(title=n["title"], text=n["text"] or n["title"], area=n["area"], release=n["release"])
        else:
            e["title"], e["text"] = cut(str(e.get("title") or ""), TITLE_MAX), cut(str(e.get("text") or ""), TEXT_MAX)
            e["area"] = area_of(str(e.get("area") or ""))
        if e.get("release"):
            if e["release"] in seen:            # the same release twice (written again): keep the newest
                continue
            seen.add(e["release"])
        out.append(e)
    for h in deployed:
        tag = h["tag"]
        when = _uk(str(h.get("at") or ""))
        if tag in seen or not when or tag not in notes:
            continue
        n = notes[tag]
        out.append({"date": when[0], "time": when[1], "title": n["title"], "text": n["text"] or n["title"],
                    "area": n["area"], "version": n["version"], "release": tag})
        seen.add(tag)
    out.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("time") or "")), reverse=True)
    return out[:KEEP]
