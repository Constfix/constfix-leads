"""Who may be called: the call_consent table and Ray's upload (B4, 16 Dec). See leadbot/voice/__init__.py.

Ray's file (Mini App Settings -> 'AI calls: consent list', xlsx or csv) has the columns Number, What they do, Company,
Who to call, consent, and (16 Dec 23:14 Tbilisi) 'Internal agreement: do not mention AI during calls'. A row is imported
only when its consent cell says yes - or, in a list without a consent column, when its internal-agreement cell says
agreed (Ray: the firms agreed by a group poll). The consent source is recorded (Ray keeps the agreements):
CONSENT_SOURCE, or CONSENT_SOURCE_POLL for a row with the internal agreement. Numbers are stored in E.164 (+44...) in
the live database only - NEVER in git, logs, events or prompts; the app shows them masked (last 3 digits).

team_briefed (Ray 16 Dec 22:56 / 23:14 Tbilisi): everyone at the firm who might answer has agreed and been told that
ConstFix's caller (Sarah) is an automated assistant -> the opening need not say so (script.opening). Default false; set
ONLY from Ray: the internal-agreement column of his upload ('Agreed internally ...' -> source 'group poll, confirmed by
Ray'), an optional 'Team briefed' yes / no column, or the tick per firm in the app - with the date (a date column of
the list, else the upload day) and the source. Never inferred from anything else (not from what is said on a call).

Mobiles (+447 / 07...) are imported 'held': Ray's rule is never private persons' numbers, so a mobile is called only
after Ray marks it a company line (the tick in the app, or a 'Company line' column of his list saying yes). Ray can
also mark rows 'test' (calls.py --test-calls only calls those).

Ray 17 Dec 05:09 Tbilisi: his list now records the SIGNED CONTRACTS with every firm: 'Mutual agreement on AI
disclosure' ('Agreed by both parties: AI not announced at call start; confirmed if asked') and 'Contract signed: AI not
stated at call start; confirmed only if asked' ("Signed: don't open by saying I'm AI; say yes if asked"). Such a list
imports as consent (the contract column) + team_briefed (the mutual-agreement column; a contract column that is about
the AI line alone also counts), source 'signed contract, confirmed by Ray'. Asked, Sarah always says she is an AI.

Names of the people to ask for are never stored (Ray 17 Dec: they are under NDA, never put into any system): 'Who to
call' keeps the role only - 'Stephen Example (founder)' -> 'founder', 'Office' -> 'Office', a bare name -> nothing
(who_role). Rows stored before this are cleaned the same way when read (session, app, hand-off) and on the next upload.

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
CONSENT_SOURCE_POLL = "Ray confirmed 16 Dec 2026 (partner list + group poll)"
POLL_SOURCE = "group poll, confirmed by Ray"
CONSENT_DATE = "2026-12-16"
# Ray 17 Dec 2026 05:09 Tbilisi: the signed contracts (his list's 'Contract signed ...' column)
CONSENT_SOURCE_CONTRACT = "Ray confirmed 17 Dec 2026 (signed contract: AI not announced at call start, confirmed if asked)"
CONTRACT_SOURCE = "signed contract, confirmed by Ray"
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
  last_outcome TEXT,
  team_briefed INTEGER NOT NULL DEFAULT 0,   -- Ray: everyone who may answer knows the caller is an automated assistant
  team_briefed_date TEXT,                    -- the list's date, else the day Ray uploaded / ticked it
  team_briefed_source TEXT                   -- 'group poll, confirmed by Ray' / "Ray's upload" / 'Ray (app tick)'
);
"""
# Ray 16 Dec 22:56 Tbilisi: columns added to a table that already exists (ALTER TABLE, default false)
ADDED = (("team_briefed", "INTEGER NOT NULL DEFAULT 0"), ("team_briefed_date", "TEXT"), ("team_briefed_source", "TEXT"))
YES = re.compile(r"(?i)^\s*(?:y|yes|true|1|x|✓|✔|consent(?:ed)?|agreed|ok)\s*\.?\s*$")
NO = re.compile(r"(?i)^\s*(?:n|no|false|0|not yet|×|✗)\s*\.?\s*$")
NOT_AGREED = re.compile(r"(?i)\b(?:not|never|no)\b[\s-]*(?:yet\s+)?agree|\bdisagree|\brefused\b|\bdeclined\b")
# Ray 16 Dec 23:14: 'Internal agreement: do not mention AI during calls' (matched loosely) - or a 'Team briefed' column
BRIEF_HEAD = re.compile(r"(?i)internal(?:ly)?\W+agree|\b(?:do not|don'?t|never|not to) (?:mention|say|disclose)\W+"
                        r"(?:the\s+)?(?:ai|a\.i\.)\b|\bbriefed\b|\bteam (?:told|informed|aware)\b|"
                        # Ray 17 Dec: 'Mutual agreement on AI disclosure'
                        r"\bmutual(?:ly)?\W+agree|\bagree\w*\W+(?:on\W+|about\W+)?(?:the\W+)?(?:ai|a\.i\.)\W+disclos|"
                        r"\b(?:ai|a\.i\.)\W+disclosure\b")
