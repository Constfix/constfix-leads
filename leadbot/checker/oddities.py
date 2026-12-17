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
# BUG1: who a firm SERVES isn't what it IS ('end of tenancy cleaning for letting agents and landlords')
_SERVES = re.compile(r"(?i)\b(?:for|to|with|serving|trusted by|working with)\s+(?:[\w&,'-]+\s+){0,4}?(?:letting agents?|"
                     r"estate agents?|landlords?|property managers?|managing agents?|block managers?|housing associations?|"
                     r"care homes?|nursing homes?)\b(?:\s*(?:,|and|&)\s*(?:letting agents?|estate agents?|landlords?|"
                     r"property managers?|managing agents?|tenants?|homeowners?))*")


def _manages(text: str | None) -> bool:
    return bool(_MANAGES.search(_SERVES.sub(" ", text or "")))


_ASSESSOR = re.compile(r"(?i)fire risk assess|fire safety (?:consult|assess|survey|advis)|fire engineer(?:ing|s)? "
                       r"(?:consult|design|advis)|fire (?:safety )?consultan")

# (key, where: 'name' = the firm's name only | 'both' = name + home title/meta/h1, pattern, unless (on the same text),
#  action, reason / (segment, firm_type)). 'both' rules never fire when the headline also says it manages property.
# ENH2 hotfix 16 Dec (re-judge v2 dry run on live pages): the media / bank / software rules dropped KINGS HILL
# MANAGEMENT (an estate manager: 'Latest news' on its home page), BESMOVE / thepropertyai.co.uk (manages ~200 blocks)
# and H&R INTERNATIONAL (SIC 68320). These three rules now never fire when the firm's name or headline has ANY
# property / homes word, and 'latest news' / 'proptech' / 'property technology' no longer count.
PROPERTY_WORDS = re.compile(r"(?i)\b(?:propert(?:y|ies)|estates?|lettings?|letting|lets\b|block|blocks|management|"
                            r"managing|landlords?|tenants?|homes?|housing|residential|residents?|leasehold|freehold|"
                            r"rentals?|rent\b|apartments?|flats?|real estate|realty|developments?)\b")

# TRADES1 17 Dec: a trade contractor's name. 'electric' may sit inside a word (Primelectrics, Sparkelectric).
TRADE_NAME = re.compile(r"(?i)electric|\b(?:plumb(?:ing|ers?)|roof(?:ing|ers?)|builders?|building (?:contractors?|"
                        r"services|works)|construction|decorat(?:ing|ors?)|locksmiths?|handyman|handymen|heating|"
                        r"gas (?:services|engineers?|safe)|carpent(?:ry|ers?)|joinery|joiners?|glazing|glaziers?|"
                        r"plastering|plasterers?|scaffold\w*|drainage|drain (?:services|clearance)|maintenance|"
                        r"installations?|refurbishments?|renovations?|kitchens|bathrooms|flooring|tiling|"
                        r"cleaning|cleaners|air ?con(?:ditioning)?|hvac|ventilation|fencing|landscaping|gardening|"
                        r"groundworks?|brickwork|paving|damp ?proofing)\b")
# a name or headline that also says the firm lets / manages property keeps it (Electric Avenue Lettings, Estate
# Maintenance & Management Ltd, 'block management and maintenance')
TRADE_KEEP = re.compile(r"(?i)\b(?:lettings?|letting agents?|estate agents?|estates?|property management|"
                        r"block (?:management|managers?)|managing agents?|management|managers?|leasehold|freehold|"
                        r"rentals?|realty|real estate|housing|residential lettings|lets\b)")
