"""DfE register of schools (Get Information about Schools, republished by planning.data.gov.uk): independent schools
- and, on a second switch, academies - as a firm source (SOURCES, 17 Dec; Ray's goal 1,000 accepted forms a day,
supply dry). config/limits.yaml finder.schools.enabled (academies: finder.schools.academies) - both ON since Ray's
'switch on' (17 Dec 14:26 UK, SOURCES-ON).

Independent schools own and run their buildings and order repairs through a bursar / estates manager; academies are
run by academy trusts (charitable companies) whose estates budgets pay for repairs. The checker already counts
'independent school' as a target type (rules.SEGMENT_RULES operators); this register is the official record of the
type (checker/records.py), as TPI / FIA membership is for theirs.

WHERE: the Department for Education's 'Get Information about Schools' (GIAS) register. GIAS's own download page and
its file host refuse robots (robots.txt 'Disallow: /Downloads'), so it is NOT read there. The same register is
republished by DLUHC's Planning Data platform as one CSV (dataset 'educational-establishment', ~47,000 rows, ~4 MB):
  https://files.planning.data.gov.uk/dataset/educational-establishment.csv
Licence (www.planning.data.gov.uk/dataset/educational-establishment, checked 17 Dec): Open Government Licence v3.0,
"(c) Crown copyright and database right" - commercial re-use allowed with attribution. robots.txt
(www.planning.data.gov.uk) only disallows /fact for every bot; files.planning.data.gov.uk has none.
ATTRIBUTION (stored with every firm): ACK below.

What is read: only establishment columns - reference (URN), name, type code, status code, end date, point (map
position), local-authority district code, capacity, website. The file holds no person columns (no head teacher, no
email, no phone); a column whose header names a person is never read anyway (PERSON).

Kept (one firm per WEBSITE domain):
  - status 1 (open) and no end date;
  - type: independent (11 'other independent school', 10 'other independent special school', 08 'non-maintained
    special school') - and only with finder.schools.academies on, the academy / free-school codes (ACADEMY_TYPES);
    never council-maintained schools (they buy through the council);
  - in a London borough (district code E09...) or within max_km of central London (the register's map point);
  - a website that is the school's own (not a council / directory / social page; site_blocked() honoured);
  - schools sharing one website (a group's) count once.
-> Store.add(source 'schools', segment 'operators', firm type below, name + website only) -> the normal checker:
area, PECR corporate proof (the school's own company / charity number, or a .sch.uk public-body domain), group /
chain, still alive, do-not-contact, CAPTCHA (never solved), form rules. Nothing is sent from here.

Read-only (diagnostics allowlist):
    python -m leadbot.finder.schools --report    DRY RUN: the current file to a temp folder, real header, counts at
                                                 every filter step (independent and academies apart), how many are
                                                 already firms we know, expected new firms and form-capable firms,
                                                 20 example DOMAINS; then what the source holds. Nothing stored.
    python -m leadbot.finder.schools --measure   the dry run only
"""
from __future__ import annotations

import argparse
import collections.abc
import json
import math
import re
import sys
import tempfile
import time
from pathlib import Path

from . import keywords
from . import register_files as rf
from .store import Store, site_blocked

SOURCE = "schools"
FIRM_TYPE = "independent school (DfE register)"
ACADEMY_TYPE = "academy (DfE register)"
ACK = ("Contains public sector information licensed under the Open Government Licence v3.0 (Department for "
       "Education, Get Information about Schools, via planning.data.gov.uk)")
