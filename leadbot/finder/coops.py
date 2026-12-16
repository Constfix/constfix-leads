"""Co-operatives UK open data: housing co-operatives as a firm source (BLOCKB 16 Dec; research R1 round 2, card N2).
OFF until the lead has read the --measure numbers: tunables finder.coops.enabled.

Housing co-ops own or manage their members' homes and order repairs (LEAD_STRATEGY: ~289 London housing co-ops;
the uk.coop directory lists 783 UK-wide). Co-operatives UK publishes its organisation data every month as one CSV:
  https://www.uk.coop/resources/open-data   (the bot reads this page and follows its organisations CSV link;
  finder.coops.file overrides it)
Licence: Open Data Commons Attribution License (ODC-by v1.0) - commercial re-use allowed with attribution.
ATTRIBUTION (ODC-by): "Contains data from Co-operatives UK (open data, ODC-by v1.0)" - also in
docs/DIRECTORY_CONFIGS.md section F.

What is read: only organisation columns - name, registration number, registrar, legal form, sector, registered
POSTCODE (area only is stored), website, status / dissolved date. Email, phone, address lines and any person's data
are never mapped.
Kept: sector says housing; a BODY CORPORATE only - a registered society (co-operative / community benefit society,
industrial and provident society), a company (by guarantee / shares, CIC, LLP) with a registration number; never an
unincorporated co-op, partnership or sole trader (PECR); not dissolved; registered postcode in London + about an hour
(guess.OUR_AREAS); a website.
Each kept co-op -> Store.add(source 'coops', its own website, the Companies House form of its number: FCA society
12345R -> IP12345R, RS / plain number -> RS007654, a company's 8-character number) -> the normal checker (a society
proves itself with its number on its site: checker/society.py; register-source hard proof: corpname).

Column names are CONFIG (finder.coops.columns, each a list of accepted header names): the field guide (PDF) could not
be read from the build workspace, so --measure prints the real header and any field it could not match.
Read-only (diagnostics allowlist):
    python -m leadbot.finder.coops --measure    download the CSV to a temp folder, counts per filter step, nothing stored
    python -m leadbot.finder.coops --report     what the source holds and found
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin

from . import ch_bulk, guess, keywords
from . import register_files as rf
from .store import Store

SOURCE = "coops"
FIRM_TYPE = "housing co-operative (Co-operatives UK open data)"
PAGE_URL = "https://www.uk.coop/resources/open-data"
LINK_RE = re.compile(r'href="([^"]*open_data_organisations[^"]*\.csv[^"]*)"', re.I)
ATTRIBUTION = "Contains data from Co-operatives UK (open data, ODC-by v1.0)"
COLUMNS = {
    "name": ["Registered Name", "Organisation Name", "Name", "Trading Name"],
    "reg_no": ["Registered Number", "Registration Number", "Society Number", "Company Number"],
    "registrar": ["Registrar"],
    "legal_form": ["Legal Form", "Incorporation Form", "Legal Status"],
    "sector": ["Sector - Simplified, High Level", "Sector", "Economic Sector", "Sector - Simplified"],
    "postcode": ["Registered Postcode", "Postcode", "Registered Post Code"],
    "web": ["Website", "Web Address", "URL", "Web"],
    "status": ["Status", "Organisation Status"],
    "dissolved": ["Dissolved Date", "Dissolution Date"],
}
REQUIRED = ("name", "reg_no", "legal_form", "sector", "postcode", "web")
DEFAULTS = {"enabled": False, "refresh_days": 30, "adds_per_run": 200, "max_mb": 60, "file": None,
            "housing_sector": r"\bhousing\b", "columns": COLUMNS}
INCORPORATED = re.compile(r"(?i)\b(?:society|societies|co-?operative society|community benefit|industrial and "
                          r"provident|bencom|company|limited|ltd|cic|community interest|llp|plc|incorporated)\b")
UNINCORPORATED = re.compile(r"(?i)\bunincorporated\b|(?<!liability )\bpartnership\b|\bsole trader\b|\bclub\b|"
                            r"\btrust\b(?!.*\b(?:limited|ltd|company)\b)")
DEAD = re.compile(r"(?i)dissolved|deregistered|cancelled|closed|inactive|removed|dormant")
STEPS = ("rows read", "housing sector", "body corporate with a registration number", "not dissolved",
         "registered in our area", "website")

SCHEMA = """
CREATE TABLE IF NOT EXISTS coops (
  reg_no TEXT PRIMARY KEY,         -- the registration number as Co-operatives UK gives it
  company_no TEXT,                 -- its Companies House form (IP12345R / RS007654 / 01234567)
  name TEXT NOT NULL,
  legal_form TEXT,
  area TEXT,                       -- postcode AREA only
  web TEXT,
  domain TEXT,
  state TEXT NOT NULL DEFAULT 'new',
  result TEXT,
  firm_id INTEGER,
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen TEXT
);
CREATE INDEX IF NOT EXISTS coops_state ON coops(state);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    out = rf.config(ctx, SOURCE, DEFAULTS)
    cols = out.get("columns") or {}
    out["columns"] = {**COLUMNS, **{k: cols[k] for k in cols}}
    return out


