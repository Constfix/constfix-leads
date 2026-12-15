"""Tenders for Ray's queue (free sources): Contracts Finder and Find a Tender OCDS APIs, Stotles alert emails.

Only open, recent repairs / maintenance / voids work that a small London contractor can realistically win is queued
(kind 'tender'): London and the counties around it, a buyer that hires repairs contractors (housing associations,
councils, schools/academies, NHS estates...), at least 5 working days to respond, and no huge single-contractor
frameworks (> £1m) unless they are open to new suppliers (DPS / open framework / approved list) or split into
SME-friendly lots. The best few per run are queued, best first, in plain English.
Stotles: IMAP to sales@, mailbox opened read-only, BODY.PEEK only: never marks read, moves or deletes.
A tender already queued once (whatever its status now) is never queued again.
"""
from __future__ import annotations

import email
import hashlib
import imaplib
import json
import re
import time
from datetime import date, timedelta

import httpx

from .directories import parse

CF_URL = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
FTS_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
MAX_PAGES = 10                 # x 100 releases per source per run
MAX_QUEUE_PER_RUN = 10         # Ray's queue: the best few, not everything
MAX_PLANNED_PER_RUN = 4        # heads-ups (planned/pipeline/early engagement) never crowd out open tenders
PLANNED_STALE_DAYS = 7         # 'opens on' date this far in the past: the real tender notice is out (or dropped)
PLANNED_HORIZON_DAYS = 365     # further ahead than this is too early to act on
MIN_WORKING_DAYS = 5           # time to read, register on the portal and respond
BIG_VALUE = 1_000_000          # above this: only if open to new suppliers or split into SME lots
HUGE_VALUE = 25_000_000        # above this: only DPS / open framework / approved list
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
_sleep = time.sleep

# 'void property works', 'disrepair' and 'damp and mould' are core ConstFix work (agent 10, 15 Dec).
VOIDS = r"voids?( property)?( works?| refurb\w*| repairs?| propert\w+| standard)?|empty (homes?|propert\w+)"
DISREPAIR = r"(housing )?disrepair( works?| claims?| cases?)?"
DAMP = r"damp\s*(and|/|&|,)?\s*mould|mould (remediation|treatment|works?)|condensation (and|&) mould|damp proofing"
WORK = re.compile(r"(?i)\b(repairs?|maintenance|" + VOIDS + r"|planned works|minor works|handyman|"
                  r"property services|building works|refurbishment|reinstatement|" + DISREPAIR + r"|" + DAMP + r"|"
                  r"decent homes|fire doors?|making good|redecorat\w+|joinery|plumbing|roof(ing)? repairs?|"
                  r"term (service|contract)|multi[- ]trades?|general builders?)\b")
STRONG = re.compile(r"(?i)\b((responsive|reactive) (repairs?|maintenance)|" + VOIDS + r"|" + DISREPAIR + r"|" + DAMP
                    + r"|minor works|handyman|multi[- ]trades?)\b")
BUILDING = re.compile(r"(?i)\b(hous\w*|homes?|dwellings?|propert\w*|buildings?|estates?|flats?|blocks?|premises|"
                      r"voids?|schools?|academ\w+|offices?|tenanted|leasehold\w*|council|depots?|libraries|"
                      r"community (centres?|buildings?)|surgery|surgeries|health ?cent\w+)\b")
NOT_OURS = re.compile(r"(?i)\b(vehicles?|fleet|software|ict|it support|it services|highways?|roads?|grounds|lifts?|"
                      r"elevators?|medical|clinical|aircraft|vessels?|railways?|printers?|catering|cleaning|"
                      r"telecoms?|network|ambulances?|helicopters?|consultancy|consultants|architect\w*|design team|"
                      r"insurance services|legal services|recruitment|agency staff|security guard\w*|waste collection|"
                      r"pest control|bridges?|marine|dredging|cctv systems?)\b")
# Open-to-new-suppliers routes: the realistic way in for a small contractor.
# Early-warning notices (Procurement Act 2023: UK1 pipeline, UK2 preliminary market engagement, UK3 planned
# procurement; Contracts Finder 'future opportunity'). Both OCDS APIs publish them under stages=planning with
# tag ['planning'], tender.status 'planned' (or 'planning') and tender.communication.futureNoticeDate = when the
# tender notice is expected (checked live 15 Dec 2026).
ENGAGEMENT = re.compile(r"(?i)\b(preliminary market engagement|market engagement|soft market (testing|test)|"
                        r"market sounding|supplier (day|event|engagement)|meet the buyer|pipeline notice)\b")
EOI = re.compile(r"(?i)\b(expressions? of interest|EOIs?)\b")
ROUTE = re.compile(r"(?i)\b(dynamic purchasing system|DPS|dynamic market|open framework|approved (contractors?|"
                   r"suppliers?) list|supply chain partners?|qualification system|join (at )?any time)\b")
