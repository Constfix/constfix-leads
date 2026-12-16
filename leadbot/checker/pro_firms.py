"""Law, accountancy and company-secretarial firms are never block managers (lead 16 Dec, research R3 round 7).

Live 16 Dec: #3305 'Arcadia Law Ltd' sat in tomorrow's first 40 as a block / estate manager (client_fit +2), because
the checker's AI typed it 'managing agent' and its own site's text about residents' management companies read as
'manages ~9 blocks/developments'. Solicitors, accountants and company-secretarial / registered-office firms act FOR
block companies (registered office, company secretary, lease work); they don't manage the blocks or order the repairs
(same as D S Burge: registered office for RMCs, not their managing agent).

pro_reason(name, firm_type, sics) says why a firm is one of them, or None. Callers drop only the block-manager credit
- client_fit's +2 and its big-group point from block counts, the checker's block-manager boost, the block count that
moves a firm to the big-manager email lane, the 'blocks you manage' wording choice and the Companies House block line.
The firm keeps everything else (its fit from its age, SIC 68320, repair portal, redress scheme ...).

  - law / accountancy words in the firm's name: solicitors, lawyers, barristers, accountants, bookkeeping, auditors -
    always; 'law', 'legal', 'conveyancing', 'notary' unless the name also names a managing / letting business ('...
    Estate Management', 'Lettings'). The same words in its type (the checker AI's guess) only when the name has no
    property / management word.
  - company-secretarial / registered-office words (company secretarial, registrars, company formations, registered
    office, virtual office, company services) in its name, unless the name has a property / management word (block
    managers often offer company-secretarial services to RMCs); in its type, unless the name or the type has one
  - Companies House SIC 69101 / 69102 / 69109 (legal), 69201 / 69202 / 69203 (accounting, bookkeeping, tax), or 82990
    (other business support) together with a company-secretarial / registered-office word and no property SIC (68xxx)
A registered-office or secretarial mention on a block manager's own site is NOT used: real block managers often act as
their RMCs' registered office.
"""
from __future__ import annotations

import json
import re

LAW_ALWAYS = re.compile(r"(?i)\b(?:solicitors?|lawyers?|barristers?|attorneys?|accountan\w*|accounting|bookkeep\w*|"
                        r"auditors?|chartered\s+accountants?|tax\s+(?:advis\w*|consult\w*|accountants?))\b")
LAW_WORD = re.compile(r"(?i)\b(?:law|legal|conveyanc\w*|notar(?:y|ies))\b")
SECRETARIAL = re.compile(r"(?i)\b(?:company\s+secretar\w*|secretarial|co-?sec|registrars?|(?:company\s+)?formations?|"
                         r"registered\s+office(?:\s+(?:address|services?|provider))?|virtual\s+office|"
                         r"company\s+services)\b")
MANAGER_WORD = re.compile(r"(?i)\b(?:manag\w*|estates|lettings?|letting\s+agents?|blocks?|surveyors?)\b")
PROPERTY_WORD = re.compile(r"(?i)\b(?:propert\w*|estates?|manag\w*|lettings?|blocks?|residential|homes|housing|"
                           r"surveyors?|leasehold)\b")
PRO_SICS = frozenset({"69101", "69102", "69109", "69201", "69202", "69203"})
SUPPORT_SIC = "82990"


def _sic_set(sics) -> set[str]:
    if not sics:
        return set()
    if isinstance(sics, str):
        sics = re.findall(r"\d{5}", sics)
    return {str(s).strip()[:5] for s in sics if s}


def pro_reason(name: str | None, firm_type: str | None = None, sics=()) -> str | None:
    """Why this firm is a law / accountancy / company-secretarial firm (no block-manager credit), or None."""
    nm, ft = (name or "").strip(), (firm_type or "").strip()
    texts = [t for t in (nm, ft) if t]
    # the type is the checker AI's guess (it typed Arcadia Law 'managing agent', and some '... Estate Management Ltd'
    # 'probate solicitor'): a law word in the type counts only when the name has no property / management word
    for t in (nm, ft if not PROPERTY_WORD.search(nm) else ""):
        if LAW_ALWAYS.search(t):
            return "law / accountancy firm"
        if LAW_WORD.search(t) and not MANAGER_WORD.search(t):
            return "law firm"
    if not PROPERTY_WORD.search(nm) and (SECRETARIAL.search(nm) or (SECRETARIAL.search(ft) and
                                                                   not PROPERTY_WORD.search(ft))):
        return "company-secretarial / registered-office firm"       # the AI's 'managing agent' type can't save it
    codes = _sic_set(sics)
    if codes & PRO_SICS:
        return f"SIC {sorted(codes & PRO_SICS)[0]} (legal / accounting)"
    if SUPPORT_SIC in codes and not any(c.startswith("68") for c in codes) and \
            any(SECRETARIAL.search(t) for t in texts):
        return "SIC 82990 company-secretarial / registered-office firm"
    return None


def _col(firm, key):
    try:
        return firm[key]
    except (KeyError, IndexError, TypeError):
        return None


def sics_of(db, firm) -> list[str]:
    """The firm's SIC codes we hold: our Companies House register table and the company profile the checker read
    (its latest 'verified' event, activity.ch.sic). No fetch."""
    out: list[str] = []
    no = (str(_col(firm, "company_no") or "")).strip().upper()
    if no:
        try:
            r = db.one("SELECT sic FROM ch_bulk WHERE company_no=?", (no,))
            if r and r["sic"]:
                out.append(str(r["sic"]))
        except Exception:          # noqa: BLE001 - no ch_bulk table (tests, fresh install)
            pass
    fid = _col(firm, "id")
    if fid:
        try:
            r = db.one("SELECT data FROM events WHERE firm_id=? AND type='verified' ORDER BY id DESC LIMIT 1", (fid,))
            ch = ((json.loads(r["data"] or "{}").get("activity") or {}).get("ch") or {}) if r else {}
            out += [str(s) for s in (ch.get("sic") or []) if s] if isinstance(ch, dict) else []
        except (ValueError, TypeError, AttributeError):
            pass
        except Exception:          # noqa: BLE001 - no events table
            pass
    return out


def firm_reason(db, firm) -> str | None:
    """pro_reason() for a firms row (name, firm_type, company number, stored SIC codes)."""
    if firm is None:
        return None
    name, ftype = _col(firm, "name"), _col(firm, "firm_type")
    why = pro_reason(name, ftype)
    if why or db is None:
        return why
    return pro_reason(name, ftype, sics_of(db, firm))
