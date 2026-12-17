"""Deterministic rules: name normalisation + suppression matching, segment fit, area, fact choice, email classes."""
from __future__ import annotations

import re

from ..db import norm_domain
from . import fixflags

# ---------------------------------------------------------------- names
LEGAL_WORDS = {"ltd", "limited", "llp", "plc", "lp", "co", "company", "uk", "the", "cic", "inc"}
GENERIC_WORDS = {"block", "blocks", "management", "managing", "property", "properties", "estate", "estates", "agent",
                 "agents", "group", "housing", "association", "residential", "services", "london", "office",
                 "lettings", "letting", "and", "of", "homes", "home", "partners", "op", "brand"}


COOP_RE = re.compile(r"\bco[\s\-]?op(?:erative)?s?\b")


def norm_name(name: str | None) -> str:
    n = (name or "").lower().replace("&", " and ").replace("'", "").replace("’", "")
    # IMP6: 'Co-operative' / 'Cooperative' / 'Co-op' are one word (Companies House writes CO-OPERATIVE, sites often
    # 'Cooperative': with 'co' a legal word the two never matched, so no housing co-op passed the name check)
    n = COOP_RE.sub("cooperative", n)
    n = re.sub(r"[^a-z0-9]+", " ", n)
    return " ".join(t for t in n.split() if t not in LEGAL_WORDS)


def name_variants(name: str) -> list[str]:
    """'Neon Property Services Ltd (Neon Properties London)' -> ['neon property services', 'neon properties london'].
    A bracketed part made only of generic words ('(block management)', '(London office)') is not a name."""
    m = re.match(r"^(.*?)\((.*)\)\s*$", name or "")
    main, extra = (m.group(1), m.group(2)) if m else (name, "")
    out = [norm_name(main)] if norm_name(main) else []
    x = norm_name(extra)
    if x and not set(x.split()) <= GENERIC_WORDS:
        out.append(x)
    return out


# BLOCKB R1 (live 16 Dec: 'LMV Properties' slipped past the never-cold name 'Lmv Property'): the common business words
# in one form, singular. Proper names are never folded ('Crabtrees Garden Centre' is not the client 'Crabtree').
FOLD = {"properties": "property", "estates": "estate", "lettings": "letting", "lets": "let", "homes": "home",
        "managements": "management", "agents": "agent", "blocks": "block", "services": "service",
        "partners": "partner", "associates": "associate", "investments": "investment", "holdings": "holding",
        "developments": "development", "solutions": "solution", "rentals": "rental", "apartments": "apartment",
        "residences": "residence", "surveyors": "surveyor", "consultants": "consultant", "groups": "group",
        "sales": "sale", "assets": "asset", "houses": "house", "flats": "flat", "landlords": "landlord",
        "residentials": "residential", "maintenances": "maintenance", "repairs": "repair"}


def fold_word(w: str) -> str:
    return FOLD.get(w, w)


def fold_name(n: str) -> str:
    """A normalised name (norm_name: lower case, '&' -> 'and', legal words such as Ltd / Limited / LLP gone) with its
    business words folded (FOLD); 'and' is dropped so 'Smith & Sons' and 'Smith Sons' are one name."""
    return " ".join(fold_word(t) for t in (n or "").split() if t != "and")


def matches_name(firm_name: str, listed: str) -> bool:
    """Whole-word, normalised: 'Foxtons Lettings Ltd' matches 'Foxtons'; 'Mayfordsville' does not. BLOCKB R1: also
    with singular / plural folded and '&' / 'and' optional ('LMV Properties' matches 'Lmv Property')."""
    n = norm_name(firm_name)
    hay = f" {n} "
    vs = name_variants(listed)
    if any(f" {v} " in hay for v in vs):
        return True
    fhay = f" {fold_name(n)} "
    return any(fv and f" {fv} " in fhay for fv in (fold_name(v) for v in vs))


def suppressed_name(db, *names: str | None) -> str | None:
    rows = db.all("SELECT value FROM suppression WHERE kind='name' AND cleared IS NULL")
    for n in names:
        if not n:
            continue
        for r in rows:
            if matches_name(n, r["value"]):
                return r["value"]
    for n in names:
        hit = name_spells_excluded_domain(db, n)
        if hit:
            return hit
    return None


def name_spells_excluded_domain(db, name: str | None) -> str | None:
    """BLOCKB 16 Dec (research R2 round 2, safety flag): 'Premier Block Management Ltd' at pbm-property.com was 4th in
    the 17 Dec email order - the exclude list holds its old domain premierblockmanagement.co.uk, not its name. A firm
    whose name, run together without its legal words, IS an excluded domain's name (with or without hyphens) is that
    excluded firm under another domain. -> the excluded domain, or None. Names under 5 letters never match."""
    label = re.sub(r"[^a-z0-9]", "", norm_name(name))
    if len(label) < 5:
        return None
    for r in db.all("SELECT value FROM suppression WHERE kind='domain' AND cleared IS NULL AND "
                    "replace(value, '-', '') LIKE ?", (label + ".%",)):
        if r["value"].split(".", 1)[0].replace("-", "") == label:
            return r["value"]
    return None


def same_firm_name(a: str | None, b: str | None) -> bool:
    va, vb = set(name_variants(a or "")), set(name_variants(b or ""))
    return bool(va & vb)


# ---------------------------------------------------------------- block managers first (IMP1, 16 Dec)
# Ray (02:54): "block managers give the most jobs". A verified block / estate manager (or a managing agent found
# behind RMC/RTM block companies) gets its checker score multiplied, so the forms lane reaches it first.
BLOCK_MANAGER = re.compile(r"(?i)\bblock (?:and estate |& estate )?manag|\bestate manag|\bmanaging agents?\b|"
                           r"\bleasehold manag|\bresidential (?:block |property )?management\b|\bservice charges?\b|"
                           r"\b(?:rtm|rmc)\b|right[- ]to[- ]manage|residents'? management compan")


def block_manager_factor(ctx, segment, firm_type, finder_type, strong, ev=None, name: str | None = None) -> float:
    """tunables segments.<segment>.block_manager_boost (default 1.4 for 'core', 1.0 otherwise) when the firm is a
    block / estate manager by its own site's headline or its type, or was found behind block companies. Never for a
    law / accountancy / company-secretarial firm by its name or type (pro_firms.py; lead 16 Dec, R3 round 7)."""
    if not segment:
        return 1.0
    from .pro_firms import pro_reason
    if pro_reason(name, firm_type):
        return 1.0
    try:
        boost = float((ctx.tunables.get("segments", segment, default={}) or {}).get(
            "block_manager_boost", 1.4 if segment == "core" else 1.0))
    except (TypeError, ValueError):
        boost = 1.0
    behind_blocks = (finder_type or "").startswith("managing agent (")
    if boost != 1.0 and (behind_blocks or BLOCK_MANAGER.search(f"{firm_type or ''} {strong or ''}")):
        if ev is not None:
            ev["block_manager"] = True
        return boost
    return 1.0


# ---------------------------------------------------------------- fact fallback (agent 13, 15 Dec)
def fact_fallback_on(ctx) -> bool:
    """config/limits.yaml contact_rules.fact_fallback: a verified firm with no quotable fact from its own site still
    gets the no-fact wording (no firm-specific sentence; MEMORY facts about ConstFix only). Off if the key is missing."""
    try:
        return bool(ctx.limits.get("contact_rules", "fact_fallback", default=False))
    except Exception:
        return False


def quotes_on(ctx) -> bool:
    """config/limits.yaml contact_rules.firm_quotes (Ray, 16 Dec 01:56: "the quotes we don't really need, waste of
    cost"). Off: no AI or site-sentence quote search in the checker, and every first message / rotation uses the
    no-quote wording. On if the key is missing (old configs)."""
    try:
        return bool(ctx.limits.get("contact_rules", "firm_quotes", default=True))
    except Exception:
        return True


def is_fact_fallback(ctx, firm) -> bool:
    """This firm was verified without a fact (checker: firms.fact_fallback=1) and the fallback is on - or quotes are
    switched off altogether (then every firm gets the no-quote wording)."""
    if not quotes_on(ctx):
        return True
    try:
        marked = "fact_fallback" in firm.keys() and firm["fact_fallback"] == 1
    except (AttributeError, TypeError):
        marked = bool(firm.get("fact_fallback") == 1) if isinstance(firm, dict) else False
    return marked and not (firm["fact_text"] or "").strip() and fact_fallback_on(ctx)


# ---------------------------------------------------------------- domains / phones
def domain_chain(domain: str | None) -> list[str]:
    d = norm_domain(domain) or ""
    parts = d.split(".")
    return [".".join(parts[i:]) for i in range(len(parts) - 1)] if len(parts) >= 2 else []


_PUBLIC_SUFFIX2 = {"co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "net.uk", "me.uk", "sch.uk", "nhs.uk",
                   "police.uk", "com.au", "co.nz", "co.za", "com.cy", "co.il", "com.tr"}


def _label(domain: str | None) -> str:
    """The registrable name's own label, hyphens removed: 'www.austin-rees.co.uk' -> 'austinrees'."""
    from ..finder.store import main_label
    d = norm_domain(domain) or ""
    return main_label(d).replace("-", "") if "." in d else ""


def excluded_label_elsewhere(db, domain: str | None) -> str | None:
    """BLOCKB R3 (live 16 Dec: #1374 austinrees.com and #315 madisonbrook.com, the excluded austinrees.co.uk /
    madisonbrook.co.uk now dead): an excluded domain's name on ANY ending (.com, .co.uk, .london, .uk ...), hyphen /
    www twins included. Labels under 5 letters only match exactly (lsh, kfh, fry, g2 ...). -> the excluded domain."""
    lab = _label(domain)
    if len(lab) < 5:
        return None
    for r in db.all("SELECT value FROM suppression WHERE kind='domain' AND cleared IS NULL AND "
                    "replace(value, '-', '') LIKE ?", (lab + ".%",)):
        if _label(r["value"]) == lab:
            return r["value"]
    return None


def domain_spells_excluded_name(db, domain: str | None) -> str | None:
    """BLOCKB R2 (live 16 Dec: #58 lmvproperty.co.uk, never-cold name 'Lmv Property'): a website whose name, hyphens
    removed, IS an excluded / client name run together (singular or plural). Labels under 5 letters never match.
    -> the excluded name."""
    lab = _label(domain)
    if len(lab) < 5:
        return None
    for r in db.all("SELECT value FROM suppression WHERE kind='name' AND cleared IS NULL"):
        for v in name_variants(r["value"]):
            words = v.split()
            plain = "".join(words)
            no_and = "".join(w for w in words if w != "and")
            folded = fold_name(v).replace(" ", "")
            if lab in (plain, no_and, folded) or lab in _plural_spellings(words):
                return r["value"]
    return None


def _plural_spellings(words: list[str]) -> set[str]:
    """'lmv property' -> {'lmvproperties'}: the name run together with its last business word in the plural."""
    plural = {v: k for k, v in FOLD.items()}
    ws = [w for w in words if w != "and"]
    if ws and fold_word(ws[-1]) in plural:
        return {"".join(ws[:-1]) + plural[fold_word(ws[-1])]}
    return set()


def suppressed_domain(db, *domains: str | None) -> str | None:
    for d in domains:
        for x in domain_chain(d):
            if db.is_suppressed("domain", x):
                return x
    for d in domains:
        hit = excluded_label_elsewhere(db, d) if d else None
        if hit:
            return hit
    for d in domains:
        hit = domain_spells_excluded_name(db, d) if d else None
        if hit:
            return f"{_label(d)} = excluded name '{hit}'"
    # BUG2 (16 Dec pre-flight, coordinator): a twin of an excluded domain is excluded too - with or without hyphens
    # (quick-lettings.co.uk / quicklettings.co.uk); 'www.' is already stripped by norm_domain
    for d in domains:
        for x in [y for y in domain_chain(d) if y not in _PUBLIC_SUFFIX2]:      # never a bare 'co.uk' 
            r = db.one("SELECT value FROM suppression WHERE kind='domain' AND cleared IS NULL AND "
                       "replace(value, '-', '') = ? LIMIT 1",
                       (x.replace("-", ""),))
            if r:
                return r["value"]
    return None


