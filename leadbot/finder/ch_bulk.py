"""Companies House Free Company Data Product (free, monthly): every live UK company, with SIC codes and
registered office. https://download.companieshouse.gov.uk/en_output.html

Monthly load (checked at most once a day): the snapshot comes in ~7 ZIP parts of ~70 MB. Each part is streamed to
one temp file on disk, its CSV read row by row (never all in memory), and only these rows are kept, in our own
table `ch_bulk`:
- CompanyStatus 'Active';
- a SIC code we target (companies_house.SIC, plus 98000 residents' companies, kept only for their 'c/o' agent);
- a registered-office postcode in London or the commuter belt (POSTCODE_AREAS);
- a name that passes guess.relevance (strategy name rules, per-SIC 'require_name').
Discovery then works through the table (best names first) with the free website finder: no API paging, no Brave.
Each row is looked at once; the keyword bank gets one row per 'bulk:<sic> <postcode area>' so the brain can
weight what yields no-CAPTCHA form leads.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
import zipfile
from pathlib import Path

import httpx

from . import companies_house as chm
from . import guess, keywords
from .store import Store, name_tokens

PAGE_URL = "https://download.companieshouse.gov.uk/en_output.html"
PART_RE = re.compile(r'href="?([^"\s>]*BasicCompanyData-(\d{4}-\d{2}-\d{2})-part(\d+)_(\d+)\.zip)', re.I)
MAX_PART_BYTES = 400_000_000
# Registered-office postcode areas: London and the towns within about an hour (agent 6 / Ray).
POSTCODE_AREAS = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "DA", "EN", "HA", "IG", "KT", "RM", "SM",
                  "TW", "UB", "WD", "AL", "CM", "SS", "ME", "TN", "GU", "RH", "SL", "HP", "LU", "SG", "RG"}
INNER = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ch_bulk (
  company_no TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  name_norm TEXT,
  sic TEXT,
  segment TEXT,
  postcode TEXT,
  area TEXT,
  post_town TEXT,
  care_of TEXT,
  category TEXT,
  incorporated TEXT,
  score INTEGER,
  snapshot TEXT,
  state TEXT NOT NULL DEFAULT 'new',   -- new | done
  site TEXT,
  done_at TEXT
);
CREATE INDEX IF NOT EXISTS ch_bulk_state ON ch_bulk(state, score);
CREATE INDEX IF NOT EXISTS ch_bulk_name ON ch_bulk(name_norm);
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)


def wanted_codes() -> dict[str, str]:
    """SIC code -> segment."""
    out = {code: seg for seg, codes in chm.SIC.items() for code in codes}
    out[chm.RMC] = "core"
    return out


def area_of(postcode: str | None) -> str | None:
    m = re.match(r"^\s*([A-Z]{1,2})\d", (postcode or "").upper())
    return m.group(1) if m else None


def care_of_name(row: dict) -> str | None:
    if (row.get("RegAddress.CareOf") or "").strip():
        return chm.care_of({"care_of": row["RegAddress.CareOf"].strip()})
    return chm.care_of({"address_line_1": row.get("RegAddress.AddressLine1") or "",
                        "address_line_2": row.get("RegAddress.AddressLine2") or ""})


def keep(row: dict, codes: dict[str, str]) -> dict | None:
    """One CSV row -> a ch_bulk record, or None. Cheap checks first."""
    if (row.get("CompanyStatus") or "").strip() != "Active":
        return None
    area = area_of(row.get("RegAddress.PostCode"))
    if area not in POSTCODE_AREAS:
        return None
    sics = [(row.get(f"SICCode.SicText_{i}") or "").strip()[:5] for i in range(1, 5)]
    hit = next((c for c in sics if c in codes), None)
    if not hit:
        return None
    name = (row.get("CompanyName") or "").strip()
    care = None
    if hit == chm.RMC:
        care = care_of_name(row)
        if not care or not guess.relevance(care)[0]:
            return None
        score = 3
    else:
        score, _ = guess.relevance(name, hit)
        if not score:
            return None
    score += 1 if area in INNER else 0
    return {"company_no": (row.get("CompanyNumber") or "").strip(), "name": name,
            "name_norm": " ".join(name_tokens(name)), "sic": hit, "segment": codes[hit],
            "postcode": (row.get("RegAddress.PostCode") or "").strip(), "area": area,
            "post_town": (row.get("RegAddress.PostTown") or "").strip(), "care_of": care,
            "category": (row.get("CompanyCategory") or "").strip(),
            "incorporated": (row.get("IncorporationDate") or "").strip(), "score": score}


def parse_zip(path: Path, snapshot: str, db) -> dict:
    """Stream the CSV(s) inside one ZIP part into ch_bulk. Returns counts."""
    codes = wanted_codes()
    n = {"rows": 0, "kept": 0}
    batch: list[tuple] = []

    def flush():
        if batch:
            db.conn.execute("BEGIN")
            db.conn.executemany(
                "INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, care_of,"
                " category, incorporated, score, snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(company_no) DO UPDATE SET snapshot=excluded.snapshot, postcode=excluded.postcode,"
                " area=excluded.area, care_of=excluded.care_of, name=excluded.name, name_norm=excluded.name_norm",
                batch)
            db.conn.execute("COMMIT")
            batch.clear()

    with zipfile.ZipFile(path) as zf:
        for member in zf.namelist():
            if not member.lower().endswith(".csv"):
                continue
            with zf.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""))
                header = [h.strip() for h in next(reader, [])]
                for values in reader:
                    n["rows"] += 1
                    rec = keep(dict(zip(header, values)), codes)
                    if rec and rec["company_no"]:
                        n["kept"] += 1
                        batch.append((rec["company_no"], rec["name"], rec["name_norm"], rec["sic"], rec["segment"],
                                      rec["postcode"], rec["area"], rec["post_town"], rec["care_of"], rec["category"],
                                      rec["incorporated"], rec["score"], snapshot))
                        if len(batch) >= 2000:
                            flush()
    flush()
    return n


def latest_parts(ctx) -> tuple[str, list[str]] | None:
    """(snapshot date, [part URLs]) from the download page, or None."""
    try:
        r = ctx.fetcher.client.get(PAGE_URL, timeout=httpx.Timeout(30.0))
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="ch_bulk", data={"error": type(e).__name__})
        return None
    if r.status_code != 200:
        ctx.db.log_event("source_error", source="ch_bulk", data={"status": r.status_code})
        return None
    parts: dict[str, dict[int, str]] = {}
    for href, snap, i, _total in PART_RE.findall(r.text):
        url = href if href.startswith("http") else "https://download.companieshouse.gov.uk/" + href.lstrip("/")
        parts.setdefault(snap, {})[int(i)] = url
    if not parts:
        return None
    snap = max(parts)
    return snap, [parts[snap][i] for i in sorted(parts[snap])]


def _download(ctx, url: str, dest: Path) -> bool:
    try:
        with ctx.fetcher.client.stream("GET", url, timeout=httpx.Timeout(60.0, read=300.0)) as r:
            if r.status_code != 200:
                ctx.db.log_event("source_error", source="ch_bulk", data={"status": r.status_code, "url": url})
                return False
            size = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    size += len(chunk)
                    if size > MAX_PART_BYTES:
                        ctx.db.log_event("source_error", source="ch_bulk", data={"error": "part too big", "url": url})
                        return False
                    f.write(chunk)
        return True
    except httpx.HTTPError as e:
        ctx.db.log_event("source_error", source="ch_bulk", data={"error": type(e).__name__, "url": url})
        return False


def refresh(ctx, force: bool = False) -> dict | None:
    """Load a newer monthly snapshot if there is one (checked at most once a day). Returns counts or None."""
    ensure_table(ctx)
    today = ctx.now().date().isoformat()
    if not force and ctx.db.kv_get("ch_bulk_checked") == today:
        return None
    ctx.db.kv_set("ch_bulk_checked", today)
    found = latest_parts(ctx)
    if not found:
        return None
    snap, urls = found
    if not force and ctx.db.kv_get("ch_bulk_snapshot") == snap:
        return None
    work = Path(ctx.settings.data_dir) / "ch_bulk"
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / "part.zip"                      # one part on disk at a time, overwritten each time
    total = {"rows": 0, "kept": 0, "parts": 0}
    t0 = time.monotonic()
    done = json.loads(ctx.db.kv_get(f"ch_bulk_parts:{snap}", "[]") or "[]")
    for url in urls:
        if url in done:
            continue                             # resumed after a restart
        if not _download(ctx, url, tmp):
            ctx.db.kv_set("ch_bulk_checked", "")  # try again later today
            return None
        n = parse_zip(tmp, snap, ctx.db)
        total["rows"] += n["rows"]
        total["kept"] += n["kept"]
        total["parts"] += 1
        done.append(url)
        ctx.db.kv_set(f"ch_bulk_parts:{snap}", json.dumps(done))
    tmp.write_bytes(b"")                         # keep disk use small until next month
    ctx.db.kv_set("ch_bulk_snapshot", snap)
    total["seconds"] = round(time.monotonic() - t0, 1)
    ctx.db.log_event("ch_bulk_loaded", source="ch_bulk", data={"snapshot": snap, **total})
    return total


# ---------------------------------------------------------------- discovery
def _kw(ctx, row) -> int:
    return keywords.ensure(ctx, f"bulk:{row['sic']} {row['area']}", "ch_bulk", row["segment"], row["area"])


def _agent_record(ctx, store: Store, row) -> dict | None:
    """98000 row: the 'c/o' managing agent, from our own table if it's there (free), else the API."""
    agent = row["care_of"]
    norm = " ".join(name_tokens(agent or ""))
    if not norm or ctx.db.kv_get(f"ch_agent:{norm}") or store.name_blocked(agent):
        return None
    ctx.db.kv_set(f"ch_agent:{norm}", "1")
    hit = ctx.db.one("SELECT * FROM ch_bulk WHERE name_norm=? AND sic!=?", (norm, chm.RMC))
    if hit:
        return {"name": hit["name"], "no": hit["company_no"], "postcode": hit["postcode"], "town": hit["post_town"]}
    if ctx.settings.companies_house_key:
        co = chm._lookup(ctx, store, agent) or {}
        if co.get("company_status", "active") != "active":
            return None
        addr = co.get("address") or {}
        return {"name": co.get("title") or agent, "no": co.get("company_number"), "postcode": addr.get("postal_code"),
                "town": addr.get("locality") or row["post_town"]}
    return {"name": agent, "no": None, "postcode": None, "town": row["post_town"]}