POLL_HEAD = re.compile(r"(?i)internal|mention|disclose")
# Ray 17 Dec: 'Contract signed: AI not stated at call start; confirmed only if asked' (the consent column of his list)
CONTRACT_HEAD = re.compile(r"(?i)\bcontracts?\W+(?:\w+\W+)?signed\b|\bsigned\W+(?:a\W+|the\W+)?contracts?\b")
CONTRACT_AI_HEAD = re.compile(r"(?i)\b(?:ai|a\.i\.)\b")
SIGNED = re.compile(r"(?i)^\W*(?:contract\W+)?signed\b|\bcontract\W+signed\b|\bsigned\W+(?:by\W+both|contract)\b")
NOT_SIGNED = re.compile(r"(?i)\b(?:not|never)\W+(?:yet\W+|been\W+)?signed\b|\bunsigned\b|\bawaiting\W+(?:a\W+)?"
                        r"signature|\bno\W+contract\b")
DATE_HEAD = re.compile(r"(?i)^\W*(?:date|poll date|date of (?:the )?(?:poll|agreement)|agreement date|date agreed|"
                       r"agreed on|briefed on|date briefed)\W*$")
COMPANY_LINE_HEAD = re.compile(r"(?i)company line|business (?:line|mobile|number)|line type|work mobile")
# the order matters: a column is taken by the first key whose header test it passes ('Company line' is not the
# company, 'Internal agreement ...' is never the consent column)
COLUMNS = (
    ("team_briefed", BRIEF_HEAD),
    ("company_line", COMPANY_LINE_HEAD),
    ("number", re.compile(r"(?i)number|phone|tel|mobile|landline")),
    ("briefed_date", DATE_HEAD),
    ("what_they_do", re.compile(r"(?i)what they do|what|business|activity|type")),
    ("company", re.compile(r"(?i)company|firm|organi[sz]ation")),
    ("who", re.compile(r"(?i)who|contact|name|ask for")),
    ("consent", re.compile(r"(?i)consent|agreed|opt.?in|" + CONTRACT_HEAD.pattern[4:])),
)


def agreed(v: str | None) -> bool | None:
    """An internal-agreement / team-briefed / contract cell: True ('Agreed internally: do not mention AI during calls',
    'Agreed by both parties: ...', "Signed: don't open by saying I'm AI ...", 'yes'), False ('no', 'not agreed', 'not
    signed', 'unsigned'), None (blank)."""
    t = " ".join(str(v or "").split())
    if not t:
        return None
    if NO.match(t) or NOT_AGREED.search(t) or NOT_SIGNED.search(t):
        return False
    return bool(YES.match(t) or re.match(r"(?i)^\W*agreed?\b", t) or re.search(r"(?i)\bagreed internally\b", t)
                or SIGNED.search(t))      # Ray 17 Dec: "Signed: don't open by saying I'm AI; say yes if asked"


def day_of(v) -> str | None:
    """A list's date cell -> 'YYYY-MM-DD' (2026-12-16, 16/12/2026, 16.12.2026, 16 Dec 2026, an Excel day number),
    else None."""
    t = " ".join(str(v or "").split())
    if not t:
        return None
    m = re.match(r"^(20[2-3]\d)-(\d{1,2})-(\d{1,2})", t)
    d = None
    try:
        if m:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        elif m := re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](20[2-3]\d)$", t):
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        elif m := re.match(r"^(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(20[2-3]\d)$", t):
            mon = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
            d = date(int(m.group(3)), mon.index(m.group(2).lower()) + 1, int(m.group(1)))
        elif re.fullmatch(r"4[5-9]\d{3}(?:\.0)?", t):                # an Excel day number (2023-2036)
            from datetime import timedelta
            d = date(1899, 12, 30) + timedelta(days=int(float(t)))
    except (ValueError, IndexError):
        return None
    return d.isoformat() if d else None


