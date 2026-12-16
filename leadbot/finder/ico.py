"""ICO register of data protection fee payers as a firm source (agent 6, idea #8 in docs/IDEAS_ROUND3.md).

Every organisation that handles personal data pays the ICO a fee, so every letting / managing agent should be on the
register. The ICO publishes the register as a free dataset, updated daily:
  https://ico.org.uk/about-the-ico/what-we-do/register-of-fee-payers/download-the-register/
Terms (checked 16 Dec): "made available under the terms of the ICO's copyright and re-use statement"; the dataset is
re-usable under the Open Government Licence, but "the licence does not apply to personal data in the dataset".
OGL v3 allows commercial re-use with attribution. So we keep COMPANIES ONLY and never read personal data:
- a row is kept only when the organisation name ends in a corporate suffix (Ltd, Limited, LLP, PLC, CIC); sole
  traders and individuals (no suffix) are dropped while reading and never written anywhere;
- only these columns are read: registration reference, organisation name, organisation postcode, payment tier,
  registration start date, trading names, public-authority flag. Contact / DPO / person columns are never mapped;
- the postcode area must be ours (London + about an hour, guess.OUR_AREAS) and a property word must be in the name or a
  trading name (lettings, block / property / estate management, managing agents, leasehold, estates ...), and the
  name must pass the same rules as the Companies House bulk file (guess.relevance: no landlord vehicles, residents'
  companies, trades);
- public authorities are dropped.
Attribution: "Contains public sector information licensed under the Open Government Licence v3.0 (ICO register of
fee payers)" (docs/DIRECTORY_CONFIGS.md).

Flow (job "ico", find lane, every 6 hours; the register itself is downloaded at most once a day, and only when the
ICO's file changed):
1. download + parse -> table ico_orgs (one row per kept registration; state new | done);
2. each new row, best first (registered with the ICO in the last 30 days, then tier 2/3, then strong names):
   - its company in our own Companies House bulk table (ch_bulk, same normalised name): if that row is still waiting
     for the website finder it is moved up the queue (no extra work); if it was looked up and no site found, the
     ICO trading names give the finder new domains to try;
   - otherwise an exact-name Companies House search (budgeted like every other finder call): active companies only;
   - the free website finder (guess.py, same proof rules) -> Store.add(source='ico'), then the normal checker (PECR,
     area, segment, do-not-contact, CAPTCHA) decides like for any other firm.
Switch: tunables finder.ico (default on). Read-only report:  python -m leadbot.finder.ico --report
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin

import httpx

from . import guess, keywords
from .store import Store, name_tokens

PAGE_URL = "https://ico.org.uk/about-the-ico/what-we-do/register-of-fee-payers/download-the-register/"
LINK_RE = re.compile(r'href="([^"]+?\.(?:zip|csv)(?:\?[^"]*)?)"', re.I)
MAX_BYTES = 1_500_000_000          # the whole register (> 1 million rows); a bigger file is not the register
FRESH_DAYS = 30                    # registered with the ICO this recently: a new business, first in line
BUMP = 3                           # ch_bulk queue score added when the ICO confirms a firm is trading
BATCH = 40                         # rows per website-finder batch
DEFAULT_MINUTES = 8                # per run (finder.ico_minutes_per_run); the find lane is free again quickly
BACKLOG_MINUTES = 20               # LEAD3 (R1 F3): per run while register rows wait (finder.ico_minutes_backlog)
BACKLOG_CH_REQUESTS = 900          # LEAD3 (R1 F3): Companies House searches per run while rows wait

SUFFIX = re.compile(r"(?i)\b(?:limited|ltd|llp|l\.l\.p|plc|p\.l\.c|cic|c\.i\.c)\.?\s*\)?\s*$")
PROPERTY = re.compile(
    r"(?i)\b(lettings?|letting agents?|lets|block management|property management|estate management|"
    r"building management|managing agents?|residential management|leasehold|estates|property services|"
    r"residential lettings)\b")
BLOCK = re.compile(r"(?i)\b(block management|managing agents?|leasehold|residential management|estate management|"
                   r"building management)\b")
LETTING = re.compile(r"(?i)\b(lettings?|letting agents?|lets)\b")
# header words that belong to a person (DPO / contact): never mapped
PERSON = re.compile(r"dpo|person|contact|first_?name|last_?name|surname|forename|title|e_?mail|phone|telephone")
CORP_TYPES = {"ltd", "llp", "plc", "private-limited-guarant-nsc", "private-limited-guarant-nsc-limited-exemption",
              "private-limited-shares-section-30-exemption", "private-unlimited", "private-unlimited-nsc",
              "limited-partnership"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ico_orgs (
  ref TEXT PRIMARY KEY,            -- ICO registration reference (ZA123456)
  name TEXT NOT NULL,              -- organisation (company) name as registered with the ICO
  name_norm TEXT,
  trading_names TEXT,              -- json list (business names only, corporate rows only)
  postcode TEXT,
  area TEXT,
  tier TEXT,
  start_date TEXT,                 -- ISO
  first_seen TEXT,
  last_seen TEXT,                  -- ISO date of the last register load that listed it
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  company_no TEXT,
  result TEXT,                     -- what happened (plain words)
  firm_id INTEGER,
  done_at TEXT
);
CREATE INDEX IF NOT EXISTS ico_orgs_state ON ico_orgs(state, last_seen);
CREATE INDEX IF NOT EXISTS ico_orgs_norm ON ico_orgs(name_norm);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def enabled(ctx) -> bool:
    try:
        v = ctx.tunables.get("finder", "ico", default=True)
    except Exception:
        v = True
    return v is not False and str(v).lower() not in ("false", "off", "0", "no")


# ---------------------------------------------------------------- reading the file
def _h(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower()).strip("_")


def map_header(fields: list[str]) -> dict[str, int]:
    """Column index for each field we read. Person / contact columns are never mapped. Raises ValueError when the
    file doesn't look like the register (no reference, name or postcode column)."""
    hs = [_h(f) for f in fields]
    out: dict[str, int] = {}

    def pick(key, test, prefer=None):
        cands = [i for i, h in enumerate(hs) if test(h) and not PERSON.search(h)]
        if prefer:
            cands = sorted(cands, key=lambda i: 0 if prefer(hs[i]) else 1)
        if cands:
            out[key] = cands[0]

    org = lambda h: "organi" in h                                                           # noqa: E731
    pick("ref", lambda h: bool(re.search(r"registration_?(number|reference|no)$|^reference$|^ref(_no|_number)?$|"
                                         r"^registration$", h)))
    pick("name", lambda h: bool(re.search(r"organi[sz]ation_?name|name_of_organi|data_controller(_name)?$|^name$|"
                                          r"^organi[sz]ation$", h)) and "trading" not in h)
    pick("postcode", lambda h: "postcode" in h or "post_code" in h, prefer=org)
    pick("tier", lambda h: "tier" in h)
    pick("start", lambda h: ("start" in h and "date" in h) or h in ("date_registered", "registration_date",
                                                                    "date_of_registration"))
    pick("trading", lambda h: "trading" in h)
    pick("public", lambda h: "public_authority" in h)
    missing = [k for k in ("ref", "name", "postcode") if k not in out]
    if missing:
        raise ValueError(f"not the ICO register layout (no {', '.join(missing)} column)")
    return out