FILE_URL = "https://files.planning.data.gov.uk/dataset/educational-establishment.csv"
# GIAS 'TypeOfEstablishment' codes (the register's own code list)
INDEPENDENT_TYPES = ("11", "10", "08")      # other independent / independent special / non-maintained special
ACADEMY_TYPES = ("28", "33", "34", "35", "36", "38", "39", "40", "41", "42", "43", "44", "45", "46", "57")
OPEN = ("1",)                               # 1 open (2 closed, 3 open-proposed-to-close, 4 proposed-to-open)
CENTRE = (51.5074, -0.1278)                 # Charing Cross
COLUMNS = {
    "ref": ["reference", "urn"],
    "name": ["name"],
    "type": ["educational-establishment-type", "type-of-establishment"],
    "status": ["educational-establishment-status", "establishment-status"],
    "end": ["end-date"],
    "point": ["point"],
    "lad": ["local-authority-district"],
    "capacity": ["school-capacity"],
    "web": ["website-url", "website", "school-website"],
}
REQUIRED = ("ref", "name", "type", "status", "point", "web")
PERSON = re.compile(r"(?i)head|teacher|principal|contact|person|email|phone|telephone|governor|trustee|director")
# not the school's own site: councils, directories, social pages, school-website platforms' home pages
NOT_OWN = re.compile(r"(?i)(?:^|\.)(?:gov\.uk|facebook\.com|twitter\.com|x\.com|instagram\.com|linkedin\.com|"
                     r"google\.[a-z.]+|goo\.gl|bit\.ly|isc\.co\.uk|schoolsearch\.co\.uk|goodschoolsguide\.co\.uk|"
                     r"ofsted\.gov\.uk|wix\.com|weebly\.com|wordpress\.com|blogspot\.com|sites\.google\.com)$")
DEFAULTS = {"enabled": False, "academies": False, "max_km": 60, "max_mb": 40, "refresh_days": 28,
            "adds_per_run": 150, "file": FILE_URL, "columns": COLUMNS}
STEPS = ("rows read", "open (status 1, no end date)", "independent / non-maintained (academies: if on)",
         "London borough or within max_km", "website given (the school's own)", "one per website")

