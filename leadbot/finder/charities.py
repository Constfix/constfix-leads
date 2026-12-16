"""Charity Commission register extract: housing charities as a firm source (BLOCKB 16 Dec; research R1 round 2,
card B1). OFF until the lead has read the --measure numbers: tunables finder.charities.enabled.

Housing charities (almshouses, housing charities, supported-housing providers) own and look after homes and order
repairs; the firms table held only 24 community-housing firms on 16 Dec. The Charity Commission publishes the whole
register every day as 'public extract' files:
  https://register-of-charities.charitycommission.gov.uk/register/full-register-download
Licence: data.gov.uk lists the register as Open Government Licence (OGL) v3; OGL does not cover personal data.
Attribution: "Contains public sector information licensed under the Open Government Licence v3.0 (Charity
Commission for England and Wales, register of charities)".

What is read (two files only; the trustee file is NEVER downloaded or read):
  - charity_classification: which charities have classification 107 'Accommodation/housing' (type 'What');
  - charity: one row per charity, only these columns - organisation and charity numbers, linked charity number,
    name, registration status, removal date, CIO flag, CIO dissolved, company number, insolvent / administration,
    latest income, contact POSTCODE (for the area only) and the WEBSITE. Address lines, email, phone and any
    person's data are never mapped.
Kept: registered and not removed; the main charity (linked number 0); a BODY CORPORATE only - a charitable incorporated
organisation (CIO) or a charitable company (company number) - never a trust or an unincorporated association (PECR:
corporate subscribers only); not insolvent / in administration / a dissolved CIO; classification 107; contact
postcode in London + about an hour (guess.OUR_AREAS; only the postcode AREA is stored: a small charity's contact
address can be a trustee's home); a website on the register; latest income >= min_income (default £50k: smaller ones
rarely order repairs).
Each kept charity -> Store.add(source 'charities', the register's website, company number for a charitable company)
-> the normal checker (segment, area, PECR, still alive, do-not-contact, CAPTCHA, form rules). A CIO passes the
corporate check through checker/society.py rule 4: the register lists THIS website for a CIO of this name.

Column names come from the config (finder.charities.columns), checked against the header of the file actually
downloaded; --measure prints the header and any column it could not find. The data-definitions document (a Word
file linked on the download page) could not be read from the build workspace, so the defaults follow the research
card and must be confirmed by the first --measure run.

Read-only (diagnostics allowlist):
    python -m leadbot.finder.charities --measure    download both files to a temp folder, counts at every filter
                                                    step + 20 example names, nothing stored
    python -m leadbot.finder.charities --report     what the source holds and found
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from . import ch_bulk, guess, keywords
from . import register_files as rf
from .store import Store

SOURCE = "charities"
FIRM_TYPE = "housing charity (Charity Commission register)"
BASE = "https://ccewuksprdoneregsadata1.blob.core.windows.net/data/txt/"
COLUMNS = {
    "charity": {
        "org": "organisation_number", "charity_no": "registered_charity_number", "linked": "linked_charity_number",
        "name": "charity_name", "status": "charity_registration_status", "removed": "date_of_removal",
        "is_cio": "charity_is_cio", "cio_dissolved": "cio_is_dissolved",
        "company_no": "charity_company_registration_number", "insolvent": "charity_insolvent",
        "administration": "charity_in_administration", "income": "latest_income",
        "postcode": "charity_contact_postcode", "web": "charity_contact_web", "type": "charity_type",
        "activities": "charity_activities"},          # BLOCKLINE: read for the housing-word rule (live header has it)
    "classification": {"org": "organisation_number", "linked": "linked_charity_number",
                       "code": "classification_code", "type": "classification_type"},
}
REQUIRED = {"charity": ("org", "charity_no", "name", "status", "is_cio", "company_no", "postcode", "web"),
            "classification": ("org", "code")}
# Lead 16 Dec (measure b5-src-1: 646 kept, the biggest Age UK, RNIB, CAFOD, Action for Children, Migrant Help -
# classification 107 'Accommodation/housing' is ticked by many charities that don't run homes): a housing word in the
# name or the register's activities text, and national non-housing charities out - no housing word in the NAME and
# (income >= national_income or a national word in the name: UK, national, international, British, royal, overseas,
# relief, aid, foundation ...). keep_names re-admits a charity by name (a person checked it).
HOUSING_WORDS = (r"\b(?:housing|homes|almshouses?|alms ?houses?|sheltered|accommodation|tenants?|residents?|hostels?|"
                 r"supported living|supported housing|flats|dwellings?|lodgings?|refuges?|care homes?|"
                 r"retirement (?:homes?|housing|flats|apartments))\b")
NATIONAL_WORDS = (r"\b(?:uk|united kingdom|national|international|british|britain|royal|overseas|development|relief|"
                  r"aid|foundation|institute|institution|world|global|campaign|worldwide)\b")
NATIONAL_INCOME = 20_000_000
DEFAULTS = {"enabled": False, "min_income": 50_000, "housing_codes": ["107"], "refresh_days": 30,
            "adds_per_run": 200, "max_mb": 400, "housing_words": HOUSING_WORDS, "national_words": NATIONAL_WORDS,
            "national_income": NATIONAL_INCOME, "keep_names": [],
            "files": {"charity": BASE + "publicextract.charity.zip",
                      "classification": BASE + "publicextract.charity_classification.zip"},
            "columns": COLUMNS}
TRUE = ("true", "t", "yes", "y", "1")
STEPS = ("rows read", "registered, not removed", "main charity (not a linked one)", "body corporate (CIO / company)",
         "not insolvent / in administration / dissolved", "housing (classification 107)", "in our area",
         "website on the register", "income at least the minimum", "housing word in the name or activities",
         "not a national non-housing charity")

SCHEMA = """
CREATE TABLE IF NOT EXISTS charities (
  org_no TEXT PRIMARY KEY,         -- Charity Commission organisation number
  charity_no TEXT,                 -- registered charity number
  name TEXT NOT NULL,
  company_no TEXT,                 -- charitable company: its Companies House number
  is_cio INTEGER NOT NULL DEFAULT 0,
  area TEXT,                       -- postcode AREA of the register's contact address (never the full address)
  web TEXT,
  domain TEXT,
  income INTEGER,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  result TEXT,
  firm_id INTEGER,
  first_seen TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen TEXT
);
CREATE INDEX IF NOT EXISTS charities_state ON charities(state, income);
CREATE INDEX IF NOT EXISTS charities_domain ON charities(domain);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    out = rf.config(ctx, SOURCE, DEFAULTS)
    cols = out.get("columns") or {}
    out["columns"] = {k: {**COLUMNS[k], **dict(cols.get(k) or {})} for k in COLUMNS}
    return out