def suppressed_phone(db, phone44: str) -> bool:
    return any(db.one("SELECT 1 FROM suppression WHERE kind='phone' AND value=? AND cleared IS NULL", (v,))
               for v in (phone44, "0" + phone44[2:], "+" + phone44))


# ---------------------------------------------------------------- segments
# 'Restoration' alone is heritage / park / furniture / habitat restoration too (15 Dec live: THE ROYAL PARKS LIMITED
# got a form as a 'restoration firm'). A restoration firm for us restores property after damage: the word must sit
# next to fire / flood / water damage / insurance claims / disaster recovery / mould / make-safe (agent 13).
_DAMAGE = (r"(?:fire|flood(?:s|ing|ed)?|water[- ]damage|escape[- ]of[- ]water|smoke|storm[- ]damage|"
           r"insurance(?:[- ]claims?)?|insurers?|claims?|disaster(?:[- ]recovery)?|mould|mold|make[- ]safe|"
           r"property[- ]damage)")
RESTORATION_RE = (r"\b" + _DAMAGE + r"\b[^.!?\n]{0,40}?\brestor(?:ation|e|ing)\b"
                  r"|\brestoration\b[^.!?\n]{0,60}?\b" + _DAMAGE + r"\b"
                  r"|\b(?:property|building|home)s?\W+disaster recovery\b"
                  r"|\bdisaster recovery\W+(?:\w+\W+){0,3}?(?:propert(?:y|ies)|buildings?|homes?|insurers?|insurance)\b")
SEGMENT_RULES: dict[str, list[tuple[str, str]]] = {
    "core": [(r"block manage", "block manager"), (r"managing agents?", "managing agent"),
             (r"right to manage|\brtm\b|\brmc\b|residents?'? management compan", "RMC/RTM managing agent"),
             (r"letting agents?|lettings", "letting agent that manages property"),
             (r"property management|property managers?|estate management|leasehold management",
              "property management firm"),
             (r"tenant management organi[sz]ation|\btmo\b|\btmc\b|\brmo\b", "TMO"),
             (r"housing co-?op(?:erative)?", "housing co-op"), (r"almshouse", "almshouse"),
             (r"community land trust", "community land trust"), (r"housing association|housing trust", "housing association")],
    "finders": [(r"fire risk assess", "fire risk assessor"),
                (r"\beicrs?\b|electrical (?:installation )?(?:condition|testing)", "EICR testing firm"),
                (r"\bepcs?\b|energy performance certificate", "EPC assessor"),
                (r"leak detection|damp survey", "damp and leak detection firm"),
                (r"cctv drain|drainage cctv|drain(?:age)? survey", "drainage CCTV firm"),
                (r"asbestos survey", "asbestos surveyor"), (r"building surveyor|chartered surveyor", "building surveyor"),
                (r"section 20", "Section 20 project manager")],
    "sellers": [(r"kitchens? (?:showroom|supplier|design|fitter|installer)", "kitchen supplier/installer"),
                (r"bathrooms? (?:showroom|supplier|design|fitter|installer)", "bathroom supplier/installer"),
                (r"flooring|carpet (?:supplier|fitter)", "flooring supplier"),
                (r"doors? (?:supplier|manufacturer|installer)", "door supplier/installer")],
    "operators": [(r"serviced (?:accommodation|apartments)", "serviced accommodation operator"),
                  (r"student accommodation|\bpbsa\b", "PBSA operator"), (r"\bhmos?\b", "HMO manager"),
                  (r"care home|nursing home", "care home"), (r"independent school|prep school|boarding school",
                                                             "independent school")],
    "event_driven": [(r"loss adjust", "loss adjuster"), (r"insurance repair|claims repair", "insurance repair network"),
                     (r"insurance broker", "insurance broker"), (RESTORATION_RE, "restoration firm"),
                     (r"probate", "probate solicitor"), (r"conveyancing", "conveyancing firm"),
                     (r"house clearance|property clearance", "house clearance firm")],
}
# Wordings for config types that had no pattern, or common ways the same type is written (agent 12, 15 Dec:
# 163 'no target segment fit' in 3 h). Same threshold as before: the words must show up enough to score 2.
EXTRA_SEGMENT_RULES: dict[str, list[tuple[str, str]]] = {
    "core": [(r"letting agenc(?:y|ies)|lettings? (?:and|&) (?:property )?management", "letting agent that manages property"),
             (r"estate managers?|residential (?:property )?management|freehold management|service charge management|"
              r"ground rent (?:collection|management)", "property management firm"),
             (r"registered providers? of social housing|registered social landlord|\brsl\b|social housing provider",
              "housing association")],
    "finders": [(r"fire safety (?:consult|survey|assess|engineer)", "fire safety consultant"),
                (r"health (?:and|&) safety consult", "health and safety consultant"),
                (r"damp (?:and|&) mould|mould survey", "damp and mould surveyor"),
                (r"building surveying", "building surveyor")],
    "operators": [(r"co-?living", "co-living operator")],
    "event_driven": [(r"loss assess", "loss assessor"), (r"(?:insurance )?claims management", "insurance claims management firm")],
}
# 16 Dec (353 'no target segment fit' in 6 h). Ray's targets: anyone who hires repair contractors for properties
# they manage or insure. Each wording names what such a firm does; none overlaps an older pattern (no double count
# of one mention) and the score threshold (2) is unchanged.
EXTRA_SEGMENT_RULES2: dict[str, list[tuple[str, str]]] = {
    "core": [(r"\bletting\b(?!\s+agen)(?!\s+(?:you|your|us|our|them|their|me|people|customers|clients)\b)",
              "letting agent that manages property"),
             (r"\bto (?:let|rent)\b(?!\s+(?:you|your|us|our|them|their|me|people|customers|clients)\b)",
              "letting agent that manages property"),
             (r"fully managed|full(?:y)? management service|rent collection|tenant find|let only|"
              r"(?:landlord|managed) services? for landlords|guaranteed rent", "letting agent that manages property"),
             (r"supported housing|social housing|sheltered housing|housing (?:provider|charity|society)",
              "housing association")],
    "finders": [(r"(?:residential|property|rics(?: regulated)?) surveyors?|surveying (?:practice|services|firm)|"
                 r"(?:homebuyer|structural|level [23]|condition|dilapidations?) (?:surveys?|reports?)", "building surveyor"),
                (r"fire (?:door|compartmentation) (?:inspections?|surveys?)", "fire risk assessor")],
    "operators": [(r"short[- ]lets?\b|holiday lets?\b|airbnb (?:management|hosts?|properties)", "serviced accommodation operator")],
    "event_driven": [(r"\binsurers?\b|\bunderwriting\b", "insurance broker"),
                     (r"claims? handl|property claims|escape of water|subsidence claims|insurance claims?\b",
                      "insurance claims management firm")],
}
SERVICE_LINK_RE = re.compile(r"block[\s_-]?manag|property[\s_-]?manag|estate[\s_-]?manag|lettings?|managing[\s_-]?agen|"
                             r"residential|leasehold|rtm|rmc|housing|what[\s_-]?we[\s_-]?do|services", re.I)
COMPETITOR_RE = (r"plumb(?:er|ing)|electricians?|handyman|building contractors?|\bbuilders\b|property maintenance|"
                 r"maintenance (?:company|contractor|services)|roof(?:er|ing) (?:contractor|services|company)|"
                 r"general building|facilities management|refurbishment contractor|painters? and decorators?")
FINDER_SELLER = {"finders", "sellers"}


def _hits(pat: str, strong: str, body: str) -> int:
    return 3 * len(re.findall(pat, strong)) + min(len(re.findall(pat, body)), 5)


def classify(strong: str, body: str) -> tuple[str | None, str | None, int, int]:
    """-> (segment, firm_type, segment score, competitor score). Strong = home title/meta/h1, weighted x3."""
    strong, body = strong.lower(), body.lower()
    best: tuple[str | None, str | None, int] = (None, None, 0)
    for seg, rules in SEGMENT_RULES.items():
        if fixflags.ON["segment_words"]:
            rules = rules + EXTRA_SEGMENT_RULES.get(seg, [])
        if fixflags.ON["segment_words2"]:
            rules = rules + EXTRA_SEGMENT_RULES2.get(seg, [])
        total, top = 0, (None, 0)
        for pat, label in rules:
            h = _hits(pat, strong, body)
            total += h
            if h > top[1]:
                top = (label, h)
        if total > best[2]:
            best = (seg, top[0], total)
    comp = _hits(COMPETITOR_RE, strong, body)
    if best[2] < 2:
        return None, None, 0, comp
    return best[0], best[1], best[2], comp


GROUP_RE = re.compile(r"\b(?:part of|member of|subsidiary of|owned by|a division of)\s+(?:the\s+)?"
                      r"([A-Z][\w&'.-]*(?:\s+[A-Z][\w&'.-]*){0,4})\s+(?:Group|plc|PLC|Holdings)\b")
CHAIN_RE = re.compile(r"\b(\d{2,4})\+?\s+(?:branches|offices)\b", re.I)
HOMES_RE = re.compile(r"\b(\d{1,3}(?:,\d{3})+|\d{5,})\s+(?:homes|properties)\b", re.I)


def group_or_chain(text: str) -> str | None:
    m = GROUP_RE.search(text)
    if m:
        return f"group-owned ('{m.group(0)[:80]}')"
    m = CHAIN_RE.search(text)
    if m and int(m.group(1)) >= 10:
        return f"big chain ('{m.group(0)}')"
    return None


def large_landlord(text: str) -> bool:
    return any(int(m.group(1).replace(",", "")) >= 10000 for m in HOMES_RE.finditer(text))


# ---------------------------------------------------------------- area
LONDON = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "DA", "EN", "HA", "IG", "KT", "RM", "SM", "TW", "UB"}
NEAR = {"AL", "LU", "SG", "HP", "SL", "RG", "GU", "RH", "TN", "ME", "CM", "SS", "WD"}
EDGE = {"MK", "BN", "CT", "CO"}


# Third-party addresses printed in many footers (redress schemes, Propertymark, ICO): never the firm's own area.
IGNORE_POSTCODES = {"WD6 1JH", "SP1 2BP", "CV34 6LG", "SK9 5AF"}


# ENH-A 17 Dec (live: ARONCORP LIMITED, Alton GU34, contacted 16 Dec): postcode districts outside Ray's area that sit
# inside postcode areas we cover - Hampshire (Aldershot, Farnborough, Fleet, Yateley, Blackwater, Liphook, Petersfield,
# Liss, Alton, Bordon, Basingstoke, Tadley, Hook, Whitchurch, Odiham), Oxfordshire (Henley-on-Thames) and Suffolk
# (Sudbury). Districts split between a county of ours and another (GU12 Ash / Aldershot, GU26, GU27, RG8, RG20, CO6-8,
# CO11, SG8, MK19) stay in. Switch: fixflags.ON['area_county_districts'].
OUT_DISTRICTS = frozenset({"GU11", "GU13", "GU14", "GU17", "GU30", "GU31", "GU32", "GU33", "GU34", "GU35", "GU46",
                           "GU51", "GU52", "RG9", "RG21", "RG22", "RG23", "RG24", "RG25", "RG26", "RG27", "RG28",
                           "RG29", "CO10"})
OUT_DISTRICTS_WORDS = {**{d: "Hampshire" for d in OUT_DISTRICTS if d.startswith(("GU", "RG"))},
                       "RG9": "Oxfordshire (Henley-on-Thames)", "CO10": "Suffolk (Sudbury)"}
_FULL_PC = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)(\d[A-Z]{2})$")
_OUTWARD = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?$")


def out_district(pc: str | None) -> str | None:
    """The postcode's district when it is one of OUT_DISTRICTS (and the switch is on), else None."""
    from . import fixflags
    if not fixflags.ON.get("area_county_districts", True):
        return None
    c = re.sub(r"\s+", "", str(pc or "").upper())
    m = _FULL_PC.match(c)
    d = m.group(1) if m else (c if _OUTWARD.match(c) else "")
    return d if d in OUT_DISTRICTS else None


