"""Shared filtering, dedupe and insert for every discovery source.

A firm is only inserted when: its website domain is a real firm site (not a directory, portal, social network,
public body or big chain), the domain is new (firms + contact history), and neither the domain nor the name is
suppressed. Name matching is token based and deliberately conservative: over-blocking only costs a lead.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from urllib.parse import urlparse

from ..db import norm_domain

# Directories, aggregators, portals, social networks, search engines, news and job sites.
BLOCKED_SITES = {
    "rightmove", "zoopla", "onthemarket", "primelocation", "yell", "checkatrade", "mybuilder", "ratedpeople",
    "trustatrader", "bark", "facebook", "linkedin", "instagram", "twitter", "x", "youtube", "tiktok", "pinterest",
    "companieshouse", "company-information", "wikipedia", "trustpilot", "endole", "companycheck", "opencorporates",
    "bizdb", "yelp", "thomsonlocal", "scoot", "freeindex", "cylex", "cylex-uk", "hotfrog", "192", "allagents",
    "getagent", "google", "bing", "duckduckgo", "amazon", "reddit", "gumtree", "indeed", "glassdoor", "reed",
    "totaljobs", "cv-library", "bbc", "theguardian", "nextdoor", "houzz", "tripadvisor", "booking", "airbnb",
    "spareroom", "openrent", "tpos", "theprs", "propertymark", "arma", "tpi", "020", "find-tender",
    "contractsfinder", "compareblockmanagers", "allmanagingagents", "homeflow", "apple", "wordpress", "wix",
    "medium", "quora", "foursquare", "uk-companies", "companiesintheuk", "doorstepdirectory", "yably",
    "yelu", "brownbook", "misterwhat", "near-me", "nearme", "lettingagenttoday", "propertyindustryeye",
    "estateagenttoday", "rics", "stotles", "constfix",
    # company-data / B2B lead sites (live test 15 Dec)
    "tracxn", "northdata", "dnb", "crunchbase", "zoominfo", "rocketreach", "apollo", "lusha", "signalhire",
    "kompass", "globaldatabase", "pomanda", "ukbizdb", "bizstats", "companiesofuk", "companieslondon",
    "find-and-update", "checkcompany", "companysearchesmadesimple", "cybo", "infobel", "opengovuk", "ukcompanies",
    "duedil", "creditsafe", "experian", "fame", "lead411", "zaubacorp", "cbinsights", "owler", "craft",
    # charity and care directories, council sites (live test 15 Dec, almshouse searches)
    "opencharities", "careplace", "charitycommission", "findthatcharity", "charitybase", "charitychoice",
    "carehome", "carehomes", "autumna", "housingcare", "lbrut", "lgcplus", "insidehousing", "almshouses",
    # shared hosting: one registrable domain for many unrelated sites, so it can't be a dedupe key
    "wixsite", "business", "squarespace", "godaddysites", "weebly", "blogspot",
}
BLOCKED_SUFFIXES = (".gov.uk", ".nhs.uk", ".ac.uk", ".sch.uk", ".police.uk", ".mod.uk", ".parliament.uk",
                    ".gov", ".edu")
# Big chains and group-owned brands (brief section 3, MEMORY section 5). Compared with the domain's main label.
CHAINS = {
    "foxtons", "savills", "chestertons", "knightfrank", "jll", "firstport", "hamptons", "hamptonsinternational",
    "winkworth", "kfh", "bairstoweves", "countrywide", "connells", "connellsgroup", "cbre", "cushmanwakefield",
    "colliers", "struttandparker", "carterjonas", "dexters", "marshandparsons", "johndwood", "your-move",
    "yourmove", "reedsrains", "lslps", "sequencehome", "williamhbrown", "foxandsons", "rendallandrittner",
    "rendall", "hmlgroup", "hml", "rmguk", "allsop", "lsh", "haart", "purplebricks", "goodlord", "abbotts",
    "gascoignepees", "wilsonpeacock", "haslams", "lomond", "brownandmerry", "intercounty", "jnp",
}
CHAIN_NAMES = ["Foxtons", "Savills", "Chestertons", "Knight Frank", "JLL", "FirstPort", "Hamptons", "Winkworth",
               "Kinleigh Folkard", "Bairstow Eves", "Countrywide", "Connells", "CBRE", "Cushman", "Colliers",
               "Strutt", "Carter Jonas", "Dexters", "Marsh Parsons", "John D Wood", "Your Move", "Reeds Rains",
               "Residential Management Group", "Allsop", "Haart", "Purplebricks"]
TWO_LEVEL = {"co.uk", "org.uk", "ltd.uk", "plc.uk", "me.uk", "net.uk", "uk.com", "uk.net", "gb.com", "co.com"}
_STOP = {"ltd", "limited", "llp", "plc", "the", "and", "co", "uk", "group", "lp", "cic"}
# A suppressed-name part made only of these words (e.g. "(block management)", "(West London)") is not used.
_GENERIC = {"property", "properties", "management", "managing", "block", "blocks", "estate", "estates", "london",
            "west", "east", "north", "south", "central", "office", "housing", "association", "residential",
            "services", "service", "real", "agents", "agent", "sister", "of", "facilities", "my", "surveyors",
            "surveying", "chartered", "lettings", "letting", "homes", "asset", "in", "a"}


def registrable(domain: str) -> str:
    """'lettings.example.co.uk' -> 'example.co.uk'."""
    parts = domain.split(".")
    n = 3 if ".".join(parts[-2:]) in TWO_LEVEL else 2
    return ".".join(parts[-n:])


def main_label(domain: str) -> str:
    return registrable(domain).split(".")[0]


# LEAD3 16 Dec (R2 round 3, rule R7): a hosting platform's staging / preview address is never a firm's website (live
# #2955 R S Fire Protection -> rsfireprotectioncouk.kinsta.cloud: a staging copy, its form was not the real one).
# *.wixsite.com / *.wordpress.com stay allowed: for a small firm with no domain of its own that IS its real site.
PLATFORM_HOSTS = (".kinsta.cloud", ".wpengine.com", ".wpenginepowered.com", ".pages.dev", ".netlify.app",
                  ".herokuapp.com", ".vercel.app", ".azurewebsites.net", ".cloudwaysapps.com", ".flywheelsites.com",
                  ".pantheonsite.io", ".onrender.com", ".fly.dev", ".web.app", ".firebaseapp.com", ".github.io",
                  ".webflow.io", ".myftpupload.com", ".temp.domains")
STAGING_LABEL = re.compile(r"^(?:staging|stage|stg|dev|develop|test|testing|uat|preview|demo|beta|sandbox)\d*$|"
                           r"^(?:staging|dev|test|uat|preview)[-.]|[-.](?:staging|dev|uat|preview)$")


def staging_host(domain: str | None) -> bool:
    """R7: a platform / staging / development address, not a firm's own website."""
    d = (domain or "").lower().removeprefix("www.")
    if d.endswith(PLATFORM_HOSTS):
        return True
    if d == registrable(d):                   # 'test.co.uk' is a name, not a staging prefix
        return False
    return bool(STAGING_LABEL.search(d.split(".")[0]))