def enabled(ctx) -> bool:
    return rf.is_on(cfg(ctx).get("enabled"))


# ---------------------------------------------------------------- reading the files (no network)
def _true(v: str) -> bool:
    return (v or "").strip().lower() in TRUE


def housing_orgs(path: Path, c: dict) -> set[str]:
    it = rf.rows(path)
    cols = rf.columns(next(it, []), c["columns"]["classification"], REQUIRED["classification"])
    codes = {str(x) for x in c.get("housing_codes") or ["107"]}
    out: set[str] = set()
    for row in it:
        if rf.cell(row, cols, "code") in codes and rf.cell(row, cols, "linked") in ("", "0"):
            out.add(rf.cell(row, cols, "org"))
    return out


def rules_of(c: dict) -> dict:
    """The housing-word / national rules from the config (compiled once per read)."""
    return {"housing": re.compile(str(c.get("housing_words") or HOUSING_WORDS), re.I),
            "national": re.compile(str(c.get("national_words") or NATIONAL_WORDS), re.I),
            "national_income": int(c.get("national_income", NATIONAL_INCOME) or 0),   # 0 = no income rule
            "keep": {" ".join(str(n).lower().split()) for n in (c.get("keep_names") or [])}}


def housing_verdict(name: str, activities: str, income: int | None, rules: dict) -> str | None:
    """None = a housing charity we keep; else why not ('no housing word' / 'national non-housing')."""
    if " ".join((name or "").lower().split()) in rules["keep"]:
        return None
    in_name = bool(rules["housing"].search(name or ""))
    if not in_name and not rules["housing"].search(activities or ""):
        return "no housing word"
    if not in_name and ((rules["national_income"] and (income or 0) >= rules["national_income"])
                        or rules["national"].search(name or "")):
        return "national non-housing"
    return None


