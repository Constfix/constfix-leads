"""Regulator of Social Housing: the list of registered providers as a firm source (IMP6, 16 Dec; coordinator task).

Housing associations, almshouse charities, housing co-operatives and the other registered providers of social
housing all order repairs, and many are small local landlords (12 housing associations are among Ray's past form
firms). The regulator publishes the full list every month as a spreadsheet:
  https://www.gov.uk/government/publications/registered-providers-of-social-housing
Licence (checked on the page 16 Dec): "All content is available under the Open Government Licence v3.0, except
where otherwise stated" - commercial re-use allowed with attribution: "Contains public sector information licensed
under the Open Government Licence v3.0 (Regulator of Social Housing, list of registered providers)". The loader
refuses a page that no longer shows that licence line (event source_error 'licence line not found').
The list holds organisations only (name, registration number, registration date, designation, corporate form) - the
regulator publishes no addresses or contact details, and no person is in it.

What is kept (table rsh_providers, one row per registration):
  - every provider except local authorities (councils buy through procurement portals - never messaged that way);
  - the corporate form is kept as the regulator gives it. Registered societies (community benefit societies / co-ops),
    companies, charitable companies, CIOs, CICs and LLPs are corporate bodies (PECR corporate subscribers); a plain
    'Charity' is not a body corporate by its form alone (most almshouse charities are trusts) - it goes ahead only if
    Companies House holds it as a corporate body (e.g. Royal Charter), otherwise it stops with that reason.
Area: the regulator gives no address, so the registered office comes from Companies House (our own bulk table first,
then one exact-name search, budgeted like every other finder call). Only providers registered in London + about an
hour (guess.OUR_AREAS, the usual area rule) go on; the rest are marked 'out' with their area.
Website: the normal free finder (guess.py, same proof rules: company number or registered postcode + name on the
site), .org.uk domains first (housing associations use them), then Store.add(source='rsh') and the normal checker
decides (PECR, area, segment, do-not-contact, CAPTCHA). The checker also accepts a provider's own site showing its
regulator registration number next to the regulator's name (checker side: rsh_proof below), with the corporate
form from this list - a plain 'Charity' never counts that way.

Job 'rsh' (find lane, twice a day): the list is fetched at most every `finder.rsh_every_days` (28) days and loaded
only when it changed; lookups then work through the new rows in bounded batches. Switch: tunables finder.rsh.
Switched on 16 Dec after the read-only measure (1,345 providers, ~86 new ones registered in our area); tunables
finder.rsh: false switches it off.
ENH1's yield report (finder.quota) measures it as 'source:rsh' (firms.source).
Read-only:  python -m leadbot.finder.rsh --report            what the source has found so far
            python -m leadbot.finder.rsh --measure [--ch N]  fetch the current list (temp file), nothing stored:
                    providers by designation / form, already in our pipeline or Ray's contact history, in our area
                    (Companies House bulk table, plus up to N exact-name searches spread over the list)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx

from . import guess, keywords
from .store import Store, name_tokens

PAGE_URL = "https://www.gov.uk/government/publications/registered-providers-of-social-housing"
LINK_RE = re.compile(r'href="([^"]+?\.(?:xlsx|csv)(?:\?[^"]*)?)"', re.I)
LICENCE_RE = re.compile(r"Open\s+Government\s+Licence", re.I)
ATTRIBUTION = ("Contains public sector information licensed under the Open Government Licence v3.0 "
               "(Regulator of Social Housing, list of registered providers)")
MAX_BYTES = 25_000_000            # the list is ~100 KB; anything this big is not it
MAX_MEMBER = 60_000_000           # one sheet inside the xlsx, unpacked
EVERY_DAYS = 28                   # the list is published monthly (finder.rsh_every_days)
BATCH = 30                        # rows per website-finder batch
DEFAULT_MINUTES = 6               # per run (finder.rsh_minutes_per_run)
M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# The regulator's corporate forms -> what they are for PECR. None = not a body corporate by its form alone.
FORMS = [
    (r"registered society|industrial and provident|community benefit|co-?operative society|bencom", "registered-society"),
    (r"charitable incorporated", "charitable-incorporated-organisation"),
    (r"community interest", "community-interest-company"),
    (r"limited liability partnership|\bllp\b", "llp"),
    (r"charitable company", "charitable-company"),
    (r"royal charter|incorporated by (?:act|charter)|statutory corporation|body corporate", "royal-charter"),
    (r"\bcompany\b|limited", "company"),
    (r"charit|trust|unincorporated|association", None),
]
LA_RE = re.compile(r"(?i)\b(?:council|london borough|borough of|city of london corporation|county of)\b")
LA_NO = re.compile(r"^\d{2}[A-Z]{2}$")              # local authority registration numbers are ONS codes (45UB)
ALMS = re.compile(r"(?i)\balms-?houses?\b|\bhospital\b|\bcollege\b")
COOP = re.compile(r"(?i)\bco-?op(?:erative)?\b|\bcooperative\b|\bmutual\b")
# generic words of provider names: a looser key to find the same provider under a shortened name in our own lists
SOFT = {"housing", "association", "associations", "trust", "group", "homes", "society", "limited", "ltd", "the",
        "and", "charity", "charities", "almshouse", "almshouses", "co", "op", "operative", "cooperative", "ha", "of",
        "charitable", "foundation", "for", "in", "ltd.", "plc", "cic", "uk"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS rsh_providers (
  reg_no TEXT PRIMARY KEY,         -- the regulator's registration number (L0123, LH4567, 4811 ...)
  name TEXT NOT NULL,
  name_norm TEXT,
  reg_date TEXT,                   -- ISO
  designation TEXT,                -- Non-profit | Profit
  corporate_form TEXT,             -- as the regulator gives it
  first_seen TEXT,
  last_seen TEXT,                  -- ISO date of the last list that held it
  state TEXT NOT NULL DEFAULT 'new',   -- new | done | out (registered outside our area)
  company_no TEXT,
  postcode TEXT,
  area TEXT,
  result TEXT,                     -- what happened (plain words)
  firm_id INTEGER,
  done_at TEXT
);
CREATE INDEX IF NOT EXISTS rsh_providers_state ON rsh_providers(state, last_seen);
CREATE INDEX IF NOT EXISTS rsh_providers_firm ON rsh_providers(firm_id);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def _tun(ctx, key: str, default):
    try:
        return ctx.tunables.get("finder", key, default=default)
    except Exception:                                # noqa: BLE001 - tests / a fresh install
        return default


def enabled(ctx) -> bool:
    """tunables finder.rsh (on since 16 Dec, after the read-only measure; false switches it off)."""
    v = _tun(ctx, "rsh", True)
    return v is not False and str(v).lower() not in ("false", "off", "0", "no")


def norm(name: str | None) -> str:
    """name_tokens with 'Co-operative' / 'Cooperative' / 'Co-op' as one word (the list and Companies House differ)."""
    from ..checker.rules import COOP_RE
    return " ".join(name_tokens(COOP_RE.sub("cooperative", (name or "").lower())))


def corporate_type(form: str | None) -> str | None:
    """'Registered society' -> 'registered-society'; 'Charity' -> None (not a body corporate by its form alone)."""
    f = (form or "").lower()
    for pat, typ in FORMS:
        if re.search(pat, f):
            return typ
    return None


def soft_key(name: str | None) -> str:
    """'Kingston Churches Housing Association (KCHA)' -> 'kingston churches'. Brackets dropped, generic words out."""
    n = re.sub(r"\([^)]*\)", " ", name or "")
    toks = [t for t in norm(n).split() if t not in SOFT]
    return " ".join(toks)


# ---------------------------------------------------------------- reading the file
def _h(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower()).strip("_")


def map_header(fields: list[str]) -> dict[str, int] | None:
    """Column index per field, or None when this row isn't the list's header row."""
    hs = [_h(f) for f in fields]
    out: dict[str, int] = {}

    def pick(key, test):
        for i, h in enumerate(hs):
            if h and test(h) and i not in out.values():
                out[key] = i
                return

    pick("reg_no", lambda h: bool(re.search(r"registration_?(number|no|num)|^reg_?(no|number)$|^rp_?(no|number)$", h)))
    pick("name", lambda h: bool(re.search(r"organi[sz]ation_?name|provider_?name|name_of|^name$|^registered_provider$",
                                          h)))
    pick("reg_date", lambda h: "date" in h and "regist" in h)
    pick("designation", lambda h: "designation" in h or h in ("type", "provider_type", "sector"))
    pick("form", lambda h: ("corporate" in h and "form" in h) or "legal_form" in h or "constitution" in h
         or h == "legal_status")
    return out if "reg_no" in out and "name" in out else None


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xml(zf: zipfile.ZipFile, name: str):
    info = zf.getinfo(name)
    if info.file_size > MAX_MEMBER:
        raise ValueError(f"{name} unpacks too big")
    return ET.fromstring(zf.read(name))


def _xlsx_rows(path: Path):
    """Rows of every sheet of an .xlsx (stdlib only: no openpyxl on the VPS). None between sheets."""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in _xml(zf, "xl/sharedStrings.xml").iter(M + "si"):
                shared.append("".join(t.text or "" for t in si.iter(M + "t")))
        sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        if not sheets:
            raise ValueError("the workbook holds no sheet")
        for s in sheets:
            for row in _xml(zf, s).iter(M + "row"):
                cells: dict[int, str] = {}
                for i, c in enumerate(row.iter(M + "c")):
                    ref = c.get("r")
                    col = _col(ref) if ref else i
                    t, v = c.get("t"), c.find(M + "v")
                    if t == "s":
                        try:
                            val = shared[int(v.text)] if v is not None and v.text else ""
                        except (ValueError, IndexError):
                            val = ""
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(M + "t"))
                    else:
                        val = (v.text or "") if v is not None else ""
                    cells[col] = val
                if cells:
                    yield [cells.get(i, "") for i in range(max(cells) + 1)]
            yield None


def _csv_rows(path: Path):
    with open(path, "rb") as raw:
        yield from csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline=""))


def rows_of(path: Path):
    return _xlsx_rows(path) if zipfile.is_zipfile(path) else _csv_rows(path)


def _day(raw: str) -> str | None:
    s = (raw or "").strip()
    if re.fullmatch(r"\d{4,5}(?:\.\d+)?", s):                # an Excel serial day number
        try:
            return (date(1899, 12, 30) + timedelta(days=int(float(s)))).isoformat()
        except (ValueError, OverflowError):
            return None
    from .ch_bulk import parse_day
    d = parse_day(s[:10] if re.match(r"\d{4}-\d\d-\d\d", s) else s)
    return d.isoformat() if d else None


def _cell(row: list[str], cols: dict[str, int], key: str) -> str:
    i = cols.get(key)
    return " ".join((row[i] if i is not None and i < len(row) else "").split())


def keep(row: list[str], cols: dict[str, int]) -> dict | None:
    """One row of the list -> what we store, or None. Local authorities are dropped."""
    name, reg = _cell(row, cols, "name"), _cell(row, cols, "reg_no").upper()
    if not name or not reg or len(name) > 200:
        return None
    desig, form = _cell(row, cols, "designation"), _cell(row, cols, "form")
    if re.search(r"(?i)local\s+authority", desig) or LA_NO.match(reg) or (LA_RE.search(name) and not form):
        return None
    return {"reg_no": reg[:20], "name": name, "name_norm": norm(name),
            "reg_date": _day(_cell(row, cols, "reg_date")), "designation": desig[:40] or None,
            "corporate_form": form[:80] or None}


def read_list(path: Path) -> tuple[list[dict], dict]:
    """Every kept row of the file + counts. Raises ValueError when no sheet has the list's header."""
    out: list[dict] = []
    seen: set[str] = set()
    stats = {"rows": 0, "local_authorities": 0, "kept": 0}
    cols = None
    for row in rows_of(path):
        if row is None:                                  # next sheet: find its header again
            cols = None
            continue
        if cols is None:
            cols = map_header(row)
            continue
        if not any((c or "").strip() for c in row):
            continue
        stats["rows"] += 1
        rec = keep(row, cols)
        if rec is None:
            if _cell(row, cols, "name"):
                stats["local_authorities"] += 1
            continue
        if rec["reg_no"] in seen:
            continue
        seen.add(rec["reg_no"])
        out.append(rec)
    if not stats["rows"]:
        raise ValueError("not the registered providers list (no sheet with a name + registration number header)")
    stats["kept"] = len(out)
    return out, stats


