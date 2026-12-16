#!/usr/bin/env bash
# Record a deploy for Ray's dashboard ("What's new" tab + Version in the health strip).
#   bash deploy/write-changelog.sh "Title" "What it means for Ray, in plain English" [area]
#   bash deploy/write-changelog.sh --version-only          # only refresh version.json
# area: forms | leads | email | dashboard | safety | spam | replies | reports | server | other
# Version: $VERSION, else the VERSION file in the app folder, else git, else "unknown".
# Writes <data>/changelog.json (newest first, last 200 kept) and <data>/version.json, atomically.
# APP1 (16 Dec): every entry is filled in again from the full release notes in the updater's git mirror
# ($UPDATER_SRC_DIR, read-only) and deployed releases missing from the list are added from the updater's history
# ($UPDATER_STATE_DIR/state.json): see deploy/changelog_notes.py. Any problem there leaves the list as it was.
set -euo pipefail
APP=${APP:-/docker/constfix-leads}
DATA=${DATA:-$APP/data-run}
TITLE=${1:-}
TEXT=${2:-}
AREA=${3:-other}
ONLY_VERSION=0
if [ "$TITLE" = "--version-only" ]; then ONLY_VERSION=1; TITLE=""; fi
if [ $ONLY_VERSION = 0 ] && [ -z "$TITLE" ]; then
  echo "usage: $0 \"Title\" \"Plain-English text\" [area]   (or --version-only)" >&2
  exit 2
fi
VER=${VERSION:-$(cat "$APP/VERSION" 2>/dev/null || git -C "$APP" rev-parse --short HEAD 2>/dev/null || echo unknown)}
export CL_DATA="$DATA" CL_TITLE="$TITLE" CL_TEXT="$TEXT" CL_AREA="$AREA" CL_VER="$VER" CL_ONLY="$ONLY_VERSION"
export CL_DAY="$(TZ=Europe/London date +%F)" CL_TIME="$(TZ=Europe/London date +%H:%M)"
export CL_SRC="${UPDATER_SRC_DIR:-/opt/constfix-leads-src}" CL_STATE="${UPDATER_STATE_DIR:-/var/lib/constfix-updater}/state.json"
export CL_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 - <<'PY'
import json, os, re, sys, tempfile

try:                                    # APP1: full release notes, mapped areas (deploy/changelog_notes.py)
    sys.path.insert(0, os.environ.get("CL_LIB", ""))
    import changelog_notes as notes_lib
except Exception:
    notes_lib = None

d = os.environ["CL_DATA"]
os.makedirs(d, exist_ok=True)


def write(name, obj):
    fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(d, name))


def plain(s, n):
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s or "").strip()
    return s[:n]


day, tm = os.environ["CL_DAY"], os.environ["CL_TIME"]
ver = plain(os.environ["CL_VER"], 80)
rel = ver.split()[0] if ver.split() and re.fullmatch(r"release-\d{8}-\d{4}(?:-\d+)?", ver.split()[0]) else ""
m = re.search(r"([0-9a-fA-F]{6,40})\s*$", ver)   # the updater's VERSION file is "<release tag> <sha>"
ver = m.group(1) if m else ver
ver = ver if re.fullmatch(r"[0-9a-fA-F]{6,40}", ver) else "unknown"
write("version.json", {"version": ver[:12].lower() if ver != "unknown" else ver, "deployed_at": f"{day} {tm}",
                       **({"release": rel} if rel else {})})
if os.environ["CL_ONLY"] != "1":
    path = os.path.join(d, "changelog.json")
    try:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
        entries = entries if isinstance(entries, list) else []
    except (OSError, ValueError):
        entries = []
    area = plain(os.environ["CL_AREA"], 20).lower() or "other"
    tmax, xmax = (notes_lib.TITLE_MAX, notes_lib.TEXT_MAX) if notes_lib else (120, 600)
    entry = {"date": day, "time": tm, "title": plain(os.environ["CL_TITLE"], tmax),
             "text": plain(os.environ["CL_TEXT"], xmax), "area": area, "version": ver[:12]}
    if rel:
        entry["release"] = rel
    entries = [entry] + [e for e in entries if isinstance(e, dict)][:199]
    if notes_lib:
        try:
            src = os.environ.get("CL_SRC", "")
            notes = notes_lib.git_notes(src) if src and os.path.isdir(src) else {}
            entries = notes_lib.repair(entries, notes, notes_lib.history(os.environ.get("CL_STATE", "")))
        except Exception as e:          # never fail a deploy over the "What's new" list
            print(f"changelog: notes not refreshed ({type(e).__name__})")
    write("changelog.json", entries)
    print(f"changelog: added '{entry['title']}' ({day} {tm}, version {entry['version']})")
print(f"version.json: {ver[:12]} {day} {tm}")
PY
# the bot's containers run as uid 10001 and read these through their /data mount
chown 10001:10001 "$DATA/version.json" 2>/dev/null || true
[ -f "$DATA/changelog.json" ] && chown 10001:10001 "$DATA/changelog.json" 2>/dev/null || true
