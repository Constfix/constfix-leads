"""FIRM-BRIEF 17 Dec (Ray 16:41 UK: "give sarah all knowledge of every company in london and around london so she has
info on every company she calls so it makes her better at sales").

One short brief per firm on the call list (call_consent), from data we already hold, for Sarah's prompt
('What you know about this firm', script.firm_block):
  - the firm in the leads database: matched by its published phone (firms.phones), then a domain written in the
    company cell, then the same name (store.name_tokens); a managing agent's Companies House block count (ch_agents)
    is used even without a firms row;
  - what it is (Ray's 'what they do', segment / firm type, what its site offers), where (postcode areas -> place
    names, our borough / town names on its own pages), how big (ch_agents blocks -> words, NEVER a count), new blocks
    or a takeover lately;
  - what its own website says: the polite fetcher's cache of its home / about / services pages (the checker read them
    already), turned into service / trait / place words from FIXED lists. No free text from a page reaches the prompt,
    so no person's name can (contact names are under NDA: roles only, never stored);
  - an approved-contractor / supplier page (registrations table, or such a link on its cached pages), a Fixflo /
    Dwellant repairs portal (firm_portals);
  - our history: forms / emails sent (month words), a reply's gist (its category, never its text), lead_outcomes,
    Ray's taps ('on their list', 'first job'), earlier calls;
  - the best angle for the pitch (by type, size and history).
compose() -> at most MAX_WORDS (80) words, no digits, no names, no phone numbers, no email addresses, no source names.

Top-up (limits voice.firm_brief.topup, on): a firm with little data gets ONE polite read of its own home page, plus
its about page (two pages at most), through ctx.fetcher (honest user agent, robots.txt, per-host delay, the shared
cache) - the same reads the checker makes. No third-party site, no search. Prebuild job only, never during a call.

Prebuild (job firm_briefs, every 6 h): a brief for every call_consent row without one, and again for every brief
older than refresh_days (7). calls.place() freezes the brief into voice_calls.firm_brief (JSON) so the call, its
hand-off and any review read exactly what Sarah knew. Robot calls: each persona card carries a FAKE firm
(fake_facts: invented areas, size, history) so the brief path is tested on every robot call; no real firm's data.

Read-only: python -m leadbot.voice.firmbrief --report [--sample N]  (N real firms from the leads database, built in
memory with cache-only data: nothing stored, nothing fetched)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone

MAX_WORDS = 80
DEFAULTS = {"enabled": True, "topup": True, "refresh_days": 7, "per_run": 60, "topup_per_run": 20,
            "cache_max_days": 180, "robots": True, "test_domain": ""}
SCHEMA = """
CREATE TABLE IF NOT EXISTS firm_briefs (
  consent_id INTEGER PRIMARY KEY,   -- call_consent.id (one brief per row on the call list)
  firm_id INTEGER,                  -- firms.id when matched
  match_how TEXT,                   -- phone | domain | name | agent | none
  facts TEXT,                       -- json: the structured facts (words only: no names, numbers or addresses)
  brief TEXT NOT NULL,              -- what Sarah's prompt gets ('' = nothing known: she says nothing about them)
  words INTEGER NOT NULL DEFAULT 0,
  contacted INTEGER NOT NULL DEFAULT 0,      -- our history has a form / email sent (she may say we sent details)
  on_list INTEGER NOT NULL DEFAULT 0,        -- Ray's 'on their list' / an approval: she may say we're on it
  topped_up_at TEXT,                -- the firm's own home / about page read for the brief
  built_at TEXT NOT NULL
);
"""

# ---------------------------------------------------------------- word lists (the ONLY words a brief is made of)
# postcode area -> how a Londoner says it
PC_AREA = {"E": "east London", "EC": "the City", "N": "north London", "NW": "north-west London",
           "SE": "south-east London", "SW": "south-west London", "W": "west London", "WC": "central London",
           "BR": "Bromley", "CR": "Croydon", "DA": "Dartford and Bexley", "EN": "Enfield", "HA": "Harrow",
           "IG": "Ilford", "KT": "Kingston", "RM": "Romford", "SM": "Sutton", "TW": "Twickenham and Hounslow",
           "UB": "Uxbridge", "AL": "St Albans", "LU": "Luton", "SG": "Stevenage", "HP": "Hemel Hempstead",
           "SL": "Slough", "RG": "Reading", "GU": "Guildford", "RH": "Redhill and Crawley", "TN": "Tunbridge Wells",
           "ME": "Medway", "CM": "Chelmsford", "SS": "Southend", "WD": "Watford", "MK": "Milton Keynes",
           "BN": "Brighton", "CT": "Canterbury", "CO": "Colchester"}
# London districts often named on agents' sites (on top of our boroughs / towns: tunables areas)
EXTRA_PLACES = ("Wimbledon", "Clapham", "Battersea", "Brixton", "Fulham", "Chelsea", "Kensington", "Hampstead",
                "Highgate", "Muswell Hill", "Finchley", "Wembley", "Stratford", "Canary Wharf", "Docklands", "Putney",
                "Balham", "Streatham", "Dulwich", "Blackheath", "Beckenham", "Bexleyheath", "Ilford", "Romford",
                "Kingston", "Richmond", "Twickenham", "Uxbridge", "Southall", "Chiswick", "Hammersmith", "Shoreditch",
                "Islington", "Camden", "Notting Hill", "Marylebone", "Mayfair", "Bloomsbury", "Bermondsey", "Peckham",
                "Greenwich", "Woolwich", "Lewisham", "Catford", "Sydenham", "Purley", "Sutton", "Epsom", "Surbiton")
# what the firm does: (pattern on its own pages / our type fields, the words in the brief)
SERVICES = (
    (r"\bblock (?:and estate |& estate )?manag|\bmanaging agents?\b", "block management"),
    (r"\bestate manag", "estate management"),
    (r"\bright[\s-]to[\s-]manage\b|\brtm\b|\brmcs?\b|\bresidents'? management compan", "RTM and residents' companies"),
    (r"\bleasehold (?:management|services)\b|\bfreehold(?:ers)? (?:management|services)\b|\bfreeholders\b",
     "leasehold and freehold management"),
    (r"\bservice charges?\b", "service charges"),
    (r"\bmajor works\b|\bsection 20\b", "major works"),
    (r"\blettings?\b|\bletting agen|\btenant find", "lettings"),
    (r"\bproperty management\b|\bfully managed\b|\bmanaged properties\b", "property management for landlords"),
    (r"\bhmos?\b|\bhouses? in multiple occupation\b", "HMOs"),
    (r"\bstudent (?:lets|lettings|accommodation|housing)\b", "student lets"),
    (r"\bhousing associations?\b|\bsocial housing\b|\bregistered providers?\b|\baffordable housing\b",
     "social housing"),
    (r"\bshared ownership\b", "shared ownership"),
    (r"\bbuild[\s-]to[\s-]rent\b", "build to rent"),
    (r"\bretirement (?:housing|living|properties|homes)\b|\bsheltered housing\b", "retirement housing"),
    (r"\bcommercial (?:property )?(?:management|properties|property)\b", "commercial property"),
    (r"\bfacilities management\b", "facilities management"),
    (r"\bchartered surveyors?\b|\bbuilding survey", "surveying"),
    (r"\bsales\b|\bsell your (?:home|property)\b|\bvaluations?\b", "sales"),
)
TRAITS = (
    (r"\bfamily[\s-](?:run|owned)\b", "family-run"),
    (r"\bindependent\b", "independent"),
    (r"\barma\b|\bassociation of residential managing agents\b", "ARMA members"),
    (r"\brics\b", "RICS regulated"),
    (r"\birpm\b", "IRPM members"),
    (r"\bpropertymark\b|\barla\b|\bnaea\b", "Propertymark members"),
    (r"\baward[\s-]winning\b", "award-winning"),
    (r"\bin[\s-]house (?:maintenance|repairs?|works) team\b|\bour own (?:maintenance|repairs?) team\b",
     "their own maintenance team"),
    (r"\b(?:our|two|three|four|five|several|\d+) (?:branches|offices)\b|\bbranch(?:es)? in\b", "more than one office"),
    (r"\b24[\s/-]?(?:hours?|7)\b|\bout[\s-]of[\s-]hours\b", "an out-of-hours line"),
)
HAS = ("their own maintenance team", "more than one office", "an out-of-hours line")   # 'they have ...' traits
_SINCE = re.compile(r"(?i)\b(?:est\.?|established|since|founded|formed)\s*(?:in\s*)?((?:19|20)\d\d)\b")
SUPPLIER_LINK = re.compile(
    r"(?i)approved[\s_-]?(?:contractors?|suppliers?)|become[\s_-]?an?[\s_-]?(?:approved[\s_-]?)?(?:supplier|contractor)|"
    r"(?:supplier|contractor)s?[\s_-]?(?:registration|application|onboarding|form|portal|information|zone|hub)|"
    r"join[\s_-]?our[\s_-]?(?:approved[\s_-]?)?(?:contractor|supplier)|for[\s_-]?(?:contractors|suppliers)\b|"
    r"/(?:contractors|suppliers)/?(?:$|[?#])")
PORTAL_LINK = re.compile(r"(?i)\b(fixflo|dwellant)\.(?:com|co\.uk)")
# the kind of firm: (pattern on our type fields / Ray's 'what they do' / its services, words, the pitch angle)
KINDS = (
    (r"housing assoc|social housing|registered provider|housing trust|housing co-?op",
     "housing association", "day-to-day repairs and getting empty homes ready"),
    (r"student", "student lettings firm", "quick fixes between lets"),
    (r"retirement|sheltered", "retirement housing manager", "careful, tidy repairs in occupied buildings"),
    (r"block|estate manag|managing agent|\brtm\b|\brmc\b|leasehold|freehold|residents'? manag",
     "block management firm", "leaks, damp and communal repairs across their blocks"),
    (r"letting|landlord|property manag|hmo", "lettings and property management firm",
     "quick repairs for their landlords and between tenancies"),
    (r"facilit|commercial", "commercial property manager", "reactive repairs across their sites"),
    (r"estate agen|\bsales\b", "estate agency", "repairs before a sale and for their landlords"),
)
CATEGORY_GIST = {"interested": "they replied interested", "job": "they sent us a job", "price": "they asked about "
                 "prices", "certs": "they asked for our certificates", "call": "they asked for a call",
                 "keep_on_file": "they said they'd keep us on file", "question": "they replied with a question",
                 "approved": "they approved us as a contractor", "other": "they replied",
                 "stop": "they asked us not to email again", "complaint": "they weren't happy with our email",
                 "declined": "they said no thanks"}
OUTCOME_GIST = {"job": "they've sent us work", "approved": "they approved us as a contractor",
                "positive": "they replied positively", "neutral": "they replied", "stop":
                "they asked us not to email again", "complaint": "they weren't happy with our email"}
NO_PITCH = ("stop", "complaint", "declined")
# an earlier AI call's outcome tag (voice/tags.py) -> how it went, in words
CALL_GIST = {"interested": "on an earlier call they sounded interested",
             "call_back": "on an earlier call they asked us to try another time",
             "not_interested": "on an earlier call they said they weren't interested, so keep it light",
             "wrong_person": "an earlier call reached the wrong person, so ask who looks after contractors"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def cfg(ctx) -> dict:
    try:
        v = ctx.limits.get("voice", "firm_brief", default=None)
    except Exception:                                    # noqa: BLE001 - a bare test context
        v = None
    try:
        from ..limits import thaw
        v = thaw(v) if v is not None else None
    except Exception:                                    # noqa: BLE001
        pass
    return {**DEFAULTS, **(v if isinstance(v, dict) else {})}


def ensure(db) -> None:
    db.executescript(SCHEMA)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _has(db, table: str) -> bool:
    return bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)))


def _col(r, k: str, default=None):
    try:
        return r[k] if r is not None and k in r.keys() else default
    except (IndexError, KeyError):
        return default


# ---------------------------------------------------------------- the firm in our data
_DOMAIN_IN = re.compile(r"(?i)\b((?:[a-z0-9-]+\.)+(?:co\.uk|org\.uk|uk|com|london|net|org))\b")


def match_firm(db, row) -> tuple:
    """(firms row or None, how): the published phone first (the number Ray's list has is on the firm's own site),
    then a domain written in the company cell, then the same name."""
    num = str(_col(row, "number") or "")
    if re.fullmatch(r"\+44\d{9,10}", num) and _col(row, "line") != "test":
        f = db.one("SELECT * FROM firms WHERE phones LIKE ? ORDER BY CASE status WHEN 'contacted' THEN 0 "
                   "WHEN 'replied' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END, id LIMIT 1", (f'%"{num[1:]}"%',))
        if f is not None:
            return f, "phone"
    company = str(_col(row, "company") or "")
    m = _DOMAIN_IN.search(company)
    if m:
        from ..db import norm_domain
        d = norm_domain(m.group(1))
        f = db.one("SELECT * FROM firms WHERE domain=?", (d,)) if d else None
        if f is not None:
            return f, "domain"
    from ..finder.store import name_tokens
    toks = name_tokens(company)
    if toks and len(" ".join(toks)) >= 4:
        longest = max(toks, key=len)
        for f in db.all("SELECT * FROM firms WHERE lower(name) LIKE ? ORDER BY CASE status WHEN 'contacted' THEN 0 "
                        "WHEN 'replied' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END, id LIMIT 200",
                        (f"%{longest}%",)):
            if name_tokens(f["name"]) == toks:
                return f, "name"
    return None, "none"


def agent_of(db, firm, company: str | None):
    """The Companies House managing-agent row (block companies registered care of it): by firm id, else its name."""
    if not _has(db, "ch_agents"):
        return None
    if firm is not None:
        a = db.one("SELECT * FROM ch_agents WHERE firm_id=? ORDER BY blocks DESC LIMIT 1", (firm["id"],))
        if a is not None:
            return a
    from ..finder.agents import akey
    for name in (_col(firm, "name"), company):
        k = akey(name)
        if k:
            a = db.one("SELECT * FROM ch_agents WHERE key=?", (k,))
            if a is not None and _col(a, "merged_into"):
                a = db.one("SELECT * FROM ch_agents WHERE key=?", (a["merged_into"],)) or a
            if a is not None:
                return a
    return None


# ---------------------------------------------------------------- what its own website says (cached pages)
def _places(ctx) -> list[str]:
    try:
        got = list(ctx.tunables.get("areas", "boroughs", default=[]) or []) + \
            list(ctx.tunables.get("areas", "towns", default=[]) or [])
    except Exception:                                    # noqa: BLE001
        got = []
    seen, out = set(), []
    for p in got + list(EXTRA_PLACES):
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _cached(fetcher, url: str, max_days: int):
    """A page the polite fetcher already holds (any age up to max_days): its html, else None. No network."""
    import time
    try:
        cp = fetcher._cache_path(url)
        if not cp.exists() or time.time() - cp.stat().st_mtime > max_days * 86400:
            return None
        d = json.loads(cp.read_text())
        return (d.get("final_url") or url, d.get("text") or "") if int(d.get("status") or 0) == 200 else None
    except Exception:                                    # noqa: BLE001 - a bad cache file: as if not there
        return None


def _pages_from(fetcher, start: str, domain: str, get, limit: int) -> list[tuple[str, str, str]]:
    """(kind, url, html) for the home page and up to `limit - 1` about / services pages, through `get`."""
    from ..checker import site as S
    from ..db import norm_domain
    home = get(start)
    if not home:
        return []
    final, html = home
    out = [("home", final, html)]
    domains = {domain, norm_domain(final) or domain}
    try:
        links = S._links(html, final, domains)
    except Exception:                                    # noqa: BLE001
        links = {}
    base = re.match(r"^(https?://[^/]+)", final)
    cands = list(links.get("about") or [])[:2] + list(links.get("services") or [])[:2] + \
        ([base.group(1) + p for p in S.FALLBACK["about"]] if base else [])
    seen = {final.rstrip("/")}
    for u in cands:
        if len(out) >= limit:
            break
        if u.rstrip("/") in seen:
            continue
        seen.add(u.rstrip("/"))
        p = get(u)
        if p:
            out.append(("about" if S.HINTS["about"].search(u) else "services", p[0], p[1]))
    return out


def site_pages(ctx, firm, network: bool = False) -> tuple[list, bool]:
    """The firm's own home / about / services pages: from the fetcher's cache; with network (the prebuild job's
    top-up, limits voice.firm_brief.topup) and nothing cached, ONE polite read of its home page and its about page.
    -> (pages, fetched)."""
    fetcher = getattr(ctx, "fetcher", None)
    domain = _col(firm, "domain")
    if fetcher is None or not domain:
        return [], False
    website = _col(firm, "website") or ""
    start = website if website.startswith("http") else f"https://{domain}/"
    c = cfg(ctx)
    max_days = int(c.get("cache_max_days") or 180)
    pages = _pages_from(fetcher, start, domain, lambda u: _cached(fetcher, u, max_days), 4)
    if pages or not network:
        return pages, False

    def polite(u):
        p = fetcher.get(u)                               # robots.txt, per-host delay, cache, honest user agent
        return (p.final_url, p.text) if p.ok else None
    return _pages_from(fetcher, start, domain, polite, 2), True


def _visible(html: str) -> str:
    from bs4 import BeautifulSoup
    try:
        soup = BeautifulSoup(html or "", "lxml")
    except Exception:                                    # noqa: BLE001
        return ""
    meta = " ".join(m.get("content") or "" for m in soup.find_all("meta")
                    if (m.get("name") or m.get("property") or "").lower() in ("description", "og:description"))
    for t in soup(["script", "style", "noscript", "svg", "template", "iframe", "head"]):
        t.decompose()
    return " ".join((meta + " " + soup.get_text(" ")).split())[:80000]


def site_profile(pages: list, places: list[str], extra: str = "") -> dict:
    """Services, traits, places, a supplier page and a portal from the firm's own pages (+ extra: the checker's quote
    from its site and our fact line) - fixed words only."""
    from ..checker.rules import place_named
    text = " ".join([_visible(h) for _, _, h in pages] + [extra or ""])
    low = text.lower()
    services = [w for rx, w in SERVICES if re.search(rx, low)]
    traits = [w for rx, w in TRAITS if re.search(rx, low)]
    m = _SINCE.search(text)
    if m and int(m.group(1)) <= 2005:
        traits.insert(0, "long-established")
    counts = []
    for p in places:
        if place_named(p, text):
            counts.append((-len(re.findall(r"\b" + re.escape(p) + r"\b", text, re.I)), places.index(p), p))
    hrefs = " ".join(" ".join(re.findall(r"""href\s*=\s*["']([^"']+)["']""", h or "", re.I)) +
                     " " + " ".join(re.findall(r">([^<]{3,60})</a>", h or "", re.I)) for _, _, h in pages)
    portal = PORTAL_LINK.search(hrefs)
    return {"services": services[:4], "traits": traits[:3], "places": [p for _, _, p in sorted(counts)[:3]],
            "supplier_page": bool(SUPPLIER_LINK.search(hrefs)), "portal": portal.group(1).title() if portal else None,
            "pages": len(pages)}


# ---------------------------------------------------------------- our history with them
def _when(ts, today: date) -> str | None:
    try:
        d = date.fromisoformat(str(ts)[:10])
    except (TypeError, ValueError):
        return None
    if (today - d).days > 330:
        return "over a year ago" if (today - d).days > 400 else "about a year ago"
    part = "early" if d.day <= 10 else "mid" if d.day <= 20 else "late"
    return f"{part} {MONTHS[d.month - 1]}"


def history(ctx, row, firm) -> dict:
    """Forms / emails we sent (month words), replies (category gist only), outcomes, Ray's taps, earlier calls."""
    db = ctx.db
    today = ctx.now().date() if hasattr(ctx, "now") else date.today()
    h: dict = {"sent": [], "reply": None, "on_list": False, "job": False, "no_pitch": False, "called": False}
    fid = _col(firm, "id")
    sent = []
    if fid is not None:
        for m in db.all("SELECT channel, sent_at FROM messages WHERE firm_id=? AND status='sent' AND sent_at IS NOT "
                        "NULL AND kind NOT IN ('apology', 'reply') ORDER BY sent_at", (fid,)):
            sent.append((str(m["sent_at"])[:10], "form" if m["channel"] == "form" else "email"))
        for r in db.all("SELECT category, received_at FROM replies WHERE firm_id=? AND category IS NOT NULL "
                        "AND category NOT IN ('bounce', 'ooo') ORDER BY COALESCE(received_at, '') DESC", (fid,)):
            gist = CATEGORY_GIST.get(r["category"])
            if gist and h["reply"] is None:
                h["reply"] = gist
            if r["category"] in NO_PITCH:
                h["no_pitch"] = True
            if r["category"] == "job":
                h["job"] = True
            if r["category"] == "approved":
                h["on_list"] = True
        if _has(db, "outcomes"):
            for o in db.all("SELECT outcome FROM outcomes WHERE firm_id=?", (fid,)):
                h["on_list"] |= o["outcome"] == "added_to_list"
                h["job"] |= o["outcome"] == "job"
                h["no_pitch"] |= o["outcome"] == "not_interested"
    dom = _col(firm, "domain")
    if _has(db, "lead_outcomes") and (fid is not None or dom):
        for o in db.all("SELECT kind FROM lead_outcomes WHERE firm_id=? OR domain=? ORDER BY id DESC",
                        (fid if fid is not None else -1, dom or "")):
            k = o["kind"]
            h["job"] |= k == "job"
            h["on_list"] |= k == "approved"
            h["no_pitch"] |= k in NO_PITCH
            if h["reply"] is None and k in OUTCOME_GIST:
                h["reply"] = OUTCOME_GIST[k]
    try:
        for r in db.history_for([dom], _col(firm, "name") or _col(row, "company")) if (dom or firm is not None) \
                else []:
            ch = str(r["channel"] or "")
            if re.search(r"not_sent|fail|dry", str(r["source"] or "")):
                continue                                 # a form that was never sent (forms_used:worked_not_sent)
            if r["contacted_on"] and ch:
                sent.append((str(r["contacted_on"])[:10], "form" if "form" in ch else "email"))
            if r["replied"] and h["reply"] is None:
                h["reply"] = "they replied"
    except Exception:                                    # noqa: BLE001 - no contact_history (bare test db)
        pass
    cid = _col(row, "id")
    if cid is not None and _has(db, "voice_calls"):
        cols = {r[1] for r in db.all("PRAGMA table_info(voice_calls)")}
        for c in db.all("SELECT * FROM voice_calls WHERE consent_id=? AND test=0 ORDER BY id", (cid,)):
            h["called"] |= c["outcome"] == "talked"
            if "ray_list_at" in cols and c["ray_list_at"]:
                h["on_list"] = True
            if "ray_job_at" in cols and c["ray_job_at"]:
                h["job"] = True
            tag = (c["ray_tag"] if "ray_tag" in cols and c["ray_tag"] else None) or \
                (c["auto_tag"] if "auto_tag" in cols else None)          # CALL-TAGS: Ray's tag wins
            if tag in CALL_GIST:
                h["call"] = CALL_GIST[tag]                # the latest call's gist
    seen, out = set(), []
    for day, ch in sorted(sent, reverse=True):           # newest first, one per channel
        if ch not in seen and (w := _when(day, today)):
            seen.add(ch)
            out.append({"channel": ch, "when": w})
    h["sent"] = out[:2]
    return h