def _cell(row: list[str], cols: dict[str, int], key: str) -> str:
    i = cols.get(key)
    return (row[i] if i is not None and i < len(row) else "").strip()


def _trading(raw: str) -> list[str]:
    parts = [p.strip(" .") for p in re.split(r"[;|\n]|,\s(?=[A-Z0-9])", raw or "") if p.strip(" .")]
    return [p for p in parts if 3 <= len(p) <= 120][:6]


def area_of(postcode: str | None) -> str | None:
    m = re.match(r"^\s*([A-Z]{1,2})\d", (postcode or "").upper())
    return m.group(1) if m else None


def keep(row: list[str], cols: dict[str, int], today: date | None = None) -> dict | None:
    """One register row -> what we store, or None (dropped without being written). Cheap checks first."""
    name = " ".join(_cell(row, cols, "name").split())
    if not name or not SUFFIX.search(name):
        return None                                  # sole traders / individuals / clubs: never kept
    if _cell(row, cols, "public").lower() in ("y", "yes", "true", "1"):
        return None
    postcode = _cell(row, cols, "postcode").upper()
    area = area_of(postcode)
    if area not in guess.OUR_AREAS:
        return None
    trading = [t for t in _trading(_cell(row, cols, "trading")) if t.lower() != name.lower()]
    word_in = name if PROPERTY.search(name) else next((t for t in trading if PROPERTY.search(t)), None)
    if not word_in or not guess.relevance(word_in)[0]:
        return None                                  # no property word, or a landlord vehicle / trade / RMC name
    if word_in is not name:                          # only a trading name says it: the company itself mustn't be a
        score, why = guess.relevance(name)           # landlord vehicle, residents' company or another trade
        if not score and why != "only generic words":
            return None
    ref = _cell(row, cols, "ref").upper()
    if not ref:
        return None
    from .ch_bulk import parse_day
    start = parse_day(_cell(row, cols, "start"))
    return {"ref": ref, "name": name, "name_norm": " ".join(name_tokens(name)),
            "trading_names": json.dumps(trading[:4]) if trading else None,
            "postcode": postcode, "area": area, "tier": _cell(row, cols, "tier")[:20] or None,
            "start_date": start.isoformat() if start else None}