def postcode_closeness(pc: str) -> float:
    m = re.match(r"([A-Z]{1,2})\d", pc.upper().strip())
    a = m.group(1) if m else ""
    if out_district(pc):
        return 0.0
    return 1.0 if a in LONDON else 0.8 if a in NEAR else 0.5 if a in EDGE else 0.0


_PLACE_RES: dict[str, tuple] = {}
_GAP = r"(?:[\s\u00a0]*[-\u2010\u2011\u2013][\s\u00a0]*|[\s\u00a0]+)"     # space, nbsp or hyphen between words
_APOS = r"['\u2019\u2018`]?"


def _place_re(name: str) -> re.Pattern:
    caps = name.isupper()
    words = name.split()
    out = ""
    for i, w in enumerate(words):
        lw = w.rstrip(".").lower()
        if lw == "and" and 0 < i < len(words) - 1:
            out += r"[\s\u00a0]+(?:" + ("AND" if caps else "and") + r"|&|&amp;)[\s\u00a0]+"
            continue
        if i and words[i - 1].lower() != "and":
            out += _GAP
        if lw == "st":
            out += ("(?:ST|SAINT)" if caps else "(?:St|Saint)") + r"\.?"
        else:
            out += _APOS.join(re.escape(x) for x in re.split(r"['\u2019\u2018`]", w))
    return re.compile(r"(?<![A-Za-z])" + out + r"(?![A-Za-z])")


def _place_res(place: str) -> tuple:
    """LEAD3 16 Dec ('area unknown' misses, BOARD BUG QUEUE): the same place name written another way on a site is
    the same place - "Shepherd\u2019s Bush" (typographic apostrophe), 'Kensington & Chelsea', 'Richmond-upon-Thames',
    'St. Albans', 'Tower\u00a0Hamlets', 'CROYDON' in an all-capitals footer. Only the spelling of OUR place names is
    relaxed: no new place, the area and closeness rules are unchanged. Still case-sensitive (as written, or the whole
    name in capitals), so 'reading' / 'sutton' as ordinary words never count."""
    hit = _PLACE_RES.get(place)
    if hit is None:
        caps = () if place in _NO_CAPS else (_place_re(place.upper()),)
        hit = _PLACE_RES[place] = (_place_re(place), *caps)
    return hit


_NO_CAPS = {"Reading"}          # 'FURTHER READING' headings: the capitals form of an everyday word says nothing


def place_named(place: str, text: str) -> bool:
    if re.search(r"\b" + re.escape(place) + r"\b", text):           # as before
        return True
    return any(rx.search(text) for rx in _place_res(place))


def best_area(postcodes: list[str], places: list[str], text: str) -> tuple[float, str | None, str | None]:
    """-> (closeness, best postcode, place name found in text). 0.0 = outside area / unknown."""
    postcodes = [p for p in postcodes if p.upper() not in IGNORE_POSTCODES]
    best = max(((postcode_closeness(p), p) for p in postcodes), default=(0.0, None))
    place = next((p for p in places if place_named(p, text)), None)
    if best[0] == 0.0 and not postcodes and place:
        return 0.8, None, place
    return best[0], best[1], place


# ---------------------------------------------------------------- personal fact
FACT_WORDS = re.compile(r"\b(blocks?|units?|properties|homes|flats|apartments|developments?|buildings?|estates?|"
                        r"landlords?|clients?|tenants?|residents?|leaseholders?|years?|since|established|founded|"
                        r"family[- ]run|independent|branches|offices|schemes?|boroughs?)\b", re.I)
BAD_FACT = re.compile(r"cookie|privacy|copyright|\u00a9|all rights reserved|@|https?://|www\.|call us|click|"
                      r"subscribe|newsletter|\bterms\b|registered (?:in|office)|company (?:no|number|reg)|\bvat\b|"
                      r"\u00a3|\$|!|\?|\btel\b|phone|fax|[\"\u201c\u201d]", re.I)    # quoted = testimonial
# Regulatory / boilerplate sentences: true, but a poor opening line for a sales email (Ray, 15 Dec).
BOILERPLATE_FACT = re.compile(
    r"client money protection|\bcmp\b|redress|ombudsman|\bprs\b|\btpo\b|property redress|propertymark|\barla\b|"
    r"\bnaea\b|safeagent|\bukala\b|\bnals\b|\brics\b|regulated by|authori[sz]ed and regulated|\bfca\b|"
    r"members? of|membership|accredit|approved code|code of practice|trading standards|\bico\b|gdpr|"
    r"data protection|information commissioner|privacy|cookies?|registered office|registered in england|"
    r"company (?:no|number|registration)|\bvat\b|all rights reserved|complaints?|complaints procedure|"
    r"\bfees?\b|tenant fees|holding deposit|deposit (?:protection|scheme)|\btds\b|\bdps\b|mydeposits|"
    r"insurance|insured|indemnity|anti[- ]money laundering|\baml\b|money laundering|disclaimer|website (?:by|design)|"
    r"powered by|designed by|terms (?:and|&) conditions|covered by|protected by|subject to|licen[cs]e(?:d)? (?:by|under)",
    re.I)
# What a good opening fact talks about: size, area, years, property types, named developments, services.
GOOD_FACT = re.compile(
    r"\b(?:manag(?:e|es|ed|ing)|look(?:s|ed)? after|blocks?|units?|homes|flats|apartments|developments?|estates?|"
    r"leaseholders|landlords|across|throughout|boroughs?|since|established|founded|years?|portfolio|schemes?|"
    r"lettings?|block management|property management|residential|commercial|HMOs?|student)\b", re.I)


# About a person, not the business (live: "Zuplex is led by Ihsan Asan, who brings over 15 years of experience as
# a mortgage broker"): never an opening fact.
PERSON_FACT = re.compile(
    r"(?i:\b(?:he|she|his|her|him|himself|herself)\b|\bwho\s+(?:brings|has|is|was|joined|founded|started|leads|"
    r"set|began|worked|holds)\b|\bexperience as an?\b|\b(?:managing|sales|lettings|operations|founding|company)\s+"
    r"director\b|\bfounder\b|\bco-?founder\b|\bceo\b|\bchairman\b|\bchairwoman\b|\bproprietor\b|"
    r"\b(?:mr|mrs|ms|miss|dr)\.?\s+[a-z])|"
    r"\b(?:led|founded|run|owned|headed|started|established|set up|managed)\s+by\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?|"
    r"\b[A-Z][a-z]+\s+[A-Z][a-z]+,\s+(?:our\s+|the\s+)?(?:director|founder|owner|MD|CEO|partner|principal)")