# ---------------------------------------------------------------- facts -> brief
def _kind(*texts) -> tuple[str | None, str | None]:
    t = " ".join(str(x or "") for x in texts).lower()
    for rx, words, angle in KINDS:
        if re.search(rx, t):
            return words, angle
    return None, None


def size_words(blocks) -> str | None:
    try:
        n = int(blocks or 0)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return ("a block" if n == 1 else "a few blocks" if n <= 4 else "a good few blocks" if n <= 29 else
            "a lot of blocks" if n <= 99 else "a big portfolio of blocks")


def _area_words(ctx, firm, agent, site_places) -> list[str]:
    out: list[str] = []
    places = set(_places(ctx))
    area = str(_col(firm, "area") or "").strip()
    if area in places:
        out.append(area)
    pc = re.match(r"^([A-Z]{1,2})\d", str(_col(firm, "postcode") or "").upper().strip())
    if pc and pc.group(1) in PC_AREA:
        out.append(PC_AREA[pc.group(1)])
    out += list(site_places or [])
    try:                                                 # where its block companies are registered (its office)
        for a in json.loads(_col(agent, "areas") or "[]") or []:
            if str(a).upper() in PC_AREA:
                out.append(PC_AREA[str(a).upper()])
    except (TypeError, ValueError):
        pass
    seen, keep = set(), []
    for a in out:
        k = a.lower()
        if k not in seen:
            seen.add(k)
            keep.append(a)
    return keep[:3]