# CPV: repair/maintenance of building installations, building completion trades, roofing, plumbing, electrical.
CPV_GOOD = ("507", "4545", "45421", "45442", "4533", "4531", "45261", "45262690", "45410", "45430", "45441",
            "45343")
CPV_GENERIC = ("50000000", "45000000", "45200000", "45210000", "45400000", "45450000")
CPV_EXCLUDE = ("5075", "5011", "5031", "5032", "4523", "4524", "4525", "4522")
REGION = re.compile(r"(?i)\b(london|hertfordshire|essex|kent|surrey|berkshire|buckinghamshire|bedfordshire|"
                    r"middlesex)\b|\b(UKI|UKH2|UKH3|UKJ1|UKJ2|UKJ4|TLI|TLH2|TLH3|TLJ1|TLJ2|TLJ4)")
NATIONAL = re.compile(r'"region": "(UK|TL|UKZ|England)"|"countryName": "(England|United Kingdom)"|'
                      r'"description": "(England|United Kingdom|UK)')
POSTCODE = re.compile(r"\b(E|EC|N|NW|SE|SW|W|WC|BR|CR|DA|EN|HA|IG|KT|RM|SM|TW|UB|LU|SG|AL|WD|HP|CM|SS|ME|TN|RH|"
                      r"GU|RG|SL)\d")
NOISE = re.compile(r"(?i)unsubscribe|view (it )?in (your )?browser|manage|settings|privacy|log ?in|preferences")
# Buyer types that hire repairs contractors, with a weight for ranking.
BUYER_TYPES = [
    ("housing association", 3, re.compile(r"(?i)\b(housing|homes|living|habinteg|peabody|clarion|l ?& ?q|"
                                          r"london (and|&) quadrant|sanctuary|guinness|notting hill genesis|"
                                          r"a2dominion|metropolitan thames|network homes|wandle|moat|hyde)\b")),
    ("council", 3, re.compile(r"(?i)\b(council|borough|city of london|corporation of london|london borough|"
                              r"royal borough|greater london authority|tmo|tenant management)\b")),
    ("school / academy", 2, re.compile(r"(?i)\b(school|academy|academies|college|multi[- ]academy|education|"
                                       r"diocese)\b")),
    ("NHS / health", 2, re.compile(r"(?i)\b(nhs|hospital|health|integrated care|foundation trust|"
                                   r"ambulance service)\b")),
    ("university", 1, re.compile(r"(?i)\buniversity\b")),
    ("public body", 1, re.compile(r"(?i)\b(police|fire|ministry|department|agency|authority|trust)\b")),
]


def _ocds(ctx, url: str, params: dict | None, source: str, max_pages: int = MAX_PAGES,
          log: bool = True, failed: set | None = None) -> list[dict]:
    """Release pages from an OCDS search API. A source that refuses or errors is added to `failed`, so the same run
    doesn't call it again (CF answers 403 when rate limited, FTS 429/503)."""
    if failed is not None and source in failed:
        return []
    releases: list[dict] = []
    retried = False
    pages = 0
    while pages < max_pages:
        try:
            r = ctx.fetcher.client.get(url, params=params)
        except httpx.HTTPError as e:
            if log:
                ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__})
            if failed is not None:
                failed.add(source)
            break
        if r.status_code in (429, 503) and not retried:     # FTS: wait Retry-After once if it's short
            wait = r.headers.get("Retry-After", "")
            if wait.isdigit() and int(wait) <= 20:
                retried = True
                _sleep(int(wait))
                continue
        if r.status_code != 200:     # CF: 403 = rate limited (wait 5 min); FTS: 429/503 + Retry-After. Stop.
            if log:
                ctx.db.log_event("source_error", source=source, data={"status": r.status_code})
            if failed is not None:
                failed.add(source)
            break
        pages += 1
        data = r.json()
        releases += data.get("releases") or []
        nxt = (data.get("links") or {}).get("next")
        if not nxt:
            break
        url, params = nxt, None
    return releases


BANK_HOLIDAYS_URL = "https://www.gov.uk/bank-holidays.json"
# England & Wales, from gov.uk (checked 15 Dec 2026). Used when the feed can't be fetched; merged with it otherwise.
FALLBACK_HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04", "2026-05-25", "2026-08-31", "2026-12-25", "2026-12-28",
    "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31", "2027-08-30", "2027-12-27", "2027-12-28"))
HOLIDAY_REFRESH_DAYS = 30


