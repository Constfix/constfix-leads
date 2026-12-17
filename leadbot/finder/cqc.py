"""CQC care directory: independent care-home operators as a firm source (BLOCKB task 14; research R1 round 5, (1)).
Switch: tunables finder.cqc.enabled - ON since v23 (SOURCES-ON; Ray 17 Dec 14:26 UK 'switch on'); the firms go to
segment 'operators', whose first forms are Ray's approved 'pro' set.

Care homes own / run buildings and order repairs. The Care Quality Commission publishes its active locations monthly
('Care directory with filters', an ODS file) on https://www.cqc.org.uk/about-us/transparency/using-cqc-data.
Licence (the page): "Our data is made available under the Open Government Licence." and "If you use our data, you
should also acknowledge on your site or service that you are using CQC information." ACKNOWLEDGEMENT (also in
docs/DIRECTORY_CONFIGS.md section F): "This service uses CQC information (Care Quality Commission, Open Government
Licence v3.0)". The CQC API needs an account and is not used.

What is read: only location / provider ORGANISATION columns (config finder.cqc.columns, each a list of accepted header
names): care-home flag, provider id / name / type-sector / ownership type / Companies House number / charity number /
HQ postcode / web address, location postcode / web address / beds. NEVER read: the registered manager, the nominated
individual or any column naming a person; no address lines are kept (postcode AREA only).
Kept (one firm per PROVIDER): a care home; not an NHS body or a local authority (type-sector or a public name);
ownership 'Organisation' (never Individual / Partnership: PECR); a Companies House number (the checker confirms it is
an active company - corporate subscribers only; charity-number-only providers are counted and skipped); a care-home
location in London + about an hour (the HQ only for a location with no postcode); 1-9 care homes (groups of 10+ are counted and skipped: Ray's big-group
email route is his call); a website that is not a directory listing. -> Store.add(source 'cqc', segment 'operators',
firm type 'care home operator (CQC)', hints homes / beds) -> the normal checker.
The ODS is streamed with the standard library (zip + iterparse over content.xml), repeated cells capped.

Read-only (diagnostics allowlist):
    python -m leadbot.finder.cqc --measure    the current file to a temp folder, the real header, counts per filter
                                              step, 20 example providers; nothing stored
    python -m leadbot.finder.cqc --report     what the source holds and found
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote, urljoin
from xml.etree import ElementTree as ET

from . import ch_bulk, guess, keywords
from . import register_files as rf
from .store import Store, site_blocked

SOURCE = "cqc"
FIRM_TYPE = "care home operator (CQC)"
ACK = "This service uses CQC information (Care Quality Commission, Open Government Licence v3.0)"
PAGE_URL = "https://www.cqc.org.uk/about-us/transparency/using-cqc-data"
LINK_RE = re.compile(r'<a[^>]+href="([^"]+?HSCA[^"]*?Active[^"]*?Locations[^"]*?\.ods)"', re.I)
COLUMNS = {
    "location_id": ["Location ID"],
    "care_home": ["Care home?", "Care Home?", "Care home"],
    "beds": ["Care homes beds", "Care home beds"],
    "loc_postcode": ["Location Postal Code", "Location Postcode"],
    "loc_web": ["Location Web Address", "Location Website"],
    "provider_id": ["Provider ID"],
    "provider_name": ["Provider Name"],
    "provider_sector": ["Provider Type/Sector", "Provider Type / Sector"],
    "ownership": ["Provider Ownership Type"],
    "company_no": ["Provider Companies House Number", "Provider Company Number"],
    "charity_no": ["Provider Charity Number"],
    "hq_postcode": ["Provider HQ Postal Code", "Provider Postal Code"],
    "provider_web": ["Provider Web Address", "Provider Website"],
    "brand_id": ["Brand ID"],
}
REQUIRED = ("location_id", "care_home", "provider_id", "provider_name", "provider_sector", "ownership", "company_no")
PERSON = re.compile(r"(?i)manager|nominated|individual name|contact name|person|director")
PUBLIC = re.compile(r"(?i)\bnhs\b|council|borough|county|local authority|city of|royal borough|trust\b(?!.*(?:ltd|limited))")
NOT_SECTOR = re.compile(r"(?i)nhs|local authority")
GROUP_MAX = 9
# SOURCES-ON2 17 Dec (live --measure after release 1849): 'groups of 10+' was counted per PROVIDER and only over its
# homes in our area, so national chains split into several provider companies passed (Bupa, Signature, Bondcare,
# Porthaven, Avery, Minster ...: 4-9 homes per company here). A group is now counted over ALL its care homes in England
# - by provider, by CQC Brand ID and by the group's website domain (several provider companies, one site).
RULES_VERSION = "3"                 # a change reads the current file once more (rows no longer kept are closed)
                                    # v3 (SOURCES-ON3): the care home itself in our area (not the head office)
NO_BRAND = {"", "-", "BD000", "N/A", "NA"}
DEFAULTS = {"enabled": False, "max_mb": 40, "refresh_days": 28, "adds_per_run": 150, "file": None, "columns": COLUMNS}
STEPS = ("care-home locations", "not NHS / council", "ownership Organisation", "Companies House number",
         "in our area", "providers (one firm each)", "1-9 care homes", "with a website (not a listing)")
CELL_REPEAT_CAP = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS cqc_providers (
  provider_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  company_no TEXT,
  area TEXT,                       -- postcode AREA of a care home / the HQ (never an address)
  web TEXT,
  homes INTEGER,
  beds INTEGER,
  state TEXT NOT NULL DEFAULT 'new',
  result TEXT,
  firm_id INTEGER,
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen TEXT
);
CREATE INDEX IF NOT EXISTS cqc_state ON cqc_providers(state);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    out = rf.config(ctx, SOURCE, DEFAULTS)
    cols = out.get("columns") or {}
    out["columns"] = {k: v for k, v in {**COLUMNS, **{k: cols[k] for k in cols}}.items() if not PERSON.search(k)}
    return out


def enabled(ctx) -> bool:
    return rf.is_on(cfg(ctx).get("enabled"))


# ---------------------------------------------------------------- ODS, streamed with the standard library
_T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_X = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


def _cell_text(cell) -> str:
    v = cell.get(_O + "value")
    if v is not None and cell.get(_O + "value-type") in ("float", "percentage", "currency"):
        return v[:-2] if v.endswith(".0") else v
    return "\n".join("".join(p.itertext()) for p in cell.iter(_X + "p")).strip()


def ods_rows(path: Path, sheet: int = 0):
    """Rows (lists of strings) of one sheet of an ODS file, streamed: repeated cells capped at CELL_REPEAT_CAP,
    repeated blank rows skipped, each row element cleared after reading."""
    with zipfile.ZipFile(path) as zf, zf.open("content.xml") as fh:
        depth_table = -1
        for event, el in ET.iterparse(fh, events=("start", "end")):
            if event == "start" and el.tag == _T + "table":
                depth_table += 1
                continue
            if event != "end":
                continue
            if el.tag == _T + "table":
                if depth_table >= sheet:
                    return
                el.clear()
                continue
            if el.tag != _T + "table-row" or depth_table != sheet:
                continue
            row: list[str] = []
            for c in el:
                if c.tag not in (_T + "table-cell", _T + "covered-table-cell"):
                    continue
                n = min(int(c.get(_T + "number-columns-repeated", "1") or 1), CELL_REPEAT_CAP)
                row += [_cell_text(c)] * n
            while row and not row[-1]:
                row.pop()
            el.clear()
            if row:
                yield row


HEADER_SHEETS = 6        # SOURCES 17 Dec (live measure: 'header (0 columns)' - the data is not on the first sheet)


def _is_ods(path: Path) -> bool:
    return zipfile.is_zipfile(path) and "content.xml" in zipfile.ZipFile(path).namelist()


def rows_with_header(path: Path):
    """The data rows after the header row (the first row that has a 'Location ID' cell; preamble lines skipped). The
    December 2026 file keeps its data on a LATER sheet (a notes / cover sheet first): the first HEADER_SHEETS sheets
    are tried in turn; only the sheet with the header is read."""
    if not _is_ods(path):
        it = rf.rows(path)
        for row in it:
            if any(rf.norm_header(c) == "location_id" for c in row):
                yield row
                yield from it
                return
        return
    for sheet in range(HEADER_SHEETS):
        it = ods_rows(path, sheet)
        seen = False
        for row in it:
            seen = True
            if any(rf.norm_header(c) == "location_id" for c in row):
                yield row
                yield from it
                return
        if not seen and sheet > 0:
            return                                       # no such sheet: stop


def sheet_names(path: Path) -> list[str]:
    """The ODS sheets' names (for --measure when no header is found)."""
    if not _is_ods(path):
        return []
    out = []
    with zipfile.ZipFile(path) as zf, zf.open("content.xml") as fh:
        for _ev, el in ET.iterparse(fh, events=("start",)):
            if el.tag == _T + "table":
                out.append(el.get(_T + "name") or "?")
                if len(out) >= 20:
                    break
    return out