def gather(ctx, row, firm=None, how: str | None = None, network: bool = False) -> dict:
    """Everything we hold about the firm on this call_consent row, as words (no names, numbers or addresses)."""
    db = ctx.db
    if how is None:
        firm, how = match_firm(db, row)
        test_dom = str(cfg(ctx).get("test_domain") or "").strip().lower()
        if firm is None and test_dom and _col(row, "line") == "test":     # Ray's own phone: hear a real firm's brief
            firm = db.one("SELECT * FROM firms WHERE domain=?", (test_dom,))
            how = "test" if firm is not None else how
    company = _col(row, "company")
    agent = agent_of(db, firm, company)
    if firm is None and agent is not None:
        how = "agent"
    pages, fetched = site_pages(ctx, firm, network) if firm is not None else ([], False)
    extra = " ".join(str(_col(firm, k) or "") for k in ("fact_quote", "fact_text")).strip()
    prof = site_profile(pages, _places(ctx), extra) if pages or extra else \
        {"services": [], "traits": [], "places": [], "supplier_page": False, "portal": None, "pages": 0}
    kind, angle = _kind(_col(row, "what_they_do"), _col(firm, "firm_type"), " ".join(prof["services"]),
                        _col(firm, "name") or company, "block" if agent is not None else "")
    reg = False
    if firm is not None and _has(db, "registrations"):
        reg = bool(db.one("SELECT 1 FROM registrations WHERE firm_id=? AND kind IN ('form', 'portal', 'document', "
                          "'email') LIMIT 1", (firm["id"],)))
    portal = prof["portal"]
    if firm is not None and _has(db, "firm_portals"):
        p = db.one("SELECT portal FROM firm_portals WHERE firm_id=? LIMIT 1", (firm["id"],))
        if p is not None:
            portal = str(p["portal"]).title()
    growing = None
    if agent is not None:
        if int(_col(agent, "gained") or 0) > 0:
            growing = "picked up blocks from another agent lately"
        elif int(_col(agent, "new_blocks") or 0) > 0 or int(_col(agent, "fresh_blocks") or 0) > 0:
            growing = "taking on new blocks lately"
    hist = history(ctx, row, firm) if (firm is not None or _col(row, "id") is not None) else {}
    return {"firm_id": _col(firm, "id"), "how": how, "kind": kind, "angle": angle,
            "size": size_words(_col(agent, "blocks")), "growing": growing,
            "areas": _area_words(ctx, firm, agent, prof["places"]), "services": prof["services"],
            "traits": prof["traits"], "supplier_page": bool(prof["supplier_page"] or reg), "portal": portal,
            "history": hist, "pages": prof["pages"], "fetched": fetched}