def enabled(ctx) -> bool:
    return rf.is_on(cfg(ctx).get("enabled"))


def ch_number(reg_no: str, registrar: str = "", legal_form: str = "") -> str | None:
    """The registration number in the form Companies House files it under."""
    raw = re.sub(r"[\s.\-]", "", reg_no or "").upper()
    if not raw:
        return None
    if re.fullmatch(r"(?:IP)?\d{1,5}R", raw):
        return "IP" + raw.removeprefix("IP")[:-1].zfill(5) + "R"
    if re.fullmatch(r"RS\d{1,6}", raw):
        return "RS" + raw[2:].zfill(6)
    if re.fullmatch(r"(?:SC|NI|OC|SO|NC|CE|CS)?\d{6,8}", raw) and not re.search(r"(?i)fca|financial", registrar):
        return raw if not raw.isdigit() else raw.zfill(8)
    if raw.isdigit() and re.search(r"(?i)fca|financial|society|mutual", f"{registrar} {legal_form}"):
        return "RS" + raw.zfill(6)
    return None


# ---------------------------------------------------------------- reading the file (no network)
def judge(row: list[str], cols: dict, c: dict) -> tuple[int, dict | None]:
    get = lambda k: rf.cell(row, cols, k)  # noqa: E731
    if not re.search(c.get("housing_sector") or r"\bhousing\b", get("sector"), re.I):
        return 1, None
    form, no = get("legal_form"), get("reg_no")
    company_no = ch_number(no, get("registrar"), form)
    if not no or not INCORPORATED.search(form) or UNINCORPORATED.search(form) or not company_no:
        return 2, None
    if get("dissolved") or DEAD.search(get("status")):
        return 3, None
    area = ch_bulk.area_of(get("postcode"))
    if area not in guess.OUR_AREAS:
        return 4, None
    web = rf.website(get("web"))
    if not web:
        return 5, None
    from ..db import norm_domain
    from .store import homepage
    return 6, {"reg_no": no, "company_no": company_no, "name": " ".join(get("name").split()), "legal_form": form,
               "area": area, "web": web, "domain": norm_domain(homepage(web) or "")}


def read(path: Path, c: dict, counts: list[int] | None = None):
    it = rf.rows(path)
    cols = rf.columns(next(it, []), c["columns"], REQUIRED)
    counts = counts if counts is not None else [0] * len(STEPS)
    for row in it:
        passed, rec = judge(row, cols, c)
        for i in range(passed):
            counts[i] += 1
        if rec:
            yield rec