def discover(ctx, store: Store, max_new: int) -> list[int]:
    ensure_table(ctx)
    try:
        refresh(ctx)
    except Exception as e:                        # a failed monthly load must not stop today's discovery
        ctx.db.log_event("source_error", source="ch_bulk", data={"error": type(e).__name__, "msg": str(e)[:200]})
    ids: list[int] = []
    stats: dict = {}
    workers = int(ctx.tunables.get("finder", "guess_workers", default=8) or 8)
    t0 = time.monotonic()
    segs = ctx.tunables.get("segments", default={}) or {}
    off = [k for k, v in segs.items() if float((v or {}).get("weight", 0.5)) <= 0] or ["-"]
    budget_s = 60 * float(ctx.tunables.get("finder", "bulk_minutes_per_run", default=12) or 12)
    while len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
        rows = ctx.db.all(
            "SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' "
            " AND k.query='bulk:'||b.sic||' '||b.area "
            f"WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 "
            f"AND b.segment NOT IN ({','.join('?' * len(off))}) "
            "ORDER BY b.score*COALESCE(k.weight,1) DESC, b.company_no LIMIT ?", (*off, chm.CHUNK))
        if not rows:
            break
        todo = []
        for r in rows:
            ctx.db.execute("UPDATE ch_bulk SET state='done', done_at=datetime('now') WHERE company_no=?",
                           (r["company_no"],))
            chm._bump(stats, "companies")
            if r["sic"] == chm.RMC:
                rec = _agent_record(ctx, store, r)
                if not rec:
                    chm._bump(stats, "skip_rmc")
                    continue
                seg, ftype = "core", "managing agent (c/o on an RMC's registered office)"
            else:
                if store.name_blocked(r["name"]) or ctx.db.one("SELECT 1 FROM firms WHERE company_no=?",
                                                               (r["company_no"],)):
                    chm._bump(stats, "skip_seen")
                    continue
                rec = {"name": r["name"], "no": r["company_no"], "postcode": r["postcode"], "town": r["post_town"]}
                seg = r["segment"]
                ftype = chm.SIC.get(seg, {}).get(r["sic"])
            todo.append((r, rec, seg, ftype))
        results = guess.guess_many(ctx, [(t[1]["name"], t[1]["no"], t[1]["postcode"]) for t in todo],
                                   workers=workers)
        for (r, rec, seg, ftype), g in zip(todo, results):
            chm._bump(stats, "looked_up")
            chm._bump(stats, "lookup_seconds", round(g.seconds, 1))
            if not g.site:
                continue
            if (g.hints or {}).get("captcha"):
                chm._bump(stats, "skip_captcha_site")
                continue
            chm._bump(stats, "guessed")
            kw_id = _kw(ctx, r)
            fid = store.add(name=rec["name"], website=g.site, source="ch_bulk", keyword=f"bulk:{r['sic']} {r['area']}",
                            segment=seg, firm_type=ftype, area=rec["town"], postcode=rec["postcode"],
                            company_no=rec["no"], hints=g.hints)
            ctx.db.execute("UPDATE ch_bulk SET site=? WHERE company_no=?", (g.site, r["company_no"]))
            if fid:
                ids.append(fid)
                ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["new"] = len(ids)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'", default=0)
    ctx.db.log_event("ch_bulk_run", source="ch_bulk", data=stats)
    return ids
