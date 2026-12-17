"""inspect_form: find a firm's general enquiry form and note everything that stops an honest, compliant send.

Classification (`classify`) is pure Python over the dict browser.analyse() returns, so it is testable offline.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

from . import answers as A
from . import browser as B

CONTACT_LINK = re.compile(r"contact|enquir|inquir|get[\s_-]?in[\s_-]?touch", re.I)
# Ray 16 Dec 04:30 ('no contact form found'): the contact page is often linked under other words - 'Let's connect',
# 'Talk to us', 'Speak to us', 'Reach out', 'Say hello', 'Request a call back'. Followed only on the firm's own site.
CONTACT_MORE = re.compile(r"let'?s[\s_-]?(?:talk|connect|chat)|talk[\s_-]?to[\s_-]?us|speak[\s_-]?(?:to|with)[\s_-]?us|"
                          r"reach[\s_-]?(?:us|out)|write[\s_-]?to[\s_-]?us|message[\s_-]?us|say[\s_-]?hello|drop[\s_-]?us|"
                          r"(?:request|book|arrange)[\s_-]?a[\s_-]?call[\s_-]?back|call[\s_-]?back[\s_-]?request|"
                          r"\bconnect[\s_-]?with[\s_-]?us|find[\s_-]?us\b|our[\s_-]?offices?\b", re.I)
# Any CAPTCHA or bot check (Ray, 15 Dec: we only use forms WITHOUT one; never try to pass one): reCAPTCHA v2/v3/
# invisible/Enterprise, hCaptcha, Cloudflare Turnstile, Friendly Captcha, MTCaptcha, Arkose/FunCaptcha, GeeTest,
# DataDome/PerimeterX challenges, plugin captchas, and maths / "are you human" questions.
CAPTCHA_SRC = re.compile(r"recaptcha|hcaptcha|turnstile|friendly-?captcha|friendly-?challenge|frc-captcha|mtcaptcha|"
                         r"funcaptcha|arkoselabs|arkose|geetest|captcha-delivery|perimeterx|px-captcha|captcha", re.I)
_W = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
QUIZ = re.compile(r"captcha|anti[\s-]?spam|spam\s+(?:check|question|protection)|are\s+you\s+(?:a\s+)?human|"
                  r"not\s+a\s+(?:ro)?bot|prove\s+you(?:'re|\s+are)\s+(?:a\s+)?human|human\s+(?:check|verification)|"
                  r"security\s+(?:question|code|check)|verification\s+code|enter\s+the\s+(?:code|characters|letters)|"
                  r"type\s+the\s+(?:code|characters|letters|word)|"
                  # maths: '3 + 4 =', 'what is 7 x 2?', 'five plus two' - small numbers only, so phone numbers
                  # like '020-7946-0000' never match
                  r"\b\d{1,2}\s*(?:\+|×|\*|plus|minus|times)\s*\d{1,2}\b|"
                  r"\b\d{1,2}\s*(?:-|−|x)\s*\d{1,2}\s*(?:=|\?)|"
                  rf"\b(?:{_W}|\d{{1,2}})\s+(?:plus|minus|times|multiplied\s+by|added\s+to)\s+(?:{_W}|\d{{1,2}})\b|"
                  rf"(?:what\s+is|how\s+much\s+is|solve|calculate)\s+(?:{_W}|\d{{1,2}})\s*(?:-|−|x)\s*(?:{_W}|\d{{1,2}})\b|"
                  rf"sum\s+of\s+(?:{_W}|\d{{1,2}})\s+and\s+(?:{_W}|\d{{1,2}})", re.I)
# Tick boxes (Ray decides on privacy ticks: settings.allow_privacy_tickbox). Strict: anything that smells of
# marketing is marketing, even when it also mentions the privacy policy.
# Ray 16 Dec 04:30: a marketing / newsletter / third-party box is ticked ONLY when the form REQUIRES it (required /
# aria-required attribute, an asterisk, or the form's own error after Send says it must be ticked) - switch
# forms.tick_required_marketing; it is logged as 'required marketing' in the auto_answered event. An optional
# marketing box always stays unticked. Ray 04:33: privacy / terms ACCEPTANCE boxes are ticked even when not marked
# required (classify, ACCEPT below).
MARKETING = re.compile(
    r"marketing|newsletter|mailing\s+list|e-?mail\s+list|subscri|promotion|promotional|special\s+offers?|\boffers?\b|"
    r"discount|keep\s+me\s+(?:informed|updated|posted|in\s+the\s+loop)|latest\s+(?:news|offers|updates|properties|listings)|"
    r"\bnews\b|hear\s+(?:about|more\s+about)|third[\s-]+part(?:y|ies)|\bpartners?\b|carefully\s+selected|"
    r"selected\s+(?:companies|organisations|organizations)|\bevents\b|products?\s+(?:and|&)\s+services|"
    r"(?:receive|send\s+me|get)\s+(?:occasional\s+|regular\s+|future\s+)?(?:e-?mails?|information|communications?|updates|"
    r"news|messages|texts?|sms|offers)|\bsms\b|text\s+messages?|\bby\s+post\b|property\s+alerts?|\balerts?\b|"
    r"opt[\s-]?in|similar\s+(?:products|services)|other\s+(?:products|services)", re.I)
PRIVACY = re.compile(
    r"privacy\s+(?:policy|notice|statement)|\bprivacy\b|terms(?:\s+(?:and|&)\s+conditions|\s+of\s+(?:use|service|business))?|"
    r"data\s+protection|\bgdpr\b|"
    r"(?:stor|process|us|hold|retain|record|collect|keep)\w*\s+(?:of\s+)?my\s+(?:personal\s+)?(?:data|details|information)|"
    r"i\s+(?:have\s+read|accept|agree|consent)|"
    r"(?:respond|reply|deal|handle|answer)\w*\s+(?:to\s+|with\s+)?(?:my|this|the)\s+(?:enquiry|inquiry|request|message|query)|"
    r"contact(?:ed)?\s+(?:me\s+)?(?:about|regarding|in\s+relation\s+to|in\s+response\s+to)\s+(?:my|this)\s+"
    r"(?:enquiry|inquiry|request|message|query)", re.I)


# Legal declarations, payment authorities, credit checks, signatures: never ticked by the bot (they need Ray)
DECLARATION = re.compile(
    r"\bi\s+(?:hereby\s+)?declare\b|\bdeclaration\b|statement\s+of\s+truth|legally\s+binding|\bsignature\b|"
    r"\bsign(?:ed)?\s+(?:on\s+behalf|this)|authori[sz]e?\w*\s+(?:you\s+|us\s+)?(?:to\s+)?(?:debit|charge|take\s+(?:a\s+)?payment|"
    r"(?:a\s+)?credit\s+(?:check|search))|credit\s+(?:check|search)|direct\s+debit|\bguarantor\b", re.I)
# Ray (15 Dec 23:53, 'yes click them i agree'): other REQUIRED consent boxes on contact forms are ticked too
# (forms.tick_required_consents): 'I confirm my details are correct', 'I'm happy to be contacted', 'I understand...',
# GDPR / data boxes. Never marketing, never a declaration, never on a sign-up / account / payment page.
CONSENT = re.compile(
    r"\bi\s+(?:confirm|understand|acknowledge|accept|agree|consent|authori[sz]e\s+you\s+to\s+(?:contact|store|use))\b|"
    r"\bconfirm\s+(?:that\s+)?(?:my|the|these|all|this)\b|(?:details|information)\s+(?:provided\s+)?(?:is|are)\s+"
    r"(?:correct|accurate|true)|\b(?:happy|willing|content)\s+(?:for\s+you\s+)?to\s+be\s+contacted|\bhappy\s+for\s+(?:you|us)\s+to\s+"
    r"(?:contact|call|e-?mail|respond|reply|get\s+in\s+touch)|\b(?:you|we)\s+(?:may|can)\s+contact\s+me\b|\bcontact\s+me\b|"
    r"permission\s+to\s+(?:contact|store|use|process)|\bconsent\b|"
    r"\b(?:i\s+am|i'?m)\s+(?:ok(?:ay)?|happy|fine|content)\s+with\s+(?:this|that|it|the\s+above)\b|\bgdpr\b|data\s+(?:protection|processing|policy)|"
    r"\bterms\b|\bconditions\b|\bpolicy\b|\bagree\b|\baccept\b|\backnowledge\b|\bconfirm\b", re.I)


# An OPTIONAL box that only accepts the privacy policy / terms / data handling for this enquiry, or agrees to be
# contacted about it (Ray 04:33, "why you not ticking i accept privacy policy"): ticked like a required one.
ACCEPT = re.compile(r"privacy|terms|conditions|\bpolicy\b|\bgdpr\b|data\s+protection|(?:stor|process|us|hold|keep)\w*\s+"
                    r"(?:and\s+\w+\s+)?(?:of\s+)?(?:my|the)\s+(?:personal\s+)?(?:data|details|information)|(?:be|being)\s+"
                    r"contacted|contact\s+me\b|(?:respond|reply)\w*\s+to\s+(?:my|this)", re.I)


# a box that SAYS it isn't marketing (live 16 Dec mrleak.co.uk: 'I am happy for Mr Leak to contact me about this
# enquiry. We do not share your details and we do not send marketing.') - those sentences don't make it marketing
NOT_MARKETING = re.compile(r"[^.]*\b(?:we|they)\s+(?:will\s+)?(?:do\s+not|don'?t|never|will\s+not|won'?t)\s+(?:\w+\s+){0,4}?"
                           r"(?:send|share|sell|pass|use)\b[^.]*\.?", re.I)


def tick_kind(text: str) -> str:
    """'marketing' | 'declaration' | 'privacy' | 'consent' | 'other' for a check box's label. Marketing wins over
    everything (ticked only where the form requires it), then a legal declaration (never ticked by the bot). A
    consent / privacy / marketing box that also states a fact about the sender is a declaration (claims_about_us)."""
    if MARKETING.search(NOT_MARKETING.sub(" ", text or "")):
        return "declaration" if claims_about_us(text) else "marketing"
    if DECLARATION.search(text or ""):
        return "declaration"
    if PRIVACY.search(text or ""):
        return "declaration" if claims_about_us(text) else "privacy"
    if CONSENT.search(text or ""):
        return "declaration" if claims_about_us(text) else "consent"
    return "other"


# CONV1 (review A4, 16 Dec): a consent / privacy / marketing box that ALSO states a fact about whoever sends the form
# - 'I confirm that I am the owner of the property and accept the privacy policy', 'I am a landlord and agree to be
# contacted', 'I own the property and consent...', 'as the leaseholder I agree...', '... about my property' - is a
# declaration we can't make: never ticked, and a form that insists on it is skipped honestly. No claim: 'I am happy /
# okay / aware / interested', 'I have read', 'I am over 18', 'I am a business / contractor', 'I am the owner of this
# email address'. Any odd token in a label is only text.
_FEEL = re.compile(r"(?:ok(?:ay)?|happy|fine|content|aware|willing|glad|interested|agreeing|consenting|giving|submitting|"
                   r"sending|providing|accepting|requesting|contacting|writing|enquiring|making|asking|completing|"
                   r"filling|not\s+a\s+robot)\b", re.I)
_I_AM = re.compile(r"\bi\s*(?:am|'m|’m)\s+(.{0,80}?)(?=[.;,:!?()]|\s(?:and|but|&)\s|\sor\s(?!(?:over|older|above)\b)|$)",
                   re.I)
_I_HAVE = re.compile(r"\bi\s+(?:have|own|rent|live|reside|occupy|lease)\b(?!\s+(?:read|understood|reviewed|seen|looked|"
                     r"been|had|checked|noted|taken|given|provided|consented|agreed|accepted|no\s+objection)\b)", re.I)
_MY_THING = re.compile(r"\bmy\s+(?:own\s+)?(?:property|properties|home|house|flat|apartment|tenancy|lease|building|block|"
                       r"landlord|letting\s+agent|managing\s+agent|mortgage)\b|\b(?:as|you\s+are|we\s+are)\s+(?:the|a|an)\s+"
                       r"(?:legal\s+|registered\s+)?(?:property\s+|home\s*)?(?:owner|landlord|tenant|leaseholder|resident|"
                       r"freeholder|occupier|applicant|buyer|seller|vendor)s?\b", re.I)
_OK_STATUS = re.compile(r"(?:owner|holder|user)\s+of\s+(?:this|the|these)\s+(?:e-?mail|phone|telephone|mobile|number|"
                        r"contact|details|information)|(?:the\s+)?(?:person|sender|individual)\s+(?:named|submitting|"
                        r"sending|completing|making)|authori[sz]ed\s+to\s+(?:submit|send|make|complete|provide|give|share)|"
                        r"\b(?:uk|british)\s+(?:resident|based)|(?:resident|based)\s+in\s+the\s+(?:uk|united\s+kingdom)",
                        re.I)


def claims_about_us(text: str) -> bool:
    """True when the label states something about the sender beyond agreeing (an owner / landlord / tenant / resident,
    owning / renting / living somewhere, 'my property') that isn't true for ConstFix / Ray."""
    t = re.sub(r"<[^<>]{0,40}>", " ", text or "")
    if _MY_THING.search(t) or _I_HAVE.search(t):
        return True
    for m in _I_AM.finditer(t):
        c = m.group(1).strip()
        if not c or _FEEL.match(c) or _OK_STATUS.search(c) or A.is_true_for_us(c):
            continue
        return True
    return False