def bank_holidays(ctx, refresh: bool = True) -> frozenset:
    """England & Wales bank holidays: gov.uk JSON fetched at most monthly (cached in kv), plus the built-in list.
    refresh=False only reads the cache (no network), e.g. for reports."""
    cached = ctx.db.kv_get("bank_holidays_ew")
    fetched = ctx.db.kv_get("bank_holidays_fetched")
    today = ctx.now().date()
    fresh = fetched and (today - date.fromisoformat(fetched)).days < HOLIDAY_REFRESH_DAYS
    if refresh and not fresh:
        try:
            r = ctx.fetcher.client.get(BANK_HOLIDAYS_URL)
            if r.status_code == 200:
                events = (r.json().get("england-and-wales") or {}).get("events") or []
                days = sorted({e["date"] for e in events if re.match(r"\d{4}-\d{2}-\d{2}$", str(e.get("date", "")))})
                if days:
                    cached = json.dumps(days)
                    ctx.db.kv_set("bank_holidays_ew", cached)
            ctx.db.kv_set("bank_holidays_fetched", today.isoformat())   # don't hammer gov.uk on failures either
        except (httpx.HTTPError, ValueError) as e:
            ctx.db.log_event("source_error", source="bank_holidays", data={"error": type(e).__name__})
    extra = set()
    if cached:
        try:
            extra = {date.fromisoformat(d) for d in json.loads(cached)}
        except (ValueError, TypeError):
            extra = set()
    return frozenset(FALLBACK_HOLIDAYS | extra)


def _workday(d: date, holidays) -> bool:
    return d.weekday() < 5 and d not in holidays


def working_days(start: date, end: date, holidays=FALLBACK_HOLIDAYS) -> int:
    """Working days after `start` up to and including `end`: Mon-Fri, England & Wales bank holidays skipped."""
    if end <= start:
        return 0
    return sum(1 for i in range(1, (end - start).days + 1) if _workday(start + timedelta(days=i), holidays))


def minus_working_days(d: date, n: int, holidays=FALLBACK_HOLIDAYS) -> date:
    for _ in range(n):
        d -= timedelta(days=1)
        while not _workday(d, holidays):
            d -= timedelta(days=1)
    return d


# ConstFix facts (docs/MEMORY.md section 2): what we can show a buyer.
OURS = {"pl": 5_000_000, "el": 10_000_000, "pi": 100_000}
NEED = re.compile(r"(?i)\b(must|required|requirement|require|essential|mandatory|minimum|min\.|need to hold|"
                  r"must hold|hold a valid|accredited to|certified to|certification to|only accept|shall hold|"
                  r"will need|are expected to hold|pass/fail|pass or fail)\b")
# (label for Ray, pattern). Matched only when a 'required' word is nearby; a bare mention becomes a 'check'.
NOT_HELD = [
    ("Constructionline (we don't have it)", re.compile(r"(?i)\bconstructionline\b(\s+(gold|silver|platinum))?")),
    ("CHAS Elite / Premium Plus (we have standard CHAS)",
     re.compile(r"(?i)\bchas (elite|premium plus)\b|common assessment standard")),
    ("Gas Safe (not on file)", re.compile(r"(?i)\bgas safe\b")),
    ("NICEIC / NAPIT (not on file)", re.compile(r"(?i)\b(niceic|napit|elecsa|eca member)\b")),
    ("ISO 9001/14001/45001 (not on file)", re.compile(r"(?i)\biso\s?(9001|14001|45001|18001)\b")),
    ("PAS 2030/2035, TrustMark or MCS (not on file)", re.compile(r"(?i)\b(pas\s?20(30|35)|trustmark|mcs)\b")),
    ("third-party fire door / fire stopping certification (BM TRADA, FIRAS, IFC, BRE)",
     re.compile(r"(?i)\b(bm trada|firas|ifc certification|bre certified|q-mark)\b")),
    ("Achilles UVDB / Building Confidence", re.compile(r"(?i)\bachilles\b")),
    ("Cyber Essentials (not on file)", re.compile(r"(?i)\bcyber essentials( plus)?\b")),
    ("HSE asbestos licence", re.compile(r"(?i)\blicensed asbestos|asbestos licen[cs]e\b|hse licen[cs]e\b")),
]
WE_HOLD = re.compile(r"(?i)\b(chas|safecontractor|ssip|safe contractor)\b")
MONEY = r"£\s?(\d+(?:[.,]\d+)?)\s?(m\b|million|mn\b|k\b|,000,000|000,000|,000\b)?"
INSURANCE = [
    ("pi", "professional indemnity", re.compile(r"(?i)(?:professional indemnity|\bPII?\b)[^£.;]{0,60}" + MONEY)),
    ("pl", "public liability", re.compile(r"(?i)(?:public (?:and products )?liability|\bPL\b)[^£.;]{0,60}" + MONEY)),
    ("el", "employer's liability", re.compile(r"(?i)(?:employer'?s'? liability|\bEL\b)[^£.;]{0,60}" + MONEY)),
]
TURNOVER = re.compile(r"(?i)turnover[^£.;]{0,40}" + MONEY)
SOFT = re.compile(r"(?i)\b(desirable|preferred|preferable|advantageous|beneficial|welcome[ds]?|nice to have|"
                  r"or equivalent|or similar)\b")