def load(ctx, path: Path, today: date | None = None) -> dict:
    """Read the file and upsert the kept rows (rsh_providers). Returns counts."""
    ensure_table(ctx)
    stamp = (today or ctx.now().date()).isoformat()
    recs, stats = read_list(path)
    new = 0
    with ctx.db.transaction():
        for r in recs:
            if not ctx.db.one("SELECT 1 FROM rsh_providers WHERE reg_no=?", (r["reg_no"],)):
                new += 1
            ctx.db.execute(
                "INSERT INTO rsh_providers(reg_no, name, name_norm, reg_date, designation, corporate_form, first_seen, "
                "last_seen) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(reg_no) DO UPDATE SET name=excluded.name, "
                "name_norm=excluded.name_norm, reg_date=excluded.reg_date, designation=excluded.designation, "
                "corporate_form=excluded.corporate_form, last_seen=excluded.last_seen",
                (r["reg_no"], r["name"], r["name_norm"], r["reg_date"], r["designation"], r["corporate_form"],
                 stamp, stamp))
    stats["new"] = new
    ctx.db.kv_set("rsh_last_load", json.dumps({"on": stamp, **stats}))
    ctx.db.log_event("rsh_load", source="rsh", data=stats)
    return stats


# ---------------------------------------------------------------- download
def find_link(html: str, base: str = PAGE_URL) -> str | None:
    """The spreadsheet on the publication page (the list, not the guidance attachments)."""
    links = [urljoin(base, h) for h in LINK_RE.findall(html or "")]
    links.sort(key=lambda u: (0 if re.search(r"(?i)list_of_registered_providers|registered[-_]providers", u) else 1,
                              0 if u.lower().split("?")[0].endswith(".xlsx") else 1))
    return links[0] if links else None