class UploadError(ValueError):
    pass


def ensure(db) -> None:
    db.executescript(SCHEMA)
    have = {r[1] for r in db.all("PRAGMA table_info(call_consent)")}
    for col, decl in ADDED:
        if col not in have:
            db.execute(f"ALTER TABLE call_consent ADD COLUMN {col} {decl}")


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


def norm_any_number(raw) -> str | None:
    """Ray's own test phone, any country: '+995 5xx ...' / '00995...' / a UK number -> E.164, else None. Used ONLY
    for the Settings test phone (firms on the consent list stay UK numbers: norm_number). Ray 17 Dec 12:57: 020 8144
    8113 (Sulkhan's phone) MAY be the test phone - the caller ID and Ray's own number are the same line, so he could
    not answer his own test call. It stays barred as a caller ID, from the consent list and from all outreach."""
    s = str(raw or "").strip()
    uk = norm_number(s) if not s.startswith(("+", "00")) or s.replace(" ", "").startswith(("+44", "0044")) else None
    if uk:
        return uk
    d = re.sub(r"\D", "", s)
    if s.startswith("00"):
        d = d[2:]
    if not s.startswith(("+", "00")) or not re.fullmatch(r"[1-9]\d{7,14}", d):
        return None
    return "+" + d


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
        poll = "team_briefed" in cols and POLL_HEAD.search(str(r[cols["team_briefed"]] or ""))
        chead = str(r[cols["consent"]] or "") if "consent" in cols else ""
        contract = bool(CONTRACT_HEAD.search(chead))
        if "number" in cols and ("consent" in cols or poll):
            # Ray 17 Dec: a signed-contract column that is about the AI line ('AI not stated at call start') also
            # briefs the firm when the list has no separate agreement column
            return i, {**cols, "_poll": bool(poll) and not contract, "_contract": contract,
                       "_contract_ai": contract and bool(CONTRACT_AI_HEAD.search(chead))}
    return None


# Ray 17 Dec: the names of the people to ask for are under NDA - never stored, never in a prompt; the role only
ROLE_WORDS = frozenset("""
office reception receptionist switchboard main line front desk general enquiries enquiry team admin administration
director directors managing md ceo coo cfo founder founders co-founder cofounder owner owners proprietor partner partners
principal chairman chair head of property properties block estate estates manager managers management operations ops
maintenance repairs contractor contractors procurement purchasing accounts finance facilities facility senior lead
company secretary pm agent agents lettings sales customer services service residential commercial portfolio
asset assets building buildings compliance health safety technical surveyor surveyors any whoever answers the and a an
""".split())