def _mailto_address(action) -> str:
    """'mailto:Info@Firm.co.uk?subject=x' -> 'info@firm.co.uk' ('' for any other action)."""
    a = (action or "").strip()
    if not a.lower().startswith("mailto:"):
        return ""
    from urllib.parse import unquote
    addr = unquote(a[7:].split("?", 1)[0]).split(",")[0].strip().lower()
    return addr if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", addr) else ""


# a form that only opens the visitor's email program (action="mailto:", or a note saying so, any language): nothing
# reaches their server (INV1, live 15 Dec: mlpropertyconsulting.co.uk 'Отправить по email')
MAILTO_NOTE = re.compile(r"mailto:|(?:opens?|launch(?:es)?|starts?)\s+(?:up\s+)?(?:your|the|a)\s+(?:default\s+)?(?:e-?mail|mail)\s+"
                         r"(?:program|programme|client|app|application|software)|(?:e-?mail|mail)\s+(?:program|programme|client|"
                         r"app)\s+will\s+open|data\s+(?:is|are)\s+not\s+sent\s+to\s+(?:the|our)\s+(?:site|website|server)|"
                         r"почтов\w*\s+(?:программ|клиент)|не\s+(?:отправля|передаю)\w*\s+на\s+сервер|"
                         r"e-?mail-?programm|programme\s+de\s+messagerie|client\s+de\s+messagerie|programa\s+de\s+correo|"
                         r"cliente\s+de\s+correo|programma\s+di\s+posta|programa\s+de\s+e-?mail|"
                         # BUG2 (live 15-16 Dec): 'This opens a draft in your email app', 'open a prepared email in
                         # your mail app', 'Your email app should open with the enquiry ready to send', 'Nothing entered
                         # here is sent to or stored by this website', 'your details arrive as a WhatsApp message'
                         r"(?:opens?|launch(?:es)?|starts?|creates?)\s+(?:up\s+)?(?:a|an|the)\s+(?:draft|prepared|pre-?filled|"
                         r"ready(?:-made)?|new)(?:\s+(?:e-?mail|mail|message|enquiry))?\b[^.]{0,40}?\b(?:e-?mail|mail)\s+(?:program|"
                         r"programme|client|app|application)|(?:e-?mail|mail)\s+(?:app|program|programme|client|application)\s+"
                         r"(?:should|will)\s+(?:now\s+)?(?:have\s+)?(?:open|launch)|nothing\s+(?:entered|you\s+enter|typed)\s+"
                         r"(?:here\s+)?is\s+sent\s+to|(?:as|via|by|through|in)\s+(?:a\s+)?(?:\w+\s+)?whatsapp\s+message|"
                         r"opens?\s+(?:in\s+)?whatsapp\s+(?:with|on)", re.I)
# a tenant's room / viewing / tenancy application form (INV1, live 15 Dec brenroseproperty 'Enquire about a room':
# we gave a move-in date and 'Under 3 months') - used only when the site has no general form, and then its optional
# tenancy questions stay EMPTY (we never invent a tenancy)
TENANT_FORM = re.compile(r"enquire\s+about\s+(?:a|the|this)\s+room|room\s+enquir|enquire\s+about\s+(?:a|the|this)\s+"
                         r"(?:property|flat|room)\b|book\s+(?:a\s+)?viewing|viewing\s+request|tenan(?:t|cy)\s+application|"
                         r"rental\s+application|apply\s+(?:for|to\s+rent)\s+(?:a|this|the)\s+(?:room|property|flat)|"
                         r"(?:preferred\s+)?move[\s-]?in\s+date|how\s+long\s+(?:do|would|will)\s+you\s+(?:need|like|want|stay)|"
                         r"length\s+of\s+(?:stay|tenancy)", re.I)
TENANT_KINDS = {"date", "time", "budget", "count", "length"}
COPY_ME = re.compile(r"send\s+(?:me\s+)?a\s+copy|e-?mail\s+(?:me\s+)?a\s+copy|copy\s+(?:to\s+)?(?:me|myself)|\bcc\s+(?:me|myself)|"
                     r"receive\s+a\s+copy|copy\s+of\s+(?:this|my|your)\s+(?:message|enquiry|submission|form)", re.I)
# a sign-up / account / payment page: nothing is ticked there by the bot (contractor sign-ups still need Ray)
SIGNUP = re.compile(r"create\s+(?:an?\s+|your\s+)?account|open\s+an?\s+account|register\s+(?:for\s+)?(?:an?\s+|your\s+)?account|"
                    r"sign[\s-]?up\s+(?:for\s+)?(?:an?\s+)?(?:account|free\s+trial)|(?:choose|create|set|confirm)\s+(?:a\s+|your\s+)?"
                    r"password|card\s+(?:number|details)|payment\s+(?:details|method|information)|billing\s+address|"
                    r"direct\s+debit|\bcheckout\b|supplier\s+registration|contractor\s+registration|"
                    r"(?:apply|register)\s+(?:to\s+(?:join|become)|as\s+an?\s+(?:approved\s+)?(?:contractor|supplier))", re.I)


# Boxes we never fill are in answers.FORBIDDEN (bank / tax / ID / password). Since Ray's 15 Dec rule, addresses,
# budgets, dates and counts are answered from our own data (answers.py), not skipped.
# Other questions we can answer honestly (kind -> what goes in a text box when it is required)
KINDS = [  # (kind, pattern)
    ("heard", r"hear\s+(?:about|of)\s+us|how\s+did\s+you\s+(?:hear|find|come\s+across)|where\s+did\s+you\s+(?:hear|find)|"
              r"find\s+out\s+about\s+us|\breferr(?:al|ed)\b|\blead\s+source\b|\bsource\b"),
    ("contact_method", r"(?:preferred|best)\s+(?:method|way|means)|contact\s+(?:method|preference)|"
                       r"how\s+(?:should|would|can|do)\s+(?:we|you\s+like\s+us\s+to)\s+(?:contact|reach|get\s+in\s+touch)|"
                       r"(?:contact|reply|respond)\s+(?:me\s+)?(?:by|via)\b|preferred\s+contact"),
    ("best_time", r"best\s+time|time\s+to\s+(?:call|contact|ring)|when\s+(?:should|can|is\s+best\s+to)\s+(?:we\s+)?call|"
                  r"convenient\s+time|\bavailability\b|call\s*back\s+time"),
    ("country", r"\bcountry\b"),
    ("city", r"\btown\b|\bcity\b"),
    ("who", r"are\s+you\s+an?\b|\bi\s+am\s+an?\b|\bi'?m\s+an?\b|who\s+are\s+you|your\s+role|you\s+are\s+an?\b|"
            r"^\s*(?:i\s+am|i'?m|you\s+are)\s*(?:\.\.\.|…|:|\*|\?|$)|"
            r"type\s+of\s+(?:customer|client|enquir\w*|contact)|\benquirer\b|customer\s+type|client\s+type|"
            r"interested\s+in\s+(?:buying|selling|letting|renting)|\brelationship\b"),
]
KIND_TEXT = {"heard": "Online search", "contact_method": "Email", "best_time": "Any time", "country": "United Kingdom",
             "city": "London", "who": "Contractor"}
KIND_PREF = {
    "heard": A.HEARD_PREF,                 # CONV1: search engine / online first, then their website, then 'Other'
    "contact_method": [r"e-?mail", r"phone|telephone|call"],
    "best_time": [r"\bany\s*time|anytime|no\s+preference|flexib|whenever|all\s+day|either"],
    "country": [r"united\s+kingdom|^\s*uk\s*$|great\s+britain|^\s*gb\s*$|^\s*england\s*$|^\s*britain\s*$"],
    "who": [r"^other\b|\bother\b", r"business|company|commercial|corporate|organi[sz]ation",
            r"supplier|contractor|trade|tradesperson|service\s+provider|partner|professional"],
}
NO_SOLICIT = re.compile(
    r"\bno\s+(?:sales|solicitations?|soliciting|marketing|cold[\s-]?call\w*)\b|\bunsolicited\b|\bsolicitations?\b|"
    r"\b(?:not|never)\s+(?:for|accept\w*|welcome|want|respond\s+to|reply\s+to)\s+(?:any\s+)?(?:sales|marketing|solicit\w*|cold)|"
    r"(?:don't|do\s+not)\s+(?:use\s+this\s+form\s+)?(?:for\s+)?(?:send\s+(?:us\s+)?)?(?:sales|marketing|solicit)|"
    r"\bsales\s+(?:enquiries|inquiries|calls|emails|pitches)\s+(?:will|are|is)\s+(?:not|be\s+ignored|ignored)", re.I)
# sentences that use the words about *their own* mailings (privacy notices), not about incoming pitches
OWN_MAILINGS = re.compile(r"\bwe\s+(?:will\s+)?(?:never|not|won't|do\s+not|don't)\s+(?:send|share|sell|pass)", re.I)
RESIDENT = re.compile(
    r"report\s+(?:a|an)\s+(?:repair|fault|problem|issue|defect|maintenance)|repairs?\s+request|maintenance\s+request|"
    r"request\s+a\s+repair|repairs?\s+reporting|tenant\s+(?:portal|login|repair)|resident\s+(?:portal|login|repair)|fixflo|"
    r"dwellant", re.I)
# the residents' version of a contact page named in its address (INV1, live 15 Dec: westbridgeblockmanagement.co.uk
# /contact?type=resident - 'Report an issue with your building', logged by them as resident report #9)
RESIDENT_QUERY = re.compile(r"(?:^|&)[\w-]*=(?:residents?|tenants?|repairs?|maintenance|report[\w-]*issue|leaseholders?)(?:&|$)",
                            re.I)
# a REQUIRED box like these means a residents' repair form (a property address alone does not: Ray, 15 Dec - our office
# address goes there)
RESIDENT_FIELD = re.compile(r"tenancy|your\s+landlord|tenant\s+(?:name|ref)", re.I)
# Ray 16 Dec 04:30 ('asks for a flat number just add a number'): a required flat / apartment number alone no longer
# makes a residents' form - it gets our office answer ('N/A', or '71' where only digits fit). It still does when the
# same form is about a repair / fault in someone's home (a residents' repair report: never used, Ray's rule).
FLAT_FIELD = re.compile(r"\b(?:flat|apartment)\s*(?:no\.?|number|#)", re.I)
REPAIR_CONTEXT = re.compile(r"\brepairs?\b|\bfault|\bdefect|\bleak|\bdamp\b|\bmould|\bbroken\b|not\s+working|"
                            r"describe\s+the\s+(?:issue|problem|fault)|(?:the|your)\s+(?:issue|problem)\b|maintenance\s+"
                            r"(?:request|issue|problem)|in\s+your\s+(?:flat|apartment|home|building)", re.I)
RELATABLE = ("yes_no", "general", "who", "property_side", "heard", "budget", "count", "date", "location")
CHOICE_KINDS = ("budget", "count", "date", "time", "town", "county", "address")
ADDRESS_KINDS = ("postcode", "flat_number", "house_number", "house_name", "block_name", "address_line2", "street",
                 "county", "town", "address")
MESSAGE_LABEL = re.compile(r"message|enquiry|inquiry|comment|details|how\s+can\s+we\s+help|question|tell\s+us|notes|"
                           r"requirements", re.I)
CAREERS = re.compile(r"careers?\b|vacanc|job\s+application|apply\s+for\s+(?:this|a|the)\s+(?:job|position|role)|"
                     r"\bcv\b|curriculum\s+vitae|r[ée]sum[ée]", re.I)
# other forms that are the wrong place for a supplier's note (used only when a general enquiry form may exist)
WRONG_FORM = re.compile(r"book\s+(?:a\s+|your\s+)?(?:free\s+)?(?:valuation|viewing|appraisal)|request\s+(?:a\s+)?"
                        r"(?:free\s+)?(?:valuation|viewing|appraisal)|(?:valuation|viewing)\s+(?:request|booking)|"
                        r"arrange\s+(?:a\s+)?viewing|instant\s+valuation|make\s+a\s+payment|pay\s+(?:your\s+)?(?:rent|"
                        r"invoice|service\s+charge)|newsletter|subscribe\s+to", re.I)
