"""Firm types we drop or rank low (agent 8, research round 2: docs/IDEAS_LEADS_2.md section 4).

Some firms pass the segment test but almost never hire a repairs contractor: sales-only estate agents, developers and
housebuilders, deal sourcers, auction houses, mortgage brokers, conveyancers, inventory clerks, company secretaries.
Others hire rarely: commercial-only agents, let-only / online agents, short-let operators.

Config: tunable.yaml `firm_types` (drop / rank_low lists). Each rule:
    key:    short id (logged)
    label:  plain words for Ray ("sales-only estate agent")
    name:   regex on the firm's name (optional)
    page:   regex on the site's headline text (title, h1, meta: site.strong) and body text (optional)
    domain: regex on the firm's domain(s) (optional; agent 13)
    unless: regex that rescues the firm (e.g. lettings / property management words) - checked on name + page
    unless_name: regex that rescues the firm when its NAME or headline matches (optional; agent 13): for kinds of
            firm we keep whatever their pages also mention (a park's 'schools' page must not rescue the park)
    early:  drop only - also checked before the crawl on name + domain (agent 13: public bodies, no fetch needed)
    factor: rank_low only - score multiplier (0.1-0.9)
A rule fires when (name, page or domain matches) and neither `unless` nor `unless_name` does. Drop rules raise a
checker Reject "not a firm type that hires contractors (<label>)"; rank-low rules multiply the firm's score.
The defaults below are used until the live tunables carry a `firm_types` section.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MANAGES = (r"lettings?|to let\b|letting agent|property management|block management|estate management|managing agents?|"
           r"leasehold management|residential management|landlords?\b|tenants?\b|service charges?|rtm\b|rmc\b|"
           r"maintenance requests?|report a repair")

# Kinds of firm a public-attraction / public-body word on their pages must never drop (agent 13, coordinator 15 Dec)
KEEP_NAMED = (r"housing (?:association|trust|co-?op(?:erative)?|society)|almshouses?|alms-houses?|schools?|academy|"
              r"college|care homes?|nursing homes?|hospice|tenants?\b|residents?\b|tenant management")

DEFAULTS: dict = {
    "drop": [
        # 15 Dec live: THE ROYAL PARKS LIMITED (royalparks.org.uk) got a form and an auto-reply from Visitor Support.
        # Councils, the NHS, the police, fire services: they buy through public procurement, not a contact form.
        {"key": "public_body", "label": "council / NHS / police / public body (buys through public procurement)",
         "early": True,
         "name": r"\b(?:council|nhs|police|fire and rescue(?: service)?|borough of|royal parks)\b",
         "domain": r"(?:^|\.)royalparks\.org\.uk$|\.(?:gov|nhs|police)\.uk$",
         "unless_name": KEEP_NAMED},
        {"key": "public_attraction", "label": "park / garden / museum / visitor attraction",
         "name": r"\b(?:royal parks|museums?|galler(?:y|ies)|zoos?|cathedrals?|botanic(?:al)? gardens?|"
                 r"visitor attractions?|heritage (?:trust|centre|site|attraction)s?|"
                 r"parks? (?:trust|foundation|charity|conservancy)|gardens? trust|(?:country|theme|wildlife|safari) park)\b",
         "page": r"\b(?:plan your visit|visitor information|visitor centre|(?:buy|book) (?:your )?tickets|"
                 r"admission (?:prices|charges|tickets)|"
                 r"(?:park|garden|museum|gallery|zoo|cathedral|palace|castle|exhibition)s?\W+(?:\w+\W+){0,4}?"
                 r"opening (?:times|hours)|"
                 r"opening (?:times|hours)\W+(?:\w+\W+){0,4}?(?:park|garden|museum|gallery|zoo|cathedral|palace|"
                 r"castle|exhibition)s?)\b",
         "unless": MANAGES,
         "unless_name": KEEP_NAMED},
        {"key": "sales_only", "label": "sales-only estate agent",
         "page": r"\b(?:homes? for sale|properties for sale|sell your (?:home|property)|free (?:sales )?valuation|"
                 r"estate agents? (?:selling|sales))\b",
         "unless": MANAGES},
        {"key": "developer", "label": "developer / housebuilder",
         "name": r"\b(?:developments?|housebuilders?|house builders?|new homes|property developers?)\b",
         "page": r"\b(?:housebuilder|award-winning (?:home|house) ?builder|our new homes|new build homes for sale|"
                 r"we (?:design and )?build (?:new )?homes)\b",
         "unless": MANAGES},
        {"key": "sourcing", "label": "property sourcing / investment deals",
         "name": r"\b(?:property sourcing|sourcing)\b",
         "page": r"\b(?:property sourcing|deal sourcing|sourcing agents?|investment deals|below market value|bmv deals?|"
                 r"rent[- ]to[- ]rent)\b",
         "unless": r"block management|leasehold management|managing agents?"},
        {"key": "auction", "label": "property auction house",
         "name": r"\bauctions?\b|\bauctioneers?\b",
         "page": r"\b(?:property auctions?|next auction|auction catalogue|lots? for auction)\b",
         "unless": r"block management|leasehold management|managing agents?|property management"},
        {"key": "finance_legal", "label": "mortgage broker / conveyancer",
         "name": r"\b(?:mortgages?|conveyancing|conveyancers?|solicitors?|financial services|finance)\b",
         "page": r"\b(?:mortgage advice|remortgag\w*|conveyancing quote|conveyancing services)\b",
         "unless": r"block management|leasehold management|managing agents?|property management|lettings?"},
        {"key": "inventory", "label": "inventory clerk / referencing / relocation",
         "name": r"\b(?:inventor(?:y|ies)|inventory clerks?|referencing|relocation)\b",
         "page": r"\b(?:inventory clerks?|check-?in and check-?out reports|tenant referencing|relocation services)\b",
         "unless": r"block management|leasehold management|property management|managing agents?"},
        {"key": "cosec", "label": "company secretary / registered office service",
         "name": r"\b(?:company secretar(?:y|ial)|secretarial services|registered office services|"
                 r"formations?|virtual office)\b",
         "page": r"\b(?:company secretarial services|registered office address service|company formation)\b",
         "unless": r"block management|leasehold management|property management|managing agents?"},
    ],
    "rank_low": [
        {"key": "commercial_only", "label": "commercial-only agent", "factor": 0.3,
         "page": r"\b(?:commercial property agents?|office space to let|retail units?|industrial units?|"
                 r"commercial (?:lettings|agency))\b",
         "unless": r"residential|flats\b|apartments?|blocks? of flats|leasehold|tenants?\b|landlords?\b|"
                   r"block management|rtm\b|rmc\b"},
        {"key": "let_only", "label": "let-only / online letting agent", "factor": 0.4,
         "page": r"\b(?:tenant find only|let only|online letting agents?|no high street (?:fees|branch))\b",
         "unless": r"fully managed|property management|block management|maintenance"},
        {"key": "short_let", "label": "short-let / holiday-let operator", "factor": 0.5,
         "page": r"\b(?:holiday lets?|short lets?|airbnb management|serviced accommodation operator|guest bookings?)\b",
         "unless": r"block management|leasehold management|managing agents?|blocks? of flats"},
    ],
}


@dataclass
class Verdict:
    drop: bool = False
    factor: float = 1.0
    key: str | None = None
    reason: str | None = None


def _rx(p: str | None):
    return re.compile(p, re.I) if p else None


def _fires(rule: dict, name: str, strong: str, text: str, domains=()) -> bool:
    name_rx, page_rx, unless_rx = _rx(rule.get("name")), _rx(rule.get("page")), _rx(rule.get("unless"))
    dom_rx, keep_rx = _rx(rule.get("domain")), _rx(rule.get("unless_name"))
    hit = bool((name_rx and name_rx.search(name)) or (page_rx and (page_rx.search(strong) or page_rx.search(text)))
               or (dom_rx and any(dom_rx.search(d or "") for d in domains)))
    if not hit:
        return False
    if unless_rx and (unless_rx.search(name) or unless_rx.search(strong) or unless_rx.search(text)):
        return False
    if keep_rx and (keep_rx.search(name) or keep_rx.search(strong)):
        return False
    return True


def early(ctx, name: str | None, domains) -> Verdict:
    """Before the crawl: drop rules marked 'early' (public bodies), on the firm's name and domain only. No fetch."""
    name = name or ""
    for rule in config(ctx).get("drop") or []:
        if not rule.get("early"):
            continue
        try:
            if _fires({k: v for k, v in rule.items() if k != "page"}, name, "", "", tuple(domains)):
                label = rule.get("label") or rule.get("key") or "firm type"
                return Verdict(drop=True, factor=0.0, key=rule.get("key"),
                               reason=f"not a firm type that hires contractors ({label})")
        except re.error:
            continue
    return Verdict()