TRADE_BLOCKERS = [
    ("gas work (needs Gas Safe, not on file)", re.compile(r"(?i)\b(gas (servicing|safety|repairs?|installations?)|"
                                                         r"boiler (servicing|replacements?|installations?))\b")),
    ("fire doors above FD60 (we never do FD90/FD120)", re.compile(r"(?i)\bFD\s?(90|120)\b")),
    ("asbestos removal (licensed work)", re.compile(r"(?i)\basbestos removal\b")),
]


def _amount(num: str, unit: str | None) -> float:
    v = float(num.replace(",", "")) if num.replace(",", "").replace(".", "").isdigit() else 0.0
    u = (unit or "").lower()
    if u in ("m", "million", "mn", ",000,000", "000,000"):
        v *= 1_000_000
    elif u in ("k", ",000"):
        v *= 1_000
    return v


def _short(v: float) -> str:
    return f"£{v / 1_000_000:g}m" if v >= 1_000_000 else f"£{v / 1000:g}k"


def _all_text(t: dict) -> str:
    """Every string in the tender (titles, descriptions, lots, selection criteria, terms), no URLs."""
    out: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k not in ("url", "uri", "id"):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str):
            out.append(x)
    walk(t)
    return " ".join(" ".join(out).split())


def fit(t: dict) -> dict:
    """ConstFix fit (docs/MEMORY.md): blockers (things a buyer requires that we can't show), checks (things to
    look at), pluses (requirements we meet)."""
    text = _all_text(t)
    sentences = re.split(r"(?<=[.;!?])\s+", text)
    blockers, checks, pluses = [], [], []
    for label, rx in NOT_HELD:
        hits = [x for x in sentences if rx.search(x)]
        if not hits:
            continue
        short = label.split(" (")[0]
        if any(NEED.search(x) and not SOFT.search(x) for x in hits):
            blockers.append(f"needs {label}")
        elif any(SOFT.search(x) for x in hits):
            checks.append(f"{short} preferred")
        else:
            checks.append(f"mentions {short}")
    for key, name, rx in INSURANCE:
        for m in rx.finditer(text):
            v = _amount(m.group(1), m.group(2))
            if v < 10_000:
                continue
            if v > OURS[key]:
                blockers.append(f"needs {_short(v)} {name} (we have {_short(OURS[key])})")
            else:
                pluses.append(f"{_short(v)} {name} ✓")
            break
    m = TURNOVER.search(text)
    if m and _amount(m.group(1), m.group(2)) >= 10_000:
        checks.append(f"turnover {_short(_amount(m.group(1), m.group(2)))} asked")
    title = t.get("title") or ""
    for label, rx in TRADE_BLOCKERS:
        if rx.search(title) or (label.startswith("fire doors") and rx.search(text)):
            blockers.append(label)
            if label.startswith("gas work"):         # one gas line is enough
                blockers = [b for b in blockers if b != "needs Gas Safe (not on file)"]
    if WE_HOLD.search(text):
        pluses.append("asks for SSIP/CHAS/SafeContractor ✓")
    return {"blockers": list(dict.fromkeys(blockers)), "checks": list(dict.fromkeys(checks)),
            "pluses": list(dict.fromkeys(pluses))}


def fit_line(f: dict) -> str:
    if f["blockers"]:
        line = "⚠️ Blockers: " + "; ".join(f["blockers"])
    else:
        line = "✅ No blockers found" + (" (" + ", ".join(f["pluses"]) + ")" if f["pluses"] else "")
    if f["checks"]:
        line += ". Check: " + "; ".join(f["checks"])
    return line


def buyer_type(rel: dict) -> tuple[str, int]:
    name = (rel.get("buyer") or {}).get("name") or ""
    for p in rel.get("parties") or []:
        if "buyer" in (p.get("roles") or []):
            name += " " + (p.get("name") or "")
            for c in (p.get("details") or {}).get("classifications") or []:
                if str(c.get("id")) == "06" or "housing" in (c.get("description") or "").lower():
                    return "housing association", 3
    for label, weight, rx in BUYER_TYPES:
        if rx.search(name):
            return label, weight
    return "other buyer", 0


def _value(t: dict, planning: dict | None = None) -> float | None:
    for k in ("value", "minValue"):
        v = (t.get(k) or {}).get("amount")
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    budget = (planning or {}).get("budget") or {}
    v = (budget.get("amount") or {}).get("amount")
    if isinstance(v, (int, float)) and v > 0:
        return float(v)
    parts = [(b.get("amount") or {}).get("amount") for b in budget.get("budgetBreakdown") or []]
    total = sum(x for x in parts if isinstance(x, (int, float)) and x > 0)
    return float(total) if total else None


