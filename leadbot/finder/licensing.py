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
    python -m leadbot.finder.licensing --probe --councils
  3. each London borough's own site: robots.txt, its sitemaps (at most 4 files each) -> pages about a licence register,
     and on the best one: the files it links (CSV / XLSX / PDF ...) and its lines about marketing / re-use / personal
     data (a time box keeps the whole probe under ~7 minutes).

SOURCE (switched OFF: a council's file is read only when a person lists it after reading its terms / licence):
  finder:
    licensing:
      enabled: true
      files:
        - {council: "<council>", url: "https://<host>/<register>.csv"}     # CSV or XLSX, <= 25 MB
Each file is fetched at most every 28 days (robots.txt checked, only when it changed) and its company holders /
managers kept (table licensing_companies: council, company name, holder / manager, a postcode). Lookups (job
'licensing', find lane): the company at Companies House (the bulk table first, then one exact-name search within
the usual allowance) - ACTIVE and a corporate body, registered office in London + ~1 h - then the free website finder
(company number / registered postcode proof) -> Store.add(source='licensing', keyword 'licensing:<council>') ->
the normal checker (PECR, area, firm type: landlord companies and managing agents are judged on their own site).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from . import guess, keywords
from .store import Store, name_tokens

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
EVERY_DAYS = 28
BATCH = 24
SOURCE = "licensing"
SCHEMA = """
CREATE TABLE IF NOT EXISTS licensing_companies (
  council TEXT NOT NULL,
  name_key TEXT NOT NULL,           -- the name's tokens (Companies House bulk table key)
  role TEXT NOT NULL,               -- holder | manager
  name TEXT NOT NULL,               -- the company's name as the register gives it (companies only, never a person)
  postcode TEXT,                    -- the company's address on the register, else the licensed home's
  first_seen TEXT,
  last_seen TEXT,
  state TEXT NOT NULL DEFAULT 'new', -- new | done | out
  result TEXT,
  company_no TEXT,
  firm_id INTEGER,
  done_at TEXT,
  PRIMARY KEY (council, name_key, role)
);
"""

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


def looks_like_data(row: list) -> bool:
    """A row holding a postcode or a company name is a data row, never the header (B4 16 Dec: a file with no header
    row had its first company taken for a column name - live diag lead2-probes-1305, Barnet's business-rates list
    read with 'All4agents Ltd' as its 'manager' column)."""
    return any(guess.UK_POSTCODE.search(str(c or "").upper()) or CORPORATE.search(" ".join(str(c or "").split()))
               for c in row or [])


def header_row(rows: list[list[str]]) -> int | None:
    """The first row (of the first 15) that names a holder or manager column and is not a data row."""
    for i, r in enumerate(rows[:15]):
        m = map_columns(r or [])
        if ("holder" in m or "manager" in m) and not looks_like_data(r):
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


# ---------------------------------------------------------------- the source (off by default)
def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def cfg(ctx) -> dict:
    try:
        v = ctx.tunables.get("finder", "licensing", default=None)
    except Exception:                                    # noqa: BLE001
        v = None
    return dict(v) if isinstance(v, Mapping) else {}


def files(ctx) -> list[dict]:
    """The council files a person cleared: [{council, url}] (others in the list are ignored)."""
    out = []
    for f in cfg(ctx).get("files") or []:
        if isinstance(f, Mapping) and f.get("council") and str(f.get("url") or "").lower().startswith("https://"):
            out.append({"council": str(f["council"])[:80], "url": str(f["url"])})
    return out


def enabled(ctx) -> bool:
    v = cfg(ctx).get("enabled")
    return (v is True or str(v).lower() in ("true", "on", "1", "yes")) and bool(files(ctx))


def _key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def load_rows(ctx, council: str, rows: list, today: date | None = None) -> dict:
    """A register's rows -> licensing_companies (companies only). Counts back."""
    ensure_table(ctx)
    comps, st = companies_in(rows)
    stamp = (today or ctx.now().date()).isoformat()
    new = 0
    with ctx.db.transaction():
        for c in comps:
            key = " ".join(name_tokens(c["name"]))
            if not key:
                continue
            if not ctx.db.one("SELECT 1 FROM licensing_companies WHERE council=? AND name_key=? AND role=?",
                              (council, key, c["role"])):
                new += 1
            ctx.db.execute("INSERT INTO licensing_companies(council, name_key, role, name, postcode, first_seen, "
                           "last_seen) VALUES (?,?,?,?,?,?,?) ON CONFLICT(council, name_key, role) DO UPDATE SET "
                           "last_seen=excluded.last_seen, postcode=COALESCE(postcode, excluded.postcode)",
                           (council, key, c["role"], c["name"], c["postcode"], stamp, stamp))
    out = {"council": council, "rows": st.get("rows", 0), "companies": len(comps), "new": new}
    if st.get("no_header"):
        out["error"] = "no holder / manager column found"
    return out


def refresh(ctx, force: bool = False) -> list[dict]:
    """Each cleared file at most every EVERY_DAYS days, loaded only when it changed. Failures are logged."""
    from .rsh import fetch_file, rows_of
    today = ctx.now().date()
    done = []
    work = Path(ctx.settings.data_dir) / "licensing"
    work.mkdir(parents=True, exist_ok=True)
    for f in files(ctx):
        k = _key(f["url"])
        last = ctx.db.kv_get(f"licensing_checked:{k}")
        if not force and last:
            try:
                if (today - date.fromisoformat(last)).days < EVERY_DAYS:
                    continue
            except ValueError:
                pass
        ctx.db.kv_set(f"licensing_checked:{k}", today.isoformat())
        if not ctx.fetcher.allowed(f["url"]):
            ctx.db.log_event("source_error", source=SOURCE, data={"error": "robots.txt disallows", "council":
                                                                  f["council"]})
            continue
        headers = {}
        if ctx.db.kv_get(f"licensing_etag:{k}"):
            headers["If-None-Match"] = ctx.db.kv_get(f"licensing_etag:{k}")
        dest = work / (f"{k}.xlsx" if f["url"].lower().split("?")[0].endswith(".xlsx") else f"{k}.csv")
        res, hdr = fetch_file(ctx.fetcher.client, f["url"], dest, headers)
        if res == "same":
            continue
        if res != "ok":
            ctx.db.log_event("source_error", source=SOURCE, data={"error": res, "council": f["council"]})
            continue
        ctx.db.kv_set(f"licensing_etag:{k}", hdr.get("etag", ""))
        try:
            rows = [r for r in rows_of(dest) if r is not None]
        except Exception as e:                           # noqa: BLE001 - an odd file never stops the others
            ctx.db.log_event("source_error", source=SOURCE, data={"error": f"not readable ({type(e).__name__})",
                                                                  "council": f["council"]})
            continue
        st = load_rows(ctx, f["council"], rows, today)
        ctx.db.log_event("licensing_load", source=SOURCE, data=st)
        done.append(st)
    return done


def _done(ctx, r, result: str, state: str = "done", company_no: str | None = None, firm_id: int | None = None):
    ctx.db.execute("UPDATE licensing_companies SET state=?, result=?, company_no=COALESCE(?, company_no), "
                   "firm_id=COALESCE(?, firm_id), done_at=datetime('now') WHERE council=? AND name_key=? AND role=?",
                   (state, result, company_no, firm_id, r["council"], r["name_key"], r["role"]))


def firm_type_of(role: str) -> str:
    return ("managing agent (council licence register)" if role == "manager"
            else "landlord company (council licence register)")


def discover(ctx, store: Store, max_new: int, budget_s: float = 300.0) -> tuple[list[int], dict]:
    """Bounded by max_new firms and budget_s seconds. Rows stay 'new' when Companies House can't be asked."""
    from ..checker import apis
    from .rsh import _bulk, ch_exact
    ensure_table(ctx)
    t0 = time.monotonic()
    workers = int(ctx.tunables.get("finder", "guess_workers", default=8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "bulk": 0, "ch_matched": 0, "outside_area": 0, "guessed": 0, "added": 0}
    stop = False
    while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = ctx.db.all("SELECT * FROM licensing_companies WHERE state='new' ORDER BY "
                          "CASE role WHEN 'manager' THEN 0 ELSE 1 END, first_seen, name_key LIMIT ?", (BATCH,))
        if not rows:
            break
        todo = []
        for r in rows:
            stats["looked_at"] += 1
            if store.name_blocked(r["name"]):
                _done(ctx, r, "name on the do-not-contact / client / chain list")
                continue
            if store.known_name(r["name"]):
                _done(ctx, r, "already a firm we know (same name)")
                continue
            hit = _bulk(ctx, r["name_key"])
            if hit is not None:
                rec = {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"]}
                stats["bulk"] += 1
            else:
                co = None if stop else ch_exact(ctx, store, r["name"])
                if co is None:                            # no key / allowance used: the rest waits for the next run
                    stop = True
                    continue
                if not co:
                    _done(ctx, r, "no Companies House company with this exact name")
                    continue
                if (co.get("company_status") or "") != "active":
                    _done(ctx, r, f"Companies House: {co.get('company_status') or 'not active'}",
                          company_no=co.get("company_number"))
                    continue
                if (co.get("company_type") or "") not in apis.CORPORATE_TYPES:
                    _done(ctx, r, f"not a corporate body at Companies House ({co.get('company_type')})",
                          company_no=co.get("company_number"))
                    continue
                addr = co.get("address") or {}
                rec = {"name": co.get("title") or r["name"], "no": co.get("company_number"),
                       "postcode": (addr.get("postal_code") or "").upper() or None}
                stats["ch_matched"] += 1
            if area_of(rec["postcode"]) not in guess.OUR_AREAS:
                _done(ctx, r, f"registered office outside our area ({area_of(rec['postcode']) or 'no postcode'})",
                      "out", rec["no"])
                stats["outside_area"] += 1
                continue
            if rec["no"] and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (rec["no"],)):
                _done(ctx, r, "already a firm we know (same company number)", company_no=rec["no"])
                continue
            todo.append((r, rec))
        if not todo:
            continue
        results = guess.guess_many(ctx, [(rec["name"], rec["no"], rec["postcode"]) for _, rec in todo],
                                   workers=workers)
        for (r, rec), g in zip(todo, results):
            if not g.site:
                _done(ctx, r, f"no website found ({g.reason})", company_no=rec["no"])
                continue
            if (g.hints or {}).get("captcha"):
                _done(ctx, r, "website loads a CAPTCHA everywhere", company_no=rec["no"])
                continue
            stats["guessed"] += 1
            kw = f"licensing:{r['council']}"
            kw_id = keywords.ensure(ctx, kw, SOURCE, "core", area_of(rec["postcode"]))
            fid = store.add(name=rec["name"], website=g.site, source=SOURCE, keyword=kw, segment="core",
                            firm_type=firm_type_of(r["role"]), postcode=rec["postcode"], company_no=rec["no"],
                            hints=dict(g.hints or {}),
                            evidence={"proof": g.proof, "how": g.reason, "register": f"{r['council']} licence "
                                                                                     f"register ({r['role']})"})
            if fid:
                ids.append(fid)
                stats["added"] += 1
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
                _done(ctx, r, "added as a firm (checker next)", company_no=rec["no"], firm_id=fid)
            else:
                _done(ctx, r, "website already known / in contact history / duplicate name", company_no=rec["no"])
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM licensing_companies WHERE state='new'", default=0)
    ctx.db.log_event("licensing_run", source=SOURCE, data=stats)
    return ids, stats


def run(ctx, max_new: int = 80) -> dict:
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    try:
        out["loaded"] = refresh(ctx)
    except Exception as e:                               # a failed download never stops the lookups
        ctx.db.log_event("source_error", source=SOURCE, data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["lookups"] = discover(ctx, Store(ctx), max_new)
    return out


def pending(ctx) -> bool:
    if not enabled(ctx):
        return False
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM licensing_companies WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001 - no table yet: the first run loads it
        return True


def report(db) -> str:
    lines = ["Council licence registers (company holders / managers)"]
    try:
        for r in db.all("SELECT council, state, COUNT(*) n FROM licensing_companies GROUP BY council, state "
                        "ORDER BY council"):
            lines.append(f"  {r['council']}: {r['state']} {r['n']}")
        for r in db.all("SELECT result, COUNT(*) n FROM licensing_companies WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 8"):
            lines.append(f"    {r['result']}: {r['n']}")
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source=? GROUP BY status ORDER BY n DESC", (SOURCE,))
        lines.append("  firms added: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
    except Exception:                                    # noqa: BLE001 - table not created yet
        lines.append("  nothing yet")
    return "\n".join(lines)


# ---------------------------------------------------------------- read-only probe
COUNCILS = {
    "Barking and Dagenham": "www.lbbd.gov.uk", "Barnet": "www.barnet.gov.uk", "Bexley": "www.bexley.gov.uk",
    "Brent": "www.brent.gov.uk", "Bromley": "www.bromley.gov.uk", "Camden": "www.camden.gov.uk",
    "City of London": "www.cityoflondon.gov.uk", "Croydon": "www.croydon.gov.uk", "Ealing": "www.ealing.gov.uk",
    "Enfield": "www.enfield.gov.uk", "Greenwich": "www.royalgreenwich.gov.uk", "Hackney": "www.hackney.gov.uk",
    "Hammersmith and Fulham": "www.lbhf.gov.uk", "Haringey": "www.haringey.gov.uk", "Harrow": "www.harrow.gov.uk",
    "Havering": "www.havering.gov.uk", "Hillingdon": "www.hillingdon.gov.uk", "Hounslow": "www.hounslow.gov.uk",
    "Islington": "www.islington.gov.uk", "Kensington and Chelsea": "www.rbkc.gov.uk",
    "Kingston upon Thames": "www.kingston.gov.uk", "Lambeth": "www.lambeth.gov.uk", "Lewisham": "www.lewisham.gov.uk",
    "Merton": "www.merton.gov.uk", "Newham": "www.newham.gov.uk", "Redbridge": "www.redbridge.gov.uk",
    "Richmond upon Thames": "www.richmond.gov.uk", "Southwark": "www.southwark.gov.uk", "Sutton": "www.sutton.gov.uk",
    "Tower Hamlets": "www.towerhamlets.gov.uk", "Waltham Forest": "www.walthamforest.gov.uk",
    "Wandsworth": "www.wandsworth.gov.uk", "Westminster": "www.westminster.gov.uk"}
REG_PAGE = re.compile(r"(?i)licen[cs]")
REG_PAGE2 = re.compile(r"(?i)regist|public|hmo|selective|additional|multiple-occupation")
FILE_LINK = re.compile(r"(?i)\.(csv|xlsx|xls|ods|pdf|json)(?:$|\?)")


USE_LINE = re.compile(r"(?i)marketing|commercial|re-?use|personal (?:data|information)|licen[cs]ed under|"
                      r"open government|copyright|must not|not (?:be )?used|not intended")


def use_lines(html: str) -> list[str]:
    """The page's sentences about marketing / commercial use / re-use / personal data (for a person to read)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript", "nav", "header", "footer"]):
        t.decompose()
    sents = []
    for block in soup.get_text("\n").split("\n"):
        block = " ".join(block.split())
        sents += [x.strip() for x in re.split(r"(?<=[.;:!?])\s+(?=[A-Z(0-9])", block) if x.strip()]
    return list(dict.fromkeys(x for x in sents if USE_LINE.search(x) and len(x) <= 600))


def council_pages(fetcher, out, budget_s: float = 420.0, clock=None, councils: dict | None = None) -> list[dict]:
    """Each borough's licence-register page(s) from its own sitemaps, and the files the best page links."""
    from .directories import sitemap_urls
    clock = clock or time.monotonic
    t0 = clock()
    found_all = []
    for council, host in (councils or COUNCILS).items():
        if clock() - t0 > budget_s:
            out(f"time box reached ({int(budget_s)} s): the rest not read")
            break
        base = f"https://{host}"
        try:
            r = fetcher.client.get(base + "/robots.txt", timeout=20)
            sms = re.findall(r"(?im)^\s*sitemap\s*:\s*(\S+)", r.text) if r.status_code == 200 else []
        except Exception as e:                           # noqa: BLE001
            out(f"{council} ({host}): robots.txt not readable ({type(e).__name__})")
            continue
        todo, read, cands = (sms or [base + "/sitemap.xml"])[:4], 0, []
        while todo and read < 4 and clock() - t0 <= budget_s:
            u = todo.pop(0)
            if not fetcher.allowed(u) or u.endswith(".gz"):
                continue
            pg = fetcher.get(u)
            read += 1
            locs = sitemap_urls(pg.text) if pg.ok else []
            todo += [x for x in locs if re.search(r"(?i)sitemap|\.xml(?:$|\?)", x) and x != u][:6]
            cands += [x for x in locs if REG_PAGE.search(urlparse(x).path) and REG_PAGE2.search(urlparse(x).path)]
        cands = list(dict.fromkeys(cands))
        cands.sort(key=lambda x: (0 if re.search(r"(?i)regist", x) else 1, len(x)))
        out(f"{council} ({host}): sitemaps read {read}; licence-register pages {len(cands)}")
        for c in cands[:5]:
            out(f"    {c[:160]}")
        if not cands or clock() - t0 > budget_s:
            continue
        page = fetcher.get(cands[0]) if fetcher.allowed(cands[0]) else None
        if page is None or not page.ok:
            out(f"    {cands[0][:120]}: not readable" if page is not None else "    DISALLOWED by robots.txt")
            continue
        from bs4 import BeautifulSoup
        from urllib.parse import urljoin
        files_here = []
        for a in BeautifulSoup(page.text, "lxml").find_all("a", href=True):
            fu = urljoin(page.final_url, a["href"])
            if FILE_LINK.search(fu) and fu not in [x for x, _ in files_here]:
                files_here.append((fu, " ".join(a.get_text(" ").split())[:60]))
        out(f"    files linked on {page.final_url[:100]}: {len(files_here)}")
        for fu, t in files_here[:8]:
            out(f"      {t[:50]:50} {fu[:150]}")
        for line in use_lines(page.text)[:5]:
            out(f"    note: {line[:240]}")
        found_all.append({"council": council, "page": page.final_url, "files": [x for x, _ in files_here]})
    return found_all


def _download(fetcher, url: str, dest: Path) -> str:
    from .rsh import fetch_file
    if not fetcher.allowed(url):
        return "robots.txt disallows"
    res, _ = fetch_file(fetcher.client, url, dest)
    return res


def probe(out=print, fetcher=None, db=None, files: int = 6, councils: bool = False) -> int:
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
    if councils:
        out("London boroughs' own sites (sitemaps -> licence-register pages -> files linked):")
        council_pages(fetcher, out)
    out("Verdict: a council's file goes on only after a person has read its licence / terms (a page or note saying "
        "'not intended for marketing' = never).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.licensing",
                                 description="Read-only: council licence-register probe.")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--files", type=int, default=6, help="files of our-area councils to look inside (max 12)")
    ap.add_argument("--councils", action="store_true", help="also each London borough's own site (sitemaps)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    db = RODB(load_settings().db_path)
    if a.probe:
        return probe(db=db, files=min(max(a.files, 0), 12), councils=a.councils)
    print(report(db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