def config(ctx) -> dict:
    cfg = None
    try:
        cfg = ctx.tunables.get("firm_types", default=None)
    except Exception:
        cfg = None
    return cfg if isinstance(cfg, dict) and ("drop" in cfg or "rank_low" in cfg) else DEFAULTS


def verdict(ctx, name: str | None, strong: str | None, text: str | None, domains=(), skip=()) -> Verdict:
    """Drop / rank-low decision for one firm. Never raises: a bad regex in the config just skips that rule.
    skip: drop-rule keys the checker has already judged not to apply to this firm (ENH1: 'sourcing' for a firm that
    runs homes, 'finance_legal' for a property firm) - the other rules still run."""
    name, strong, text = name or "", strong or "", (text or "")[:60000]
    cfg = config(ctx)
    for rule in cfg.get("drop") or []:
        if rule.get("key") in skip:
            continue
        try:
            if _fires(rule, name, strong, text, tuple(domains)):
                label = rule.get("label") or rule.get("key") or "firm type"
                return Verdict(drop=True, factor=0.0, key=rule.get("key"),
                               reason=f"not a firm type that hires contractors ({label})")
        except re.error:
            continue
    factor, keys = 1.0, []
    for rule in cfg.get("rank_low") or []:
        try:
            if _fires(rule, name, strong, text):
                f = float(rule.get("factor", 0.5))
                factor *= min(0.9, max(0.1, f))
                keys.append(rule.get("label") or rule.get("key"))
        except (re.error, ValueError, TypeError):
            continue
    if keys:
        return Verdict(factor=round(max(0.1, factor), 3), key=",".join(k for k in keys if k),
                       reason="ranked low: " + ", ".join(k for k in keys if k))
    return Verdict()


