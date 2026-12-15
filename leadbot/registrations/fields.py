"""Registration-form field map (pure Python over browser.analyse() output, so it's testable offline).

For each visible field: what it asks, and either the profile answer to put in it or why it is left for Ray.
Never: a value in a bank / sort code / account / IBAN / UTR / NI / passport / licence / date-of-birth / password /
security box; a tick in a declaration, terms or marketing box. A required box of that kind -> the form waits for Ray.
"""
from __future__ import annotations

import re

from ..forms.inspect import HONEYPOT, MARKETING, QUIZ, captcha_signals, is_honeypot, phone_value
from .profile import sensitive_problem

SENSITIVE = re.compile(
    r"sort\s*-?\s*code|\bsortcode\b|account\s*(?:no\b|num|#|number)|acc(?:t|ount)?[\s_-]*(?:no|num)\b|"
    r"\bbank\b|\bbanking\b|building\s+society|\biban\b|\bbic\b|\bswift\b|"
    r"\butr\b|unique\s+tax(?:payer)?|tax\s+ref(?:erence)?|self[\s-]+assessment|"
    r"national\s+insurance|\bni\s*(?:no|num|number)\b|\bnino\b|passport|driving\s+licen[cs]e|licen[cs]e\s+number|"
    r"date\s+of\s+birth|\bd\.?o\.?b\b|birth\s*date|"
    r"pass\s*word|passcode|\bpin\b|security\s+(?:question|answer|code)|memorable|"
    r"card\s+(?:number|no)|\bcvv\b|\bcvc\b|expiry\s+date\s+of\s+(?:card|your\s+card)", re.I)
SENSITIVE_NAME = re.compile(r"sort_?code|acc(?:ount)?_?(?:no|num)|iban|swift|bic|utr|ni_?(?:no|number)|nino|passport|"
                            r"licen[cs]e_?no|dob|birth|password|passwd|pwd|pin\b", re.I)
ACCOUNT = re.compile(r"create\s+(?:an?\s+|your\s+)?account|register\s+(?:an?\s+|your\s+)?account|sign\s*up|"
                     r"choose\s+a\s+username|\busername\b|confirm\s+(?:your\s+)?password|log\s*in\s+details", re.I)
DECLARATION = re.compile(
    r"\bi\s+(?:hereby\s+)?(?:declare|certify|confirm|warrant|undertake|attest|acknowledge)|\bdeclaration\b|"
    r"information\s+(?:provided|given|supplied)?\s*(?:is|are)\s+(?:true|accurate|correct|complete)|"
    r"true\s+and\s+(?:accurate|correct)|to\s+the\s+best\s+of\s+my\s+knowledge|"
    r"terms(?:\s+(?:and|&)\s+conditions|\s+of\s+(?:business|use|service|engagement))?|\bconditions\b|"
    r"code\s+of\s+(?:conduct|practice)|supplier\s+code|anti[\s-]?(?:bribery|slavery)|modern\s+slavery|"
    r"\bagree\s+to\s+(?:the|your|our|these|all)\b|\bi\s+(?:accept|agree)\b|\bbind|contract", re.I)
PRIVACY_ONLY = re.compile(r"privacy\s+(?:policy|notice|statement)|data\s+protection|\bgdpr\b|"
                          r"(?:process|store|hold|use|handle)\w*\s+(?:of\s+)?(?:my|our|the)\s+(?:personal\s+)?"
                          r"(?:data|details|information)", re.I)
CHECK_TEXT = {"text", "email", "tel", "url", "search", "textarea", "", "input", "number", "date"}

