"""Junk firm names (IMP6, 16 Dec). Firms found by web search (source 'brave'), Google Places and the certificate log
get a placeholder name: a piece of the page title or the domain. Live 16 Dec: 'London EC2M', 'Brentwood Brentwood',
'HOME', 'Managing agent', 'Essex', '2 Year Guarantee', 'Ideal Serviced Accommodation In Brentwood For Contractors'.
That name goes into the subject line ('Repairs contractor for London EC2M') and the {firm} slot of the message.

    junk_name(name, places)        -> why the name is a page title, or None for a real-looking name
    better_name(ch_name, site_name, places) -> the Companies House name (tidied), else og:site_name, else None
    tidy_ch_name('FRASER BOND LIMITED') -> 'Fraser Bond Limited'

The checker (check._name) renames a junk-named firm to its registered name or its site name; with neither, the firm
is rejected 'needs re-check' so nothing is sent under a page title.
"""
from __future__ import annotations

import json
import re

# sources whose name is a placeholder taken from a page title or a domain (finder/brave.py, places.py, ctlog.py)
PLACEHOLDER_SOURCES = ("brave", "places", "ctlog", "claude_ws")   # LEAD3: claude_ws names come from a model

# words that make a name a company name (with them, a place-only name is still a name: 'Brentwood Lettings')
COMPANY_WORDS = {"ltd", "limited", "llp", "plc", "co", "company", "group", "partners", "partnership", "associates",
                 "lettings", "letting", "estates", "estate", "properties", "property", "management", "residential",
                 "homes", "agents", "agency", "surveyors", "consultants", "consultancy", "holdings", "investments",
                 "living", "lets", "realty", "rentals", "housing", "developments", "assets", "services", "sons"}
# words with no name in them (page-title filler)
FILLER = {"a", "an", "the", "and", "&", "of", "in", "on", "at", "for", "to", "by", "with", "near", "me", "your", "our",
          "you", "we", "us", "my", "welcome", "contact", "about", "home", "page", "homepage", "official", "site",
          "website", "best", "top", "local", "leading", "trusted", "independent", "professional", "expert", "experts",
          "specialist", "specialists", "quality", "affordable", "cheap", "online", "free", "new", "news", "blog",
          "year", "years", "guarantee", "guaranteed", "service", "services", "solutions", "uk", "england", "british",
          "greater", "central", "north", "south", "east", "west", "city", "area", "areas", "covering", "based",
          "accommodation", "serviced", "apartments", "apartment", "rooms", "contractors", "contractor", "ideal",
          "design", "install", "installation", "tiles", "tiling", "showroom", "bathroom", "bathrooms", "kitchen",
          "kitchens", "repairs", "repair", "maintenance", "cleaning", "builders", "plumbing", "plumber", "electrician",
          "block", "blocks", "managing", "agent", "agents", "management", "manager", "managers", "lettings", "letting",
          "estate", "estates", "property", "properties", "residential", "commercial", "sales", "rent", "rental",
          "rentals", "buy", "sell", "let", "lets", "flats", "flat", "homes", "house", "houses", "office", "offices",
          "team", "people", "staff", "clients", "client", "landlords", "landlord", "tenants", "tenant", "leaseholders",
          "freeholders", "residents", "valuation", "valuations", "search", "find", "results", "listing", "listings"}
# built-in places on top of the tunables' boroughs and towns (counties, well-known London districts)
PLACES = {"london", "essex", "kent", "surrey", "sussex", "middlesex", "hertfordshire", "herts", "berkshire", "berks",
          "buckinghamshire", "bucks", "bedfordshire", "beds", "fulham", "hammersmith", "kensington", "chelsea",
          "battersea", "clapham", "brixton", "mayfair", "marylebone", "belgravia", "knightsbridge", "pimlico",
          "victoria", "soho", "holborn", "shoreditch", "hoxton", "islington", "camden", "hampstead", "highgate",
          "putney", "wimbledon", "balham", "tooting", "streatham", "dulwich", "peckham", "docklands", "stratford",
          "canary", "wharf", "notting", "hill", "paddington", "bayswater", "maida", "vale", "chiswick", "ealing",
          "acton", "richmond", "twickenham", "kingston", "croydon", "bromley", "romford", "ilford", "barking",
          "walthamstow", "leyton", "hackney", "dalston", "finchley", "barnet", "enfield", "harrow", "wembley",
          "hendon", "edgware", "watford", "brentwood", "chelmsford", "southend", "basildon", "dartford", "sevenoaks",
          "guildford", "woking", "reading", "slough", "luton", "stevenage", "west", "end", "borough", "wandsworth",
          "lambeth", "southwark", "greenwich", "lewisham", "westminster", "city", "uk", "england"}
_PLACE_STOP = {"and", "of", "upon", "the", "on", "in", "st", "saint", "city"}

