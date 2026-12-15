"""Tenders for Ray's queue (free sources): Contracts Finder and Find a Tender OCDS APIs, Stotles alert emails.

Only open, recent repairs / maintenance / voids work in London and nearby counties is queued (kind 'tender').
Stotles: IMAP to sales@, mailbox opened read-only, BODY.PEEK only: never marks read, moves or deletes.
A tender already queued once (whatever its status now) is never queued again.
"""
from __future__ import annotations

import email
import imaplib
import json
import re
from datetime import timedelta

import httpx

from .directories import parse

CF_URL = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
FTS_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
MAX_PAGES = 5
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

WORK = re.compile(r"(?i)\b(repairs?|maintenance|voids?( works| propert\w+)?|planned works|minor works|handyman|"
                  r"property services|building works|refurbishment|reinstatement)\b")
BUILDING = re.compile(r"(?i)\b(hous\w*|homes?|dwellings?|propert\w*|buildings?|estates?|flats?|blocks?|premises|"
                      r"voids?|schools?|offices?|tenanted|leasehold\w*)\b")
NOT_OURS = re.compile(r"(?i)\b(vehicles?|fleet|software|ict|it support|it services|highways?|roads?|grounds|lifts?|"
                      r"elevators?|medical|clinical|aircraft|vessels?|railways?|printers?|catering|cleaning|"
                      r"telecoms?|network|ambulances?|helicopters?)\b")
CPV_GOOD = ("507", "4545", "45421", "45442")   # building installation repairs; building completion / refurbishment
REGION = re.compile(r"(?i)\b(london|hertfordshire|essex|kent|surrey|berkshire|buckinghamshire|bedfordshire|"
                    r"middlesex)\b|\b(UKI|UKH2|UKH3|UKJ1|UKJ2|UKJ4|TLI|TLH2|TLH3|TLJ1|TLJ2|TLJ4)")
POSTCODE = re.compile(r"\b(E|EC|N|NW|SE|SW|W|WC|BR|CR|DA|EN|HA|IG|KT|RM|SM|TW|UB|LU|SG|AL|WD|HP|CM|SS|ME|TN|RH|"
                      r"GU|RG|SL)\d")
NOISE = re.compile(r"(?i)unsubscribe|view (it )?in (your )?browser|manage|settings|privacy|log ?in|preferences")


def _ocds(ctx, url: str, params: dict | None, source: str) -> list[dict]:
    releases: list[dict] = []
    for _ in range(MAX_PAGES):
        try:
            r = ctx.fetcher.client.get(url, params=params)
        except httpx.HTTPError as e:
            ctx.db.log_event("source_error", source=source, data={"error": type(e).__name__})
            break
        if r.status_code != 200:     # CF: 403 = rate limited (wait 5 min); FTS: 429/503 + Retry-After. Stop.
            ctx.db.log_event("source_error", source=source, data={"status": r.status_code})
            break
        data = r.json()
        releases += data.get("releases") or []
        nxt = (data.get("links") or {}).get("next")
        if not nxt:
            break
        url, params = nxt, None
    return releases


def judge(rel: dict, today: str) -> dict | None:
    """Return title/buyer/detail if this release is an open repairs-type tender near London, else None."""
    t = rel.get("tender") or {}
    title = (t.get("title") or rel.get("title") or "").strip()
    text = f"{title} {t.get('description') or rel.get('description') or ''}"
    items = t.get("items") or []
    cpvs = [c.get("id") or "" for c in [t.get("classification") or {}]
            + [i.get("classification") or {} for i in items]
            + [a for i in items for a in i.get("additionalClassifications") or []]]
    if not title or NOT_OURS.search(title):
        return None
    if not (any(c.startswith(CPV_GOOD) for c in cpvs) or (WORK.search(text) and BUILDING.search(text))):
        return None
    if t.get("status") not in (None, "active"):
        return None
    end = (t.get("tenderPeriod") or {}).get("endDate") or ""
    if end and end[:10] < today:
        return None
    where = [t.get("deliveryAddresses"), t.get("deliveryLocations")]
    for i in items:
        where += [i.get("deliveryAddresses"), i.get("deliveryAddress"), i.get("deliveryLocation"),
                  i.get("deliveryLocations")]
    where += [p.get("address") for p in rel.get("parties") or [] if "buyer" in (p.get("roles") or [])]
    blob = json.dumps(where)
    if not (REGION.search(blob) or POSTCODE.search(blob)):
        return None
    buyer = (rel.get("buyer") or {}).get("name") or ""
    value = t.get("value") or {}
    detail = "; ".join(x for x in [buyer, f"closes {end[:10]}" if end else "",
                                   f"value {value.get('amount')} {value.get('currency', '')}".strip()
                                   if value.get("amount") else ""] if x)
    return {"title": f"{title} ({buyer})"[:200] if buyer else title[:200], "detail": detail}


def _queue(ctx, title: str, detail: str, url: str | None) -> bool:
    if ctx.db.one("SELECT 1 FROM ray_queue WHERE kind='tender' AND (title=? OR (? IS NOT NULL AND url=?))",
                  (title, url, url)):
        return False
    ctx.db.queue_for_ray("tender", title, detail, url)
    return True


def _cf_link(rel: dict) -> str | None:     # needs live check: notice URL derived from the ocid
    uid = re.sub(r"^ocds-[a-z0-9]+-", "", rel.get("ocid") or "")
    return f"https://www.contractsfinder.service.gov.uk/Notice/{uid}" if uid else None


def _fts_link(rel: dict) -> str | None:    # needs live check: notice id like 012345-2026
    m = re.search(r"\d{6}-\d{4}", rel.get("id") or "")
    return f"https://www.find-tender.service.gov.uk/Notice/{m.group(0)}" if m else None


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
    n = 0
    for source, url, params, link in (
        ("contracts_finder", CF_URL, {"publishedFrom": since, "stages": "tender", "limit": 100}, _cf_link),
        ("find_a_tender", FTS_URL, {"updatedFrom": since, "stages": "tender", "limit": 100}, _fts_link),
    ):
        for rel in _ocds(ctx, url, params, source):
            info = judge(rel, today)
            if info and _queue(ctx, info["title"], f"{info['detail']} [{source}]", link(rel)):
                n += 1
    n += read_stotles(ctx)
    ctx.db.kv_set("tenders_since", (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S"))
    ctx.db.log_event("tenders_run", data={"queued": n})
    return n
