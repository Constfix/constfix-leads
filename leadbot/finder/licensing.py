"""Council property-licence registers (HMO / additional / selective licensing) as a source of corporate landlords and
managing agents (SOURCE1, 16 Dec; Ray 11:41 UK 'find more good leads faster').

Every council that licenses rented homes must keep a public register of the licences (Housing Act 2004 s.232): the
licence holder, the person managing the home and the property address. A licence holder or manager is often a
limited company - a managing / letting agent or a landlord company, both Ray's targets. Some councils publish the
register as a CSV / XLSX file (data.gov.uk, London Datastore, their own open-data pages).

CORPORATE NAMES ONLY: a row's holder / manager is kept only when the name is a company (Ltd / Limited / LLP / PLC);
people's names, the properties' addresses and any phone / email are never stored or printed. The normal checker
still proves the company (PECR corporate subscriber) and the area from the firm's own site and Companies House.

TERMS: some councils say their register is 'not intended for marketing purposes' (Barnet, Camden: docs/
LEAD_STRATEGY.md section 5a #5) - those are never used. Each council's file is switched on only after a person has
read that council's terms / licence (open data under the Open Government Licence allows re-use; a register page
that says 'not for marketing' does not).

Read-only probe (nothing stored, throw-away cache, database opened read-only):
    python -m leadbot.finder.licensing --probe
  1. data.gov.uk and the London Datastore catalogue searches (robots.txt checked) for licence registers: each dataset
     with its publisher, licence, the lines of its description about marketing / commercial / personal data, and its
     files;
  2. for the files of councils in London + ~1 h (CSV / XLSX, <= 25 MB, at most --files of them): the column names,
     rows, how many holder / manager names are companies, how many rows are in our area, a few company names.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from . import guess

CATALOGUES = (
    ("data.gov.uk", "https://data.gov.uk/api/action/package_search?q={q}&rows=40"),
    ("London Datastore", "https://data.london.gov.uk/api/action/package_search?q={q}&rows=40"),
)
QUERIES = ("HMO licence register", "HMO register", "selective licensing register", "additional licensing register",
           "property licensing register")
FILE_EXT = re.compile(r"(?i)\.(csv|xlsx)(?:$|\?)")
NOTE_FLAG = re.compile(r"(?i)[^.]*(?:marketing|commercial|not intended|must not|personal data|re-?use|reproduc|"
                       r"licen[cs]ed under|open government)[^.]*\.?")
CORPORATE = re.compile(r"(?i)\b(?:ltd|limited|llp|plc|l\.l\.p\.?|cic)\b\.?\s*(?:\(.*\))?\s*$")
PERSON_PREFIX = re.compile(r"(?i)^\s*(?:mr|mrs|ms|miss|dr|prof|sir|lady|lord|rev)\b\.?\s")
MAX_FILE = 25_000_000

# column roles: (role, header test, header must NOT match)
ROLES = (
    ("holder_address", r"holder.*address|address.*holder", None),
    ("manager_address", r"(?:manag|agent).*address|address.*(?:manag|agent)", None),
    ("holder", r"licen[cs]e ?holder|^holder|holder.?name|name of (?:the )?(?:licen[cs]e )?holder|^licensee",
     r"address"),
    ("manager", r"manag(?:er|ing|ed by)|agent|person (?:having control|managing)", r"address|licen[cs]e (?:no|num)"),
    ("postcode", r"post ?code", r"holder|manag|agent"),
    ("address", r"(?:property|premises|licensed|house).*address|address.*(?:property|premises|licensed)|^address$|"
                r"^property$|^premises$", r"holder|manag|agent"),
)


def norm_header(h: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (h or "").lower()).split())


def map_columns(header: list[str]) -> dict[str, int]:
    """Column index per role (holder, manager, their addresses, the property's postcode / address)."""
    cols: dict[str, int] = {}
    hs = [norm_header(h) for h in header]
    for role, want, avoid in ROLES:
        for i, h in enumerate(hs):
            if i in cols.values() or not h:
                continue
            if re.search(want, h) and not (avoid and re.search(avoid, h)):
                cols[role] = i
                break
    return cols


def header_row(rows: list[list[str]]) -> int | None:
    """The first row (of the first 15) that names a holder or manager column."""
    for i, r in enumerate(rows[:15]):
        m = map_columns(r or [])
        if "holder" in m or "manager" in m:
            return i
    return None


def corporate(name: str | None) -> bool:
    """A company name (Ltd / Limited / LLP / PLC / CIC at its end) - never a person ('Mr ...')."""
    n = " ".join((name or "").split())
    return bool(n) and len(n) <= 160 and not PERSON_PREFIX.match(n) and bool(CORPORATE.search(n))


def postcode_in(text: str | None) -> str | None:
    m = guess.UK_POSTCODE.search((text or "").upper())
    if not m:
        return None
    raw = re.sub(r"\s", "", m.group(0))
    return f"{raw[:-3]} {raw[-3:]}"


def area_of(pc: str | None) -> str | None:
    m = re.match(r"^([A-Z]{1,2})\d", (pc or "").upper())
    return m.group(1) if m else None


def companies_in(rows: list[list[str]]) -> tuple[list[dict], dict]:
    """Register rows -> [{name, role, postcode}] for every company holder / manager (one per name + role), and
    counts. The postcode is the company's own address when the register gives it, else the licensed property's."""
    stats = {"rows": 0, "holder_named": 0, "holder_company": 0, "manager_named": 0, "manager_company": 0,
             "in_area": 0}
    h = header_row(rows)
    if h is None:
        return [], {**stats, "no_header": 1}
    cols = map_columns(rows[h])
    out: dict[tuple, dict] = {}

    def cell(r, role):
        i = cols.get(role)
        return (r[i] if i is not None and i < len(r) else "") or ""
    for r in rows[h + 1:]:
        if not r or not any(str(x).strip() for x in r):
            continue
        stats["rows"] += 1
        prop_pc = postcode_in(cell(r, "postcode")) or postcode_in(cell(r, "address"))
        if area_of(prop_pc) in guess.OUR_AREAS:
            stats["in_area"] += 1
        for role in ("holder", "manager"):
            name = " ".join(str(cell(r, role)).split())
            if not name:
                continue
            stats[f"{role}_named"] += 1
            if not corporate(name):
                continue
            stats[f"{role}_company"] += 1
            pc = postcode_in(cell(r, f"{role}_address")) or prop_pc
            key = (name.lower(), role)
            if key not in out:
                out[key] = {"name": name[:160], "role": role, "postcode": pc}
    return list(out.values()), {**stats, "columns": {k: rows[h][v] for k, v in cols.items()}}


def area_names(db=None) -> list[str]:
    """Borough and town names of our area (tunables areas, live copy when readable) + 'London'."""
    names: list[str] = []
    try:
        row = db.one("SELECT value FROM tunables WHERE key='all'") if db is not None else None
        a = (json.loads(row["value"]).get("areas") or {}) if row else {}
        names = list(a.get("boroughs") or []) + list(a.get("towns") or [])
    except Exception:                                    # noqa: BLE001
        names = []
    if not names:
        import yaml
        from ..config import load_settings
        try:
            a = yaml.safe_load(Path(load_settings().tunable_path).read_text()).get("areas") or {}
            names = list(a.get("boroughs") or []) + list(a.get("towns") or [])
        except Exception:                                # noqa: BLE001
            names = []
    return names + ["London"]


def ours(publisher: str, title: str, places: list[str]) -> bool:
    text = f" {publisher} {title} ".lower()
    return any(re.search(rf"\b{re.escape(p.lower())}\b", text) for p in places)


# ---------------------------------------------------------------- read-only probe
def _download(fetcher, url: str, dest: Path) -> str:
    from .rsh import fetch_file
    if not fetcher.allowed(url):
        return "robots.txt disallows"
    res, _ = fetch_file(fetcher.client, url, dest)
    return res


def probe(out=print, fetcher=None, db=None, files: int = 6) -> int:
    from .rsh import rows_of
    if fetcher is None:
        from ..http import PoliteFetcher
        fetcher = PoliteFetcher(Path(tempfile.mkdtemp(prefix="licensing_")))
    places = area_names(db)
    out("Council property-licence registers: read-only probe, nothing stored (company names only are shown)")
    seen: dict[str, dict] = {}
    for label, tpl in CATALOGUES:
        for q in QUERIES:
            url = tpl.replace("{q}", quote_plus(q))
            if not fetcher.allowed(url):
                out(f"{label} '{q}': DISALLOWED by robots.txt (not read)")
                break
            pg = fetcher.get(url)
            if not pg.ok:
                out(f"{label} '{q}': {pg.error or pg.block_why or pg.status}")
                break
            try:
                res = (json.loads(pg.text).get("result") or {}).get("results") or []
            except (ValueError, AttributeError):
                out(f"{label} '{q}': not a catalogue answer ({pg.text[:120]!r})")
                break
            out(f"{label} '{q}': {len(res)} datasets")
            for d in res:
                key = d.get("id") or d.get("name") or d.get("title")
                if key and key not in seen:
                    seen[key] = {**d, "_catalogue": label}
    picked = []
    for d in seen.values():
        title = d.get("title") or d.get("name") or ""
        if not re.search(r"(?i)licen[cs]|hmo|multiple occupation", title + " " + (d.get("notes") or "")[:400]):
            continue
        org = (d.get("organization") or {}).get("title") or d.get("maintainer") or d.get("author") or "?"
        mine = ours(org, title, places)
        res = [r for r in d.get("resources") or [] if r.get("url")]
        lic = d.get("license_title") or d.get("license_id") or "?"
        out(f"{'OUR AREA ' if mine else 'elsewhere'} | {title[:80]} | {org[:60]} | licence {lic} | modified "
            f"{(d.get('metadata_modified') or '')[:10]} | {d['_catalogue']}")
        for s in NOTE_FLAG.findall(" ".join((d.get("notes") or "").split()))[:4]:
            out(f"    note: {s.strip()[:240]}")
        for r in res[:6]:
            out(f"    file {(r.get('format') or '?')[:8]:8} {r['url'][:160]}")
        if mine:
            picked += [(title, org, r["url"]) for r in res if FILE_EXT.search(r["url"])
                       or (r.get("format") or "").lower() in ("csv", "xlsx")]
    out(f"Files from councils in our area to look inside: {len(picked)} (reading at most {files})")
    with tempfile.TemporaryDirectory(prefix="licensing_files_") as tmp:
        for n, (title, org, url) in enumerate(picked[:max(0, files)]):
            dest = Path(tmp) / (f"f{n}.xlsx" if url.lower().split("?")[0].endswith(".xlsx") else f"f{n}.csv")
            res = _download(fetcher, url, dest)
            if res != "ok":
                out(f"  {org[:40]} {url[:120]}: {res}")
                continue
            try:
                rows = [r for r in rows_of(dest) if r is not None][:200_000]
            except Exception as e:                       # noqa: BLE001 - a probe reports, never crashes
                out(f"  {org[:40]} {url[:120]}: not readable ({type(e).__name__})")
                continue
            comps, st = companies_in(rows)
            out(f"  {org[:40]} | {title[:50]} | {urlparse(url).netloc}: {st.get('rows', 0)} rows, columns "
                f"{st.get('columns') or 'NO holder / manager column'}; holder named {st.get('holder_named', 0)} "
                f"(companies {st.get('holder_company', 0)}), manager named {st.get('manager_named', 0)} (companies "
                f"{st.get('manager_company', 0)}); property in our area {st.get('in_area', 0)}; distinct company "
                f"holders / managers {len(comps)}")
            for c in comps[:6]:
                out(f"      {c['role']:7} {c['name'][:60]:60} {c['postcode'] or '-'}")
    out("Verdict: a council's file goes on only after a person has read its licence / terms (a page or note saying "
        "'not intended for marketing' = never).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.licensing",
                                 description="Read-only: council licence-register probe.")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--files", type=int, default=6, help="files of our-area councils to look inside (max 12)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    if a.probe:
        return probe(db=db, files=min(max(a.files, 0), 12))
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