PAGE_TITLES = {"home", "home page", "homepage", "welcome", "index", "untitled", "coming soon", "contact", "contact us",
               "about", "about us", "our services", "services", "news", "blog", "testimonials", "careers", "jobs",
               "privacy policy", "terms", "terms and conditions", "cookie policy", "page not found", "not found",
               "404", "login", "log in", "sign in", "my account", "portal", "landlords", "tenants", "leaseholders",
               "block management", "property management", "estate management", "lettings", "sales", "residential",
               "managing agent", "managing agents", "block managers", "property managers", "estate agents",
               "letting agents", "faq", "faqs", "help", "search", "results", "properties", "property", "rent",
               "to let", "for sale", "maintenance", "repairs", "report a repair", "report a fault"}
ROLE = re.compile(r"^(?:the\s+)?(?:clerk|secretary|company secretary|chair(?:man|person)?|treasurer|director|"
                  r"trustees?|managing agents?|property managers?|block managers?|estate managers?|letting agents?|"
                  r"estate agents?|surveyors?|caretakers?|concierge|porters?|accountants?)"
                  r"(?:\s+(?:to|of|for)\s+(?:the\s+)?[a-z ]{2,40})?$")
POSTCODE = re.compile(r"^(?:[a-z]{1,2}\d[a-z\d]?)(?:\s*\d[a-z]{2})?$")
OUTWARD = re.compile(r"^[a-z]{1,2}\d[a-z\d]?$")
INWARD = re.compile(r"^\d[a-z]{2}$")
_TITLE_PLACE = re.compile(r"(?i)\b(?:in|near|across|serving|covering|throughout)\s+([A-Z][\w'\-]+)")
MAX_WORDS = 8


def _words(s: str) -> list[str]:
    t = (s or "").lower().replace("’", "'").replace("&", " & ")
    return [w for w in re.split(r"[^a-z0-9&']+", t) if w and w != "'"]


def place_words(places: list[str] | tuple[str, ...] | None = None) -> set[str]:
    out = set(PLACES)
    for p in places or ():
        out |= {w for w in _words(p) if w not in _PLACE_STOP and len(w) > 2}
    return out


def junk_name(name: str | None, places: list[str] | tuple[str, ...] | None = None) -> str | None:
    """Why `name` looks like a page title rather than a firm's name; None for a real-looking name.
    Tuned to the live examples (16 Dec): never junk for 'Brentwood Lettings', 'LMV Properties', 'Leaders',
    'EC Residential', 'AJ Premier Property', 'A Dandy Wren'."""
    raw = " ".join((name or "").split())
    if len(raw) < 2:
        return "empty name"
    words = _words(raw)
    if not words:
        return "no letters in name"
    low = " ".join(w for w in words if w != "&")
    pw = place_words(places)
    if low in PAGE_TITLES:
        return "page title, not a name"
    if ROLE.match(low):
        return "a role or job title, not a firm"
    # 'London EC2M', 'N1 7BJ', 'SW1 London': only places and postcode parts
    if any(OUTWARD.match(w) for w in words) and all(OUTWARD.match(w) or INWARD.match(w) or w in pw for w in words):
        return "a postcode, not a name"
    if len(words) >= 2 and len(set(words)) == 1:
        return "the same word repeated"
    if ":" in raw:
        return "page title (has ':')"
    if len(words) > MAX_WORDS:
        return "too long for a name (page title)"
    # 'Lawson Rutter Estate Agents in Fulham, ...', 'Serviced Accommodation In Brentwood For Contractors'
    for m in _TITLE_PLACE.finditer(raw):
        if m.group(1).lower() in pw:
            return f"page title ('… {m.group(0)}')"
    # 'Bathroom Showroom London, Fulham, Wandsworth, Battersea' / 'Design, Install, Tiles, Online'
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) >= 3 and all(len(_words(p)) <= 2 for p in parts):
        return "a list of words (page title)"
    if len(parts) >= 2 and sum(1 for p in parts if set(_words(p)) <= pw) >= 2:
        return "a list of places (page title)"
    distinct = [w for w in words if w not in pw and w not in FILLER and w not in COMPANY_WORDS
                and not w.isdigit() and not POSTCODE.match(w) and w != "&"]
    if distinct:
        return None
    has_place = any(w in pw for w in words)
    has_company = any(w in COMPANY_WORDS for w in words)
    if has_place and has_company:
        return None                         # 'Brentwood Lettings', 'Croydon Estates': plausibly a real firm
    if all(w in pw for w in words if w != "&"):
        return "a place name, not a firm"
    return "no company name in it (generic words only)"


_SMALL = {"and", "of", "the", "for", "in", "at", "on", "to", "by"}
_KEEP_UPPER = {"ltd", "llp", "plc", "uk", "rtm", "rmc", "cic", "lp"}