def who_role(v) -> str:
    """'Stephen Example (founder)' -> 'founder'; 'Office' -> 'Office'; 'Co-founder & MD' kept; a bare name -> ''.
    Only role words are ever kept (ROLE_WORDS): a personal name is never stored or put in a prompt."""
    t = " ".join(str(v or "").split())
    if not t:
        return ""
    m = re.search(r"\(([^()]{1,60})\)", t)
    cand = m.group(1) if m else t
    words = [w for w in re.split(r"[\s/,&+]+", cand.strip(" -.")) if w]
    ok = bool(words) and all(w.lower().strip(".-'") in ROLE_WORDS or w in ("-", "&") for w in words)
    return cand.strip()[:60] if ok else ""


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
        raise UploadError("No 'Number' and 'consent' (or 'Internal agreement') columns found in the first rows.")
    h, cols = head
    poll = cols.pop("_poll")
    contract, contract_ai = cols.pop("_contract"), cols.pop("_contract_ai")
    out = {"rows": 0, "imported": 0, "updated": 0, "held_mobiles": 0, "no_consent": 0, "bad_number": 0,
           "withdrawn_kept": 0, "team_briefed": 0}
    stamp = _now()
    today = stamp[:10]

    def cell(r, k):
        i = cols.get(k)
        v = r[i] if i is not None and i < len(r) else ""
        return " ".join(str(v if v is not None else "").split())[:120]
    with ctx.db.transaction():
        for r in rows[h + 1:]:
            if not r or not any(str(x or "").strip() for x in r):
                continue
            out["rows"] += 1
            briefed = agreed(cell(r, "team_briefed"))    # only Ray's own column says so; blank = unchanged
            if "consent" in cols:
                ok = bool(YES.match(cell(r, "consent"))) or agreed(cell(r, "consent")) is True
            else:
                ok = poll and briefed is True
            if not ok:
                out["no_consent"] += 1
                continue
            num = norm_number(cell(r, "number"))
            if not num:
                out["bad_number"] += 1
                continue
            if contract and contract_ai and "team_briefed" not in cols:
                briefed = True                           # the contract itself says: AI not stated at call start
            src = CONTRACT_SOURCE if contract else (POLL_SOURCE if poll else "Ray's upload")
            day = day_of(cell(r, "briefed_date")) or today
            source = (CONSENT_SOURCE_CONTRACT if contract else
                      CONSENT_SOURCE_POLL if (poll and briefed) else CONSENT_SOURCE)
            who = who_role(cell(r, "who")) if "who" in cols else None
            cline = "company_line" in cols and (agreed(cell(r, "company_line")) or bool(
                re.search(r"(?i)\b(?:company|business|work|office)\b", cell(r, "company_line")) and not
                NO.match(cell(r, "company_line"))))
            old = ctx.db.one("SELECT * FROM call_consent WHERE number=?", (num,))
            if old is not None:
                if old["state"] == "withdrawn":
                    out["withdrawn_kept"] += 1           # an upload never brings back a withdrawn number
                    continue
                ctx.db.execute("UPDATE call_consent SET company=?, what_they_do=?, who=?, consent_source=? WHERE id=?",
                               (cell(r, "company") or old["company"], cell(r, "what_they_do") or old["what_they_do"],
                                (who if who is not None else who_role(old["who"])) or None,    # never a name
                                source if source in (CONSENT_SOURCE_POLL, CONSENT_SOURCE_CONTRACT)
                                else old["consent_source"], old["id"]))
                if briefed is not None and int(briefed) != old["team_briefed"]:
                    _set_briefed(ctx, old["id"], briefed, src, day, by)
                if cline and old["line"] == "mobile" and not old["company_line"]:
                    ctx.db.execute("UPDATE call_consent SET company_line=1, state='ok' WHERE id=?", (old["id"],))
                out["team_briefed"] += bool(briefed)
                out["updated"] += 1
                continue
            line = line_of(num)
            state = "held" if line == "mobile" and not cline else "ok"
            out["held_mobiles"] += state == "held"
            ctx.db.execute("INSERT INTO call_consent(number, company, what_they_do, who, consent_source, consent_date, "
                           "line, company_line, state, imported_at, imported_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (num, cell(r, "company") or None, cell(r, "what_they_do") or None, who or None,
                            source, CONSENT_DATE, line, int(bool(cline)), state, stamp, by[:60]))
            if briefed:
                _set_briefed(ctx, ctx.db.scalar("SELECT id FROM call_consent WHERE number=?", (num,)), True, src, day,
                             by)
            out["team_briefed"] += bool(briefed)
            out["imported"] += 1
    ctx.db.log_event("voice_consent_import", None, "voice", {**out, "by": by[:60]})     # counts only, no numbers
    return out


def upload(ctx, name: str, b64: str, by: str = "Ray") -> dict:
    try:
        data = base64.b64decode(str(b64 or ""), validate=False)
    except (ValueError, TypeError):
        raise UploadError("The file didn't arrive in one piece. Try again.") from None
    return import_rows(ctx, rows_from_upload(name, data), by)


def _set_briefed(ctx, cid: int, value: bool, source: str, day: str | None, by: str) -> None:
    """Ray's word that everyone at the firm who may answer knows the caller is an automated assistant (or no longer)."""
    ctx.db.execute("UPDATE call_consent SET team_briefed=?, team_briefed_date=?, team_briefed_source=? WHERE id=?",
                   (int(value), (day or _now()[:10]) if value else None, source[:80] if value else None, cid))
    ctx.db.log_event("voice_consent_mark", None, "voice", {"id": cid, "team_briefed": bool(value), "by": by[:60],
                                                           "source": source[:80]})