def dataset_url(ctx, client=None) -> tuple[str | None, str]:
    """(link to the current list, '' or why not). Tunable finder.rsh_dataset_url overrides the link, never the
    licence check: the page must still show the Open Government Licence line."""
    client = client or ctx.fetcher.client
    try:
        r = client.get(PAGE_URL, timeout=httpx.Timeout(30.0))
    except httpx.HTTPError as e:
        return None, f"publication page: {type(e).__name__}"
    if r.status_code != 200:
        return None, f"publication page: HTTP {r.status_code}"
    if not LICENCE_RE.search(r.text):
        return None, "licence line not found on the publication page (Open Government Licence)"
    fixed = _tun(ctx, "rsh_dataset_url", None) if ctx is not None else None
    url = str(fixed) if fixed else find_link(r.text, str(r.url))
    return (url, "") if url else (None, "no spreadsheet link on the publication page")


def fetch_file(client, url: str, dest: Path, headers: dict | None = None) -> tuple[str, dict]:
    """Stream the file to dest. -> ('ok' | 'same' | why it failed, response headers)."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with client.stream("GET", url, headers=headers or {}, timeout=httpx.Timeout(60.0, read=120.0)) as r:
            if r.status_code == 304:
                return "same", {}
            if r.status_code != 200:
                return f"HTTP {r.status_code}", {}
            size = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        tmp.unlink(missing_ok=True)
                        return "file too big", {}
                    f.write(chunk)
            hdr = {"etag": r.headers.get("etag") or "", "last_modified": r.headers.get("last-modified") or ""}
    except httpx.HTTPError as e:
        tmp.unlink(missing_ok=True)
        return type(e).__name__, {}
    tmp.replace(dest)
    return "ok", hdr


def download(ctx, force: bool = False) -> Path | None:
    """The list, at most every `rsh_every_days` days and only when it changed. None = nothing new / failed (logged)."""
    today = ctx.now().date()
    every = int(_tun(ctx, "rsh_every_days", EVERY_DAYS) or EVERY_DAYS)
    last = ctx.db.kv_get("rsh_checked_on")
    if not force and last:
        try:
            if (today - date.fromisoformat(last)).days < every:
                return None
        except ValueError:
            pass
    url, why = dataset_url(ctx)
    ctx.db.kv_set("rsh_checked_on", today.isoformat())
    if not url:
        ctx.db.log_event("source_error", source="rsh", data={"error": why})
        return None
    headers = {}
    if not force and ctx.db.kv_get("rsh_url") == url:
        if ctx.db.kv_get("rsh_etag"):
            headers["If-None-Match"] = ctx.db.kv_get("rsh_etag")
        if ctx.db.kv_get("rsh_last_modified"):
            headers["If-Modified-Since"] = ctx.db.kv_get("rsh_last_modified")
    work = Path(ctx.settings.data_dir) / "rsh"
    work.mkdir(parents=True, exist_ok=True)
    dest = work / ("providers.xlsx" if url.lower().split("?")[0].endswith(".xlsx") else "providers.csv")
    res, hdr = fetch_file(ctx.fetcher.client, url, dest, headers)
    if res == "same":
        return None
    if res != "ok":
        ctx.db.log_event("source_error", source="rsh", data={"error": res, "url": url})
        return None
    ctx.db.kv_set("rsh_url", url)
    ctx.db.kv_set("rsh_etag", hdr.get("etag", ""))
    ctx.db.kv_set("rsh_last_modified", hdr.get("last_modified", ""))
    return dest


def refresh(ctx, force: bool = False) -> dict | None:
    path = download(ctx, force=force)
    if path is None:
        return None
    try:
        res = load(ctx, path)
    except (ValueError, zipfile.BadZipFile, ET.ParseError, csv.Error, KeyError) as e:
        ctx.db.log_event("source_error", source="rsh", data={"error": type(e).__name__, "msg": str(e)[:200]})
        return None
    path.unlink(missing_ok=True)
    return res


# ---------------------------------------------------------------- linking + website finding
def _done(ctx, reg: str, result: str, state: str = "done", company_no: str | None = None,
          postcode: str | None = None, area: str | None = None, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE rsh_providers SET state=?, result=?, company_no=COALESCE(?, company_no), "
                   "postcode=COALESCE(?, postcode), area=COALESCE(?, area), firm_id=COALESCE(?, firm_id), "
                   "done_at=datetime('now') WHERE reg_no=?", (state, result, company_no, postcode, area, firm_id, reg))


# Companies House types that fit the regulator's corporate form (live 16 Dec: 'Citizen Housing Group Limited', a
# registered society on the list, matched the LLP 'CITIZEN HOUSING GROUP LLP' by name - another body).
FORM_CH_TYPES = {
    "registered-society": {"registered-society-non-jurisdictional", "industrial-and-provident-society"},
    "charitable-incorporated-organisation": {"charitable-incorporated-organisation",
                                             "scottish-charitable-incorporated-organisation"},
    "llp": {"llp"},
    "royal-charter": {"royal-charter"},
}
COMPANY_TYPES = {"ltd", "plc", "private-limited-guarant-nsc", "private-limited-guarant-nsc-limited-exemption",
                 "private-limited-shares-section-30-exemption", "private-unlimited", "private-unlimited-nsc",
                 "community-interest-company", "old-public-company"}


def fits(form: str | None, ch_type: str | None) -> bool:
    """Does a Companies House record's type fit the regulator's corporate form? Unknown form: anything does."""
    typ = corporate_type(form)
    if typ is None or not form:
        return True
    want = FORM_CH_TYPES.get(typ, COMPANY_TYPES)
    return (ch_type or "") in want


def pick_record(items: list[dict], name: str, form: str | None = None) -> dict:
    """The Companies House search item with exactly this name (legal suffix aside) and a type that fits the
    regulator's corporate form, active ones first. {} = none."""
    want = norm(name)
    hits = [it for it in items or [] if want and norm(it.get("title") or it.get("company_name") or "") == want
            and fits(form, it.get("company_type"))]
    hits.sort(key=lambda it: 0 if (it.get("company_status") or "") == "active" else 1)
    return hits[0] if hits else {}