def thin(facts: dict) -> bool:
    """Little to go on: no site words and no size - worth one polite read of its own pages (the top-up)."""
    return not facts.get("services") and not facts.get("size") and not facts.get("pages")


def _trait_bits(traits: list[str], you: bool = False) -> list[str]:
    adj = [t for t in traits if t not in HAS]
    has = [t for t in traits if t in HAS]
    out = []
    if adj:
        out.append(("your firm is " if you else "they're ") + _join(adj))
    if has:
        out.append(("you have " if you else "they have ") + _join(has).replace("their own", "your own" if you
                                                                               else "their own"))
    return out


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _join(words: list[str]) -> str:
    words = [w for w in words if w]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1] if words else ""


def _history_line(h: dict) -> str | None:
    if not h:
        return None
    if h.get("on_list"):
        bits = ["we're already on their approved contractor list"]
        if h.get("job"):
            bits.append("they've sent us work")
        return "Our history: " + _join(bits) + "."
    sent = h.get("sent") or []
    parts = []
    for s in sent:
        parts.append(("through their website form" if s["channel"] == "form" else "by email") + " in " + s["when"])
    if h.get("no_pitch"):
        return ("Our history: " + (h.get("reply") or "they asked us not to email again") +
                ", so never mention our emails or forms.")
    if parts:
        line = "Our history: we sent our details " + _join(parts)
        line += "; " + h["reply"] if h.get("reply") else "; no reply yet"
        return line + ("; " + h["call"] if h.get("call") else "") + "."
    if h.get("reply"):
        return "Our history: " + h["reply"] + "."
    if h.get("call"):
        return "Our history: " + h["call"] + "."
    if h.get("called"):
        return "Our history: we rang them once before."
    return "Our history: no earlier contact from us."


