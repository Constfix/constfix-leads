"""ConstFix company profile for registration forms: shipped facts + Ray's one-time questionnaire answers.

Facts come from config/company_profile.yaml (each with its source). Ray's answers live in the bot's own database
(kv 'company_profile', owner-only: only Ray's Telegram chat can set them) and override the shipped facts.
Nothing that looks like a bank detail, UTR, NI / passport / licence number, date of birth or password is ever saved:
`sensitive_problem` refuses it, whichever question it was typed into.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PROFILE_FILE = ROOT / "config" / "company_profile.yaml"
DOCS_DIR = ROOT / "docs" / "company"
KV_KEY = "company_profile"
KV_SKIPPED = "company_profile_skipped"
WRONG_COMPANY_NUMBERS = ("07618138",)   # printed on the SafeContractor certificate by mistake: never used anywhere

NEVER_STORED = ("bank account numbers", "sort codes", "IBAN / BIC", "UTR (tax reference)", "passwords",
                "National Insurance, passport or driving-licence numbers", "dates of birth")


@dataclass(frozen=True)
class Question:
    key: str
    ask: str
    hint: str = ""
    optional: bool = False
    kind: str = "text"            # text | int | year | vat


QUESTIONS = [
    Question("vat_number", "What is ConstFix's VAT number?", "e.g. GB 123 4567 89 (it's public: it goes on invoices)",
             kind="vat"),
    Question("year_established", "What year did ConstFix start trading?", "a year, e.g. 2020", kind="year"),
    Question("staff_count", "How many people work for ConstFix (staff and regular operatives)?",
             "a number, e.g. 35. Facts on file say '30+ tradespeople behind a lead team of 5'", kind="int"),
    Question("trades_confirm", "Which trades should registration forms tick? Reply 'ok' to use the list on file, or "
             "send your own list.", "on file: the services in your capability statement"),
    Question("areas_confirm", "Which areas do you cover? Reply 'ok' for the wording on file, or send your own.",
             "on file: London and the towns within about an hour of it (+ the counties around London)"),
    Question("response_time", "What should forms say about response times (emergency and routine)?",
             "e.g. 'Emergencies: same day where possible. Routine: within 3 working days.' The bot never "
             "promises anything you haven't written here"),
    Question("hs_contact_confirm", "Who is the health & safety contact (name and role)? Reply 'ok' to use: "
             "Sulkhan Bordzger, Senior Manager.", ""),
    Question("references", "Any client references a firm may contact (company + contact person who agreed)? "
             "Reply 'skip' if none.", "e.g. 'Urang – Jane Smith, Property Manager, jane@urang.co.uk'",
             optional=True),
    Question("turnover_band", "Annual turnover band (optional), e.g. 'under £1m' or '£1m–£2m'. Reply 'skip' to leave "
             "it blank.", "", optional=True),
    Question("other_accreditations", "Any other accreditations (Constructionline, TrustMark, Gas Safe, NICEIC...)? "
             "Reply 'none' if just CHAS and SafeContractor.", "", optional=True),
]
QKEYS = [q.key for q in QUESTIONS]

# ---------------------------------------------------------------- never stored / never typed
_SENSITIVE_WORDS = re.compile(
    r"sort\s*-?\s*code|account\s*(?:no\.?|num(?:ber)?)|acc(?:ount)?\s*#|\biban\b|\bbic\b|\bswift\b|\butr\b|"
    r"unique\s+tax(?:payer)?\s+ref|national\s+insurance|\bni\s*(?:no|number)\b|passport|driving\s+licen[cs]e|"
    r"date\s+of\s+birth|\bd\.?o\.?b\b|pass\s*word|passcode|\bpin\b", re.I)
_SORT_CODE = re.compile(r"(?<!\d)\d{2}\s*[-–]\s*\d{2}\s*[-–]\s*\d{2}(?!\d)")
_NI = re.compile(r"\b[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D]\b", re.I)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}\s?[A-Z]{4}\s?\d{4}", re.I)
_DATE_LIKE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-](?:19|20)\d{2}\b")


def _digit_runs(text: str) -> list[str]:
    """Numbers as written, with single spaces between groups joined ('1234 5678 90' -> '1234567890')."""
    return [re.sub(r"\s", "", m) for m in re.findall(r"(?<![\w£])\d[\d ]*\d(?![\w])", text or "")]


def sensitive_problem(text: str, field: str = "") -> str | None:
    """Plain-words reason when `text` looks like something we never store or type, else None.
    The company number (8 digits) is allowed in its own field only; a VAT number in the VAT field only."""
    t = (text or "").strip()
    if not t:
        return None
    if _SENSITIVE_WORDS.search(t):
        return "that looks like bank, tax-reference, ID or password details"
    if _SORT_CODE.search(t) or _IBAN.search(t):
        return "that looks like bank details (sort code / account)"
    if _NI.search(t):
        return "that looks like a National Insurance number"
    if field not in ("year_established",) and _DATE_LIKE.search(t) and field not in ("insurance_expiry",):
        # a full date could be a date of birth; the questionnaire never needs one
        return "that looks like a date of birth"
    for run in _digit_runs(t):
        if field == "company_number" and len(run) == 8:
            continue
        if field == "vat_number" and len(run) in (9, 12):
            continue
        if field in ("contact_phone", "phone") and run.startswith("0") and len(run) in (10, 11):
            continue
        if len(run) == 8 and not run.startswith("0"):
            return "that looks like a bank account number"
        if len(run) == 10 and not run.startswith("0"):
            return "that looks like a UTR (tax reference)"
        if len(run) == 8 and run.startswith("0"):
            return "that looks like a bank account number"
    return None


# ---------------------------------------------------------------- answers
def _load_file() -> dict:
    try:
        return yaml.safe_load(PROFILE_FILE.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}


def base_fields() -> dict[str, dict]:
    return dict((_load_file().get("fields") or {}))


def documents() -> dict[str, dict]:
    """Attachable documents: key -> {path, label}. A document marked attach: false (e.g. the SafeContractor
    certificate with the wrong company number) or missing on disk is left out."""
    out = {}
    for key, d in ((_load_file().get("documents") or {}).items()):
        if d.get("attach", True) is False:
            continue
        p = DOCS_DIR / str(d.get("file", ""))
        if p.is_file():
            out[key] = {"path": str(p), "label": d.get("label") or key}
    return out


def answers(db) -> dict[str, str]:
    try:
        return dict(json.loads(db.kv_get(KV_KEY) or "{}"))
    except (ValueError, TypeError):
        return {}


def skipped(db) -> set[str]:
    try:
        return set(json.loads(db.kv_get(KV_SKIPPED) or "[]"))
    except (ValueError, TypeError):
        return set()


def get_profile(ctx_or_db) -> dict[str, str]:
    """Flat profile: shipped facts overridden by Ray's answers. 'ok' answers keep the fact on file."""
    db = getattr(ctx_or_db, "db", ctx_or_db)
    prof = {k: str(v.get("value", "")) for k, v in base_fields().items()}
    ans = answers(db) if db is not None else {}
    for k, v in ans.items():
        if k == "trades_confirm" and v.strip().lower() not in ("ok", "yes"):
            prof["trades"] = v
        elif k == "areas_confirm" and v.strip().lower() not in ("ok", "yes"):
            prof["areas"] = v
        elif k == "hs_contact_confirm" and v.strip().lower() not in ("ok", "yes"):
            prof["hs_contact"] = v
        elif k not in ("trades_confirm", "areas_confirm", "hs_contact_confirm"):
            prof[k] = v
    if prof.get("company_number") in WRONG_COMPANY_NUMBERS:
        prof["company_number"] = "12550743"
    return prof