# BUG1 / coordinator 16 Dec: THE BOT NEVER BOOKS OR REQUESTS ANYTHING REAL. Live 15 Dec: #327 defoelettings booked a
# valuation at our address (Wed 16 Dec 17:00, a time-slot button pressed as Send); #509 hillsconsortium 'Request a free
# viewing'; #468 prestigesharedliving a stay (Arrive / Leave / Guests); #595 robteeservices a clean ('Preferred Time');
# #210 eatonpremier a valuation ('VALUATION TYPE'); #413 gpeersproperty a cash offer for our address; #469
# nationwidevehicleclaims a vehicle claim; #517 sofinityliving a tenant's room enquiry; #528 toplandlord a landlord's
# 'manage my property' form. Such a form is never filled: the site's general enquiry form is used, or none at all.
BOOKING_FORM = re.compile(
    r"\bbook(?:ing)?\s+(?:an?\s+|your\s+|my\s+)?(?:free\s+)?(?:[a-z-]+\s+)?(?:valuation|viewing|appraisal|appointment|"
    r"consultation|meeting|survey|visit|inspection|slot|session|stay|room|clean(?:ing)?)\b|"
    r"\b(?:request|arrange|schedule)\s+(?:an?\s+|your\s+|my\s+)?(?:free\s+)?(?:[a-z-]+\s+)?(?:valuation|viewing|appraisal|"
    r"appointment|meeting|visit|survey)\b|\b(?:valuation|viewing|appraisal|appointment|booking)\s+(?:request|form)\b|"
    r"\b(?:select|choose|pick)\s+(?:an?\s+|your\s+)?(?:preferred\s+)?(?:date|time|day|slot)\b|"
    r"\bavailable\s+(?:slots|times|dates)\b|\binstant\s+(?:valuation|offer)\b|\bcash\s+offer\b|"
    r"\bsell\s+(?:your|my)\s+(?:house|home|property)\b|\bwe\s+buy\s+any\b|"
    r"\b(?:start|make|submit)\s+(?:a|your|my)\s+claim\b|\bhad\s+an\s+accident\b|"
    r"\b(?:tenancy|rental|room|rent(?:al)?)\s+application\b|\bapply\s+(?:for|to\s+rent)\s+(?:a|this|the)\s+(?:room|property|flat|home)\b|"
    r"\bwould\s+you\s+like\s+to\s+live\b|\blooking\s+for\s+a\s+(?:room|home|flat)\b|\bfind\s+(?:a|your)\s+(?:room|home)\b|"
    r"\bmonthly\s+rent\b|\brental\s+income\b|\b(?:let|manage)\s+my\s+property\b|\blandlord\s+(?:enquiry|registration)\b|"
    r"\bswitching\s+agents?\b", re.I)
# a box asking WHEN (a viewing / valuation / visit / stay / clean) or for a stay's details; 'best time to call' isn't one
BOOKING_FIELD = re.compile(
    r"viewing|valuation|apprais|appointment|\bvisit\b|\barriv|\bdepart|check[\s-]?in|check[\s-]?out|move[\s-]?in|"
    r"\bguests?\b|\bnights?\b|length\s+of\s+stay|time\s*slot|\bslot\b|\bstart\s+date\b|\bhome\s+type\b|\broom\s+type\b|"
    r"date\s+of\s+(?:visit|viewing|valuation|survey|inspection|appointment|clean)|would\s+you\s+like\s+to\s+live", re.I)
# a generic 'preferred / desired / requested date or time' box makes it a booking form only when it is REQUIRED: an
# optional one is simply left empty (optional unknowns are never filled), so sending the form books nothing
BOOKING_WHEN = re.compile(r"(?:preferred|desired|requested|proposed|choose|select|pick)\s+(?:an?\s+)?(?:[a-z]+\s+)?"
                          r"(?:date|time|day)\b", re.I)
FREE_TEXT_LABEL = re.compile(r"^\W*(?:your\s+)?(?:subject|message|enquiry|inquiry|comments?|question|details|"
                             r"how\s+can\s+we\s+help(?:\s+you)?)\W*$", re.I)
NOT_BOOKING_FIELD = re.compile(r"\b(?:call|calling|contact|ring|reach|speak|respond|reply)\b|date\s+of\s+birth", re.I)
# a clock time; slot buttons often run together in the form's text ('09:0010:0011:00'), so no word boundaries
TIME_TOKEN = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*(?:am|pm))?", re.I)
WEEKDAY = re.compile(r"\b(?:mon|tue|wed|thu|fri|sat|sun)(?:day)?\b", re.I)


# ENH-B 17 Dec (Ray's sales@ inbox 16 Dec; live #608 noorfire.co.uk/quote 'Building type' + 'Services required',
# #963 hertscompliance.co.uk/quote): a QUOTE REQUEST FOR THE FIRM'S OWN SERVICES is a request for something real (they
# price a job at our address), so it is never filled - the site's general form is used, or none at all. Only when the
# form is plainly that: its address is a quote page or its own heading asks for a quote, AND it asks for the job's
# details (service / building / property type, size, number of floors / units ...). A contact form that merely
# mentions quotes, or a 'Get a quote' heading over name / email / message only, stays a contact form.
# OPEN DECISION for Ray: False = quote forms are filled again like any contact form (the BUG1 rule then no longer
# covers them). True (default) = never filled; the site's general form is used, or none at all.
QUOTE_REQUESTS_ARE_REQUESTS = True
QUOTE_PATH = re.compile(r"(?:^|/)(?:get-?(?:a-?|your-?|my-?)?|request-?(?:a-?)?|free-?|instant-?|online-?)?"
                        r"(?:quote|quotes|quotation|quotations|estimate)(?:-?(?:request|form|now))?"
                        r"(?:/|$|\.(?:html?|php|aspx?)$)", re.I)
QUOTE_HEAD = re.compile(r"\b(?:request|get|obtain|ask\s+for|receive)\s+(?:an?\s+|your\s+|my\s+|our\s+)?"
                        r"(?:(?:free|instant|fast|quick|no[\s-]obligation|fixed[\s-]price|online)\s+)*"
                        r"(?:quote|quotation|estimate)s?\b|\b(?:quote|quotation|estimate)\s+(?:request|form)\b|"
                        r"\bfree\s+(?:quote|quotation|estimate)\b|\binstant\s+quote\b", re.I)
JOB_DETAIL = re.compile(
    r"\bservices?\s+(?:required|needed|requested|of\s+interest|you\s+(?:need|require|want))|"
    r"\b(?:which|what)\s+services?\b|\btype\s+of\s+(?:service|work|job|building|property|premises|assessment|survey|"
    r"inspection|clean(?:ing)?|installation|alarm|system)\b|\b(?:building|property|premises|site)\s+(?:type|size|use)\b|"
    r"\bnumber\s+of\s+(?:floors|storeys|stories|units|flats|apartments|rooms|bedrooms|bathrooms|employees|staff|"
    r"occupants|doors|windows)\b|\bfloor\s+area\b|\bsquare\s+(?:feet|foot|metres|meters)\b|\bsq\.?\s*(?:ft|m)\b|"
    r"\bsize\s+of\s+(?:the\s+)?(?:building|property|premises|site|area|job)\b|\bproject\s+(?:type|details|size)\b|"
    r"\bwhat\s+(?:do\s+you\s+)?need\s+(?:doing|done)\b", re.I)


HOSTED_FORM = re.compile(r"jotform|typeform|formstack|cognitoforms|wufoo|zohopublic|forms\.zoho|paperform|tally\.so|"
                         r"123formbuilder|formsite|docs\.google\.com/forms|forms\.gle|forms\.office\.com|airtable\.com|"
                         r"fillout|hsforms|hubspot", re.I)


# an option the bot chooses instead of a booking one (inspect.SELECT_PREF / answers.TOPIC_PREF / ENQUIRY_PREF): its
# presence means the list is an enquiry-type list, not a booking question
NEUTRAL_OPTION = re.compile(r"\bgeneral\b|\bother\b|something\s+else|not\s+listed|call\s*-?\s*back|\bcontractors?\b|"
                            r"\bsuppliers?\b|partnership|new\s+business|business\s+(?:enquir|inquir|opportunit|development)|"
                            r"work\s+with\s+us", re.I)


def _question(f: dict) -> str:
    """What a box ASKS: a tick group's question, or the label without the words of its own options (a <select>
    inside its <label> reads 'Subject * General enquiry Book a viewing ...' - the options are not the question)."""
    if f.get("type") in ("radio", "checkbox"):
        return " ".join(str(f.get("group") or "").split())
    label = str(f.get("label") or "")
    q = " " + label + " "
    for t in sorted({str(o.get("t") or "").strip() for o in (f.get("options") or [])}, key=len, reverse=True):
        if not t or not q.count(t):
            continue
        if t.endswith("?") or not " ".join(q.replace(t, " ").split()):
            while q.count(t) > 1:                 # a first option repeating the question is the question: once
                q = q.replace(t, " ", 1)
        else:
            q = q.replace(t, " ", 1)
    return " ".join(q.split()) or " ".join(label.split())


def quote_form(form: dict, url: str | None = None) -> str | None:
    """Why this form is a quote request for the firm's own services (QUOTE_PATH / QUOTE_HEAD + a job-detail question),
    else None."""
    if not QUOTE_REQUESTS_ARE_REQUESTS:
        return None
    path = urlparse(url or "").path or ""
    action = urlparse(str(form.get("action") or "")).path or ""
    quote = bool(QUOTE_PATH.search(path) or QUOTE_PATH.search(action) or QUOTE_HEAD.search(form.get("heading") or ""))
    # a form drawn by a form service (Jotform, Typeform ...: often a client-intake form) that REQUIRES the job's
    # details from a list with no General / Other option: a service request, even without the word 'quote'
    hosted = bool(HOSTED_FORM.search(" ".join((urlparse(url or "").hostname or "", str(form.get("action") or "")))))
    if not quote and not hosted:
        return None
    for f in form.get("fields") or []:
        if not f.get("vis") or f.get("hp"):
            continue
        q = _question(f)
        if not JOB_DETAIL.search(" ".join((q, f.get("ph") or "", str(f.get("name") or "").replace("_", " ")
                                           .replace("-", " ")))):
            continue
        if quote:
            return f"a quote request for their own services (it asks '{q[:40] or f.get('type')}')"
        opts = [str(o.get("t") or "") for o in (f.get("options") or [])]
        if f.get("req") and opts and not any(A.enquiry_fit(t) for t in opts):
            return f"a service request form (it requires '{q[:40] or f.get('type')}')"
    return None


def _slot_picker(text: str) -> bool:
    """Time slots ('09:00 09:30 10:00 ...') or a calendar grid (weekday names + day numbers) inside the form - not
    opening hours ('Mon-Fri 9:00 - 17:30': a time joined to another by a dash or 'to' is a range, not a slot)."""
    slots = set()
    for m in TIME_TOKEN.finditer(text):
        before, after = text[max(0, m.start() - 4):m.start()], text[m.end():m.end() + 5]
        if re.search(r"[-–—]\s*$|\bto\s*$", before) or re.match(r"\s*(?:[-–—]|to\b)", after):
            continue
        slots.add(m.group(0).lower().replace(".", ":"))
    if len(slots) >= 3:
        return True
    days = {w.lower()[:3] for w in WEEKDAY.findall(text)}
    nums = re.findall(r"(?<![\d:.£$])\b(?:[1-9]|[12]\d|3[01])\b(?![\d:.])", text)
    return len(days) >= 5 and len(nums) >= 10


def booking_form(form: dict, url: str | None = None) -> str | None:
    """Why this form would book or request something real (a valuation, viewing, appointment, stay, claim, a
    tenancy, a landlord's instruction, or a quote for the firm's own services - ENH-B) - None for an ordinary enquiry
    form. Judged on the form itself (its heading, its own words and buttons, its boxes, its address), never on the
    page title alone."""
    quote = quote_form(form, url)
    if quote:
        return quote
    own = " ".join((form.get("heading") or "", (form.get("text") or "")[:1500]))
    for f in form.get("fields") or []:        # an enquiry-type CHOICE ('Book a valuation' as one radio option) is
        if f.get("type") in ("radio", "checkbox") and len(f.get("label") or "") > 3:     # no booking form
            own = own.replace(f["label"], " ")
    m = BOOKING_FORM.search(own)
    if m:
        return f"a booking / request form ('{' '.join(m.group(0).split())[:40]}')"
    if _slot_picker(form.get("text") or ""):
        return "a booking form (it offers dates / time slots)"
    for f in form.get("fields") or []:
        if not f.get("vis") or f.get("hp"):
            continue
        box = f.get("type") in ("radio", "checkbox")      # an option ('Book a valuation') isn't the question
        opts = [str(o.get("t") or "") for o in (f.get("options") or []) if str(o.get("t") or "").strip()]
        # ENH-B 17 Dec (live: 8 of 25 'booking' skips since BUG1 were general contact forms - 'SUBJECT General
        # enquiry Property to rent ...', 'How can we help? General Enquiry Letting ...'): a <select>'s OPTIONS are not
        # its question. Its question decides; its options make it a booking question only when it offers nothing
        # but bookings / client requests (no General / Other / Supplier option the bot would choose instead). Only
        # where the label holds the options (as before): a label of its own keeps reading the question alone.
        q = _question(f) if opts else (f.get("label") or "")
        # ENH-B2 17 Dec (live claughtons.net, 00:06: 'a booking form (it asks 'Subject *')'): a free-text Subject /
        # Message box is answered with OUR OWN words - the examples in its placeholder ('e.g. valuation, viewing')
        # never make it a booking question. Its label (and name / id) still count.
        ph = "" if (not opts and f.get("type") in ("text", "textarea", "") and FREE_TEXT_LABEL.search(q or "")) \
            else (f.get("ph") or "")
        key = " ".join(((f.get("group") or "") if box else " ".join((q, ph, f.get("group") or "")),
                        f.get("name") or "", f.get("id") or ""))
        if NOT_BOOKING_FIELD.search(key):
            continue
        shown = " ".join((q or f.get("name") or f["type"]).split())[:40]
        if BOOKING_FIELD.search(key) or (f.get("req") and (BOOKING_WHEN.search(key) or
                                                         f.get("type") in ("date", "time", "datetime-local"))):
            return f"a booking form (it asks '{shown}')"
        wrapped = any(t.strip() in (f.get("label") or "") for t in opts if not t.strip().endswith("?"))
        if opts and wrapped and any(BOOKING_FIELD.search(t) or BOOKING_FORM.search(t) for t in opts) \
                and not any(NEUTRAL_OPTION.search(t) and A.honest_choice(t) for t in opts):
            return f"a booking form (it asks '{shown}' and offers only bookings / client requests)"
    return None