# (key, pattern) checked in order against label + name + id + placeholder (+ group). First match wins.
MAP: list[tuple[str, str]] = [
    ("vat_number", r"\bvat\b"),
    ("company_number", r"compan(?:y|ies)\s*(?:house|reg(?:istration)?|registered|no\b|num)|registration\s+(?:no|num)|"
                       r"\bcrn\b|reg(?:istered)?\.?\s*no\b|company[_-]?(?:no|number|reg)"),
    ("company_type", r"(?:company|business|organi[sz]ation|legal)\s+(?:type|status|structure|entity)|"
                     r"type\s+of\s+(?:company|business|organi[sz]ation|entity)|trading\s+(?:status|as\s+a)"),
    ("accounts_email", r"(?:accounts?|finance|invoic\w*|remittance|payments?|purchase\s+ledger)\s*(?:contact\s+)?"
                       r"(?:e-?mail|address)"),
    ("email", r"e-?mail"),
    ("phone", r"phone|\btel(?:e|ephone)?\b|\btel\.|mobile|\bmob\b|contact\s*(?:no|number)"),
    ("website", r"website|web\s*site|\burl\b|web\s*address"),
    ("chas", r"\bchas\b"),
    ("safecontractor", r"safe\s*contractor"),
    ("constructionline", r"constructionline"),
    ("ssip", r"\bssip\b"),
    ("waste_licence", r"waste\s+(?:carrier|licen|reg|transfer)|\bcbdu\b"),
    ("public_liability", r"public\s+(?:and\s+products\s+)?liab|\bpl\s+(?:cover|insurance|amount|limit)|\bpli\b"),
    ("employers_liability", r"employer'?s?'?\s+liab|\bel\s+(?:cover|insurance|amount|limit)|\beli\b"),
    ("professional_indemnity", r"professional\s+indemnity|\bpi\s+(?:cover|insurance|amount|limit)|\bpii\b"),
    ("insurer", r"\binsurer\b|insurance\s+(?:company|provider)|insured\s+(?:by|with)"),
    ("insurance_policy", r"policy\s+(?:no|num)"),
    ("insurance_expiry", r"(?:insurance|policy|cover)\s+(?:expiry|expires|renewal|end)|(?:expiry|renewal)\s+date"),
    ("accreditations", r"accreditation|membership|certification|trade\s+bod|schemes?"),
    ("year_established", r"(?:year|date)\s+(?:established|founded|incorporated|started|formed)|established|"
                         r"years?\s+(?:in\s+business|trading)|trading\s+since|how\s+long\s+(?:have\s+you\s+been\s+)?trading"),
    ("staff_count", r"(?:number|no\.?)\s+of\s+(?:staff|employees|operatives|workers|people|engineers|tradespeople)|"
                    r"\bemployees\b|\bheadcount\b|\bstaff\b|workforce|company\s+size"),
    ("turnover", r"turnover|annual\s+revenue|\brevenue\b"),
    ("references", r"\breferences?\b|referee"),
    ("response_time", r"response\s+time|how\s+quickly|attendance\s+time|call[\s-]?out\s+time|lead\s+time"),
    ("hs_contact", r"health\s*(?:and|&)\s*safety\s+(?:contact|manager|officer|lead|person|representative)|"
                   r"h\s*&\s*s\s+(?:contact|manager|lead)"),
    ("areas", r"areas?\s+(?:covered|you\s+cover|of\s+(?:operation|coverage|work))|regions?|coverage|locations?\s+covered|"
              r"postcodes?\s+(?:covered|served)|geographic|where\s+do\s+you\s+work|operating\s+area"),
    ("trades", r"\btrades?\b|services?\s+(?:offered|provided|you\s+(?:offer|provide))|what\s+(?:services|work)\s+do\s+you|"
               r"\bdisciplines?\b|specialis|categor(?:y|ies)\s+of\s+work|type\s+of\s+work|works?\s+categor"),
    ("about", r"about\s+(?:your|the)\s+(?:company|business|organi[sz]ation)|company\s+(?:description|profile|overview)|"
              r"tell\s+us\s+about|brief\s+description|description\s+of\s+(?:your\s+)?(?:company|business|services)|"
              r"\bsummary\b|\boverview\b"),
    ("director", r"director|owner|proprietor|principal"),
    ("contact_role", r"job[\s_-]?title|\bposition\b|\brole\b|\bdesignation\b"),
    ("first_name", r"first[\s_-]?name|\bfname|given|forename"),
    ("last_name", r"last[\s_-]?name|\blname|surname|family[\s_-]?name"),
    ("company_name", r"compan(?:y|ies)\s*name|business\s+name|organi[sz]ation(?:\s+name)?|trading\s+name|"
                     r"supplier\s+name|contractor\s+name|legal\s+name|registered\s+name|\bfirm\b|\bcompany\b"),
    ("contact_name", r"contact\s+(?:name|person)|full[\s_-]?name|your\s+name|\bname\b"),
    ("address_line2", r"address\s*(?:line)?\s*2|line\s*2\b|address2"),
    ("address_line1", r"address\s*(?:line)?\s*1|line\s*1\b|address1|street|registered\s+(?:office|address)|"
                      r"business\s+address|company\s+address|\baddress\b"),
    ("town", r"\btown\b|\bcity\b"),
    ("county", r"\bcounty\b"),
    ("postcode", r"post\s*code|postal\s*code|\bzip\b"),
    ("country", r"\bcountry\b"),
    ("heard", r"hear\s+(?:about|of)\s+us|how\s+did\s+you\s+(?:hear|find)|\breferr(?:al|ed)\s+by\b"),
    ("message", r"message|comments?|additional\s+(?:information|details|notes)|anything\s+else|notes|enquiry|details"),
]