# finders / sellers keep trade-like names (EICR testing, damp surveys ...): the trade rule never judges them
TRADE_SKIP_SEGMENTS = {"finders", "sellers", "subcontract_partner"}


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
    # BUG1 (16 Dec, firms that got our form but are no property business at all - live: #469 NATIONWIDE VEHICLE
    # CLAIMS 'insurance broker' (the word 'insurers'), #595 ROBTEE SERVICES and #253 TABLE RENT cleaning companies
    # 'letting agent' / 'property management firm' (they clean FOR letting agents), #442 SHIPLEY BRIDGE RENTALS a used-
    # car garage, #2352 FULLCIRCLE CLAIMS a Lloyd's-market insurance consultancy). Judged on the firm's own name and
    # headline; a headline that also says it lets / manages property keeps it.
    ("cleaning", "both", re.compile(r"(?i)\b(?:cleaning (?:services?|company|companies|contractors?|specialists?|solutions)|"
                                    r"(?:commercial|office|domestic|contract|end of tenancy|carpet|window|oven) clean\w*|"
                                    r"deep clean\w*|cleaners\b|janitorial)"),
     re.compile(r"(?i)airbnb|short[- ]?lets?|serviced (?:accommodation|apartments)|holiday lets?|co-?host|guests?\b"),
     "reject", "cleaning company: another trade, not a firm that hires repair contractors"),
    ("vehicle_claims", "both", re.compile(r"(?i)\b(?:(?:vehicle|motor|car|van|road traffic|rta)\s+(?:accident\s+)?claims?|"
                                          r"accident (?:claims?|management)|personal injury|whiplash|credit hire|"
                                          r"(?:motor|car|van|taxi|fleet|travel|pet|life|health|medical|dental|marine|"
                                          r"aviation|cargo|cyber) insurance|lloyd'?s (?:of london )?(?:insurance )?market)"),
     re.compile(r"(?i)\b(?:propert(?:y|ies)|buildings?|home insurance|household|escape of water|subsidence|flood|"
                r"fire damage|loss adjust\w*|loss assess\w*)"),
     "reject", "vehicle / injury / non-property insurance firm: doesn't hire property repair contractors"),
    ("motor_trade", "both", re.compile(r"(?i)\b(?:used cars?|car sales|car dealer\w*|car supermarket|motor (?:trade|sales|"
                                       r"dealers?|group)|vehicle (?:sales|hire|leasing)|car (?:hire|rental|leasing)|"
                                       r"van (?:hire|rental|sales)|mot (?:tests?|testing|centre)|car finance|car wash|valeting)"),
     None, "reject", "motor trade (cars / garages): not a lead"),
    ("removals", "both", re.compile(r"(?i)\b(?:removals?\b|removal (?:company|firm|services?)|man (?:and|&|with a) van|"
                                    r"moving company|movers\b)"),
     re.compile(r"(?i)house clearance|property clearance|asbestos|mould|damp|graffiti|waste|rubbish|knotweed|pest"),
     "reject", "removals firm: another trade, not a lead"),
    ("recruitment", "both", re.compile(r"(?i)\b(?:recruitment|recruiters?\b|recruiting agency|staffing (?:agency|solutions)|"
                                       r"employment agency|headhunt\w*|talent (?:acquisition|agency))"),
     None, "reject", "recruitment agency: not a lead"),
    ("retail", "both", re.compile(r"(?i)\b(?:online (?:shop|store)|shopping basket|add to (?:basket|cart)|free p\s?&\s?p|"
                                  r"best brands at|shop now\b)"),
     None, "reject", "shop selling goods: not a lead"),
    # ENH2 (16 Dec, email-lane sweep: features@standard.co.uk - the Evening Standard, verified as an 'insurance
    # broker'): newspapers / publishers / broadcasters, banks and building societies, software / web / marketing firms
    # are no property business. Same name + headline test; a headline that also says it lets / manages property keeps it.
    ("media", "both", re.compile(r"(?i)\b(?:newspapers?\b|breaking news|"
                                 r"news(?:,|\s+&|\s+and)\s+(?:sport|business|politics|entertainment|showbiz|opinion|weather)|"
                                 r"publishers? of|broadcast(?:er|ing)\b|radio station|tv channel)"),
     PROPERTY_WORDS, "reject", "newspaper / publisher / broadcaster: not a property business"),
    ("bank", "both", re.compile(r"(?i)(?:\b(?:bank|banking group|building society)\s*(?:plc|ltd|limited|uk|group)?\s*$|"
                                r"\b(?:retail|private|investment|challenger) bank(?:ing)?\b|\bbuilding society\b|"
                                r"\b(?:current accounts?|savings accounts?|personal loans?) (?:and|&|,))"),
     PROPERTY_WORDS, "reject", "bank / building society: not a firm that hires repair contractors"),
    ("software", "both", re.compile(r"(?i)\b(?:software|saas|crm (?:for|software|system)|app developers?|"
                                    r"web (?:design|development) (?:agency|company|studio)|"
                                    r"digital (?:marketing )?agency|marketing agency|seo agency|"
                                    r"it (?:services|support|solutions) (?:company|provider))"),
     PROPERTY_WORDS, "reject", "software / web / marketing company: not a firm that hires repair contractors"),
    # ENH-A 17 Dec (live: H&T EXPERTS LIMITED, SIC 68320, labelled 'housing association', got our form 15 Dec - a
    # security firm): manned guarding / security officers / door supervisors / keyholding firms work FOR buildings,
    # they don't run them. A headline that also says it lets / manages property keeps the firm (judge()).
    ("security", "both", re.compile(r"(?i)\b(?:security (?:services?|guards?|guarding|officers?|company|companies|"
                                    r"solutions|personnel|staff|patrols?|firm|agency|provider|experts?|specialists?)|"
                                    r"manned guarding|door supervisors?|key ?holding|alarm response|close protection|"
                                    r"event stewarding|stewarding services|mobile patrols?|static guarding|"
                                    r"site security|sia[- ]licensed|sia[- ]approved)"),
     None, "reject", "security / guarding firm: works for buildings, doesn't hire repair contractors"),
    # live 16 Dec: 'Spycon Security Ltd' verified as a 'fire risk assessor': a firm whose NAME's trade word is security
    ("security_name", "name", re.compile(r"(?i)\bsecurity\s*(?:\(uk\)\s*)?(?:ltd|limited|llp|plc|uk|group)?\.?\s*$"),
     re.compile(r"(?i)\b(?:fire risk|fire safety|fire engineer\w*|cyber)\b"),
     "reject", "security / guarding firm: works for buildings, doesn't hire repair contractors"),
    # OPEN DECISION (Ray), built OFF (fixflags 'drop_surveyors'): residential / building surveyors (home-buyer reports,
    # RICS Level 2 / 3, party wall) are 'finders' in the lead plan; live 16 Dec several answered 'no thanks'. Damp,
    # asbestos, drainage and fire surveyors are not touched by this rule.
    ("surveyor", "both", re.compile(r"(?i)\b(?:chartered (?:building )?surveyors?|building surveyors?|building surveying|"
                                    r"(?:home ?buyer|homebuyer|building|structural|residential|level [23]|rics level [23])"
                                    r" surveys?|party wall surveyors?|surveying (?:services|practice|firm|ltd|limited)|"
                                    r"surveyors\s*(?:ltd|limited|llp)?\s*$)"),
     re.compile(r"(?i)\b(?:damp|asbestos|drain\w*|fire|leak|mould|condition survey for (?:block|freehold))"),
     "reject", "building / home-buyer surveyor (Ray's decision: not a lead)"),
    # TRADES1 17 Dec (live: Primelectrics Limited, claude_ws, verified as a 'managing agent' and 16th-ish in the 17 Dec
    # cold-email order; The Specialist Electrical Group, BTU (Installation & Maintenance), ICE Cleaning): a trade
    # contractor's NAME (electrician, plumber, builder, roofer, decorator, locksmith, heating / gas, joinery, glazing,
    # maintenance / installation firm ...) means a competitor, not a lead - whatever its site says it does FOR letting
    # agents. Judged by name only; never for finders / sellers (EICR testers, damp / asbestos surveyors are finders), and
    # the firm is kept when its name or headline also says it lets / manages property (judge(): TRADE_KEEP). Switch
    # fixflags 'trade_names' (ON). The contractor lane (subcontract) is a separate decision, OFF.
    ("trade", "name", TRADE_NAME, None, "reject", "trade contractor (competitor): not a lead"),
    ("water_hygiene", "name", re.compile(r"(?i)\b(?:water hygiene|legionella|water treatment|water risk)"),
     None, "relabel", ("finders", "water hygiene / Legionella assessor")),
    ("hs_consultant", "name", re.compile(r"(?i)\b(?:safety consult\w*|health (?:and|&) safety)"),
     None, "relabel", ("finders", "health and safety consultant")),
    ("compliance", "name", re.compile(r"(?i)\b(?:compliance|compliancy|safety certificates?|landlord certificates?)"),
     None, "relabel", ("finders", "landlord compliance / safety-certificate firm")),
]