def ch_exact(ctx, store: Store, name: str, form: str | None = None) -> dict | None:
    """None = stop using Companies House this run (no key / budget / limits); {} = no exact match."""
    if not getattr(ctx.settings, "companies_house_key", None):
        return None
    from . import companies_house as chm
    data = chm._get(ctx, store, "/search/companies", {"q": name, "items_per_page": 10})
    if data is None:
        return None
    return pick_record((data or {}).get("items") or [], name, form)


def area_of(postcode: str | None) -> str | None:
    m = re.match(r"^\s*([A-Z]{1,2})\d", (postcode or "").upper())
    return m.group(1) if m else None


def firm_type_of(name: str, form: str | None) -> str:
    if ALMS.search(name or ""):
        return "almshouse"
    if COOP.search(name or "") or COOP.search(form or ""):
        return "housing co-op"
    return "housing association"


def queue(ctx, n: int) -> list:
    latest = ctx.db.scalar("SELECT MAX(last_seen) FROM rsh_providers", default=None)
    if not latest:
        return []
    return ctx.db.all("SELECT * FROM rsh_providers WHERE state='new' AND last_seen=? ORDER BY "
                      "CASE WHEN designation LIKE 'Non%' THEN 0 ELSE 1 END, reg_date DESC, reg_no LIMIT ?",
                      (latest, n))


def _bulk(ctx, name_norm: str):
    try:
        return ctx.db.one("SELECT * FROM ch_bulk WHERE name_norm=? AND sic!='98000' LIMIT 1", (name_norm,))
    except Exception:                                    # no ch_bulk table (tests, a fresh install)
        return None