def _rows(path: Path):
    """Rows of the register file (a CSV, or a ZIP holding one), streamed."""
    if zipfile.is_zipfile(path):
        zf = zipfile.ZipFile(path)
        member = next((n for n in zf.namelist() if n.lower().endswith(".csv")), None)
        if member is None:
            raise ValueError("the ZIP holds no CSV")
        raw = zf.open(member)
    else:
        raw = open(path, "rb")
    with raw:
        yield from csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline=""))


def parse(ctx, path: Path, today: date | None = None) -> dict:
    """Read the whole file once; store only kept rows (ico_orgs). Returns counts."""
    ensure_table(ctx)
    today = today or ctx.now().date()
    stamp = today.isoformat()
    out = {"rows": 0, "kept": 0, "new": 0}
    it = _rows(path)
    header = next(it, None)
    if not header:
        raise ValueError("empty file")
    cols = map_header(header)
    batch: list[dict] = []

    def flush():
        if not batch:
            return
        with ctx.db.transaction():
            for r in batch:
                cur = ctx.db.execute(
                    "INSERT INTO ico_orgs(ref, name, name_norm, trading_names, postcode, area, tier, start_date, "
                    "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ref) DO UPDATE SET "
                    "name=excluded.name, name_norm=excluded.name_norm, trading_names=excluded.trading_names, "
                    "postcode=excluded.postcode, area=excluded.area, tier=excluded.tier, "
                    "start_date=excluded.start_date, last_seen=excluded.last_seen",
                    (r["ref"], r["name"], r["name_norm"], r["trading_names"], r["postcode"], r["area"], r["tier"],
                     r["start_date"], stamp, stamp))
                out["kept"] += 1
        batch.clear()

    for row in it:
        out["rows"] += 1
        rec = keep(row, cols, today)
        if rec:
            if not ctx.db.one("SELECT 1 FROM ico_orgs WHERE ref=?", (rec["ref"],)):
                out["new"] += 1
            batch.append(rec)
            if len(batch) >= 1000:
                flush()
    flush()
    ctx.db.kv_set("ico_last_load", json.dumps({"on": stamp, **out}))
    ctx.db.log_event("ico_load", source="ico", data=out)
    return out


# ---------------------------------------------------------------- download
def dataset_url(ctx) -> str | None:
    """The dataset link on the ICO's download page (tunable finder.ico_dataset_url overrides it)."""
    try:
        fixed = ctx.tunables.get("finder", "ico_dataset_url", default=None)
    except Exception:
        fixed = None
    if fixed:
        return str(fixed)
    try:
        r = ctx.fetcher.client.get(PAGE_URL, timeout=httpx.Timeout(30.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="ico", data={"error": type(e).__name__, "step": "page"})
        return None
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="ico", data={"status": r.status_code, "step": "page"})
        return None
    links = [urljoin(str(r.url), h) for h in LINK_RE.findall(r.text)]
    links.sort(key=lambda u: 0 if re.search(r"(?i)regist|fee|payer|controller", u) else 1)
    return links[0] if links else None