SCHEMA = """
CREATE TABLE IF NOT EXISTS schools_register (
  urn TEXT PRIMARY KEY,            -- the register's school reference (a public school number, not a person)
  name TEXT NOT NULL,
  kind TEXT NOT NULL,              -- independent | academy
  type_code TEXT,
  lad TEXT,                        -- local-authority district code (never an address)
  km REAL,                         -- distance of the register's map point from central London
  capacity INTEGER,
  web TEXT,
  domain TEXT,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  result TEXT,
  firm_id INTEGER,
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen TEXT
);
CREATE INDEX IF NOT EXISTS schools_register_state ON schools_register(state, kind, km);
CREATE INDEX IF NOT EXISTS schools_register_domain ON schools_register(domain);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    """config/limits.yaml finder.schools over DEFAULTS (a bare true / false is the main switch). Person columns can
    never be configured in."""
    try:
        v = ctx.limits.get("finder", SOURCE, default=None)
    except Exception:                                    # noqa: BLE001 - tests / no limits file
        v = None
    out = {k: (dict(val) if isinstance(val, collections.abc.Mapping) else val) for k, val in DEFAULTS.items()}
    if isinstance(v, collections.abc.Mapping):
        for k in v:
            val = v[k]
            if isinstance(val, collections.abc.Mapping) and isinstance(out.get(k), dict):
                out[k] = {**out[k], **{kk: (list(vv) if isinstance(vv, (list, tuple)) else vv)
                                       for kk, vv in val.items()}}
            else:
                out[k] = val
    elif v is not None:
        out["enabled"] = v
    out["columns"] = {k: c for k, c in out["columns"].items() if not PERSON.search(k)}
    return out


def enabled(ctx) -> bool:
    return rf.is_on(cfg(ctx).get("enabled"))


def kinds(c: dict) -> dict[str, str]:
    """type code -> kind ('independent' always, 'academy' only with the academies switch)."""
    out = {t: "independent" for t in INDEPENDENT_TYPES}
    if rf.is_on(c.get("academies")):
        out.update({t: "academy" for t in ACADEMY_TYPES})
    return out


# ---------------------------------------------------------------- filters (no network)
_POINT = re.compile(r"(?i)POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)")


def point_of(raw: str) -> tuple[float, float] | None:
    """'POINT(-0.09454 51.519149)' (longitude latitude) -> (lat, lon)."""
    m = _POINT.search(raw or "")
    return (float(m.group(2)), float(m.group(1))) if m else None


def km_from_centre(lat: float, lon: float) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (CENTRE[0], CENTRE[1], lat, lon))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


PUBLIC_SUFFIX = (".sch.uk", ".gov.uk", ".ac.uk", ".nhs.uk")


def own_domain(web: str | None, skipped: dict | None = None) -> str | None:
    """The school's own website domain, else None (skipped[why] counted). A public-body domain (.sch.uk - most
    council-run schools and many academies) is never added: the store blocks public-body domains (Ray's rule)."""
    from ..db import norm_domain
    from .store import homepage
    site = rf.website(web)
    dom = norm_domain(homepage(site) or "") if site else ""
    why = None
    if not dom:
        why = "no website on the register"
    elif dom.endswith(PUBLIC_SUFFIX):
        why = "public-body domain (.sch.uk / .gov.uk: never added)"
    elif NOT_OWN.search(dom) or site_blocked(dom):
        why = "not its own site (social page / directory / blocked)"
    if why:
        if skipped is not None:
            skipped[why] = skipped.get(why, 0) + 1
        return None
    return dom


def _code(v: str) -> str:
    v = (v or "").strip()
    return v.zfill(2) if v.isdigit() else v


def read(path: Path, c: dict, counts: list[int] | None = None, by_kind: dict | None = None,
         skipped: dict | None = None) -> list[dict]:
    """Schools kept, one per website domain (the biggest school of a shared domain); counts[i] = rows past step i;
    by_kind[kind] = kept per kind; skipped[why] = schools in the area left out for their website."""
    counts = counts if counts is not None else [0] * len(STEPS)
    by_kind = by_kind if by_kind is not None else {}
    skipped = skipped if skipped is not None else {}
    want = kinds(c)
    max_km = float(c.get("max_km") or 60)
    it = rf.rows(path)
    header = next(it, [])
    cols = rf.columns(header, c["columns"], REQUIRED)
    best: dict[str, dict] = {}
    for row in it:
        get = lambda k: rf.cell(row, cols, k)  # noqa: E731
        counts[0] += 1
        st = get("status").strip()
        if (str(int(st)) if st.isdigit() else st) not in OPEN or get("end"):
            continue
        counts[1] += 1
        kind = want.get(_code(get("type")))
        if not kind:
            continue
        counts[2] += 1
        pt = point_of(get("point"))
        km = round(km_from_centre(*pt), 1) if pt else None
        lad = get("lad").upper()
        if not (lad.startswith("E09") or (km is not None and km <= max_km)):
            continue
        counts[3] += 1
        dom = own_domain(get("web"), skipped)
        if not dom:
            continue
        counts[4] += 1
        try:
            cap = int(float(get("capacity") or 0))
        except ValueError:
            cap = 0
        rec = {"urn": get("ref"), "name": " ".join(get("name").split()), "kind": kind, "type_code": _code(get("type")),
               "lad": lad or None, "km": km, "capacity": cap, "web": rf.website(get("web")), "domain": dom}
        old = best.get(dom)
        if old is None or (cap, -(km or 0)) > (old["capacity"], -(old["km"] or 0)):
            best[dom] = rec
    out = sorted(best.values(), key=lambda r: (r["km"] if r["km"] is not None else 999, -r["capacity"], r["urn"]))
    counts[5] = len(out)
    for r in out:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return out


# ---------------------------------------------------------------- load / add (job)
def _due(ctx, c: dict) -> bool:
    from datetime import timedelta
    last = ctx.db.kv_get("schools_loaded_on") or ""
    return not last or last <= (ctx.now().date() - timedelta(days=int(c.get("refresh_days") or 28))).isoformat()


def load(ctx, force: bool = False) -> dict | None:
    """Download the register (only when changed: ETag / Last-Modified) and upsert the kept schools. A school once
    'done' stays done (each is added at most once)."""
    c = cfg(ctx)
    if not force and not _due(ctx, c):
        return None
    ensure_table(ctx)
    url = str(c.get("file") or FILE_URL)
    path, why = rf.download(ctx, url, Path(ctx.settings.data_dir) / SOURCE / "establishments.csv", SOURCE,
                            int(c.get("max_mb") or 40) * 1_000_000, kv_prefix=f"{SOURCE}:file", force=force)
    ctx.db.kv_set("schools_loaded_on", ctx.now().date().isoformat())
    if path is None:
        return {"unchanged": True} if why == "unchanged" else {"error": why}
    counts, by_kind = [0] * len(STEPS), {}
    stamp = ctx.now().date().isoformat()
    try:
        for r in read(path, c, counts, by_kind):
            ctx.db.execute(
                "INSERT INTO schools_register(urn, name, kind, type_code, lad, km, capacity, web, domain, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(urn) DO UPDATE SET name=excluded.name, kind=excluded.kind, "
                "type_code=excluded.type_code, lad=excluded.lad, km=excluded.km, capacity=excluded.capacity, "
                "web=excluded.web, domain=excluded.domain, last_seen=excluded.last_seen",
                (r["urn"], r["name"], r["kind"], r["type_code"], r["lad"], r["km"], r["capacity"], r["web"],
                 r["domain"], stamp))
    except (ValueError, OSError) as e:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
        return {"error": str(e)[:200]}
    finally:
        path.unlink(missing_ok=True)
    out = {"steps": dict(zip(STEPS, counts)), "by_kind": by_kind, "kept": counts[-1], "url": url}
    ctx.db.kv_set("schools_last_load", json.dumps({"on": stamp, **out}))
    ctx.db.log_event("schools_load", source=SOURCE, data=out)
    return out


def discover(ctx, store: Store, max_new: int) -> tuple[list[int], dict]:
    """Waiting schools, nearest first (independent before academies), -> Store.add with the register's website."""
    ensure_table(ctx)
    c = cfg(ctx)
    allowed = sorted(set(kinds(c).values()))
    ids: list[int] = []
    stats = {"looked_at": 0, "added": 0}
    n = min(int(max_new), int(c.get("adds_per_run") or 150))
    q = ",".join("?" * len(allowed))
    rows = ctx.db.all(f"SELECT * FROM schools_register WHERE state='new' AND kind IN ({q}) ORDER BY "
                      "CASE kind WHEN 'independent' THEN 0 ELSE 1 END, COALESCE(km, 999), capacity DESC, urn "
                      "LIMIT ?", (*allowed, n * 3))
    for r in rows:
        if len(ids) >= n or store.halt:
            break
        stats["looked_at"] += 1
        if store.name_blocked(r["name"]):
            ctx.db.execute("UPDATE schools_register SET state='done', result=? WHERE urn=?",
                           ("name on the do-not-contact / client / chain list", r["urn"]))
            continue
        kw = f"{SOURCE}:{r['kind']}"
        kw_id = keywords.ensure(ctx, kw, SOURCE, "operators", None)
        fid = store.add(name=r["name"], website=r["web"], source=SOURCE, keyword=kw, segment="operators",
                        firm_type=FIRM_TYPE if r["kind"] == "independent" else ACADEMY_TYPE,
                        hints={"school_capacity": r["capacity"]})
        ctx.db.execute("UPDATE schools_register SET state='done', result=?, firm_id=? WHERE urn=?",
                       ("added as a firm (checker next)" if fid else "website already known / blocked / duplicate",
                        fid, r["urn"]))
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
            ctx.db.log_event("schools_added", fid, SOURCE, {"register": ACK, "urn": r["urn"], "kind": r["kind"]})
    return ids, stats


def pending(ctx) -> bool:
    """Switched on and (the file is due - never loaded / refresh_days old - or schools wait). SOURCES-ON2 17 Dec: 'due'
    counts too - a job that last ran while the source was OFF otherwise waited its full 12 hours after the switch."""
    if not enabled(ctx):
        return False
    try:
        if _due(ctx, cfg(ctx)):
            return True
        allowed = sorted(set(kinds(cfg(ctx)).values()))
        q = ",".join("?" * len(allowed))
        return bool(ctx.db.scalar(f"SELECT COUNT(*) FROM schools_register WHERE state='new' AND kind IN ({q})",
                                  tuple(allowed), default=0))
    except Exception:                                    # noqa: BLE001 - no table yet
        return False


def run(ctx, max_new: int = 150) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if getattr(ctx, "paused", False) or not out["enabled"]:
        return out
    try:
        out["load"] = load(ctx)
    except Exception as e:                               # noqa: BLE001
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["adds"] = discover(ctx, Store(ctx), max_new)
    return out


# ---------------------------------------------------------------- read-only
FORM_RATE = 0.137        # checker average (17 Dec diagnosis: 13.7% of checked firms come out form-ready, no CAPTCHA)


def measure(ctx, out=print, path: Path | None = None, sample: int = 20) -> dict:
    """Expected yield, nothing stored: counts per step for independent schools AND academies (whatever the
    switches), how many websites are already firms, and `sample` example domains (no names, no people)."""
    c = cfg(ctx)
    out(f"DfE schools register via planning.data.gov.uk ('{ACK}'). Switches (config/limits.yaml): "
        f"finder.schools.enabled = {c.get('enabled')}, academies = {c.get('academies')}")
    with tempfile.TemporaryDirectory() as tmp:
        if path is None:
            url = str(c.get("file") or FILE_URL)
            out(f"file: {url}")
            t0 = time.monotonic()
            path, why = rf.download(ctx, url, Path(tmp) / "establishments.csv", SOURCE,
                                    int(c.get("max_mb") or 40) * 1_000_000, kv_prefix=None)
            out(f"  -> {why} ({time.monotonic() - t0:.0f} s)")
            if path is None:
                return {"error": why}
        header = next(rf.rows(path), [])
        found = rf.columns(header, c["columns"])
        out(f"header ({len(header)} columns): {', '.join(h for h in header[:40] if not PERSON.search(h))}")
        miss = [f for f in c["columns"] if f not in found]
        out(f"  not matched: {', '.join(miss) or 'none'}"
            + ("  <- REQUIRED, set finder.schools.columns" if set(miss) & set(REQUIRED) else ""))
        res = {}
        skips = {}
        for label, academies in (("independent", False), ("independent + academies", True)):
            counts, by_kind, skips[label] = [0] * len(STEPS), {}, {}
            try:
                kept = read(path, {**c, "academies": academies}, counts, by_kind, skips[label])
            except ValueError as e:
                out(f"file: {e}")
                return {"error": str(e)}
            res[label] = (counts, by_kind, kept)
    for label, (counts, by_kind, kept) in res.items():
        out(f"{label}:")
        for step, n in zip(STEPS, counts):
            out(f"  {n:7,}  {step}")
        if skips[label]:
            out("  website left out: " + ", ".join(f"{k} {v:,}" for k, v in sorted(skips[label].items())))
        known = sum(1 for k in kept if ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (k["domain"],)))
        new = len(kept) - known
        out(f"  kept {len(kept):,} ({', '.join(f'{k} {v:,}' for k, v in sorted(by_kind.items()))}); already a firm "
            f"(same website): {known:,}; NEW firms: {new:,}; expected form-capable at {FORM_RATE:.1%}: "
            f"~{round(new * FORM_RATE):,}")
    kept = res["independent + academies"][2]
    fresh = [k for k in kept if not ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (k["domain"],))]
    out(f"sample (domains only, nearest first, independent then academies; {min(sample, len(fresh))} of "
        f"{len(fresh):,} new):")
    pick = [k for k in fresh if k["kind"] == "independent"][:sample // 2 or 1]
    pick += [k for k in fresh if k["kind"] == "academy"][:sample - len(pick)]
    pick += [k for k in fresh if k not in pick][:sample - len(pick)]
    for k in pick[:sample]:
        out(f"  {k['domain']} | {k['kind']} | {k['km']} km")
    return {label: {"steps": dict(zip(STEPS, cts)), "by_kind": bk, "kept": len(kp)}
            for label, (cts, bk, kp) in res.items()}


def report(db) -> str:
    lines = [f"DfE schools register: independent schools (academies on a second switch) - source 'schools'. {ACK}."]
    try:
        last = json.loads(db.kv_get("schools_last_load") or "{}")
    except Exception:                                    # noqa: BLE001
        last = {}
    lines.append(f"Last load: {last.get('on')}, kept {last.get('kept', 0):,} {last.get('by_kind') or ''}" if last
                 else "Last load: none yet (off until config/limits.yaml finder.schools.enabled)")
    try:
        for r in db.all("SELECT kind, state, COUNT(*) n FROM schools_register GROUP BY kind, state"):
            lines.append(f"  {r['kind']} {r['state']}: {r['n']:,}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001
        lines.append("  table not created yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.schools",
                                 description="Read-only: DfE schools register source (dry run: nothing stored).")
    ap.add_argument("--report", action="store_true",
                    help="dry run (default): expected new firms + 20 example domains, then what the source holds")
    ap.add_argument("--measure", action="store_true", help="the dry run only")
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    measure(ctx)
    if not a.measure:
        print(report(ctx.db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
