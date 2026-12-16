"""Answers for the questions contact forms ask, from ConstFix's own data (Ray, 15 Dec 17:34):

    "asks for property address then put our office address; a required question we can't answer > answer what u
     think using our data; who are you > doesn't mean u need to put contractor, put anything... we just want their
     attention to see our message; all these type of questions... make it relatable to us and answer, don't ignore"

So a REQUIRED box is never a reason to skip a form when we can give a relatable answer:
- address / property address / street / town / postcode -> our registered office, 71-75 Shelton Street, London
  WC2H 9JQ (split into the parts the form asks for)
- 'who are you' / 'I am a' / enquiry type / reason -> Other / Something else / Supplier / Contractor / Business /
  Commercial / General enquiry / Partnership; else the option closest to a property-maintenance business
  (Landlord / Property owner / Managing agent...); a tenant / buyer / applicant option only if nothing else exists
- how did you hear -> Online search; budget -> 'Not sure' or the lowest range; dates -> the next working day;
  number of properties / units / bedrooms -> the smallest option, or 1; any other required text -> a short line
  about us ('Repairs and maintenance contractor - London')

Still never: honeypots, marketing / newsletter boxes, CAPTCHAs, and bank / tax / ID / password boxes (a form that
REQUIRES one of those is skipped, with that reason).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[2] / "config" / "company_profile.yaml"
_OFFICE_DEFAULT = {"line1": "71-75 Shelton Street", "town": "London", "postcode": "WC2H 9JQ",
                   "country": "United Kingdom"}
TAGLINE = "Repairs and maintenance contractor - London"   # plain hyphen: some sites post in Latin-1
TAGLINE_SHORT = "Repairs contractor, London"


def office() -> dict:
    """Our registered office from config/company_profile.yaml (docs/MEMORY.md), else the same facts built in."""
    out = dict(_OFFICE_DEFAULT)
    try:
        import yaml
        f = (yaml.safe_load(PROFILE.read_text()) or {}).get("fields") or {}
        for k, src in (("line1", "address_line1"), ("town", "town"), ("postcode", "postcode"), ("country", "country")):
            v = (f.get(src) or {}).get("value")
            if v:
                out[k] = str(v)
    except Exception:
        pass
    out["full"] = f"{out['line1']}, {out['town']} {out['postcode']}"
    out["number"] = out["line1"].split(" ", 1)[0]
    out["street"] = out["line1"].split(" ", 1)[1] if " " in out["line1"] else out["line1"]
    return out


# Boxes we never fill, whatever Ray's rule: a form that REQUIRES one is skipped with this reason.
FORBIDDEN = [
    ("password", r"password|passcode|\bpin\b"),
    ("bank_details", r"sort\s*code|account\s*(?:no|number)|\biban\b|\bbic\b|\bswift\b|bank\s+(?:details|account|name)|"
                     r"card\s*(?:no|number)|\bcvv\b|\bcvc\b|expiry\s+date"),
    ("tax_number", r"\butr\b|unique\s+tax|vat\s*(?:no|number|reg)|tax\s*(?:no|number|reference|code)"),
    ("id_number", r"national\s+insurance|\bni\s*(?:no|number)\b|passport|driving\s+licen[cs]e|licen[cs]e\s+number|"
                  r"date\s+of\s+birth|\bdob\b|birth\s*day|\bid\s*(?:no|number)\b|identity\s+(?:document|number)"),
]

# A CAPTCHA / anti-spam question box (maths sum, 'type the characters', CF7 quiz...): never answered by the bot - it
# stays empty for the CAPTCHA rules (the forms lane skips CAPTCHA forms; Ray answers them himself in the helper).
CAPTCHA_BOX = re.compile(
    r"captcha|security\s+(?:question|code|check)|anti[\s-]?spam|spam\s+(?:check|protection|question)|"
    r"are\s+you\s+(?:a\s+)?human|not\s+a\s+robot|\brobot\b|\bverif(?:y|ication)\b|\bquiz\b|"
    r"what\s+is\s+\d+\s*(?:[-+x×*/]|plus|minus|times)\s*\d+|\d+\s*(?:[-+x×*/]|plus|minus|times)\s*\d+\s*(?:=|\?)|"
    r"\bsum\s+of\b|\bsolve\b|\bmaths?\b|arithmetic|enter\s+the\s+(?:code|characters|letters|text|word)|"
    r"characters?\s+(?:shown|above|below|in\s+the\s+(?:image|picture))|type\s+the\s+(?:code|characters|letters|word)",
    re.I)


def is_captcha_box(key: str) -> bool:
    return bool(CAPTCHA_BOX.search(key or ""))


# Ray (16 Dec 04:30, 'requires odd boxes like ... 28 years old'): an AGE box gets his figure, identity.form_age in
# config/limits.yaml (28). Never a date of birth (FORBIDDEN above: that form is skipped). 'Age of the property /
# building / boiler' is not about us.
AGE_KEY = re.compile(r"(?<!property\s)(?<!building\s)\bage\b(?!\s+of\s+(?:the\s+|your\s+)?(?:property|building|"
                     r"boiler|home|house|roof|block|premises))|how\s+old\s+are\s+you|\byour\s+age\b", re.I)

# Text boxes we answer (checked in order: postcode before address, line 2 before street...)
TEXT_KINDS = [
    ("postcode", r"post\s*code|postal\s*code|\bzip\b|\bpost\s*town\b"),
    ("age", AGE_KEY.pattern),
    # a reference / job / order number: we have none yet -> 'New enquiry' (Ray 15 Dec: answer, don't skip)
    ("reference", r"\b(?:your\s+)?ref(?:erence)?\b\.?(?:\s*(?:no\.?|number|#|code))?|\b(?:job|order|enquiry|inquiry|quote|"
                  r"booking|case|ticket|invoice|customer|client|account\s+ref)\s*(?:no\.?|number|ref(?:erence)?|id|#)\b"),
    ("flat_number", r"\b(?:flat|apartment|unit)\s*(?:no\.?|number|#)|^\s*(?:flat|apartment|unit)\s*\*?\s*$"),
    ("house_number", r"house\s+(?:no|number)|building\s+(?:no|number)|street\s+number|door\s+number|\bno\.\s*$"),
    ("house_name", r"house\s+name|building\s+name"),
    ("block_name", r"block\s+name|development\s+name|estate\s+name|name\s+of\s+(?:the\s+)?(?:block|development|building)"),
    ("address_line2", r"address\s*(?:line\s*)?2|line\s*2|address\s+2|\baddress2\b|\blocality\b|\bdistrict\b"),
    ("street", r"address\s*(?:line\s*)?1|line\s*1|\baddress1\b|street\s*(?:address|name)?|\broad\b"),
    ("county", r"\bcounty\b|\bregion\b|\bstate\b|\bprovince\b"),
    ("town", r"\btown\b|\bcity\b|\bborough\b|^\s*(?:your\s+)?(?:location|area)\s*\*?\s*$"),
    ("address", r"\baddress\b|\baddr\b|property\s+(?:location|details)|site\s+location|\byour\s+property\b|"
                r"\bbuilding\b|where\s+(?:is|are)\s+(?:the|your)\s+(?:property|properties|building)"),
    ("budget", r"budget|price\s+range|how\s+much|\bspend\b|\bamount\b|£|\bfee\b|\brent\s+(?:range|budget)"),
    ("count", r"(?:number|no\.?)\s+of\s+(?:properties|units|flats|homes|bedrooms|beds|rooms|blocks|buildings|"
              r"apartments|lettings)|how\s+many|\bbedrooms?\b|\bunits\b|portfolio\s+size|\bquantity\b"),
    ("date", r"\bdate\b|\bwhen\b|move[\s-]+in|moving\s+date|start\s+date|viewing|preferred\s+day|\bday\b|available\s+from"),
    ("time", r"\btime\b|\bhour\b"),
]

# 'Who are you' style choices: best first (Ray: anything that gets them to read the message)
WHO_PREF = [r"something\s+else|^\s*other\b|\bother\b",
            r"supplier|contractor|\btrades?\b|tradesperson|service\s+provider|maintenance|repairs?|works?\b",
            r"business|company|commercial|corporate|organi[sz]ation|professional|partner(?:ship)?|b2b",
            r"general(?:\s+(?:enquiry|enquiries|inquiry|question|query))?|enquir|inquir|information|question|query"]
# the closest to a property-maintenance business when none of those exists
PROPERTY_SIDE = [r"managing\s+agent|block\s+manag|property\s+manag|\bagent\b|\bagency\b|freeholder|\brmc\b|\brtm\b|"
                 r"developer|investor|housing",
                 r"landlord|property\s+owner|home\s*owner|\bowner\b|portfolio",
                 r"\blettings?\b|\bsales?\b|\bcommercial\b|\bmanagement\b|\bblock\b"]
CLIENT_SEEKER = re.compile(r"\btenants?\b|\bbuy(?:er|ers|ing)?\b|\bapplicants?\b|looking\s+for\s+(?:a\s+)?(?:home|"
                           r"property|flat|house|room)|\brent(?:er|ers|ing)\b|\bstudents?\b|\bpurchas\w*", re.I)
NEVER_PICK = re.compile(r"unsubscribe|opt[\s-]?out|stop\s+(?:emails|contact)|remove\s+me|"
                        # Ray (15 Dec 01:42): never a marketing / newsletter opt-in, an account or a paid service
                        r"newsletter|mailing\s+list|e-?mail\s+list|marketing|special\s+offers|subscribe|sign[\s-]*up|"
                        r"create\s+(?:an?\s+)?account|register\s+(?:an?\s+)?account|\bpaid\b|premium|subscription|"
                        r"buy\s+now|pricing\s+plan|"
                        # Ray 16 Dec 04:49: an enquiry type we never pick - not what our message is
                        r"complain|\bpraise\b|compliment|\bfeedback\b|testimonial", re.I)
# Ray (15 Dec 01:42, 'select random'): any choice still on its placeholder gets an answer - the true one where ConstFix
# has one, else the closest to a contractor working for landlords and agents, in this order, else the first real one
GENERAL_PREF = [r"\blettings?\b|\bletting\b", r"property\s+manag|block\s+manag|estate\s+manag|\bmanagement\b",
                r"landlord", r"maintenance|repairs?",
                # Ray 02:20: the form's own neutral option ('Choose what you need, or 'Advice required'')
                r"advice\s+(?:required|needed|only|please)|general\s+advice|not\s+sure|unsure|help\s+(?:me\s+)?choose",
                r"^\s*other\b|\bother\b|something\s+else",
                r"general(?:\s+(?:enquiry|enquiries|inquiry|question|query))?|\benquir|\binquir",
                r"partner(?:ship)?", r"supplier|contractor|\btrades?\b|service\s+provider"]
WHO_KEY = re.compile(r"\bi\s*am\b|i'?m\s+an?\b|who\s+are\s+you|\byou\s+are\b|are\s+you\s+an?\b|describe\s+yourself|"
                     # the reason / nature of OUR enquiry has a true answer (partnership, supplier, general, other)
                     r"reason|nature\s+of|enquiry\s+(?:type|about)|type\s+of\s+enquiry|regarding|purpose|query\s+type|"
                     r"your\s+(?:role|status)|type\s+of\s+(?:customer|client|enquirer|enquiry)|enquirer|i'?m\s+(?:a|an)\s", re.I)
UNSURE = re.compile(r"not\s+sure|unsure|don'?t\s+know|n/?a\b|tbc|to\s+be\s+confirmed|undecided|no\s+preference|"
                    r"\bflexible\b|\bany\b", re.I)
SOON = re.compile(r"asap|as\s+soon|immediate|urgent|now|this\s+week|flexible|any\s*time|no\s+preference", re.I)
# 'How did you hear about / find us?': how we really found them - an internet search first ('Google/Other Search
# Engine', 'Internet search', 'Online'), then their website, then 'Other'. Never a named referrer or a channel we didn't
# use (Recommendation, Word of mouth, a person, Rightmove, LinkedIn...): with none of these on offer, no answer (CONV1,
# lead 16 Dec: lease-extension 'How Did You Find Us?' got 'Website' though 'Google/Other Search Engine' was offered)
HEARD_PREF = [r"search\s*engine|\bsearch\b|google|\bbing\b|yahoo|duckduckgo|internet|online|\bweb\s*search",
              r"website|\bweb\s*site|\bweb\b", r"^\s*other\b|\bother\b|something\s+else|not\s+listed"]


def _real(options: list[dict], key: str = "t") -> list[dict]:
    """Real options: not the placeholder ('Please select', '--', or the question itself: 'What would you like to speak
    about?', live 16 Dec Brecker Grossmith)."""
    return [o for o in options if o.get("v", "x") != "" and (o.get(key) or "").strip()
            and not re.match(r"^\s*(?:-+|please|select|choose|pick|\(?none\)?$)", o[key], re.I)
            and not o[key].strip().endswith("?")]


# BUG2 (ENH2 audit 16 Dec, Warren London #3383 contact.aspx): a required list 'First Time Buyer / Cash Buyer / Company /
# Bridge / Assisted move / Nothing to Sell / ...' and another 'Property on market / not on market / under offer / sold'
# - questions about the sender's OWN move. The bot was about to answer 'First Time Buyer' (the word 'Time' read as a
# time question) and 'Property on market'. Every option there is a false statement about us (we are not buying or
# selling a home - Ray 15 Dec: never a client identity or request), so such a list is never answered.
OWN_MOVE = re.compile(
    r"\bfirst[\s-]*time\s+buyer|\bcash\s+buyer|\bbuy[\s-]*to[\s-]*let\s+buyer|\binvestor\s+buyer|\bnothing\s+to\s+sell\b|"
    r"\b(?:property|home|house|flat)\s+to\s+sell\b|\b(?:not\s+)?(?:yet\s+)?on\s+(?:the\s+)?market\b|\bunder\s+offer\b|"
    r"\bsold\b|\bsstc\b|\bstc\b|\bmortgage\s+(?:agreed|approved|in\s+principle|required|needed)|\bchain[\s-]*free\b|"
    r"\bno\s+chain\b|\bin\s+a\s+chain\b|\bbridg(?:e|ing)(?:\s+loan|\s+finance)?\b|\bassisted\s+move\b|"
    r"\bpart[\s-]*exchange\b|\bneed\s+to\s+sell\b|\bproceedable\b|\bexchanged\b|\bcompleted\s+sale\b", re.I)


# CONV1 (16 Dec, live 'Please select an interest' x9 on one estate-agent theme: 'I'm interested in...' Buying a property /
# Selling my property / Renting a property / Letting my property / Something else): an 'I'm interested in' answer is a
# statement about us. Never one that says we buy, sell, rent or let a property of our own - the honest one ('Something
# else', 'Other', 'General', a service like 'Lettings' or 'Property management') or none at all.
INTEREST_KEY = re.compile(r"\binterest(?:ed)?\b", re.I)
OWN_CLAIM = re.compile(r"\bmy\s+(?:own\s+)?(?:property|properties|home|house|flat|portfolio)\b|"
                       r"\b(?:buy|sell|rent|let)(?:t?ing)?\s+(?:a|an|my|our|your)\s+(?:property|home|house|flat|room)\b|"
                       r"\bi\s*(?:am|'m)\s+(?:a|an)\s+(?:landlord|tenant|buyer|seller|vendor|owner|investor|leaseholder)\b",
                       re.I)


# CONV1 (review S3, 16 Dec): an option that is ONLY a role - 'Landlord', 'Tenants', 'A buyer', 'Property owner',
# 'Managing agent', 'I am a leaseholder' - answers 'who is sending this'. When the question asks who the sender is
# ('Are you a', 'I am a', 'Who are you?', 'Your role', 'Customer type') or what kind of enquiry it is ('Enquiry type',
# 'Reason', 'Regarding'), picking it says something untrue about ConstFix. Topics stay topics ('Landlord services',
# 'Lettings', 'Property management').
ROLE_WORDS = (r"landlord|tenant|buyer|purchaser|seller|vendor|(?:property|home|house|flat|building)\s*owner|"
              r"owner[\s-]occupier|owner|occupier|leaseholder|freeholder|lessee|lessor|resident|applicant|investor|"
              r"developer|renter|student|homeowner|(?:managing|letting|lettings|estate|block|property|rental)\s+agent|"
              r"agent|agency|(?:property|block|estate|facilities|building)\s+manager|rmc\s+director|director|"
              r"housing\s+association|(?:property|block|estate)\s+management\s+company|management\s+company")
BARE_ROLE = re.compile(r"\s*(?:(?:i\s*(?:am|'m)|we\s*(?:are|'re)|a|an|the|my|our)\s+)*"
                       r"(?:(?:private|prospective|potential|existing|current|future|new|commercial|residential|portfolio|"
                       r"accidental|first[\s-]time|cash|overseas|professional)\s+)?(?:" + ROLE_WORDS + r")s?"
                       r"(?:\s*(?:/|,|or|&|and)\s*(?:" + ROLE_WORDS + r")s?)*\s*[.!*]?\s*", re.I)
# the question asks who / what the sender is
SENDER_KEY = re.compile(r"\bi\s*(?:am|'m)\s*(?:an?\b|\.\.\.|…|\*|:|$)|who\s+are\s+you|\byou\s+are\s+(?:an?\b|\.\.\.|…|"
                        r"\*|:|$)|\bare\s+you\s+(?:an?\b|\.\.\.|…|\*|:|$)|describe\s+(?:yourself|you)\b|"
                        r"your\s+(?:role|status|position|capacity|relationship)|"
                        r"(?:customer|client|enquirer|inquirer|user|contact|visitor|caller)\s+type|"
                        r"type\s+of\s+(?:customer|client|enquirer|inquirer|user|contact|visitor)|\benquirer\b|\binquirer\b|"
                        r"(?:enquiring|inquiring|contacting\s+us)\s+as|which\s+(?:best\s+)?describes\s+you|"
                        r"relationship\s+to\s+the", re.I)
# among 'who are you' options, nothing that names a role ConstFix doesn't have ('Property management company')
NOT_US = re.compile(r"\b(?:" + ROLE_WORDS + r")s?\b|\bmanagement\b", re.I)


def bare_role(text: str) -> bool:
    return bool(BARE_ROLE.fullmatch(text or ""))


# 'Landlord looking for a managing agent', 'Tenants wanting to rent', 'Buyer seeking a home': a role plus what that
# person seeks - a statement about the sender, not a topic ('Landlords' / 'Landlord services' are topics)
ROLE_SEEKING = re.compile(r"\b(?:landlord|tenant|buyer|seller|vendor|(?:home|property\s+)?owner|investor|leaseholder|"
                          r"resident|freeholder|occupier|applicant|student)s?\s+(?:(?:who\s+(?:is|are)\s+)?(?:looking|"
                          r"seeking|wanting|wishing|needing|hoping|searching|interested)|who\s+(?:wants?|wish(?:es)?|"
                          r"needs?|would\s+like))\b", re.I)


def own_move_question(options: list[dict], k: str = "t") -> bool:
    """A list whose options are mostly the sender's own buying / selling position (OWN_MOVE): at least two of them
    and at least half of the real options."""
    real = _real(options, k)
    hits = sum(1 for o in real if OWN_MOVE.search(o.get(k) or ""))
    return hits >= 2 and hits * 2 >= len(real)


# Ray 16 Dec 04:50 (Brecker Grossmith, 'Please select a topic' - 'What would you like to speak about?' left empty): a
# topic / subject / reason / enquiry-type list -> the honest fit in this order; never a viewing, valuation, buying,
# selling, complaint, praise or tenancy / repair topic; else the first real option
TOPIC_KEY = re.compile(r"\btopic\b|\bsubject\b|speak\s+(?:to\s+us\s+|with\s+us\s+)?about|talk\s+(?:to\s+us\s+)?about|"
                       r"\breason\b|regarding|nature\s+of|enquiry\s+(?:type|about|is\s+about)|type\s+of\s+(?:enquiry|inquiry)|"
                       r"inquiry\s+type|what\s+(?:is\s+)?(?:your|the)\s+(?:enquiry|inquiry|query)|how\s+can\s+we\s+help|"
                       r"query\s+type|what\s+(?:can|could)\s+we\s+help|help\s+with", re.I)
# ('I'm interested in…' service lists keep Ray's 15 Dec 01:42 order - lettings first - in GENERAL_PREF)
TOPIC_PREF = [r"general\s+(?:enquir|inquir|quer|question)", r"^\s*general\b|\bgeneral\b", r"^\s*other\b|\bother\b|"
              r"something\s+else|not\s+listed", r"call\s*-?\s*back", r"contractors?", r"suppliers?",
              r"partner(?:ship)?|new\s+business|business\s+(?:enquir|inquir|opportunit|development)|work\s+with\s+us",
              r"property\s+manag|block\s+manag|estate\s+manag", r"\blettings?\b", r"landlord"]
TOPIC_NEVER = re.compile(r"viewing|valuation|apprais|\bbuy(?:ing|er)?\b|purchas|\bsell(?:ing|er)?\b|\bsales?\b|"
                         r"complain|praise|compliment|feedback|tenan|repair|maintenance\s+(?:request|issue)|report\s+a|"
                         r"\bfault|\bemergenc|\brent(?:ing|er)?\b|mortgage", re.I)


# Ray 16 Dec 04:49 (live KEYSTAGE C.I.C.: 'Please check the relevant box' - General / Praise / Suggestion / 'I am a
# Landlord with a property to let' / 'Interested in Joining Organisation'; the old order ticked the landlord one): an
# enquiry-type group of tick boxes gets ONE honest fit in this order; never a statement about us that isn't true
ENQUIRY_PREF = [r"general\s+(?:enquir|inquir|quer|question)", r"^\s*general\b|\bgeneral\b",
                r"^\s*other\b|\bother\b|something\s+else", r"new\s+business|business\s+(?:enquir|inquir|opportunit|development)",
                r"\bsuppliers?\b", r"\bcontractors?\b"]
CLAIM = re.compile(r"\bi\s*(?:am|'m)\s+(?:an?\s+)?(?!(?:contractor|supplier|business|company|trade\w*|service\s+provider)\b)"
                   r"\w+|\bi\s+(?:have|own|rent|live|want\s+to\s+(?:buy|sell|rent|let|join))\b|\bjoin(?:ing)?\b", re.I)


def enquiry_fit(text: str) -> bool:
    """One of Ray's honest enquiry types (General / Other / New business / Suppliers / Contractors), not a claim."""
    return honest_choice(text) and not CLAIM.search(text or "") and any(re.search(p, text or "", re.I) for p in ENQUIRY_PREF)


ENQUIRY_WORDS = re.compile(r"\bgeneral\b|praise|complain|feedback|suggestion|compliment|\benquir|\binquir|\bquer(?:y|ies)\b|"
                           r"\bquestion\b", re.I)


def enquiry_type_pick(options: list[dict], k: str = "t") -> str | None:
    """The best honest enquiry type among tick boxes / options (ENQUIRY_PREF order), or None. Only for a group of
    enquiry TYPES (General / Praise / Complaint / Suggestion...): a list of services keeps Ray's 01:42 order."""
    if not any(ENQUIRY_WORDS.search(o.get(k) or "") for o in options):
        return None
    fit = [o for o in _real(options, k) if enquiry_fit(o[k])]
    o = _first_match(fit, ENQUIRY_PREF, k)
    return o["v"] if o else None


def honest_choice(text: str) -> bool:
    """An option ConstFix can honestly pick / tick (not marketing, complaints, praise, a client's request...)."""
    return bool((text or "").strip()) and not NEVER_PICK.search(text) and not TOPIC_NEVER.search(text) \
        and not CLIENT_SEEKER.search(text)


def forbidden(key: str) -> str | None:
    for cat, pat in FORBIDDEN:
        if re.search(pat, key, re.I):
            return cat
    return None


def text_kind(key: str) -> str | None:
    for kind, pat in TEXT_KINDS:
        if re.search(pat, key, re.I):
            return kind
    return None


def next_working_day(today: date | None = None) -> date:
    d = (today or date.today()) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _fit(options: list[str], maxlen: int | None) -> str | None:
    for v in options:
        if not maxlen or len(v) <= int(maxlen):
            return v
    return None


def office_for(ident: dict | None = None) -> dict:
    """office() with the parts Ray put under identity in config/limits.yaml (form_address: number, number_digits,
    street, town, postcode, flat, flat_digits - the registered office from docs/MEMORY.md; nothing invented)."""
    o = office()
    a = (ident or {}).get("form_address") or {}
    for k in ("number", "street", "town", "postcode"):
        if a.get(k):
            o[k] = str(a[k])
    o["number_digits"] = str(a.get("number_digits") or re.sub(r"\D.*$", "", o["number"]) or o["number"])
    o["flat"] = str(a.get("flat") or "N/A")
    o["flat_digits"] = str(a.get("flat_digits") or o["number_digits"])
    if a.get("number") or a.get("street"):
        o["line1"] = f"{o['number']} {o['street']}"
    o["full"] = f"{o['line1']}, {o['town']} {o['postcode']}"
    return o


STREET_ONLY = re.compile(r"street\s*name|road\s*name", re.I)


def text_value(kind: str, f: dict, today: date | None = None, ident: dict | None = None) -> str | None:
    """What goes in a required text / date / number box of this kind (None: nothing fits its size).
    ident = the identity block of config/limits.yaml: form_age for an age box (Ray 16 Dec 04:30: 28), form_address
    for the office parts (Ray 16 Dec: a flat / house number box gets our registered office, '71-75' / 'N/A', or
    '71' where only digits are allowed - never a made-up number)."""
    o, t, ml = office_for(ident), (f.get("type") or "text").lower(), f.get("maxlen")
    day = next_working_day(today)
    if kind == "age":
        age = (ident or {}).get("form_age")
        return str(int(age)) if age not in (None, "") else None
    if t == "date":
        return day.isoformat()
    if t == "datetime-local":
        return f"{day.isoformat()}T10:00"
    if t == "month":
        return day.strftime("%Y-%m")
    if t == "week":
        y, w, _ = day.isocalendar()
        return f"{y}-W{w:02d}"
    if t == "time":
        return "10:00"
    if t == "number":
        if kind in ("house_number", "flat_number"):
            return o["number_digits"] if kind == "house_number" else o["flat_digits"]
        return "0" if kind == "budget" else "1"
    vals = {
        "postcode": [o["postcode"], o["postcode"].replace(" ", "")],
        "flat_number": [o["flat"], "-", o["flat_digits"]],
        "house_number": [o["number"], o["number_digits"]],
        "house_name": ["ConstFix Ltd", "N/A"],
        "block_name": ["N/A (supplier enquiry)", "N/A"],
        "address_line2": ["Covent Garden", o["town"]],
        # 'Shelton Street' alone when the box asks for the street NAME or the form has its own house-number box
        "street": ([o["street"]] if STREET_ONLY.search(f.get("label") or "") or f.get("number_box") else [])
                  + [o["line1"], o["street"]],
        "county": ["Greater London", "London"],
        "town": [o["town"]],
        "address": [o["full"], f"{o['line1']}, {o['town']}", o["line1"]],
        "budget": ["Not sure - every job is quoted", "Not sure", "TBC", "0"],
        "count": ["1"],
        "date": [day.strftime("%d/%m/%Y"), day.strftime("%d/%m/%y")],
        "time": ["10:00"],
        "reference": ["New enquiry", "New", "N/A", "-"],
        "other": [TAGLINE, TAGLINE_SHORT, "Contractor", "N/A", "-"],
    }.get(kind, [TAGLINE, TAGLINE_SHORT, "Contractor", "N/A", "-"])
    from . import fieldfmt as F            # INV1: the format the box's own rules (pattern, placeholder) allow first
    if kind == "postcode":
        vals = F.postcode_candidates(o["postcode"], f) + vals
    elif kind == "date":
        vals = F.date_candidates(day, f) + vals
    good = next((v for v in vals if F.fits(v, f)), None)
    return good if good is not None else _fit(vals, ml)


def _first_match(opts: list[dict], pats: list[str], key: str = "t", avoid=None) -> dict | None:
    for pat in pats:
        for o in opts:
            if re.search(pat, o[key], re.I) and not (avoid and avoid.search(o[key])):
                return o
    return None


def _num(s: str) -> float:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s or "")
    if not m:
        return 1e18 if not re.search(r"studio|none|zero|nil", s or "", re.I) else 0
    try:
        v = float(m.group(0).replace(",", ""))
    except ValueError:
        return 1e18
    return v * (1000 if re.search(rf"{re.escape(m.group(0))}\s*k\b", s or "", re.I) else 1)