def compose(facts: dict, max_words: int = MAX_WORDS) -> str:
    """The brief (<= max_words words, no digits). '' when we know nothing useful about the firm."""
    if not facts:
        return ""
    kind, size, areas = facts.get("kind"), facts.get("size"), facts.get("areas") or []
    lines: list[tuple[int, str]] = []                    # (priority: lower = kept longer, line)
    who = (kind[0].upper() + kind[1:]) if kind else ("Looks after " + size if size else None)
    if who:
        s = who
        if kind and size:
            s += " looking after " + size
        if areas:
            s += ", around " + _join(areas[:2])
        if facts.get("growing"):
            s += "; " + facts["growing"]
        lines.append((0, s + "."))
    elif areas:
        lines.append((0, "Works mostly around " + _join(areas[:2]) + "."))
    known = bool(lines) or bool(facts.get("services"))
    svc = [s for s in (facts.get("services") or []) if not kind or s.split()[0] not in kind][:3]
    traits = (facts.get("traits") or [])[:2]
    if svc or traits:
        bits = []
        if svc:
            bits.append("their site covers " + _join(svc))
        bits += _trait_bits(traits)
        lines.append((3, _cap("; ".join(bits)) + "."))
    sp = []
    if facts.get("supplier_page"):
        sp.append("they have an approved-contractor or supplier page on their site")
    if facts.get("portal"):
        sp.append("residents report repairs through " + facts["portal"])
    if sp:
        lines.append((2, _cap("; ".join(sp)) + "."))
    h = facts.get("history") or {}
    hl = _history_line(h)
    has_history = bool(h.get("sent") or h.get("reply") or h.get("on_list") or h.get("called") or h.get("call"))
    if hl and (known or has_history or sp):
        lines.append((1, hl))
    angle = facts.get("angle")
    if h.get("on_list"):
        angle = "ask what work is coming up and keep ConstFix in mind for it"
    elif angle:
        if "their own maintenance team" in (facts.get("traits") or []):
            angle += "; a reliable backup when their own team is stretched"
        elif size in ("a lot of blocks", "a big portfolio of blocks"):
            angle += "; an extra pair of hands for overflow work"
        if facts.get("supplier_page"):
            angle += "; ask if their supplier form is the best way in"
    if angle and (known or sp):
        lines.append((0, "Best angle: " + angle + "."))
    if not lines:
        return ""
    keep = list(lines)
    while keep and sum(len(t.split()) for _, t in keep) > max_words:
        worst = max(range(len(keep)), key=lambda i: (keep[i][0], i))
        keep.pop(worst)
    text = "\n".join("- " + t for _, t in keep)
    return clean(text)