def judge(row: list[str], cols: dict, housing: set[str], min_income: int,
          rules: dict | None = None) -> tuple[int, dict | None]:
    """-> (how many filter steps it passed, the record when it passed them all)."""
    get = lambda k: rf.cell(row, cols, k)  # noqa: E731
    if get("status").lower() not in ("registered", "r") or get("removed"):
        return 1, None
    if get("linked") not in ("", "0"):
        return 2, None
    company = get("company_no").upper().lstrip("0") and get("company_no").upper()
    is_cio = _true(get("is_cio"))
    if not (is_cio or company):
        return 3, None
    if _true(get("insolvent")) or _true(get("administration")) or (is_cio and _true(get("cio_dissolved"))):
        return 4, None
    org = get("org")
    if org not in housing:
        return 5, None
    area = ch_bulk.area_of(get("postcode"))
    if area not in guess.OUR_AREAS:
        return 6, None
    web = rf.website(get("web"))
    if not web:
        return 7, None
    try:
        income = int(float(re.sub(r"[^0-9.]", "", get("income")) or "nan"))
    except ValueError:
        income = None
    if min_income and (income is None or income < min_income):
        return 8, None
    if rules is not None:
        why = housing_verdict(get("name"), get("activities"), income, rules)
        if why == "no housing word":
            return 9, None
        if why:
            return 10, None
    from .store import homepage
    from ..db import norm_domain
    return len(STEPS), {"org_no": org, "charity_no": get("charity_no"), "name": " ".join(get("name").split()),
               "company_no": company or None, "is_cio": 1 if is_cio else 0, "area": area, "web": web,
               "domain": norm_domain(homepage(web) or ""), "income": income}


def read(path: Path, c: dict, housing: set[str], counts: list[int] | None = None, national: list | None = None):
    """Kept records of the charity file, streamed; counts[i] = rows that passed step i; national: collects
    (income, name) of the charities dropped as national non-housing (measure)."""
    it = rf.rows(path)
    cols = rf.columns(next(it, []), c["columns"]["charity"], REQUIRED["charity"])
    counts = counts if counts is not None else [0] * len(STEPS)
    min_income = int(c.get("min_income") or 0)
    rules = rules_of(c)
    for row in it:
        passed, rec = judge(row, cols, housing, min_income, rules)
        for i in range(passed):
            counts[i] += 1
        if national is not None and passed == len(STEPS) - 1:
            try:
                inc = int(float(re.sub(r"[^0-9.]", "", rf.cell(row, cols, "income")) or "0"))
            except ValueError:
                inc = 0
            national.append((inc, " ".join(rf.cell(row, cols, "name").split())))
        if rec:
            yield rec


# ---------------------------------------------------------------- load (job)
def _due(ctx, c: dict) -> bool:
    from datetime import timedelta
    last = ctx.db.kv_get("charities_loaded_on") or ""
    days = int(c.get("refresh_days") or 30)
    return not last or last <= (ctx.now().date() - timedelta(days=days)).isoformat()


def load(ctx, force: bool = False) -> dict | None:
    """Download both files (only when changed, at most every refresh_days) and upsert the kept charities."""
    c = cfg(ctx)
    if not force and not _due(ctx, c):
        return None
    ensure_table(ctx)
    work = Path(ctx.settings.data_dir) / SOURCE
    max_bytes = int(c.get("max_mb") or 400) * 1_000_000
    got = {}
    for key in ("classification", "charity"):
        path, why = rf.download(ctx, c["files"][key], work / f"{key}.zip", SOURCE, max_bytes,
                                kv_prefix=f"{SOURCE}:{key}", force=force)
        if path is None and why != "unchanged":
            return {"error": f"{key}: {why}"}
        got[key] = path
    ctx.db.kv_set("charities_loaded_on", ctx.now().date().isoformat())
    if got["charity"] is None and got["classification"] is None:
        return {"unchanged": True}
    if got["charity"] is None or got["classification"] is None:     # one changed: both are needed, read again
        return load(ctx, force=True) if not force else {"error": "a file did not download"}
    counts = [0] * len(STEPS)
    stamp = ctx.now().date().isoformat()
    new = 0
    try:
        housing = housing_orgs(got["classification"], c)
        for rec in read(got["charity"], c, housing, counts):
            cur = ctx.db.execute(
                "INSERT INTO charities(org_no, charity_no, name, company_no, is_cio, area, web, domain, income, last_seen)"
                " VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(org_no) DO UPDATE SET name=excluded.name, "
                "company_no=excluded.company_no, is_cio=excluded.is_cio, area=excluded.area, web=excluded.web, "
                "domain=excluded.domain, income=excluded.income, last_seen=excluded.last_seen",
                (rec["org_no"], rec["charity_no"], rec["name"], rec["company_no"], rec["is_cio"], rec["area"],
                 rec["web"], rec["domain"], rec["income"], stamp))
            new += 1 if cur.rowcount else 0
    except (ValueError, OSError) as e:
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
        return {"error": str(e)[:200]}
    finally:
        for p in got.values():
            if p is not None:
                p.unlink(missing_ok=True)
    out = {"steps": dict(zip(STEPS, counts)), "kept": counts[-1]}
    ctx.db.kv_set("charities_last_load", json.dumps({"on": stamp, **out}))
    ctx.db.log_event("charities_load", source=SOURCE, data=out)
    return out