# Yes / No questions (INV1, live 15 Dec lordscover.co.uk 'Are you an overseas landlord / owner?*' as two required tick
# boxes): the TRUE answer for ConstFix Ltd. Yes only where it is true of us (a business, a contractor / supplier,
# insured and accredited, working in London, happy to be contacted); No for everything a property client would be
# (overseas landlord, owner, tenant, buyer, existing client...) and for anything we can't say yes to.
YES = re.compile(r"^\s*(?:yes|y|yeah|yep)\b", re.I)
NO = re.compile(r"^\s*(?:no|n|nope|not\s+(?:yet|at\s+the\s+moment|currently))\b", re.I)
TRUE_FOR_US = re.compile(r"\b(?:business|company|commercial|corporate|trade|professional|b2b|contractor|supplier|"
                         r"tradesperson|trades(?:wo)?man|service\s+provider|vendor|insured|insurance|accredited|"
                         r"chas|safecontractor|vat\s+registered|based\s+in\s+london|cover\s+london|in\s+london|"
                         r"happy\s+(?:for\s+us\s+)?to\s+be\s+contacted|can\s+we\s+(?:contact|call|email)|"
                         r"may\s+we\s+(?:contact|call|email)|okay\s+to\s+(?:contact|call|email)|"
                         # Ray 16 Dec 04:30 ('are you happy for us to contact you' -> Yes)
                         r"(?:happy|willing|ok|okay|content)\s+for\s+(?:us|you|the\s+team)\s+to\s+(?:contact|call|e-?mail|"
                         r"get\s+(?:in\s+)?(?:touch|back)|respond|reply)|consent\s+to\s+(?:be(?:ing)?\s+)?contact\w*)\b", re.I)