# ---------------------------------------------------------------- filters (no network)
def read(path: Path, c: dict, counts: list[int] | None = None, skipped: dict | None = None) -> list[dict]:
    """Providers kept, one per Provider ID; counts[i] = locations / providers past step i."""
    counts = counts if counts is not None else [0] * len(STEPS)
    skipped = skipped if skipped is not None else {}
    it = rows_with_header(path)
    header = next(it, [])
    cols = rf.columns(header, c["columns"], REQUIRED)
    provs: dict[str, dict] = {}
    from ..db import norm_domain
    from .store import homepage
    size: dict[tuple[str, str], int] = {}           # ('p' | 'b' | 'w', key) -> care homes in England (the group's size)
    for row in it:
        get = lambda k: rf.cell(row, cols, k)  # noqa: E731
        if get("care_home").strip().upper() not in ("Y", "YES"):
            continue
        counts[0] += 1
        brand = get("brand_id").strip().upper()
        web = rf.website(get("provider_web")) or rf.website(get("loc_web"))
        dom = norm_domain(homepage(web) or "") if web else ""
        for key in (("p", get("provider_id")), ("b", "" if brand in NO_BRAND else brand), ("w", dom or "")):
            if key[1]:
                size[key] = size.get(key, 0) + 1
        if NOT_SECTOR.search(get("provider_sector")) or PUBLIC.search(get("provider_name")):
            continue
        counts[1] += 1
        if get("ownership").strip().lower() != "organisation":
            continue
        counts[2] += 1
        no = re.sub(r"\s", "", get("company_no")).upper()
        if not no or no in ("0", "N/A", "NA", "-"):
            if get("charity_no"):
                skipped["charity number only"] = skipped.get("charity number only", 0) + 1
            continue
        counts[3] += 1
        # SOURCES-ON3 17 Dec (live: 10 of the first 88 checked were 'outside area' - e.g. a home in Chesterfield S40
        # whose provider's head office is in Harrow): the CARE HOME must be in our area - that is where the repairs
        # are. The head office counts only for a location with no postcode at all.
        area = ch_bulk.area_of(get("loc_postcode"))
        if not get("loc_postcode").strip():
            area = ch_bulk.area_of(get("hq_postcode"))
        if area not in guess.OUR_AREAS:
            continue
        counts[4] += 1
        pid = get("provider_id")
        p = provs.setdefault(pid, {"provider_id": pid, "name": " ".join(get("provider_name").split()),
                                   "company_no": no.zfill(8) if no.isdigit() else no, "area": area, "homes": 0,
                                   "beds": 0, "web": None, "brands": set(), "doms": set()})
        p["homes"] += 1
        if brand not in NO_BRAND:
            p["brands"].add(brand)
        if dom:
            p["doms"].add(dom)
        try:
            p["beds"] += int(float(get("beds") or 0))
        except ValueError:
            pass
        p["web"] = p["web"] or rf.website(get("provider_web")) or rf.website(get("loc_web"))
    counts[5] = len(provs)

    def group(p: dict) -> int:
        return max([size.get(("p", p["provider_id"]), 0)] + [size.get(("b", b), 0) for b in p["brands"]]
                   + [size.get(("w", d), 0) for d in p["doms"]])
    small = [p for p in provs.values() if group(p) <= GROUP_MAX]
    skipped["groups of 10+ care homes"] = len(provs) - len(small)
    by_brand_or_site = sum(1 for p in provs.values() if size.get(("p", p["provider_id"]), 0) <= GROUP_MAX < group(p))
    if by_brand_or_site:
        skipped["of which a brand / website group of several providers"] = by_brand_or_site
    counts[6] = len(small)
    out = []
    for p in small:
        dom = norm_domain(homepage(p["web"]) or "") if p["web"] else ""
        if not dom or site_blocked(dom) or re.search(r"(?i)cqc\.org\.uk|carehome\.co\.uk|autumna|carehomes", dom):
            continue
        out.append({k: v for k, v in p.items() if k not in ("brands", "doms")} | {"domain": dom,
                                                                                   "group_homes": group(p)})
    counts[7] = len(out)
    return out