# ---------------------------------------------------------------- download / load (job)
def file_url(ctx, c: dict) -> tuple[str | None, str]:
    if c.get("file"):
        return str(c["file"]), "config"
    page = ctx.fetcher.get(PAGE_URL)                     # polite: robots.txt, per-host delay, a refusal = no link
    if not page.ok:
        return None, page.error or page.block_why or f"HTTP {page.status}"
    links = [urljoin(page.final_url or PAGE_URL, h) for h in LINK_RE.findall(page.text or "")]
    links.sort(reverse=True)                             # the newest month first (names carry YYYY_MM)
    return (links[0], "open-data page") if links else (None, "no organisations CSV link on the open-data page")


def _due(ctx, c: dict) -> bool:
    from datetime import timedelta
    last = ctx.db.kv_get("coops_loaded_on") or ""
    return not last or last <= (ctx.now().date() - timedelta(days=int(c.get("refresh_days") or 30))).isoformat()


def load(ctx, force: bool = False) -> dict | None:
    c = cfg(ctx)
    if not force and not _due(ctx, c):
        return None
    ensure_table(ctx)
    url, why = file_url(ctx, c)
    if not url:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": why})
        return {"error": why}
    path, why = rf.download(ctx, url, Path(ctx.settings.data_dir) / SOURCE / "organisations.csv", SOURCE,
                            int(c.get("max_mb") or 60) * 1_000_000, kv_prefix=f"{SOURCE}:file", force=force)
    ctx.db.kv_set("coops_loaded_on", ctx.now().date().isoformat())
    if path is None:
        return {"unchanged": True} if why == "unchanged" else {"error": why}
    counts = [0] * len(STEPS)
    stamp = ctx.now().date().isoformat()
    try:
        for rec in read(path, c, counts):
            ctx.db.execute(
                "INSERT INTO coops(reg_no, company_no, name, legal_form, area, web, domain, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(reg_no) DO UPDATE SET company_no=excluded.company_no, "
                "name=excluded.name, legal_form=excluded.legal_form, area=excluded.area, web=excluded.web, "
                "domain=excluded.domain, last_seen=excluded.last_seen",
                (rec["reg_no"], rec["company_no"], rec["name"], rec["legal_form"], rec["area"], rec["web"],
                 rec["domain"], stamp))
    except (ValueError, OSError) as e:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
        return {"error": str(e)[:200]}
    finally:
        path.unlink(missing_ok=True)
    out = {"steps": dict(zip(STEPS, counts)), "kept": counts[-1], "url": url}
    ctx.db.kv_set("coops_last_load", json.dumps({"on": stamp, **out}))
    ctx.db.log_event("coops_load", source=SOURCE, data=out)
    return out


