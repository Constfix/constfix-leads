"""Find firms' contractor / supplier registration pages (polite fetcher: robots.txt, per-host delay, cache).

Sources: firms we already have (verified / contacted, plus those the checker set aside as 'supplier portal only').
For each firm: its home page and, if needed, its contact / about page are read for links like 'become a supplier',
'contractor registration', 'approved contractor', 'join our supply chain', 'supplier onboarding', 'PQQ'.
Each find is stored in the `registrations` table with its kind:
  form      - a web form on their site (the bot fills it; sends it itself when nothing is left for Ray)
  portal    - an account portal (In-Tend, Delta, ProContract, Atamis...) or a form that needs a sign-up: Ray's job
  document  - a PDF / Word PQQ to download (the bot prepares a filled copy, Ray sends it)
  email     - 'email us your documents' (the bot drafts the email, Ray sends it)
  info      - a page that only describes the process (kept for Ray)
"""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .store import ensure_table, upsert

REG_LINK = re.compile(
    r"become\s+(?:a|an|our)\s+(?:approved\s+)?(?:supplier|contractor|partner|subcontractor)|"
    r"(?:supplier|contractor|subcontractor|trade)s?\s+(?:registration|application|onboarding|enquir\w*|portal|sign[\s-]?up|form)|"
    r"(?:register|apply)\s+(?:as\s+)?(?:a|an)\s+(?:approved\s+)?(?:supplier|contractor|subcontractor|tradesperson)|"
    r"approved\s+(?:contractor|supplier)s?|join\s+(?:our\s+)?(?:supply\s+chain|approved\s+list|contractor\s+(?:list|panel|network))|"
    r"supply\s+chain\s+(?:partner|application|registration)|work\s+(?:with|for)\s+us\s*[:-]?\s*(?:contractors|suppliers|trades)|"
    r"(?:for|information\s+for)\s+(?:suppliers|contractors)\b|\bpqq\b|pre[\s-]?qualification|supplier\s+onboarding|"
    r"contractor\s+(?:pack|questionnaire)", re.I)
REG_PATH = re.compile(r"supplier|contractor|subcontract|supply-?chain|procurement|pqq|prequal|tender|vendor|"
                      r"work-?with-?us|partner-?with-?us|trade-?partner", re.I)
NOT_REG = re.compile(r"careers?|vacanc|\bjobs?\b|recruit|news|blog|privacy|cookie|login\b|sign\s*in|tenant|resident|"
                     r"report\s+a\s+repair", re.I)
PORTAL_HOSTS = re.compile(r"in-?tendhost|delta-esourcing|procontract|due-north|mytenders|atamis|achilles|"
                          r"constructionline|jaggaer|bravosolution|proactis|supplierregistration|localsupplychain|"
                          r"sourcingportal|ariba|coupa|oracle|sap\.com|eu-supply|tenderlink|supplier\.io", re.I)
EMAIL_REQUEST = re.compile(r"(?:e-?mail|send)\s+(?:us\s+)?(?:your|a\s+copy\s+of\s+your|the\s+following)\s+"
                           r"(?:details|documents|insurance|accreditations|certificates|company\s+information|cv)|"
                           r"please\s+(?:e-?mail|send)\s+[\w.+-]+@", re.I)
ACCOUNT_TEXT = re.compile(r"create\s+(?:an?\s+)?account|register\s+(?:an?\s+)?account|log\s*in|sign\s*in|"
                          r"username|password", re.I)
DOC_EXT = re.compile(r"\.(?:pdf|docx?|xlsx?)(?:$|\?)", re.I)
PER_FIRM_PAGES = 3


def _links(html: str, base: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base, a["href"].strip())
        if not href.startswith(("http://", "https://", "mailto:")):
            continue
        out.append((href.split("#")[0], re.sub(r"\s+", " ", a.get_text(" ", strip=True))[:120]))
    return out


def find_reg_links(html: str, base: str) -> list[tuple[str, str]]:
    """Registration links on a page, best first. Same site or a known supplier-portal host; never careers etc."""
    host = (urlparse(base).hostname or "").removeprefix("www.")
    seen, out = set(), []
    for href, text in _links(html, base):
        if href.startswith("mailto:"):
            continue
        p = urlparse(href)
        h = (p.hostname or "").removeprefix("www.")
        hit_text = bool(REG_LINK.search(text))
        hit_path = bool(REG_PATH.search(p.path)) and (hit_text or bool(re.search(r"supplier|contractor", p.path, re.I)))
        if not (hit_text or hit_path) or NOT_REG.search(text + " " + p.path):
            continue
        if h != host and not PORTAL_HOSTS.search(h):
            continue
        if href in seen:
            continue
        seen.add(href)
        out.append((href, text))
    out.sort(key=lambda x: (not REG_LINK.search(x[1]), bool(PORTAL_HOSTS.search(urlparse(x[0]).hostname or ""))))
    return out[:4]