# BUG1 16 Dec (live: V&M LETTINGS LTD, a North London letting agent with a landlord-services page, dropped as
# 'property sourcing' by words on its pages): a firm whose own NAME says it lets / manages property is not dropped by
# the page words of the sourcing / inventory rules - unless its name also says that trade ('X Sourcing & Lettings').
NAME_LETS = re.compile(r"\b(?:lettings?|letting agents?|property management|estate management|block management|"
                       r"residential management|leasehold management|managing agents?)\b", re.I)
NAME_RESCUED = ("sourcing", "inventory")


def _name_lets(ctx, key: str | None, name: str | None) -> bool:
    from . import fixflags
    if not fixflags.ON.get("lettings_name", True) or key not in NAME_RESCUED or not NAME_LETS.search(name or ""):
        return False
    rule = next((r for r in config(ctx).get("drop") or [] if r.get("key") == key), {})
    try:
        own = _rx(rule.get("name"))
        return not (own and own.search(name or ""))
    except re.error:
        return True


def judged(ctx, name: str | None, strong: str | None, text: str | None, domains=(), sic: str | None = None):
    """verdict() with ENH1's second look at two drop rules, judged on the firm's own signals: the 'property sourcing'
    drop spares a firm that runs homes, the 'mortgage broker / conveyancer' drop spares a surveyor / agent, and (BUG1)
    the sourcing / inventory drops spare a firm whose name says it lets / manages property. The one
    place both the checker and the re-judge of verified firms (checker/rejudge.py, BUG1) decide this.
    -> (Verdict, skip: the drop keys judged not to apply, kept: why)."""
    from . import finance_legal, landlords
    ftv = verdict(ctx, name, strong, text, domains)
    skip: set = set()
    kept: list[str] = []
    while ftv.drop and ftv.key not in skip:
        why = None
        if ftv.key == landlords.SOURCING_KEY and landlords.enabled() and \
                landlords.manages_homes(name, strong, text, sic, strict=True):    # runs homes too
            why = "manages homes, not only sourcing deals"
        elif ftv.key == finance_legal.KEY and finance_legal.enabled():     # surveyors / agents, not mortgage firms
            ok, how = finance_legal.judge(name, strong, text)
            why = f"a property firm, not a mortgage / conveyancing firm: {how}" if ok else None
        if not why and _name_lets(ctx, ftv.key, name):
            why = f"its name says it lets / manages property ('{name}')"
        if not why:
            break
        kept.append(why)
        skip.add(ftv.key)
        ftv = verdict(ctx, name, strong, text, domains, skip=skip)
    return ftv, skip, kept