# Ray 16 Dec 04:30 ('are you over 18' -> Yes): true for an adult manager; his form age is 28 (identity.form_age), so
# only 'over 16 / 18 / 21' style questions are Yes, never an older threshold
AGE_YES = re.compile(r"\b(?:over|above)\s+(?:the\s+age\s+of\s+)?(?:16|18|21)\b|\baged?\s+(?:16|18|21)\s*(?:\+|or\s+(?:over|"
                     r"above|older)|and\s+(?:over|above))|\b(?:16|18|21)\s*(?:\+|years?\s+(?:of\s+age\s+|old\s+)?or\s+(?:over|"
                     r"older|above))|\b(?:an\s+)?adult\b|\blegal\s+age\b", re.I)
NEVER_YES = re.compile(r"newsletter|marketing|offers|subscribe|mailing\s+list|email\s+list|updates|overseas|abroad|"
                       r"tenant|landlord|owner|leaseholder|resident|buyer|buying|selling|seller|first[\s-]time|"
                       r"mortgage|valuation|existing\s+(?:client|customer)|already\s+(?:a\s+)?(?:client|customer|"
                       r"registered)|student|emergency|urgent", re.I)


def yes_no(options: list[dict], key: str, k: str = "t") -> tuple[str | None, str]:
    """A Yes / No question -> (the true option for ConstFix, 'yes_no'); (None, 'none') if it isn't one."""
    real = _real(options, k)
    yes = [o for o in real if YES.search(o[k])]
    no = [o for o in real if NO.search(o[k])]
    if not (yes and no) or len(yes) + len(no) < len(real) - 1:        # not a Yes / No question (one extra allowed)
        return None, "none"
    q = key or ""
    if is_true_for_us(q):
        return yes[0]["v"], "yes_no"
    return no[0]["v"], "yes_no"