# a contact link / URL that leads to one of those (residents' repairs, jobs, valuations, payments...)
WRONG_LINK = re.compile(r"report|repair|maintenance|fault|resident|tenant|leaseholder|career|vacanc|\bjobs?\b|recruit|"
                        r"valuation|viewing|apprais|payment|\bpay\b|arrears|newsletter|subscribe|complain|emergenc", re.I)
ROLES = [  # checked in order against label + name + id + placeholder + autocomplete
    ("email", r"e-?mail"),
    ("phone", r"phone|\btel(?:e|ephone)?\b|\btel\.|\bmob(?:ile)?\b|mobile|contact\s*(?:no|number|tel)"),
    ("website", r"website|web\s*site|\burl\b|web\s*address|^\s*web\b|\bweb\s*(?:page|link)?\s*\*?\s*$|homepage|"
                r"\bsite\s+address"),   # INV1, live 15 Dec: EXPAND STAYS' box was labelled just 'Web'
    ("company", r"compan|organi[sz]ation|business\s+name|\bbusiness\b|\bfirm\b|employer"),
    ("first_name", r"first[\s_-]?name|\bfname|given|forename"), ("last_name", r"last[\s_-]?name|\blname|surname|family[\s_-]?name"),
    ("name", r"\bname\b|full[\s_-]?name|your[\s_-]?name"), ("subject", r"subject|topic|regarding"),
    ("job_title", r"job[\s_-]?title|\bposition\b"), ("website", r"website|\burl\b|web\s*address|web\s*site"),
    ("message", r"message|enquiry|inquiry|comment|details|how\s+can\s+we\s+help|question"),
]
FILLABLE = {"name", "first_name", "last_name", "company", "email", "phone", "subject", "message", "website", "job_title"}
# Enquiry-type dropdowns / radio groups (Ray 15 Dec). Best first; never a client-side option unless nothing else fits.
SELECT_PREF = [r"^general(?:\s+(?:enquiry|enquiries|inquiry|inquiries|question|query|questions))?$",
               r"\bgeneral\s+(?:enquir|inquir|query|question)",
               r"\bcontractors?\b|\bsuppliers?\b|\btrades?(?:people|person|man|men)?\b|\bpartnership|"
               r"\bbusiness\s+(?:enquir|inquir|opportunit|development)|\bnew\s+business\b|\bb2b\b|work\s+with\s+us",
               r"^other\b|\bother\b|something\s+else|not\s+listed", r"\bgeneral\b",
               r"^(?:enquiry|inquiry|question|query|contact|information|info)$", r"enquir|inquir"]
RADIO_PREF = [r"\bgeneral\b", r"\bcontractors?\b|\bsuppliers?\b", r"^other\b|\bother\b", r"enquir|inquir", r"e-?mail"]
# department-style choices ('Lettings', 'Sales'): only when a required field offers nothing better. Never a
# client identity or request: we are not a resident, tenant, landlord, buyer, seller or vendor (15 Dec).
LAST_RESORT = [r"\blettings?\b|\brent(?:al|als|ing)?\b", r"\bsales?\b"]
CLIENT_SIDE = re.compile(r"\b(?:landlords?|tenants?|residents?|leaseholders?|(?:property|home)\s*owners?|owners?|"
                         r"applicants?|buy(?:er|ers|ing)?|purchas\w*|sell(?:er|ers|ing)?|vendors?|valuations?|"
                         r"viewings?)\b", re.I)
# never: these route us somewhere wrong (repair reports, complaints, jobs, bookings, payments...)
UNFIT = re.compile(r"report\s+(?:a\s+)?(?:repair|fault|defect|issue|problem)|repair\s+request|maintenance\s+(?:request|issue)|"
                   r"\bemergenc|\bcomplain|\bcareers?\b|\bjobs?\b|vacanc|recruit|\bpress\b|\bmedia\b|\bviewings?\b|"
                   r"book(?:ing)?\s+(?:a\s+)?(?:viewing|appointment|valuation)|\bpay(?:ment|ing)?\b|\barrears\b|\brent\s+account|"
                   r"unsubscribe|\bi\s+am\s+a\s+(?:resident|tenant|leaseholder)|\bresidents?\b|"
                   r"\bpraise\b|\bcompliments?\b|\bfeedback\b|testimonial", re.I)        # Ray 16 Dec 04:49
TEXT_TYPES = {"text", "email", "tel", "url", "search", "textarea", "", "input"}


# Split-name boxes often carry only a bare sub-label ('First' / 'Last', Gravity Forms renders 'First First'):
# judge the label's own words, after dropping filler, before the general patterns.
_FILLER = {"your", "required", "please", "enter", "the", "a"}
_FIRST_WORDS, _FIRST_NEED = {"first", "forename", "forenames", "given", "name", "names"}, {"first", "forename", "forenames", "given"}
_LAST_WORDS, _LAST_NEED = {"last", "surname", "family", "name", "names"}, {"last", "surname", "family"}
# Spam traps: never filled, never counted as a required field we couldn't answer.
HONEYPOT = re.compile(r"validation\s+purposes|leave\s+(?:this|it)\s+(?:field\s+)?(?:blank|empty)|"
                      r"\b(?:do\s+not|don'?t)\s+fill\b|if\s+you\s+are\s+(?:a\s+)?human|humans?\s+(?:should|must)\s+leave|"
                      r"\bhoneypot\b|\bhp[_-]?field\b|"
                      # BUG2: form services' own trap names - FormSubmit '_honey', Formspree '_gotcha', Web3Forms
                      # 'botcheck' (live 15 Dec seekerestates: '_honey' got 'a line about us' after an error)
                      r"(?:^|[^a-z0-9])_(?:honey|gotcha)\b|\bbotcheck\b", re.I)


def _name_part(f: dict) -> str | None:
    words = [w for w in re.findall(r"[a-z]+", (f["label"] or f["ph"] or "").lower()) if w not in _FILLER]
    if not words or len(words) > 4:
        return None
    if set(words) <= _FIRST_WORDS and set(words) & _FIRST_NEED:
        return "first_name"
    if set(words) <= _LAST_WORDS and set(words) & _LAST_NEED:
        return "last_name"
    return None


def is_honeypot(f: dict) -> bool:
    return bool(f.get("hp")) or bool(HONEYPOT.search(" ".join((f.get("label") or "", f.get("name") or "",
                                                                  f.get("id") or "", f.get("note") or ""))))


def _role(f: dict) -> str:
    if f["type"] == "email":
        return "email"
    if f["type"] == "tel":
        return "phone"
    ac = (f.get("ac") or "").lower()
    if re.search(r"\bgiven-name\b", ac):
        return "first_name"
    if re.search(r"\bfamily-name\b", ac):
        return "last_name"
    if re.search(r"\btel\b", ac):
        return "phone"
    part = _name_part(f)
    if part:
        return part
    key = " ".join((f["label"], f["name"], f["id"], f["ph"], f["ac"])).lower()
    for role, pat in ROLES:
        if re.search(pat, key):
            return role
    return "unknown"


def _real_options(options: list[dict], key: str = "t") -> list[dict]:
    return [o for o in options if o.get("v", "x") != "" and (o.get(key) or "").strip()
            and not re.match(r"^\s*(?:-+|please|select|choose|pick|\(?none\)?$|n/?a$)", o[key], re.I)
            and not o[key].strip().endswith("?")]           # the question itself as the first option (16 Dec)


def _pick_option(options: list[dict], prefs: list[str], key: str = "t") -> str | None:
    real = _real_options(options, key)
    who, heard = prefs is KIND_PREF.get("who"), prefs is KIND_PREF.get("heard")
    for pat in prefs:
        for o in real:
            if re.search(pat, o[key], re.I) and not UNFIT.search(o[key]) and not (who and A.NOT_US.search(o[key])) \
                    and not (heard and A.NAMED_REFERRER.search(o[key])):
                return o["v"]               # CONV1: 'who are you' never gets a role we don't have (review S3);
    return None                             # 'how did you find us' never a named referrer ('Google Ads', 'Friend')


def pick_choice(options: list[dict], prefs: list[str], required: bool, key: str = "t") -> tuple[str | None, str]:
    """Enquiry-type choice. -> (value or None, how): 'preferred' | 'neutral' | 'last_resort' | 'none'.
    Optional fields only ever get a preferred option (otherwise left as the site set it). Required fields fall back
    to any neutral option, then a client-side one (landlord / tenant / valuation...), never an unfitting one."""
    pick = _pick_option(options, prefs, key)
    if pick is not None:
        return pick, "preferred"
    if not required:
        return None, "none"
    real = _real_options(options, key)
    neutral = [o for o in real if not UNFIT.search(o[key]) and not CLIENT_SIDE.search(o[key]) and not A.bare_role(o[key])
               and not any(re.search(p, o[key], re.I) for p in LAST_RESORT)]          # CONV1 (S3): never a role
    if neutral:
        return neutral[0]["v"], "neutral"
    for pat in LAST_RESORT:
        for o in real:
            if re.search(pat, o[key], re.I) and not UNFIT.search(o[key]) and not CLIENT_SIDE.search(o[key]):
                return o["v"], "last_resort"
    return None, "none"


def _no_fit(label: str, options: list[dict], key: str = "t") -> str:
    shown = ", ".join(o[key].strip()[:25] for o in _real_options(options, key)[:4])
    return f"{label[:50]} (no fitting option{': ' + shown if shown else ''})"


# a single-line box that is plainly the message ('Your message', 'Enquiry', 'How can we help?') - some forms have no
# textarea at all (Ray 16 Dec 04:30, 'no contact form found')
MESSAGE_INPUT = re.compile(r"\bmessage\b|\benquiry\b|\binquiry\b|how\s+can\s+we\s+help|\bcomments?\b|your\s+question",
                           re.I)


def _own_move(label: str, options: list[dict], key: str = "t") -> str:
    """How a buying / selling position question shows in the skip reason (its label is often just its options)."""
    shown = ", ".join(o[key].strip()[:20] for o in _real_options(options, key)[:3])
    own = (label or "").strip()
    head = own[:40] if own and not own.lower().startswith(shown.split(",")[0].lower()[:12]) else "a required question"
    return f"{head} asks our own buying / selling position ({shown}...)"


def _says_message(f: dict) -> bool:
    """The box's OWN label (its placeholder when it has none) plainly asks for a message - 'Message *', 'How can we
    help? *', 'Your enquiry' - and names no address part. Its placeholder's hints ('Property address and details of
    the work', 'Property location') then don't make it an address box: our message goes in, never our office address
    (BUG2 / ENH2 audit 16 Dec: Dogan Property Compliance 'Message *', Avenor Stays 'How can we help? *')."""
    own = (f.get("label") or f.get("ph") or "").strip()
    return bool(MESSAGE_INPUT.search(own)) and A.text_kind(own.lower()) not in ADDRESS_KINDS


def _text_boxes(f: dict) -> list[dict]:
    return [x for x in f["fields"] if x["vis"] and x["tag"] == "input" and x["type"] in ("text", "email", "tel", "")
            and not x.get("hp")]


def _message_input(f: dict) -> bool:
    boxes = _text_boxes(f)
    has_contact = any(x["type"] in ("email", "tel") or re.search(r"e-?mail|phone", x["name"] + " " + x["label"], re.I)
                      for x in boxes)
    return has_contact and any(MESSAGE_INPUT.search(" ".join((x["label"], x["name"], x["ph"]))) and x["type"] == "text"
                               for x in boxes)


def details_only_form(forms: list[dict]) -> bool:
    """A visible contact form with no box for a message at all (a call-back / 'leave your details' form): name +
    email or phone, no textarea, no message box, not a search / log-in / newsletter form. Ray 16 Dec 04:30: ignored."""
    for f in forms:
        if not f["vis"] or f.get("has_textarea") or f.get("has_password"):
            continue
        meta = " ".join((f["id"], f["cls"], f["action"], f["heading"], f["text"][:300]))
        if WRONG_FORM.search(meta) or re.search(r"search|log\s*in|sign\s*in|subscribe|newsletter", meta, re.I):
            continue
        boxes = _text_boxes(f)
        named = any(re.search(r"name", x["name"] + " " + x["label"] + " " + x["ph"], re.I) for x in boxes)
        reach = any(x["type"] in ("email", "tel") or re.search(r"e-?mail|phone|mobile", x["name"] + " " + x["label"],
                                                                re.I) for x in boxes)
        if named and reach and not _message_input(f):
            return True
    return False