# ---------------------------------------------------------------- load / add (job)
def file_url(ctx, c: dict) -> tuple[str | None, str]:
    if c.get("file"):
        return str(c["file"]), "config"
    page = ctx.fetcher.get(PAGE_URL)                     # polite: robots.txt, honest UA; a refusal = no link
    if not page.ok:
        return None, page.error or page.block_why or f"HTTP {page.status}"
    links = [urljoin(page.final_url or PAGE_URL, h) for h in LINK_RE.findall(page.text or "")]
    links.sort(key=lambda u: unquote(u), reverse=True)
    return (links[0], "the CQC page") if links else (None, "no 'HSCA Active Locations' ODS link on the CQC page")


def _due(ctx, c: dict) -> bool:
    from datetime import timedelta
    if ctx.db.kv_get("cqc_rules") != RULES_VERSION:      # new rules: the current file is read once more
        return True
    last = ctx.db.kv_get("cqc_loaded_on") or ""
    return not last or last <= (ctx.now().date() - timedelta(days=int(c.get("refresh_days") or 28))).isoformat()


def load(ctx, force: bool = False) -> dict | None:
    c = cfg(ctx)
    if not force and not _due(ctx, c):
        return None
    ensure_table(ctx)
    url, why = file_url(ctx, c)
    if not url:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": why})
        return {"error": why}
    rules_changed = ctx.db.kv_get("cqc_rules") != RULES_VERSION
    path, why = rf.download(ctx, url, Path(ctx.settings.data_dir) / SOURCE / "locations.ods", SOURCE,
                            int(c.get("max_mb") or 40) * 1_000_000, kv_prefix=f"{SOURCE}:file",
                            force=force or rules_changed)
    ctx.db.kv_set("cqc_loaded_on", ctx.now().date().isoformat())
    if path is None:
        return {"unchanged": True} if why == "unchanged" else {"error": why}
    counts, skipped = [0] * len(STEPS), {}
    stamp = ctx.now().date().isoformat()
    try:
        kept = read(path, c, counts, skipped)
        for p in kept:
            ctx.db.execute(
                "INSERT INTO cqc_providers(provider_id, name, company_no, area, web, homes, beds, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(provider_id) DO UPDATE SET name=excluded.name, "
                "company_no=excluded.company_no, area=excluded.area, web=excluded.web, homes=excluded.homes, "
                "beds=excluded.beds, last_seen=excluded.last_seen",
                (p["provider_id"], p["name"], p["company_no"], p["area"], p["web"], p["homes"], p["beds"], stamp))
        # SOURCES-ON2: a provider waiting from an earlier load that the current rules no longer keep (a chain counted
        # by brand / website, gone from the register ...) is closed, never deleted and never added
        ids = [p["provider_id"] for p in kept]
        ctx.db.execute(f"UPDATE cqc_providers SET state='done', result='not kept by the current rules (group of 10+ "
                       f"care homes, or no longer on the register)' WHERE state='new' AND provider_id NOT IN "
                       f"({','.join('?' * len(ids)) or 'NULL'})", ids)
        ctx.db.kv_set("cqc_rules", RULES_VERSION)
    except (ValueError, OSError, zipfile.BadZipFile, ET.ParseError) as e:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
        return {"error": str(e)[:200]}
    finally:
        path.unlink(missing_ok=True)
    out = {"steps": dict(zip(STEPS, counts)), "skipped": skipped, "kept": counts[-1], "url": url}
    ctx.db.kv_set("cqc_last_load", json.dumps({"on": stamp, **out}))
    ctx.db.log_event("cqc_load", source=SOURCE, data=out)
    return out