# Our trades (checkbox / multi-select options). Never gas, asbestos, lifts, M&E design, pest control, cleaning-only...
OUR_TRADES = re.compile(
    r"general\s+(?:building|repairs?|maintenance|builder)|repairs?\s+(?:and|&)\s+maintenance|reactive|responsive|"
    r"planned\s+maintenance|handyman|multi[\s-]?trade|plumb|electric|carpent|joiner|roof|gutter|drain|"
    r"plaster|decorat|painting|tiling|tiler|floor|fire\s+door|fire\s+stop|passive\s+fire|locksmith|\blocks?\b|"
    r"glaz|window|door|brick|masonry|pointing|render|damp|mould|leak|escape\s+of\s+water|water\s+damage|"
    r"refurb|void|kitchen|bathroom|cladding|paving|fenc|decking|scaffold|access\s+control|door\s+entry|"
    r"waste|clearance|boarding|make\s+safe|insurance\s+(?:repair|reinstatement|work)|reinstatement|building\s+works", re.I)
NOT_OUR_TRADES = re.compile(r"\bgas\b|asbestos|\blift|elevator|pest|cleaning\s+only|\bm\s*&\s*e\b|design|architect|"
                            r"survey|legal|solicitor|accountan|security\s+guard|catering|it\s+services|landscap|tree\s+surg",
                            re.I)
# Areas (checkbox / select options): London and the South East only.
OUR_AREAS = re.compile(r"\blondon\b|south\s*east|home\s+counties|hertford|\bherts\b|essex|\bkent\b|surrey|sussex|"
                       r"berkshire|\bberks\b|buckingham|\bbucks\b|bedford|\bbeds\b|\bm25\b", re.I)
COMPANY_TYPE_PREF = re.compile(r"private\s+limited|limited\s+company|\bltd\b|\blimited\b", re.I)
YES = re.compile(r"^\s*yes\b", re.I)
# Yes/No questions we can answer honestly from the profile (anything else: left for Ray).
YES_QUESTIONS = re.compile(
    r"public\s+liability|employer'?s?\s+liability|insur|\bchas\b|\bssip\b|safe\s*contractor|accredit|"
    r"limited\s+company|registered\s+(?:with\s+)?companies\s+house|vat\s+registered|registered\s+for\s+vat|"
    r"waste\s+carrier|24\s*/?\s*7|out\s+of\s+hours|emergenc|warrant|london", re.I)

ABOUT_SHORT = ("ConstFix Ltd is a London repairs and maintenance contractor for managing agents, block managers, housing "
               "associations, landlords and insurers, mainly in blocks of flats. Our 30+ tradespeople cover plumbing, "
               "electrics, leaks, damp and mould, roofs, fire doors, voids and refurbishment across London and the "
               "towns within about an hour of it.")


def _key(f: dict) -> str:
    return " ".join((f.get("label") or "", f.get("name") or "", f.get("id") or "", f.get("ph") or "",
                     f.get("group") or "")).lower()