# An address is not a fact (live: "... based in Rainham, RM13 9AB").
ADDRESS_FACT = re.compile(
    r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b|\b\d+[A-Za-z]?,?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(?:Street|St|Road|Rd|"
    r"Lane|Avenue|Ave|Close|Way|Drive|Place|Square|Terrace|Crescent|Gardens|Grove|Parade|Mews|Hill|Row|Walk)\b")
# Self-praise reads badly when repeated back (live: "... recognised as Leytons No.1 Independent Estate Agents"):
# kept out of the AI's answer and ranked below concrete facts in the no-AI fallback.
SUPERLATIVE = re.compile(
    r"(?i)\bno\.?\s?1\b|\bnumber one\b|#1\b|\bleading\b|\bbest\b|\baward[- ]winning\b|\bpremier\b|\btop\b|"
    r"\bmost trusted\b|\bunrivall?ed\b|\brenowned\b|\brecogni[sz]ed as\b|\bfinest\b|\boutstanding\b|"
    r"\bexceptional\b|\bfirst[- ]class\b|\bmarket[- ]lead(?:ing|er)\b|\bsecond to none\b|\bunbeatable\b|"
    r"\bunparall?eled\b|\bworld[- ]class\b|\bultimate\b|\bpremium\b|\bexcellen(?:t|ce)\b|\bpride ourselves\b")


# A property listing is not a fact about the firm (live 16 Dec: "MFS Estate Agents are delighted to present this
# beautifully maintained three bedroom semi..."). One strong sign, or two weak ones, makes a sentence a listing.
LISTING_STRONG = re.compile(
    r"(?i)\b\d+\s*-?\s*beds?\b|\b\d+\s*-?\s*bedroom|\b(?:one|two|three|four|five|six|seven|studio)[- ]bed(?:room)?s?\b|"
    r"\bbedrooms?\b|\bbathrooms?\b|(?-i:\bbaths?\b)|\bsemi\b(?!-(?:commercial|retired|independent))|"
    r"\bsemi[- ]detached\b|\bend[- ]of[- ]terrace\b|\bguide price\b|\b\d[\d,.]*\s?(?:k|pcm|pw|p/w|p\.c\.m\.?)(?!\w)|"
    r"\bper (?:calendar )?(?:month|week|annum)\b|\bfor sale\b|\bto let\b(?!\s+(?:you|your|us|our|them|their|"
    r"landlords?|owners?|tenants?|residents?|clients?|people|leaseholders?)\b)|\boffers (?:in excess of|over|around|"
    r"in the region of)\b|\boieo\b|\boiro\b|\b(?:delighted|pleased|proud|thrilled|excited) to (?:present|offer|bring|"
    r"introduce|market|welcome)\b|\bthis (?:beautifully|stunning|charming|spacious|delightful|lovely|well[- ]presented|"
    r"immaculate|deceptively|superb|fantastic|wonderful|attractive|impressive|substantial|newly)\b|\bchain[- ]free\b|"
    r"\bno onward chain\b|\bunder offer\b|\bsold stc\b|\bsubject to contract\b|\blet agreed\b|\ben[- ]suite\b|"
    r"\breception rooms?\b|\bsq\.?\s?ft\b|\bsquare f(?:ee|oo)t\b|\bcouncil tax band\b|\bepc\b|"
    r"\bavailable (?:now|immediately|from)\b|\b(?:early )?viewings? (?:is |are )?(?:highly )?(?:recommended|advised)\b|"
    r"\bbook a viewing\b|\barrange a viewing\b")
LISTING_WEAK = re.compile(
    r"(?i)(?-i:\bgardens?\b)|\bdetached\b|(?-i:\bterraced?\b)|\bviewings?\b|\bkitchen\b|\bparking\b|"
    r"\b(?:un)?furnished\b|\bfreehold\b|\bspacious\b|\bstunning\b|\bcharming\b|\bwell[- ]presented\b|"
    r"\bimmaculate\b|\bconservatory\b|\bdriveway\b|\bloft\b|\b(?:ground|first|top) floor\b|\bpatio\b|"
    r"\bperiod (?:property|home|house|features)\b|\bbalcony\b|\blounge\b|\bcul[- ]de[- ]sac\b")
# Marketing fluff (live 16 Dec: "Neil Douglas was built to provide a more satisfying experience for those needing
# help and..."). Hard fluff is about the experience, never a fact; soft fluff is fine only beside a concrete detail
# (live: "Zuplex proudly serves landlords across Enfield, Barnet" is kept: it names the areas).
FLUFF_HARD = re.compile(
    r"(?i)\bbuilt to (?:provide|deliver|offer|give|help|make)\b|\b(?:a |an )?(?:more|better|truly|totally|really) "
    r"(?:satisfying|personal|rewarding|enjoyable|seamless|positive|pleasant|efficient|transparent)\b|"
    r"\bsatisfying experience\b|\bsecond to none\b|\bexceed(?:s|ing|ed)? (?:your |their |our |client |customer )?"
    r"expectations\b|\bextra mile\b|\babove and beyond\b|\bpeace of mind\b|\bhassle[- ]free\b|\bstress[- ]free\b|"
    r"\bpersonal touch\b|\bwhatever your\b|\bthose (?:needing|looking|seeking|wanting|who need|who want)\b|"
    r"\b(?:our|its|their) (?:vision|mission|ethos|philosophy|values)\b|\bmake (?:the|your) (?:process|experience|journey)\b|"
    r"\b(?:the|your) (?:customer|client) (?:experience|journey)\b|\bat the heart of\b|\bgo(?:es)? the distance\b")
FLUFF_SOFT = re.compile(
    r"(?i)\bpassion(?:ate|ately)?\b|\bdedicat(?:ed|ion) to\b|\bcommit(?:ted|ment) to\b|\bproud(?:ly)?\b|"
    r"\bprides? (?:ourselves|itself|themselves)\b|\bpride\b|\bstriv(?:e|es|ing)\b|\baims? to\b|\bensur(?:e|es|ing)\b|"
    r"\btailored\b|\bbespoke\b|\bhigh(?:est)? (?:standards?|level of service|quality)\b|\bquality service\b|"
    r"\b(?:excellent|great|outstanding|friendly|professional|personal|reliable) service\b|\bfriendly\b|\bunique\b|"
    r"\btrusted\b|\breliable\b|\bcustomer (?:service|satisfaction|care)\b|\bexperience(?:d)? team\b|"
    r"\bteam of (?:dedicated|experienced|friendly|professional)\b|\bloves?\b|\benjoys?\b|\bhelp(?:ing)? (?:you|people|"
    r"clients|customers)\b")
# A concrete detail that makes a sentence with soft fluff still worth repeating: a count or a year, named areas
# served, or named services.
CONCRETE_FACT = re.compile(
    r"\b\d[\d,]*\+?\s+(?:\w+\s+){0,2}(?:blocks?|units?|properties|homes|flats|apartments|developments?|buildings?|"
    r"estates?|schemes?|landlords?|clients?|tenants?|leaseholders?|residents?|years?|branches|offices|staff|"
    r"people|boroughs?)\b|\b(?:since|in|from|established|founded)\s+(?:18|19|20)\d\d\b|"
    r"\b(?:across|throughout|covering|serving|serves|in|around|within)\s+(?:north|south|east|west|central|greater)?\s*"
    r"(?-i:[A-Z][a-z]+(?:[- ][A-Z][a-z]+)?)(?:\s*(?:,|and|&)\s*(?-i:[A-Z][a-z]+))+|"
    r"\b(?:across|throughout|covering|serving)\s+(?:north |south |east |west |central |greater )?(?-i:[A-Z][a-z]+)|"
    r"\b(?:block|estate|property|leasehold|residential|facilities|portfolio|asset) management\b|\blettings\b|"
    r"\brent collection\b|\bservice charges?\b|\bsection 20\b|\bright to manage\b|\bRTM\b|\bHMOs?\b|"
    r"\bstudent (?:accommodation|lets|lettings)\b|\bsocial housing\b|\bhousing associations?\b|"
    r"\bresidents'? (?:management )?compan(?:y|ies)\b|\bRMCs?\b|\btenant find\b|\bpropert(?:y|ies) maintenance\b")


# A sentence about managing blocks / estates can mention gardens, parking or freehold without being a listing
# (16 Dec: 'We look after the communal gardens, parking and lifts in 80 developments'): two weak signs alone
# don't make it one then. Strong signs (bedrooms, prices, 'to let', 'delighted to present' ...) always do.
MANAGING_CONTEXT = re.compile(r"(?i)\b(?:manag(?:e|es|ed|ing)|look(?:s|ed|ing)? after|maintain(?:s|ed|ing)?|"
                              r"leaseholders?|residents?|freeholders?|service charges?|blocks|developments|estates)\b")


def listing_fact(text: str) -> bool:
    t = text or ""
    if LISTING_STRONG.search(t):
        return True
    if fixflags.ON["fact_more"] and MANAGING_CONTEXT.search(t):
        return False
    return len(LISTING_WEAK.findall(t)) >= 2


def fluff_fact(text: str) -> bool:
    t = text or ""
    return bool(FLUFF_HARD.search(t)) or (bool(FLUFF_SOFT.search(t)) and not CONCRETE_FACT.search(t))


def bad_fact(text: str) -> bool:
    t = text or ""
    return bool(BAD_FACT.search(t) or BOILERPLATE_FACT.search(t) or PERSON_FACT.search(t) or ADDRESS_FACT.search(t)
                or listing_fact(t) or fluff_fact(t))


def why_bad_fact(text: str) -> str | None:
    """Which rule a fact fails, in plain words (for the recheck list and the writer's block reason)."""
    t = text or ""
    for name, hit in (("boilerplate", BAD_FACT.search(t) or BOILERPLATE_FACT.search(t)),
                      ("about a person", PERSON_FACT.search(t)), ("an address", ADDRESS_FACT.search(t)),
                      ("a property listing", listing_fact(t)), ("marketing fluff", fluff_fact(t))):
        if hit:
            return name
    return None


# What the firm manages / serves, and where: the best kind of opening fact.
MANAGE_WHERE = re.compile(
    r"(?i)\b(?:manag(?:e|es|ing)|look(?:s|ing)? after|serv(?:e|es|ing)|cover(?:s|ing)?|let(?:s|ting)?|operat(?:e|es|ing)|"
    r"work(?:s|ing)? (?:with|for)|act(?:s|ing)? for)\b.{0,80}?\b(?:across|throughout|in|covering|around)\s+"
    r"(?-i:[A-Z][a-z]+)")


def self_praise(text: str) -> bool:
    return bool(SUPERLATIVE.search(text or ""))


_SWAP = {"We": "You", "we": "you", "Our": "Your", "our": "your", "us": "you", "ours": "yours",
         "We're": "You're", "we're": "you're", "We've": "You've", "we've": "you've", "I": "you", "my": "your"}


def our_words(quote: str) -> str:
    s = re.sub(r"\b(We're|we're|We've|we've|We|we|Our|our|us|ours|my)\b|(?<![\w'])I(?![\w'])",
               lambda m: _SWAP[m.group(0)], quote).rstrip(" .;:")
    words = s.split()
    s = " ".join(words[:30])
    return s[0].lower() + s[1:] if s.startswith(("You ", "Your ")) else s


def pick_fact(pages, places: list[str]) -> tuple[str, str] | None:
    """Best sentence with a number/year/place and a 'fact word'. -> (quote, url)."""
    c = pick_facts(pages, places)
    return c[0] if c else None


def pick_facts(pages, places: list[str]) -> list[tuple[str, str]]:
    """All candidate fact sentences, best first. -> [(quote, url)]."""
    found: list[tuple[int, int, str, str]] = []
    order = {"about": 0, "home": 1, "contact": 2}
    for p in sorted(pages, key=lambda p: order.get(p.kind, 3)):
        for block in p.blocks:
            for s in re.split(r"(?<=[.;])\s+", block):
                s = s.strip()
                n = len(s.split())
                # 5-7 words only when concrete: a number and a business word ('We manage 140 blocks across Hackney.')
                short_ok = fixflags.ON["fact_short"] and 5 <= n < 8 and re.search(r"\d", s) and GOOD_FACT.search(s)
                if not (8 <= n <= 30 or short_ok) or bad_fact(s) or not FACT_WORDS.search(s):
                    continue
                score = (2 if re.search(r"\b(?:18|19|20)\d\d\b", s) else 0) + (2 if re.search(r"\d", s) else 0)
                score += min(3, len(GOOD_FACT.findall(s)))
                if self_praise(s) or FLUFF_SOFT.search(s):
                    score -= 4                    # concrete facts first; self-praise only as a last resort
                score += 3 if MANAGE_WHERE.search(s) else 0     # what they manage / serve, and where: best of all
                score += 1 if any(re.search(r"\b" + re.escape(x) + r"\b", s) for x in places) else 0
                score += 1 if p.kind == "about" else 0
                if score >= 2 and not any(f[2] == s for f in found):
                    found.append((score, -len(found), s, p.url))
    return [(f[2], f[3]) for f in sorted(found, reverse=True)]


_IRREG = {"are": "is", "were": "was", "have": "has", "do": "does", "go": "goes"}
_PAST = {"had", "was", "began", "grew", "became", "won", "built", "took", "made", "set", "led", "ran", "saw", "got",
         "brought", "bought", "sold", "kept", "held", "went", "gave", "found", "put", "cut", "lent", "spent", "sent",
         "met", "paid", "said", "told", "thought", "chose", "drew", "rose", "knew", "left", "felt"}
_MODAL = {"can", "could", "will", "would", "shall", "should", "may", "might", "must", "cannot"}
_EED_PRESENT = {"need", "succeed", "exceed", "proceed", "feed", "speed", "seed", "breed", "embed"}
_ADVERBS = ("now", "also", "currently", "still", "proudly", "only", "mainly", "primarily", "exclusively", "already",
            "actively", "specifically", "personally", "directly", "successfully", "always", "even", "today")
_LEAD = re.compile(r"^(?:(?P<found>Founded|Established|Formed|Set up|Started|Incorporated) in (?P<fy>(?:18|19|20)\d\d)"
                   r"|Since (?P<sy>(?:18|19|20)\d\d)|Today|Now|Currently|Over the years)\s*,?\s+", re.I)
# Verbs we conjugate after 'and'/'or' ('let and manage' -> 'lets and manages'). Only words that are rarely nouns in
# a list, so 'care, support and housing' is never turned into verbs.
_VERBS = {"manage", "let", "sell", "offer", "provide", "cover", "maintain", "look", "run", "deliver", "specialise",
          "specialize", "operate", "own", "build", "develop", "supply", "install", "repair", "serve", "handle",
          "advise", "buy", "renovate", "refurbish", "oversee", "administer", "collect", "acquire", "invest", "employ",
          "act", "represent", "arrange", "carry", "undertake", "look", "take"}
_SAME_AS_PARTICIPLE = {"let", "run", "set", "put", "cut"}
_FIRST = re.compile(r"(?i)\b(we|we're|we've|we'll|we'd|our|ours|us|you|your|yours|i|my|me)\b")


def _third(verb: str) -> str:
    v = verb.lower()
    if v in _IRREG:
        return _IRREG[v]
    if v in _MODAL or v in _PAST or (v.endswith("ed") and v not in _EED_PRESENT):
        return v
    if re.search(r"(s|sh|ch|x|z|o)$", v):
        return v + "es"
    if re.search(r"[^aeiou]y$", v):
        return v[:-1] + "ies"
    return v + "s"


def third_person(sentence: str, firm: str) -> str | None:
    """'Founded in 1998, we now manage 140 blocks across Hackney.' -> 'Acme was founded in 1998 and now manages 140
    blocks across Hackney'. Only plain 'we ...' sentences; anything it can't turn round cleanly -> None."""
    s = ws(sentence).rstrip(" .;:!")
    if not firm or "?" in s:
        return None
    if fixflags.ON["fact_more"]:
        out = _more_turnrounds(s, firm)
        if out is not None:
            return out or None
    lead = _LEAD.match(s)
    based = None
    if not lead and fixflags.ON["fact_lead"]:
        based = re.match(r"^Based in ((?:[A-Z][a-z]+)(?:\s+(?:[A-Z][a-z]+|and|&)){0,3})\s*,\s+(?=we\s)", s)
    rest = s[lead.end():] if lead else s[based.end():] if based else s
    if lead and fixflags.ON["fact_lead"]:
        named = _firm_named_first(rest, firm)
        if named is not None:                        # 'Founded in 1998, Acme Lettings now manages 140 blocks'
            if _FIRST.search(named) or len(named.split()) < 2:
                return None
            if lead.group("found"):
                return f"{firm} was {lead.group('found').lower()} in {lead.group('fy')} and {named}"
            if lead.group("sy"):
                return f"{firm} {named} since {lead.group('sy')}"
            return f"{firm} {named}"
    m = re.match(r"(?i)^(we're|we've|we)\s+(?:(" + "|".join(_ADVERBS) + r")\s+)?([a-z]+)(?=\s|$)\s*(.*)$", rest)
    if not m:
        return None
    subj, adv, verb, tail = m.group(1).lower(), (m.group(2) or "").lower(), m.group(3), m.group(4)
    vl = verb.lower()
    if vl.endswith("ly") or vl in ("not", "never", "no", "dont"):
        return None                                   # an adverb we don't know, or a negative: don't guess
    aux = None
    if subj == "we're":
        tail, verb, aux = f"{verb} {tail}".strip(), "is", "be"
    elif subj == "we've":
        tail, verb, aux = f"{verb} {tail}".strip(), "has", "have"
    else:
        aux = "be" if vl in ("are", "were") else "have" if vl in ("have", "had") else "modal" if vl in _MODAL else None
        verb = _third(verb)
    # 'and (now) manage' -> 'and (now) manages'. After a modal or 'to' the verbs stay as they are, and if a
    # coordinated verb's form is ambiguous we give up rather than risk 'can manage and maintains'.
    coord = re.compile(r"\b(and|or|but also)\s+(?:(now|also|still|currently)\s+)?(" + "|".join(sorted(_VERBS)) + r")\b")
    if coord.search(tail):
        before_first = tail[:coord.search(tail).start()]
        if aux == "modal" or re.search(r"\bto\s+\w+", before_first):
            return None

        def conj(mm):
            v = mm.group(3)
            if aux == "have" and not mm.group(2) and v in _SAME_AS_PARTICIPLE:
                return mm.group(0)                    # 'has let and run' (participles), not 'runs'
            return " ".join(x for x in (mm.group(1), mm.group(2), _third(v)) if x)
        tail = coord.sub(conj, tail)
    # a base-form verb left in a comma list ('buys, sell and lets') reads badly: give up
    if re.search(r",\s+(?:" + "|".join(sorted(_VERBS - {"look", "take", "act", "carry"})) + r")\s", tail):
        return None
    # drop a trailing ', ensuring ...' / ', which ...' / ', so ...' add-on: keeps the fact short and plain
    tail = re.split(r",\s+(?:ensuring|making|giving|providing|allowing|which|so|meaning|helping|offering)\b", tail)[0]
    if _FIRST.search(tail) or not tail or len(tail.split()) < 2 or "'" in tail.split()[0]:
        return None
    words = [w for w in tail.split() if w[:1].isalpha()]
    if len(words) >= 3 and sum(w[0].isupper() for w in words) / len(words) > 0.6:
        return None                                   # a Title Case Heading, not a sentence
    adv = "now" if adv in ("currently", "today") else adv
    core = " ".join(x for x in (adv, verb, tail) if x)
    if lead and lead.group("found"):
        return f"{firm} was {lead.group('found').lower()} in {lead.group('fy')} and {core}"
    if lead and lead.group("sy"):
        return f"{firm} {core} since {lead.group('sy')}"
    if lead and re.match(r"(?i)today|now|currently", lead.group(0)) and not adv:
        return f"{firm} now {core}"
    if based:
        return f"{firm} is based in {based.group(1)} and {core}"
    return f"{firm} {core}"


_OUR = re.compile(r"^Our\s+(portfolio|team|company|business|firm|agency|practice|office|offices|branch|branches|"
                  r"department|lettings department|property management department|management portfolio|clients|"
                  r"client base|landlords|services|work)\s+(.+)$")
_EXPERIENCE = re.compile(r"^(?:With|Having)\s+((?:over|more than|almost|nearly|around)\s+)?(\d{1,3}\+?)\s+years'?\u2019?"
                         r"\s+(?:of\s+)?(?:combined\s+)?experience(?:\s+in\s+([a-z][a-z ,&-]{2,40}?))?\s*,\s+"
                         r"(?=we\s)")
_FOR_YEARS = re.compile(r"^For\s+((?:over|more than|almost|nearly|around)\s+)?(\d{1,3})\s+years\s*,?\s+(?=we\s)")


def _more_turnrounds(s: str, firm: str) -> str | None:
    """'' = recognised but can't be turned round cleanly; None = not one of these shapes.
    'Our portfolio includes 200 blocks in Croydon' -> 'Acme's portfolio includes 200 blocks in Croydon';
    'With over 20 years' experience, we manage 60 blocks' -> 'Acme has over 20 years' experience and manages 60
    blocks'; 'For over 30 years, we have managed ...' -> 'Acme has managed ... for over 30 years'."""
    m = _OUR.match(s)
    if m:
        rest = m.group(2)
        if _FIRST.search(rest) or len(rest.split()) < 2:
            return ""
        own = f"{firm}'" if firm.endswith("s") and " " in firm else f"{firm}'s"
        return f"{own} {m.group(1)} {rest}"
    m = _EXPERIENCE.match(s)
    if m:
        core = third_person(s[m.end():], firm)
        if not core:
            return ""
        years = f"{m.group(1) or ''}{m.group(2)} years' experience" + (f" in {m.group(3).strip()}" if m.group(3) else "")
        return f"{firm} has {years} and {core[len(firm) + 1:]}"
    m = _FOR_YEARS.match(s)
    if m:
        core = third_person(s[m.end():], firm)
        if not core:
            return ""
        return f"{core} for {m.group(1) or ''}{m.group(2)} years"
    return None


def _firm_named_first(rest: str, firm: str) -> str | None:
    """'Acme Lettings now manages 140 blocks' (firm 'Acme Lettings') -> 'now manages 140 blocks'; None if the
    sentence doesn't start with the firm's name followed by a verb."""
    words = firm.split()
    for k in range(len(words), 0, -1):          # the full short name, or its first words ('Acme' for 'Acme Lettings')
        head = " ".join(words[:k])
        m = re.match(re.escape(head) + r"(?:'s)?\s+(?:(?:" + "|".join(_ADVERBS) + r")\s+)?([a-z]+)\b", rest)
        if m:
            verb = m.group(1)
            if verb in _IRREG.values() or verb in _PAST or verb in _MODAL or verb in ("has", "is", "was") or \
                    (verb.endswith("s") and verb[:-1] in _VERBS | {"specialise", "specialize"}) or \
                    (verb.endswith("es") and verb[:-2] in _VERBS) or (verb.endswith("ies") and verb[:-3] + "y" in _VERBS):
                return rest[len(head):].lstrip(" '").removeprefix("s ").strip()
            return None
    return None


_TYPO = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"',
                       "\u2013": "-", "\u2014": "-", "\u2012": "-", "\u00a0": " ", "\u2026": "..."})