def tidy_ch_name(name: str | None) -> str:
    """Companies House names are upper case: 'FRASER BOND LIMITED' -> 'Fraser Bond Limited',
    'LMV PROPERTIES LTD' -> 'LMV Properties Ltd', 'SMITH & SONS (LONDON) LLP' -> 'Smith & Sons (London) LLP'.
    A name that already has lower-case letters is kept as it is."""
    n = " ".join((name or "").split())
    if not n or n != n.upper():
        return n
    out = []
    for i, tok in enumerate(n.split(" ")):
        def fix(m: re.Match, i=i) -> str:
            w = m.group(0)
            lw = w.lower()
            if lw == "ltd":
                return "Ltd"
            if i > 0 and lw in _SMALL:
                return lw
            if lw == "co":
                return "Co"
            # initials and acronyms stay upper case: 'AJ', 'EC', 'LMV', 'RTM', 'LLP' (but 'Ash', 'Bow' don't)
            if lw in _KEEP_UPPER or len(w) <= 2 or (len(w) == 3 and not re.search(r"[AEIOUY]", w)):
                return w
            return w[:1] + w[1:].lower()
        out.append(re.sub(r"[A-Z][A-Z']*", fix, tok))
    return " ".join(out)


def better_name(ch_name: str | None, site_name: str | None, places=None) -> tuple[str, str] | None:
    """(new name, where it came from) for a junk-named firm: the registered name first (it's what Companies House
    confirmed for this site), else the site's own og:site_name when that isn't junk too; else None."""
    if ch_name and ch_name.strip():
        return tidy_ch_name(ch_name)[:120], "companies_house"
    sn = " ".join((site_name or "").split())
    if sn and not junk_name(sn, places):
        return sn[:120], "og:site_name"
    return None


def _ch_name_of(evidence: str | None) -> str | None:
    try:
        d = json.loads(evidence or "")
    except (TypeError, ValueError):
        return None
    n = d.get("companies_house") if isinstance(d, dict) else None
    return n.strip() if isinstance(n, str) and n.strip() else None


def ch_name_checked(db, firm_id: int) -> str | None:
    """LEAD3 16 Dec: the Companies House name the checker confirmed for a firm, from its last 'verified' event. Live
    (diag lead3-r-8), firms.corporate_evidence is empty for all 347 web-search firms: the checker keeps its corporate
    evidence in that event, not in the column."""
    raw = db.scalar("SELECT data FROM events WHERE type='verified' AND firm_id=? ORDER BY id DESC LIMIT 1",
                    (firm_id,), default=None)
    try:
        ce = (json.loads(raw) or {}).get("corporate_evidence") if raw else None
    except (TypeError, ValueError, AttributeError):
        return None
    n = ce.get("companies_house") if isinstance(ce, dict) else None
    return n.strip() if isinstance(n, str) and n.strip() else None


def sweep(ctx, apply: bool = True, limit: int = 500) -> dict:
    """Firms checked before IMP6 that still carry a junk placeholder name (job_recheck, hourly; cheap: SQL + regex):
    - verified or contacted with a Companies House name in its corporate evidence (the column, or - LEAD3 - the
      checker's 'verified' event, where live firms keep it) -> renamed to it (tidied);
    - verified without one -> back to 'found': the checker re-runs it, renames it from og:site_name or rejects it
      'needs re-check', so nothing is sent under a page title;
    - contacted without one -> left as it is (already messaged; listed in the result).
    Never deletes; every change is an event ('renamed' / 'name_recheck')."""
    places = (ctx.tunables.get("areas", "boroughs", default=[]) or []) + \
             (ctx.tunables.get("areas", "towns", default=[]) or []) if getattr(ctx, "tunables", None) else []
    out = {"looked": 0, "renamed": 0, "recheck": 0, "kept": 0, "firms": []}
    marks = ",".join("?" * len(PLACEHOLDER_SOURCES))
    rows = ctx.db.all(f"SELECT id, name, status, corporate_evidence FROM firms WHERE status IN ('verified','contacted') "
                      f"AND source IN ({marks}) ORDER BY status='verified' DESC, id DESC", PLACEHOLDER_SOURCES)
    for f in rows:
        why = junk_name(f["name"], places)
        if not why:
            continue
        out["looked"] += 1
        if out["looked"] > limit:
            break
        ch = _ch_name_of(f["corporate_evidence"]) or ch_name_checked(ctx.db, f["id"])   # LEAD3: or its event
        if ch:
            new = tidy_ch_name(ch)[:120]
            out["renamed"] += 1
            out["firms"].append((f["name"], f"renamed '{new}'"))
            if apply:
                ctx.db.execute("UPDATE firms SET name=?, updated_at=datetime('now') WHERE id=? AND name=?",
                               (new, f["id"], f["name"]))
                ctx.db.log_event("renamed", f["id"], "checker", {"from": f["name"], "to": new, "why": why,
                                                                 "source": "companies_house"})
        elif f["status"] == "verified":
            out["recheck"] += 1
            out["firms"].append((f["name"], "back to the checker (no registered name)"))
            if apply:
                ctx.db.execute("UPDATE firms SET status='found', updated_at=datetime('now') "
                               "WHERE id=? AND status='verified'", (f["id"],))
                ctx.db.log_event("name_recheck", f["id"], "checker", {"name": f["name"], "why": why})
        else:
            out["kept"] += 1
            out["firms"].append((f["name"], "contacted already; no registered name to use"))
    return out
