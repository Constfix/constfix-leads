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

from datetime import date, datetime, timedelta

from . import companies_house as chm
from . import guess, keywords
from .store import Store, name_tokens

PAGE_URL = "https://download.companieshouse.gov.uk/en_output.html"
PART_RE = re.compile(r'href="?([^"\s>]*BasicCompanyData-(\d{4}-\d{2}-\d{2})-part(\d+)_(\d+)\.zip)', re.I)
MAX_PART_BYTES = 400_000_000
# Registered-office postcode areas: London and the towns within about an hour (agent 6 / Ray).
POSTCODE_AREAS = guess.OUR_AREAS
INNER = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC"}
YOUNG_YEARS = 3          # newer firms are more open to a new contractor
CHECK_EVERY = 500        # rows between time-budget checks while loading
BATCH = 48               # bulk rows per lookup batch: 8 workers stay busy (6 lookups each, <= 8 s per lookup)
BULK_WORKERS = 16        # at least this many lookups side by side for bulk rows (tunable finder.guess_workers if higher)
OUTER = {"BR", "CR", "DA", "EN", "HA", "IG", "KT", "RM", "SM", "TW", "UB", "WD"}
# Names that say exactly what we look for go first (Ray / coordinator, 15 Dec).
STRONG_NAME = re.compile(r"(?i)\b(block management|managing agents?|lettings|estates|property management|"
                         r"leasehold|estate management|residential management)\b")
SCORE_VERSION = 2
NAME_RULES_KEY = "ch_bulk_name_rules"
NAME_RULES_VERSION = "2"    # BUG1 16 Dec: guess.MGMT_CODES names kept -> the snapshot is read once more
SUB_SEGMENT = "subcontract_partner"     # LEAD3 (R1 card A2): contractors that subcontract - lane OFF
SUB_RULES_KEY = "ch_bulk_sub_rules"
SUB_RULES_VERSION = "1"     # the snapshot is read once more when contact_rules.subcontract_lane is first switched on
# Size filter for those codes (bulk 'Accounts.AccountCategory'): a supply chain needs more than a micro company.
SUB_ACCOUNTS_KEPT = {"FULL", "SMALL", "MEDIUM", "GROUP", "AUDIT EXEMPTION SUBSIDIARY", "FILING EXEMPTION SUBSIDIARY",
                     "AUDITED ABRIDGED", "TOTAL EXEMPTION FULL", "UNAUDITED ABRIDGED"}
