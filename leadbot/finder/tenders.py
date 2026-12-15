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
MIN_WORKING_DAYS = 5           # time to read, register on the portal and respond
BIG_VALUE = 1_000_000          # above this: only if open to new suppliers or split into SME lots
HUGE_VALUE = 25_000_000        # above this: only DPS / open framework / approved list
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
_sleep = time.sleep

WORK = re.compile(r"(?i)\b(repairs?|maintenance|voids?( works| propert\w+)?|planned works|minor works|handyman|"
                  r"property services|building works|refurbishment|reinstatement|disrepair|damp( and|/|&) ?mould|"
                  r"decent homes|fire doors?|making good|redecorat\w+|joinery|plumbing|roof(ing)? repairs?|"
                  r"empty homes?|term (service|contract)|multi[- ]trades?|general builders?)\b")
STRONG = re.compile(r"(?i)\b(responsive|reactive) (repairs?|maintenance)|\bvoids?\b|empty homes?|disrepair|"
                    r"damp( and|/|&) ?mould|minor works|handyman|multi[- ]trades?")
BUILDING = re.compile(r"(?i)\b(hous\w*|homes?|dwellings?|propert\w*|buildings?|estates?|flats?|blocks?|premises|"
                      r"voids?|schools?|academ\w+|offices?|tenanted|leasehold\w*|council|depots?|libraries|"
                      r"community (centres?|buildings?)|surgery|surgeries|health ?cent\w+)\b")
NOT_OURS = re.compile(r"(?i)\b(vehicles?|fleet|software|ict|it support|it services|highways?|roads?|grounds|lifts?|"
                      r"elevators?|medical|clinical|aircraft|vessels?|railways?|printers?|catering|cleaning|"
                      r"telecoms?|network|ambulances?|helicopters?|consultancy|consultants|architect\w*|design team|"
                      r"insurance services|legal services|recruitment|agency staff|security guard\w*|waste collection|"
                      r"pest control|bridges?|marine|dredging|cctv systems?)\b")
# Open-to-new-suppliers routes: the realistic way in for a small contractor.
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


def _ocds(ctx, url: str, params: dict | None, source: str) -> list[dict]:
    releases: list[dict] = []
    retried = False
    pages = 0
    while pages < MAX_PAGES:
        try:
            r = ctx.fetcher.client.get(url, params=params)
        except httpx.HTTPError as e:
            ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__})
            break
        if r.status_code in (429, 503) and not retried:     # FTS: wait Retry-After once if it's short
            wait = r.headers.get("Retry-After", "")
            if wait.isdigit() and int(wait) <= 20:
                retried = True
                _sleep(int(wait))
                continue
        if r.status_code != 200:     # CF: 403 = rate limited (wait 5 min); FTS: 429/503 + Retry-After. Stop.
            ctx.db.log_event("source_error", source=source, data={"status": r.status_code})
            break
        pages += 1
        data = r.json()
        releases += data.get("releases") or []
        nxt = (data.get("links") or {}).get("next")
        if not nxt:
            break
        url, params = nxt, None
    return releases


def working_days(start: date, end: date) -> int:
    """Mon-Fri days after `start` up to and including `end` (bank holidays not counted out)."""
    if end <= start:
        return 0
    days = (end - start).days
    full, rest = divmod(days, 7)
    n = full * 5
    for i in range(1, rest + 1):
        if (start + timedelta(days=full * 7 + i)).weekday() < 5:
            n += 1
    return n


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


def _value(t: dict) -> float | None:
    for k in ("value", "minValue"):
        v = (t.get(k) or {}).get("amount")
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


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