_DIGITS = re.compile(r"\d")
_EMAIL = re.compile(r"\S+@\S+")


def clean(text: str) -> str:
    """Belt and braces: no digits, no email address, no source names in a brief."""
    t = _EMAIL.sub("", text or "")
    t = re.sub(r"(?i)\bcompanies house\b", "", t)
    return _DIGITS.sub("", t).strip()


def build(ctx, row, network: bool = False, store: bool = True) -> dict:
    """One call_consent row's brief: gathered, composed and (store) kept in firm_briefs. -> its record."""
    ensure(ctx.db)
    facts = gather(ctx, row, network=network)
    text = compose(facts)
    h = facts.get("history") or {}
    rec = {"consent_id": _col(row, "id"), "firm_id": facts.get("firm_id"), "how": facts.get("how"),
           "brief": text, "words": len(text.split()), "contacted": bool(h.get("sent")) and not h.get("no_pitch"),
           "on_list": bool(h.get("on_list")), "facts": facts}
    if store and rec["consent_id"] is not None:
        ctx.db.execute(
            "INSERT INTO firm_briefs(consent_id, firm_id, match_how, facts, brief, words, contacted, on_list, "
            "topped_up_at, built_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(consent_id) DO UPDATE SET "
            "firm_id=excluded.firm_id, match_how=excluded.match_how, facts=excluded.facts, brief=excluded.brief, "
            "words=excluded.words, contacted=excluded.contacted, on_list=excluded.on_list, "
            "topped_up_at=COALESCE(excluded.topped_up_at, firm_briefs.topped_up_at), built_at=excluded.built_at",
            (rec["consent_id"], rec["firm_id"], rec["how"], json.dumps(facts), text, rec["words"],
             int(rec["contacted"]), int(rec["on_list"]), _now() if facts.get("fetched") else None, _now()))
    return rec


