"""Contractor networks, marketplaces and main contractors' supply chains as registration targets (agent 5, 15 Dec).

Ray, 23:47: "other ways for us to gather leads on the bot without us doing anything". Insurer repair networks,
home-emergency trade networks, maintenance marketplaces and the London repairs main contractors all hand work to
contractors who registered with them: one registration can bring many jobs. Research: docs/IDEAS_CHANNELS.md §2.

This module only FEEDS agent 7's `registrations` table; the existing lane does the rest:
  form      -> filled and sent by the bot when nothing is left for Ray (registration gate: once per firm, DNC /
               suppression / 30-day / Gmail checks; never an account, password, bank, tax or ID box, declaration,
               terms or CAPTCHA), with proof
  portal / document / email -> prepared for Ray (sign-up answers, filled PQQ copy, email draft he sends)
Public-sector portals and DPS sign-ups are agent 10's (leadbot/portals.py) and are not repeated here.

How a target is read (ctx.fetcher: robots.txt, honest user agent, per-host delay, cache):
  1. its join / supplier page (or its home page) is fetched; the page must NAME the network (`words`), so a lapsed
     or wrong domain is never registered with;
  2. discover.kind_of() classifies it; an 'info' page (or a home page) is followed one level to its own
     'join our network' / 'become a supplier' / supply-chain links (never careers, jobs, news, log-in pages);
  3. each find is stored with the target's note; a target is looked at again after LOOK_DAYS (RETRY_DAYS when
     its page didn't load).
Intermediaries (networks, marketplaces, main contractors) get a `firms` row with status 'rejected' and reason
NETWORK_REASON, so no sales lane ever contacts them. Buyers (a housing association with an open approved-contractor
list) go in as ordinary 'found' firms, so the checker can verify them for the forms lane as well.
Clients, partners and do-not-contact names (importer.NEVER_COLD_NAMES: Rightio, Crawford...) are skipped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlparse

from ..db import norm_domain
from .discover import DOC_EXT, NOT_REG, PORTAL_HOSTS, _links, find_reg_links, kind_of
from .store import ensure_table, upsert

NETWORK_REASON = "contractor network: registrations only (never a sales lead)"
LOOK_DAYS = 60
RETRY_DAYS = 7
PER_TARGET_LINKS = 3
JOIN_LINK = re.compile(
    r"join\s+(?:our|the)\s+(?:[\w&|]+\s+){0,3}network|become\s+(?:a|an)\s+(?:approved\s+|network\s+)?"
    r"(?:tradesperson|trade\s+partner|service\s+provider|network\s+contractor|contractor|supplier|subcontractor|"
    r"partner|provider)|apply\s+to\s+join|join\s+(?:our\s+)?(?:trade|supply\s+chain|approved)|supply\s*chain|"
    r"subcontractors?|(?:for|information\s+for)\s+(?:suppliers|contractors|trades)", re.I)


@dataclass(frozen=True)
class Target:
    key: str
    name: str
    home: str                  # the firm's own site (firms.website / domain)
    start: str                 # the join / supplier page, or the home page when none is known
    words: str                 # regex the page text must match (it names the network)
    note: str                  # what it is / why it's worth it (shown to Ray with the registration)
    kind: str | None = None    # force a kind ('portal' for account sign-ups), else classify the live page
    buyer: bool = False        # True: also a sales lead (status 'found'); False: registrations only
    firm_type: str = "contractor network"
    priority: int = 2          # 1 first


TARGETS: list[Target] = [
    Target("plentific", "Plentific (provider marketplace)", "https://www.plentific.com",
           "https://www.plentific.com/providers/product/marketplace", r"(?i)plentific",
           "Free provider account (zero fees): repairs jobs from big landlords and housing providers. "
           "Account sign-up is yours; answers are ready.", kind="portal", firm_type="maintenance marketplace",
           priority=1),
    Target("fixflo_marketplace", "Fixflo Contractor Marketplace", "https://www.fixflo.com",
           "https://www.fixflo.com/features/contractor-marketplace", r"(?i)fixflo",
           "Block managers' in-hours reactive repairs go to vetted contractors on fixed rate cards (London handyperson "
           "roll-out). Ask Fixflo's network team to join.", firm_type="maintenance marketplace", priority=1),
    Target("sedgwick_uk", "Sedgwick Repair Solutions (UK contractor network)", "https://www.sedgwick.com",
           "https://www.sedgwick.com/en-gb/repair-solutions/managed-repair-network/", r"(?i)sedgwick",
           "Insurer property-claims repairs network (UK): 'become a service provider' form.",
           firm_type="insurer repair network", priority=1),
    Target("coop_homes", "Co-op Homes (South) approved contractors", "https://www.coophomes.coop",
           "https://www.coophomes.coop/about-us/about-us/our-current-customers/repairs-contractors/",
           r"(?i)co-?op\s*homes",
           "Small housing association (West London / Berkshire, also manages ~1,750 homes for others) that is "
           "always looking for contractors for its approved list; uses Fixflo.", buyer=True,
           firm_type="housing association", priority=1),
    Target("homeserve_uk", "HomeServe UK (trade network)", "https://www.homeserve.co.uk",
           "https://homeserve.co.uk/about/become-a-tradesperson", r"(?i)homeserve",
           "Home-emergency repairs network: works with contractors from many trades nationwide.",
           firm_type="home emergency network"),
    Target("homerescue247", "24|7 Home Rescue Network", "https://247homerescue.co.uk",
           "https://247homerescue.co.uk/?p=27575", r"(?i)24\s*\|?\s*7\s*home\s*rescue|247\s*home\s*rescue",
           "Home-assistance subcontract work for plumbers, electricians, drainage and general trades.",
           firm_type="home emergency network"),
    Target("corgi_homeplan", "CORGI HomePlan Trade Network", "https://corgihomeplan.co.uk",
           "https://corgihomeplan.co.uk/join-network/", r"(?i)corgi",
           "Home-emergency trade network (boiler, plumbing, drainage, electrics); check their eligibility list.",
           firm_type="home emergency network", priority=3),
    Target("davies_supply_chain", "Davies (claims supply chain)", "https://davies-group.com",
           "https://davies-group.com/claims/uk-europe/supply-chain", r"(?i)davies",
           "Loss adjuster / claims manager with its own repair supply chain.", firm_type="insurer repair network",
           priority=3),
    # London repairs main contractors (councils' and housing associations' responsive repairs / voids): the
    # supplier page is found from the home page.
    *[Target(k, f"{n} (supply chain)", h, h, w, "Main repairs contractor for London councils / housing associations: "
             "subcontractor / supply-chain registration.", firm_type="repairs main contractor", priority=2)
      for k, n, h, w in (
          ("mears", "Mears", "https://www.mearsgroup.co.uk", r"(?i)\bmears\b"),
          ("wates", "Wates", "https://www.wates.co.uk", r"(?i)\bwates\b"),
          ("ian_williams", "Ian Williams", "https://www.ianwilliams.co.uk", r"(?i)ian\s+williams"),
          ("fortem", "Fortem", "https://www.fortem.co.uk", r"(?i)\bfortem\b"),
          ("united_living", "United Living", "https://www.unitedliving.co.uk", r"(?i)united\s+living"),
          ("osborne", "Osborne", "https://www.osborne.co.uk", r"(?i)\bosborne\b"),
          ("rydon", "Rydon", "https://www.rydon.co.uk", r"(?i)\brydon\b"),
          ("mulalley", "Mulalley", "https://www.mulalley.co.uk", r"(?i)\bmulalley\b"),
          ("equans", "Equans", "https://www.equans.co.uk", r"(?i)\bequans\b"),
      )],
]


def targets(ctx) -> list[Target]:
    """Built-ins, best first; tunables 'network_targets_off' (list of keys) switches single targets off."""
    off = set(ctx.tunables.get("network_targets_off", default=[]) or [])
    return sorted((t for t in TARGETS if t.key not in off), key=lambda t: (t.priority, t.key))


def _page_text(html: str) -> str:
    from bs4 import BeautifulSoup
    return BeautifulSoup(html or "", "lxml").get_text(" ", strip=True)[:40000]


def join_links(html: str, base: str) -> list[tuple[str, str]]:
    """Registration / join links on a network's page, best first: discover's supplier-page links, then same-site
    'join our network' / 'become a tradesperson' / supply-chain links (never careers, news, log-in...)."""
    out = list(find_reg_links(html, base))
    seen = {u for u, _ in out} | {base.split("#")[0]}
    host = (urlparse(base).hostname or "").removeprefix("www.")
    for href, text in _links(html, base):
        if href.startswith("mailto:") or href in seen:
            continue
        p = urlparse(href)
        h = (p.hostname or "").removeprefix("www.")
        if h != host and not PORTAL_HOSTS.search(h):
            continue
        hay = f"{text} {p.path.replace('-', ' ').replace('_', ' ')}"
        if not JOIN_LINK.search(hay) or NOT_REG.search(text + " " + p.path):
            continue
        seen.add(href)
        out.append((href, text))
    return out[:PER_TARGET_LINKS + 1]


def blocked_reason(ctx, t: Target) -> str | None:
    """Never a client / partner / do-not-contact firm (suppression table: importer NEVER_COLD + DNC)."""
    from ..checker import rules
    return rules.suppressed_name(ctx.db, t.name.split(" (")[0], t.name) or \
        rules.suppressed_domain(ctx.db, norm_domain(t.home))


def ensure_firm(ctx, t: Target) -> int:
    """The target's firms row (an existing row for the same domain is reused untouched)."""
    db = ctx.db
    dom = norm_domain(t.home)
    row = db.one("SELECT id FROM firms WHERE domain=?", (dom,))
    if row:
        return row["id"]
    name = t.name.split(" (")[0]
    if t.buyer:
        return db.insert("INSERT INTO firms(name, domain, website, segment, firm_type, source, keyword, status, score) "
                         "VALUES (?,?,?,?,?,?,?,'found',?)",
                         (name, dom, t.home, "operators", t.firm_type, f"network:{t.key}", t.start, 1.0))
    return db.insert("INSERT INTO firms(name, domain, website, segment, firm_type, source, keyword, status, "
                     "reject_reason, channel, score, checked_at) VALUES (?,?,?,?,?,?,?,'rejected',?,'none',0,"
                     "datetime('now'))",
                     (name, dom, t.home, "portals", t.firm_type, f"network:{t.key}", t.start, NETWORK_REASON))