def pick_form(forms: list[dict]) -> dict | None:
    """The general enquiry form: a visible <form> with a visible textarea (or, for a multi-step form, a textarea on a
    later step and a visible 'Next' button; or a single-line box that is plainly the message), not a blog comment
    form."""
    best, best_score = None, -99
    for f in forms:
        textarea_now = any(x["tag"] == "textarea" and x["vis"] for x in f["fields"])
        if not f["vis"] or not (textarea_now or (f.get("has_textarea") and f.get("next_vis")) or _message_input(f)):
            continue
        if "wp-comments-post" in f["action"] or f["id"] == "commentform":
            continue
        meta = " ".join((f["id"], f["cls"], f["action"], f["heading"], f["text"][:300]))
        score = (2 if CONTACT_LINK.search(meta) else 0) - (3 if RESIDENT.search(meta) or CAREERS.search(meta) else 0) \
            - (2 if WRONG_FORM.search(meta) else 0) - (5 if booking_form(f) else 0)     # BUG1: never a booking form
        if score > best_score:
            best, best_score = f, score
    return best


def no_solicitation(text: str) -> bool:
    sentences = re.split(r"(?<=[.!?])\s+|\n", text or "")
    return any(NO_SOLICIT.search(s) and not OWN_MAILINGS.search(s) for s in sentences)


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


# On the firm's own host only words that mean a self-hosted CAPTCHA count (Turnstile, Arkose, PerimeterX... always
# load from their own hosts, which the third-party check sees).
OWN_CAPTCHA = re.compile(r"captcha|geetest|friendly-?challenge", re.I)


def own_name_tokens(page_url: str) -> list[str]:
    """'www.turnstile-homes.co.uk' -> ['turnstile-homes', 'turnstile', 'homes']: the firm's own name, which may
    appear in its theme files and iframe titles and must never count as a CAPTCHA word."""
    own = _host(page_url or "")
    label = own.split(".")[0] if own else ""
    toks = [label] + [t for t in re.split(r"[-_]", label) if t != label]
    return sorted({t for t in toks if len(t) >= 4}, key=len, reverse=True)


def _strip_own(text: str, page_url: str) -> str:
    for t in own_name_tokens(page_url):
        text = re.sub(re.escape(t), " ", text, flags=re.I)
    return text


def src_is_captcha(src: str, page_url: str) -> bool:
    """A script / iframe address that loads a CAPTCHA. On a third-party host the host counts too
    (www.google.com/recaptcha, challenges.cloudflare.com/turnstile, hcaptcha.com...); on the firm's own host only
    the path does, without the firm's own name - a firm called e.g. 'Turnstile Homes' must not look like a CAPTCHA
    on every script it serves."""
    try:
        u = urlparse(urljoin(page_url or "", src or ""))
    except ValueError:                 # BUG2 (16 Dec, #3412): 'https://[x]/...' is no CAPTCHA, and no reason to stop
        return False
    host, own = _host(u.geturl()), _host(page_url or "")
    same = not host or (bool(own) and (host == own or host.endswith("." + own) or own.endswith("." + host)))
    target = (u.path or "") + ("?" + u.query if u.query else "")
    if same:
        return bool(OWN_CAPTCHA.search(_strip_own(target, page_url)))
    return bool(CAPTCHA_SRC.search(f"{host}{target}"))


def captcha_signals(info: dict) -> list[str]:
    """CAPTCHA signals for the chosen form. With the per-form verdict (info['captcha_form'], set by inspect_page from
    the live DOM: leadbot/forms/captcha.py) only a CAPTCHA that protects OUR form counts, or one on the page that no
    other form explains; without it (old callers) anything CAPTCHA-like on the page counts (conservative)."""
    cf = info.get("captcha_form")
    if cf is not None:
        if not cf.get("protected"):
            return []
        tag = "page:" if cf.get("ambiguous") else "form:"
        return [tag + e for e in (cf.get("evidence") or ["CAPTCHA"])][:8]
    sig = [s[:120] for s in info["iframes"] + info["scripts"] if src_is_captcha(s, info.get("url", ""))]
    return sig + ["node:" + n for n in info["cap_nodes"]] + ["inline:" + m[:60] for m in info["inline_captcha"]]


def _captcha_note(info: dict, captcha: list[str]) -> dict:
    """captcha_type / captcha_effort / captcha_evidence for the notes (what Ray will have to do in CAPTCHA assist)."""
    from . import captcha as CAP
    cf = info.get("captcha_form")
    if not captcha:
        return {"captcha_type": "none", **({"captcha_elsewhere": cf["elsewhere"][:3]} if cf and cf.get("elsewhere") else {})}
    if cf and cf.get("protected"):
        out = CAP.note_fields(cf)
        fields = [c for c in captcha if c.startswith("field:")]
        if fields and out["captcha_type"] not in ("text_image", "math_quiz", "cf7_quiz"):
            k = CAP.kind_from_signals(fields)          # a question box on top of the widget: typing wins
            out["captcha_type"], out["captcha_effort"] = k, CAP.effort_of(k, ["question"])
        return out
    k = CAP.kind_from_signals(captcha)
    return {"captcha_type": k, "captcha_effort": CAP.effort_of(k, ["question"] if all(
        c.startswith("field:") for c in captcha) else []), "captcha_evidence": [c[:110] for c in captcha[:4]]}


def _kind(key: str) -> str | None:
    for k, pat in KINDS:
        if re.search(pat, key, re.I):
            return k
    return None


def _never(key: str) -> str | None:
    return A.forbidden(key)


PLACEHOLDER = re.compile(r"^\s*(?:-+\s*)?(?:please\s+)?(?:select|choose|pick)\b|^\s*-+\s*$|^\s*i'?m\s+interested\s+in|"
                         r"^\s*(?:i\s+am|i'?m)\s*(?:a|an)?\s*(?:\.\.\.|…)\s*$|(?:\.\.\.|…)\s*$|^\s*\(?none\)?\s*$|"
                         r"^\s*(?:select|choose)\s+(?:one|an?\s+option)", re.I)


def on_placeholder(f: dict) -> bool:
    """A select still showing its placeholder ('I'm interested in…', 'Please select', '-- Select --', empty value,
    or the question itself: 'What would you like to speak about?' - live 16 Dec Brecker Grossmith, left empty and
    refused with 'Please select a topic')."""
    if f.get("tag") != "select":
        return False
    sel, v = (f.get("seltext") or "").strip(), (f.get("value") or "").strip()
    norm = lambda x: re.sub(r"[^a-z0-9]+", " ", (x or "").lower()).strip()       # noqa: E731
    return v == "" or v.lower() in ("0", "-1", "none", "null", "select", "default", "choose", "placeholder") \
        or bool(PLACEHOLDER.search(sel)) or sel.endswith("?") or (bool(sel) and norm(sel) == norm(f.get("label")))


def _box_group(f: dict) -> str:
    """Tick boxes of one question: the same name (CF7 'x[]', Gravity 'input_5.1' / 'input_5.2'), or the same
    question label when a builder names each box differently."""
    g = (f.get("group") or "").strip()
    if g and len(g) <= 200:
        return "g:" + g
    return "n:" + re.sub(r"(?:\.\d+|\[\d*\]|_\d+)$", "", f.get("name") or "")


def phone_value(identity: dict, f: dict) -> str | None:
    """Our phone number in the format this box wants: placeholder, pattern, min/max length, number type, and the
    validator's own hints (jQuery Validate 'number' / 'digits', intl-tel-input...) - fieldfmt.phone_candidates."""
    from . import fieldfmt as F
    c = F.phone_candidates(identity.get("form_phone", ""), f)
    return c[0] if c else None


def consents_on(ctx) -> bool:
    """Ray (15 Dec 23:53, 'yes click them i agree'): tick every REQUIRED consent / terms box on contact forms
    (forms.tick_required_consents, default true) - unless he set ALLOW_PRIVACY_TICKBOX=no."""
    cfg = ctx.limits.get("forms", "tick_required_consents", default=True)
    return bool(True if cfg is None else cfg) and getattr(ctx.settings, "allow_privacy_tickbox", None) is not False


def marketing_required_on(ctx) -> bool:
    """Ray 16 Dec 04:30: tick a marketing box only where the form REQUIRES it (forms.tick_required_marketing)."""
    try:
        cfg = ctx.limits.get("forms", "tick_required_marketing", default=True)
    except Exception:
        cfg = True
    return bool(True if cfg is None else cfg) and consents_on(ctx)


def tick_allow(ctx) -> bool | None:
    """Privacy ticks: Ray's ALLOW_PRIVACY_TICKBOX decision; undecided counts as yes while consents_on (his 23:53 yes)."""
    allow = getattr(ctx.settings, "allow_privacy_tickbox", None)
    return True if allow is None and consents_on(ctx) else allow


CB_PARAM = re.compile(r"([?&])_cb=\d+(&?)")


def no_cache_bust(url: str) -> str:
    """The form's address without our cache-busting '_cb=' (never stored as the firm's form address)."""
    return CB_PARAM.sub(lambda m: m.group(1) if m.group(2) else "", url or "").rstrip("?&")


def cache_bust(url: str, ts: int | None = None) -> str:
    """A plain reload past page caches (WordPress page cache / CDN serving a stale nonce): '?_cb=<time>'."""
    base, frag = (url.split("#", 1) + [""])[:2]
    base = no_cache_bust(base)
    out = f"{base}{'&' if '?' in base else '?'}_cb={int(ts or time.time())}"
    return out + (f"#{frag}" if frag else "")