# REVIEW1 N8 (16 Dec): the sites of the directories whose terms forbid reading them (directories.TERMS_OFF: TPO,
# RICS) are never a firm's website and are never fetched - live #3404 'RICS Find a Surveyor' had ricsfirms.com
TERMS_OFF_HOSTS = ("tpos.co.uk", "ricsfirms.com", "rics.org")


def terms_off_host(domain: str | None) -> bool:
    d = (domain or "").lower().strip(".")
    d = d[4:] if d.startswith("www.") else d
    return any(d == h or d.endswith("." + h) for h in TERMS_OFF_HOSTS)


def site_blocked(domain: str | None) -> bool:
    if not domain or "." not in domain:
        return True
    if terms_off_host(domain):
        return True
    if domain.endswith(BLOCKED_SUFFIXES) or staging_host(domain):
        return True
    if domain.split(".")[0] in ("blog", "blogs", "news", "forum", "community", "jobs", "careers", "shop"):
        return True                 # blog/news/forum sub-sites are not a firm's own site
    label = main_label(domain)
    return label in BLOCKED_SITES or label in CHAINS or label.replace("-", "") in CHAINS


def homepage(url: str) -> str | None:
    p = urlparse(url if "://" in url else "https://" + url)
    if not p.netloc:
        return None
    return f"{p.scheme or 'https'}://{p.netloc.lower()}/"


def name_tokens(name: str) -> tuple[str, ...]:
    t = re.sub(r"[^a-z0-9& ]+", " ", (name or "").lower()).replace("&", " and ")
    return tuple(w for w in t.split() if w not in _STOP)


def norm_company_no(no: str | None) -> str | None:
    """'8123456' -> '08123456', 'SC 12345' -> 'SC012345', 'oc301234' -> 'OC301234'; junk -> None.
    Registered societies keep Companies House's own form: 'IP28120R' (IP / SP / NP + 5 digits + R)."""
    s = re.sub(r"[\s.\-]", "", (no or "")).upper()
    soc = re.fullmatch(r"(IP|SP|NP)(\d{1,5})R", s)
    if soc and soc.group(2).strip("0"):
        return soc.group(1) + soc.group(2).zfill(5) + "R"
    m = re.fullmatch(r"([A-Z]{2})?(\d{1,8})", s)
    if not m or not m.group(2).strip("0"):
        return None
    prefix, digits = m.group(1) or "", m.group(2)
    return prefix + digits.zfill(8 - len(prefix)) if len(prefix + digits) <= 8 else None