def _org_first(name: str) -> list[str]:
    """Housing associations mostly use .org.uk, often without 'housing association' / 'trust' (peabody.org.uk) or as
    initials (gcha.org.uk): those first, then the finder's usual list. Same proof rules for every domain."""
    doms = guess.candidates(name)
    clean = re.sub(r"\([^)]*\)", " ", guess.LEGAL.sub(" ", name or "")).replace("&", " and ")
    toks = [t for t in name_tokens(clean) if t not in ("and", "the", "of")]
    soft = "".join(t for t in toks if t not in SOFT)
    labels = []
    for lab in [soft, "".join(toks)] + [d.split(".")[0] for d in doms]:
        if lab and len(lab) >= 4 and lab not in labels:
            labels.append(lab)
    first = [lab + ".org.uk" for lab in labels[:3]]
    if soft and len(soft) >= 5:
        first += [soft + ".co.uk", soft + ".com"]
    initials = "".join(t[0] for t in toks if t)
    if 3 <= len(initials) <= 6 and len(toks) >= 3:
        first.append(initials + ".org.uk")
    out: list[str] = []
    for d in first + doms:
        if d not in out:
            out.append(d)
    return out[:15]


def discover(ctx, store: Store, max_new: int, budget_s: float | None = None) -> tuple[list[int], dict]:
    """Bounded by max_new firms added and budget_s seconds. Rows stay 'new' when Companies House can't be asked."""
    from ..checker import apis
    ensure_table(ctx)
    t0 = time.monotonic()
    if budget_s is None:
        budget_s = 60 * float(_tun(ctx, "rsh_minutes_per_run", DEFAULT_MINUTES) or DEFAULT_MINUTES)
    workers = int(_tun(ctx, "guess_workers", 8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "ch_matched": 0, "no_ch_match": 0, "outside_area": 0, "guessed": 0, "added": 0}
    stop = False
    while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = queue(ctx, BATCH)
        if not rows:
            break
        todo = []
        for r in rows:
            stats["looked_at"] += 1
            if store.name_blocked(r["name"]):
                _done(ctx, r["reg_no"], "name on the do-not-contact / client / chain list")
                continue
            if store.known_name(r["name"]):
                _done(ctx, r["reg_no"], "already a firm we know (same name)")
                continue
            hit = _bulk(ctx, " ".join(name_tokens(r["name"])))            # the bulk table's own name key
            if hit is not None:
                rec = {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"],
                       "town": hit["post_town"], "type": "bulk"}
            else:
                co = None if stop else ch_exact(ctx, store, r["name"], r["corporate_form"])
                if co is None:                            # no key / allowance used: try again next run (the rest
                    stop = True                           # of the batch still gets the cheap checks)
                    continue
                if not co:
                    why = ("charity with no Companies House record: not shown to be a corporate body (PECR)"
                           if corporate_type(r["corporate_form"]) is None else
                           "no Companies House record with this exact name (registered address unknown)")
                    _done(ctx, r["reg_no"], why)
                    stats["no_ch_match"] += 1
                    continue
                no = (co.get("company_number") or "").strip().upper()
                live = (co.get("company_status") or "active") == "active"
                if not live and corporate_type(r["corporate_form"]) is None:
                    _done(ctx, r["reg_no"], f"Companies House: {co.get('company_status')}", company_no=no)
                    continue
                if not live:
                    # The regulator lists it today as a society / company / CIO, Companies House only has an old
                    # record (converted / amalgamated / closed under this name, measure 16 Dec: 36 of 200): its
                    # registered office still places it; its number is never used as proof (the checker decides).
                    stats["old_ch_record"] = stats.get("old_ch_record", 0) + 1
                    no = None
                elif (co.get("company_type") or "") not in apis.CORPORATE_TYPES:
                    _done(ctx, r["reg_no"], f"not a corporate body at Companies House ({co.get('company_type')})",
                          company_no=no)
                    continue
                addr = co.get("address") or {}
                rec = {"name": co.get("title") or r["name"], "no": no,
                       "postcode": (addr.get("postal_code") or "").upper() or None,
                       "town": addr.get("locality"), "type": co.get("company_type")}
                stats["ch_matched"] += 1
            area = area_of(rec["postcode"])
            if not rec["postcode"]:
                area = None                               # Companies House shows no address (some societies): the
                stats["no_address"] = stats.get("no_address", 0) + 1    # checker's area rule decides from the site
            elif area not in guess.OUR_AREAS:
                _done(ctx, r["reg_no"], f"registered office outside our area ({area or 'no postcode'})", "out",
                      rec["no"], rec["postcode"] or None, area)
                stats["outside_area"] += 1
                continue
            if rec["no"] and ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (rec["no"],)):
                _done(ctx, r["reg_no"], "already a firm we know (same company number)", company_no=rec["no"],
                      postcode=rec["postcode"], area=area)
                continue
            todo.append((r, rec, area))
        if not todo:
            continue
        results = _guess(ctx, [(rec["name"], rec["no"], rec["postcode"]) for _, rec, _ in todo], workers)
        for (r, rec, area), g in zip(todo, results):
            if not g.site:
                _done(ctx, r["reg_no"], f"no website found ({g.reason})", company_no=rec["no"],
                      postcode=rec["postcode"], area=area)
                continue
            if (g.hints or {}).get("captcha"):
                _done(ctx, r["reg_no"], "website loads a CAPTCHA everywhere", company_no=rec["no"],
                      postcode=rec["postcode"], area=area)
                continue
            if area is None:
                # Companies House shows no address for societies / CIOs (live 16 Dec: all 77): their own home page
                # must show a postcode of ours, else most are national / out-of-area (first run: 5 of 5 rejected)
                ours = [a for a in (g.hints or {}).get("areas") or [] if a in guess.OUR_AREAS]
                if not ours:
                    _done(ctx, r["reg_no"], "registered office unknown (society / CIO) and its website shows no "
                                            "postcode of ours", "out", company_no=rec["no"])
                    stats["no_address_out"] = stats.get("no_address_out", 0) + 1
                    continue
                area = ours[0]
            stats["guessed"] += 1
            kw = f"rsh:{area or 'unknown'}"
            kw_id = keywords.ensure(ctx, kw, "rsh", "core", area)
            fid = store.add(name=r["name"], website=g.site, source="rsh", keyword=kw, segment="core",
                            firm_type=firm_type_of(r["name"], r["corporate_form"]), area=rec.get("town"),
                            postcode=rec["postcode"], company_no=rec["no"], hints=dict(g.hints or {}),
                            evidence={"proof": g.proof, "how": g.reason, "rsh_no": r["reg_no"],
                                      "rsh_form": r["corporate_form"], "rsh_designation": r["designation"]})
            if fid:
                ids.append(fid)
                stats["added"] += 1
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
                _done(ctx, r["reg_no"], "added as a firm (checker next)", company_no=rec["no"],
                      postcode=rec["postcode"], area=area, firm_id=fid)
            else:
                _done(ctx, r["reg_no"], "website already known / in contact history / duplicate name",
                      company_no=rec["no"], postcode=rec["postcode"], area=area)
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM rsh_providers WHERE state='new'", default=0)
    ctx.db.log_event("rsh_run", source="rsh", data=stats)
    return ids, stats