def _what(key: str) -> str | None:
    for k, pat in MAP:
        if re.search(pat, key, re.I):
            return k
    return None


def is_sensitive(f: dict) -> bool:
    key = _key(f)
    return f.get("type") == "password" or bool(SENSITIVE.search(key)) or bool(
        SENSITIVE_NAME.search((f.get("name") or "") + " " + (f.get("id") or "")))


def _money(amount: str, f: dict) -> str:
    n = int(re.sub(r"\D", "", amount or "0") or 0)
    if f.get("type") == "number" or re.search(r"(?:^|\D)0{3}(?:\D|$)|digits|numbers?\s+only", f.get("ph") or ""):
        return str(n)
    return f"£{n:,}"


def _date(iso: str, f: dict) -> str:
    if f.get("type") == "date":
        return iso
    y, m, d = (iso or "0000-00-00").split("-")
    return f"{d}/{m}/{y}"


def values_for(prof: dict) -> dict[str, str]:
    """Answers by field key (everything we may type). Nothing sensitive is ever in here."""
    p = prof
    acc = [f"CHAS {p.get('chas_number')} (valid to {_date(p.get('chas_expiry', ''), {})})",
           f"SafeContractor {p.get('safecontractor_number')} (valid to {_date(p.get('safecontractor_expiry', ''), {})})",
           f"Upper-tier waste carrier {p.get('waste_licence')}"]
    other = (p.get("other_accreditations") or "").strip()
    if other and not other.lower().startswith("none"):
        acc.append(other)
    full = f"{p.get('contact_first_name', '')} {p.get('contact_last_name', '')}".strip()
    trades = p.get("trades") or ("General repairs and maintenance, plumbing, electrical, carpentry and joinery, "
                                 "drainage and gutters, leak detection, damp and mould, roofing, fire doors (FD30/FD60) "
                                 "and fire stopping, doors, locks and glazing, plastering, decorating, tiling, flooring, "
                                 "brickwork and repointing, voids and refurbishment, waste removal")
    out = {
        "company_name": p.get("company_name", ""), "company_number": p.get("company_number", ""),
        "vat_number": p.get("vat_number", ""), "company_type": p.get("company_type", ""),
        "email": p.get("contact_email", ""), "accounts_email": p.get("accounts_email", ""),
        "phone": p.get("contact_phone", ""), "website": p.get("website", ""),
        "first_name": p.get("contact_first_name", ""), "last_name": p.get("contact_last_name", ""),
        "contact_name": full, "contact_role": p.get("contact_role", ""), "director": p.get("director", ""),
        "address_line1": p.get("address_line1", ""), "address_line2": "", "town": p.get("town", ""),
        "county": "", "postcode": p.get("postcode", ""), "country": p.get("country", ""),
        "chas": p.get("chas_number", ""), "safecontractor": p.get("safecontractor_number", ""),
        "constructionline": "", "ssip": "Yes: CHAS (SSIP Deem to Satisfy) and SafeContractor",
        "waste_licence": p.get("waste_licence", ""), "insurer": p.get("insurer", ""),
        "insurance_policy": p.get("insurance_policy", ""), "insurance_expiry": p.get("insurance_expiry", ""),
        "public_liability": p.get("public_liability", ""), "employers_liability": p.get("employers_liability", ""),
        "professional_indemnity": p.get("professional_indemnity", ""), "accreditations": "; ".join(acc),
        "year_established": p.get("year_established", ""), "staff_count": p.get("staff_count", ""),
        "turnover": p.get("turnover_band", ""), "references": p.get("references", ""),
        "response_time": p.get("response_time", ""), "hs_contact": p.get("hs_contact", ""),
        "areas": p.get("areas", ""), "trades": trades, "about": ABOUT_SHORT, "heard": "Online search",
        "message": ("We would like to register as an approved contractor. ConstFix Ltd is a London repairs and "
                    f"maintenance contractor (company no. {p.get('company_number')}), CHAS and SafeContractor accredited, "
                    "with £5m public liability and £10m employers' liability insurance. Our capability statement and "
                    f"certificates are attached where the form allows. Contact: {full}, {p.get('contact_email')}, "
                    f"{p.get('contact_phone')}."),
    }
    return {k: v for k, v in out.items() if v is not None}