SUB_ACCOUNTS_BIG = {"FULL", "MEDIUM", "GROUP", "AUDIT EXEMPTION SUBSIDIARY"}
SUB_MIN_YEARS = 2
PRIOR_ROWS = 20          # smoothing: a group's hit rate counts as the overall rate until it has some rows
PRIOR_CHECKED = 30       # smoothing for form yield: a SIC's form-ready rate counts as the bulk rate until checked
DEAD_ROWS = 300          # a group looked up this often ...
DEAD_RATE = 0.01         # ... with a website hit rate under 1% is skipped (live 15 Dec: 98000 SE/NW/WC, 68209 NW)
PREV_NAMES = 3           # previous company names kept per row (extra domain guesses for renamed firms)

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
  done_at TEXT,
  prev_names TEXT,                     -- json list, most recent first (bulk file PreviousName_n.CompanyName)
  skipped TEXT,                        -- done without a website lookup (agent already seen, name blocked, ...)
  prev_care_of TEXT,                   -- 98000: the agent before the last change (snapshot diff)
  care_changed_on TEXT                 -- 98000: snapshot in which the block came to its current agent
);
CREATE INDEX IF NOT EXISTS ch_bulk_state ON ch_bulk(state, score);
CREATE INDEX IF NOT EXISTS ch_bulk_pick ON ch_bulk(state, sic, area, score);
CREATE INDEX IF NOT EXISTS ch_bulk_name ON ch_bulk(name_norm);
CREATE INDEX IF NOT EXISTS ch_bulk_postcode ON ch_bulk(postcode);   -- BLOCKLINE: agent office look-ups
"""


def ensure_table(ctx) -> None:
    ctx.db.executescript(SCHEMA)
    cols = {r["name"] for r in ctx.db.all("PRAGMA table_info(ch_bulk)")}
    if "skipped" not in cols:
        ctx.db.execute("ALTER TABLE ch_bulk ADD COLUMN skipped TEXT")
        # Rows done before this column: a 98000 row whose agent another row had already looked up was never
        # looked up itself; count one row per agent, so 98000's hit rate is per lookup, not per RMC.
        ctx.db.execute(
            "UPDATE ch_bulk SET skipped='agent seen' WHERE sic=? AND state='done' AND site IS NULL AND EXISTS ("
            "SELECT 1 FROM ch_bulk b WHERE b.sic=? AND b.state='done' AND b.care_of=ch_bulk.care_of "
            "AND (COALESCE(b.done_at,'') < COALESCE(ch_bulk.done_at,'') OR (COALESCE(b.done_at,'') = "
            "COALESCE(ch_bulk.done_at,'') AND b.company_no < ch_bulk.company_no)))", (chm.RMC, chm.RMC))
    for col in ("prev_care_of", "care_changed_on", "accounts"):    # accounts: LEAD3 (bulk AccountCategory)
        if col not in cols:
            ctx.db.execute(f"ALTER TABLE ch_bulk ADD COLUMN {col} TEXT")
    if "prev_names" not in cols:
        ctx.db.execute("ALTER TABLE ch_bulk ADD COLUMN prev_names TEXT")
        # Rows already loaded have no previous names: read the current snapshot again (the load job does it in
        # 240 s steps; rows keep their state, so nothing is looked up twice).
        if ctx.db.kv_get("ch_bulk_snapshot") and not ctx.db.kv_get(LOAD_KEY):
            ctx.db.log_event("ch_bulk_reload", source="ch_bulk",
                             data={"snapshot": ctx.db.kv_get("ch_bulk_snapshot"), "why": "previous names"})
            ctx.db.kv_set("ch_bulk_snapshot", "")
            ctx.db.kv_set("ch_bulk_checked", "")
    # BUG1 16 Dec: the name rule now keeps 'X Properties' / 'X Asset Management' / plain agent names under 68320 and
    # for care-of agents (guess.MGMT_CODES). Those rows were never stored, so the current snapshot is read once more
    # (same 240 s steps; rows already here keep their state - nothing is looked up twice).
    if ctx.db.kv_get(NAME_RULES_KEY) != NAME_RULES_VERSION and not ctx.db.kv_get(LOAD_KEY):   # (a load part-way:
        if ctx.db.kv_get("ch_bulk_snapshot"):                                                  # after it ends)
            ctx.db.log_event("ch_bulk_reload", source="ch_bulk",
                             data={"snapshot": ctx.db.kv_get("ch_bulk_snapshot"), "why": "name rules v2"})
            ctx.db.kv_set("ch_bulk_snapshot", "")
            ctx.db.kv_set("ch_bulk_checked", "")
        ctx.db.kv_set(NAME_RULES_KEY, NAME_RULES_VERSION)
    # LEAD3: the contractor codes are loaded only while the subcontract lane is on: the first time it is on, the
    # current snapshot is read once more (rows already here keep their state). While off: nothing happens.
    if _sub_lane(ctx) and ctx.db.kv_get(SUB_RULES_KEY) != SUB_RULES_VERSION and not ctx.db.kv_get(LOAD_KEY):
        if ctx.db.kv_get("ch_bulk_snapshot"):
            ctx.db.log_event("ch_bulk_reload", source="ch_bulk",
                             data={"snapshot": ctx.db.kv_get("ch_bulk_snapshot"), "why": "subcontract codes"})
            ctx.db.kv_set("ch_bulk_snapshot", "")
            ctx.db.kv_set("ch_bulk_checked", "")
        ctx.db.kv_set(SUB_RULES_KEY, SUB_RULES_VERSION)


def _sub_lane(ctx) -> bool:
    try:
        from ..checker.subcontract import lane_on
        return lane_on(ctx)
    except Exception:                    # noqa: BLE001 - no limits (tools): off
        return False


def wanted_codes(subcontract: bool = False) -> dict[str, str]:
    """SIC code -> segment. subcontract: + the contractor codes (only while contact_rules.subcontract_lane is on)."""
    out = {code: seg for seg, codes in chm.SIC.items() for code in codes}
    out[chm.RMC] = "core"
    if subcontract:
        out.update({code: SUB_SEGMENT for code in chm.SUBCONTRACT_SIC})
    return out


def area_of(postcode: str | None) -> str | None:
    m = re.match(r"^\s*([A-Z]{1,2})\d", (postcode or "").upper())
    return m.group(1) if m else None


def prev_names_of(row: dict, current: str) -> list[str]:
    """Previous company names, most recent first (the bulk file has PreviousName_1..10, 1 = most recent)."""
    cur = " ".join(name_tokens(current or ""))
    out: list[str] = []
    for i in range(1, 11):
        nm = (row.get(f"PreviousName_{i}.CompanyName") or "").strip()
        if nm and " ".join(name_tokens(nm)) not in (cur, "") and nm not in out:
            out.append(nm)
        if len(out) >= PREV_NAMES:
            break
    return out


def care_of_name(row: dict) -> str | None:
    if (row.get("RegAddress.CareOf") or "").strip():
        return chm.care_of({"care_of": row["RegAddress.CareOf"].strip()})
    return chm.care_of({"address_line_1": row.get("RegAddress.AddressLine1") or "",
                        "address_line_2": row.get("RegAddress.AddressLine2") or ""})


NEW_BLOCK_DAYS = 120     # a block company incorporated this recently is a new block, not a takeover


def parse_day(s: str | None) -> date | None:
    """'dd/mm/yyyy' (bulk file) or 'yyyy-mm-dd' (API) -> date."""
    s = (s or "").strip()[:10]
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def young(incorporated: str | None, today: date) -> bool:
    """Incorporated within YOUNG_YEARS ('dd/mm/yyyy' in the bulk file, 'yyyy-mm-dd' from the API)."""
    s = (incorporated or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s, fmt).date()
            return (today - d).days <= 365 * YOUNG_YEARS
        except ValueError:
            continue
    return False


# BLOCKB 16 Dec (research): form-ready per checked firm 27% for companies incorporated 2025+, 22% 2017-24, 17%
# before 2017. A pure ORDER factor for the website lookups (bulk queue + Companies House year slices): younger
# incorporations are looked up first; nothing is kept or dropped by it. Bands by age, so they move with the date:
# incorporated this year or last (2025+ in 2026) / up to 9 years back (2017-24) / older.
AGE_FACTORS = (1.2, 1.0, 0.85)
AGE_YOUNG_YEARS, AGE_MID_YEARS = 1, 9


def inc_year(incorporated: str | None) -> int | None:
    """'dd/mm/yyyy' (bulk file) or 'yyyy-mm-dd' (API) -> the year, else None."""
    s = (incorporated or "").strip()
    m = re.fullmatch(r"\d{1,2}/\d{1,2}/(\d{4})", s) or re.match(r"(\d{4})-\d{2}-\d{2}", s)
    return int(m.group(1)) if m else None


def age_factor_year(year: int | None, today: date) -> float:
    if year is None:
        return 1.0
    if year >= today.year - AGE_YOUNG_YEARS:
        return AGE_FACTORS[0]
    return AGE_FACTORS[1] if year >= today.year - AGE_MID_YEARS else AGE_FACTORS[2]


def age_factor(incorporated: str | None, today: date) -> float:
    """Lookup-order multiplier for a company incorporated then (1.0 when unknown)."""
    return age_factor_year(inc_year(incorporated), today)


def _age_sql(today: date) -> str:
    """age_factor() in SQL over ch_bulk.incorporated (same bands, same unknown -> 1.0)."""
    y = ("(CASE WHEN incorporated LIKE '%/%/____' THEN CAST(substr(incorporated, -4) AS INTEGER) "
         "WHEN incorporated LIKE '____-__-__%' THEN CAST(substr(incorporated, 1, 4) AS INTEGER) END)")
    return (f"(CASE WHEN {y} IS NULL THEN 1.0 WHEN {y} >= {today.year - AGE_YOUNG_YEARS} THEN {AGE_FACTORS[0]} "
            f"WHEN {y} >= {today.year - AGE_MID_YEARS} THEN {AGE_FACTORS[1]} ELSE {AGE_FACTORS[2]} END)")


def area_class(area: str | None) -> str:
    return "inner London" if area in INNER else "outer London" if area in OUTER else "commuter belt"


def name_type(name: str | None) -> str:
    if STRONG_NAME.search(name or ""):
        return "strong (block mgmt / managing agents / lettings / estates)"
    return "agent words" if guess.AGENT_WORDS.search(name or "") else "plain"


def score_of(base: int, name: str, area: str | None, incorporated: str | None, today: date) -> int:
    """Queue order inside a group: name says it (+1 strong words), inner London (+1), young firm (+1)."""
    return (base + (1 if STRONG_NAME.search(name or "") else 0) + (1 if area in INNER else 0)
            + (1 if young(incorporated, today) else 0))


def keep(row: dict, codes: dict[str, str], today: date | None = None) -> dict | None:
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
        if not care or not guess.relevance(care, chm.RMC)[0]:
            return None
        base, scored_name = 3, care
    else:
        base, _ = guess.relevance(name, hit)
        if not base:
            return None
        scored_name = name
    inc = (row.get("IncorporationDate") or "").strip()
    accounts = " ".join((row.get("Accounts.AccountCategory") or "").upper().split()) or None
    if codes.get(hit) == SUB_SEGMENT:     # LEAD3: contractors that subcontract - larger than micro, 2+ years old
        born = parse_day(inc)
        if accounts not in SUB_ACCOUNTS_KEPT or born is None or \
                ((today or date.today()) - born).days < 365 * SUB_MIN_YEARS:
            return None
        base += 1 if accounts in SUB_ACCOUNTS_BIG else 0
    score = score_of(base, scored_name, area, inc, today or date.today())
    prev = prev_names_of(row, name) if hit != chm.RMC else []
    return {"company_no": (row.get("CompanyNumber") or "").strip(), "name": name,
            "name_norm": " ".join(name_tokens(name)), "sic": hit, "segment": codes[hit],
            "postcode": (row.get("RegAddress.PostCode") or "").strip(), "area": area,
            "post_town": (row.get("RegAddress.PostTown") or "").strip(), "care_of": care,
            "category": (row.get("CompanyCategory") or "").strip(),
            "incorporated": (row.get("IncorporationDate") or "").strip(), "score": score,
            "prev_names": json.dumps(prev) if prev else None, "accounts": accounts}


def parse_zip(path: Path, snapshot: str, db, start_row: int = 0, deadline: float | None = None,
              prev_snapshot: str | None = None, codes: dict[str, str] | None = None) -> dict:
    """Stream the CSV(s) inside one ZIP part into ch_bulk, from data row `start_row` until the part ends or the
    deadline (time.monotonic()) passes. Returns {'rows', 'kept', 'next_row', 'finished'}.
    prev_snapshot (an older snapshot is already in the table): a block company (98000) whose care-of agent changed
    keeps the old agent in prev_care_of and this snapshot in care_changed_on (a management takeover); one that is
    new to the table but older than NEW_BLOCK_DAYS came to a named agent since the last snapshot (same mark)."""
    codes = codes or wanted_codes()
    try:
        snap_day = datetime.strptime(snapshot, "%Y-%m-%d").date()
    except ValueError:
        snap_day = date.today()
    n = {"rows": 0, "kept": 0, "next_row": start_row, "finished": False}
    batch: list[tuple] = []
    diff = 1 if prev_snapshot and prev_snapshot < snapshot else 0

    def flush():
        if batch:
            db.conn.execute("BEGIN")
            db.conn.executemany(
                "INSERT INTO ch_bulk(company_no, name, name_norm, sic, segment, postcode, area, post_town, care_of,"
                " category, incorporated, score, snapshot, prev_names, care_changed_on, accounts)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(company_no) DO UPDATE SET snapshot=excluded.snapshot, postcode=excluded.postcode,"
                " area=excluded.area, care_of=excluded.care_of, name=excluded.name, name_norm=excluded.name_norm,"
                " prev_names=excluded.prev_names, accounts=excluded.accounts,"
                # SQLite evaluates every right-hand side against the old row, so these see the old care_of
                " prev_care_of=CASE WHEN ? AND ch_bulk.care_of IS NOT NULL AND excluded.care_of IS NOT NULL AND"
                "  lower(trim(ch_bulk.care_of)) != lower(trim(excluded.care_of)) THEN ch_bulk.care_of"
                "  ELSE ch_bulk.prev_care_of END,"
                " care_changed_on=CASE WHEN ? AND ch_bulk.care_of IS NOT NULL AND excluded.care_of IS NOT NULL AND"
                "  lower(trim(ch_bulk.care_of)) != lower(trim(excluded.care_of)) THEN excluded.snapshot"
                "  ELSE ch_bulk.care_changed_on END",
                batch)
            db.conn.execute("COMMIT")
            batch.clear()

    idx = 0
    with zipfile.ZipFile(path) as zf:
        for member in sorted(m for m in zf.namelist() if m.lower().endswith(".csv")):
            with zf.open(member) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""))
                header = [h.strip() for h in next(reader, [])]
                for values in reader:
                    if idx < start_row:          # already done in an earlier run
                        idx += 1
                        continue
                    if deadline is not None and idx % CHECK_EVERY == 0 and idx > start_row \
                            and time.monotonic() > deadline:
                        flush()
                        n["next_row"] = idx
                        return n
                    idx += 1
                    n["rows"] += 1
                    rec = keep(dict(zip(header, values)), codes, snap_day)
                    if rec and rec["company_no"]:
                        n["kept"] += 1
                        gained = None
                        if diff and rec["sic"] == chm.RMC and rec["care_of"]:
                            inc = parse_day(rec["incorporated"])
                            if inc is None or (snap_day - inc).days > NEW_BLOCK_DAYS:
                                gained = snapshot          # only used when the row is new to the table
                        batch.append((rec["company_no"], rec["name"], rec["name_norm"], rec["sic"], rec["segment"],
                                      rec["postcode"], rec["area"], rec["post_town"], rec["care_of"], rec["category"],
                                      rec["incorporated"], rec["score"], snapshot, rec["prev_names"], gained,
                                      rec.get("accounts"), diff, diff))
                        if len(batch) >= 2000:
                            flush()
    flush()
    n["next_row"], n["finished"] = idx, True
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


LOAD_KEY = "ch_bulk_load"


def _load_state(ctx) -> dict | None:
    raw = ctx.db.kv_get(LOAD_KEY)
    return json.loads(raw) if raw else None


def load_step(ctx, budget_s: float | None = None) -> dict | None:
    """Move the monthly load forward by at most budget_s seconds (default finder.bulk_load_seconds_per_run, 240),
    so a live bot's find lane is never held for long. Picks up at the same part and row next time.
    Returns the load state (with 'done': True when the snapshot is complete), or None if there is nothing to do."""
    ensure_table(ctx)
    budget = float(budget_s if budget_s is not None else
                   (ctx.tunables.get("finder", "bulk_load_seconds_per_run", default=240) or 240))
    t0 = time.monotonic()
    st = _load_state(ctx)
    if not st:
        today = ctx.now().date().isoformat()
        if ctx.db.kv_get("ch_bulk_checked") == today:
            return None
        ctx.db.kv_set("ch_bulk_checked", today)
        found = latest_parts(ctx)
        if not found:
            return None
        snap, urls = found
        if ctx.db.kv_get("ch_bulk_snapshot") == snap:
            return None
        prev = ctx.db.scalar("SELECT MAX(snapshot) FROM ch_bulk WHERE snapshot GLOB '[0-9][0-9][0-9][0-9]-*' "
                             "AND snapshot < ?", (snap,), default=None)
        st = {"snapshot": snap, "urls": urls, "part": 0, "row": 0, "rows": 0, "kept": 0, "seconds": 0.0,
              "prev": prev}
        ctx.db.log_event("ch_bulk_load_started", source="ch_bulk", data={"snapshot": snap, "parts": len(urls)})
    work = Path(ctx.settings.data_dir) / "ch_bulk"
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / "part.zip"                      # one part on disk at a time
    while st["part"] < len(st["urls"]) and time.monotonic() - t0 < budget:
        url = st["urls"][st["part"]]
        if ctx.db.kv_get("ch_bulk_file") != url or not tmp.exists() or tmp.stat().st_size == 0:
            if not _download(ctx, url, tmp):
                break                            # try again next run
            ctx.db.kv_set("ch_bulk_file", url)
        n = parse_zip(tmp, st["snapshot"], ctx.db, start_row=st["row"], deadline=t0 + budget,
                      prev_snapshot=st.get("prev"), codes=wanted_codes(subcontract=_sub_lane(ctx)))
        st["rows"] += n["rows"]
        st["kept"] += n["kept"]
        st["row"] = n["next_row"]
        if n["finished"]:
            st["part"] += 1
            st["row"] = 0
            tmp.write_bytes(b"")                 # keep disk use small
            ctx.db.kv_set("ch_bulk_file", "")
    st["seconds"] = round(st.get("seconds", 0.0) + time.monotonic() - t0, 1)
    if st["part"] >= len(st["urls"]):
        ctx.db.kv_set("ch_bulk_snapshot", st["snapshot"])
        ctx.db.kv_set(LOAD_KEY, "")
        st["done"] = True
        ctx.db.log_event("ch_bulk_loaded", source="ch_bulk", data={k: v for k, v in st.items() if k != "urls"})
    else:
        ctx.db.kv_set(LOAD_KEY, json.dumps(st))
        ctx.db.log_event("ch_bulk_progress", source="ch_bulk",
                         data={"snapshot": st["snapshot"], "part": st["part"] + 1, "of": len(st["urls"]),
                               "row": st["row"], "rows": st["rows"], "kept": st["kept"], "seconds": st["seconds"]})
    return st


def load_urgent(ctx, few: int = 1000) -> bool:
    """A monthly load is part-way and fewer than `few` rows wait in the queue: the load job should not wait its
    20 minutes while the checker runs short (main.py)."""
    if not ctx.db.kv_get(LOAD_KEY):
        return False
    try:
        return ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'", default=0) < few
    except Exception:
        return True


def load_job(ctx) -> dict | None:
    """Scheduler entry (find lane, every 20 min): move the monthly load on by <= 240 s, whatever the pipeline
    target says (it only fills the ch_bulk table)."""
    ctx.db.kv_set("ch_bulk_job_at", ctx.now().isoformat())
    try:
        return load_step(ctx)
    except Exception as e:
        ctx.db.log_event("source_error", source="ch_bulk", data={"error": type(e).__name__, "msg": str(e)[:200]})
        return None


def refresh(ctx, force: bool = False) -> dict | None:
    """Whole load in one go (manual / tests). force: load the latest snapshot even if it is already in."""
    if force:
        ctx.db.kv_set("ch_bulk_checked", "")
        ctx.db.kv_set("ch_bulk_snapshot", "")
    st = load_step(ctx, budget_s=10 ** 9)
    if not st or not st.get("done"):
        return None
    return {"rows": st["rows"], "kept": st["kept"], "parts": len(st["urls"]), "seconds": st["seconds"]}


# ---------------------------------------------------------------- discovery
def next_batch(db, off_segments: list[str], limit: int, factors: dict[str, float] | None = None,
               today: date | None = None) -> list:
    """The next `limit` waiting rows, best first: same rows, same order as
        SELECT b.* FROM ch_bulk b LEFT JOIN keywords k ON k.source='ch_bulk' AND k.query='bulk:'||b.sic||' '||b.area
        WHERE b.state='new' AND COALESCE(k.retired,0)=0 AND COALESCE(k.weight,1)>0 AND b.segment NOT IN (...)
        ORDER BY b.score*<age factor>*COALESCE(k.weight,1) DESC, b.company_no LIMIT ?
    but without sorting every waiting row (tens of thousands): the best `limit` rows of each (sic, area) group
    come off the ch_bulk_pick index (state, sic, area, score) and are ranked inside their group, then the groups are
    merged by score x age factor x weight. (Agent 11's speed fix, moved here from leadbot/tools/scale.py.) `factors`
    ({'sic area': x}, from group_factors) multiply each group's weight: groups with a better website hit rate go
    first. BLOCKB: the age factor (age_factor: 1.2 / 1.0 / 0.85) puts younger incorporations first - order only."""
    today = today or date.today()
    off = [o for o in off_segments if o and o != "-"] or ["-"]
    weights = {r["query"]: (r["weight"], r["retired"]) for r in
               db.all("SELECT query, weight, retired FROM keywords WHERE source='ch_bulk'")}
    groups = db.all("SELECT sic, area, MAX(score) AS top FROM ch_bulk WHERE state='new' GROUP BY sic, area")
    cand: list = []
    q = ",".join("?" * len(off))
    fx = factors or {}
    top_age = max(AGE_FACTORS)
    age = _age_sql(today)
    best = sorted((((g["top"] or 0) * top_age * w, g["sic"], g["area"], w) for g in groups
                   for w0, ret in [weights.get(f"bulk:{g['sic']} {g['area']}", (1, 0))] if not ret and (w0 or 0) > 0
                   for w in [w0 * fx.get(f"{g['sic']} {g['area']}", fx.get(f"sic:{g['sic']}", 1.0))] if w > 0),
                  key=lambda t: (t[0], t[1] or "", t[2] or ""))          # NULL sic/area safe
    for bound, sic, area, w in reversed(best):
        if len(cand) >= limit and bound < cand[limit - 1][0]:
            break                          # no row of this or any later group can make the top `limit`
        rows = db.all(f"SELECT * FROM ch_bulk WHERE state='new' AND sic IS ? AND area IS ? AND segment NOT IN ({q}) "
                      f"ORDER BY COALESCE(score, 0) * {age} DESC, company_no LIMIT ?", (sic, area, *off, limit))
        cand += [((r["score"] or 0) * age_factor(r["incorporated"], today) * w, r) for r in rows]
        cand.sort(key=lambda x: (-x[0], x[1]["company_no"]))
        del cand[limit:]
    return [r for _, r in cand]


def rescore(ctx) -> int:
    """Re-score waiting rows once per SCORE_VERSION (rows loaded before a scoring change)."""
    if ctx.db.kv_get("ch_bulk_score_version") == str(SCORE_VERSION):
        return 0
    today = ctx.now().date()
    upd = []
    for r in ctx.db.all("SELECT company_no, name, sic, area, care_of, incorporated FROM ch_bulk WHERE state='new'"):
        nm = r["care_of"] if r["sic"] == chm.RMC else r["name"]
        base = 3 if r["sic"] == chm.RMC else (guess.relevance(nm, r["sic"])[0] or 1)
        upd.append((score_of(base, nm, r["area"], r["incorporated"], today), r["company_no"]))
    ctx.db.conn.execute("BEGIN")
    ctx.db.conn.executemany("UPDATE ch_bulk SET score=? WHERE company_no=?", upd)
    ctx.db.conn.execute("COMMIT")
    ctx.db.kv_set("ch_bulk_score_version", str(SCORE_VERSION))
    return len(upd)


def _has_col(ctx, col: str) -> bool:
    try:
        return any(r["name"] == col for r in ctx.db.all("PRAGMA table_info(ch_bulk)"))
    except Exception:
        return False


def form_rates(ctx, days: int = 14) -> dict:
    """No-CAPTCHA form-ready share of the bulk firms the checker has finished, by SIC (from firms.keyword
    'bulk:<sic> <area>'): {'by_sic': {sic: [checked, form]}, 'overall': [checked, form]}."""
    from .keywords import FORM_OK, GOOD_STATUSES
    good = ",".join("?" * len(GOOD_STATUSES))
    out: dict = {"by_sic": {}, "overall": [0, 0]}
    for r in ctx.db.all(
            f"SELECT substr(f.keyword, 6, instr(substr(f.keyword, 6), ' ') - 1) AS sic, COUNT(*) AS n, "
            f"SUM(f.status IN ({good}) AND {FORM_OK}) AS forms FROM firms f WHERE f.source='ch_bulk' "
            "AND f.keyword LIKE 'bulk:% %' AND f.status NOT IN ('found','checking') "
            "AND f.created_at >= datetime('now', ?) GROUP BY sic", (*GOOD_STATUSES, f"-{days} days")):
        c = out["by_sic"].setdefault(r["sic"] or "-", [0, 0])
        c[0] += r["n"] or 0
        c[1] += r["forms"] or 0
        out["overall"][0] += r["n"] or 0
        out["overall"][1] += r["forms"] or 0
    return out


def hit_rates(ctx) -> dict:
    """Website hit rate of finished bulk rows (site found / looked up; rows done without a lookup, e.g. a 98000
    row whose agent was already looked up, are left out), by group: {'by': {dimension: {value:
    [done, hits]}}, 'groups': {'sic area': [done, hits]}, 'overall': [done, hits]}."""
    by: dict[str, dict] = {"SIC": {}, "area": {}, "postcode area": {}, "name": {}}
    groups: dict[str, list] = {}
    tot = [0, 0]
    looked = " AND skipped IS NULL" if _has_col(ctx, "skipped") else ""
    for r in ctx.db.all(f"SELECT sic, area, name, care_of, site IS NOT NULL AS hit FROM ch_bulk "
                        f"WHERE state='done'{looked}"):
        h = 1 if r["hit"] else 0
        nm = r["care_of"] if r["sic"] == chm.RMC else r["name"]
        for dim, val in (("SIC", r["sic"]), ("area", area_class(r["area"])), ("postcode area", r["area"]),
                         ("name", name_type(nm))):
            c = by[dim].setdefault(val or "-", [0, 0])
            c[0] += 1
            c[1] += h
        g = groups.setdefault(f"{r['sic']} {r['area']}", [0, 0])
        g[0] += 1
        g[1] += h
        tot[0] += 1
        tot[1] += h
    return {"by": by, "groups": groups, "overall": tot}


def group_factors(ctx, refresh_minutes: int = 60) -> dict[str, float]:
    """Per 'sic area' group: expected no-CAPTCHA form-ready firms per row looked up, against the bulk average
    (x0.2 .. x3), refreshed hourly; 0 = skipped. Before data every group is 1.0.
    Expected value = website hit rate x form-ready share of the SIC's checked firms (Ray only wants form leads).
    Hit rate: two-level smoothing (live 15 Dec: SIC 74909 12%, 68201 9%, 98000 ~1%, overall 5%): a group with few
    rows counts as its SIC's rate, and a SIC with few rows as the overall rate, so a weak SIC is held back in every
    postcode area at once and a strong one pushed forward. Form share: smoothed to the bulk rate over
    PRIOR_CHECKED firms. A group looked up DEAD_ROWS times with a hit rate under DEAD_RATE is skipped (0)."""
    raw = ctx.db.kv_get("bulk_group_factors")
    if raw:
        d = json.loads(raw)
        if d.get("at", "") > (ctx.now() - timedelta(minutes=refresh_minutes)).isoformat() and d.get("v") == 3:
            return d["f"]
    hr = hit_rates(ctx)
    fr = form_rates(ctx)
    done, hits = hr["overall"]
    f: dict[str, float] = {}
    if done >= 100 and hits:
        overall = hits / done
        fc, ff = fr["overall"]
        form_all = (ff / fc) if fc >= PRIOR_CHECKED and ff else None
        def form_of(sic):
            if form_all is None:
                return 1.0
            c, n = fr["by_sic"].get(sic, [0, 0])
            return ((n + PRIOR_CHECKED * form_all) / (c + PRIOR_CHECKED)) / form_all
        sic_rate = {sic: (sh + PRIOR_ROWS * overall) / (sd + PRIOR_ROWS)
                    for sic, (sd, sh) in hr["by"]["SIC"].items()}
        for g, (gd, gh) in hr["groups"].items():
            sic = g.split(" ", 1)[0]
            if gd >= DEAD_ROWS and gh / gd < DEAD_RATE:
                f[g] = 0.0
                continue
            rate = (gh + PRIOR_ROWS * sic_rate.get(sic, overall)) / (gd + PRIOR_ROWS)
            f[g] = round(min(3.0, max(0.2, rate / overall * form_of(sic))), 3)
        for sic, r in sic_rate.items():                    # groups with no finished rows yet: their SIC's factor
            f[f"sic:{sic}"] = round(min(3.0, max(0.2, r / overall * form_of(sic))), 3)
    ctx.db.kv_set("bulk_group_factors", json.dumps({"at": ctx.now().isoformat(), "v": 3, "f": f}))
    return f


def _kw(ctx, row) -> int:
    return keywords.ensure(ctx, f"bulk:{row['sic']} {row['area']}", "ch_bulk", row["segment"], row["area"])


def _agent_record(ctx, store: Store, row, force: bool = False) -> dict | None:
    """98000 row: the 'c/o' managing agent, from our own table if it's there (free), else the API. IMP1: the name is
    cleaned of the address Companies House keeps after it (agents.clean_label); force=True: a one-off retry."""
    from .agents import clean_label
    agent = clean_label(row["care_of"])
    norm = " ".join(name_tokens(agent or ""))
    if not norm or (ctx.db.kv_get(f"ch_agent:{norm}") and not force) or store.name_blocked(agent):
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


def slug_reguess(ctx, store: Store, max_new: int, workers: int = 16) -> list[int]:
    """LEAD3 F1 (guess.slug_on): rows looked up before without a website, tried once more on their full-name domains
    only, in R1 round 8's tier order (finder/slug_rerun.py: big agents, ICO, 68310, young 68209, 68320 with a sector
    word ... never 98000). -> new firm ids."""
    from . import slug_rerun
    return slug_rerun.run(ctx, store, max_new, workers)


def discover(ctx, store: Store, max_new: int) -> list[int]:
    """Bounded: the monthly load step (<= bulk_load_seconds_per_run) plus lookups, together at most
    finder.bulk_minutes_per_run (default 5) minutes, so the find lane is free again quickly."""
    ensure_table(ctx)
    t0 = time.monotonic()
    job_at = ctx.db.kv_get("ch_bulk_job_at")
    if not job_at or job_at < (ctx.now() - timedelta(hours=1)).isoformat():
        try:                                      # no separate load job running: do a load step here
            load_step(ctx)
        except Exception as e:                    # a failed monthly load must not stop today's discovery
            ctx.db.log_event("source_error", source="ch_bulk", data={"error": type(e).__name__, "msg": str(e)[:200]})
    ids: list[int] = []
    stats: dict = {}
    # Website finding is the bottleneck (live 15 Dec: 23,656 rows waiting): more lookups side by side. Each lookup is a
    # different firm's site; LookupCache keeps any one host to a request per second and DNS to 64 in flight.
    workers = max(int(ctx.tunables.get("finder", "guess_workers", default=8) or 8), BULK_WORKERS)
    if getattr(store, "topup", False):        # checker running short: more again
        workers = max(workers, int(ctx.tunables.get("finder", "guess_workers_topup", default=24) or 24))
    segs = ctx.tunables.get("segments", default={}) or {}
    off = [k for k, v in segs.items() if float((v or {}).get("weight", 0.5)) <= 0] or ["-"]
    if not _sub_lane(ctx):                        # LEAD3: contractors that subcontract - only while the lane is on
        off.append(SUB_SEGMENT)
    rescore(ctx)
    factors = group_factors(ctx)
    try:                                          # supply autopilot well behind: given-up groups back, last in line
        from ..supply import WIDEN_FLOOR, widen_on
        if widen_on(ctx):
            factors = {k: (v if v > 0 else WIDEN_FLOOR) for k, v in factors.items()}
    except Exception:
        pass
    try:                                          # biggest / growing / taking-over agents first (agents.py)
        from . import agents
        ids += agents.discover(ctx, store, max_new, workers)
    except Exception as e:
        ctx.db.log_event("source_error", source="ch_bulk:agents", data={"error": type(e).__name__,
                                                                         "msg": str(e)[:200]})
    try:                                          # ENH1: register file used up -> big block agents' websites
        from . import gap
        if gap.active(ctx) and len(ids) < max_new:
            ids += gap.agent_websites(ctx, store, max_new - len(ids))
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:gap", data={"error": type(e).__name__, "msg": str(e)[:200]})
    try:                                          # LEAD3: lost managing agents (3+ blocks, no firm) - link / look up
        from . import agent_relink
        if len(ids) < max_new:
            ids += agent_relink.run(ctx, store, max_new - len(ids), workers)
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:agent_relink",
                         data={"error": type(e).__name__, "msg": str(e)[:200]})
    try:                                          # LEAD3 F1: full-name domains of rows looked up before (switch off)
        from . import gap
        if guess.slug_on(ctx) and gap.active(ctx) and len(ids) < max_new:
            ids += slug_reguess(ctx, store, max_new - len(ids), workers)
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:slug", data={"error": type(e).__name__,
                                                                       "msg": str(e)[:200]})
    try:                                          # LEAD3: re-look-up of rows that got no site (limits finder.relook,
        from . import relook                      # OFF by default)
        if len(ids) < max_new:
            ids += relook.run(ctx, store, max_new - len(ids), workers)
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:relook", data={"error": type(e).__name__,
                                                                         "msg": str(e)[:200]})
    try:                                          # LEAD3 R2 round 9 card A: legal-page re-look (limits
        from . import legal_relook                # finder.legal_relook, OFF by default)
        if len(ids) < max_new:
            ids += legal_relook.run(ctx, store, max_new - len(ids), workers)
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:legal_relook", data={"error": type(e).__name__,
                                                                               "msg": str(e)[:200]})
    try:                                          # R2 round 9 card D: Brave name look-ups for the 'worth finding' pool
        from . import brave_pool                  # (limits finder.brave_pool_share, 0 = OFF)
        if len(ids) < max_new:
            ids += brave_pool.run(ctx, store, max_new - len(ids))
    except Exception as e:                        # noqa: BLE001
        ctx.db.log_event("source_error", source="ch_bulk:brave_pool", data={"error": type(e).__name__,
                                                                             "msg": str(e)[:200]})
    budget_s = 60 * float(ctx.tunables.get("finder", "bulk_minutes_per_run", default=5) or 5)

    def result(meta, g) -> None:        # one finished website lookup (caller's thread)
        r, rec, seg, ftype = meta
        chm._bump(stats, "looked_up")
        chm._bump(stats, "lookup_seconds", round(g.seconds, 1))
        if not g.site:
            return
        if (g.hints or {}).get("captcha"):
            kind = (g.hints or {}).get("captcha_kind") or "other"
            chm._bump(stats, f"captcha_{kind}")          # LEAD3 card B measure: widget in a form / script / bot wall
            from .slug_rerun import keep_captcha_sites
            if not (keep_captcha_sites(ctx) and guess.captcha_site_ok(g.hints)):
                chm._bump(stats, "skip_captcha_site")
                return
            chm._bump(stats, "kept_captcha_site")       # the checker decides form / email / none (never solved)
        if guess.trades_elsewhere(g.hints):
            chm._bump(stats, "skip_trades_elsewhere")
            return
        chm._bump(stats, "guessed")
        if g.reason.startswith("previous name"):
            chm._bump(stats, "guessed_prev_name")
        if young(r["incorporated"], ctx.now().date()):
            g.hints = {**(g.hints or {}), "young": True}
        inc = parse_day(r["incorporated"])
        if inc and (ctx.now().date() - inc).days <= 14:
            g.hints = {**(g.hints or {}), "new_company": True}
        kw_id = _kw(ctx, r)
        fid = store.add(name=rec["name"], website=g.site, source="ch_bulk", keyword=f"bulk:{r['sic']} {r['area']}",
                        segment=seg, firm_type=ftype, area=rec["town"], postcode=rec["postcode"],
                        company_no=rec["no"], hints=g.hints,
                        evidence={"proof": g.proof, "how": g.reason, "snapshot": r["snapshot"]})
        ctx.db.execute("UPDATE ch_bulk SET site=? WHERE company_no=?", (g.site, r["company_no"]))
        if fid:
            ids.append(fid)
            ctx.db.execute("UPDATE keywords SET found=found+1 WHERE id=?", (kw_id,))

    # LEAD3 16 Dec: a rolling pool (guess.LookupPool) instead of batches that wait for their slowest site: up to
    # `workers` lookups in flight, never more than firms still wanted, each result stored as it arrives. A row is
    # marked done only when its lookup starts (or it is skipped), so a row never started stays 'new'.
    pool = guess.LookupPool(ctx, workers)
    try:
        stop = False
        while not stop and len(ids) < max_new and not store.halt and time.monotonic() - t0 < budget_s:
            rows = next_batch(ctx.db, off, max(BATCH, workers * 6), factors)
            if not rows:
                break
            for r in rows:
                if store.halt or time.monotonic() - t0 >= budget_s or \
                        not pool.room(lambda: max_new - len(ids), result):
                    stop = True
                    break
                ctx.db.execute("UPDATE ch_bulk SET state='done', done_at=datetime('now') WHERE company_no=?",
                               (r["company_no"],))
                chm._bump(stats, "companies")
                if r["sic"] == chm.RMC:
                    rec = _agent_record(ctx, store, r)
                    if not rec:
                        chm._bump(stats, "skip_rmc")
                        ctx.db.execute("UPDATE ch_bulk SET skipped='agent seen' WHERE company_no=?",
                                       (r["company_no"],))
                        continue
                    seg, ftype = "core", "managing agent (c/o on an RMC's registered office)"
                else:
                    if store.name_blocked(r["name"]) or ctx.db.one("SELECT 1 FROM firms WHERE company_no=?",
                                                                   (r["company_no"],)):
                        chm._bump(stats, "skip_seen")
                        ctx.db.execute("UPDATE ch_bulk SET skipped='seen' WHERE company_no=?", (r["company_no"],))
                        continue
                    prev = json.loads(r["prev_names"]) if "prev_names" in r.keys() and r["prev_names"] else []
                    rec = {"name": r["name"], "no": r["company_no"], "postcode": r["postcode"],
                           "town": r["post_town"], "prev": prev}
                    seg = r["segment"]
                    ftype = chm.SIC.get(seg, {}).get(r["sic"]) or chm.SUBCONTRACT_SIC.get(r["sic"])
                pool.start((rec["name"], rec["no"], rec["postcode"], rec.get("prev") or []), (r, rec, seg, ftype))
        pool.drain(result)
    finally:
        pool.close()
    stats["lookups_peak"] = pool.peak
    stats["seconds"] = round(time.monotonic() - t0, 1)
    stats["new"] = len(ids)
    stats["left"] = ctx.db.scalar("SELECT COUNT(*) FROM ch_bulk WHERE state='new'", default=0)
    stats["rows_per_min"] = round(stats.get("companies", 0) / max(stats["seconds"] / 60, 1e-6), 1)
    chm._day_stats(ctx, {k: v for k, v in stats.items() if k not in ("left", "rows_per_min")}, prefix="finder_bulk_stats")
    ctx.db.log_event("ch_bulk_run", source="ch_bulk", data=stats)
    return ids