def judge(rel: dict, today: str) -> dict | None:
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
    if t.get("status") not in (None, "active", "planned"):
        return None
    route = ROUTE.search(text)
    lots = t.get("lots") or []
    sme = bool((t.get("suitability") or {}).get("sme")) or bool(re.search(r"(?i)\bSMEs?\b", text))
    # deadline
    end = ((t.get("tenderPeriod") or {}).get("endDate") or "")[:10]
    t0 = date.fromisoformat(today)
    left = None
    if end:
        try:
            end_d = date.fromisoformat(end)
        except ValueError:
            end_d = None
        if end_d is not None:
            if end_d < t0:
                return None
            left = working_days(t0, end_d)
            if left < MIN_WORKING_DAYS:
                return None
    # value band
    value = _value(t)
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
    work = sorted({m.group(0).lower() for m in STRONG.finditer(text)})[:3]
    bits = [f"Buyer: {buyer} ({btype})" if buyer else f"Buyer type: {btype}"]
    if end:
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
    if end and left is not None:
        decide = date.fromisoformat(end)
        for _ in range(3):                      # 3 working days before it closes
            decide -= timedelta(days=1)
            while decide.weekday() >= 5:
                decide -= timedelta(days=1)
        todo += f" by {nice_date(max(decide, t0))}"
    detail = " · ".join(bits) + ". " + todo + "."
    head = f"{title} ({buyer})" if buyer else title
    return {"title": head[:200], "detail": detail, "score": score, "buyer": buyer, "end": end,
            "key": dedupe_key(title, buyer)}


def dedupe_key(title: str, buyer: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", " ", f"{buyer} | {title}".lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


def _queue(ctx, title: str, detail: str, url: str | None, key: str | None = None) -> bool:
    if key and ctx.db.kv_get(f"tender_seen:{key}"):
        return False
    if ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='tender' AND (title=? OR (? IS NOT NULL AND url=?))",
                  (title, url, url)):
        return False
    ctx.db.queue_for_ray("tender", title, detail, url)
    if key:
        ctx.db.kv_set(f"tender_seen:{key}", ctx.now().date().isoformat())
    return True


def _cf_link(rel: dict) -> str | None:
    """Contracts Finder notice page. The OCDS release carries it as tender.documents[documentType=tenderNotice];
    otherwise it is the release id without its numeric suffix (checked live 15 Dec: release id
    '7eeb3a8e-…-c89d7-918207' -> /Notice/7eeb3a8e-…-c89d7). The ocid's GUID is a different id."""
    for d in (rel.get("tender") or {}).get("documents") or []:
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


def run_tenders(ctx) -> int:
    if ctx.paused:
        return 0
    now = ctx.now()
    since = ctx.db.kv_get("tenders_since") or (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%S")
    today = now.date().isoformat()
    found: dict[str, tuple[dict, str | None, str]] = {}
    seen = 0
    for source, url, params, link in (
        ("contracts_finder", CF_URL, {"publishedFrom": since, "stages": "tender", "limit": 100}, _cf_link),
        ("find_a_tender", FTS_URL, {"updatedFrom": since, "stages": "tender", "limit": 100}, _fts_link),
    ):
        for rel in _ocds(ctx, url, params, source):
            seen += 1
            info = judge(rel, today)
            if not info:
                continue
            prev = found.get(info["key"])           # same tender on both sites: keep one (prefer the higher score)
            if prev is None or info["score"] > prev[0]["score"]:
                found[info["key"]] = (info, link(rel), source)
    ranked = sorted(found.values(), key=lambda x: (-x[0]["score"], x[0]["end"] or "9999"))
    n = 0
    label = {"contracts_finder": "Contracts Finder", "find_a_tender": "Find a Tender"}
    for info, url, source in ranked:
        if n >= MAX_QUEUE_PER_RUN:
            break
        if _queue(ctx, info["title"], f"{info['detail']} [{label[source]}]", url, info["key"]):
            n += 1
    n += read_stotles(ctx)
    ctx.db.kv_set("tenders_since", (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"))
    ctx.db.log_event("tenders_run", data={"queued": n, "checked": seen, "matched": len(found)})
    return n