# rules with a switch of their own (fixflags.ON): 'security' ON, 'surveyor' OFF until Ray decides
SWITCHED = {"security": "security_firms", "security_name": "security_firms", "surveyor": "drop_surveyors",
            "trade": "trade_names"}
SWITCH_DEFAULTS = {"security_firms": True, "drop_surveyors": False, "trade_names": True}


def trade_name(name: str | None, segment: str | None = None) -> str | None:
    """TRADES1: the firm's NAME alone says trade contractor (no lets / manages word in it; not a finder / seller) ->
    the trade word, else None. Used at send time (checker.gate) before the re-judge has read the firm's headline."""
    if not enabled() or not fixflags.ON.get("trade_names", True) or (segment or "") in TRADE_SKIP_SEGMENTS:
        return None
    m = TRADE_NAME.search(name or "")
    if not m or TRADE_KEEP.search(_SERVES.sub(" ", name or "")) or _manages(name):
        return None
    return m.group(0).lower()


def enabled() -> bool:
    return bool(fixflags.ON.get("oddities", True))


# BUG1 (live #413 G PEERS PROPERTY / GP Properties: 'Where we buy: Dublin, Kildare', '3a Iona Crescent, Dublin 9,
# D09 HR90'; its one UK postcode, W1S 1HN, made it look like a London firm): a firm whose business is abroad is outside
# our area even with a UK registered office on its site.
_EIRCODE = r"[ACDEFHKNPRTVWXY]\d{2}\s?[ACDEFHKNPRTVWXY0-9]{4}"
ABROAD_ADDR = re.compile(r"(?i)\b(?:dublin(?:\s+\d{1,2})?|co\.?\s+(?:dublin|cork|kildare|meath|wicklow|galway|limerick|"
                         r"louth|wexford|kerry)|ireland)\b[^.\n|]{0,40}?\b" + _EIRCODE + r"\b|\b" + _EIRCODE +
                         r"\b[^.\n|]{0,25}\b(?:ireland|éire)\b")
