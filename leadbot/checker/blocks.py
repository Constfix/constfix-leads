"""Checker rules for self-managed residents' block companies (BLOCK1, 16 Dec; source finder/rmc_self.py).

A residents' management / right-to-manage company found through its OWN website is a lead only while it runs its block
itself; its directors then order the repairs. Judged on the block's own site, after the crawl:
- the site names its managing agent ('Our managing agent is Acme Block Management Ltd', 'managed by Acme Estates Ltd',
  'Acme Property Management are our managing agents'): the AGENT is the lead, not the block. The block is rejected
  (AGENT_REJECT); the agent is recorded with the block and looked up once (finder/rmc_self.agent_leads) - never
  counted as listed at Companies House (the agents' block-count line must stay true). 'Our managing agent' without
  a name, or a link to a managing agent's repair portal (Fixflo / Dwellant), rejects the block the same way (no
  agent to hand on).
  A site that says it is self-managed ('self-managed', 'managed by the residents / directors', 'we do not have a
  managing agent') keeps the block, whatever else it says about managing agents.
- what it is comes from the register: a residents' block company at Companies House orders its own repairs, so the
  firm-type drops for agents (sales-only, developer, sourcing, auction, mortgage / conveyancer, inventory, company
  secretary) and the 'repair contractor that competes with us' drop don't apply; public bodies / attractions,
  umbrella bodies, area, PECR, still-alive, do-not-contact and the form rules all still do.
- contact only through the block's own website: a form on its own domain (never a residents' / repair portal - the
  form rules already refuse those), a generic company address on its own website domain (info@, enquiries@,
  directors@, secretary@, board@, <its name>@ ...). Never a free-mail address and never a named person's address on
  its domain (john.smith@, jsmith@, flat12@): a block company's directors are residents, and their personal mailboxes
  are individuals' (PECR). Those addresses are not even stored for these firms.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

SOURCE = "rmc_self"
FIRM_TYPE = "residents management company (self-managed block)"
AGENT_REJECT = "block run by a managing agent (the agent is the lead, not the block)"
KEEP_WHY = "a residents' block company at Companies House: orders its own repairs"
DROPS_KEPT = ("public_body", "public_attraction")      # firm-type drops that still apply to a block company

SELF_MANAGED = re.compile(
    r"(?i)\bself[- ]?manag(?:ed|es|ing|ement)\b|"
    r"\b(?:managed|run|looked after)\s+(?:entirely\s+)?by\s+(?:the\s+|its\s+|our\s+)?(?:own\s+)?(?:residents|"
    r"leaseholders|flat owners|owners|directors|board(?:\s+of\s+directors)?|members|shareholders|volunteers|"
    r"freeholders)\b|"
    r"\b(?:do(?:es)?\s+not|don'?t|no\s+longer)\s+(?:have|use|employ|need)\s+(?:a\s+|any\s+)?managing\s+agents?\b|"
    r"\bwithout\s+a\s+managing\s+agent\b|\bno\s+managing\s+agent\b")
_NAME = r"(?P<n>[A-Z][A-Za-z0-9&'.\-]*(?:\s+(?:&|and|of|[A-Z][A-Za-z0-9&'.\-]*)){0,6})"
AGENT_NAMED = [         # fixed words in any case ((?i:...)), the agent's name capitalised as names are
    re.compile(r"(?i:\b(?:our|the)\s+(?:current\s+|new\s+|appointed\s+)?(?:managing|block\s+management)\s+agents?"
               r"\s*(?:is|are|:|-|–|,)\s*(?:now\s+)?)" + _NAME),
    re.compile(r"(?i:\bmanaging\s+agents?\s*(?::|-|–)\s*)" + _NAME),
    re.compile(r"(?i:\b(?:is|are)\s+(?:professionally\s+)?managed\s+(?:on\s+(?:our|its)\s+behalf\s+)?by\s+)" + _NAME),
    re.compile(_NAME + r"(?i:\s+(?:is|are|acts?\s+as|have\s+been\s+appointed\s+(?:as\s+)?)\s+(?:our|the)\s+"
               r"(?:managing|block\s+management)\s+agents?\b)"),
]
AGENT_MENTION = re.compile(r"(?i)\bour\s+(?:current\s+|new\s+)?managing\s+agents?\b|\bcontact\s+(?:our|the)\s+"
                           r"managing\s+agents?\b|\bmanaging\s+agents?\s*(?::|-|–)\s*\S")
FIRM_WORD = re.compile(r"(?i)\b(?:ltd|limited|llp|plc|management|managements|estates?|property|properties|"
                       r"surveyors|partners|partnership|associates|lettings?|residential|block|& co|and co|group|"
                       r"services|realty|homes)\b")
NOT_AGENT_NAME = re.compile(r"(?i)^(?:the\s+)?(?:board|directors?|residents?|leaseholders?|members|company|rtm|rmc|"
                            r"freeholders?|committee|volunteers|owners?|management company|block|building|estate)\b")


@dataclass
class Judgement:
    agent: str | None = None          # the managing agent named on the site
    agent_run: bool = False           # the site shows a managing agent (named or not)
    self_managed: bool = False        # the site says it runs itself
    why: str = ""


def is_block_firm(firm) -> bool:
    try:
        return (firm["source"] or "") == SOURCE
    except (KeyError, IndexError, TypeError):
        return False


def _clean_agent(raw: str) -> str | None:
    """The agent's name as written, cut after its last firm word (the page text runs on into menus: 'Acme Block
    Management Contact Us' -> 'Acme Block Management'); None without a firm word (a person, the board, 'Directors')."""
    n = " ".join(raw.split()).strip(" .,;:-–")
    if len(n) < 4 or NOT_AGENT_NAME.match(n):
        return None
    last = None
    for m in FIRM_WORD.finditer(n):
        last = m
    if last is None:
        return None
    n = n[:last.end()].strip(" .,;:-–&")
    from ..finder.agents import clean_label
    n = clean_label(n) or ""
    return n if len(n) >= 4 and not NOT_AGENT_NAME.match(n) else None