def quote_in(quote: str, text: str) -> bool:
    """The quote is on the page. Curly vs straight quotes, dashes and non-breaking spaces don't count as a
    difference (the AI often straightens 'we\u2019ve' to "we've"); every word and number still has to match."""
    if quote in text:
        return True
    if not fixflags.ON["fact_quote"]:
        return False
    return ws(quote.translate(_TYPO)) in ws(text.translate(_TYPO))


def ws(s: str) -> str:
    return " ".join((s or "").split())


# ---------------------------------------------------------------- parked / for-sale / placeholder sites
# Live 15 Dec: vxblockmanagement.co.uk (a GoDaddy parking page) was verified. A parking or for-sale page is not a firm.
# The phrases below count anywhere near the top of the home page; a hosting company's name, 'coming soon' and the
# like only on a near-empty page (a real small firm's site can say 'Website by GoDaddy' in its footer).
PARKED_STRONG = re.compile(
    r"(?i)\bdomain (?:name )?(?:is|may be) (?:for sale|available)|\bbuy this domain\b|\bget this domain\b|"
    r"\bmake an offer on this domain\b|\bthis domain (?:name )?(?:is|has been) (?:parked|registered|for sale)|"
    r"\b(?:is|was) parked (?:free|for free)\b|\bparked (?:free|domain|page)\b|\bthis (?:web ?page|website|site) is "
    r"parked\b|\bsedoparking\b|\bhugedomains\b|\bafternic\b|\bdan\.com\b|\b(?:this )?domain (?:name )?has expired\b|"
    r"\b(?:account|website|site) (?:has been )?suspended\b|\bdefault web ?(?:site )?page\b|\bwelcome to nginx\b|"
    r"\bapache2? (?:ubuntu |debian )?default page\b|\bindex of /")
PARKED_WEAK = re.compile(r"(?i)(?<!powered by )(?<!website by )(?<!built with )(?<!site by )\bgo ?daddy\b|"
                         r"\bcoming soon\b|\bunder construction\b|\bfuture home of\b|\bit works!|"
                         r"\blaunching soon\b|\bwebsite is on its way\b")
_CONTACT_DETAIL = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b|(?:\+44|\b0)\s?\d{2,4}[\s\d]{6,10}\b|@\w")
PARKING_HOSTS = ("sedoparking.com", "sedo.com", "hugedomains.com", "dan.com", "afternic.com", "parkingcrew.net",
                 "bodis.com", "above.com", "undeveloped.com", "parklogic.com", "godaddy.com")
NEAR_EMPTY = 600            # characters of visible home-page text


def parked_reason(home_text: str, domains=()) -> str | None:
    """Why a home page is a parking / for-sale / placeholder page, or None for a real site."""
    for d in domains or ():
        d = (d or "").lower()
        if any(d == h or d.endswith("." + h) for h in PARKING_HOSTS):
            return f"lands on {d}"
    t = ws(home_text)[:4000]
    m = PARKED_STRONG.search(t)
    if m:
        return f"says '{m.group(0)}'"
    if len(t) < NEAR_EMPTY and not _CONTACT_DETAIL.search(t):     # a tiny real site still shows a phone/postcode
        m = PARKED_WEAK.search(t)
        if m:
            return f"near-empty page that says '{m.group(0)}'"
    return None


# ---------------------------------------------------------------- emails
FREEMAIL = {"gmail.com", "googlemail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com", "live.co.uk",
            "yahoo.com", "yahoo.co.uk", "btinternet.com", "icloud.com", "me.com", "aol.com", "msn.com", "sky.com",
            "virginmedia.com", "talktalk.net", "protonmail.com", "mail.com", "gmx.com", "ymail.com",
            # personal webmail never gets a cold email (live 15 Dec: nisaralvi347@gmail.com from reputex.co.uk)
            "outlook.co.uk", "hotmail.fr", "live.fr", "yahoo.fr", "aol.co.uk", "mac.com", "proton.me", "pm.me",
            "gmx.co.uk", "gmx.de", "rocketmail.com", "ntlworld.com", "blueyonder.co.uk", "tiscali.co.uk",
            "btopenworld.com", "talk21.com", "virgin.net", "o2.co.uk", "orange.net", "zoho.com", "yandex.com",
            "mail.ru", "inbox.com", "fastmail.com", "hushmail.com", "tutanota.com", "windowslive.com",
            "hotmail.it", "libero.it", "web.de", "qq.com", "163.com"}
NEVER_LOCAL = re.compile(r"^(?:no-?reply|do-?not-?reply|privacy|dpo|gdpr|data|dataprotection|complaints?|careers|"
                         r"jobs|recruitment|hr|accounts(?:payable)?|invoices?|billing|finance|webmaster|postmaster|"
                         r"abuse|unsubscribe|legal)$")
GENERIC_LOCAL = {"info", "office", "enquiries", "enquiry", "hello", "admin", "contact", "contactus", "mail", "email",
                 "sales", "lettings", "lets", "property", "properties", "management", "reception", "team", "support",
                 "help", "general", "post", "maintenance", "repairs", "bookings", "service", "services",
                 "customerservice", "customerservices", "pm", "blockmanagement", "propertymanagement", "london",
                 "manager", "estates", "accounts", "admin1", "hq", "us", "new", "business", "lettings1", "block",
                 "contracts", "contract", "projects", "project", "operations", "ops", "finance", "compliance", "hr",
                 "careers", "jobs", "recruitment", "marketing", "media", "press", "tenders", "tender", "procurement",
                 "facilities", "fm", "works", "technical", "surveys", "survey", "quotes", "quote", "estimates",
                 "design", "showroom", "studio", "trade", "orders", "customercare", "care", "enquire", "ask",
                 "letting", "residential", "commercial", "blocks", "leasehold", "lease", "rent", "rents", "payments",
                 "invoices", "billing", "legal", "safety", "health", "fire", "director", "directors", "partners",
                 "head", "main", "london1", "hello1", "noreply", "no", "reply", "web", "website", "online", "digital"}