def discover(ctx, store: Store, max_new: int) -> tuple[list[int], dict]:
    """Waiting providers, 20-80-bed independents first, -> Store.add (their own website from the register)."""
    ensure_table(ctx)
    ids: list[int] = []
    stats = {"looked_at": 0, "added": 0}
    n = min(int(max_new), int(cfg(ctx).get("adds_per_run") or 150))
    rows = ctx.db.all("SELECT * FROM cqc_providers WHERE state='new' ORDER BY CASE WHEN beds BETWEEN 20 AND 80 "
                      "THEN 0 ELSE 1 END, beds DESC, provider_id LIMIT ?", (n * 3,))
    for r in rows:
        if len(ids) >= n or store.halt:
            break
        stats["looked_at"] += 1
        if store.name_blocked(r["name"]):
            ctx.db.execute("UPDATE cqc_providers SET state='done', result=? WHERE provider_id=?",
                           ("name on the do-not-contact / client / chain list", r["provider_id"]))
            continue
        kw = f"{SOURCE}:{r['area'] or '-'}"
        kw_id = keywords.ensure(ctx, kw, SOURCE, "operators", r["area"])
        fid = store.add(name=r["name"], website=r["web"], source=SOURCE, keyword=kw, segment="operators",
                        firm_type=FIRM_TYPE, area=r["area"], company_no=r["company_no"],
                        hints={"care_homes": r["homes"], "beds": r["beds"]},
                        evidence={"register": ACK, "provider_id": r["provider_id"],
                                  "how": "website named in the CQC care directory"})
        ctx.db.execute("UPDATE cqc_providers SET state='done', result=?, firm_id=? WHERE provider_id=?",
                       ("added as a firm (checker next)" if fid else "website already known / blocked / duplicate",
                        fid, r["provider_id"]))
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
    return ids, stats