def download(ctx, force: bool = False) -> Path | None:
    """The register file, at most once a day and only when the ICO's copy changed (ETag / Last-Modified).
    None = nothing new (or a failure, logged)."""
    today = ctx.now().date().isoformat()
    if not force and ctx.db.kv_get("ico_checked_on") == today:
        return None
    url = dataset_url(ctx)
    if not url:
        ctx.db.log_event("source_error", source="ico", data={"error": "no dataset link on the download page"})
        return None
    ctx.db.kv_set("ico_checked_on", today)
    headers = {}
    if not force and ctx.db.kv_get("ico_url") == url:
        if ctx.db.kv_get("ico_etag"):
            headers["If-None-Match"] = ctx.db.kv_get("ico_etag")
        if ctx.db.kv_get("ico_last_modified"):
            headers["If-Modified-Since"] = ctx.db.kv_get("ico_last_modified")
    work = Path(ctx.settings.data_dir) / "ico"
    work.mkdir(parents=True, exist_ok=True)
    dest = work / ("register.zip" if url.lower().split("?")[0].endswith(".zip") else "register.csv")
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with ctx.fetcher.client.stream("GET", url, headers=headers,
                                       timeout=httpx.Timeout(60.0, read=300.0)) as r:
            if r.status_code == 304:
                return None
            if r.status_code != 200:
                ctx.db.log_event("source_error", source="ico", data={"status": r.status_code, "url": url})
                return None
            size = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        ctx.db.log_event("source_error", source="ico", data={"error": "file too big", "url": url})
                        tmp.unlink(missing_ok=True)
                        return None
                    f.write(chunk)
            etag, lastmod = r.headers.get("etag"), r.headers.get("last-modified")
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="ico", data={"error": type(e).__name__, "url": url})
        tmp.unlink(missing_ok=True)
        return None
    tmp.replace(dest)
    ctx.db.kv_set("ico_url", url)
    ctx.db.kv_set("ico_etag", etag or "")
    ctx.db.kv_set("ico_last_modified", lastmod or "")
    return dest


def refresh(ctx, force: bool = False) -> dict | None:
    """Download (if changed) and load. The file is deleted after a successful load (disk on the VPS)."""
    path = download(ctx, force=force)
    if path is None:
        return None
    try:
        res = parse(ctx, path)
    except (ValueError, zipfile.BadZipFile, csv.Error) as e:
        ctx.db.log_event("source_error", source="ico", data={"error": type(e).__name__, "msg": str(e)[:200]})
        return None
    path.unlink(missing_ok=True)
    return res


# ---------------------------------------------------------------- linking + website finding
def _done(ctx, ref: str, result: str, company_no: str | None = None, firm_id: int | None = None) -> None:
    ctx.db.execute("UPDATE ico_orgs SET state='done', result=?, company_no=COALESCE(?, company_no), "
                   "firm_id=COALESCE(?, firm_id), done_at=datetime('now') WHERE ref=?", (result, company_no, firm_id, ref))


def ch_exact(ctx, store: Store, name: str):
    """Companies House search, exact name (same tokens, legal suffix aside). None = stop using Companies House this
    run (budget / limits / no key); {} = no exact match."""
    if not getattr(ctx.settings, "companies_house_key", None):
        return None
    from . import companies_house as chm
    data = chm._get(ctx, store, "/search/companies", {"q": name, "items_per_page": 5})
    if data is None:
        return None
    want = name_tokens(name)
    for it in (data or {}).get("items") or []:
        if want and name_tokens(it.get("title", "")) == want:
            return it
    return {}


def firm_type_of(name: str, trading: list[str]) -> str:
    words = " ".join([name, *trading])
    if BLOCK.search(words):
        return "block / property manager (ICO register)"
    if LETTING.search(words):
        return "letting agent (ICO register)"
    return "property / estate firm (ICO register)"