def planned_notice(rel: dict) -> bool:
    """A heads-up notice (pipeline / early engagement / planned procurement), not an open tender."""
    t = rel.get("tender") or {}
    return "planning" in (rel.get("tag") or []) or t.get("status") == "planning"


def opens_on(t: dict) -> str:
    """Expected tender date of a planned notice: tender.communication.futureNoticeDate, else tenderPeriod.startDate."""
    raw = ((t.get("communication") or {}).get("futureNoticeDate") or (t.get("tenderPeriod") or {}).get("startDate")
           or "")[:10]
    try:
        return date.fromisoformat(raw).isoformat() if raw else ""
    except ValueError:
        return ""


def money(v: float | None) -> str:
    if not v:
        return "value not stated"
    if v >= 1_000_000:
        return f"about £{v / 1_000_000:.1f}m".replace(".0m", "m")
    if v >= 1000:
        return f"about £{round(v / 1000):,}k"
    return f"about £{v:,.0f}"


def nice_date(d: date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"


def judge(rel: dict, today: str, holidays=FALLBACK_HOLIDAYS) -> dict | None:
    """Return a ranked, plain-English summary if this release is an open repairs-type tender a small London
    contractor could realistically go for, else None."""
    t = rel.get("tender") or {}
    title = " ".join((t.get("title") or rel.get("title") or "").split())
    desc = " ".join((t.get("description") or rel.get("description") or "").split())
    text = f"{title} {desc} " + " ".join(f"{lot.get('title') or ''} {lot.get('description') or ''}"
                                         for lot in t.get("lots") or [])
    items = t.get("items") or []
    cpvs = [c.get("id") or "" for c in [t.get("classification") or {}]
            + list(t.get("additionalClassifications") or [])
            + [i.get("classification") or {} for i in items]
            + [a for i in items for a in i.get("additionalClassifications") or []]]
    cpvs = [c for c in cpvs if c]
    if not title or NOT_OURS.search(title):
        return None
    if cpvs and all(c.startswith(CPV_EXCLUDE) for c in cpvs):
        return None
    strong_cpv = any(c.startswith(CPV_GOOD) for c in cpvs)
    if not (strong_cpv or (WORK.search(text) and BUILDING.search(text))):
        return None
    planned = planned_notice(rel)
    if t.get("status") not in (None, "active", "planned") and not (planned and t.get("status") == "planning"):
        return None
    t0 = date.fromisoformat(today)
    opens = opens_on(t) if planned else ""
    if planned and opens:
        days_off = (date.fromisoformat(opens) - t0).days
        if days_off < -PLANNED_STALE_DAYS or days_off > PLANNED_HORIZON_DAYS:
            return None                       # the real notice is out already / far too early to act
    route = ROUTE.search(text)
    lots = t.get("lots") or []
    sme = bool((t.get("suitability") or {}).get("sme")) or bool(re.search(r"(?i)\bSMEs?\b", text))
    # deadline
    end = "" if planned else ((t.get("tenderPeriod") or {}).get("endDate") or "")[:10]
    left = None
    if end:
        try:
            end_d = date.fromisoformat(end)
        except ValueError:
            end_d = None
        if end_d is not None:
            if end_d < t0:
                return None
            left = working_days(t0, end_d, holidays)
            if left < MIN_WORKING_DAYS:
                return None
    # value band
    value = _value(t, rel.get("planning"))
    if value and value > HUGE_VALUE and not route:
        return None
    if value and value > BIG_VALUE and not (route or (len(lots) >= 2 and sme)):
        return None
    # where
    where = [t.get("deliveryAddresses"), t.get("deliveryLocations")]
    for i in items:
        where += [i.get("deliveryAddresses"), i.get("deliveryAddress"), i.get("deliveryLocation"),
                  i.get("deliveryLocations")]
    where += [p.get("address") for p in rel.get("parties") or [] if "buyer" in (p.get("roles") or [])]
    blob = json.dumps(where)
    local = bool(REGION.search(blob) or POSTCODE.search(blob))
    if not local and not (route and NATIONAL.search(blob)):
        return None
    buyer = (rel.get("buyer") or {}).get("name") or ""
    btype, bweight = buyer_type(rel)
    # rank: who buys, open route, SME-friendly, clear repairs work, small enough to win
    score = bweight + (3 if route else 0) + (1 if sme else 0) + (1 if strong_cpv else 0)
    score += 2 if STRONG.search(text) else 0
    score += 1 if value and value <= 500_000 else 0
    score += 1 if local else 0
    if planned:
        score -= 1                            # open tenders first; heads-ups still rank among themselves
    work = sorted({m.group(0).lower() for m in STRONG.finditer(text)})[:3]
    f = fit(t)
    bits = [fit_line(f), f"Buyer: {buyer} ({btype})" if buyer else f"Buyer type: {btype}"]
    if planned:
        kind = ("early market engagement" if t.get("status") == "planning" or ENGAGEMENT.search(text)
                else "planned procurement")
        when = f"opens on {nice_date(date.fromisoformat(opens))}" if opens else "opening date not given yet"
        bits.insert(0, f"📅 Coming up ({kind}): {when}")
        if EOI.search(text):
            bits.append("They ask for expressions of interest now: reply as the notice says")
    elif end:
        bits.append(f"Closes {nice_date(date.fromisoformat(end))} ({left} working days left)")
    else:
        bits.append("Deadline not stated")
    bits.append(money(value).capitalize())
    if route:
        bits.append(f"Open to new suppliers ({route.group(0)}): join, then get invited to quotes")
    elif len(lots) >= 2:
        bits.append(f"Split into {len(lots)} lots")
    if sme:
        bits.append("SME-friendly")
    if work:
        bits.append("Work: " + ", ".join(work))
    if not local:
        bits.append("Covers all of England (London included)")
    todo = "Open the link, register on the buyer's portal if asked (usually free) and decide"
    if planned:
        todo = ("Heads-up only: register on the buyer's portal now (usually free) so you're ready, and look out for "
                "the tender notice" + (f" from {nice_date(date.fromisoformat(opens))}" if opens else ""))
    elif end and left is not None:
        decide = minus_working_days(date.fromisoformat(end), 3, holidays)     # 3 working days before it closes
        todo += f" by {nice_date(max(decide, t0))}"
    detail = " · ".join(bits) + ". " + todo + "."
    head = f"{title} ({buyer})" if buyer else title
    if planned:
        head = "Coming up: " + head
    key = dedupe_key(title, buyer) + (":planned" if planned else "")   # the real tender later is queued too
    return {"title": head[:200], "detail": detail, "score": score, "buyer": buyer, "end": end,
            "key": key, "blockers": f["blockers"], "left": left, "planned": planned, "opens": opens}


def dedupe_key(title: str, buyer: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", f"{buyer} | {title}".lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


def _queue(ctx, title: str, detail: str, url: str | None, key: str | None = None, meta: dict | None = None) -> bool:
    if key and ctx.db.kv_get(f"tender_seen:{key}"):
        return False
    if ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='tender' AND (title=? OR (? IS NOT NULL AND url=?))",
                  (title, url, url)):
        return False
    qid = ctx.db.queue_for_ray("tender", title, detail, url)
    if key:
        ctx.db.kv_set(f"tender_seen:{key}", ctx.now().date().isoformat())
    if meta is not None:                      # for the Monday digest: deadline, rank, blockers
        ctx.db.kv_set(f"tender_meta:{qid}", json.dumps(meta))
    return True


def _cf_link(rel: dict) -> str | None:
    """Contracts Finder notice page. The OCDS release carries it as tender.documents[documentType=tenderNotice];
    otherwise it is the release id without its numeric suffix (checked live 15 Dec: release id
    '7eeb3a8e-…-c89d7-918207' -> /Notice/7eeb3a8e-…-c89d7). The ocid's GUID is a different id."""
    for d in ((rel.get("tender") or {}).get("documents") or []) + ((rel.get("planning") or {}).get("documents") or []):
        u = d.get("url") or ""
        if re.match(r"https://www\.contractsfinder\.service\.gov\.uk/Notice/[0-9a-f-]{36}$", u):
            return u
    m = re.match(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(-\d+)?$", rel.get("id") or "")
    return f"https://www.contractsfinder.service.gov.uk/Notice/{m.group(1)}" if m else None


def _fts_link(rel: dict) -> str | None:
    """Find a Tender notice page: release id is the notice id 'nnnnnn-yyyy' (checked live 15 Dec); fall back to the
    procurement page for the ocid."""
    m = re.search(r"\d{6}-\d{4}", rel.get("id") or "")
    if m:
        return f"https://www.find-tender.service.gov.uk/Notice/{m.group(0)}"
    oc = rel.get("ocid") or ""
    return f"https://www.find-tender.service.gov.uk/procurement/{oc}" if oc.startswith("ocds-h6vhtk-") else None


def read_stotles(ctx, imap_factory=None) -> int:
    mb = ctx.settings.sales_mailbox
    if not mb:
        return 0
    n = 0
    d = ctx.now() - timedelta(days=14)
    since = f"{d.day}-{MONTHS[d.month - 1]}-{d.year}"
    try:
        m = (imap_factory or imaplib.IMAP4_SSL)(mb.imap_host, mb.imap_port)
        try:
            m.login(mb.username, mb.password)
            m.select("INBOX", readonly=True)
            _, data = m.search(None, "FROM", "stotles", "SINCE", since)
            for num in (data[0].split() if data and data[0] else [])[-40:]:
                _, parts = m.fetch(num, "(BODY.PEEK[])")
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
                if raw:
                    n += _stotles_items(ctx, email.message_from_bytes(raw))
        finally:
            try:
                m.logout()
            except Exception:
                pass
    except (imaplib.IMAP4.error, OSError) as e:
        ctx.db.log_event("source_error", source="stotles", data={"error": type(e).__name__})
    return n


def _stotles_items(ctx, msg) -> int:
    html, plain = [], []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype in ("text/html", "text/plain"):
            body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", errors="replace")
            (html if ctype == "text/html" else plain).append(body)
    found: list[tuple[str, str | None]] = []
    for body in html:      # prefer HTML: it carries the notice links
        found += [(t, u) for u, t in parse(body, "https://app.stotles.com/")[0] if u.startswith("http")]
    if not html:
        found = [(line.strip(), None) for body in plain for line in body.splitlines()]
    n = 0
    for text, url in found:
        if len(text) < 20 or NOISE.search(text) or NOT_OURS.search(text) or not WORK.search(text):
            continue
        n += _queue(ctx, f"Stotles: {text}"[:200], f"From a Stotles alert email ({msg.get('Date', '')}). "
                    "Check area, deadline and portal on Stotles.", url)
    return n


def _queries(since: str) -> list[tuple]:
    """Open tenders, plus heads-ups (stages=planning: pipeline, early engagement, planned procurement)."""
    return [(src, url, {key: since, "stages": stage, "limit": 100}, link)
            for stage in ("tender", "planning")
            for src, url, key, link in (("contracts_finder", CF_URL, "publishedFrom", _cf_link),
                                        ("find_a_tender", FTS_URL, "updatedFrom", _fts_link))]


def _rank_key(info: dict) -> tuple:
    """No blockers first, open tenders before heads-ups, best score, soonest deadline / opening date."""
    return (bool(info["blockers"]), bool(info.get("planned")), -info["score"], info["end"] or info.get("opens") or "9999")


def run_tenders(ctx) -> int:
    if ctx.paused:
        return 0
    now = ctx.now()
    since = ctx.db.kv_get("tenders_since") or (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%S")
    today = now.date().isoformat()
    holidays = bank_holidays(ctx)
    found: dict[str, tuple[dict, str | None, str]] = {}
    seen = 0
    failed: set = set()
    for source, url, params, link in _queries(since):
        for rel in _ocds(ctx, url, params, source, failed=failed):
            seen += 1
            info = judge(rel, today, holidays)
            if not info:
                continue
            prev = found.get(info["key"])           # same tender on both sites: keep one (prefer the higher score)
            if prev is None or info["score"] > prev[0]["score"]:
                found[info["key"]] = (info, link(rel), source)
    # no blockers first, then best score, then soonest deadline
    ranked = sorted(found.values(), key=lambda x: _rank_key(x[0]))
    n = planned_n = 0
    label = {"contracts_finder": "Contracts Finder", "find_a_tender": "Find a Tender"}
    for info, url, source in ranked:
        if n >= MAX_QUEUE_PER_RUN:
            break
        if info.get("planned") and planned_n >= MAX_PLANNED_PER_RUN:
            continue
        meta = {"end": info["end"], "score": info["score"], "blockers": info["blockers"], "buyer": info["buyer"],
                "opens": info.get("opens") or None, "planned": bool(info.get("planned"))}
        if _queue(ctx, info["title"], f"{info['detail']} [{label[source]}]", url, info["key"], meta):
            n += 1
            planned_n += bool(info.get("planned"))
    n += read_stotles(ctx)
    ctx.db.kv_set("tenders_since", (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"))
    ctx.db.log_event("tenders_run", data={"queued": n, "checked": seen, "matched": len(found)})
    return n


def weekly_digest(ctx, top: int = 5) -> str:
    """Monday report lines: open tenders in Ray's queue, no-blocker ones first, and what closes this week."""
    today = ctx.now().date()
    holidays = bank_holidays(ctx, refresh=False)
    # this week = up to Friday (from a weekend: next Friday)
    week_end = today + timedelta(days=(4 - today.weekday()) % 7)
    rows = ctx.db.all("SELECT id, title, url FROM ray_queue WHERE kind='tender' AND status='open' "
                      "AND created_at >= datetime('now', '-90 days')")
    items = []
    for r in rows:
        meta = {}
        raw = ctx.db.kv_get(f"tender_meta:{r['id']}")
        if raw:
            try:
                meta = json.loads(raw)
            except ValueError:
                meta = {}
        end = meta.get("end") or ""
        try:
            end_d = date.fromisoformat(end) if end else None
        except ValueError:
            end_d = None
        if end_d is not None and end_d < today:
            continue                                          # closed: drop from the digest
        if meta.get("planned") and meta.get("opens"):
            try:
                if date.fromisoformat(meta["opens"]) < today - timedelta(days=PLANNED_STALE_DAYS):
                    continue                                  # opened a while ago: the tender itself takes over
            except ValueError:
                pass
        items.append((bool(meta.get("blockers")), -(meta.get("score") or 0), end or meta.get("opens") or "9999",
                      r, end_d, meta))
    if not items:
        return "📑 Tenders: none open in your queue right now."
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    this_week = [i for i in items if i[4] is not None and i[4] <= week_end]
    coming = sum(1 for i in items if i[5].get("planned"))
    lines = [f"📑 Tenders: {len(items) - coming} open in your queue · {len(this_week)} close by "
             f"{nice_date(week_end)[:-5]}" + (f" · {coming} coming up" if coming else "")]
    for blocked, _s, _e, r, end_d, meta in items[:top]:
        if meta.get("planned"):
            try:
                when = (f"opens {nice_date(date.fromisoformat(meta['opens']))[:-5]}" if meta.get("opens")
                        else "opening date not given")
            except ValueError:
                when = "opening date not given"
        else:
            when = (f"closes {nice_date(end_d)[:-5]} ({working_days(today, end_d, holidays)} working days)"
                    if end_d else "no deadline stated")
        flag = " ⚠️ " + meta["blockers"][0] if blocked else ""
        title = r["title"].removeprefix("Coming up: ")
        lines.append(f"   • {'📅 ' if meta.get('planned') else ''}{title[:70]} – {when}{flag}")
    return "\n".join(lines)


# ---------------------------------------------------------------- one-off sweep (Ray / coordinator, on the server)
def sweep(ctx, days: int = 30, top: int = 15, queue: bool = False, max_pages: int = 40) -> list[dict]:
    """Read-only look at the last `days` of Contracts Finder + Find a Tender with the same rules as the daily job.
    Returns the top open opportunities (no blockers first). Writes nothing unless queue=True, which queues them for
    Ray exactly like the daily job (never twice)."""
    now = ctx.now()
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    today = now.date().isoformat()
    holidays = bank_holidays(ctx, refresh=False)          # cached copy + built-in list: no writes
    found: dict[str, dict] = {}
    failed: set = set()
    for source, url, params, link in _queries(since):
        for rel in _ocds(ctx, url, params, source, max_pages=max_pages, log=queue, failed=failed):
            info = judge(rel, today, holidays)
            if not info:
                continue
            prev = found.get(info["key"])
            if prev is None or info["score"] > prev["score"]:
                found[info["key"]] = {**info, "url": link(rel), "source": source,
                                      "value": _value(rel.get("tender") or {})}
    ranked = sorted(found.values(), key=_rank_key)[:top]
    if queue:
        label = {"contracts_finder": "Contracts Finder", "find_a_tender": "Find a Tender"}
        for x in ranked:
            meta = {"end": x["end"], "score": x["score"], "blockers": x["blockers"], "buyer": x["buyer"],
                    "opens": x.get("opens") or None, "planned": bool(x.get("planned"))}
            x["queued"] = _queue(ctx, x["title"], f"{x['detail']} [{label[x['source']]}]", x["url"], x["key"], meta)
    return ranked


def format_sweep(rows: list[dict], today: date) -> str:
    if not rows:
        return "No open opportunities matched (London repairs/maintenance, 5+ working days left)."
    out = [f"Top {len(rows)} open opportunities (no blockers first; heads-ups marked COMING UP):"]
    for i, x in enumerate(rows, 1):
        end = date.fromisoformat(x["end"]) if x["end"] else None
        if x.get("planned"):
            when = (f"COMING UP: opens on {nice_date(date.fromisoformat(x['opens']))}" if x.get("opens")
                    else "COMING UP: opening date not given yet")
        else:
            when = f"closes {nice_date(end)} ({x['left']} working days)" if end else "no deadline stated"
        flag = ("BLOCKED: " + "; ".join(x["blockers"])) if x["blockers"] else "no blockers"
        out.append(f"{i:2}. [{x['score']:>2}] {x['title'][:90]}\n    {money(x.get('value'))} · {when} · {flag}"
                   f"\n    {x['url'] or '(no link)'}" + ("  → queued" if x.get("queued") else ""))
    return "\n".join(out)


def main(argv=None) -> str:
    """docker compose exec -T leadbot python -m leadbot.finder.tenders sweep [--days 30] [--top 15] [--queue]
    Read-only unless --queue (then the results go to Ray's Telegram queue, never twice)."""
    import argparse
    from ..context import build_context
    ap = argparse.ArgumentParser(prog="python -m leadbot.finder.tenders",
                                 description="Tender sweep: Contracts Finder + Find a Tender with ConstFix's rules")
    ap.add_argument("command", choices=["sweep"])
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--queue", action="store_true", help="also queue them for Ray in Telegram (never twice)")
    a = ap.parse_args(argv)
    ctx = build_context()
    text = format_sweep(sweep(ctx, a.days, a.top, a.queue), ctx.now().date())
    print(text)
    return text


if __name__ == "__main__":
    main()