ROLE_WORDS = {"manager", "director", "team", "department", "officer", "administrator", "coordinator", "assistant",
              "executive", "lead", "head", "partner", "surveyor", "agent", "consultant", "engineer", "supervisor"}


# ---------------------------------------------------------------- email address quality (agent 12)
# Bounces seen live (15 Dec): '2300enquiries@newagelettings.co.uk' = a phone number ending '...2300' glued to
# 'enquiries@' when the page text was joined without spaces. These rules keep such addresses out of the database
# and out of every send.
EMAIL_SYNTAX = re.compile(r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9_])?@"
                          r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
KNOWN_TLDS = {"com", "org", "net", "uk", "london", "info", "biz", "co", "io", "eu", "email", "agency", "estate",
              "estates", "properties", "property", "homes", "house", "management", "services", "solutions",
              "group", "ltd", "online", "site", "website", "tech", "digital", "global", "scot", "wales", "cymru",
              "ie", "de", "fr", "es", "it", "nl", "be", "ch", "us", "ca", "au", "nz", "in", "ae", "me", "tv", "cc",
              "pro", "team", "partners", "realty", "rentals", "lettings", "build", "builders", "construction",
              "repair", "plumbing", "solar", "energy", "space", "world", "live", "life", "uk.com", "london.co",
              "law", "legal", "insurance", "consulting", "company", "studio", "design", "ac", "gov", "nhs", "gg",
              "je", "im", "earth", "network", "systems", "app", "dev", "one", "plus", "care", "health", "today",
              "coop", "community", "contact", "consulting", "contractors", "cooking", "codes", "cloud", "club",
              "church", "charity", "center", "centre", "capital", "careers", "cab", "uno", "ukgroup", "org.uk",
              "network", "ngo", "ong", "tel", "mobi", "name", "jobs", "post", "museum", "int", "aero", "asia",
              "xyz", "top", "art", "eco", "green", "llc", "inc", "media", "news", "fund", "finance", "money",
              "homes", "land", "place", "city", "town", "rent", "lease", "apartments", "condos", "villas"}
GLUE_ROLE_LOCAL = {"info", "enquiries", "enquiry", "office", "hello", "admin", "contact", "contactus", "sales",
                   "lettings", "mail", "reception", "management", "propertymanagement", "blockmanagement", "lets"}
GLUE_WORDS = {"t", "tel", "tele", "telephone", "phone", "ph", "fax", "f", "m", "mob", "mobile", "call", "web",
              "www", "w", "office", "address", "email", "e", "mail", "or", "and", "follow", "find"}
IMAGE_TLDS = {"png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "ico", "tif", "tiff", "js", "css", "pdf", "php",
              "html", "htm", "asp", "aspx", "json", "xml", "mp4", "zip"}
TYPO_DOMAINS = {"gmial.com", "gamil.com", "gmai.com", "gmail.co", "gmail.co.uk", "gnail.com", "gmaill.com",
                "hotmial.com", "hotmai.com", "hotmal.com", "hotmail.co", "hotmil.com", "outlok.com", "outlook.co",
                "yahooo.com", "yaho.com", "yahoo.co", "btinternet.co.uk", "btinternt.com", "icloud.co"}
TYPO_ENDINGS = (".couk", ".co.uki", ".co.ukk", ".co.u", ".c.uk", ".con", ".cmo", ".comm", ".coom", ".ocm",
                ".om", ".cm", ".orguk", ".org.u", ".netuk", ".co.k")
# ENH2 16 Dec: 'email@' dropped from the local-part list - on a firm's own domain it is a real inbox (live: Gravity
# Estates, a Fixflo user, had email@gravity-estates.com as its only address); 'email@example.com'-type placeholders are
# still caught by the domain part below.
PLACEHOLDER = re.compile(r"^(?:you|your|yourname|name|firstname|first\.last|user|username|example|test|someone|"
                         r"john\.?(?:doe|smith)|jane\.?doe|abc|xyz|me)@|@(?:example|domain|yourdomain|yourcompany|"
                         r"company|email|test|website|yoursite|sentry|wixpress|sentry-next)\.", re.I)
# a local part that starts with a label or a phone run glued onto the real address
GLUED_LOCAL = re.compile(r"^(?:\d{3,}|tel(?=[a-z])|tele(?=[a-z])|telephone|phone(?=[a-z])|fax(?=[a-z])|"
                         r"mob(?:ile)?(?=[a-z]{3})|www(?=[a-z.])|e-?mail(?=info|enquir|office|hello|admin|contact|"
                         r"sales|lettings|mail|reception)|e(?=(?:info|enquiries|enquiry|office|hello|admin|contact)$)|"
                         r"t(?=(?:info|enquiries|enquiry|office|hello|admin|contact)$))")


def email_problem(email: str, own_domains: set[str] | None = None, in_mailto: bool = False) -> str | None:
    """Why this address must not be stored or emailed (None = looks fine). in_mailto=True when the exact address
    was published in a mailto: link (a deliberate address: a digit-led local part is then allowed). Personal webmail
    (gmail, hotmail, outlook ...) is never allowed: cold email goes to firm-domain addresses only."""
    e = (email or "").strip().lower()
    if not e or len(e) > 80 or e.count("@") != 1:
        return "bad syntax"
    local, dom = e.split("@")
    if ".." in e or local.startswith(".") or local.endswith(".") or dom.startswith(".") or "-." in dom or ".-" in dom:
        return "bad syntax (dots)"
    tld = dom.rsplit(".", 1)[-1]
    if tld in IMAGE_TLDS or re.search(r"@\dx\.|\.(?:png|jpe?g|gif|svg|webp)$", e):
        return "a file name, not an address"
    if not EMAIL_SYNTAX.match(e) or len(local) > 64:
        return "bad syntax"
    if dom in TYPO_DOMAINS or dom.endswith(TYPO_ENDINGS):
        return "typo in the domain"
    if PLACEHOLDER.search(e):
        return "placeholder or system address"
    if tld not in KNOWN_TLDS and (len(tld) > 10 or any(tld.startswith(k) and tld[len(k):] in GLUE_WORDS
                                                       for k in ("uk", "com", "org", "net", "london", "co", "info"))):
        return "ending looks glued to other text"
    if dom in FREEMAIL or dom.split(".")[0] in ("gmail", "hotmail", "yahoo", "outlook", "aol", "icloud"):
        return "personal webmail (never cold-emailed; firm-domain addresses only)"
    m2 = re.match(r"^\d{1,2}([a-z].*)$", local)
    if m2 and m2.group(1) in GLUE_ROLE_LOCAL and not in_mailto:
        return "starts with digits (a phone number glued on)"
    m = GLUED_LOCAL.match(local)
    if m and not (in_mailto and m.group(0).isdigit()):
        if m.group(0).isdigit():
            return "starts with digits (a phone number glued on)"
        return "starts with a label glued on (tel/phone/fax/www/email)"
    if own_domains is not None and not any(dom == d or dom.endswith("." + d) for d in own_domains):
        return "not the firm's own domain"
    return None


def email_class(email: str, own_domains: set[str]) -> str | None:
    """-> 'own' | 'freemail' | None (third party / never use / malformed)."""
    local, _, dom = email.partition("@")
    if NEVER_LOCAL.match(local) or email_problem(email):
        return None
    if any(dom == d or dom.endswith("." + d) for d in own_domains):
        return "own"
    return "freemail" if dom in FREEMAIL else None


def is_generic(email: str) -> bool:
    toks = [t for t in re.split(r"[._+-]", email.split("@")[0]) if t]
    return all(t in GENERIC_LOCAL or t.isdigit() for t in toks)


def first_name_for(email: str, text: str) -> str | None:
    tok = re.split(r"[._+-]", email.split("@")[0])[0]
    if is_generic(email) or not tok.isalpha() or len(tok) < 3 or not_a_person(tok):
        return None
    name = tok.capitalize()
    for m in re.finditer(r"\b" + name + r"\s+([A-Z][a-z]+)", text):
        w = m.group(1).lower()
        if w not in ROLE_WORDS and w not in GENERIC_LOCAL and w not in PLACE_TAIL and w not in NOT_A_NAME:
            return name             # "Jane Smith" on the page next to jane@ -> a real person
    return None


# ---------------------------------------------------------------- is it a person? (BUG2, 16 Dec email pre-flight)
# Live: castles.london's branch inboxes tottenham@ / hackney@ / enfield@... were stored as people ('Tottenham Hale' on
# the page looked like 'First Surname') -> 'Hi Tottenham,'; britishland.com investor.relations@ -> 'Hi Investor,'.
# Coordinator's rule: a first name only when it is a real person's name - never a place, borough, role or department
# word; in doubt 'Hello,'. The same words mark branch / department inboxes, which are never picked as if a person.
PLACE_WORDS = {
    # London districts and areas (branch inboxes), boroughs, nearby towns and counties
    "london", "city", "westminster", "mayfair", "marylebone", "fitzrovia", "bloomsbury", "holborn", "soho", "covent",
    "strand", "victoria", "pimlico", "belgravia", "knightsbridge", "chelsea", "kensington", "fulham", "hammersmith",
    "chiswick", "acton", "ealing", "hanwell", "southall", "greenford", "northolt", "perivale", "brentford", "isleworth",
    "hounslow", "feltham", "twickenham", "teddington", "richmond", "kew", "barnes", "mortlake", "sheen", "putney",
    "roehampton", "wandsworth", "southfields", "earlsfield", "wimbledon", "morden", "merton", "mitcham", "tooting",
    "balham", "clapham", "battersea", "nine", "elms", "vauxhall", "stockwell", "brixton", "kennington", "lambeth",
    "streatham", "norbury", "thornton", "norwood", "dulwich", "herne", "tulse", "camberwell", "peckham", "nunhead",
    "walworth", "southwark", "bermondsey", "rotherhithe", "deptford", "greenwich", "blackheath", "lewisham",
    "catford", "sydenham", "forest", "penge", "anerley", "crystal", "beckenham", "bromley", "orpington",
    "chislehurst", "eltham", "woolwich", "charlton", "plumstead", "thamesmead", "abbey", "erith", "bexley",
    "bexleyheath", "sidcup", "welling", "dartford", "croydon", "purley", "coulsdon", "sutton", "cheam", "carshalton",
    "wallington", "kingston", "surbiton", "tolworth", "chessington", "malden", "worcester", "hampton", "whitton",
    "islington", "highbury", "canonbury", "barnsbury", "angel", "clerkenwell", "farringdon", "barbican", "finsbury",
    "shoreditch", "hoxton", "haggerston", "dalston", "hackney", "homerton", "clapton", "stamford", "stoke",
    "newington", "stroud", "finsbury", "holloway", "archway", "tufnell", "highgate", "hornsey", "crouch", "harringay",
    "haringey", "muswell", "tottenham", "bounds", "palmers", "winchmore", "southgate", "edmonton", "enfield",
    "ponders", "waltham", "cheshunt", "camden", "kentish", "chalk", "farm", "belsize", "hampstead", "primrose",
    "swiss", "cottage", "kilburn", "willesden", "harlesden", "neasden", "cricklewood", "golders", "hendon",
    "colindale", "edgware", "stanmore", "mill", "finchley", "whetstone", "totteridge", "barnet", "cockfosters",
    "harrow", "pinner", "wembley", "kingsbury", "brent", "ruislip", "uxbridge", "hillingdon", "hayes", "stratford",
    "newham", "leyton", "leytonstone", "walthamstow", "chingford", "woodford", "wanstead", "ilford", "redbridge",
    "barking", "dagenham", "romford", "havering", "hornchurch", "upminster", "bow", "poplar", "limehouse", "wapping",
    "stepney", "whitechapel", "aldgate", "bethnal", "docklands", "canary", "wharf", "tower", "hamlets", "beckton",
    "canning", "paddington", "bayswater", "notting", "maida", "vale", "kings", "euston", "st", "pancras", "wood",
    "green", "watford", "borehamwood", "elstree", "bushey", "rickmansworth", "luton", "stevenage", "albans",
    "hemel", "hempstead", "hertford", "harlow", "chelmsford", "southend", "basildon", "brentwood", "billericay",
    "grays", "thurrock", "maidstone", "tunbridge", "wells", "sevenoaks", "gravesend", "crawley", "guildford", "woking",
    "reading", "slough", "windsor", "wycombe", "bracknell", "essex", "kent", "surrey", "sussex", "middlesex",
    "hertfordshire", "herts", "berkshire", "berks", "buckinghamshire", "bucks", "bedfordshire", "beds", "england",
    "uk", "britain", "north", "south", "east", "west", "central", "midlands",
    # UK cities and the home-counties towns branch inboxes are named after (live 16 Dec: leeds@, epsom@, manchester)
    "leeds", "manchester", "birmingham", "liverpool", "bristol", "sheffield", "newcastle", "nottingham", "leicester",
    "coventry", "bradford", "cardiff", "swansea", "glasgow", "edinburgh", "aberdeen", "dundee", "belfast", "oxford",
    "cambridge", "brighton", "hove", "portsmouth", "southampton", "bournemouth", "poole", "exeter", "plymouth", "bath",
    "gloucester", "cheltenham", "swindon", "northampton", "peterborough", "norwich", "ipswich", "colchester", "york",
    "hull", "derby", "wolverhampton", "preston", "blackpool", "bolton", "wigan", "warrington", "chester", "epsom",
    "ewell", "leatherhead", "dorking", "reigate", "redhill", "horsham", "weybridge", "esher", "cobham", "staines",
    "egham", "camberley", "farnborough", "aldershot", "basingstoke", "newbury", "maidenhead", "marlow", "henley",
    "aylesbury", "milton", "keynes", "bedford", "hitchin", "letchworth", "welwyn", "hatfield", "stortford", "saffron",
    "braintree", "witham", "rayleigh", "wickford", "tilbury", "rochester", "chatham", "gillingham", "canterbury",
    "ashford", "folkestone", "dover", "margate", "ramsgate", "tonbridge", "grinstead", "haywards", "worthing",
    "eastbourne", "hastings", "lewes", "chichester", "bognor", "banstead", "caterham", "oxted", "sunbury",
    "shepperton", "ashtead", "cranleigh", "godalming", "farnham", "haslemere", "walton", "hersham", "addlestone",
    "gosport", "ham", "heathfield", "hoddesdon", "mottingham", "stoneleigh", "sudbury", "tadworth", "houston",
    "broxbourne", "ware", "sawbridgeworth", "royston", "harpenden", "berkhamsted", "tring", "radlett", "potters",
    "loughton", "chigwell", "buckhurst", "ongar", "theydon", "ingatestone", "rainham", "purfleet", "stanford",
    "corringham", "benfleet", "hadleigh", "leigh", "westcliff", "shoeburyness", "maldon", "swanley", "westerham",
    "edenbridge", "lingfield", "horley", "uckfield", "wadhurst", "tenterden", "cranbrook", "snodland", "sittingbourne",
    "faversham", "whitstable", "deal", "sandwich", "hythe", "rye", "bexhill", "seaford", "newhaven", "shoreham",
    "lancing", "steyning", "hassocks", "cuckfield", "billingshurst", "petersfield", "alton", "hindhead", "fleet",
    "yateley", "sandhurst", "crowthorne", "wokingham", "twyford", "thatcham", "hungerford", "didcot", "abingdon",
    "wantage", "wallingford", "thame", "bicester", "witney", "banbury", "chesham", "beaconsfield", "gerrards", "iver",
    "datchet", "ascot", "sunningdale", "chertsey", "ottershaw", "byfleet", "oxshott", "claygate", "molesey",
    "ditton", "hanworth", "bedfont", "stanwell", "laleham", "worcester", "malden", "belvedere", "swanscombe",
    "greenhithe", "northfleet", "meopham", "longfield", "wilmington", "crayford", "farningham"}