def is_true_for_us(q: str) -> bool:
    """A yes / no question or a lone tick box whose 'yes' is TRUE of ConstFix / Ray (a business, a contractor, over
    18, happy to be contacted...), and nothing a property client would be (tenant, owner, buyer, marketing...)."""
    q = q or ""
    return bool((TRUE_FOR_US.search(q) or AGE_YES.search(q)) and not NEVER_YES.search(q))


AGE_RANGE = re.compile(r"(\d{1,3})\s*(?:-|–|to)\s*(\d{1,3})|(\d{1,3})\s*(?:\+|or\s+(?:over|older|above)|and\s+(?:over|"
                       r"above))|(?:under|below|less\s+than)\s+(\d{1,3})|(?:over|above)\s+(\d{1,3})", re.I)


def age_option(options: list[dict], age: int, k: str = "t") -> dict | None:
    """The age band holding `age` ('25-34', '25 to 34', '18+', 'Under 18', 'Over 65'); a single number = that age."""
    for o in options:
        m = AGE_RANGE.search(o[k])
        if m:
            lo, hi, plus, under, over = m.groups()
            if (lo and int(lo) <= age <= int(hi)) or (plus and age >= int(plus)) or (under and age < int(under)) \
                    or (over and age > int(over)):
                return o
        elif re.fullmatch(r"\s*(\d{1,3})\s*", o[k]) and int(o[k]) == age:
            return o
    return None