def classify(info: dict, form: dict, identity: dict, today=None, consents: bool = False,
             req_marketing: bool = False) -> tuple[dict, list[dict]]:
    """-> (notes, fill plan). The plan lists what to type/select/tick; executing it is submit.py's job.
    Only visible fields are planned (a multi-step form is classified again at each step).
    Ray (15 Dec 17:34): a REQUIRED question is answered from our own data, never a reason to skip (answers.py):
    address -> our office, 'who are you' -> Other / Supplier / ... (else the closest property-side option), how did
    you hear -> online search, budget -> not sure / lowest, dates -> next working day, counts -> 1, anything else ->
    a short line about us. Plan steps answered that way carry 'auto' (logged in the form_sent event).
    Still never: honeypots, marketing boxes, CAPTCHAs, bank / tax / ID / password boxes - those (and a required file
    upload, or a surname we don't have) go to notes['unfillable_required'] and notes['blockers'].
    consents (forms.tick_required_consents, Ray 15 Dec 23:53): other REQUIRED consent / terms boxes are ticked too
    ('I confirm my details are correct', GDPR...) - never marketing, never a declaration, never on a sign-up /
    account / payment form. A required group of check boxes ('Services you're interested in *') gets the closest
    option, like a radio group. A required 'prove you're human' question makes it a CAPTCHA form (Ray's queue).
    Ray 16 Dec 04:30 / 04:33: optional privacy / terms acceptance boxes are ticked too; a REQUIRED marketing box only
    with req_marketing (forms.tick_required_marketing); a required odd box ('I am over 18', 'happy to be contacted',
    'Yes') only when it is true for us, never 'I am a tenant'; an age box gets identity.form_age; a required box
    hidden behind a styled list ('Region', 'Location'...) is answered in the browser (widgets.py: act custom_choice)."""
    plan: list[dict] = []
    from .fieldfmt import text_limit                   # BUG2: 'Max 120 characters' in words counts like maxlength
    lims = []
    for f in form["fields"]:
        lim = text_limit(" ".join((f.get("label") or "", f.get("ph") or "", f.get("note") or "")))
        if lim and f.get("tag") in ("input", "textarea") and (not f.get("maxlen") or lim < int(f["maxlen"])):
            f = {**f, "maxlen": lim}
        lims.append(f)
    form = {**form, "fields": lims}
    fields_out, unfillable, blockers, captcha = [], [], [], captcha_signals(info)
    tickbox_label, marketing, message_seen, resident_field, flat_req = "", 0, False, False, False
    marketing_ticked: list[str] = []
    last_resort: list[str] = []
    radios: dict[str, list[dict]] = {}
    consent_labels: list[str] = []
    signup = bool(form.get("has_password")) or bool(SIGNUP.search(" ".join((
        form.get("heading") or "", (form.get("text") or "")[:1500], form.get("id") or "", form.get("cls") or "",
        form.get("action") or ""))))
    tenant = bool(TENANT_FORM.search(" ".join((form.get("heading") or "", (form.get("text") or "")[:1500],
                                                info.get("h1") or "", info.get("title") or ""))))
    boxes: dict[str, list[dict]] = {}
    for f in form["fields"]:
        if f["type"] == "checkbox" and (f["name"] or f.get("group")) and f["vis"] and not is_honeypot(f):
            boxes.setdefault(_box_group(f), []).append(f)
    # a group of plain choices (no privacy / consent / marketing box among them) answered like a radio group - a
    # QUESTION, not a consent tick (INV1, live 15 Dec lordscover: Yes / No tick boxes under one required question)
    choice_groups = {n: g for n, g in boxes.items() if len(g) >= 2 and all(tick_kind(x["label"]) == "other" for x in g)}
    number_box = any(x["vis"] and A.text_kind(" ".join((x["label"], x["name"], x["ph"])).lower()) == "house_number"
                     for x in form["fields"] if x["tag"] in ("input", "textarea"))
    in_group = {x["i"] for g in choice_groups.values() for x in g}

    def block(label: str, cat: str) -> None:
        unfillable.append(label)
        blockers.append(cat)

    def required_choice(options: list[dict], key: str, kind: str | None) -> tuple[str | None, str | None]:
        """Ray's rule for a required choice nothing else picked: something relatable, never left unanswered."""
        v, how = A.choose(options, key, kind, age=identity.get("form_age"))
        return (v, how) if v is not None else (None, None)

    for f in form["fields"]:
        t = f["type"]
        if f["tag"] == "input" and t in TEXT_TYPES and t != "hidden" and f["req"] and not f["vis"] and f.get("drawn"):
            # Ray 04:33 ('why you not choosing region?'): a REQUIRED box the page hides behind its own styled list (an
            # opacity-0 input the browser still checks: 'Region - Please fill out this field'). Only location-type
            # questions, never a spam trap (those are never required, and their words say so): the browser opens the
            # list, reads its options and picks the closest (widgets.py); else our town goes in.
            key0 = " ".join((f["label"], f["name"], f["id"], f["ph"], f.get("note") or "")).lower()
            if A.LOCATION_KEY.search(key0) and not HONEYPOT.search(key0) and not A.forbidden(key0):
                plan.append({"i": f["i"], "frame": form["frame"], "label": (f["label"] or f["name"])[:80],
                             "act": "custom_choice", "key": key0[:200], "auto": "custom_choice"})
                fields_out.append({"label": (f["label"] or f["name"])[:80], "type": "styled list", "role": "location",
                                   "required": True})
                continue
        if f["tag"] == "select" and f["req"] and not f["vis"] and not HONEYPOT.search(
                " ".join((f.get("label") or "", f.get("name") or "", f.get("id") or "", f.get("note") or ""))):
            # (a hidden select has no size, so the size-based honeypot sign can't apply; spam traps are text boxes)
            # a required <select> hidden behind a styled dropdown (select2, nice-select, Wix...): set it directly when
            # it has an answer; never a reason to skip the form (it may belong to a hidden variant)
            key = " ".join((f["label"], f["name"], f["id"], f["ph"], f["group"])).lower()
            kind = _kind(key)
            if not A.forbidden(key) and not re.search(r"title|salutation", key) and not A.own_move_question(f["options"]):
                choice = (_pick_option(f["options"], KIND_PREF[kind]) if kind in KIND_PREF
                          else pick_choice(f["options"], SELECT_PREF, True)[0])
                auto = None
                if choice is None:
                    choice, auto = required_choice(f["options"], key, kind)
                if choice is not None:
                    plan.append({"i": f["i"], "frame": form["frame"], "label": (f["label"] or f["name"])[:80],
                                 "act": "select", "value": choice, "hidden": True, **({"auto": auto} if auto else {})})
            continue
        if t in ("hidden", "submit", "button", "image", "reset") or not f["vis"] or is_honeypot(f):
            continue                                   # honeypots, hidden fields and later steps stay untouched
        label = f["label"] or f["ph"] or f["name"]
        key = " ".join((f["label"], f["name"], f["id"], f["ph"], f["group"])).lower()
        step = {"i": f["i"], "frame": form["frame"], "label": label[:80]}
        if QUIZ.search(key):
            captcha.append("field:" + label[:60])
            continue
        if t == "checkbox" and f["i"] in in_group:
            continue                                   # answered with its group below
        if t == "checkbox" and COPY_ME.search(key) and tick_kind(key) not in ("marketing", "declaration") and not signup:
            # 'send me a copy': a copy of OUR message to sales@ - proof it went (INV1, Ray 01:44); never marketing
            plan.append({**step, "act": "copy_tick", "auto": "copy to us"})
            fields_out.append({"label": label, "type": "checkbox", "role": "copy", "required": f["req"]})
            continue
        if t == "checkbox":
            role = tick_kind(key)
            marketing += role == "marketing"
            if f["req"] and role in ("privacy", "consent", "marketing", "other") and signup:
                block(label, "signup_tickbox")         # sign-up / account / payment page: never ticked by the bot
            elif f["req"] and role == "privacy":
                tickbox_label = tickbox_label or label
                plan.append({**step, "act": "tick", "auto": "privacy"})
            elif f["req"] and role == "consent" and consents:
                consent_labels.append(label[:80])
                plan.append({**step, "act": "consent", "auto": "consent"})
            elif f["req"] and role == "marketing" and req_marketing:
                # Ray 16 Dec 04:30: the form REQUIRES it (attribute / asterisk), so it is ticked - logged as such
                marketing_ticked.append(label[:80])
                plan.append({**step, "act": "consent", "auto": "required marketing"})
            elif f["req"] and role == "other" and consents and (A.is_true_for_us(key) or re.fullmatch(
                    r"\s*(?:yes|y)\s*\*?\s*", label or "", re.I)) and not CLIENT_SIDE.search(key) and not UNFIT.search(key):
                # Ray 16 Dec 04:30 ('requires odd boxes like (your yes)'): 'I am over 18', 'happy for you to contact
                # me', 'I am a business' - true for us, so ticked. Never a box that would say we are a tenant / owner.
                consent_labels.append(label[:80])
                plan.append({**step, "act": "consent", "auto": "true_tick"})
            elif f["req"]:                             # never ticked
                block(label, {"marketing": "marketing_tickbox", "declaration": "declaration_tickbox"}.get(role, "other_tickbox"))
            elif not signup and consents and role in ("privacy", "consent") and ACCEPT.search(key) \
                    and not CLIENT_SIDE.search(key) and not UNFIT.search(key):
                # Ray 16 Dec 04:33: an optional-looking 'I accept the privacy policy' box (many forms only check it in
                # their own script on Send). Privacy ones still follow ALLOW_PRIVACY_TICKBOX (act 'tick').
                consent_labels.append(label[:80])
                plan.append({**step, "act": "tick" if role == "privacy" else "consent",
                             "auto": "privacy_optional" if role == "privacy" else "consent_optional"})
        elif t == "radio":
            radios.setdefault(f["name"] or str(f["i"]), []).append(f)
            continue
        elif t == "file":
            role = "file"
            if f["req"]:
                block(label, "file_upload")
        elif f["tag"] == "select":
            role, kind, forb = _role(f), _kind(key), A.forbidden(key)
            choice, auto = None, None
            if re.search(r"title|salutation", key) and any(o["t"].lower() == "mr" for o in f["options"]):
                choice = next(o["v"] for o in f["options"] if o["t"].lower() == "mr")
            elif forb:
                role = forb
                if f["req"]:
                    block(label, forb)
            elif A.own_move_question(f["options"]):     # BUG2: our own buying / selling position - never answered
                role = forb = "own_move"
                if f["req"]:
                    block(_own_move(label, f["options"]), "own_move")
            elif A.TOPIC_KEY.search(key) and (f["req"] or on_placeholder(f)) and not tenant and \
                    A.choose(f["options"], key, kind)[1] == "topic":
                # Ray 16 Dec 04:50: a topic / reason / enquiry-type list -> general enquiry / other / call back...
                choice, auto = A.choose(f["options"], key, kind)[0], "topic"
            elif kind in KIND_PREF:
                role = kind
                if f["req"] or kind == "country":
                    choice = _pick_option(f["options"], KIND_PREF[kind])
                    if choice is None and kind == "best_time":
                        real = _real_options(f["options"])
                        choice = real[0]["v"] if real else None
            elif A.text_kind(key) in CHOICE_KINDS:     # budget / how many / when / where: Ray's answers (15 Dec)
                role = A.text_kind(key)
                if f["req"]:
                    choice, auto = required_choice(f["options"], key, None)
            else:
                choice, how = pick_choice(f["options"], SELECT_PREF, bool(f["req"]))
                if f["req"] and how != "preferred":    # a more relatable answer (Commercial, Managing agent...)?
                    v2, how2 = A.choose(f["options"], key, kind)
                    if how2 in RELATABLE:
                        choice, how, auto = v2, "relatable", how2
                if how == "last_resort":
                    last_resort.append(label[:60])
            if choice is None and f["req"] and not forb:
                choice, auto = required_choice(f["options"], key, kind)
                if choice is None:
                    block(_no_fit(label, f["options"]), "dropdown")
            if choice is None and not forb and on_placeholder(f) and not tenant:   # a tenant form: optional ones stay empty
                # Ray (15 Dec 01:42, LREO / Expert 'Please select an interest' with no 'required' attribute): a choice
                # left on its placeholder is answered anyway - sites check it in their own script
                choice, auto = required_choice(f["options"], key, kind)
            if choice is not None:
                plan.append({**step, "act": "select", "value": choice, **({"auto": auto} if auto else {})})
        elif t in TEXT_TYPES or (t == "number" and _role(f) == "phone"):
            role = _role(f)
            ours = role in ("email", "phone", "website")
            forb = None if ours else A.forbidden(key)
            capq = not ours and not forb and A.is_captcha_box(key)      # a CAPTCHA question: never answered by us
            tk = None if ours or forb or capq else A.text_kind(key)
            if tk and tk not in ADDRESS_KINDS and _kind(key):
                tk = None                              # 'Best time to call', 'How did you hear': the KINDS answers
            if tk in ADDRESS_KINDS and f["tag"] != "textarea" and role == "message" and _says_message(f):
                tk = None                              # BUG2: a one-line 'Message *' box is our message box
            if f["tag"] == "textarea" and not forb and not capq:
                if tk and not MESSAGE_LABEL.search(key):
                    role = tk                          # e.g. a 'Property address' text area
                else:
                    tk = None
                    role = "message" if not message_seen else "unknown"
                    message_seen = True
            if f["req"] and RESIDENT_FIELD.search(key):
                resident_field = True
            if f["req"] and FLAT_FIELD.search(key):
                flat_req = True
            address_like = tk in ADDRESS_KINDS
            if capq:
                role = "captcha_question"
                if f["req"]:                           # never answered by us: a CAPTCHA form (Ray's CAPTCHA queue)
                    captcha.append("field:" + label[:60])
            elif role == "email":
                plan.append({**step, "act": "fill", "role": "email", "maxlen": f["maxlen"]})   # incl. 'confirm email'
            elif role == "phone":
                v = phone_value(identity, f)
                if v is not None:
                    plan.append({**step, "act": "fill", "role": "phone", "value": v, "maxlen": f["maxlen"]})
                elif f["req"]:
                    block(label, "phone_format")
            elif role == "website":
                from . import fieldfmt as F            # MEMORY.md 'Web constfix.co.uk'; https:// where the box wants it
                urls = F.url_candidates(f) or ["https://constfix.co.uk" if t == "url" else "constfix.co.uk"]
                plan.append({**step, "act": "fill", "role": "website", "value": urls[0], "maxlen": f["maxlen"]})
            elif forb:
                role = forb
                if f["req"]:
                    block(label, forb)                 # bank / tax / ID / password: never
            elif tk and (address_like or role not in ("name", "first_name", "last_name", "company", "subject",
                                                       "job_title", "message")):
                role = tk
                if f["req"]:                           # Ray: answer it from our data (office address, 1, next day...)
                    v = A.text_value(tk, {**f, "number_box": number_box}, today, identity)
                    if v is None:
                        block(label, tk)
                    else:
                        plan.append({**step, "act": "fill", "role": tk, "value": v, "maxlen": f["maxlen"], "auto": tk})
            elif role == "message" or role in ("name", "first_name", "last_name", "company", "subject", "job_title"):
                if role == "last_name" and not identity.get("form_last_name"):
                    if f["req"]:
                        block(label, "last_name")
                elif role == "job_title" and not f["req"]:
                    pass
                else:
                    st = {**step, "act": "fill", "role": role, "maxlen": f["maxlen"]}
                    if role == "name" and re.search(r"full\s*name", key) and identity.get("form_last_name"):
                        st["value"] = f"{identity.get('form_name', '')} {identity['form_last_name']}".strip()
                    plan.append(st)
            else:
                kind = _kind(key)
                if kind and f["req"]:
                    role = kind
                    plan.append({**step, "act": "fill", "role": kind, "value": KIND_TEXT[kind], "maxlen": f["maxlen"],
                                 "auto": kind})
                elif f["req"]:                         # any other required question: a short line about us
                    role = "other"
                    v = A.text_value("other", f, today, identity)
                    if v is None:
                        block(label, "unknown_text")
                    else:
                        plan.append({**step, "act": "fill", "role": "other", "value": v, "maxlen": f["maxlen"],
                                     "auto": "other"})
        else:                                          # date, number, time, password, colour...
            forb = A.forbidden(key) or ("password" if t == "password" else None)
            role = forb or t
            if forb:
                if f["req"]:
                    block(label, forb)
            elif A.is_captcha_box(key):                # e.g. <input type=number> 'What is 3 + 4?'
                role = "captcha_question"
                if f["req"]:
                    captcha.append("field:" + label[:60])
            elif f["req"] and t in ("date", "datetime-local", "month", "week", "time", "number"):
                tk = A.text_kind(key) or ("count" if t == "number" else "time" if t == "time" else "date")
                v = A.text_value(tk, f, today, identity)
                role = tk
                if v is None:
                    block(label, tk)
                else:
                    plan.append({**step, "act": "fill", "role": tk, "value": v, "maxlen": f["maxlen"], "auto": tk})
            elif f["req"]:
                block(label, t)
        fields_out.append({"label": label[:80], "type": t, "role": role, "required": bool(f["req"])})
    for name, group in radios.items():
        opts = [{"v": str(g["i"]), "t": g["label"]} for g in group]
        glabel = group[0]["group"][:80] or name
        key = (group[0]["group"] + " " + name).lower()
        req = any(g["req"] for g in group) or "*" in (group[0]["group"] or "")[:120]
        kind = _kind(key)
        auto = None
        pick = None
        if A.own_move_question(opts):              # BUG2: our own buying / selling position - never answered
            if req:
                block(_own_move(glabel, opts), "own_move")
            fields_out.append({"label": glabel, "type": "radio", "role": "own_move", "required": req})
            continue
        if req or (not tenant and not any(g.get("checked") for g in group)):   # Ray 01:42: never left unanswered
            tv, th = A.choose(opts, key, kind) if A.TOPIC_KEY.search(key) else (None, None)
            if th == "topic":                  # Ray 16 Dec 04:49/04:50: enquiry type -> General / Other ...
                pick, auto = tv, "topic"
            elif kind in KIND_PREF:
                pick = _pick_option(opts, KIND_PREF[kind])
                if pick is None and kind == "best_time":
                    real = _real_options(opts)
                    pick = real[0]["v"] if real else None
            elif A.text_kind(key) in CHOICE_KINDS:
                pick, auto = required_choice(opts, key, None)
            else:
                pick, how = pick_choice(opts, RADIO_PREF, True)
                if how != "preferred":
                    v2, how2 = A.choose(opts, key, kind)
                    if how2 in RELATABLE:
                        pick, how, auto = v2, "relatable", how2
                if how == "last_resort":
                    last_resort.append(glabel[:60])
            if pick is None:
                pick, auto = required_choice(opts, key, kind)
                if pick is None and req:
                    block(_no_fit(glabel, opts), "radio")
            if pick is not None:
                plan.append({"i": int(pick), "frame": form["frame"], "act": "radio", "label": glabel,
                             **({"auto": auto} if auto else {})})
        fields_out.append({"label": glabel, "type": "radio", "role": kind or "choice", "required": req})
    for gkey, group in choice_groups.items():
        name = group[0]["name"] or gkey
        glabel = (group[0].get("group") or "")[:80] or name
        req = any(g["req"] for g in group) or "*" in (group[0].get("group") or "")[:120]
        if A.own_move_question([{"v": str(g["i"]), "t": g["label"]} for g in group]):     # BUG2: never answered
            if req:
                block(_own_move(glabel, [{"t": g["label"]} for g in group]), "own_move")
            fields_out.append({"label": glabel, "type": "checkboxes", "role": "own_move", "required": req})
            continue
        if req or (not tenant and group[0].get("group") and not any(g.get("checked") for g in group)):
            key = (glabel + " " + name).lower()
            opts = [{"v": str(g["i"]), "t": g["label"]} for g in group]
            kind = _kind(key)
            pick = _pick_option(opts, KIND_PREF[kind]) if kind in KIND_PREF else None
            auto = None
            tv, th = A.choose(opts, key, kind) if A.TOPIC_KEY.search(key) else (None, None)
            ep = A.enquiry_type_pick(opts)
            if ep is not None:                 # Ray 16 Dec 04:49: one honest enquiry type - never Praise / Complaint,
                pick, auto = ep, "enquiry_type"   # never 'I am a landlord...' (live KEYSTAGE)
            elif th == "topic":
                pick, auto = tv, "topic"
            if pick is None:
                pick, auto = required_choice(opts, key, kind)
            if pick is None and req:
                block(_no_fit(glabel, opts), "other_tickbox")
            else:
                plan.append({"i": int(pick), "frame": form["frame"], "act": "choice_tick", "label": glabel,
                             "auto": auto or "choice_tick"})
        fields_out.append({"label": glabel, "type": "checkboxes", "role": "choice", "required": req})
    meta = " ".join((form["text"], form["heading"], form["id"], form["cls"], form["action"]))
    if flat_req and REPAIR_CONTEXT.search(" ".join((form["text"][:2000], form["heading"]))):
        resident_field = True                      # a flat number on a repair / fault report: residents' form
    path = re.sub(r"[-_/]+", " ", urlparse(info["url"]).path)
    query = urlparse(info["url"]).query
    notes = {
        "has_form": True, "form_url": no_cache_bust(info["url"]), "captcha": bool(captcha), "captcha_signals": captcha[:6],
        "tickbox": bool(tickbox_label), "tickbox_label": tickbox_label[:120], "marketing_optins": marketing,
        "no_solicitation": no_solicitation(info["text"]) or no_solicitation(form["text"]),
        "resident_repair_form": bool(RESIDENT.search(meta) or RESIDENT.search(path) or resident_field
                                     or RESIDENT_QUERY.search(query)),
        "mailto_form": bool((form.get("action") or "").strip().lower().startswith("mailto:")
                            or MAILTO_NOTE.search(" ".join((form.get("text") or "", form.get("heading") or "")))),
        # the address a mailto: form would open (their own page names it): the forms lane's no-form route keeps it
        # as a contact when it is on the firm's own domain (submit._mailto_route; Ray 04:04)
        "mailto_to": _mailto_address(form.get("action")),
        "tenant_form": tenant,
        "booking_form": booking_form(form, info.get("url")) or ("a tenant's room / viewing / tenancy form" if tenant
                                                                  else None),
        "careers": bool(CAREERS.search(form["heading"] + " " + form["text"][:500] + " " + path + " " + info["title"])),
        "unfillable_required": sorted(set(unfillable))[:10], "blockers": sorted(set(blockers)), "fields": fields_out,
        "choice_last_resort": last_resort[:4], "multi_step": bool(form.get("next_vis")),
        "signup_form": signup, "consent_ticks": consent_labels[:4], "marketing_ticked": marketing_ticked[:3],
        "widget": bool(form.get("widget")),        # IMP6: a contact box not inside a <form> (JavaScript widget)
        "auto_answers": [{"label": st["label"][:40], "as": A.describe(st["auto"])} for st in plan if st.get("auto")][:10],
        **_captcha_note(info, captcha),
    }
    notes["usable"] = not (notes["captcha"] or notes["no_solicitation"] or notes["resident_repair_form"]
                           or notes["careers"] or notes["unfillable_required"] or notes["booking_form"])
    return notes, plan


