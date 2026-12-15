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
                  r"date\s+of\s+birth|\bdob\b|birth\s*day|\bage\b|\bid\s*(?:no|number)\b|identity\s+(?:document|number)"),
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


# Text boxes we answer (checked in order: postcode before address, line 2 before street...)
TEXT_KINDS = [
    ("postcode", r"post\s*code|postal\s*code|\bzip\b|\bpost\s*town\b"),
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
                        r"buy\s+now|pricing\s+plan", re.I)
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
HEARD_PREF = [r"search\s*engine|google|bing|internet|online|web\s*search|\bweb\b|website", r"^\s*other\b|\bother\b"]


def _real(options: list[dict], key: str = "t") -> list[dict]:
    return [o for o in options if o.get("v", "x") != "" and (o.get(key) or "").strip()
            and not re.match(r"^\s*(?:-+|please|select|choose|pick|\(?none\)?$)", o[key], re.I)]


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


def text_value(kind: str, f: dict, today: date | None = None) -> str | None:
    """What goes in a required text / date / number box of this kind (None: nothing fits its size)."""
    o, t, ml = office(), (f.get("type") or "text").lower(), f.get("maxlen")
    day = next_working_day(today)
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
        return "0" if kind == "budget" else "1"
    vals = {
        "postcode": [o["postcode"], o["postcode"].replace(" ", "")],
        "flat_number": ["N/A", "-"],
        "house_number": [o["number"], o["number"].split("-")[0]],
        "house_name": ["ConstFix Ltd", "N/A"],
        "block_name": ["N/A (supplier enquiry)", "N/A"],
        "address_line2": ["Covent Garden", o["town"]],
        "street": [o["line1"], o["street"]],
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
                         r"may\s+we\s+(?:contact|call|email)|okay\s+to\s+(?:contact|call|email))\b", re.I)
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
    if TRUE_FOR_US.search(q) and not NEVER_YES.search(q):
        return yes[0]["v"], "yes_no"
    return no[0]["v"], "yes_no"


def choose(options: list[dict], key: str, kind: str | None = None, *, k: str = "t") -> tuple[str | None, str]:
    """A required select / radio choice by Ray's rule. -> (value, how): how is 'yes_no' / 'who' / 'heard' / 'budget' /
    'count' / 'date' / 'property_side' / 'any' / 'client_side' (only when nothing else exists), or (None, 'none')."""
    real = [o for o in _real(options, k) if not NEVER_PICK.search(o[k])]
    if not real:
        return None, "none"
    v, how = yes_no(real, key, k)
    if v is not None:
        return v, how
    if kind == "heard" or re.search(r"hear|find\s+(?:out\s+about\s+)?us|referr|source", key, re.I):
        o = _first_match(real, HEARD_PREF, k)
        if o:
            return o["v"], "heard"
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
    if tk in ("town", "county", "address"):
        o = _first_match(real, [r"\blondon\b|central|west\s*end|covent|camden|westminster|city\s+of", r"\bother\b"], k)
        if o:
            return o["v"], "location"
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
         "title": "Mr", "job_title": "Manager", "company": "ConstFix Ltd", "website": "constfix.co.uk",
         "subject": "our subject", "contact_method": "email", "best_time": "any time", "country": "United Kingdom",
         "city": "London", "reference": "'New enquiry'", "privacy": "ticked (privacy box)",
         "consent": "ticked (required consent)", "choice_tick": "ticked (closest option)"}


def describe(kind: str) -> str:
    return LABEL.get(kind, kind)