# Ray (04:33, a 'Region' list left empty): a location / region / office choice -> London first, then the wider
# areas London is in, then 'Other'; else the first real option ('select random' for odd required choices)
LOCATION_PREF = [r"\blondon\b|central|west\s*end|covent|camden|westminster|city\s+of",
                 r"south[\s-]*east|home\s+counties|\bse\b", r"\bengland\b", r"\bu\.?k\.?\b|united\s+kingdom|great\s+britain|"
                 r"\bgb\b|\bbritain\b|national|nationwide", r"\bother\b"]
LOCATION_KEY = re.compile(r"\bregion\b|\blocation\b|\barea\b|\bcountry\b|\bcounty\b|\bborough\b|\boffice\b|\bbranch\b|"
                          r"\btown\b|\bcity\b|where\s+are\s+you|nearest", re.I)


# a 'how did you find us' option that names someone or something that sent us ('Referred by a friend', 'Google Ads' is
# not one) - never ours to say
NAMED_REFERRER = re.compile(r"recommend|referr|word\s+of\s+mouth|friend|colleague|family|existing\s+(?:client|customer)|"
                            r"\bads?\b|advert|advertis|sponsored|leaflet|flyer|newspaper|magazine|radio|\btv\b|"
                            r"billboard|sign(?:age|board)?\b|event|exhibition|show\b", re.I)