def for_call(ctx, row) -> dict:
    """What a call to this row gets (calls.place): the stored brief, else one built now from held data only (no
    network during a call). -> {'brief', 'contacted', 'on_list', 'how'} (never raises: {} on any failure)."""
    try:
        if not cfg(ctx).get("enabled", True) or row is None:
            return {}
        ensure(ctx.db)
        r = ctx.db.one("SELECT * FROM firm_briefs WHERE consent_id=?", (row["id"],))
        if r is None:
            rec = build(ctx, row, network=False)
            return {"brief": rec["brief"], "contacted": rec["contacted"], "on_list": rec["on_list"],
                    "how": rec["how"]}
        return {"brief": r["brief"] or "", "contacted": bool(r["contacted"]), "on_list": bool(r["on_list"]),
                "how": r["match_how"]}
    except Exception:                                    # noqa: BLE001 - a brief never stops a call
        return {}


def from_call(call) -> dict:
    """The brief frozen into a voice_calls row (calls.place / the robot dialler), else {}."""
    try:
        raw = call["firm_brief"] if call is not None and "firm_brief" in call.keys() else None
        d = json.loads(raw or "{}")
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError, KeyError, IndexError):
        return {}


def run(ctx, now: datetime | None = None) -> dict:
    """The prebuild job: every call_consent row (not withdrawn) without a brief or with one older than refresh_days;
    the thin ones get the polite top-up (topup_per_run at most). -> counts."""
    c = cfg(ctx)
    out = {"built": 0, "topped_up": 0, "empty": 0, "skipped": 0}
    if not c.get("enabled", True):
        return {**out, "why": "off (limits voice.firm_brief.enabled)"}
    from . import consent
    consent.ensure(ctx.db)
    ensure(ctx.db)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")
    days = int(c.get("refresh_days") or 7)
    rows = ctx.db.all(
        "SELECT c.* FROM call_consent c LEFT JOIN firm_briefs b ON b.consent_id=c.id WHERE c.state!='withdrawn' "
        "AND (b.consent_id IS NULL OR b.built_at < datetime(?, ?)) ORDER BY b.built_at IS NOT NULL, c.id LIMIT ?",
        (stamp, f"-{days} days", int(c.get("per_run") or 60)))
    tops = int(c.get("topup_per_run") or 0) if c.get("topup") else 0
    for r in rows:
        try:
            rec = build(ctx, r, network=False)
            if tops > 0 and rec["firm_id"] is not None and thin(rec["facts"]):
                tops -= 1
                rec = build(ctx, r, network=True)
                out["topped_up"] += int(bool(rec["facts"].get("fetched")))
            out["built"] += 1
            out["empty"] += int(not rec["brief"])
        except Exception:                                # noqa: BLE001 - one firm never stops the others
            out["skipped"] += 1
    if out["built"] or out["skipped"]:
        ctx.db.log_event("voice_firm_briefs", None, "voice", out)      # counts only
    return out


# ---------------------------------------------------------------- robot calls: a FAKE firm (no real data)
FAKE_AREAS = (["Croydon", "Sutton"], ["south-east London", "Bromley"], ["north London", "Enfield"],
              ["west London", "Ealing"], ["Kingston", "Wimbledon"], ["east London", "Stratford"],
              ["Harrow", "Wembley"], ["Islington", "Camden"])
FAKE_HISTORY = ({}, {"sent": [{"channel": "form", "when": "early December"}]},
                {"sent": [{"channel": "email", "when": "late November"}], "reply": "they asked for our certificates"},
                {"sent": [{"channel": "form", "when": "mid November"}], "reply": "they said they'd keep us on file"},
                {"on_list": True})


def fake_facts(firm_type: str | None, rng) -> dict:
    """An invented firm for a robot persona: the same shape as gather(), so the whole brief path is tested."""
    kind, angle = _kind(firm_type or "block management")
    kind, angle = kind or "block management firm", angle or "leaks, damp and communal repairs across their blocks"
    blocky = "block" in kind
    h = dict(rng.choice(FAKE_HISTORY))
    h.setdefault("sent", [])
    return {"firm_id": None, "how": "robot", "kind": kind, "angle": angle,
            "size": rng.choice(["a few blocks", "a good few blocks", "a lot of blocks"]) if blocky else None,
            "growing": rng.choice([None, None, "taking on new blocks lately"]) if blocky else None,
            "areas": list(rng.choice(FAKE_AREAS)), "services": [], "traits": rng.sample(
                ["family-run", "independent", "ARMA members", "their own maintenance team"], k=rng.randint(0, 2)),
            "supplier_page": rng.random() < 0.4, "portal": rng.choice([None, None, "Fixflo"]),
            "history": h, "pages": 0, "fetched": False}