def queue(ctx, n: int) -> list:
    """Next rows to look up, best first: new ICO registrations, then tier 2/3, then strong names."""
    latest = ctx.db.scalar("SELECT MAX(last_seen) FROM ico_orgs", default=None)
    if not latest:
        return []
    fresh_from = (ctx.now().date() - timedelta(days=FRESH_DAYS)).isoformat()
    return ctx.db.all(
        "SELECT * FROM ico_orgs WHERE state='new' AND last_seen=? ORDER BY "
        "CASE WHEN start_date >= ? THEN 0 ELSE 1 END, "
        "CASE WHEN tier LIKE '%2%' OR tier LIKE '%3%' THEN 0 ELSE 1 END, "
        "CASE WHEN name LIKE '%block%' OR name LIKE '%managing%' OR name LIKE '%lettings%' OR name LIKE '%management%'"
        " THEN 0 ELSE 1 END, ref LIMIT ?", (latest, fresh_from, n))


def _has_ch_bulk(ctx) -> bool:
    return ctx.db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ch_bulk'") is not None


def discover(ctx, store: Store, max_new: int, budget_s: float | None = None) -> tuple[list[int], dict]:
    """Bounded by max_new firms added and budget_s seconds. Rows stay 'new' when Companies House can't be asked
    (no key / today's allowance used), so they're tried next run."""
    ensure_table(ctx)
    t0 = time.monotonic()
    if budget_s is None:
        budget_s = 60 * minutes_per_run(ctx)
    workers = int(ctx.tunables.get("finder", "guess_workers", default=8) or 8)
    ids: list[int] = []
    stats = {"looked_at": 0, "moved_up_in_register_queue": 0, "ch_matched": 0, "no_ch_match": 0, "guessed": 0,
             "added": 0}
    bulk = _has_ch_bulk(ctx)
    fresh_from = (ctx.now().date() - timedelta(days=FRESH_DAYS)).isoformat()

    def result(meta, g) -> None:        # one finished website lookup (caller's thread)
        r, rec, trading = meta
        flying.discard(r["ref"])
        if not g.site:
            _done(ctx, r["ref"], f"no website found ({g.reason})", rec["no"])
            return
        if (g.hints or {}).get("captcha"):
            _done(ctx, r["ref"], "website loads a CAPTCHA everywhere", rec["no"])
            return
        if guess.trades_elsewhere(g.hints):
            _done(ctx, r["ref"], "website trades as something else", rec["no"])
            return
        stats["guessed"] += 1
        hints = {**(g.hints or {}), "ico_tier": r["tier"]}
        if r["start_date"] and r["start_date"] >= fresh_from:
            hints["ico_fresh"] = True
        kw = f"ico:{r['area']}"
        kw_id = keywords.ensure(ctx, kw, "ico", "core", r["area"])
        fid = store.add(name=rec["name"], website=g.site, source="ico", keyword=kw, segment="core",
                        firm_type=firm_type_of(rec["name"], trading), area=rec.get("town"),
                        postcode=rec["postcode"], company_no=rec["no"], hints=hints,
                        evidence={"proof": g.proof, "how": g.reason, "ico_ref": r["ref"]})
        if fid:
            ids.append(fid)
            stats["added"] += 1
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
            _done(ctx, r["ref"], "added as a firm (checker next)", rec["no"], fid)
        else:
            _done(ctx, r["ref"], "website already known / duplicate name", rec["no"])

    # LEAD3 16 Dec: a rolling pool - each lookup starts as soon as its row is ready (while the next rows' Companies
    # House checks go on) and a worker is free; never more in flight than firms still wanted (max_new)
    pool = guess.LookupPool(ctx, workers)
    flying: set = set()                 # refs being looked up (still 'new' in the table until their result)

    def go(r, rec, trading) -> bool:
        if not pool.room(lambda: max_new - len(ids), result):
            return False
        flying.add(r["ref"])
        pool.start((rec["name"], rec["no"], rec["postcode"], trading), (r, rec, trading))
        return True
    try:
        _discover_rows(ctx, store, max_new, budget_s, t0, ids, stats, bulk, flying, go)
        pool.drain(result)
    finally:
        pool.close()
    stats["lookups_peak"] = pool.peak
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM ico_orgs WHERE state='new'", default=0)
    ctx.db.log_event("ico_run", source="ico", data=stats)
    return ids, stats


