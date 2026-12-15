"""Company facts (MEMORY section 2-3), the exact signature, and the phrase checker.

Only facts listed here may appear in outbound messages. Never add anything that isn't in docs/MEMORY.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SIGNATURE = """Ray
Manager, ConstFix Ltd
Call or WhatsApp 020 3290 8568
Email sales@constfix.co.uk
Web constfix.co.uk
SafeContractor and CHAS accredited | Fully insured | 24/7 emergency call-out
ConstFix Ltd, registered in England and Wales, company no. 12550743.
Registered office: 71-75 Shelton Street, London WC2H 9JQ."""

OPT_OUT_LINE = "If you'd rather not hear from us, just reply 'no thanks' and we won't contact you again."
# The same opt-out in plain wording for contact forms (leadbot.forms.wording, INV4 15 Dec): no apostrophes or quote
# marks, which website firewalls at paranoia level 2+ read as SQL injection (OWASP CRS 942521 / 942511).
SAFE_OPT_OUT = "If you would rather not hear from us, just reply no thanks and we will not contact you again."
SIGN_OFF = "Kind regards,"
AREA_WORDING = "London and the towns within about an hour of it"

# Facts the writer may use (paraphrase allowed, meaning must not change).
FACTS = {
    "what_we_do": "London repairs and maintenance for managing agents, block managers, housing associations, "
                  "landlords and letting agents, insurers and loss adjusters, and trade partners. Mainly blocks of flats.",
    "area": AREA_WORDING,
    "services": "plumbing, electrics, carpentry, drainage and gutters; leak detection, escape-of-water make-safe and "
                "reinstatement; damp and mould; roofs; fire doors (FD30, FD30S, FD60, FD60S: closers, seals, strips, "
                "fire stopping); doors, locks, glazing, access control; voids, refurbishment, kitchens, bathrooms, "
                "decorating, flooring, tiling, plastering; masonry, brickwork, repointing, concrete, paving, cladding; "
                "scaffolding and cherry picker access; waste removal",
    "team": "a lead team backed by 30+ tradespeople",
    "accreditations": "SafeContractor and CHAS accredited",
    "insurance": "GBP5m public liability, GBP10m employers' liability",
    "pricing": "call-out GBP120 + VAT to attend, investigate, find the problem and prepare a quote; same price every day "
               "including evenings, weekends and bank holidays; every job quoted before work starts",
    "warranty": "12 months on every job",
    "emergencies": "24/7 emergency call-out (never promise an arrival or response time)",
    "white_label": "we can attend under a partner's brand",
    "reviews": "Trustpilot 'Excellent', 4.8 from 43 reviews",
    "waste": "registered waste carrier",
}

MAY_NAME_CLIENTS = ["Urang", "Crabtree", "IPM", "Rendall & Rittner", "HML Group", "Fexco Property Services", "Encore"]

# Things that must never appear in an outbound message. (pattern, reason)
FORBIDDEN: list[tuple[str, str]] = [
    (r"\bM25\b", "say 'London and the towns within about an hour of it', never M25"),
    (r"home\s+counties", "never 'Home Counties'"),
    (r"\bFD\s?90\b|\bFD\s?120\b", "fire doors only FD30/FD30S/FD60/FD60S"),
    (r"\bFIRAS\b", "never claim FIRAS"),
    (r"\bQ-?\s?Mark\b", "never claim Q-Mark"),
    (r"\bBlue\s?Sky\b", "never claim BlueSky"),
    (r"\bBM\s?TRADA\b", "never claim BM TRADA"),
    (r"Awaab", "never claim Awaab's Law compliance"),
    (r"certified\s+inspections?", "never claim 'certified inspections'"),
    (r"\bcommission\b|\breferral fee\b|\bkick-?back\b", "commission is Ray-only"),
    (r"\bdiscount\w*\b|\b\d+\s?%\s?off\b", "discounts are Ray-only"),
    (r"\bhourly rate\b|\bday rate\b|\bper hour\b|\bprice list\b", "no rates or price lists"),
    (r"\bwithin\s+\d+\s*(?:min(?:ute)?s?|hours?|hrs?)\b", "never promise arrival/response times"),
    (r"\b\d+\s*(?:-|to)\s*\d+\s*(?:min(?:ute)?s?|hours?)\s+(?:response|arrival)", "never promise response times"),
    (r"\b(?:on site|there|with you|arrive|attend)\s+(?:in|within)\s+(?:an?\s+)?(?:hour|\d+)", "never promise arrival times"),
    (r"\bsame[- ]day\b|\bguaranteed?\s+(?:arrival|response|attendance)\b", "never promise timings"),
    (r"\bresponse\s+time\b", "never mention response times"),
    (r"info@constfix\.co\.uk", "never use info@ for outreach"),
    (r"020\s?8144\s?8113|02081448113", "never use the website emergency number for outreach"),
    (r"^\s*(re|fwd?)\s*:", "no fake Re:/Fwd: subjects"),
    (r"!", "no exclamation marks"),
    (r"<[a-z]+[^>]*>", "plain text only, no HTML"),
    (r"https?://|www\.(?!constfix)", "no links in first emails"),
    (r"\bFirstPort\b|\bFoxtons\b|\bSavills\b", "never name other firms as clients"),
]

# The two identifiers that must never go out in ANY form (Ray): checked on every outgoing message and form field.
_INFO_RE = re.compile(r"info\s*(?:@|\[at\]|\(at\))\s*constfix", re.I)
_NUMBER_RUN = re.compile(r"[\d][\d\s().+\-]{8,}[\d]")


def identity_problem(text: str) -> str | None:
    """'info@' or the website emergency number (020 8144 8113 in any spacing, +44 form included), else None."""
    t = text or ""
    if _INFO_RE.search(t):
        return "never use info@ for outreach"
    for run in _NUMBER_RUN.findall(t):
        if "2081448113" in re.sub(r"\D", "", run):
            return "never use the website emergency number for outreach"
    return None


# Any GBP amount other than the GBP120 call-out is Ray-only.
_PRICE = re.compile(r"(?:£|GBP\s?)\s?(\d[\d,]*(?:\.\d\d)?)", re.I)


# Plain English (agent 8, docs/IDEAS_LEADS_2.md 1b): Boomerang's 40M-email study found 3rd-grade-level emails got 36%
# more replies than college-level ones. Our templates read at about grade 5-9 with the firm's own fact sentence;
# only text far above that is blocked (usually a very long, jargon-heavy fact sentence copied from a website).
FORM_MAX_GRADE = 14.0
_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def _syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def reading_grade(text: str) -> float:
    """Flesch-Kincaid grade level of the text (0 for empty text)."""
    words = _WORD.findall(text or "")
    if not words:
        return 0.0
    sentences = [x for x in re.split(r"[.?!]+(?:\s|$)|\n{2,}", text) if _WORD.search(x)]
    syl = sum(_syllables(w) for w in words)
    return round(0.39 * len(words) / max(1, len(sentences)) + 11.8 * syl / len(words) - 15.59, 1)


def _main_text(body: str) -> str:
    """The part a reader judges: before the sign-off, without the fixed opt-out line and greeting."""
    main = (body or "").split(SIGN_OFF)[0].replace(OPT_OUT_LINE, " ").replace(SAFE_OPT_OUT, " ")
    return re.sub(r"^\s*(?:hello|hi|dear)\b[^\n]*\n", "", main, flags=re.I)


@dataclass
class CheckResult:
    ok: bool
    problems: list[str]


def check_text(body: str, subject: str = "", *, first_email: bool = True, require_signature: bool = True,
               require_opt_out: bool = True, max_words: int | None = 120,
               max_grade: float | None = None) -> CheckResult:
    """Phrase checker. Returns every problem found; ok only if there are none."""
    problems: list[str] = []
    for text, where in ((subject or "", "subject"), (body, "body")):
        # the signature itself is fixed and allowed (it contains constfix.co.uk etc.)
        scan = text.replace(SIGNATURE, "") if where == "body" else text
        ident = identity_problem(text)                 # the signature is checked too: it must never hold them
        if ident:
            problems.append(f"{where}: {ident}")
        for pat, reason in FORBIDDEN:
            if pat.startswith("https?") and not first_email:
                continue
            if pat == r"^\s*(re|fwd?)\s*:" and where != "subject":
                continue
            if re.search(pat, scan, flags=re.I | re.M):
                problems.append(f"{where}: {reason}")
        for m in _PRICE.finditer(scan):
            amount = m.group(1).replace(",", "")
            if amount not in ("120", "120.00"):
                problems.append(f"{where}: price {m.group(0)} is Ray-only (only the GBP120 + VAT call-out is allowed)")
        if re.search(r"(?:£|GBP\s?)\s?120(?!\s*\+\s*VAT)", scan, flags=re.I):
            problems.append(f"{where}: always write the call-out as £120 + VAT")
    # names of clients: only the may-name list may be claimed as clients
    for m in re.finditer(r"(?:work(?:ed|ing)? (?:with|for)|clients? (?:include|such as))\s+([A-Z][\w&' ]{2,40})", body):
        named = m.group(1).strip()
        if not any(named.startswith(c) for c in MAY_NAME_CLIENTS):
            problems.append(f"body: '{named}' is not on the may-name client list")
    if require_signature and not body.rstrip().endswith(SIGNATURE):
        problems.append("body: must end with the exact signature")
    if require_opt_out and OPT_OUT_LINE not in body and SAFE_OPT_OUT not in body:
        problems.append("body: missing the opt-out line")
    if max_words is not None:
        main = body.split(SIGN_OFF)[0]
        words = len(main.split())
        if words > max_words:
            problems.append(f"body: {words} words before the sign-off (max {max_words})")
    if max_grade is not None:
        grade = reading_grade(_main_text(body))
        if grade > max_grade:
            problems.append(f"body: reads at grade {grade:g}, too hard to read (max {max_grade:g}; "
                            f"usually a long fact sentence - pick a shorter fact)")
    return CheckResult(ok=not problems, problems=problems)


def check_form_message(body: str) -> CheckResult:
    """Form messages: same rules, signature optional (forms have their own name/email/phone fields), plain English."""
    return check_text(body, require_signature=False, max_words=150, max_grade=FORM_MAX_GRADE)