def _done(ctx, reg_no: str, result: str, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE coops SET state='done', result=?, firm_id=? WHERE reg_no=?", (result, firm_id, reg_no))


def discover(ctx, store: Store, max_new: int) -> tuple[list[int], dict]:
    ensure_table(ctx)
    ids: list[int] = []
    stats = {"looked_at": 0, "added": 0}
    n = min(int(max_new), int(cfg(ctx).get("adds_per_run") or 200))
    for r in ctx.db.all("SELECT * FROM coops WHERE state='new' ORDER BY reg_no LIMIT ?", (n * 3,)):
        if len(ids) >= n or store.halt:
            break
        stats["looked_at"] += 1
        if store.name_blocked(r["name"]):
            _done(ctx, r["reg_no"], "name on the do-not-contact / client / chain list")
            continue
        kw = f"{SOURCE}:{r['area'] or '-'}"
        kw_id = keywords.ensure(ctx, kw, SOURCE, "core", r["area"])
        fid = store.add(name=r["name"], website=r["web"], source=SOURCE, keyword=kw, segment="core",
                        firm_type=FIRM_TYPE, area=r["area"], company_no=r["company_no"],
                        hints={"coop_reg_no": r["reg_no"], "legal_form": r["legal_form"]},
                        evidence={"register": ATTRIBUTION, "reg_no": r["reg_no"], "legal_form": r["legal_form"],
                                  "how": "website named in Co-operatives UK's open data"})
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
            _done(ctx, r["reg_no"], "added as a firm (checker next)", fid)
        else:
            _done(ctx, r["reg_no"], "website already known / blocked / in contact history / duplicate name")
    return ids, stats


def pending(ctx) -> bool:
    if not enabled(ctx):
        return False
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM coops WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001
        return False


def run(ctx, max_new: int = 200) -> dict:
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
    out(f"Co-operatives UK open data (ODC-by v1.0; '{ATTRIBUTION}') - housing co-ops, bodies corporate only. Switch: "
        f"finder.coops.enabled = {c.get('enabled')}")
    with tempfile.TemporaryDirectory() as tmp:
        if path is None:
            url, why = file_url(ctx, c)
            out(f"file: {url or '-'} ({why})")
            if not url:
                return {"error": why}
            t0 = time.monotonic()
            path, why = rf.download(ctx, url, Path(tmp) / "organisations.csv", SOURCE,
                                    int(c.get("max_mb") or 60) * 1_000_000, kv_prefix=None)
            out(f"  -> {why} ({time.monotonic() - t0:.0f} s)")
            if path is None:
                return {"error": why}
        header = next(rf.rows(path), [])
        found = rf.columns(header, c["columns"])
        out(f"columns ({len(header)}): {', '.join(header[:50])}")
        miss = [f for f in c["columns"] if f not in found]
        out(f"  not matched: {', '.join(miss) or 'none'}"
            + ("  <- REQUIRED, set finder.coops.columns" if set(miss) & set(REQUIRED) else ""))
        try:
            sectors: dict[str, int] = {}
            forms: dict[str, int] = {}
            it = rf.rows(path)
            next(it, None)
            for row in it:
                s, f = rf.cell(row, found, "sector"), rf.cell(row, found, "legal_form")
                sectors[s] = sectors.get(s, 0) + 1
                if re.search(c.get("housing_sector") or r"\bhousing\b", s, re.I):
                    forms[f] = forms.get(f, 0) + 1
            out("sectors: " + ", ".join(f"{k or '-'} {v}" for k, v in sorted(sectors.items(), key=lambda t: -t[1])[:15]))
            out("housing legal forms: " + ", ".join(f"{k or '-'} {v}" for k, v in sorted(forms.items(),
                                                                                         key=lambda t: -t[1])[:12]))
            counts = [0] * len(STEPS)
            kept = list(read(path, c, counts))
        except ValueError as e:
            out(f"file: {e}")
            return {"error": str(e)}
    for step, n in zip(STEPS, counts):
        out(f"  {n:7,}  {step}")
    known = sum(1 for k in kept if ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (k["domain"],)))
    out(f"Kept: {len(kept):,}; already a firm we know (same website): {known:,}")
    for k in kept[:20]:
        out(f"  {k['name'][:60]} | {k['area']} | {k['domain']} | {k['legal_form'][:40]} | {k['company_no']}")
    return {"steps": dict(zip(STEPS, counts)), "kept": len(kept), "known": known}


def report(db) -> str:
    lines = [f"Co-operatives UK open data: housing co-ops (bodies corporate, our area, website) - source 'coops'. "
             f"{ATTRIBUTION}."]
    try:
        last = json.loads(db.kv_get("coops_last_load") or "{}")
    except Exception:                                    # noqa: BLE001
        last = {}
    lines.append(f"Last load: {last.get('on')}, kept {last.get('kept', 0):,}" if last else
                 "Last load: none yet (off until finder.coops.enabled)")
    try:
        for r in db.all("SELECT state, COUNT(*) n FROM coops GROUP BY state"):
            lines.append(f"  {r['state']}: {r['n']:,}")
    except Exception:                                    # noqa: BLE001
        lines.append("  table not created yet")
    try:
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.coops",
                                 description="Read-only: Co-operatives UK housing co-ops source.")
    ap.add_argument("--report", action="store_true", help="what the source holds (default)")
    ap.add_argument("--measure", action="store_true", help="download the CSV to a temp folder and count")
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