def _fit(text: str, maxlen: int | None) -> str | None:
    if not maxlen or len(text) <= maxlen:
        return text
    cut = text[:maxlen]
    dot = cut.rfind(". ")
    return cut[:dot + 1] if dot > maxlen * 0.5 else None


def _choice(options: list[dict], want: re.Pattern, avoid: re.Pattern | None = None) -> str | None:
    for o in options or []:
        t = (o.get("t") or "").strip()
        if t and o.get("v", "x") != "" and want.search(t) and not (avoid and avoid.search(t)):
            return o["v"]
    return None


def classify_registration(info: dict, form: dict, prof: dict, docs: dict, *, allow_privacy_tick: bool | None = False
                          ) -> tuple[dict, list[dict]]:
    """-> (notes, plan). notes['auto'] = True only when nothing required is left for Ray and there is no account
    sign-up, required declaration, required sensitive box or CAPTCHA. Plan steps never hold sensitive values."""
    vals = values_for(prof)
    plan: list[dict] = []
    left: list[dict] = []          # {'label', 'why'}: what Ray would have to do himself
    sens_opt: list[str] = []       # optional sensitive boxes left blank
    filled: list[dict] = []
    declarations: list[str] = []
    captcha = list(captcha_signals(info))
    account = False
    privacy_label = ""
    radios: dict[str, list[dict]] = {}
    files_used: set[str] = set()

    def leave(f: dict, why: str) -> None:
        left.append({"label": (f.get("label") or f.get("ph") or f.get("name") or "")[:90], "why": why,
                     "name": (f.get("name") or "")[:60], "required": bool(f.get("req"))})

    for f in form.get("fields", []):
        t = f.get("type") or ""
        if t in ("hidden", "submit", "button", "image", "reset") or not f.get("vis") or is_honeypot(f):
            continue
        key = _key(f)
        label = (f.get("label") or f.get("ph") or f.get("name") or "")[:90]
        step = {"i": f["i"], "frame": form["frame"], "label": label}
        if QUIZ.search(key):
            captcha.append("field:" + label[:60])
            continue
        if t == "password" or (ACCOUNT.search(key) and t in CHECK_TEXT):
            account = True
            leave(f, "account sign-up (password / username): you set it yourself")
            continue
        if is_sensitive(f):
            if f.get("req"):
                leave(f, "bank, tax-reference, ID or password details: you type these yourself")
            else:
                sens_opt.append(label)              # optional: left blank, the form can still go
            continue
        if t == "checkbox":
            # the box's own words decide marketing / declaration / privacy (a group title like 'Trades you offer'
            # must not make every trade box look like marketing)
            text = " ".join((f.get("label") or "", f.get("name") or "", f.get("id") or "")).lower()
            if MARKETING.search(text):
                if f.get("req"):
                    leave(f, "required marketing tick: never ticked")
                continue
            if DECLARATION.search(text) and not (PRIVACY_ONLY.search(text) and not re.search(
                    r"declare|certify|true|accurate|correct|conditions|terms|code\s+of|bind|contract", text, re.I)):
                declarations.append(label)
                if f.get("req"):
                    leave(f, "declaration / terms: you read and tick it yourself")
                continue
            if PRIVACY_ONLY.search(text):
                if f.get("req"):
                    if allow_privacy_tick is True:
                        privacy_label = privacy_label or label
                        plan.append({**step, "act": "tick"})
                    else:
                        leave(f, "privacy tick (you haven't allowed privacy ticks)")
                continue
            # a trade / area option rendered as a tick box
            grp = (f.get("group") or "").lower()
            own = (f.get("label") or "")
            if re.search(r"trade|service|work|categor|disciplin|special", grp) and OUR_TRADES.search(own) \
                    and not NOT_OUR_TRADES.search(own):
                plan.append({**step, "act": "tick"})
                filled.append({"label": label, "key": "trades"})
            elif re.search(r"area|region|cover|location|county|counties", grp) and OUR_AREAS.search(own):
                plan.append({**step, "act": "tick"})
                filled.append({"label": label, "key": "areas"})
            elif f.get("req"):
                leave(f, "a required tick box we can't answer for you")
            continue
        if t == "radio":
            radios.setdefault(f.get("name") or str(f["i"]), []).append(f)
            continue
        if t == "file":
            doc = _doc_for(key, docs, files_used)
            if doc:
                files_used.add(doc)
                plan.append({**step, "act": "upload", "files": [docs[doc]["path"]], "doc": doc})
                filled.append({"label": label, "key": f"document:{doc}"})
            elif f.get("req"):
                leave(f, "a document we don't have on file (e.g. H&S policy): you attach it")
            continue
        what = _what(key)
        if f.get("tag") == "select":
            opts = f.get("options") or []
            v = None
            if what == "company_type":
                v = _choice(opts, COMPANY_TYPE_PREF, re.compile(r"sole|partnership|llp|plc|charity", re.I))
            elif what == "country":
                v = _choice(opts, re.compile(r"united\s+kingdom|^uk$|great\s+britain|^gb$|^england$", re.I))
            elif what == "areas":
                v = _choice(opts, re.compile(r"\blondon\b", re.I)) or _choice(opts, OUR_AREAS)
            elif what == "trades":
                v = _choice(opts, re.compile(r"general\s+(?:building|repairs?|maintenance)|multi[\s-]?trade|"
                                             r"repairs?\s+(?:and|&)\s+maintenance|maintenance", re.I), NOT_OUR_TRADES) \
                    or _choice(opts, OUR_TRADES, NOT_OUR_TRADES)
            elif what == "heard":
                v = _choice(opts, re.compile(r"search|google|online|internet|web", re.I)) or \
                    _choice(opts, re.compile(r"^other\b", re.I))
            elif what in ("ssip", "chas", "safecontractor") or YES_QUESTIONS.search(key):
                v = _choice(opts, YES)
            elif what in ("staff_count", "turnover", "year_established") and vals.get(what):
                v = _band(opts, vals[what])
            if v is not None:
                plan.append({**step, "act": "select", "value": v})
                filled.append({"label": label, "key": what or "choice"})
            elif f.get("req"):
                leave(f, "a required choice we can't answer from your profile")
            continue
        if t not in CHECK_TEXT and t != "number":
            if f.get("req"):
                leave(f, f"a required '{t}' box we can't answer")
            continue
        value = None
        if what == "phone":
            value = phone_value({"form_phone": vals["phone"]}, f)
        elif what in ("public_liability", "employers_liability", "professional_indemnity") and vals.get(what):
            value = _money(vals[what], f)
        elif what == "insurance_expiry" and vals.get(what):
            value = _date(vals[what], f)
        elif what == "website":
            value = vals["website"] if t == "url" else vals["website"].replace("https://", "")
        elif what == "address_line1" and f.get("tag") == "textarea":
            value = f"{vals['address_line1']}, {vals['town']} {vals['postcode']}"
        elif what:
            value = vals.get(what) or None
        if value is None and t == "date":
            value = None
        if value is not None and t == "number" and not re.fullmatch(r"\d+", str(value)):
            value = re.sub(r"\D", "", str(value)) or None
        if value is not None and sensitive_problem(str(value), "company_number" if what == "company_number" else
                                                   "vat_number" if what == "vat_number" else
                                                   "contact_phone" if what == "phone" else ""):
            value = None                                   # belt and braces: never type anything sensitive-looking
        if value is not None:
            fitted = _fit(str(value), f.get("maxlen"))
            if fitted is None and what in ("about", "message", "trades", "areas", "accreditations"):
                fitted = _fit(ABOUT_SHORT if what == "about" else str(value)[: f["maxlen"]], f.get("maxlen"))
            if fitted:
                plan.append({**step, "act": "fill", "value": fitted, "key": what})
                filled.append({"label": label, "key": what})
                continue
        if f.get("req"):
            leave(f, "nothing on file for this (answer it in /profile, or fill it yourself)" if what else
                  "a required question we can't answer from your profile")
    for name, group in radios.items():
        glabel = ((group[0].get("group") or name) or "")[:90]
        key = " ".join((glabel, name)).lower()
        req = any(g.get("req") for g in group)
        if SENSITIVE.search(key):
            if req:
                left.append({"label": glabel, "why": "bank / tax / ID question: you answer it", "name": name[:60],
                             "required": True})
            continue
        pick = None
        what = _what(key)
        if what == "company_type":
            pick = next((g for g in group if COMPANY_TYPE_PREF.search(g.get("label") or "")), None)
        elif YES_QUESTIONS.search(key) and not DECLARATION.search(key):
            pick = next((g for g in group if YES.search(g.get("label") or "")), None)
        elif what == "heard":
            pick = next((g for g in group if re.search(r"search|google|online|internet|web|other", g.get("label") or "",
                                                       re.I)), None)
        if pick is not None:
            plan.append({"i": pick["i"], "frame": form["frame"], "act": "radio", "label": glabel})
            filled.append({"label": glabel, "key": what or "yes_no"})
        elif req:
            left.append({"label": glabel, "why": "a required question we can't answer from your profile",
                         "name": name[:60], "required": True})
    required_left = [x for x in left if x.get("required")]
    notes = {
        "account": account, "captcha": bool(captcha), "captcha_signals": captcha[:6],
        "declarations": declarations[:6], "sensitive_optional_blank": sens_opt[:8],
        "left_for_ray": required_left[:15], "filled": filled[:60], "privacy_tick": privacy_label[:120],
        "fields": len([f for f in form.get("fields", []) if f.get("vis")]),
    }
    notes["auto"] = not (account or captcha or required_left)
    notes["why_not_auto"] = ("account sign-up" if account else "CAPTCHA" if captcha else
                             "; ".join(sorted({x["why"] for x in required_left}))[:300] if required_left else "")
    return notes, plan