def pending(ctx) -> bool:
    """Switched on and (the file is due - never loaded, refresh_days old, new rules - or providers wait). SOURCES-ON2
    17 Dec: 'due' counts too - a job that last ran while the source was OFF otherwise waited its full 12 hours after
    the switch went on (live release 1849: no load an hour after the release)."""
    if not enabled(ctx):
        return False
    try:
        if _due(ctx, cfg(ctx)):
            return True
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM cqc_providers WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001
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
def measure(ctx, out=print, path: Path | None = None) -> dict:
    c = cfg(ctx)
    out(f"CQC care directory ('{ACK}') - independent care-home operators, companies only. Switch: finder.cqc.enabled "
        f"= {c.get('enabled')}")
    with tempfile.TemporaryDirectory() as tmp:
        if path is None:
            url, why = file_url(ctx, c)
            out(f"file: {url or '-'} ({why})")
            if not url:
                return {"error": why}
            t0 = time.monotonic()
            path, why = rf.download(ctx, url, Path(tmp) / "locations.ods", SOURCE,
                                    int(c.get("max_mb") or 40) * 1_000_000, kv_prefix=None)
            out(f"  -> {why} ({time.monotonic() - t0:.0f} s)")
            if path is None:
                return {"error": why}
        header = next(rows_with_header(path), [])
        found = rf.columns(header, c["columns"])
        out(f"header ({len(header)} columns): {', '.join(h for h in header[:60] if not PERSON.search(h))}")
        if not header:
            out(f"  sheets: {', '.join(sheet_names(path)) or '-'}")
            for i in range(HEADER_SHEETS):          # the first cells of each sheet's first rows (no person columns)
                for j, r in enumerate(ods_rows(path, i)):
                    out(f"  sheet {i} row {j}: {' | '.join(x[:30] for x in r[:12] if not PERSON.search(x))}")
                    if j >= 2:
                        break
        miss = [f for f in c["columns"] if f not in found]
        out(f"  not matched: {', '.join(miss) or 'none'}"
            + ("  <- REQUIRED, set finder.cqc.columns" if set(miss) & set(REQUIRED) else ""))
        counts, skipped = [0] * len(STEPS), {}
        try:
            kept = read(path, c, counts, skipped)
        except ValueError as e:
            out(f"file: {e}")
            return {"error": str(e)}
    for step, n in zip(STEPS, counts):
        out(f"  {n:7,}  {step}")
    out("  skipped: " + ", ".join(f"{k} {v}" for k, v in skipped.items()))
    known = sum(1 for k in kept if ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (k["domain"],)))
    out(f"Kept: {len(kept):,} providers; already a firm we know (same website): {known:,}")
    for k in sorted(kept, key=lambda r: -r["beds"])[:20]:
        out(f"  {k['name'][:55]} | {k['area']} | {k['domain']} | {k['homes']} home(s), {k['beds']} beds | "
            f"company {k['company_no']}")
    return {"steps": dict(zip(STEPS, counts)), "kept": len(kept), "known": known, "skipped": skipped}


def report(db) -> str:
    lines = [f"CQC care directory: care-home operators (companies, 1-9 homes, our area) - source 'cqc'. {ACK}."]
    try:
        last = json.loads(db.kv_get("cqc_last_load") or "{}")
    except Exception:                                    # noqa: BLE001
        last = {}
    lines.append(f"Last load: {last.get('on')}, kept {last.get('kept', 0):,}" if last else
                 "Last load: none yet (off until finder.cqc.enabled)")
    try:
        for r in db.all("SELECT state, COUNT(*) n FROM cqc_providers GROUP BY state"):
            lines.append(f"  {r['state']}: {r['n']:,}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001
        lines.append("  table not created yet")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.cqc", description="Read-only: CQC care-home source.")
    ap.add_argument("--report", action="store_true", help="what the source holds (default)")
    ap.add_argument("--measure", action="store_true", help="download the ODS to a temp folder and count")
    a = ap.parse_args(argv)
    if a.measure:
        from ..context import build_context
        measure(build_context())
        return 0
    from ..audit import RODB
    from ..config import load_settings
    print(report(RODB(load_settings().db_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