def _guess(ctx, items: list[tuple], workers: int):
    """guess.guess_many with .org.uk domains tried first (same proof rules)."""
    return guess.guess_many(ctx, items, workers=workers, candidates_for=_org_first)


def pending(ctx) -> bool:
    """Switched on and the list never loaded yet, or providers still waiting for a lookup (job 'rsh' runs every 2 h
    then, not 12)."""
    if not enabled(ctx):
        return False
    if not ctx.db.kv_get("rsh_last_load"):
        return True
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM rsh_providers WHERE state='new'", default=0))
    except Exception:                                    # noqa: BLE001
        return False


def run(ctx, max_new: int = 120) -> dict:
    """The job: refresh the list (at most every rsh_every_days, only when changed), then a bounded lookup batch."""
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    ensure_table(ctx)
    try:
        out["load"] = refresh(ctx)
    except Exception as e:                               # a failed download never stops the lookups
        ctx.db.log_event("source_error", source="rsh", data={"error": type(e).__name__, "msg": str(e)[:200]})
    _, out["lookups"] = discover(ctx, Store(ctx), max_new)
    return out


# ---------------------------------------------------------------- the checker's side
RSH_CONTEXT = re.compile(r"(?i)regulator\s+of\s+social\s+housing|social\s+housing\s+regulator|homes\s+england|"
                         r"housing\s+corporation|homes\s+and\s+communit(?:y|ies)\s+agency|registered\s+(?:social\s+)?"
                         r"(?:housing\s+)?provider|registered\s+social\s+landlord|\brsh\b|\brsl\b|\bhca\b")
BARE_GAP = re.compile(r"(?i)[\s,:;.()#\-]*(?:(?:registration|registered|reg)\.?\s*)?(?:(?:no|number|num)\.?)?"
                      r"[\s:;.#\-]*")
RSH_NO = re.compile(r"(?i)(?<![a-z0-9])((?:lh|sl|[lcah])\s?\d{3,4}|\d{4})(?![a-z0-9])")


def _table(db) -> bool:
    try:
        return db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rsh_providers'") is not None
    except Exception:                                    # noqa: BLE001
        return False


def numbers_on(text: str) -> list[tuple[str, str]]:
    """Regulator registration numbers written next to the regulator's name ('Registered with the Regulator of Social
    Housing, number L4567', 'Registered Provider No. 4811') -> [(number, the words around it)]."""
    out: list[tuple[str, str]] = []
    for m in RSH_CONTEXT.finditer(text or ""):
        a, b = max(0, m.start() - 40), m.end() + 100
        for n in RSH_NO.finditer(text[a:b]):
            no = re.sub(r"\s", "", n.group(1)).upper()
            if no.isdigit() and not (a + n.start() >= m.end() and BARE_GAP.fullmatch(text[m.end():a + n.start()])):
                continue                                 # a bare 4-digit number only as 'Provider No. 4811' (not a year)
            if no not in [o[0] for o in out]:
                out.append((no, " ".join(text[a:b].split())[:200]))
    return out


def _named(row, firm, text_words: str) -> bool:
    """The provider is this firm: same name, or every distinctive word of the provider's name on the site."""
    if firm["name"] and (norm(re.sub(r"\([^)]*\)", " ", firm["name"])) == row["name_norm"]
                         or (soft_key(firm["name"]) and soft_key(firm["name"]) == soft_key(row["name"]))):
        return True
    words = [w for w in soft_key(row["name"]).split() if len(w) >= 3]
    return bool(words) and all(f" {w} " in text_words for w in words)