# a person's title as a list option ('Mr', 'Mrs.', 'Dr', 'Mx' ...)
TITLE_OPT = re.compile(r"\s*(?:mr|mrs|ms|miss|mx|dr|prof(?:essor)?|sir|lady|lord|dame|rev(?:erend)?)\.?\s*", re.I)


def choose(options: list[dict], key: str, kind: str | None = None, *, k: str = "t",
           age: int | None = None) -> tuple[str | None, str]:
    """A required select / radio choice by Ray's rule. -> (value, how): how is 'yes_no' / 'who' / 'heard' / 'budget' /
    'count' / 'date' / 'age' / 'location' / 'property_side' / 'any' / 'client_side' (only when nothing else exists),
    or (None, 'none'). age = identity.form_age (an 'Age' list: the band holding it)."""
    real = [o for o in _real(options, k) if not NEVER_PICK.search(o[k])]
    if not real or own_move_question(options, k):    # BUG2: our own buying / selling position - never answered
        return None, "none"
    # CONV1 (live #780 alixproperty.co.uk: 'Enquiry type' = 'Tenant looking to rent' / 'Landlord looking for a managing
    # agent' - the topic rule picked the landlord one): an option that says who the SENDER is or what they seek for a
    # property of their own is a claim about us - never picked, whatever the question
    real = [o for o in real if not (OWN_CLAIM.search(o[k]) or ROLE_SEEKING.search(o[k]))]
    if not real:
        return None, "none"
    v, how = yes_no(real, key, k)
    if v is not None:
        return v, how
    sender_q = bool(SENDER_KEY.search(key or ""))
    if sender_q or TOPIC_KEY.search(key or "") or WHO_KEY.search(key or ""):
        # CONV1 (review S3): 'Landlord' / 'Tenant' / 'Managing agent' as an answer to who we are or what our enquiry
        # is would be untrue - never picked; nothing honest left: no answer (optional: left; required: skipped)
        real = [o for o in real if not bare_role(o[k])]
        if not real:
            return None, "none"
    if sum(bool(TITLE_OPT.fullmatch(x[k] or "")) for x in real) >= 3:
        # CONV1 (live #811 wayoflife.com 'Title is required': Dr / Lady / Miss / Mrs / Ms / Mr / Mx / Other drawn as a
        # list with no label - 'Other' was picked): a list of titles gets Ray's own, Mr, as a <select> of titles does
        o = next((x for x in real if re.fullmatch(r"\s*mr\.?\s*", x[k] or "", re.I)), None)
        return (o["v"], "title") if o else (None, "none")
    new_o = next((x for x in real if re.search(r"^\s*new\b|\bnew\s+(?:customer|client|enquiry|business)", x[k], re.I)), None)
    if new_o and any(re.search(r"\b(?:existing|current|returning)\b", x[k], re.I) for x in real):
        return new_o["v"], "new_not_existing"          # CONV1 (wfs.uk.com): we are not their customer yet - true
    if INTEREST_KEY.search(key or "") and any(OWN_CLAIM.search(x[k]) or CLIENT_SEEKER.search(x[k]) for x in real):
        # CONV1: a list of what the SENDER wants to do with a property: only an option that isn't a claim about us
        honest = [x for x in real if not (OWN_CLAIM.search(x[k]) or CLIENT_SEEKER.search(x[k]) or OWN_MOVE.search(x[k]))]
        o = _first_match(honest, GENERAL_PREF, k)
        return (o["v"], "general") if o else (None, "none")
    if age and AGE_KEY.search(key or ""):
        o = age_option(real, int(age), k)
        if o:
            return o["v"], "age"
    if sender_q and not AGE_KEY.search(key or ""):
        # CONV1 (review S3): who the sender is - only what is true of ConstFix (Other / Contractor / Supplier / Trade /
        # Business / Company / a general enquiry), never the closest property role
        o = _first_match(real, WHO_PREF, k, avoid=NOT_US)
        return (o["v"], "who") if o else (None, "none")
    if kind == "heard" or re.search(r"hear|find\s+(?:out\s+about\s+)?us|referr|source", key, re.I):
        o = _first_match(real, HEARD_PREF, k, avoid=NAMED_REFERRER)
        return (o["v"], "heard") if o else (None, "none")         # never a named referrer or channel we didn't use
    tk = text_kind(key)
    if tk == "budget":
        o = next((x for x in real if UNSURE.search(x[k])), None) or min(real, key=lambda x: _num(x[k]))
        return o["v"], "budget"
    if tk == "count":
        o = min(real, key=lambda x: _num(x[k]))
        return o["v"], "count"
    if tk in ("date", "time"):
        nwd = next_working_day().strftime("%A")
        o = next((x for x in real if SOON.search(x[k])), None) or \
            next((x for x in real if re.search(nwd, x[k], re.I)), None) or real[0]
        return o["v"], "date"
    if tk in ("town", "county", "address") or LOCATION_KEY.search(key or "") or kind in ("city", "country"):
        o = _first_match(real, LOCATION_PREF, k)
        if o:
            return o["v"], "location"
    if TOPIC_KEY.search(key or ""):
        o = _first_match(real, TOPIC_PREF, k, avoid=TOPIC_NEVER) or \
            next((x for x in real if not TOPIC_NEVER.search(x[k]) and not CLIENT_SEEKER.search(x[k])), None)
        if o:
            return o["v"], "topic"
    if not WHO_KEY.search(key or ""):            # 'I'm interested in...', 'Department', 'Service'...: Ray's order
        o = _first_match(real, GENERAL_PREF, k)
        if o:
            return o["v"], "general"
    o = _first_match(real, WHO_PREF, k, avoid=CLIENT_SEEKER)
    if o:
        return o["v"], "who"
    o = _first_match(real, PROPERTY_SIDE, k, avoid=CLIENT_SEEKER)
    if o:
        return o["v"], "property_side"
    o = next((x for x in real if not CLIENT_SEEKER.search(x[k])), None)
    if o:
        return o["v"], "any"
    return real[0]["v"], "client_side"