# the scripted robot personas' firm (robot_script.FIRM 'Oakfield Block Management'): invented, fixed
ROBOT_FIRM_FACTS = {"firm_id": None, "how": "robot", "kind": "block management firm",
                    "angle": "leaks, damp and communal repairs across their blocks", "size": "a good few blocks",
                    "growing": None, "areas": ["Croydon", "Sutton"], "services": [], "traits": ["independent"],
                    "supplier_page": True, "portal": None,
                    "history": {"sent": [{"channel": "form", "when": "early December"}]}, "pages": 0,
                    "fetched": False}


def robot_facts(spec: dict | None) -> dict:
    """The fake firm of one robot call: a game persona's own (from its card's firm type and the call's seed - the
    same for Sarah's brief and the persona's prompt), else the scripted personas' fixed one."""
    import random
    spec = spec or {}
    card = spec.get("card") or {}
    if card:
        return fake_facts(card.get("firm"), random.Random(f"firmbrief:{spec.get('seed') or 1}:{card.get('key')}"))
    return dict(ROBOT_FIRM_FACTS)


def robot_brief(facts: dict) -> dict:
    """voice_calls.firm_brief for a robot call."""
    text = compose(facts)
    h = facts.get("history") or {}
    return {"brief": text, "contacted": bool(h.get("sent")), "on_list": bool(h.get("on_list")), "how": "robot"}


def facts_line(facts: dict) -> str:
    """The robot persona's own view of its (fake) firm, in plain words for its prompt."""
    f = facts or {}
    bits = []
    if f.get("kind"):
        s = "you work at a " + f["kind"]
        if f.get("size"):
            s += " looking after " + f["size"]
        if f.get("areas"):
            s += ", mostly around " + _join(list(f["areas"])[:2])
        bits.append(s)
    bits += _trait_bits(list(f.get("traits") or [])[:2], you=True)
    if f.get("supplier_page"):
        bits.append("your website has an approved-contractor page")
    if f.get("portal"):
        bits.append("residents report repairs through " + f["portal"])
    h = f.get("history") or {}
    if h.get("on_list"):
        bits.append("ConstFix is already on your approved contractor list")
    elif h.get("sent"):
        s = "ConstFix sent its details " + _join([("through your website form" if x["channel"] == "form" else
                                                    "by email") + " in " + x["when"] for x in h["sent"]])
        if h.get("reply"):
            r = " " + h["reply"] + " "
            for a, b in ((" they ", " you "), (" they'd ", " you'd "), (" our ", " ConstFix's "),
                         (" us ", " ConstFix ")):
                r = r.replace(a, b)
            r = r.strip()
            s += "; " + r
        else:
            s += "; nobody replied"
        bits.append(s)
    else:
        bits.append("you have never been contacted by ConstFix before")
    return _cap("; ".join(bits)) + "." if bits else ""


# ---------------------------------------------------------------- read-only report
def sample(ctx, n: int = 3) -> list[dict]:
    """N real firms from the leads database with the most held data, briefed in memory (cache only, nothing stored,
    nothing fetched): what a call to them would get."""
    db = ctx.db
    rows = db.all("SELECT f.* FROM ch_agents a JOIN firms f ON f.id=a.firm_id WHERE f.status IN ('contacted', "
                  "'replied', 'verified') ORDER BY a.blocks DESC LIMIT ?", (max(1, n) * 3,)) \
        if _has(db, "ch_agents") else []
    rows = list(rows) + db.all("SELECT * FROM firms WHERE status IN ('contacted', 'replied') AND domain IS NOT NULL "
                               "ORDER BY id DESC LIMIT ?", (max(1, n) * 3,))
    out, seen = [], set()
    for f in rows:
        if f["id"] in seen:
            continue
        seen.add(f["id"])
        row = {"id": None, "company": f["name"], "what_they_do": None, "number": None, "line": "landline"}
        facts = gather(ctx, row, firm=f, how="sample", network=False)
        text = compose(facts)
        if text:
            out.append({"company": f["name"], "brief": text, "words": len(text.split())})
        if len(out) >= n:
            break
    return out


def report(ctx, n: int = 0) -> str:
    ensure(ctx.db)
    from . import consent
    consent.ensure(ctx.db)
    tot = ctx.db.scalar("SELECT COUNT(*) FROM call_consent WHERE state!='withdrawn'", default=0)
    have = ctx.db.one("SELECT COUNT(*) n, SUM(brief!='') known, SUM(match_how='phone') phone, SUM(match_how='domain') "
                      "dom, SUM(match_how='name') name, SUM(match_how='agent') agent, SUM(topped_up_at IS NOT NULL) "
                      "topped, MAX(words) maxw, MIN(built_at) oldest FROM firm_briefs")
    lines = [f"Firm briefs: {have['n'] or 0} of {tot} call-list rows briefed; {have['known'] or 0} with something "
             f"known (matched: phone {have['phone'] or 0}, domain {have['dom'] or 0}, name {have['name'] or 0}, "
             f"agent only {have['agent'] or 0}); topped up from their own site {have['topped'] or 0}; longest "
             f"{have['maxw'] or 0} words; oldest built {have['oldest'] or '-'}."]
    for r in ctx.db.all("SELECT c.company, b.brief FROM firm_briefs b JOIN call_consent c ON c.id=b.consent_id "
                        "WHERE b.brief!='' ORDER BY b.built_at DESC LIMIT 3"):
        lines.append(f"\n[{(r['company'] or '?')[:60]}]\n{r['brief']}")
    if n:
        lines.append(f"\nSample briefs for {n} real firms in the leads database (built in memory, cache only):")
        for s in sample(ctx, n):
            lines.append(f"\n[{s['company'][:60]}] ({s['words']} words)\n{s['brief']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="leadbot.voice.firmbrief")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--sample", type=int, default=0)
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    print(report(ctx, max(0, min(a.sample, 10))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