# place words that are also common first names: a first.last address with one of these is a person (victoria.whitlock@)
_NAME_AND_PLACE = {"victoria", "chelsea", "abbey", "sydney", "florence", "austin", "jordan", "lincoln", "kingsley",
                   "brent", "mason", "preston", "chester", "milton", "devon", "carlton", "clifton", "ashley", "stanley",
                   "harley", "beverley", "shirley", "kingston", "hampton", "lewis", "grant", "wood", "green", "hale",
                   "norbury", "sutton", "richmond", "barnes", "morden", "orpington", "houston", "leigh", "ham"}
# a second word that makes 'Tottenham Hale' / 'Investor Relations' a place or a department, not 'First Surname'
PLACE_TAIL = {"hale", "road", "street", "st", "lane", "green", "hill", "park", "town", "village", "court", "wick",
              "downs", "cross", "common", "heath", "square", "gardens", "garden", "station", "end", "rise", "way",
              "broadway", "high", "central", "north", "south", "east", "west", "office", "offices", "branch", "house",
              "relations", "team", "department", "desk", "centre", "center", "estate", "estates", "lettings", "sales",
              "property", "properties", "homes", "group", "council", "borough", "city", "junction", "bridge", "gate",
              "wharf", "quay", "place", "row", "terrace", "parade", "market", "vale", "valley", "manor", "palace"}
NOT_A_NAME = GENERIC_LOCAL | ROLE_WORDS | PLACE_WORDS | {
    "investor", "investors", "relations", "secretariat", "corporate", "comms", "communications", "pr", "events",
    "partnerships", "development", "developments", "acquisitions", "asset", "assets", "portfolio", "valuations",
    "valuation", "mortgages", "mortgage", "rentals", "landlord", "landlords", "tenant", "tenants", "applicants",
    "buyers", "sellers", "vendors", "branch", "branches", "headoffice", "offices", "frontdesk", "desk", "group",
    "holdings", "ltd", "limited", "company", "solutions", "homes", "emergency", "emergencies", "credit", "control",
    "payable", "receivable", "accountsdept", "enquiries1", "residents", "resident", "leaseholders", "owners",
    "lettingsteam", "salesteam", "admin2", "info1", "help1", "dept", "department", "students", "student", "guest",
    "guests", "stay", "stays", "bookings", "booking", "reservations", "concierge", "facility", "site", "sites",
    "consulting", "consultancy", "consultants", "surveying", "surveyors", "construction", "building", "buildings",
    "cleaning", "associates", "enterprises", "investments", "capital", "realty", "realestate", "agency", "agents",
    "letting", "lettingsdept", "salesdept", "property1", "contracting", "contractors", "admin3", "noreply1",
    "claims", "claim", "features", "feature", "auctions", "auction", "news", "events", "insurance", "insurances",
    "crowborough", "epping", "dubai", "spain", "france", "ireland", "scotland", "wales", "europe", "international",
    "sustainability", "compliance", "governance", "assurance", "security", "accessibility", "maintenance1",
    "logistics", "analytics", "residence", "residences", "conveyancing", "lettingsagency", "quality", "income",
    "progression", "searches", "mortgage", "mortgages", "renewals", "arrears", "deposits", "inventory", "inventories",
    "viewings", "valuer", "valuers", "lettingsmanager", "office1", "office2"}
# B4 16 Dec (R2 round 5, #335 Mylako: its only address valuations@ was stored with first name 'Valuations' and ranked as
# a named person -> a repairs pitch into a valuations inbox). Departments that are never the door for a repairs /
# maintenance pitch: valuations, sales, new homes, viewings / bookings / appointments, tenants / applicants /
# applications, careers / jobs / HR, marketing, mortgages, auctions, accounts / invoices / billing / finance. Their inboxes rank below every other address and are held from cold email (outreach_mail/address_rules);
# none of these words is ever a first name.
WRONG_DEPT = {"valuations", "valuation", "valuer", "valuers", "valuationsteam", "lettingsvaluations", "salesvaluations",
              "sales", "salesteam", "salesdept", "newhomes", "newhome", "newbuild", "newbuilds", "careers", "career",
              "jobs", "recruitment", "recruiting", "vacancies", "hr", "marketing", "mortgages", "mortgage",
              "financialservices", "auctions", "auction", "accounts", "accountsdept", "finance", "invoices", "payments",
              "payroll", "billing",
              # lead 16 Dec (R2: #4032 Circle Residential picked with viewings@ for 17 Dec's first 20 emails)
              "viewings", "viewing", "bookings", "booking", "appointments", "appointment", "tenants", "tenant",
              "applicants", "applicant", "applications", "application", "lettingsapplications", "lettingsapplicants",
              "tenantapplications", "invoice", "accountspayable", "purchaseledger"}
# a department word that marks the inbox whatever else it says (lettings.viewings@, info.bookings@, tenants.help@)
STRONG_DEPT = {"viewings", "viewing", "bookings", "booking", "appointments", "appointment", "tenants", "tenant",
               "applicants", "applicant", "applications", "application", "careers", "career", "jobs", "recruitment",
               "recruiting", "vacancies", "valuations", "valuation", "invoices", "invoice", "billing", "payroll",
               "newhomes"}
# a word that makes a shared inbox a fair door even next to a department word (sales.lettings@, accounts.info@)
GOOD_DOOR = {"info", "enquiries", "enquiry", "office", "hello", "contact", "general", "maintenance", "repairs",
             "management", "pm", "block", "blockmanagement", "propertymanagement", "property", "properties", "lettings",
             "letting", "admin", "reception", "help", "mail"}
NOT_A_NAME |= WRONG_DEPT | {"newhomes", "vacancy", "info", "enquiries", "office", "admin", "reception", "lettings"}

# B6 (16 Dec, research R3 round 5 ALERT): the director rule (checker/officers.py) skipped every place word, so
# victoria@brentviewestates.co.uk (#1355, #28 in the 17 Dec order), victoria@montaguesproperty.com (#4031) and
# victoria@dovesmanagement.co.uk (#4255) were never checked against Companies House officers - but Victoria is a
# common first name. FORENAMES: common UK first names; a mailbox word that is one of them is checked like a name by
# the director rule (held when the officers can't be checked: fail closed), whatever the place lists say. Greetings
# and branch picking still read such a word as a place (in doubt 'Hello,').
FORENAMES = frozenset("""
aaron abbie abigail adam adrian aidan alan albert alex alexander alexandra alfie alice alison amanda amber amelia amy
andrea andrew angela anna anne annie anthony april archie arthur ashley austin barbara barry ben benjamin beth bethany
beverley bill billy bradley brandon brenda brian bridget brooke bruce caitlin callum cameron carl carly carol caroline
carter catherine charles charlie charlotte chelsea chester chloe chris christine christopher clare claire clayton
clifford clifton colin connor craig daisy dale daniel danielle darren david dawn dean debbie deborah denise dennis
derek diana diane dominic donna dorothy douglas dudley dylan edward eleanor elizabeth ella ellie emily emma eric erin
ethan eve evelyn faith finley florence frances francesca frank freddie freya gareth gary gavin gemma george georgia
gerald gillian glenn gloria gordon grace graham grant hannah harley harriet harry harvey hayley hazel heather helen
henry holly hope howard hugh ian imogen india isaac isabel isabella isla ivy jack jackie jacob jake james jamie jane
janet jasmine jason jay jean jeff jennifer jenny jeremy jessica jill joan joanne joe john jonathan jordan joseph joshua
joy joyce judith julia julie june karen kate katherine kathleen katie kay keith kelly kenneth kent kerry kevin kim
kingsley kingston kirsty laura lauren lee leo leon lesley leslie lewis lily lincoln linda lindsay lisa logan louis
louise lucas lucy luke lydia lynn madison maisie malcolm marcus margaret maria marie marion mark martin mary matthew
maureen max megan melissa melvin michael michelle milton miranda molly morgan nancy natalie nathan neil nicholas nicola
nigel noah norman oliver olivia oscar owen paige pamela patricia patrick paul pauline penny peter philip phoebe
poppy preston rachel ralph rebecca richard rita robert robin rose rosie ross roy ruby russell ruth ryan sally samantha
samuel sandra sarah scarlett scott sean shane sharon shaun sheila shelley shirley simon sophie stacey stanley stella
stephanie stephen steven stewart stuart summer susan sydney tara terry theo thomas tina toby tom tony tracey trevor
tyler valerie vanessa victoria vincent violet wayne wendy wesley william winston yvonne zoe
brent angel kenton langley harlow leyton richmond
""".split())                 # REVIEW1 S2: brent / angel / kenton / langley / harlow / leyton / richmond are first names too