# ---------------------------------------------------------------- add firms
def _done(ctx, org: str, result: str, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE charities SET state='done', result=?, firm_id=? WHERE org_no=?", (result, firm_id, org))


def discover(ctx, store: Store, max_new: int) -> tuple[list[int], dict]:
    """The waiting charities, biggest income first: the register's own website -> Store.add (no lookup needed)."""
    ensure_table(ctx)
    ids: list[int] = []
    stats = {"looked_at": 0, "added": 0}
    n = min(int(max_new), int(cfg(ctx).get("adds_per_run") or 200))
    for r in ctx.db.all("SELECT * FROM charities WHERE state='new' ORDER BY COALESCE(income, 0) DESC, org_no LIMIT ?",
                        (n * 3,)):
        if len(ids) >= n or store.halt:
            break
        stats["looked_at"] += 1
        if store.name_blocked(r["name"]):
            _done(ctx, r["org_no"], "name on the do-not-contact / client / chain list")
            continue
        kw = f"{SOURCE}:{r['area'] or '-'}"
        kw_id = keywords.ensure(ctx, kw, SOURCE, "core", r["area"])
        fid = store.add(name=r["name"], website=r["web"], source=SOURCE, keyword=kw, segment="core",
                        firm_type=FIRM_TYPE, area=r["area"], company_no=r["company_no"],
                        hints={"charity_no": r["charity_no"], "cio": bool(r["is_cio"])},
                        evidence={"register": "Charity Commission register of charities",
                                  "charity_no": r["charity_no"], "how": "website named on the register"})
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
            _done(ctx, r["org_no"], "added as a firm (checker next)", fid)
        else:
            _done(ctx, r["org_no"], "website already known / blocked / in contact history / duplicate name")
    return ids, stats


def pending(ctx) -> bool:
    if not enabled(ctx):
        return False
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM charities WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001 - no table yet
        return False


def run(ctx, max_new: int = 200) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if getattr(ctx, "paused", False) or not out["enabled"]:
        return out
    try:
        out["load"] = load(ctx)
    except Exception as e:                               # noqa: BLE001 - a failed download never stops the adds
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["adds"] = discover(ctx, Store(ctx), max_new)
    return out


# ---------------------------------------------------------------- checker side: a CIO's corporate proof
def cio_proof(ctx, firm, site, domain: str | None) -> dict | None:
    """checker/society.py rule 4: the register lists THIS website (domain) for a CIO whose name is the firm's name
    (or is written on its site). A trust or unincorporated charity is never in the table."""
    from ..checker.society import name_matches
    try:
        if not ctx.db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='charities'"):
            return None
        rows = ctx.db.all("SELECT * FROM charities WHERE domain=? AND is_cio=1", ((domain or "").lower(),))
    except Exception:                                    # noqa: BLE001
        return None
    text = " ".join((getattr(site, "text", "") or "", getattr(site, "scan", "") or ""))
    for r in rows:
        if name_matches(r["name"], firm["name"], text):
            return {"company_type": "charitable-incorporated-organisation", "company_status": "active",
                    "strong": True,
                    "evidence": {"proof": "CIO on the Charity Commission register, which names this website",
                                 "charity_no": r["charity_no"], "register": "Charity Commission register of charities",
                                 "charity": r["name"]}}
    return None


# ---------------------------------------------------------------- read-only
def measure(ctx, out=print, files: dict | None = None) -> dict:
    """Download both files to a temp folder (robots obeyed, size cap), count every filter step, print 20 examples.
    Nothing stored. files: {'charity': path, 'classification': path} (tests)."""
    c = cfg(ctx)
    out(f"Charity Commission register extract (OGL v3) - housing charities, bodies corporate only. Switch: "
        f"finder.charities.enabled = {c.get('enabled')}")
    with tempfile.TemporaryDirectory() as tmp:
        paths = dict(files or {})
        for key in ("classification", "charity"):
            if key in paths:
                continue
            t0 = time.monotonic()
            p, why = rf.download(ctx, c["files"][key], Path(tmp) / f"{key}.zip", SOURCE,
                                 int(c.get("max_mb") or 400) * 1_000_000, kv_prefix=None)
            out(f"{key}: {c['files'][key]} -> {why} ({time.monotonic() - t0:.0f} s)")
            if p is None:
                return {"error": f"{key}: {why}"}
            paths[key] = p
        for key in ("classification", "charity"):
            header = next(rf.rows(paths[key]), [])
            want = c["columns"][key]
            found = rf.columns(header, want)
            out(f"{key} columns ({len(header)}): {', '.join(header[:40])}")
            miss = [f"{f} ({want[f]})" for f in want if f not in found]
            out(f"  not found: {', '.join(miss) or 'none'}"
                + ("  <- REQUIRED, fix finder.charities.columns" if any(f in REQUIRED[key] for f in want
                                                                         if f not in found) else ""))
        try:
            housing = housing_orgs(paths["classification"], c)
        except ValueError as e:
            out(f"classification file: {e}")
            return {"error": str(e)}
        out(f"charities with classification {', '.join(map(str, c.get('housing_codes') or []))}: {len(housing):,}")
        counts = [0] * len(STEPS)
        kept: list[dict] = []
        national: list = []
        try:
            for rec in read(paths["charity"], c, housing, counts, national):
                kept.append(rec)
        except ValueError as e:
            out(f"charity file: {e}")
            return {"error": str(e)}
    for step, n in zip(STEPS, counts):
        out(f"  {n:9,}  {step}")
    cio = sum(1 for k in kept if k["is_cio"])
    out(f"Kept: {len(kept):,} ({cio:,} CIOs, {len(kept) - cio:,} charitable companies); by area: "
        + ", ".join(f"{a} {n}" for a, n in sorted(_count(k["area"] for k in kept).items(), key=lambda t: -t[1])[:12]))
    known = 0
    for k in kept:
        if ctx.db.one("SELECT 1 FROM firms WHERE domain=?", (k["domain"],)):
            known += 1
    out(f"Already a firm we know (same website): {known:,}")
    national.sort(reverse=True)
    out(f"Dropped as national non-housing: {len(national):,}; biggest: "
        + "; ".join(f"{n[:60]} ({i:,})" for i, n in national[:12]))
    ranked = sorted(kept, key=lambda r: -(r["income"] or 0))
    step = max(1, len(ranked) // 20)
    out(f"Sample of {min(20, len(ranked))} kept (spread over the list, biggest income first):")
    for k in ranked[::step][:20]:
        out(f"  {k['name'][:60]} | {k['area']} | {k['domain']} | income {k['income'] or 0:,} | "
            + ("CIO" if k["is_cio"] else f"company {k['company_no']}"))
    return {"steps": dict(zip(STEPS, counts)), "kept": len(kept), "cio": cio, "known": known,
            "national": len(national)}


def _count(it) -> dict:
    out: dict = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


def report(db) -> str:
    lines = ["Charity Commission register: housing charities (bodies corporate, our area, website, income) - source "
             "'charities'"]
    try:
        last = json.loads(db.kv_get("charities_last_load") or "{}")
    except Exception:                                    # noqa: BLE001
        last = {}
    lines.append(f"Last load: {last.get('on')}, kept {last.get('kept', 0):,}" if last else
                 "Last load: none yet (off until finder.charities.enabled)")
    try:
        for r in db.all("SELECT state, COUNT(*) n FROM charities GROUP BY state"):
            lines.append(f"  {r['state']}: {r['n']:,}")
        for r in db.all("SELECT result, COUNT(*) n FROM charities WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 6"):
            lines.append(f"  {r['result']}: {r['n']:,}")
    except Exception:                                    # noqa: BLE001
        lines.append("  table not created yet")
    try:
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("Firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
        for r in db.all("SELECT reject_reason, COUNT(*) n FROM firms WHERE source=? AND status='rejected' GROUP BY "
                        "reject_reason ORDER BY n DESC LIMIT 6", (SOURCE,)):
            lines.append(f"  rejected: {(r['reject_reason'] or '')[:100]} ({r['n']})")
    except Exception:                                    # noqa: BLE001
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.charities",
                                 description="Read-only: Charity Commission housing charities source.")
    ap.add_argument("--report", action="store_true", help="what the source holds (default)")
    ap.add_argument("--measure", action="store_true", help="download the two files to a temp folder and count")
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