LABEL = {"general": "closest option (Ray's order)", "yes_no": "the true Yes / No for us", "postcode": "our postcode", "flat_number": "N/A", "house_number": "our building number",
         "house_name": "our company name", "block_name": "N/A", "address_line2": "our area", "street": "our street",
         "county": "our county", "town": "our town", "address": "our office address", "budget": "not sure / lowest",
         "count": "smallest / 1", "date": "next working day", "time": "10:00", "other": "a line about us",
         "who": "best 'who are you' option", "heard": "online search", "property_side": "closest property option",
         "any": "first neutral option", "client_side": "only option left", "location": "London",
         "new_not_existing": "new (not an existing customer)",
         "title": "Mr", "job_title": "Manager", "company": "ConstFix Ltd", "website": "constfix.co.uk",
         "subject": "our subject", "contact_method": "email", "best_time": "any time", "country": "United Kingdom",
         "city": "London", "reference": "'New enquiry'", "privacy": "ticked (privacy box)",
         "consent": "ticked (required consent)", "choice_tick": "ticked (closest option)",
         "age": "our age (Ray's 28)", "true_tick": "ticked (true for us: over 18 / happy to be contacted)",
         "required marketing": "ticked (required marketing)", "privacy_optional": "ticked (privacy / terms box)",
         "consent_optional": "ticked (consent box)", "custom_choice": "closest option (styled list)",
         "topic": "closest topic (general / other / call back...)",
         "enquiry_type": "honest enquiry type (General / Other...)"}


def describe(kind: str) -> str:
    return LABEL.get(kind, kind)