ABROAD_HEAD = re.compile(r"(?i)\b(?:in|across|throughout|around|serving|based in)\s+(?:dublin|the republic of ireland|"
                         r"ireland|marbella|the costa del sol|costa del sol|spain|portugal|the algarve|france|dubai|"
                         r"the uae|cyprus|turkey|italy|greece|florida)\b")
UK_HEAD = re.compile(r"(?i)\b(?:london|uk|u\.k\.|united kingdom|england|britain|british|surrey|kent|essex|middlesex|"
                     r"hertfordshire|herts|berkshire|buckinghamshire|bucks|sussex|bedfordshire|oxfordshire|cambridgeshire)\b")


def abroad(strong: str | None, text: str | None, postcodes=()) -> str | None:
    """Why this firm works abroad (outside our area), or None. Its headline names a place abroad and no UK one; or
    its pages give an Irish address while it shows at most one UK postcode (a registered office)."""
    if not enabled() or UK_HEAD.search(strong or ""):
        return None
    m = ABROAD_HEAD.search(strong or "")
    if m:
        return f"works abroad ('{' '.join(m.group(0).split())[:40]}'): outside our area"
    uk = {re.sub(r"\s+", "", str(p).upper()) for p in postcodes or () if p}
    m = ABROAD_ADDR.search(text or "")
    if m and len(uk) <= 1:
        return f"based abroad ('{' '.join(m.group(0).split())[:40]}'): its only UK address is a registered office"
    return None