def _discover_rows(ctx, store: Store, max_new: int, budget_s: float, t0: float, ids: list, stats: dict, bulk: bool,
                   flying: set, go) -> None:
    stop = False
    while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = [r for r in queue(ctx, BATCH + len(flying)) if r["ref"] not in flying][:BATCH]
        if not rows:
            break
        for r in rows:
            if stop:
                break
            trading = json.loads(r["trading_names"]) if r["trading_names"] else []
            stats["looked_at"] += 1
            if store.name_blocked(r["name"]) or any(store.name_blocked(t) for t in trading):
                _done(ctx, r["ref"], "name on the do-not-contact / client / chain list")
                continue
            hit = ctx.db.one("SELECT * FROM ch_bulk WHERE name_norm=? AND sic!='98000' LIMIT 1",
                             (r["name_norm"],)) if bulk else None
            if hit is not None:
                if ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (hit["company_no"],)):
                    _done(ctx, r["ref"], "already a firm we know", hit["company_no"])
                elif hit["state"] == "new":
                    ctx.db.execute("UPDATE ch_bulk SET score=COALESCE(score,0)+? WHERE company_no=?",
                                   (BUMP, hit["company_no"]))
                    _done(ctx, r["ref"], "waiting in the Companies House register queue: moved up", hit["company_no"])
                    stats["moved_up_in_register_queue"] += 1
                elif hit["site"]:
                    _done(ctx, r["ref"], "register row already looked up (website found)", hit["company_no"])
                elif trading:
                    stop = not go(r, {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"],
                                      "town": hit["post_town"]}, trading)
                else:
                    _done(ctx, r["ref"], "register row looked up before, no website", hit["company_no"])
                continue
            co = ch_exact(ctx, store, r["name"])
            if co is None:                              # no key / allowance used: try again next run
                stop = True
                break
            if not co:
                _done(ctx, r["ref"], "no exact Companies House match")
                stats["no_ch_match"] += 1
                continue
            no = (co.get("company_number") or "").strip().upper()
            if (co.get("company_status") or "active") != "active":
                _done(ctx, r["ref"], f"company {co.get('company_status')}", no)
                continue
            if (co.get("company_type") or "ltd") not in CORP_TYPES:
                _done(ctx, r["ref"], f"not a company type we contact ({co.get('company_type')})", no)
                continue
            if ctx.db.one("SELECT 1 FROM firms WHERE company_no=?", (no,)):
                _done(ctx, r["ref"], "already a firm we know", no)
                continue
            stats["ch_matched"] += 1
            addr = co.get("address") or {}
            stop = not go(r, {"name": co.get("title") or r["name"], "no": no,
                              "postcode": addr.get("postal_code") or r["postcode"],
                              "town": addr.get("locality")}, trading)


def minutes_per_run(ctx) -> float:
    """LEAD3 16 Dec (research R1 round 3, F3): while register rows wait (live 16 Dec: 4,581) a run lasts
    finder.ico_minutes_backlog (20) instead of finder.ico_minutes_per_run (8), so the backlog drains in about a day
    instead of several; the lookups are our own polite website guesses, spread over different sites."""
    base = float(ctx.tunables.get("finder", "ico_minutes_per_run", default=DEFAULT_MINUTES) or DEFAULT_MINUTES)
    if not pending(ctx):
        return base
    return max(base, float(ctx.tunables.get("finder", "ico_minutes_backlog", default=BACKLOG_MINUTES) or base))


def pending(ctx) -> bool:
    """SOURCE1 16 Dec: register rows still waiting for a lookup -> the job runs every 2 h instead of 6 (live 11:38 UTC:
    5,149 rows left, ~740 looked at and ~12 firms added per 8-minute run). Each run keeps its own time box."""
    if not enabled(ctx):
        return False
    try:
        latest = ctx.db.scalar("SELECT MAX(last_seen) FROM ico_orgs", default=None)
        return bool(latest and ctx.db.scalar("SELECT COUNT(*) FROM ico_orgs WHERE state='new' AND last_seen=?",
                                             (latest,), default=0))
    except Exception:                                    # noqa: BLE001 - no table yet: the normal 6-hourly run loads it
        return False


