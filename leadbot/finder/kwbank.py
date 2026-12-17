"""KEYWORDS 17 Dec - a much wider keyword bank for the search finders (Ray 13:34 UK: "do research about which companies
will give us leads and always jobs so find new keywords"; the AI firm search raised to $600 a month / 350 runs a day).

Live (diag kw-ev1/kw-ev2, 17 Dec 13:44 UTC): the AI firm search (finder/claude_search.py) had 12 firm types x 77 places
= 924 pairs; 94 runs done, and 6 of the 12 types were skipped for good after two mostly-known runs - at 350 runs a day
it would run out in about a day. This bank gives it (and Brave, finder/brave.py via keywords.seed) many more
firm types x places, all inside the segments the checker accepts today (core, finders, operators, event_driven).

- PLACES: London neighbourhoods by borough ('Clapham, London'), then extra towns within an hour that sit in the postcode
  areas the checker accepts (checker/rules.py NEAR, never OUT_DISTRICTS). A neighbourhood that has the same name as a
  borough or town is left out (that search already exists).
- CLAUDE_TYPES: (key, what the prompt asks for, firm_type stored, segment, prior form-capable firms per run). Priors
  come from what the live data measured (kw-ev2: claude_ws EICR 0.71, lettings & PM 0.6, asbestos 0.5, estate managers
  0.2, fire risk 0.15, serviced accommodation / housing associations / block managers / RMC 0); new types get the
  family's prior. claude_search.type_scores() replaces a prior with the measured rate as runs come in.
- NEW_SEGMENT_TYPES: kinds of buyer the checker does NOT accept today (nurseries, dental groups, gyms, academy trusts,
  co-working, hotels have no segment). OFF (limits finder.keyword_bank.new_segments): searching for them only makes
  rejects until Ray says yes and the checker gets a rule. OPEN DECISION.
- SUBCONTRACT_TYPES / BRAVE_SUBCONTRACT (SOURCES-ON 17 Dec; Ray 14:26 UK 'yes target'): maintenance / FM contractors
  that SUBCONTRACT, segment 'subcontract_partner', only while limits contact_rules.subcontract_lane is on (not behind
  new_segments). The checker takes these types in: COMPETITOR_RE names 'facilities management' / 'maintenance company /
  contractor / services', and checker/subcontract.judge (at the competitor reject, or for a firm the finder already
  marked 'subcontract_partner') keeps only firms that give work out - never one-man / consumer traders or the big FM /
  main contractors (BIG_FM).
- norm_key(): the de-duplication key ('EICR testing in St Albans' == 'EICR testing company St Albans'): a search whose
  key already ran on claude_ws or Brave is never paid for again.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- places
# Neighbourhoods by borough (London Plan town centres + well-known districts). Names only; the borough and town names
# themselves are already places of their own.
NEIGHBOURHOODS: dict[str, list[str]] = {
    "Barking and Dagenham": ["Barking", "Dagenham", "Chadwell Heath", "Becontree"],
    "Barnet": ["Finchley", "Hendon", "Edgware", "Golders Green", "Mill Hill", "Whetstone", "East Barnet",
               "Totteridge", "Colindale", "Cricklewood", "New Southgate", "Hampstead Garden Suburb"],
    "Bexley": ["Bexleyheath", "Sidcup", "Welling", "Erith", "Crayford", "Belvedere", "Blackfen"],
    "Brent": ["Wembley", "Kilburn", "Willesden", "Harlesden", "Kingsbury", "Kensal Rise", "Queen's Park",
              "Neasden", "Dollis Hill", "Alperton", "Stonebridge"],
    "Bromley": ["Beckenham", "Orpington", "Chislehurst", "Penge", "West Wickham", "Hayes (Kent)",
                "Petts Wood", "Biggin Hill", "Shortlands", "Anerley"],
    "Camden": ["Hampstead", "Kentish Town", "Camden Town", "Holborn", "Bloomsbury", "West Hampstead",
               "Swiss Cottage", "Belsize Park", "Primrose Hill", "King's Cross", "Highgate", "Gospel Oak",
               "Fitzrovia"],
    "City of London": ["Barbican", "Farringdon", "Aldgate", "Moorgate", "Smithfield"],
    "Croydon": ["Purley", "Coulsdon", "Thornton Heath", "Norbury", "South Norwood", "Addiscombe",
                "Selsdon", "Sanderstead", "Shirley", "New Addington", "Upper Norwood", "Kenley"],
    "Ealing": ["Acton", "Southall", "Hanwell", "Greenford", "Northolt", "Perivale", "West Ealing",
               "Ealing Broadway", "Pitshanger"],
    "Enfield": ["Edmonton", "Southgate", "Palmers Green", "Winchmore Hill", "Enfield Town", "Ponders End",
                "Cockfosters", "Bush Hill Park", "Enfield Highway"],
    "Greenwich": ["Woolwich", "Eltham", "Blackheath", "Charlton", "Thamesmead", "Plumstead", "Abbey Wood",
                  "Kidbrooke", "Greenwich Peninsula", "Westcombe Park"],
    "Hackney": ["Dalston", "Stoke Newington", "Hoxton", "Shoreditch", "Homerton", "Clapton", "Hackney Wick",
                "Stamford Hill", "London Fields", "De Beauvoir"],
    "Hammersmith and Fulham": ["Hammersmith", "Fulham", "Shepherd's Bush", "Parsons Green", "White City",
                               "East Acton", "Brook Green", "Sands End"],
    "Haringey": ["Tottenham", "Wood Green", "Crouch End", "Muswell Hill", "Hornsey", "Highgate Village",
                 "Seven Sisters", "Harringay", "Bounds Green", "Stroud Green"],
    "Harrow": ["Pinner", "Stanmore", "Wealdstone", "Rayners Lane", "South Harrow", "Harrow on the Hill",
               "North Harrow", "Kenton", "Hatch End"],
    "Havering": ["Romford", "Hornchurch", "Upminster", "Rainham", "Harold Wood", "Harold Hill", "Collier Row",
                 "Elm Park", "Gidea Park"],
    "Hillingdon": ["Uxbridge", "Hayes", "Ruislip", "Northwood", "West Drayton", "Ickenham", "Eastcote",
                   "Yiewsley", "Harefield", "Hillingdon Heath"],
    "Hounslow": ["Chiswick", "Brentford", "Isleworth", "Feltham", "Hanworth", "Osterley", "Cranford",
                 "Heston", "Bedfont"],
    "Islington": ["Highbury", "Holloway", "Angel", "Archway", "Clerkenwell", "Canonbury", "Barnsbury",
                  "Finsbury Park", "Tufnell Park", "Upper Holloway"],
    "Kensington and Chelsea": ["Chelsea", "Kensington", "Notting Hill", "South Kensington", "Earl's Court",
                               "North Kensington", "Holland Park", "Knightsbridge", "Ladbroke Grove"],
    "Kingston upon Thames": ["Surbiton", "New Malden", "Chessington", "Tolworth", "Norbiton", "Berrylands",
                             "Kingston Vale"],
    "Lambeth": ["Brixton", "Clapham", "Streatham", "Stockwell", "Vauxhall", "Kennington", "West Norwood",
                "Herne Hill", "Tulse Hill", "Waterloo", "Oval", "Brixton Hill"],
    "Lewisham": ["Catford", "Deptford", "Forest Hill", "Sydenham", "Lee (Lewisham)", "Brockley", "New Cross",
                 "Blackheath Village", "Hither Green", "Ladywell", "Grove Park", "Downham"],
    "Merton": ["Wimbledon", "Mitcham", "Morden", "Raynes Park", "Colliers Wood", "South Wimbledon",
               "Wimbledon Park", "Merton Park"],
    "Newham": ["Stratford", "East Ham", "West Ham", "Canning Town", "Forest Gate", "Plaistow", "Beckton",
               "Manor Park", "Custom House", "Royal Docks", "Silvertown"],
    "Redbridge": ["Ilford", "Woodford", "Wanstead", "Gants Hill", "Barkingside", "Seven Kings", "Goodmayes",
                  "South Woodford", "Clayhall"],
    "Richmond upon Thames": ["Richmond", "Twickenham", "Teddington", "Barnes", "Kew", "East Sheen",
                             "Hampton", "Whitton", "Ham (Richmond)", "Mortlake", "St Margarets"],
    "Southwark": ["Peckham", "Bermondsey", "Camberwell", "Dulwich", "Rotherhithe", "Walworth", "Elephant and Castle",
                  "London Bridge", "Nunhead", "East Dulwich", "Canada Water", "Surrey Quays"],
    "Sutton": ["Cheam", "Carshalton", "Wallington", "Belmont", "Worcester Park", "Hackbridge", "Rosehill"],
    "Tower Hamlets": ["Whitechapel", "Bethnal Green", "Bow", "Poplar", "Canary Wharf", "Wapping", "Limehouse",
                      "Mile End", "Stepney", "Isle of Dogs", "Spitalfields", "Shadwell"],
    "Waltham Forest": ["Walthamstow", "Leyton", "Leytonstone", "Chingford", "Highams Park", "Wood Street",
                       "Lea Bridge"],
    "Wandsworth": ["Battersea", "Putney", "Tooting", "Balham", "Earlsfield", "Southfields", "Roehampton",
                   "Nine Elms", "Wandsworth Town", "Clapham Junction"],
    "Westminster": ["Marylebone", "Mayfair", "Pimlico", "Paddington", "Victoria", "Soho", "Bayswater",
                    "St John's Wood", "Maida Vale", "Belgravia", "Covent Garden", "Queensway", "Westbourne Park"],
}

# Towns within about an hour, in postcode areas the checker accepts (rules.NEAR; none in rules.OUT_DISTRICTS) and not
# already in tunables areas.towns.
EXTRA_TOWNS = ["Harpenden", "Dunstable", "Letchworth Garden City", "Baldock", "Ware", "Hoddesdon", "Potters Bar",
               "Borehamwood", "Bushey", "Rickmansworth", "Berkhamsted", "Tring", "Chesham", "Aylesbury", "Marlow",
               "Gerrards Cross", "Wokingham", "Camberley", "Farnham", "Godalming", "Horsham", "East Grinstead",
               "Dorking", "Horley", "Caterham", "Oxted", "Westerham", "Edenbridge", "Swanley", "Gillingham (Kent)",
               "Sittingbourne", "West Malling", "Billericay", "Wickford", "Rayleigh", "Leigh-on-Sea", "Canvey Island",
               "Chipping Ongar", "Witham", "Maldon", "Egham", "Ashford (Surrey)", "Sunbury-on-Thames",
               "Walton-on-Thames", "Esher", "Cobham", "Banstead", "Addlestone", "Chertsey", "Ascot", "Sandhurst",
               "Crowthorne", "Sawbridgeworth", "Burgess Hill", "Haywards Heath", "Hertford Heath"]

LONDON_SUFFIX = ", London"


def _clean(name: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", name).strip()


def places(tunables) -> list[tuple[str, int]]:
    """(place label, band) for the bank: band 3 = outer-London neighbourhoods, 4 = inner-London neighbourhoods,
    5 = extra towns. Labels: 'Clapham, London' (the prompt says 'in or near Clapham, London, England'); towns as they
    are. Names that are already a borough / town (or repeat) are left out."""
    from .claude_search import INNER
    boroughs = list(tunables.get("areas", "boroughs", default=[]) or [])
    towns = list(tunables.get("areas", "towns", default=[]) or [])
    have = {_clean(x).lower() for x in boroughs + towns}
    out, seen = [], set(have)
    for inner in (False, True):
        for b in boroughs:
            if (b in INNER) != inner:
                continue
            for n in NEIGHBOURHOODS.get(b, []):
                key = n.lower()
                if key in seen or _clean(n).lower() in have:
                    continue
                seen.add(key)
                out.append((n + LONDON_SUFFIX, 4 if inner else 3))
    for t in EXTRA_TOWNS:
        key = t.lower()
        if key not in seen and _clean(t).lower() not in have:
            seen.add(key)
            out.append((t, 5))
    return out


def city_of(area: str) -> str:
    """The user_location city for a place label: 'London' for a London neighbourhood, else the place itself."""
    return "London" if area.endswith(LONDON_SUFFIX) else _clean(area)


# ---------------------------------------------------------------- firm types (accepted segments only)
# (key, what the prompt asks for, firm_type stored, segment, prior form-capable firms per run)
CLAUDE_TYPES = [
    # finders: the best measured rate AND the best reply rate (3 positive per 100 contacted; the bot's one real job
    # came from a damp & mould firm; Ray's inbox jobs from fire-risk / fire-door firms)
    ("landlord safety certificates", "landlord safety certificate companies (EICR, EPC, emergency lighting and fire "
     "alarm testing for landlords and letting agents)", "landlord safety testing company", "finders", 0.5),
    ("electrical testing", "electrical testing and inspection companies (EICR and periodic inspection reports for "
     "rented homes and blocks of flats)", "EICR testing company", "finders", 0.5),
    ("asbestos management", "asbestos management survey and consultancy companies", "asbestos surveyors", "finders",
     0.4),
    ("damp and mould", "damp and mould survey and inspection companies (not damp-proofing contractors)",
     "damp and mould surveyors", "finders", 0.4),
    ("trace and access", "trace and access leak detection companies (escape of water and insurance claims)",
     "leak detection specialists", "finders", 0.35),
    ("EPC assessors", "domestic energy assessors and EPC companies for landlords", "EPC assessor", "finders", 0.35),
    ("building surveyors", "independent chartered building surveying practices (condition surveys, schedules of "
     "dilapidations, Section 20 works)", "building surveyor", "finders", 0.3),
    ("fire safety consultants", "independent fire safety consultants for blocks of flats, HMOs and landlords",
     "fire safety consultant", "finders", 0.3),
    ("fire risk for flats", "fire risk assessment companies that assess blocks of flats and HMOs (type 1-4 FRAs)",
     "fire risk assessors", "finders", 0.3),
    ("party wall surveyors", "party wall surveyors", "building surveyor", "finders", 0.25),
    ("health and safety consultants", "health and safety consultancies for landlords, managing agents and property "
     "owners", "health and safety consultant", "finders", 0.2),
    ("drain surveys", "CCTV drain survey companies (surveys and reports, not drain repair contractors)",
     "drainage CCTV firm", "finders", 0.2),
    ("fire door surveys", "fire door survey and inspection companies (FDIS inspectors)", "fire door inspection company",
     "finders", 0.2),
    # core: lettings / property managers that look after homes (measured 0.6 for lettings & PM; Ray's inbox jobs)
    ("letting agents with management", "independent letting agents that offer full property management for landlords",
     "lettings and property management", "core", 0.5),
    ("estate and letting agents", "independent estate and letting agents with a lettings and property management "
     "department", "lettings and property management", "core", 0.4),
    ("residential property managers", "independent residential property management companies",
     "estate / property management company", "core", 0.35),
    ("student and HMO lettings", "student lettings and HMO letting and management agents",
     "lettings and property management", "core", 0.3),
    ("portfolio landlords", "family-run property companies that own and manage their own residential lettings "
     "portfolio", "property company that lets its own homes", "core", 0.25),
    ("commercial property managers", "commercial property management companies (offices, shops and mixed-use "
     "buildings with flats above)", "property management firm", "core", 0.15),
    ("supported housing", "supported housing and supported living providers that are registered companies",
     "supported / social housing provider", "core", 0.15),
    ("leasehold managers", "leasehold and service charge management companies", "block management company", "core",
     0.1),
    ("almshouse charities", "almshouse charities and their clerks (charities that run almshouse homes)",
     "small housing association / almshouse", "core", 0.1),
    ("housing co-ops and TMOs", "housing co-operatives and tenant management organisations",
     "small housing association / almshouse", "core", 0.1),
    ("retirement housing managers", "retirement and sheltered housing management companies",
     "estate / property management company", "core", 0.1),
    ("build to rent", "build-to-rent and private rented sector (PRS) operators with their own residential buildings",
     "estate / property management company", "core", 0.05),
    # event-driven: repair work after claims
    ("loss assessors", "loss assessors and public loss adjusters for property insurance claims", "loss assessor",
     "event_driven", 0.15),
    ("claims repair managers", "property insurance claims management and repair management companies",
     "insurance claims management firm", "event_driven", 0.15),
    ("restoration", "fire and flood damage restoration companies", "restoration firm", "event_driven", 0.15),
    ("block insurance brokers", "insurance brokers for blocks of flats, landlords and property owners",
     "insurance broker", "event_driven", 0.1),
    # operators (segment weight 0.2; serviced accommodation measured 0 in 13 runs)
    ("short-let managers", "short-let and serviced apartment management companies", "serviced accommodation operator",
     "operators", 0.1),
    ("student accommodation", "independent student accommodation (PBSA) providers", "PBSA operator", "operators",
     0.1),
    ("care home groups", "independent care home and nursing home groups", "care home", "operators", 0.1),
    ("independent schools", "independent schools and prep schools", "independent school", "operators", 0.1),
    ("co-living operators", "co-living operators", "co-living operator", "operators", 0.05),
]

# Priors for the 12 original claude_search types (measured kw-ev2, 17 Dec; leak detection / fire door from Brave).
OLD_PRIORS = {"EICR testing": 0.71, "lettings & PM": 0.6, "asbestos surveys": 0.5, "damp surveyors": 0.4,
              "leak detection": 0.3, "estate managers": 0.2, "fire door inspection": 0.2, "fire risk assessors": 0.15,
              "block managers": 0.05, "RMC/RTM agents": 0.05, "serviced accommodation": 0.0,
              "housing associations": 0.0}

# Contractors that SUBCONTRACT (SOURCES-ON 17 Dec): only while limits contact_rules.subcontract_lane is on. Segment
# 'subcontract_partner' = checker/subcontract.SEGMENT, so the checker runs the subcontract judge on what they find.
SUB_SEGMENT = "subcontract_partner"
SUBCONTRACT_TYPES = [
    ("FM firms that subcontract", "small and medium facilities management companies that subcontract building repairs "
     "and maintenance (not the national FM groups)", "facilities management company", SUB_SEGMENT, 0.1),
    ("maintenance firms that subcontract", "building maintenance contractors with their own commercial and residential "
     "clients that use subcontractors", "maintenance contractor (subcontracts)", SUB_SEGMENT, 0.1),
]

# Kinds of buyer the checker does NOT accept today - OFF (limits finder.keyword_bank.new_segments); Ray's OK + a
# checker rule first. Segment 'new:<kind>' so nothing mixes with the live segments.
NEW_SEGMENT_TYPES = [
    ("nursery groups", "day nursery groups (several nurseries)", "nursery group", "new:nursery", 0.1),
    ("dental groups", "private dental practice groups", "dental group", "new:dental", 0.1),
    ("gym operators", "independent gym and fitness club operators", "gym operator", "new:gym", 0.1),
    ("academy trusts", "multi-academy trusts and their estates teams", "academy trust", "new:academy", 0.05),
    ("co-working operators", "independent co-working and serviced office operators", "co-working operator",
     "new:coworking", 0.1),
    ("hotels", "independent hotels and guest houses", "hotel", "new:hotel", 0.05),
    ("restaurant groups", "independent restaurant and bar groups", "restaurant group", "new:hospitality", 0.05),
]
ACCEPTED = ("core", "finders", "operators", "event_driven")


def subcontract_on(limits) -> bool:
    """limits contact_rules.subcontract_lane (the checker keeps contractors that subcontract only while it is on)."""
    try:
        return bool(limits.get("contact_rules", "subcontract_lane", default=False)) if limits is not None else False
    except Exception:                                            # noqa: BLE001
        return False


def accepted(limits) -> tuple[str, ...]:
    """Segments the checker accepts with these limits: ACCEPTED (+ 'subcontract_partner' while that lane is on)."""
    return ACCEPTED + ((SUB_SEGMENT,) if subcontract_on(limits) else ())


def settings(limits) -> dict:
    try:
        got = dict(limits.get("finder", "keyword_bank", default={}) or {})
    except Exception:                                            # noqa: BLE001
        got = {}
    return {"claude": bool(got.get("claude", False)), "brave": bool(got.get("brave", False)),
            "new_segments": bool(got.get("new_segments", False)),
            "brave_per_seed": int(got.get("brave_per_seed", 4000) or 0)}


def claude_types(limits) -> list[tuple]:
    """Bank rows in claude_search.TYPES shape (key, text, firm_type, segment, tier); tier = 0 (the order comes from
    claude_search.type_scores)."""
    s = settings(limits)
    rows = list(CLAUDE_TYPES) + (list(SUBCONTRACT_TYPES) if subcontract_on(limits) else []) + \
        (list(NEW_SEGMENT_TYPES) if s["new_segments"] else [])
    return [(k, txt, ft, seg, 0) for k, txt, ft, seg, _p in rows]


def prior(type_key: str) -> float:
    for k, _t, _f, _s, p in CLAUDE_TYPES + SUBCONTRACT_TYPES + NEW_SEGMENT_TYPES:
        if k == type_key:
            return p
    return OLD_PRIORS.get(type_key, 0.2)


# ---------------------------------------------------------------- de-duplication
_STOP = {"in", "near", "of", "the", "and", "for", "a", "an", "ltd", "limited", "company", "companies", "firm",
         "firms", "specialist", "specialists", "service", "services", "london", "uk", "england", "contact", "us",
         "agency", "agencies", "or", "to", "with", "by", "&"}


def _stem(t: str) -> str:
    for suf, rep in (("ies", "y"), ("sses", "ss"), ("s", "")):
        if len(t) > 3 and t.endswith(suf) and not t.endswith("ss"):
            return t[: -len(suf)] + rep
    return t


def norm_key(query: str) -> str:
    """'EICR testing in St Albans' and 'EICR testing company St Albans' give the same key."""
    q = (query or "").lower().replace("&", " and ")
    toks = [_stem(t) for t in re.findall(r"[a-z0-9']+", q) if t not in _STOP]
    return " ".join(sorted(t for t in toks if t and t not in _STOP))


def run_keys(db) -> set[str]:
    """Keys of every search query that already ran on a paid / shared search engine (claude_ws, Brave, Places)."""
    try:
        rows = db.all("SELECT query FROM keywords WHERE source IN ('claude_ws','brave','places') AND runs>0")
    except Exception:                                            # noqa: BLE001
        return set()
    return {norm_key(r["query"]) for r in rows}


# ---------------------------------------------------------------- Brave keyword rows
# (template, segment, prior form-capable firms per search). Measured 17 Dec (kw-ev2): Brave finders templates 13
# form-ready firms from 14 searches (leak detection Woking 4, EICR Beaconsfield 2 ...), core 17 from 67 (lettings and
# property management / residential property management by postcode district best), event-driven / operators /
# sellers 0. Only phrases with prior >= BRAVE_MIN_PRIOR get rows (a long tail of weak rows would take most picks in
# keywords.pick's weighted draw); weight = segment weight x (prior / 0.3) ** 2.
BRAVE_PHRASES = [
    # the measured winners, now also in every neighbourhood / extra town
    ("leak detection company {area}", "finders", 0.9),
    ("EICR testing company {area}", "finders", 0.7),
    ("fire risk assessment company {area}", "finders", 0.5),
    ("asbestos survey company {area}", "finders", 0.5),
    ("fire door inspection {area}", "finders", 0.4),
    ("lettings and property management {area}", "core", 0.45),
    ("residential property management {area}", "core", 0.35),
    # new phrasings in the words these firms use on their own sites
    ("landlord safety certificates {area}", "finders", 0.5),
    ("electrical testing company {area}", "finders", 0.5),
    ("trace and access leak detection {area}", "finders", 0.45),
    ("damp and mould survey {area}", "finders", 0.4),
    ("asbestos management survey {area}", "finders", 0.4),
    ("EPC assessor {area}", "finders", 0.35),
    ("fire safety consultant {area}", "finders", 0.3),
    ("party wall surveyor {area}", "finders", 0.25),
    ("letting agent property management {area}", "core", 0.4),
    ("landlord services fully managed {area}", "core", 0.3),
    ("student lettings agent {area}", "core", 0.25),
    ("HMO letting agent {area}", "core", 0.25),
]
# Exact phrases a firm that keeps an approved-contractor list writes on its own pages (Ray: 'approved contractor',
# 'maintenance partner', 'reactive repairs', 'planned preventative maintenance'); boroughs + towns only, ON TRIAL
# (retired by keywords.retire like any row: 4 runs and no form firm).
BRAVE_SITE_WORDS = [
    ('"approved contractors" "property management" {area}', "core", 0.3),
    ('"our contractors" "block management" {area}', "core", 0.25),
    ('"maintenance team" "letting agent" {area}', "core", 0.25),
    ('"reactive repairs" "managing agent" {area}', "core", 0.25),
]
# Contractors that subcontract (SOURCES-ON 17 Dec): only while limits contact_rules.subcontract_lane is on; boroughs +
# towns only (a small share of Brave's free searches until measured - brave_factors() then moves it either way).
BRAVE_SUBCONTRACT = [
    ("maintenance contractor subcontractors {area}", SUB_SEGMENT, 0.25),
    ("facilities management company {area}", SUB_SEGMENT, 0.25),
]
BRAVE_MIN_PRIOR = 0.25
BRAVE_K = 5                 # a template's measured form firms per search, shrunk to 0.3 over 5 searches
BRAVE_BASE = 0.3


def brave_rows(tunables, segs: dict, subcontract: bool = False) -> list[tuple]:
    """(query, segment, area, weight) for the bank's Brave rows: BRAVE_PHRASES x every place (boroughs, towns,
    neighbourhoods, extra towns), BRAVE_SITE_WORDS x boroughs + towns; with subcontract (the lane on)
    BRAVE_SUBCONTRACT x boroughs + towns."""
    boroughs = list(tunables.get("areas", "boroughs", default=[]) or [])
    towns = list(tunables.get("areas", "towns", default=[]) or [])
    every = boroughs + towns + [p for p, _b in places(tunables)]
    out = []
    groups = [(BRAVE_PHRASES, every), (BRAVE_SITE_WORDS, boroughs + towns)]
    if subcontract:
        groups.append((BRAVE_SUBCONTRACT, boroughs + towns))
    for group, where in groups:
        for tpl, seg, pr in group:
            if pr < BRAVE_MIN_PRIOR:
                continue
            seg_w = float((segs.get(seg) or {}).get("weight", 0.5))
            if seg_w <= 0:
                continue
            w = round(seg_w * (pr / BRAVE_BASE) ** 2, 4)
            out += [(tpl.replace("{area}", a), seg, a, w) for a in where]
    return out


def seed_brave(ctx) -> int:
    """Insert the bank's Brave rows (limits finder.keyword_bank.brave), skipping any whose words already ran or
    already have a row (norm_key: no money / free searches on repeats). Cheap no-op once done for this bank."""
    if not settings(getattr(ctx, "limits", None))["brave"]:
        return 0
    import hashlib
    import json
    segs = ctx.tunables.get("segments", default={}) or {}
    rows = brave_rows(ctx.tunables, segs, subcontract_on(getattr(ctx, "limits", None)))
    sig = hashlib.sha256(json.dumps([rows[:1], len(rows), sorted(segs)], sort_keys=True).encode()).hexdigest()
    if ctx.db.kv_get("kwbank_brave_sig") == sig:
        return 0
    have = {norm_key(r["query"]) for r in ctx.db.all("SELECT query FROM keywords WHERE source IN "
                                                     "('brave','claude_ws','places')")}
    todo, seen = [], set(have)
    for q, seg, a, w in rows:
        k = norm_key(q)
        if k in seen:
            continue
        seen.add(k)
        todo.append((q, seg, a, "brave", w))
    before = ctx.db.scalar("SELECT COUNT(*) FROM keywords", default=0)
    ctx.db.conn.execute("BEGIN")
    ctx.db.conn.executemany("INSERT OR IGNORE INTO keywords(query, segment, area, source, weight) VALUES (?,?,?,?,?)",
                            todo)
    ctx.db.conn.execute("COMMIT")
    added = ctx.db.scalar("SELECT COUNT(*) FROM keywords", default=0) - before
    ctx.db.kv_set("kwbank_brave_sig", sig)
    ctx.db.log_event("keywords_seeded", data={"bank": "brave", "added": added, "skipped_repeats": len(rows) - len(todo)})
    return added


def template_of(query: str, area: str | None) -> str:
    return query.replace(area, "{area}") if area and area in query else query


def brave_factors(db) -> dict[str, float]:
    """template -> measured factor for keywords.pick: (form firms + 0.3 x K) / (searches + K) / 0.3, 0.1 .. 4. A
    template that found form-ready firms is drawn more, one that keeps finding none fades (on top of each row's own
    record) - so Brave's ~40-60 searches a day go to the phrasings that work, across all their places."""
    agg: dict[str, list[int]] = {}
    for r in db.all("SELECT query, area, runs, verified FROM keywords WHERE source='brave' AND runs>0"):
        t = template_of(r["query"], r["area"])
        a = agg.setdefault(t, [0, 0])
        a[0] += int(r["runs"] or 0)
        a[1] += int(r["verified"] or 0)
    return {t: max(0.1, min(4.0, (v + BRAVE_BASE * BRAVE_K) / (n + BRAVE_K) / BRAVE_BASE))
            for t, (n, v) in agg.items()}