def _contains(hay: tuple, needle: tuple) -> bool:
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


SHARED_BUDGETS = ("ch_requests", "directory_pages")      # B6: split between sources by finder/value.py when on


class Store:
    """One per discovery run: holds the suppressed-name index, per-run caps and counters."""

    # Discovery runs every 30 minutes, so paid sources also have a daily cap that spreads the monthly free
    # allowance (Places 1,000, Brave ~1,000) over the month. Tunable: finder.<kind>_per_run / _per_day.
    # Companies House allows 600 requests / 5 minutes; Overpass asks for light, occasional use.
    DEFAULT_CAPS = {"brave": 40, "places": 25, "ch_requests": 120, "directory_pages": 30, "osm_queries": 1,
                    "mojeek": 40}           # B4: Mojeek (OFF) has Brave's caps
    # directory_pages: 600/day (agent 6: TPO's second pass alone is ~5,500 profiles); per-host politeness unchanged.
    DEFAULT_DAILY = {"brave": 60, "places": 40, "ch_requests": 2500, "directory_pages": 600, "osm_queries": 80,
                     "mojeek": 60}

    def __init__(self, ctx):
        self.ctx, self.db = ctx, ctx.db
        self.topup = False          # run_discovery sets this when the checker queue is running short
        caps = ctx.tunables.get("finder", default={}) or {}
        self.caps = {k: int(caps.get(k + "_per_run", v)) for k, v in self.DEFAULT_CAPS.items()}
        self.daily = {k: int(caps.get(k + "_per_day", v)) for k, v in self.DEFAULT_DAILY.items()}
        self.used = {k: 0 for k in self.caps}
        self.dead: set[str] = set()      # sources that failed/blocked/ran out this run
        # B6 (R3 card A): who is spending a shared budget right now ('source:ico', 'dir:tpo' ...). Its units are
        # counted per consumer (finder_used:<kind>:<consumer>:<date>, what finder/value.py measures per unit), and with
        # finder.value switched on it gets at most its share of the day's allowance (value.share_cap; off = None).
        self.consumer: str | None = None
        self.bad_names: list[tuple] = []
        for r in self.db.all("SELECT value FROM suppression WHERE kind='name' AND cleared IS NULL"):
            for part in re.split(r"[()/]", r["value"]):
                toks = name_tokens(part)
                if set(toks) - _GENERIC:
                    self.bad_names.append(toks)
        self.bad_names += [name_tokens(n) for n in CHAIN_NAMES]
        self._names: set[str] | None = None      # normalised names of firms we already have (built on first use)

    @property
    def halt(self) -> bool:
        return self.ctx.paused

    def take(self, kind: str, keep: int = 0, consumer: str | None = None) -> bool:
        """Use one unit of this run's allowance for `kind` (brave, places, ch_requests, directory_pages); `keep`
        units of today's allowance stay for another caller (brave.held_back: the Fixflo portal search)."""
        if not self.can(kind, keep, consumer):
            return False
        key = f"finder_used:{kind}:{self.ctx.now().date()}"
        self.db.kv_set(key, str(int(self.db.kv_get(key, "0") or 0) + 1))
        who = consumer or self.consumer
        if who and kind in SHARED_BUDGETS:
            ckey = f"finder_used:{kind}:{who}:{self.ctx.now().date()}"
            self.db.kv_set(ckey, str(int(self.db.kv_get(ckey, "0") or 0) + 1))
        self.used[kind] += 1
        return True

    def can(self, kind: str, keep: int = 0, consumer: str | None = None) -> bool:
        day = int(self.db.kv_get(f"finder_used:{kind}:{self.ctx.now().date()}", "0") or 0)
        ok = kind not in self.dead and self.used[kind] < self.caps[kind] and day + int(keep or 0) < self.daily[kind]
        who = consumer or self.consumer
        if ok and who and kind in SHARED_BUDGETS:
            from .value import share_cap                 # None while finder.value is off: no extra limit
            cap = share_cap(self.ctx, kind, who, self.daily[kind])
            if cap is not None:
                mine = int(self.db.kv_get(f"finder_used:{kind}:{who}:{self.ctx.now().date()}", "0") or 0)
                ok = mine < cap
        return ok

    @staticmethod
    def norm_name(name: str | None) -> str | None:
        """'ACME BLOCK MANAGEMENT LIMITED' and 'Acme Block Management Ltd' -> 'acme block management'.
        None when the name is too plain to tell two firms apart (only generic words, or a single short word)."""
        toks = [t for t in name_tokens(name or "") if t not in ("and", "the")]
        distinct = [t for t in toks if t not in _GENERIC and len(t) >= 3]
        if not distinct or len(toks) < 2:
            return None
        return " ".join(toks)

    def known_name(self, name: str | None) -> bool:
        key = self.norm_name(name)
        if not key:
            return False
        if self._names is None:
            self._names = {k for k in (self.norm_name(r["name"]) for r in self.db.all("SELECT name FROM firms")) if k}
        return key in self._names

    def name_blocked(self, name: str | None) -> bool:
        toks = name_tokens(name or "")
        return any(_contains(toks, b) for b in self.bad_names)

    def domain_new(self, domain: str | None) -> bool:
        """Real firm site, not in firms, not suppressed, not in outside contact history."""
        if site_blocked(domain):
            return False
        reg = registrable(domain)
        for d in {domain, reg}:
            if self.db.is_suppressed("domain", d):
                return False
        if self.db.one("SELECT 1 FROM firms WHERE domain IN (?,?) OR domain LIKE ?", (domain, reg, "%." + reg)):
            return False
        # Any outside contact blocks a domain, except Ray's own sales@ emails (channel 'email_ray') that are older
        # than the contact gap (30 days) and got no reply: after that the send rules allow a first form/email, so
        # the firm may come back as a lead. A reply (replied=1, e.g. ray_inbox rows) is Ray's conversation: blocks.
        gap = int(self.ctx.limits.get("contact_rules", "min_days_between_messages", default=30))
        cutoff = (self.ctx.now().date() - timedelta(days=gap)).isoformat()
        return self.db.one(
            "SELECT 1 FROM contact_history WHERE domain IN (?,?) AND NOT (channel='email_ray' "
            "AND COALESCE(replied,0)=0 AND contacted_on IS NOT NULL AND contacted_on < ?)", (domain, reg, cutoff)) is None

    def add(self, *, name: str, website: str, source: str, keyword: str | None = None, segment: str | None = None,
            firm_type: str | None = None, area: str | None = None, postcode: str | None = None,
            place_id: str | None = None, company_no: str | None = None, name_placeholder: bool = False,
            hints: dict | None = None, evidence: dict | None = None) -> int | None:
        site = homepage(website)
        domain = norm_domain(site)
        if not site or not self.domain_new(domain) or self.name_blocked(name):
            return None
        company_no = norm_company_no(company_no)
        if company_no and self.db.one("SELECT 1 FROM firms WHERE company_no=?", (company_no,)):
            return None
        if not name_placeholder and self.known_name(name):
            self.db.log_event("duplicate_skipped", None, source, {"name": name, "domain": domain})
            return None                     # same firm under another domain or branch: one lead
        if place_id and self.db.one("SELECT 1 FROM firms WHERE place_id=?", (place_id,)):
            return None
        from .priority import found_priority
        given, evidence = evidence, None
        if company_no and (source or "").startswith("directory:"):
            # A member directory (e.g. TPO) lists the firm's company number next to its website: the same listing
            # ties the number to this site, so the checker can confirm it with one Companies House profile call.
            evidence = json.dumps({"from": source, "company_no": company_no, "listing": keyword,
                                   "note": "company number shown with this website in the member directory"})
        elif given and company_no:
            # a register row (ch_bulk / Companies House) and how the website lookup tied the site to it (agent 12)
            evidence = json.dumps({"from": source, "company_no": company_no, **given})
        cur = self.db.execute(
            "INSERT OR IGNORE INTO firms(name, domain, website, segment, firm_type, area, postcode, source, keyword,"
            " place_id, company_no, corporate_evidence, status, score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'found',?)",
            ((name or domain).strip()[:200], domain, site, segment, firm_type, area, postcode, source, keyword,
             place_id, company_no, evidence, found_priority(self.ctx, source, segment, hints, keyword)))
        if not cur.rowcount:
            return None
        fid = cur.lastrowid
        key = None if name_placeholder else self.norm_name(name)
        if key and self._names is not None:
            self._names.add(key)
        data = {"keyword": keyword, "name_placeholder": name_placeholder}
        if isinstance(given, dict) and given.get("proof"):
            data["proof"] = given["proof"]      # LEAD3: how the site was tied to the firm (F1 spot-check selects 'slug')
        if hints:
            data["site_hints"] = hints          # e.g. {"wordpress": true, "cf7": true}: likely a plain enquiry form
        self.db.log_event("found", fid, source, data)
        return fid