def mark(ctx, cid: int, what: str, value: bool, by: str = "Ray") -> dict:
    """Ray's taps: 'company_line' (a mobile that is a company line -> callable), 'test' (for --test-calls) or
    'team_briefed' (everyone who may answer was told the caller is an automated assistant: the opening need not
    say so)."""
    ensure(ctx.db)
    if what not in ("company_line", "test", "team_briefed"):
        raise UploadError("Unknown mark.")
    r = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,))
    if r is None:
        raise UploadError("No such row.")
    if what == "company_line":
        state = r["state"]
        if state != "withdrawn" and r["line"] == "mobile":
            state = "ok" if value else "held"
        ctx.db.execute("UPDATE call_consent SET company_line=?, state=? WHERE id=?", (int(value), state, cid))
    elif what == "team_briefed":
        _set_briefed(ctx, cid, bool(value), f"{by[:40]} (app tick)", None, by)
        return row_view(ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))
    else:
        ctx.db.execute("UPDATE call_consent SET test=? WHERE id=?", (int(value), cid))
    ctx.db.log_event("voice_consent_mark", None, "voice", {"id": cid, what: bool(value), "by": by[:60]})
    return row_view(ctx.db.one("SELECT * FROM call_consent WHERE id=?", (cid,)))


TEST_PHONE_NAME = "Ray (test phone)"                     # calls.sync_test_phone's company for the Settings phone
TEST_LIFT_MARK = "Ray's own test phone (Settings), not a firm - lifted"


def own_test_phone(r) -> bool:
    """TESTPHONE 17 Dec: this consent row is Ray's own phone from the Settings page (VOICE_TEST_NUMBER, line 'test')
    - not a firm, never on a call list."""
    import os
    try:
        return r is not None and r["line"] == "test" and r["number"] == norm_any_number(os.environ.get("VOICE_TEST_NUMBER"))
    except (KeyError, IndexError, TypeError):
        return False


def lift_test_phone_blocks(ctx, r) -> list[int]:
    """TESTPHONE 17 Dec (test call #16, 17:32 UK: Ray read Sarah's own 'if you'd rather we didn't call again' back to
    her and she took it as an opt-out): Ray's own Settings phone is not a firm, so a do-not-call on its number or on
    the name 'Ray (test phone)' is lifted and the row is callable again. The name block mattered beyond test calls:
    its words ('ray', 'test phone') also blocked firms with those words in their names. Suppression rows are marked
    cleared (never deleted) and the lift is logged (row id and suppression ids only - never the number)."""
    if not own_test_phone(r):
        return []
    d = "".join(ch for ch in str(r["number"]) if ch.isdigit())
    values = {d, "0" + d[2:]} if d.startswith("44") else {d}
    rows = ctx.db.all("SELECT id FROM suppression WHERE cleared IS NULL AND ((kind='phone' AND value IN (%s)) OR "
                      "(kind='name' AND value=?))" % ",".join("?" * len(values)),
                      (*sorted(values), TEST_PHONE_NAME.lower()))
    ids = [x["id"] for x in rows]
    for sid in ids:
        ctx.db.execute("UPDATE suppression SET cleared=? WHERE id=? AND cleared IS NULL", (TEST_LIFT_MARK, sid))
    was = r["state"]
    if was == "withdrawn" or r["withdrawn_at"]:          # withdrawn_why stays as the record of what happened
        ctx.db.execute("UPDATE call_consent SET state='ok', withdrawn_at=NULL WHERE id=?", (r["id"],))
    if ids or was == "withdrawn" or r["withdrawn_at"]:
        ctx.db.log_event("voice_test_phone_unblocked", None, "voice", {"id": r["id"], "suppression_ids": ids,
                                                                        "state_was": was})
    return ids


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
    return {"id": r["id"], "number": mask(r["number"]), "company": r["company"] or "", "who": who_role(r["who"]),
            "what": r["what_they_do"] or "", "line": r["line"], "state": r["state"],
            "company_line": bool(r["company_line"]), "test": bool(r["test"]), "attempts": r["attempts"],
            "last_outcome": r["last_outcome"] or "",
            "team_briefed": bool(r["team_briefed"]) if "team_briefed" in r.keys() else False,
            "team_briefed_date": (r["team_briefed_date"] or "") if "team_briefed_date" in r.keys() else "",
            "team_briefed_source": (r["team_briefed_source"] or "") if "team_briefed_source" in r.keys() else ""}


def listing(ctx, limit: int = 400) -> dict:
    ensure(ctx.db)
    rows = ctx.db.all("SELECT * FROM call_consent ORDER BY CASE state WHEN 'held' THEN 0 WHEN 'ok' THEN 1 ELSE 2 END, "
                      "company, id LIMIT ?", (limit,))
    counts = {r["state"]: r["n"] for r in ctx.db.all("SELECT state, COUNT(*) n FROM call_consent GROUP BY state")}
    return {"rows": [row_view(r) for r in rows], "counts": counts, "source": CONSENT_SOURCE}