INSPECT_BUDGET_S = 60


def _contact_links(info: dict, here: str, *, skip_wrong: bool = False) -> list[str]:
    """Same-site contact / enquiry links, general ones first: a link to residents' repairs, jobs, valuations or
    payments ('Residents: report an issue' -> /contact?type=re) goes last, or is left out with skip_wrong."""
    host = (urlparse(here).hostname or "").removeprefix("www.")
    out: list[str] = []
    wrong: set[str] = set()
    for href, text in info["links"]:
        p = urlparse(href)
        if p.scheme not in ("http", "https") or (p.hostname or "").removeprefix("www.") != host:
            continue
        url = href.split("#")[0]
        if url and url != here.split("#")[0] and (CONTACT_LINK.search(p.path) or CONTACT_LINK.search(text)
                                                  or CONTACT_MORE.search(p.path) or CONTACT_MORE.search(text)):
            if WRONG_LINK.search(f"{text} {p.path} {p.query}") or QUOTE_PATH.search(p.path):
                wrong.add(url)                     # ENH-B: a quote page's address too (its link words may be 'Contact')
            if url not in out:
                out.append(url)
    if skip_wrong:
        out = [u for u in out if u not in wrong]
    return sorted(out, key=lambda u: (u in wrong, bool(urlparse(u).query), "contact" not in urlparse(u).path.lower()))[:3]


def wrong_form(info: dict, form: dict, notes: dict) -> str | None:
    """Why this form is the wrong place for a supplier's note, in plain words (None = a general enquiry form)."""
    if notes.get("booking_form"):
        return str(notes["booking_form"])
    if notes.get("resident_repair_form"):
        return "residents' repair form"
    if notes.get("careers"):
        return "careers form"
    u = urlparse(info.get("url") or "")
    page = " ".join((info.get("h1") or "", info.get("title") or ""))
    if RESIDENT.search(page):
        return "residents' repair page"
    if CAREERS.search(page):
        return "careers page"
    meta = " ".join((form.get("heading") or "", form.get("text", "")[:300], page, form.get("id") or "",
                     form.get("cls") or ""))
    if WRONG_FORM.search(meta):
        return "valuation / viewing / payment / newsletter form"
    if notes.get("tenant_form"):
        return "a tenant's room / viewing enquiry form"
    if u.query and WRONG_LINK.search(re.sub(r"[-_/=&]+", " ", u.query)):
        return "residents' / special-purpose version of the contact page"
    return None


def _alternatives(info: dict, url: str) -> list[str]:
    """Other pages that may hold the general enquiry form: the same page without its ?query, then general contact
    links."""
    u = urlparse(url)
    out = []
    if u.query:
        out.append(u._replace(query="", fragment="").geturl())
    out += [x for x in _contact_links(info, url, skip_wrong=True) if x not in out]
    return [x for x in out if x.split("#")[0] != url.split("#")[0]][:3]


EMBED = re.compile(r"hsforms|hubspot|typeform|jotform|wix(?:static|forms)?|formstack|cognitoforms|wufoo|zohopublic|"
                   r"forms\.zoho|paperform|tally\.so|123formbuilder|formsite|gravityforms|ninja-forms|mailchimp|"
                   # Ray 16 Dec 04:30: more services that draw the site's own form after the page loads
                   r"docs\.google\.com/forms|forms\.gle|forms\.office\.com|webforms\.pipedrive|airtable\.com/embed|"
                   r"fillout|formcrafts|forms\.monday|getform|form\.123|elfsight|weforms|fluentform|forminator|"
                   r"squarespace|webflow", re.I)
TRANSIENT_STATUS = (429, 500, 502, 503, 504, 520, 521, 522, 523, 524)
MAX_HINTS = 2


def hint_urls(start: str, hints) -> list[str]:
    """FIND1 16 Dec: the checker's crawl already loaded the firm's contact page(s) politely (its link words, or the
    usual /contact-us, /contact, /get-in-touch addresses, or the sitemap). The browser only followed links it could
    see on the page it started from, so a contact page reached any other way was never looked at with JavaScript
    (live: properblocks.co.uk, varosilettings.com, masellacoupe.co.uk - crawl read /contact(-us), browser home only).
    -> up to MAX_HINTS of those addresses on the start page's own site (www. or not), the start page left out."""
    host = _host(start)
    out: list[str] = []
    for u in hints or []:
        u = str(u or "").split("#")[0]
        p = urlparse(u)
        if p.scheme in ("http", "https") and host and _host(u) == host and u != start.split("#")[0] and u not in out:
            out.append(u)
    return out[:MAX_HINTS]


def crawl_hints(ctx, firm_id: int) -> list[str]:
    """The contact-type pages the checker's last crawl of this firm read (its 'verified' / 'rejected' event): for
    re-looks outside the checker (formfind, the no-form re-look sweep). [] when unknown."""
    try:
        r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND source='checker' AND type IN ('verified','rejected') "
                       "ORDER BY id DESC LIMIT 1", (firm_id,))
        pages = (json.loads(r["data"] or "{}") if r else {}).get("pages") or []
    except Exception:                          # noqa: BLE001 - hints are extra
        return []
    contact = [u for u in pages if isinstance(u, str) and urlparse(u).path not in ("", "/")
               and (CONTACT_LINK.search(urlparse(u).path) or CONTACT_MORE.search(urlparse(u).path))
               and not WRONG_LINK.search(urlparse(u).path + " " + urlparse(u).query)
               and not QUOTE_PATH.search(urlparse(u).path)]
    return list(dict.fromkeys(contact))[:MAX_HINTS]


