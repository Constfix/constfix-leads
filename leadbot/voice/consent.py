"""Who may be called: the call_consent table and Ray's upload (B4, 16 Dec). See leadbot/voice/__init__.py.

Ray's file (Mini App Settings -> 'AI calls: consent list', xlsx or csv) has the columns Number, What they do, Company,
Who to call, consent. A row is imported only when its consent cell says yes; the consent source is recorded as
CONSENT_SOURCE (Ray keeps the agreements). Numbers are stored in E.164 (+44...) in the live database only - NEVER in
git, logs, events or prompts; the app shows them masked (last 3 digits).

Mobiles (+447 / 07...) are imported 'held': Ray's rule is never private persons' numbers, so a mobile is called only
after Ray marks it a company line in the app. Ray can also mark rows 'test' (calls.py --test-calls only calls those).

A withdrawal (on a call: 'we never agreed' / 'don't call' / 'remove us', or by Ray) marks the row withdrawn for good
and adds the number AND the company name to the suppression table the send gate uses (no call, form or email again).
Nothing is ever deleted; an upload never brings back a withdrawn row.
"""
from __future__ import annotations

import base64
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

CONSENT_SOURCE = "Ray confirmed 16 Dec 2026 (partner list)"
CONSENT_DATE = "2026-12-16"
MAX_UPLOAD = 1_500_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS call_consent (
  id INTEGER PRIMARY KEY,
  number TEXT NOT NULL UNIQUE,      -- E.164 (+44...): live database only, never in git / logs / events / prompts
  company TEXT,
  what_they_do TEXT,
  who TEXT,                         -- who to ask for
  consent_source TEXT NOT NULL,
  consent_date TEXT,
  line TEXT NOT NULL,               -- landline | mobile | other
  company_line INTEGER NOT NULL DEFAULT 0,   -- Ray marked a mobile as a company line
  test INTEGER NOT NULL DEFAULT 0,           -- Ray marked it for --test-calls
  state TEXT NOT NULL,              -- ok | held (a mobile not yet marked) | withdrawn
  imported_at TEXT NOT NULL,
  imported_by TEXT,
  withdrawn_at TEXT,
  withdrawn_why TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  last_attempt_at TEXT,
  last_outcome TEXT
);
"""
YES = re.compile(r"(?i)^\s*(?:y|yes|true|1|x|✓|✔|consent(?:ed)?|agreed|ok)\s*\.?\s*$")
COLUMNS = (
    ("number", re.compile(r"(?i)number|phone|tel|mobile|landline")),
    ("what_they_do", re.compile(r"(?i)what they do|what|business|activity|type")),
    ("company", re.compile(r"(?i)company|firm|organi[sz]ation")),
    ("who", re.compile(r"(?i)who|contact|name|ask for")),
    ("consent", re.compile(r"(?i)consent|agreed|opt.?in")),
)


class UploadError(ValueError):
    pass


def ensure(db) -> None:
    db.executescript(SCHEMA)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def norm_number(raw) -> str | None:
    """A UK number in E.164 ('+442032908568'), else None. Accepts 020 ..., +44 (0)20 ..., 0044 ..., 44..., and a
    spreadsheet's 2032908568 (leading 0 lost)."""
    s = str(raw or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d+\.0", s):                       # a number cell read as a float
        s = s[:-2]
    d = re.sub(r"\D", "", s.replace("(0)", ""))
    if d.startswith("0044"):
        d = d[4:]
    elif d.startswith("44") and len(d) >= 12:
        d = d[2:]
    elif d.startswith("0"):
        d = d[1:]
    if not re.fullmatch(r"[1-9]\d{8,9}", d):
        return None
    if d.startswith(("70", "76", "9", "87")):            # personal numbering / pagers / premium / special: never
        return None
    return "+44" + d


def line_of(e164: str) -> str:
    return "mobile" if e164.startswith("+447") else ("landline" if e164[3:4] in ("1", "2", "3") else "other")


def mask(e164: str | None) -> str:
    """'+44 •• •••• •568': enough for Ray to tell rows apart, never the number."""
    return f"+44 •• •••• •{(e164 or '')[-3:]}" if e164 else ""


def is_mobile(e164: str | None) -> bool:
    return bool(e164) and e164.startswith("+447")


def _header(rows: list) -> tuple[int, dict] | None:
    for i, r in enumerate(rows[:10]):
        cols: dict[str, int] = {}
        for key, rx in COLUMNS:
            for j, h in enumerate(r or []):
                if j not in cols.values() and rx.search(str(h or "")) and key not in cols:
                    cols[key] = j
                    break
        if "number" in cols and "consent" in cols:
            return i, cols
    return None


def rows_from_upload(name: str, data: bytes) -> list:
    """The file's rows (csv or xlsx), read in a temporary file that is removed straight away."""
    from ..finder.rsh import rows_of
    if not data or len(data) > MAX_UPLOAD:
        raise UploadError("The file is empty or too big (1.5 MB at most).")
    suffix = ".xlsx" if data[:2] == b"PK" else ".csv"
    with tempfile.TemporaryDirectory(prefix="consent_") as tmp:
        p = Path(tmp) / ("upload" + suffix)
        p.write_bytes(data)
        try:
            return [r for r in rows_of(p) if r is not None]
        except Exception as e:                           # noqa: BLE001
            raise UploadError(f"The file couldn't be read ({type(e).__name__}). Save it as .xlsx or .csv.") from None


def import_rows(ctx, rows: list, by: str = "Ray") -> dict:
    """Ray's rows -> call_consent. Counts back (never a number)."""
    ensure(ctx.db)
    head = _header(rows)
    if head is None:
        raise UploadError("No 'Number' and 'consent' columns found in the first rows.")
    h, cols = head
    out = {"rows": 0, "imported": 0, "updated": 0, "held_mobiles": 0, "no_consent": 0, "bad_number": 0,
           "withdrawn_kept": 0}
    stamp = _now()

    def cell(r, k):
        i = cols.get(k)
        v = r[i] if i is not None and i < len(r) else ""
        return " ".join(str(v if v is not None else "").split())[:120]
    with ctx.db.transaction():
        for r in rows[h + 1:]:
            if not r or not any(str(x or "").strip() for x in r):
                continue
            out["rows"] += 1
            if not YES.match(cell(r, "consent")):
                out["no_consent"] += 1
                continue
            num = norm_number(cell(r, "number"))
            if not num:
                out["bad_number"] += 1
                continue
            old = ctx.db.one("SELECT * FROM call_consent WHERE number=?", (num,))
            if old is not None:
                if old["state"] == "withdrawn":
                    out["withdrawn_kept"] += 1           # an upload never brings back a withdrawn number
                    continue
                ctx.db.execute("UPDATE call_consent SET company=?, what_they_do=?, who=? WHERE id=?",
                               (cell(r, "company") or old["company"], cell(r, "what_they_do") or old["what_they_do"],
                                cell(r, "who") or old["who"], old["id"]))
                out["updated"] += 1
                continue
            line = line_of(num)
            state = "held" if line == "mobile" else "ok"
            out["held_mobiles"] += state == "held"
            ctx.db.execute("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, "
                           "line, state, imported_at, imported_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (num, cell(r, "company") or None, cell(r, "what_they_do") or None, cell(r, "who") or None,
                            CONSENT_SOURCE, CONSENT_DATE, line, state, stamp, by[:60]))
            out["imported"] += 1
    ctx.db.log_event("voice_consent_import", None, "voice", {**out, "by": by[:60]})     # counts only, no numbers
    return out


