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


# Review A1 (16 Dec; Ray's rule: never directors' or private persons' emails): a residents' block company's directors,
# chair, secretary, treasurer, board and committee ARE residents - private persons - so directors@ / chair@ /
# secretary@ / board@ / committee@ / rtm@ / a flat number (12@) reach residents' own inboxes. Only the company's own
# office mailboxes count, and the block's own name as its domain spells it (archercourt@archercourt.co.uk).
BLOCK_OK_LOCAL = {"info", "enquiries", "enquiry", "office", "contact", "contactus", "hello"}


def role_address(email: str | None, domains=()) -> bool:
    """A block company's own office mailbox: info@, enquiries@ / enquiry@, office@, contact@, hello@, or the block's
    own name as its domain spells it. Never an office-holder's (directors@, chair@, secretary@, board@, treasurer@,
    committee@, rtm@), a number / flat (12@, flat12@) or a person's name."""
    local, _, dom = str(email or "").lower().partition("@")
    if not local or not dom:
        return False
    stems = {d.lower().removeprefix("www.").split(".")[0] for d in (set(domains or ()) | {dom}) if d}
    flat = local.replace("-", "").replace(".", "").replace("_", "")
    return local in BLOCK_OK_LOCAL or flat in BLOCK_OK_LOCAL or local in stems or flat in stems


def recheck_contacts(ctx, apply: bool = True) -> list[dict]:
    """Stored contacts of residents' / RTM block firms (is_block_company) that the rule above refuses (live: #4039
    Plymouth Wharf, directors@) -> verify_status 'bad' (kept, never deleted; contact_sendable refuses them anyway),
    event block_contacts_marked. Nightly in job hygiene; read-only with apply=False."""
    rows = ctx.db.all("SELECT c.id, c.firm_id, c.email, f.domain, f.source, f.firm_type, f.company_no FROM contacts c "
                      "JOIN firms f ON f.id=c.firm_id WHERE c.dead=0 AND COALESCE(c.verify_status,'') NOT IN "
                      "('bad','invalid')")
    blocks_seen: dict[int, bool] = {}
    out = []
    for r in rows:
        if r["firm_id"] not in blocks_seen:
            blocks_seen[r["firm_id"]] = is_block_company(ctx.db, r)
        if blocks_seen[r["firm_id"]] and not role_address(r["email"], {(r["domain"] or "").lower().removeprefix("www.")}):
            out.append({"id": r["id"], "firm_id": r["firm_id"], "email": r["email"]})
    if apply and out:
        for x in out:
            ctx.db.execute("UPDATE contacts SET verify_status='bad', verified_at=datetime('now') WHERE id=?", (x["id"],))
        ctx.db.log_event("block_contacts_marked", source="checker",
                         data={"n": len(out), "why": "a residents' block's office-holder / person address",
                               "items": out[:40]})
    return out


# Lead 16 Dec (live #1758 ST PAUL'S COURT LIMITED, a resident-owned estate company found through Companies House): the
# block-address rule is for every residents' / RTM block company, whatever source found it - its own type words, or
# its company's register row under SIC 98000 (residents' property management).
BLOCK_FIRM_TYPE = re.compile(r"(?i)resident-owned|residents?'? (?:management|association|company|owned)|"
                             r"\brtm\b|right to manage|self-managed block|rmc-style|\brmc\b")


def is_block_company(db, f) -> bool:
    """A residents' / RTM block company (its directors are residents): source rmc_self, a firm type that says so, or
    its own company registered under SIC 98000."""
    keys = f.keys() if hasattr(f, "keys") else ()
    if (f["source"] if "source" in keys else "") == SOURCE:
        return True
    if BLOCK_FIRM_TYPE.search(str(f["firm_type"] if "firm_type" in keys else "") or ""):
        return True
    no = f["company_no"] if "company_no" in keys else None
    if no:
        try:
            from ..finder.store import norm_company_no
            n = norm_company_no(no)
            if n and db.one("SELECT 1 FROM ch_bulk WHERE company_no=? AND sic='98000'", (n,)):
                return True
        except Exception:                              # noqa: BLE001 - no register table: the other signs decide
            pass
    return False


def contact_ok(ctx, c) -> bool:
    """For a block firm: a generic company address on the firm's own website domain only - never a free-mail one,
    never a named person's (role_address). Other firms: True."""
    try:
        fid = c["firm_id"]
    except (KeyError, IndexError, TypeError):
        return True
    try:
        f = ctx.db.one("SELECT source, domain, firm_type, company_no FROM firms WHERE id=?", (fid,))
    except Exception as e:                             # noqa: BLE001
        # review A8: only a stub database (no firms table) counts as 'not a block firm'; any other error ('database
        # is locked' with six forms workers) fails closed - the address is not used this time
        return "no such table" in str(e).lower()
    if f is None or not is_block_company(ctx.db, f):
        return True
    from .rules import FREEMAIL
    email = str(c["email"] or "").lower()
    dom = email.rsplit("@", 1)[-1].strip(".")
    fdom = (f["domain"] or "").lower().removeprefix("www.")
    if not dom or dom in FREEMAIL or not fdom:
        return False
    return (dom == fdom or dom.endswith("." + fdom)) and role_address(email, {fdom})