def static_fields(html: str) -> list[dict]:
    """What a page's biggest form asks (labels / names), read from the HTML: for the stored 'what it asks for' list."""
    soup = BeautifulSoup(html or "", "lxml")
    best, best_n = None, 0
    for f in soup.find_all("form"):
        n = len(f.find_all(["input", "select", "textarea"]))
        if n > best_n:
            best, best_n = f, n
    if best is None:
        return []
    out = []
    for el in best.find_all(["input", "select", "textarea"]):
        t = (el.get("type") or el.name or "").lower()
        if t in ("hidden", "submit", "button", "image", "reset"):
            continue
        lab = ""
        if el.get("id"):
            lt = soup.find("label", attrs={"for": el.get("id")})
            lab = lt.get_text(" ", strip=True) if lt else ""
        if not lab and el.find_parent("label"):
            lab = el.find_parent("label").get_text(" ", strip=True)
        out.append({"label": (lab or el.get("placeholder") or el.get("aria-label") or el.get("name") or "")[:80],
                    "type": t, "required": el.has_attr("required") or "*" in lab})
    return out[:60]


def kind_of(url: str, html: str | None) -> tuple[str, list[dict], str]:
    """-> (kind, fields, note) for a registration page."""
    host = urlparse(url).hostname or ""
    if DOC_EXT.search(url):
        return "document", [], "a PQQ / application document to download"
    if PORTAL_HOSTS.search(host):
        return "portal", [], "supplier portal: needs an account"
    text = BeautifulSoup(html or "", "lxml").get_text(" ", strip=True)[:20000] if html else ""
    fields = static_fields(html or "")
    if any(f["type"] == "password" for f in fields):
        return "portal", fields, "the form creates an account (password)"
    if len(fields) >= 3:
        return "form", fields, ""
    if html:
        docs = [h for h, _t in _links(html, url) if DOC_EXT.search(h) and re.search(r"pqq|questionnaire|application|"
                                                                                 r"registration|supplier|contractor", h, re.I)]
        if docs:
            return "document", [], docs[0]
        if any(PORTAL_HOSTS.search(urlparse(h).hostname or "") for h, _t in _links(html, url)):
            return "portal", [], "page sends suppliers to a portal"
        if EMAIL_REQUEST.search(text):
            return "email", [], "asks for your details by email"
        if ACCOUNT_TEXT.search(text) and len(fields) >= 1:
            return "portal", fields, "sign-in / account page"
    return "info", fields, ""


def candidates(ctx, limit: int = 40) -> list:
    """Firms to look at: verified / contacted with a website, plus the checker's 'supplier portal only' firms;
    each looked at once every 60 days; never suppressed firms (send_gate checks again before any send)."""
    ensure_table(ctx.db)
    return ctx.db.all(
        "SELECT f.* FROM firms f WHERE f.website IS NOT NULL AND f.domain IS NOT NULL "
        "AND (f.status IN ('verified','contacted') OR (f.status='rejected' AND f.reject_reason LIKE '%supplier portal%')) "
        "AND COALESCE(f.segment, '') != 'subcontract_partner' "     # LEAD3: never a subcontract firm's own application

        "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key = 'reg_looked:' || f.id AND kv.value >= date('now','-60 days')) "
        "ORDER BY (f.reject_reason LIKE '%supplier portal%') DESC, f.score DESC, f.id LIMIT ?", (int(limit),))


def look(ctx, firm) -> list[dict]:
    """Read the firm's site for registration pages; store every find. -> the finds."""
    fetch = ctx.fetcher
    home = firm["website"]
    pages = [home]
    finds: list[dict] = []
    seen: set[str] = set()
    ctx.db.kv_set(f"reg_looked:{firm['id']}", ctx.now().date().isoformat())
    for n, url in enumerate(pages):
        if n >= PER_FIRM_PAGES:
            break
        try:
            page = fetch.get(url)
        except Exception:
            continue
        if not page.ok:
            continue
        links = find_reg_links(page.text, page.final_url or url)
        if not links and n == 0:                   # look one level deeper: contact / about / footer pages
            for href, text in _links(page.text, page.final_url or url):
                p = urlparse(href)
                if (p.hostname or "").removeprefix("www.") == (urlparse(home).hostname or "").removeprefix("www.") \
                        and re.search(r"contact|about|work-?with|partner", p.path + " " + text, re.I) \
                        and href not in pages:
                    pages.append(href)
                if len(pages) >= PER_FIRM_PAGES:
                    break
        for href, text in links:
            if href in seen:
                continue
            seen.add(href)
            sub = None
            if not DOC_EXT.search(href) and not PORTAL_HOSTS.search(urlparse(href).hostname or ""):
                try:
                    sub = fetch.get(href)
                except Exception:
                    sub = None
            kind, fields, note = kind_of(href, sub.text if sub is not None and sub.ok else None)
            rec = {"firm_id": firm["id"], "url": href, "kind": kind, "link_text": text, "fields": fields,
                   "note": note if not note.startswith("http") else "", "doc_url": note if note.startswith("http") else None}
            upsert(ctx.db, rec)
            finds.append(rec)
    if finds:
        ctx.db.log_event("registration_found", firm["id"], "registrations",
                         {"n": len(finds), "kinds": sorted({f["kind"] for f in finds})})
    return finds


def run(ctx, limit: int = 40) -> dict:
    out = {"looked": 0, "found": 0, "by_kind": {}}
    if ctx.paused:
        return out
    for firm in candidates(ctx, limit):
        out["looked"] += 1
        for f in look(ctx, firm):
            out["found"] += 1
            out["by_kind"][f["kind"]] = out["by_kind"].get(f["kind"], 0) + 1
    ctx.db.log_event("registrations_discovery", source="registrations", data=out)
    return out


def fields_json(fields: list[dict]) -> str:
    return json.dumps(fields[:60], separators=(",", ":"))