def _record(ctx, fid: int, t: Target, url: str, link_text: str, kind: str, fields: list, note: str) -> dict:
    full = t.note + (f" ({note})" if note and not note.startswith("http") else "")
    rec = {"firm_id": fid, "url": url, "kind": kind, "link_text": (link_text or t.name)[:120], "fields": fields,
           "note": full[:400], "doc_url": note if note.startswith("http") else None}
    upsert(ctx.db, rec)
    return rec


def look(ctx, t: Target) -> dict:
    """Read one target; store its registration page(s). -> {'found': [...], 'why': str|None}"""
    out: dict = {"found": [], "why": None}
    why = blocked_reason(ctx, t)
    if why:
        out["why"] = f"suppressed ({why})"
        return out
    try:
        page = ctx.fetcher.get(t.start)
    except Exception as e:                                   # noqa: BLE001 - one bad site never stops the run
        out["why"] = f"fetch error {type(e).__name__}"
        return out
    if page.blocked:
        out["why"] = "site refuses us (robots / block)"
        return out
    if not page.ok:
        out["why"] = f"page not loading ({page.status})"
        return out
    if not re.search(t.words, _page_text(page.text)):
        out["why"] = "page does not name the network (wrong or lapsed domain?)"
        return out
    base = page.final_url or t.start
    fid = ensure_firm(ctx, t)
    if t.kind:                                               # e.g. an account sign-up: Ray's, answers prepared
        out["found"].append(_record(ctx, fid, t, base, t.name, t.kind, [], ""))
        return out
    # A home page is never itself the registration form (its form is a contact / newsletter form): links only.
    is_home = t.start.rstrip("/") == t.home.rstrip("/")
    kind, fields, note = ("info", [], "") if is_home else kind_of(base, page.text)
    if kind != "info":
        out["found"].append(_record(ctx, fid, t, base, t.name, kind, fields, note))
        return out
    for href, text in join_links(page.text, base)[:PER_TARGET_LINKS]:
        sub = None
        if not DOC_EXT.search(href) and not PORTAL_HOSTS.search(urlparse(href).hostname or ""):
            try:
                sub = ctx.fetcher.get(href)
            except Exception:                                # noqa: BLE001
                sub = None
            if sub is not None and (sub.blocked or not sub.ok):
                continue
        k, f, n = kind_of(href, sub.text if sub is not None else None)
        out["found"].append(_record(ctx, fid, t, href, text, k, f, n))
    if not out["found"]:                                     # nothing to join from the page: kept for Ray to read
        out["found"].append(_record(ctx, fid, t, base, t.name, "info", [], "no join form found on the page"))
    return out