def run(ctx, max_new: int = 200) -> dict:
    """The job: refresh the register (at most daily, only when changed), then look up a bounded batch."""
    out: dict = {"enabled": enabled(ctx)}
    if ctx.paused or not out["enabled"]:
        return out
    ensure_table(ctx)
    try:
        out["load"] = refresh(ctx)
    except Exception as e:                           # a failed download must never stop the lookups
        ctx.db.log_event("source_error", source="ico", data={"error": type(e).__name__, "msg": str(e)[:200]})
    store = Store(ctx)
    store.consumer = "source:ico"                  # B6: its Companies House units (finder/value.py)
    if pending(ctx):                                 # LEAD3 F3: a backlog run may ask Companies House more often
        store.caps["ch_requests"] = max(store.caps.get("ch_requests", 0), backlog_ch_requests(ctx))
    _, out["lookups"] = discover(ctx, store, max_new)
    return out


def backlog_ch_requests(ctx) -> int:
    """Companies House name searches for one ICO run while register rows wait (finder.ico_ch_requests_backlog, 900).
    Live 16 Dec the runs ended after ~4 minutes with ~290 searches: the per-run allowance (finder.ch_requests_per_run,
    300), not the time box, was the limit. The day's allowance (finder.ch_requests_per_day) and Companies House's own
    600 per 5 minutes still apply."""
    try:
        return int(ctx.tunables.get("finder", "ico_ch_requests_backlog", default=BACKLOG_CH_REQUESTS)
                   or BACKLOG_CH_REQUESTS)
    except (TypeError, ValueError):
        return BACKLOG_CH_REQUESTS


# ---------------------------------------------------------------- read-only report
def report(db) -> str:
    lines = ["ICO register of fee payers (companies only, our areas, property names)"]
    try:
        last = json.loads(db.kv_get("ico_last_load") or "{}")
    except Exception:
        last = {}
    lines.append(f"Last load: {last.get('on')}: {last.get('rows', 0):,} rows read, {last.get('kept', 0):,} kept, "
                 f"{last.get('new', 0):,} new" if last else "Last load: none yet (job 'ico' downloads it)")
    lines.append(f"Dataset: {db.kv_get('ico_url') or 'not fetched yet'}")
    try:
        by = db.all("SELECT state, COUNT(*) n FROM ico_orgs GROUP BY state")
        lines.append("Rows: " + (" · ".join(f"{r['state']} {r['n']}" for r in by) or "none"))
        for r in db.all("SELECT result, COUNT(*) n FROM ico_orgs WHERE result IS NOT NULL GROUP BY result "
                        "ORDER BY n DESC LIMIT 8"):
            lines.append(f"  {r['result']}: {r['n']}")
    except Exception:                                # noqa: BLE001 - table not created yet
        lines.append("Rows: none yet")
    try:
        st = db.all("SELECT status, COUNT(*) n FROM firms WHERE source='ico' GROUP BY status ORDER BY n DESC")
        lines.append("Firms added from the register: " + (" · ".join(f"{r['status']} {r['n']}" for r in st) or "none"))
        rej = db.all("SELECT reject_reason, COUNT(*) n FROM firms WHERE source='ico' AND status='rejected' "
                     "GROUP BY reject_reason ORDER BY n DESC LIMIT 5")
        for r in rej:
            lines.append(f"  rejected: {r['reject_reason']} ({r['n']})")
        sent = db.scalar("SELECT COUNT(DISTINCT m.firm_id) FROM messages m JOIN firms f ON f.id=m.firm_id "
                         "WHERE f.source='ico' AND m.channel='form' AND m.status='sent'", default=0)
        lines.append(f"  forms sent to them: {sent}")
    except Exception:                                # noqa: BLE001
        pass
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.ico",
                                 description="Read-only: what the ICO register source has found.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