def missing_questions(db) -> list[Question]:
    have, skip = answers(db), skipped(db)
    return [q for q in QUESTIONS if q.key not in have and q.key not in skip]


def normalise(q: Question, text: str) -> tuple[str | None, str | None]:
    """-> (value to store, problem). Refuses sensitive-looking text for every question."""
    t = re.sub(r"\s+", " ", (text or "").strip())[:600]
    if not t:
        return None, "Empty answer."
    bad = sensitive_problem(t, q.key)
    if bad:
        return None, f"Not saved: {bad}. The bot never stores those."
    if q.kind == "vat":
        digits = re.sub(r"\D", "", t)
        if len(digits) not in (9, 12):
            return None, "A UK VAT number has 9 digits (e.g. GB 123 4567 89)."
        return "GB" + digits, None
    if q.kind == "year":
        m = re.search(r"\b(19[5-9]\d|20[0-2]\d)\b", t)
        return (m.group(1), None) if m else (None, "Send a year, e.g. 2020.")
    if q.kind == "int":
        m = re.search(r"\d{1,5}", t)
        return (m.group(0), None) if m else (None, "Send a number, e.g. 35.")
    return t, None


def save_answer(db, key: str, text: str) -> tuple[bool, str]:
    q = next((x for x in QUESTIONS if x.key == key), None)
    if q is None:
        return False, "Unknown question."
    low = (text or "").strip().lower()
    if q.optional and low in ("skip", "none", "no", "n/a", "-"):
        s = skipped(db)
        s.add(key)
        db.kv_set(KV_SKIPPED, json.dumps(sorted(s)))
        if low == "none" and key == "other_accreditations":
            a = answers(db)
            a[key] = "None besides CHAS and SafeContractor"
            db.kv_set(KV_KEY, json.dumps(a))
        return True, "Skipped."
    val, problem = normalise(q, text)
    if problem:
        return False, problem
    a = answers(db)
    a[key] = val
    db.kv_set(KV_KEY, json.dumps(a))
    s = skipped(db) - {key}
    db.kv_set(KV_SKIPPED, json.dumps(sorted(s)))
    try:
        db.log_event("profile_answer", source="registrations", data={"key": key})   # the key only, never the value
    except Exception:
        pass
    return True, "Saved."


def summary_lines(db) -> list[str]:
    p = get_profile(db)
    miss = missing_questions(db)
    lines = ["🏢 ConstFix company profile (used on supplier registration forms)",
             f"• {p.get('company_name')} · company no. {p.get('company_number')} · VAT {p.get('vat_number') or '—'}",
             f"• {p.get('address_line1')}, {p.get('town')} {p.get('postcode')}",
             f"• Contact: {p.get('contact_first_name')} {p.get('contact_last_name')}, {p.get('contact_email')}, "
             f"{p.get('contact_phone')}",
             f"• Insurance: PL £{int(p.get('public_liability') or 0):,} · EL £{int(p.get('employers_liability') or 0):,} "
             f"· PI £{int(p.get('professional_indemnity') or 0):,} (Zurich, to {p.get('insurance_expiry')})",
             f"• CHAS {p.get('chas_number')} · SafeContractor {p.get('safecontractor_number')} · waste "
             f"{p.get('waste_licence')}",
             f"• Trading since {p.get('year_established') or '—'} · people {p.get('staff_count') or '—'}",
             f"• Docs attached to forms: {', '.join(d['label'] for d in documents().values()) or 'none'}",
             "• Never stored: " + ", ".join(NEVER_STORED) + ". Forms that need them wait for you."]
    lines.append(f"❓ {len(miss)} question{'s' if len(miss) != 1 else ''} left: send /profile to answer"
                 if miss else "✅ All questions answered. /profile <question key> to change one.")
    return lines