def rsh_proof(ctx, firm, site) -> dict | None:
    """check._corporate: the site shows a regulator registration number next to the regulator's name, the list holds
    that number for a provider with this firm's name (or the firm came from the list), and the regulator's corporate
    form is a body corporate (registered society, company, charitable company, CIO ...) -> corporate. A plain
    'Charity' never counts this way (the usual checks decide). Nothing here without the list loaded (job 'rsh')."""
    if not _table(ctx.db):
        return None
    text = " ".join((site.text or "", getattr(site, "scan", "") or ""))
    found = numbers_on(text)
    if not found:
        return None
    words = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("&", " and ")).split()) + " "
    for no, quote in found:
        row = ctx.db.one("SELECT * FROM rsh_providers WHERE reg_no=?", (no,))
        if row is None:
            continue
        if row["firm_id"] != firm["id"] and not _named(row, firm, words):
            continue                                     # another provider's number (a partner, a client)
        typ = corporate_type(row["corporate_form"])
        if typ is None:
            return None
        return {"company_type": typ, "company_status": "active", "strong": True,
                "evidence": {"register": "Regulator of Social Housing list of registered providers", "rsh_no": no,
                             "provider": row["name"], "corporate_form": row["corporate_form"], "quote": quote}}
    return None


# ---------------------------------------------------------------- read-only report + measurement
def report(db) -> str:
    lines = ["Regulator of Social Housing - registered providers (not local authorities; registered in our area)"]
    try:
        last = json.loads(db.kv_get("rsh_last_load") or "{}")
    except Exception:
        last = {}
    lines.append(f"Last load: {last.get('on')}: {last.get('rows', 0):,} rows, {last.get('local_authorities', 0)} local "
                 f"authorities left out, {last.get('kept', 0):,} kept, {last.get('new', 0):,} new" if last
                 else "Last load: none yet (job 'rsh' fetches it)")
    lines.append(f"File: {db.kv_get('rsh_url') or 'not fetched yet'}")
    try:
        by = db.all("SELECT state, COUNT(*) n FROM rsh_providers GROUP BY state")
        lines.append("Providers: " + (" · ".join(f"{r['state']} {r['n']}" for r in by) or "none"))
        for r in db.all("SELECT result, COUNT(*) n FROM rsh_providers WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 10"):
            lines.append(f"  {r['result']}: {r['n']}")
    except Exception:                                    # noqa: BLE001 - table not created yet
        lines.append("Providers: none yet")
    try:
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source='rsh' GROUP BY status ORDER BY n DESC")
        lines.append("Firms added from the list: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
        for r in db.all("SELECT reject_reason, COUNT(*) n FROM firms WHERE source='rsh' AND status='rejected' "
                        "GROUP BY reject_reason ORDER BY n DESC LIMIT 5"):
            lines.append(f"  rejected: {r['reject_reason']} ({r['n']})")
        sent = db.scalar("SELECT COUNT(DISTINCT m.firm_id) FROM messages m JOIN firms f ON f.id=m.firm_id "
                         "WHERE f.source='rsh' AND m.channel='form' AND m.status='sent'", default=0)
        lines.append(f"  forms sent to them: {sent}")
    except Exception:                                    # noqa: BLE001
        pass
    return "\n".join(lines)


def ours(db) -> dict:
    """Names we already hold: {'firms': {key: (status, source)}, 'history': set(keys), 'suppressed': set(keys)} for
    the exact normalised name and the looser key (generic words / brackets dropped)."""
    firms: dict[str, tuple[str, str, str]] = {}
    for r in db.all("SELECT name, status, source, reject_reason FROM firms"):
        for k in {norm(re.sub(r"\([^)]*\)", " ", r["name"] or "")), soft_key(r["name"])}:
            if k and k not in firms:
                firms[k] = (r["status"] or "", r["source"] or "", (r["reject_reason"] or "")[:40])
    hist: set[str] = set()
    for r in db.all("SELECT firm_name FROM contact_history WHERE firm_name IS NOT NULL"):
        hist |= {k for k in (norm(re.sub(r"\([^)]*\)", " ", r["firm_name"])), soft_key(r["firm_name"]))
                 if k}
    sup: set[str] = set()
    try:
        for r in db.all("SELECT value FROM suppression WHERE kind='name'"):
            sup |= {k for k in (norm(r["value"]), soft_key(r["value"])) if k}
    except Exception:                                    # noqa: BLE001
        pass
    return {"firms": firms, "history": hist, "suppressed": sup}


def _match(rec: dict, held: dict) -> tuple[str | None, tuple | None]:
    """('exact'|'loose'|None, (status, source)) for a provider against our firms."""
    exact, loose = rec["name_norm"], soft_key(rec["name"])
    if exact in held["firms"]:
        return "exact", held["firms"][exact]
    if loose and len(loose) >= 6 and loose in held["firms"]:
        return "loose", held["firms"][loose]
    return None, None


def measure(ctx, db, recs: list[dict], stats: dict, ch: int = 0, pause_s: float = 1.1, out=print) -> dict:
    """Counts for the coordinator (nothing stored). ch: exact-name Companies House searches, spread over the
    providers not found in our bulk table, to estimate how many are registered in our area."""
    from collections import Counter
    held = ours(db)
    res: dict = {"list": stats}
    res["designation"] = dict(Counter(r["designation"] or "-" for r in recs).most_common())
    res["form"] = dict(Counter(r["corporate_form"] or "-" for r in recs).most_common())
    res["corporate_by_form"] = sum(1 for r in recs if corporate_type(r["corporate_form"]))
    in_firms = Counter()
    pecr: list[str] = []
    statuses = Counter()
    hist = sup = 0
    fresh = []
    for r in recs:
        how, st = _match(r, held)
        keys = {r["name_norm"], soft_key(r["name"])} - {""}
        if how:
            in_firms[how] += 1
            statuses[f"{st[1] or '-'}:{st[0] or '-'}"] += 1
            if st[2].startswith("not confirmed corporate"):
                pecr.append(f"{r['name']} [{r['reg_no']}, {r['corporate_form'] or '-'}]")
        if keys & held["history"]:
            hist += 1
        if keys & held["suppressed"]:
            sup += 1
        if not how and not (keys & held["history"]) and not (keys & held["suppressed"]):
            fresh.append(r)
    res["already_in_firms"] = dict(in_firms)
    res["their_status"] = dict(statuses.most_common(12))
    res["rejected_not_confirmed_corporate"] = len(pecr)
    res["examples_pecr_rejected"] = pecr[:40]
    res["in_contact_history"] = hist
    res["do_not_contact_names"] = sup
    res["new_to_us"] = len(fresh)
    # area: our Companies House bulk table first (no network), then a spread sample of exact-name searches
    area = Counter()
    rest = []
    for r in fresh:
        hit = None
        try:
            hit = db.one("SELECT postcode FROM ch_bulk WHERE name_norm=? LIMIT 1", (" ".join(name_tokens(r["name"])),))
        except Exception:                                # noqa: BLE001
            pass
        if hit is not None:
            area["in_area (bulk table)" if area_of(hit["postcode"]) in guess.OUR_AREAS else "outside (bulk table)"] += 1
        else:
            rest.append(r)
    sample = []
    if ch and rest and getattr(ctx.settings, "companies_house_key", None):
        step = max(1, len(rest) // ch)
        sample = rest[::step][:ch]
    names_in: list[str] = []
    kinds = Counter()
    asked = 0
    for r in sample:
        try:
            resp = ctx.fetcher.client.get("https://api.company-information.service.gov.uk/search/companies",
                                          params={"q": r["name"], "items_per_page": 10},
                                          auth=(ctx.settings.companies_house_key, ""), timeout=httpx.Timeout(20.0))
        except httpx.HTTPError as e:
            area[f"search error {type(e).__name__}"] += 1
            break
        asked += 1
        if resp.status_code != 200:
            area[f"search HTTP {resp.status_code}"] += 1
            break
        co = pick_record(resp.json().get("items") or [], r["name"], r["corporate_form"])
        if co:
            kinds[f"{co.get('company_type')}/{co.get('company_status')}/"
                  f"{'address' if (co.get('address') or {}).get('postal_code') else 'NO address'}"] += 1
        if not co:
            area["no exact CH match" + (" (charity form)" if corporate_type(r["corporate_form"]) is None else "")] += 1
        elif co.get("company_status") != "active":
            a = area_of((co.get("address") or {}).get("postal_code"))
            area["old CH record (not active), " + ("in_area" if a in guess.OUR_AREAS else "outside")] += 1
            if a in guess.OUR_AREAS:
                names_in.append(f"{r['name']} [{r['reg_no']}, {r['corporate_form'] or '-'}, {a}, old CH record "
                                f"{co.get('company_type')}/{co.get('company_status')}]")
        elif not (co.get("address") or {}).get("postal_code"):
            area["CH record without an address (checker's area rule decides)"] += 1
        else:
            a = area_of((co.get("address") or {}).get("postal_code"))
            if a in guess.OUR_AREAS:
                area["in_area (CH search)"] += 1
                names_in.append(f"{r['name']} [{r['reg_no']}, {r['corporate_form'] or '-'}, {a}, "
                                f"{co.get('company_type')}]")
            else:
                area["outside (CH search)"] += 1
        time.sleep(pause_s)
    res["area"] = dict(area)
    res["ch_record_kinds"] = dict(kinds.most_common(12))
    res["ch_searched"] = asked
    res["not_searched"] = len(rest) - asked
    if asked:
        ins = area.get("in_area (CH search)", 0) + area.get("old CH record (not active), in_area", 0)
        res["estimate_in_area_new"] = round(area.get("in_area (bulk table)", 0) + ins / asked * len(rest))
    res["examples_in_area"] = names_in[:40]
    return res


def _measure_main(ch: int) -> int:
    from ..audit import RODB
    from ..context import build_context
    ctx = build_context()
    url, why = dataset_url(None, ctx.fetcher.client)
    print(f"Publication page: {PAGE_URL}")
    if not url:
        print(f"Not measured: {why}")
        return 1
    print(f"Licence: Open Government Licence line found on the page. File: {url}")
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d) / ("list.xlsx" if url.lower().split("?")[0].endswith(".xlsx") else "list.csv")
        res, _ = fetch_file(ctx.fetcher.client, url, dest)
        if res != "ok":
            print(f"Not measured: download {res}")
            return 1
        recs, stats = read_list(dest)
    out = measure(ctx, RODB(ctx.settings.db_path), recs, stats, ch=ch)
    for k, v in out.items():
        if k in ("examples_in_area", "examples_pecr_rejected"):
            print("examples in our area (new to us):" if k == "examples_in_area" else
                  "providers we rejected 'not confirmed corporate' (corporate form from the list):")
            for line in v:
                print("  " + line)
        else:
            print(f"{k}: {json.dumps(v, default=str)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.rsh",
                                 description="Read-only: the registered providers source.")
    ap.add_argument("--report", action="store_true", help="what the source found so far (the default)")
    ap.add_argument("--measure", action="store_true", help="fetch the current list to a temp file and count")
    ap.add_argument("--ch", type=int, default=0, help="with --measure: up to N exact-name Companies House searches")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    if a.measure:
        return _measure_main(max(0, min(a.ch, 250)))
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