def _doc_for(key: str, docs: dict, used: set[str]) -> str | None:
    order = []
    if re.search(r"insur|liabil|\bpl\b|\bel\b", key):
        order.append("insurance")
    if re.search(r"\bchas\b|\bssip\b|accredit|h\s*&\s*s\s+cert|safety\s+cert", key):
        order.append("chas")
    if re.search(r"capabilit|brochure|company\s+(?:profile|information|info)|portfolio|overview", key):
        order.append("capability")
    if re.search(r"health\s*(?:and|&)\s*safety\s+policy|method\s+statement|risk\s+assess|policy\s+document|"
                 r"\bcv\b|photo|id\b|identity|passport|licen", key):
        return None                                 # documents we don't hold (or never send): Ray attaches them
    if not order and re.search(r"upload|attach|document|supporting|file|certificate", key):
        order = ["capability", "insurance", "chas"]
    for d in order:
        if d in docs and d not in used:
            return d
    return None


def _band(options: list[dict], value: str) -> str | None:
    """Pick the option whose number range contains value (e.g. '35' -> '26-50'); None when unclear."""
    try:
        n = int(re.sub(r"\D", "", value))
    except ValueError:
        return None
    for o in options or []:
        t = (o.get("t") or "").replace(",", "")
        nums = [int(x) for x in re.findall(r"\d+", t)]
        if not nums or o.get("v", "x") == "":
            continue
        if re.search(r"\+|over|more\s+than|above", t) and len(nums) == 1 and n >= nums[0]:
            return o["v"]
        if re.search(r"under|less\s+than|up\s+to|below", t) and len(nums) == 1 and n < nums[0]:
            return o["v"]
        if len(nums) >= 2 and nums[0] <= n <= nums[1]:
            return o["v"]
    return None


def mask_selectors(form: dict, notes: dict) -> list[int]:
    """Field indexes whose content must never appear in a proof picture (sensitive boxes, typed or not)."""
    return [f["i"] for f in form.get("fields", []) if is_sensitive(f)]


__all__ = ["classify_registration", "values_for", "is_sensitive", "mask_selectors", "HONEYPOT"]