def _seen(info: dict, url: str, form: dict | None) -> dict:
    """What one page showed the finder, small enough to keep in the notes (FIND1: why 'no form found' is said)."""
    fields = [x for f in info.get("forms") or [] for x in f.get("fields") or []]
    emb = EMBED.search(" ".join((info.get("scripts") or []) + (info.get("iframes") or [])))
    return {"u": (urlparse(url).path or "/")[:60], "forms": len(info.get("forms") or []),
            "ta": sum(1 for x in fields if x.get("tag") == "textarea" and x.get("vis")),
            "ifr": len(info.get("iframes") or []), "emb": emb.group(0).lower()[:20] if emb else "",
            "links": len(_contact_links(info, info.get("url") or url)), "form": bool(form),
            **({"chat_skipped": int(info["chat_skipped"])} if info.get("chat_skipped") else {})}   # CONV1: chat boxes left out


def inspect_page(ctx, firm, page, deadline: float | None = None, hints=None) -> tuple[dict, dict | None, list[dict]]:
    """Leaves `page` on the chosen form. -> (notes, form, plan).
    deadline (time.monotonic()) stops trying further pages once passed. notes['transient'] = True when nothing
    loaded because of timeouts / network / 5xx / 429 (worth one more try another day), never for 'no form' -
    FIND1 16 Dec: also when the time ran out with pages still to look at (a slow site, not 'no form').
    hints: contact pages the checker's crawl read (hint_urls): looked at first when no form page is known yet."""
    start = firm["form_url"] or firm["website"] or (f"https://{firm['domain']}" if firm["domain"] else None)
    if not start:
        return {"has_form": False, "reason": "no website"}, None, []
    try:                                     # a retry after a stale-page answer (expired nonce): past page caches
        if firm["form_url"] and ctx.db.kv_get(f"form_fresh:{firm['id']}") == "1":
            start = cache_bust(start)
    except Exception:
        pass
    consents = consents_on(ctx)
    req_mkt = marketing_required_on(ctx)
    hinted = hint_urls(start, hints)
    # FIND1: no form page known yet -> the crawl's contact pages first (a JavaScript form is most likely there), then
    # the start page; a known form page stays first
    queue = (hinted + [start]) if hinted and not firm["form_url"] else ([start] + hinted)
    tried, errors, loaded, seen, out_of_time = [], [], 0, [], False
    fallback: str | None = None          # a wrong-purpose form (residents' repairs...) used only if nothing better
    booking: dict | None = None          # BUG1: a booking / request form seen (never used; reported if nothing else)
    # Ray 16 Dec 04:30 ('no contact form found'): a stored contact page that has moved or lost its form -> the site's
    # home page and its contact links are tried too (its own pages only)
    su = urlparse(start)
    root = f"{su.scheme}://{su.netloc}/" if su.scheme in ("http", "https") and su.netloc else None
    homes = [u for u in dict.fromkeys([firm["website"] if "website" in firm.keys() else None, root])
             if u and u.split("#")[0] != start.split("#")[0]][:1]
    root = homes[0] if homes else None              # the firm's own home page first, else the site root
    follow = {start.split("#")[0], root, *hinted}
    details_only = False
    hosted: list[str] = []               # SUPPLY-RECHECK: links on its own pages to its own hosted form
    own_hosts = {h for h in (_host(start), _host(root or ""), _host(firm["website"] if "website" in firm.keys()
                                                                    and firm["website"] else "")) if h}
    ident = dict(ctx.limits.get("identity", default={}) or {})
    while queue and len(tried) < 5:      # start, its contact links, the home page
        left = (deadline - time.monotonic()) if deadline else None
        if left is not None and left < 3:
            errors.append("time budget used up")
            out_of_time = any(u not in tried for u in queue)
            break
        url = queue.pop(0)
        if url in tried:
            continue
        tried.append(url)
        if not ctx.fetcher.allowed(url):
            return {"blocked": True, "has_form": False, "reason": "robots.txt disallows", "form_url": url}, None, []
        status, blocked, err = B.goto(page, url, int(left * 1000) if left is not None else B.NAV_TIMEOUT_MS)
        if blocked and status in TRANSIENT_STATUS:
            return {"blocked": True, "has_form": False, "transient": True, "reason": f"busy (HTTP {status})",
                    "form_url": url}, None, []
        if blocked:
            return {"blocked": True, "has_form": False, "reason": f"blocked (HTTP {status})", "form_url": url}, None, []
        if err or status in TRANSIENT_STATUS:
            errors.append(err or f"HTTP {status}")
            if root and root not in tried and root not in queue and url != root:
                queue.append(root)
            continue
        if status >= 400:
            if root and root not in tried and root not in queue and url != root:
                queue.append(root)
            continue
        loaded += 1
        B.wake(page)                               # reveal-on-scroll themes show their boxes once scrolled past
        info = B.analyse(page)
        form = pick_form(info["forms"])
        if not form and EMBED.search(" ".join(info["scripts"] + info["iframes"])) and \
                (deadline is None or deadline - time.monotonic() > 8):
            page.wait_for_timeout(3000)            # embedded form still rendering: decide in the browser
            info = B.analyse(page)
            form = pick_form(info["forms"])
        if not form and (deadline is None or deadline - time.monotonic() > 8):
            def _look():                           # a form behind a 'Contact us' / 'Enquire' button (modal, slide-in)
                i2 = B.analyse(page)
                f2 = pick_form(i2["forms"])
                return (i2, f2) if f2 else None
            opened = B.open_form_triggers(page, _look)
            if opened:
                info, form = opened
        try:                                       # FIND1: what this page showed (kept with a 'no form' answer)
            seen.append(_seen(info, url, form))
        except Exception:                          # noqa: BLE001 - diagnostics only
            pass
        if not form and _host(info.get("url") or url) in own_hosts:
            try:                                   # SUPPLY-RECHECK: a link to the firm's own HOSTED form (forms/hosted.py)
                from .hosted import from_links
                hosted += [h for h in from_links(info.get("links") or []) if h not in hosted]
            except Exception:                      # noqa: BLE001 - extra, never stops the look
                pass
        if form:
            info, form, toggled = _supplier_toggle(page, info, form)
        if form:
            try:                                   # per-form CAPTCHA verdict from the live DOM (agent 5, 15 Dec)
                from . import captcha as CAP
                info["captcha_form"] = CAP.classify_live(page, form)
            except Exception:
                info.pop("captcha_form", None)     # no verdict: the page-wide check decides (conservative)
            notes, plan = classify(info, form, ident, consents=consents, req_marketing=req_mkt)
            if toggled:
                notes["toggle"] = toggled[:50]
            why = wrong_form(info, form, notes)
            if why:
                notes["wrong_form"] = why
                alts = [a for a in _alternatives(info, info["url"]) if a not in tried and a not in queue]
                if notes.get("booking_form"):       # BUG1: never a fallback - the general form or nothing
                    booking = booking or {**notes}
                    if alts and (deadline is None or deadline - time.monotonic() > 12):
                        queue = alts + queue
                        continue
                    if fallback is None:
                        return booking, form, plan
                    continue
                if alts and fallback is None and (deadline is None or deadline - time.monotonic() > 12):
                    fallback = info["url"]          # look for the general form first; come back here if none
                    queue = alts + queue
                    continue
            if url in hinted:                       # FIND1: found on a contact page only the crawl knew about
                notes["via_hint"] = True
            return notes, form, plan
        details_only = details_only or details_only_form(info["forms"])
        if url.split("#")[0] in follow:
            queue += [u for u in _contact_links(info, info["url"]) if u not in tried and u not in queue]
            if root and root not in tried and root not in queue:
                queue.append(root)
    got = _hosted_form(ctx, page, hosted, deadline, ident, consents, req_mkt)
    if got is not None:
        return got
    if fallback and (deadline is None or deadline - time.monotonic() > 6):
        status, blocked, err = B.goto(page, fallback)
        if not blocked and not err and status < 400:
            info = B.analyse(page)
            form = pick_form(info["forms"])
            if form:
                info, form, toggled = _supplier_toggle(page, info, form)
            if form:
                try:
                    from . import captcha as CAP
                    info["captcha_form"] = CAP.classify_live(page, form)
                except Exception:
                    info.pop("captcha_form", None)
                notes, plan = classify(info, form, ident, consents=consents, req_marketing=req_mkt)
                if toggled:
                    notes["toggle"] = toggled[:50]
                notes["wrong_form"] = wrong_form(info, form, notes) or "wrong-purpose form"
                return notes, form, plan
    if booking:                                   # only a booking / request form: it is never filled (submit skips it)
        return booking, None, []
    extra = {"seen": seen[:5]} if seen else {}
    if hinted:
        extra["hints"] = len(hinted)
    if errors and not loaded:
        return {"has_form": False, "transient": True, "reason": f"site not loading ({errors[0]})", "pages": tried,
                **extra}, None, []
    if details_only:                     # Ray 16 Dec 04:30: no box for our message -> ignored, not 'no form'
        return {"has_form": False, "no_message_form": True, "pages": tried,
                "reason": "skipped: their form has no box for a message (call-back / details only)", **extra}, None, []
    if out_of_time:                      # FIND1: the time ran out with pages still to look at - a slow site, not 'no
        return {"has_form": False, "transient": True, "pages": tried, "unfinished": True,     # form': another day
                "reason": f"site too slow to look through in time ({len(tried)} page(s) read)", **extra}, None, []
    return {"has_form": False, "reason": "no general enquiry form found", "pages": tried, **extra}, None, []


def _hosted_form(ctx, page, hosted: list[str], deadline, ident: dict, consents: bool, req_mkt: bool):
    """SUPPLY-RECHECK 17 Dec (forms/hosted.py, switch forms.follow_hosted_forms, OFF): no form on the firm's own pages
    but a 'Contact us' link to its own form on a form-builder's host -> that page, judged like any form page (CAPTCHA
    per form, wrong-purpose, required boxes). robots.txt of the form host is obeyed; a refusal or an error there is
    simply 'not this way' - never the firm's own site refusing us. -> (notes, form, plan) or None."""
    try:
        from .hosted import on
        if not hosted or not on(ctx):
            return None
    except Exception:                              # noqa: BLE001
        return None
    if deadline is not None and deadline - time.monotonic() < 12:
        return None
    url = hosted[0]
    try:
        if not ctx.fetcher.allowed(url):
            return None
    except Exception:                              # noqa: BLE001 - can't read its robots.txt: not looked at
        return None
    left = (deadline - time.monotonic()) if deadline else None
    status, blocked, err = B.goto(page, url, int(left * 1000) if left is not None else B.NAV_TIMEOUT_MS)
    if blocked or err or status >= 400:
        return None
    B.wake(page)
    info = B.analyse(page)
    form = pick_form(info["forms"])
    if not form and (deadline is None or deadline - time.monotonic() > 8):
        page.wait_for_timeout(3000)                # form builders draw the form after the page loads
        info = B.analyse(page)
        form = pick_form(info["forms"])
    if not form:
        return None
    try:
        from . import captcha as CAP
        info["captcha_form"] = CAP.classify_live(page, form)
    except Exception:                              # noqa: BLE001 - no verdict: the page-wide check decides
        info.pop("captcha_form", None)
    notes, plan = classify(info, form, ident, consents=consents, req_marketing=req_mkt)
    why = wrong_form(info, form, notes)
    if why:
        return None                                # a hosted booking / valuation / repair form: never ours
    notes["hosted_form"] = True
    return notes, form, plan


def _supplier_toggle(page, info: dict, form: dict) -> tuple[dict, dict | None, str | None]:
    """'I am...' buttons next to the form: pick 'Something else' / 'Other' / 'Supplier' and read the form again."""
    picked = B.choose_supplier_toggle(page, form)
    if not picked:
        return info, form, None
    info2 = B.analyse(page)
    form2 = pick_form(info2["forms"])
    return (info2, form2, picked) if form2 else (info, form, None)


def store_notes(ctx, firm_id: int, notes: dict) -> None:
    notes = {**notes, "inspected_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}
    ctx.db.execute("UPDATE firms SET form_notes=?, form_url=COALESCE(?, form_url), updated_at=datetime('now') WHERE id=?",
                   (json.dumps(notes), notes.get("form_url") if notes.get("has_form") else None, firm_id))


def inspect_form(ctx, firm_id: int, *, browser=None, hints=None) -> dict:
    """Load the firm's contact page, find the general enquiry form, store firms.form_notes/form_url, return notes.
    hints: contact pages the checker's crawl just read (FIND1); None -> those of the firm's last check (crawl_hints)."""
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        return {"has_form": False, "reason": "unknown firm"}
    if hints is None:
        hints = crawl_hints(ctx, firm_id)
    if browser is None:              # the checker's lane: own browser, hard time limit so a hanging site can't stall it
        with B.managed_session() as sess:
            with B.Watchdog(sess, INSPECT_BUDGET_S + 15) as wd:
                try:
                    return inspect_form(ctx, firm_id, browser=sess.get(), hints=hints)
                except Exception as e:
                    if not wd.fired:
                        raise
                    return {"has_form": False, "transient": True, "reason": f"site hung ({type(e).__name__})"}
    page = B.new_page(browser)
    try:
        notes, _, _ = inspect_page(ctx, firm, page, time.monotonic() + INSPECT_BUDGET_S, hints=hints)
    finally:
        B.close_page(page)
    store_notes(ctx, firm_id, notes)
    return notes