def upload(ctx, name: str, b64: str, by: str = "Ray") -> dict:
    try:
        data = base64.b64decode(str(b64 or ""), validate=False)
    except (ValueError, TypeError):
        raise UploadError("The file didn't arrive in one piece. Try again.") from None
    return import_rows(ctx, rows_from_upload(name, data), by)


def mark(ctx, cid: int, what: str, value: bool, by: str = "Ray") -> dict:
    """Ray's taps: 'company_line' (a mobile that is a company line -> callable) or 'test' (for --test-calls)."""
    ensure(ctx.db)
    if what not in ("company_line", "test"):
        raise UploadError("Unknown mark.")
    r = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    if r is None:
        raise UploadError("No such row.")
    if what == "company_line":
        state = r["state"]
        if state != "withdrawn" and r["line"] == "mobile":
            state = "ok" if value else "held"
        ctx.db.execute("UPDATE call_consent SET company_line=?, state=? WHERE id=?", (int(value), state, cid))
    else:
        ctx.db.execute("UPDATE call_consent SET test=? WHERE id=?", (int(value), cid))
    ctx.db.log_event("voice_consent_mark", None, "voice", {"id": cid, what: bool(value), "by": by[:60]})
    return row_view(ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))


def withdraw(ctx, cid: int, why: str, source: str = "voice") -> None:
    """Consent withdrawn for good: the row is marked, and the number + the company name go on the suppression list
    the send gate uses (no call, form or email again). Never deleted."""
    ensure(ctx.db)
    r = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    if r is None:
        return
    ctx.db.execute("UPDATE call_consent SET state='withdrawn', withdrawn_at=COALESCE(withdrawn_at, ?), "
                   "withdrawn_why=COALESCE(withdrawn_why, ?) WHERE id=?", (_now(), why[:200], cid))
    ctx.db.suppress("phone", r["number"].lstrip("+"), f"do not call: {why[:120]}", source)
    if r["company"]:
        ctx.db.suppress("name", r["company"], f"asked us not to call / contact them ({why[:80]})", source)
    ctx.db.log_event("voice_consent_withdrawn", None, "voice", {"id": cid, "why": why[:200]})


def suppressed(ctx, r) -> str | None:
    """Why this row may not be called because of our own lists (do-not-contact, clients, earlier 'no'), else None."""
    if ctx.db.is_suppressed("phone", r["number"].lstrip("+")) or ctx.db.is_suppressed("phone", "0" + r["number"][3:]):
        return "number on the do-not-contact list"
    if r["company"]:
        try:
            from ..finder.store import Store
            if Store(ctx).name_blocked(r["company"]):
                return "company on the do-not-contact / client list"
        except Exception:                                # noqa: BLE001 - a list check that fails stops the call
            return "do-not-contact check failed"
    return None


def expired(r, max_days: int, today: date) -> bool:
    try:
        return (today - date.fromisoformat(str(r["consent_date"])[:10])).days > max_days
    except (TypeError, ValueError):
        return True


def row_view(r) -> dict:
    return {"id": r["id"], "number": mask(r["number"]), "company": r["company"] or "", "who": r["who"] or "",
            "what": r["what_they_do"] or "", "line": r["line"], "state": r["state"],
            "company_line": bool(r["company_line"]), "test": bool(r["test"]), "attempts": r["attempts"],
            "last_outcome": r["last_outcome"] or ""}


def listing(ctx, limit: int = 400) -> dict:
    ensure(ctx.db)
    rows = ctx.db.all("SELECT * FROM call_consent ORDER BY CASE state WHEN 'held' THEN 0 WHEN 'ok' THEN 1 ELSE 2 END, "
                      "company, id LIMIT ?", (limit,))
    counts = {r["state"]: r["n"] for r in ctx.db.all("SELECT state, COUNT(*) n FROM call_consent GROUP BY state")}
    return {"rows": [row_view(r) for r in rows], "counts": counts, "source": CONSENT_SOURCE}