def due(ctx, t: Target) -> bool:
    v = ctx.db.kv_get(f"net_looked:{t.key}")
    return not v or v <= ctx.now().date().isoformat()


def run(ctx, limit: int = 6) -> dict:
    """Find lane, twice a day: up to `limit` targets that are due, best first."""
    ensure_table(ctx.db)
    out = {"looked": 0, "found": 0, "by_kind": {}, "skipped": {}}
    if ctx.paused:
        return out
    today = ctx.now().date()
    for t in targets(ctx):
        if out["looked"] >= limit:
            break
        if not due(ctx, t):
            continue
        out["looked"] += 1
        res = look(ctx, t)
        again = LOOK_DAYS if res["found"] or (res["why"] or "").startswith(("suppressed", "page does not")) \
            else RETRY_DAYS
        ctx.db.kv_set(f"net_looked:{t.key}", (today + timedelta(days=again)).isoformat())
        if res["why"]:
            out["skipped"][t.key] = res["why"]
        for f in res["found"]:
            out["found"] += 1
            out["by_kind"][f["kind"]] = out["by_kind"].get(f["kind"], 0) + 1
        if res["found"]:
            ctx.db.log_event("registration_found", res["found"][0]["firm_id"], "registrations",
                             {"n": len(res["found"]), "kinds": sorted({f["kind"] for f in res["found"]}),
                              "network": t.key})
    ctx.db.log_event("registrations_networks", source="registrations", data=out)
    return out