def judge(name: str | None, strong: str | None, segment: str | None, firm_type: str | None) \
        -> tuple[str | None, str | None, str | None, str | None]:
    """What the firm IS by its own name / headline: (action, reason, segment, firm_type). action None = no change."""
    if not enabled():
        return None, None, segment, firm_type
    both = f"{name or ''} | {strong or ''}"
    for key, where, pat, unless, action, what in RULES:
        if key in SWITCHED and not fixflags.ON.get(SWITCHED[key], SWITCH_DEFAULTS.get(SWITCHED[key], True)):
            continue                                            # a rule with its own switch, turned off
        if key == "trade" and ((segment or "") in TRADE_SKIP_SEGMENTS or TRADE_KEEP.search(_SERVES.sub(" ", both))
                               or _manages(strong)):
            continue                                            # TRADES1: a finder / seller, or it lets / manages
        # The firm's NAME decides on its own (DATUM FIRE SYSTEMS is an installer even if its headline says it works
        # for block managers); a match in the headline only counts when the headline doesn't also say the firm
        # lets / manages property itself.
        if pat.search(name or "") and not (unless is not None and unless.search(name or "")) \
                and not _manages(name):
            pass
        elif where == "both" and pat.search(strong or "") and not (unless is not None and unless.search(both)) \
                and not _manages(strong):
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


def report(a) -> str:
    """Read-only (BUG1): firms of one status judged again by these rules on their own pages from the crawl cache - no
    network, no AI, database read-only. Shows what the checker would now drop and why."""
    from ..tools.reject_sample import _setup, build_site, mask
    a.ch, a.ch_max = False, 0
    db, fetcher, _ctx, _places, _segs = _setup(a)
    rows = db.all("SELECT * FROM firms WHERE status=? ORDER BY id DESC LIMIT ?", (a.status, a.limit))
    drop, nocache, out = [], 0, []
    for f in rows:
        try:
            site = build_site(fetcher, f)
        except Exception:                 # noqa: BLE001 - one odd cached page never stops the report
            site = None
        if site is None or not site.pages:
            nocache += 1
            continue
        act, why, _s, _t = judge(f["name"], site.strong, f["segment"], f["firm_type"])
        if act != "reject":
            pcs = list(getattr(site, "postcodes", None) or []) + ([f["postcode"]] if f["postcode"] else [])
            why = abroad(site.strong, site.scan, pcs)
        if (act == "reject" or why) and why:
            drop.append(f"  {mask(f['name'], 50)}  {f['domain']}  [{f['firm_type']}]: {why}")
    out.append(f"{len(rows)} '{a.status}' firms looked at (newest first), {nocache} with no pages in the crawl cache; "
               f"these rules would now drop {len(drop)}:")
    return "\n".join(out + drop)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.oddities",
                                 description="Read-only: what the 'weird lead' rules would drop now (crawl cache, no AI).")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--status", default="verified", choices=("verified", "contacted"))
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--db")
    ap.add_argument("--cache")
    a = ap.parse_args(argv)
    if not a.report:
        ap.error("give --report (this command never changes anything)")
    print(report(a))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