# REVIEW1 N5: common UK surnames - a one-word mailbox that is one of them (hayes@, walton@, sutton@) may be a
# director's surname, so the director rule checks it like a name whatever the place lists say (first names and
# surnames win over places).
SURNAMES = frozenset("""
smith jones williams taylor brown davies evans wilson thomas johnson roberts robinson thompson wright walker white
edwards hughes green hall lewis harris clarke patel jackson wood turner martin cooper hill ward morris moore clark
lee king baker harrison morgan allen james scott phillips watson davis parker price bennett young griffiths mitchell
kelly cook carter richardson bailey collins bell shaw murphy miller cox richards khan marshall anderson simpson ellis
adams singh begum wilkinson foster chapman powell webb rogers gray mason ali hunt hussain campbell matthews owen
palmer holmes mills barnes knight lloyd butler russell barker fisher stevens jenkins murray dixon harvey graham
pearson ahmed fletcher walsh kaur gibson howard andrews stewart elliott reynolds saunders payne fox ford pearce day
brooks west lawrence cole atkinson bradley spencer gill dawson ball burton o'brien watts rose booth perry ryan grant
wells armstrong francis rees hayes hart hudson newman barrett webster hunter gregory carr lowe page marsh riley dunn
woods parsons berry stone reid holland hawkins harding porter robertson newton oliver reed kennedy williamson bird
gardner shah dean lane cooke bates henderson parry burgess bishop walton burns nicholson shepherd ross cross long
freeman warren nicholls hamilton byrne sutton mcdonald yates hodgson robson curtis hopkins o'connor harper coleman
watkins moss mccarthy chambers o'neill griffin sharp hardy wheeler potter osborne johnston gordon doyle wallace
george jordan hutchinson rowe burke may pritchard gilbert willis higgins read miles stevenson stephenson hammond
arnold buckley walters hewitt barber nelson slater austin sullivan whitehead mann frost lambert stephens blake akhtar
lynch goodwin barton woodward thomson cunningham quinn barnett baxter bibi clayton nash greenwood jennings holt
kemp poole gallagher bond stokes tucker davidson fowler heath norman middleton lawson banks french stanley jarvis
gibbs ferguson hayward carroll douglas dickinson todd barlow peters lucas knowles hartley miah simmons morton
alexander field morrison norris townsend preston hancock thornton baldwin burrows briggs storey pike holloway
bedford crawley windsor ashford kingston richmond hampton lancaster chester lincoln milton norton ashley hastings
""".replace("'", "").split())

# Our area's districts and towns (Ray's 'London and about an hour around it') read as branch / place mailboxes, so a
# branch inbox never needs a Companies House call (R3 round 5: wendover@, gideapark@, blackstock@, eastcote@,
# marshalswick@, abbots@ were held or switched for 'officers can't be checked'). Never a first name: FORENAMES win.
AREA_DISTRICTS = {
    "wendover", "gidea", "gideapark", "blackstock", "eastcote", "marshalswick", "abbots", "abbotslangley",
    "amersham", "chesham", "missenden", "beaconsfield", "gerrards", "gerrardscross", "marlow", "princesrisborough",
    "tring", "berkhamsted", "harpenden", "redbourn", "wheathampstead", "hatfield", "welwyn", "hertford", "ware",
    "bishopsstortford", "sawbridgeworth", "hoddesdon", "cheshunt", "broxbourne", "potters", "pottersbar", "radlett",
    "bushey", "borehamwood", "elstree", "rickmansworth", "chorleywood", "croxley", "kingslangley", "hemel",
    "hemelhempstead", "ruislip", "northwood", "pinner", "ickenham", "hillingdon", "uxbridge", "hayes", "northolt",
    "greenford", "perivale", "hanwell", "southall", "hounslow", "isleworth", "feltham", "ashford", "staines",
    "sunbury", "shepperton", "egham", "virginiawater", "weybridge", "walton", "hersham", "esher", "cobham", "molesey",
    "surbiton", "tolworth", "worcesterpark", "cheam", "sutton", "carshalton", "wallington", "purley", "coulsdon",
    "caterham", "warlingham", "oxted", "redhill", "reigate", "banstead", "epsom", "ewell", "leatherhead", "dorking",
    "orpington", "petts", "pettswood", "chislehurst", "sidcup", "bexleyheath", "welling", "erith", "dartford",
    "swanley", "sevenoaks", "westerham", "tonbridge", "gravesend", "upminster", "hornchurch", "romford", "rainham",
    "dagenham", "barkingside", "chigwell", "loughton", "buckhurst", "buckhursthill", "woodford", "wanstead", "leyton",
    "walthamstow", "chingford", "enfield", "southgate", "palmersgreen", "edmonton", "tottenham", "muswell",
    "crouchend", "hornsey", "highgate", "archway", "holloway", "stroudgreen", "finsbury", "finchley", "whetstone",
    "totteridge", "mill", "millhill", "edgware", "stanmore", "kenton", "wembley", "harrow", "kingsbury", "neasden",
    "willesden", "kilburn", "cricklewood", "hendon", "colindale", "brentwood", "billericay", "wickford", "basildon",
    "rayleigh", "hockley", "benfleet", "grays", "tilbury", "ongar", "epping", "harlow", "ingatestone", "chelmsford",
    "maidstone", "crawley", "horsham", "guildford", "woking", "camberley", "bracknell", "ascot", "windsor", "maidenhead",
    "slough", "langley", "iver", "aylesbury", "highwycombe", "wycombe", "luton", "dunstable", "stevenage", "hitchin",
    "letchworth", "baldock", "stalbans", "watford", "basingstoke", "reading", "wokingham", "cranleigh", "godalming",
    "farnham", "haslemere", "northampton", "bedford", "southend", "leighonsea", "shoeburyness", "canvey"}
PLACE_WORDS |= AREA_DISTRICTS - FORENAMES
# role words that are never a person: no Companies House call needed for them (R3 round 5)
NEVER_A_NAME = {"greetings", "justask", "ask", "wewillhelp", "hey", "csinfo", "connect", "help",
                "helpdesk", "askus", "talk", "chat"}
NOT_A_NAME |= (AREA_DISTRICTS - FORENAMES) | NEVER_A_NAME
# REVIEW1 N1: 'cs' / 'hi' can be a person's initials (cs@ = Chris Smith): a role only as the WHOLE mailbox (cs@, hi@)
EXACT_ROLE_LOCAL = {"cs", "hi"}
NOT_A_NAME -= EXACT_ROLE_LOCAL
# REVIEW1 S2: words that are roles / departments only (never a place, never a person's name) - in an address of 2+
# parts (j.hayes@, sarah.walton@) every part must be one of these for it to be no person
ROLE_ONLY = NOT_A_NAME - PLACE_WORDS - AREA_DISTRICTS - FORENAMES


def wrong_department(email: str | None) -> bool:
    """valuations@ / sales@ / sales1@ / new.homes@ / careers@ / accounts@ ...: a department inbox that is never the
    door for a repairs pitch. A person's address is not one (john.sales@: the first part is a name); an inbox that also
    names a fair door is not one (sales.lettings@, accounts.info@)."""
    local = (email or "").split("@")[0].lower()
    toks = [re.sub(r"\d+$", "", t) for t in re.split(r"[._+-]", local) if t and not t.isdigit()]
    toks = [t for t in toks if t]
    if not toks:
        return False
    if "".join(toks) in WRONG_DEPT or any(t in STRONG_DEPT for t in toks):
        return True
    return toks[0] in WRONG_DEPT and not any(t in GOOD_DOOR for t in toks)


# department-style endings first names (almost) never have: fundraising, decoration, sustainability, management...
_NOT_NAME_END = re.compile(r"(?:tions?|sions?|ments?|ships?|ness|ology)$")      # never -ence / -ity: Florence, Felicity


def _placey(tok: str) -> bool:
    """'tottenham', 'muswellhill', 'walthamcross', 'headoffice': a place / branch / department, not a person."""
    t = (tok or "").lower()
    if not t or t in NOT_A_NAME or _NOT_NAME_END.search(t) or (len(t) >= 8 and t.endswith("ing")):
        return True
    for p in PLACE_WORDS | {"head", "main", "city", "town"}:
        if len(p) >= 3 and t.startswith(p) and len(t) > len(p):
            rest = t[len(p):]
            if rest in PLACE_TAIL or rest in PLACE_WORDS or rest in NOT_A_NAME:
                return True
    return False


def not_a_person(word: str | None, places=()) -> bool:
    """A place, borough, town, role or department word (or one of `places`, the tunables' boroughs and towns)."""
    t = re.sub(r"[^a-z]", "", (word or "").lower())
    return not t or _placey(t) or t in {re.sub(r"[^a-z]", "", p.lower()) for p in places}


def cut_place(email: str | None) -> str | None:
    """BLOCKB 16 Dec (R2 round 4: 'troudgreen@davidandrew.co.uk' for the Stroud Green branch): a one-word mailbox that
    is a place / branch / department word minus its first letter - cut short when it was read from the page, so it
    would bounce. -> the word it was cut from, or None. A mailbox that is itself such a word is fine."""
    local = (email or "").split("@")[0].lower()
    if not re.fullmatch(r"[a-z]{4,30}", local) or _placey(local):
        return None
    for c in "abcdefghijklmnopqrstuvwxyz":
        if _known_word(c + local):
            return c + local
    return None


def _known_word(t: str) -> bool:
    """A word on our lists - a place / branch / role / department word, or a place compound ('stroudgreen') - not
    merely word-shaped: _placey's '-ing' / '-tion' endings would make 'a' + 'housing' a 'word' (live 16 Dec:
    housing@karibu.org.uk was flagged as 'ahousing' cut short)."""
    if t in NOT_A_NAME:
        return True
    for p in PLACE_WORDS | {"head", "main", "city", "town"}:
        if len(p) >= 3 and t.startswith(p) and len(t) > len(p):
            rest = t[len(p):]
            if rest in PLACE_TAIL or rest in PLACE_WORDS or rest in NOT_A_NAME:
                return True
    return False


def branch_inbox(email: str | None, places=()) -> bool:
    """A branch / department inbox named after a place or a team (tottenham@, muswellhill@, investor.relations@).
    The first part decides: peter.wood@ / lisa.barnes@ are people (a surname may be a place)."""
    local = (email or "").split("@")[0].lower()
    toks = [t for t in re.split(r"[._+-]", local) if t and not t.isdigit()]
    return bool(toks) and not_a_person(toks[0], places)


def person_first_name(name: str | None, email: str | None = None, places=()) -> str | None:
    """The first name to greet, only when it is a real person's: never a place / borough / role / department word,
    never from a branch or department inbox; in doubt None ('Hello,')."""
    n = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z'\-]{1,30}", n):
        return None
    toks = [t for t in re.split(r"[._+-]", (email or "").split("@")[0].lower()) if t and not t.isdigit()]
    first_last = len(toks) >= 2 and toks[0] == n.lower() and toks[1] not in NOT_A_NAME
    if not (first_last and n.lower() in _NAME_AND_PLACE):          # victoria.whitlock@ is a person, victoria@ isn't
        if not_a_person(n, places) or (email and branch_inbox(email, places)):
            return None
    return n[:1].upper() + n[1:]


def place_names(ctx) -> list[str]:
    """Word tokens of the tunables' boroughs and towns (areas.boroughs / areas.towns), for not_a_person()."""
    out: list[str] = []
    try:
        for k in ("boroughs", "towns"):
            for p in ctx.tunables.get("areas", k, default=[]) or []:
                out += [w for w in re.split(r"[^A-Za-z]+", str(p)) if len(w) >= 3
                        and w.lower() not in ("and", "the", "upon", "city")]
    except Exception:          # noqa: BLE001 - no tunables: the built-in list only
        pass
    return out