def judge(text: str | None, portals=None) -> Judgement:
    """The block's own pages: does a managing agent run it? (see module doc)"""
    t = " ".join((text or "").split())
    m = SELF_MANAGED.search(t)
    if m:
        return Judgement(self_managed=True, why=f"says it is self-managed ('{m.group(0)[:60]}')")
    for rx in AGENT_NAMED:
        for m in rx.finditer(t):
            name = _clean_agent(m.group("n"))
            if name:
                return Judgement(agent=name, agent_run=True, why=f"names its managing agent ('{m.group(0)[:100]}')")
    if portals:
        return Judgement(agent_run=True, why=f"links to a managing agent's repair portal ({', '.join(sorted(portals))})")
    m = AGENT_MENTION.search(t)
    if m:
        return Judgement(agent_run=True, why=f"speaks of its managing agent ('{m.group(0)[:60]}')")
    return Judgement()


def hand_to_agent(ctx, firm, agent: str) -> bool:
    """The agent named on the block's site: recorded with the block (finder/rmc_self.py), whose next run looks the
    agent up once. Never counted in ch_bulk: Companies House does not list the block care of it."""
    from ..finder import new_blocks, rmc_self
    label, _why = new_blocks.agent_label(ctx, agent)
    if not label:
        return False
    return rmc_self.mark_agent_from_site(ctx, firm["company_no"], firm["name"], firm["postcode"], firm["area"], label)


def own_host(url: str | None, domains) -> bool:
    """The form's page is on the block's own website (its domain or a subdomain of it)."""
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return bool(host) and any(host == d or host.endswith("." + d)
                              for d in {(x or "").lower().removeprefix("www.") for x in domains} if d)


# words a block company's shared / office-holder mailboxes are made of (plus the checker's generic words and digits)
ROLE_LOCAL = {"secretary", "companysecretary", "cosec", "chair", "chairman", "chairperson", "chairwoman", "board",
              "theboard", "directors", "thedirectors", "director", "residents", "resident", "committee", "rtm", "rmc",
              "freeholder", "freeholders", "freehold", "leaseholders", "leaseholder", "owners", "members", "company",
              "association", "ra", "residentsassociation", "management", "managementcompany", "estate", "building",
              "block", "the", "and", "of", "ltd", "limited", "court", "house", "mansions", "lodge", "tower", "towers"}


def role_address(email: str | None, domains=()) -> bool:
    """A generic company address (no person in it): every part of the name before @ is a generic / office-holder
    word or a number (info@, directors@, company.secretary@, rtm@), or the block's own name as its domain spells it
    (archercourt@archercourt.co.uk). A first name, a surname or a flat number is a person: False."""
    import re as _re
    from .rules import GENERIC_LOCAL
    local, _, dom = str(email or "").lower().partition("@")
    if not local or not dom:
        return False
    stems = {d.lower().removeprefix("www.").split(".")[0] for d in (set(domains or ()) | {dom}) if d}
    if local in stems or local.replace("-", "").replace(".", "").replace("_", "") in stems:
        return True
    toks = [t for t in _re.split(r"[._+-]", local) if t]
    return bool(toks) and all(t in GENERIC_LOCAL or t in ROLE_LOCAL or t.isdigit() or t in stems for t in toks)


def contact_ok(ctx, c) -> bool:
    """For a block firm: a generic company address on the firm's own website domain only - never a free-mail one,
    never a named person's (role_address). Other firms: True."""
    try:
        fid = c["firm_id"]
    except (KeyError, IndexError, TypeError):
        return True
    try:
        f = ctx.db.one("SELECT source, domain FROM firms WHERE id=?", (fid,))
    except Exception:                                  # noqa: BLE001 - a stub database: not a block firm
        return True
    if f is None or (f["source"] or "") != SOURCE:
        return True
    from .rules import FREEMAIL
    email = str(c["email"] or "").lower()
    dom = email.rsplit("@", 1)[-1].strip(".")
    fdom = (f["domain"] or "").lower().removeprefix("www.")
    if not dom or dom in FREEMAIL or not fdom:
        return False
    return (dom == fdom or dom.endswith("." + fdom)) and role_address(email, {fdom})
