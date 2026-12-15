"""'Weird lead' rules (agent 6, Ray 16 Dec 02:18: "some of these leads look weird to me").

Audit of 150 live verified / contacted firms (15 Dec 21:57-22:39 UK, diag 20261216-a6-weird1) found firms the segment
words let through because of who they SERVE, not what they ARE:
  - fire-protection / fire-stopping installers labelled 'housing association' (IRONCLAD FIRE PROTECTION: same work as
    us), fire-alarm / sprinkler installers labelled 'care home' (DATUM FIRE SYSTEMS);
  - water-hygiene / Legionella firms labelled 'care home' or 'property management firm' (P & W WATER HYGIENE,
    LEGIONELLA CONTROL INTERNATIONAL): they find remedial work, so they are finders, not managers;
  - landlord compliance / safety-certificate firms labelled 'housing association' / 'letting agent' (PHOENIX
    COMPLIANCY MANAGEMENT, GCS COMPLIANCE, ENSURE SAFETY & COMPLIANCE, ADDITION COMPLIANCE): finders too;
  - health-and-safety consultancies labelled 'housing association' (BERKSHIRE SAFETY CONSULTANTS): finders;
  - supported-living / housing providers labelled 'housing association' with no sign they are one: relabelled
    'supported / social housing provider' (they do manage homes, so they stay leads);
  - first-aid / CPR / defibrillator trainers (CARDIAC SAFETY CONSULTANTS, labelled 'EPC assessor'): not a lead;
  - home-care (domiciliary) agencies labelled 'care home' (CITY CARERS): they run no buildings;
  - financial advisers labelled 'probate solicitor' (ECARG FINANCIAL SOLUTIONS): not a lead.
Rules look at the firm's NAME and its home page title / meta / h1 (site.strong) - what the firm says it is.

judge() -> (action, reason, segment, firm_type): action 'reject' | 'relabel' | None.
Switch: fixflags.ON["oddities"].
"""
from __future__ import annotations

import re

from . import fixflags

_MANAGES = re.compile(r"(?i)\b(?:letting agents?|lettings|estate agents?|property management|block management|"
                      r"managing agents?|estate management|housing associations?|care homes?|nursing homes?)\b")
_ASSESSOR = re.compile(r"(?i)fire risk assess|fire safety (?:consult|assess|survey|advis)|fire engineer(?:ing|s)? "
                       r"(?:consult|design|advis)|fire (?:safety )?consultan")

# (key, where: 'name' = the firm's name only | 'both' = name + home title/meta/h1, pattern, unless (on the same text),
#  action, reason / (segment, firm_type)). 'both' rules never fire when the headline also says it manages property.
RULES: list[tuple[str, str, re.Pattern, re.Pattern | None, str, object]] = [
    ("trainer", "both", re.compile(r"(?i)\b(?:first aid|cpr\b|defibrillat\w*|aed\b|cardiac|resuscitation|"
                                   r"(?:safety|fire marshal|fire warden|first aid|health (?:and|&) safety) training|"
                                   r"training (?:provider|courses?|centre|academy))"),
     None, "reject", "first-aid / safety training provider (doesn't hire repair contractors)"),
    ("home_care", "both", re.compile(r"(?i)\b(?:home ?care|domiciliary|care at home|live-in care|carers\b|"
                                     r"care agency|care workers?|homecare)"),
     re.compile(r"(?i)\b(?:care homes?|nursing homes?|residential care|care village|extra care housing)\b"),
     "reject", "home-care agency (visits people at home, runs no buildings)"),
    ("fire_installer", "both", re.compile(r"(?i)\b(?:fire protection|fire stopping|firestopping|passive fire|"
                                          r"fire door (?:install|fitt)\w*|intumescent)"),
     _ASSESSOR, "reject", "fire-protection installer: does the same work as us (competitor)"),
    ("fire_systems", "both", re.compile(r"(?i)\b(?:fire (?:alarms?|systems|detection)|sprinklers?|"
                                        r"fire suppression|(?:security|cctv|alarm) (?:systems|installers?)|"
                                        r"emergency lighting install\w*)"),
     _ASSESSOR, "reject", "fire-alarm / sprinkler / security installer: another trade, not a lead"),
    ("finance", "name", re.compile(r"(?i)\b(?:financial (?:solutions|planning|advice|advisers?|advisors?|services)|"
                                   r"wealth management|chartered accountants?|accountancy|bookkeeping|tax advis\w*)"),
     None, "reject", "financial adviser / accountant (not a firm that hires repair contractors)"),
    ("water_hygiene", "name", re.compile(r"(?i)\b(?:water hygiene|legionella|water treatment|water risk)"),
     None, "relabel", ("finders", "water hygiene / Legionella assessor")),
    ("hs_consultant", "name", re.compile(r"(?i)\b(?:safety consult\w*|health (?:and|&) safety)"),
     None, "relabel", ("finders", "health and safety consultant")),
    ("compliance", "name", re.compile(r"(?i)\b(?:compliance|compliancy|safety certificates?|landlord certificates?)"),
     None, "relabel", ("finders", "landlord compliance / safety-certificate firm")),
]


def enabled() -> bool:
    return bool(fixflags.ON.get("oddities", True))


def judge(name: str | None, strong: str | None, segment: str | None, firm_type: str | None) \
        -> tuple[str | None, str | None, str | None, str | None]:
    """What the firm IS by its own name / headline: (action, reason, segment, firm_type). action None = no change."""
    if not enabled():
        return None, None, segment, firm_type
    both = f"{name or ''} | {strong or ''}"
    for key, where, pat, unless, action, what in RULES:
        # The firm's NAME decides on its own (DATUM FIRE SYSTEMS is an installer even if its headline says it works
        # for block managers); a match in the headline only counts when the headline doesn't also say the firm
        # lets / manages property itself.
        if pat.search(name or "") and not (unless is not None and unless.search(name or "")) \
                and not _MANAGES.search(name or ""):
            pass
        elif where == "both" and pat.search(strong or "") and not (unless is not None and unless.search(both)) \
                and not _MANAGES.search(strong or ""):
            pass
        else:
            continue
        if action == "reject":
            return "reject", str(what), segment, firm_type
        seg, ft = what                                          # relabel
        if key in ("compliance", "hs_consultant") and segment == "finders" and firm_type and \
                firm_type != "housing association":
            return None, None, segment, firm_type                   # already a finder type (EICR, EPC, H&S ...)
        if (seg, ft) != (segment, firm_type):
            return "relabel", f"{firm_type or segment} -> {ft}", seg, ft
        return None, None, segment, firm_type
    if firm_type == "housing association" and not _HA_PROOF.search(both):
        return "relabel", "housing association -> housing provider (no sign it is a registered housing association)", \
            segment, "supported / social housing provider"
    return None, None, segment, firm_type


_HA_PROOF = re.compile(r"(?i)housing association|housing trust|housing society|housing co-?op|registered provider|"
                       r"regulator of social housing|registered social landlord|almshouse|homes trust")
