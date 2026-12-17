"""poll_replies / send_draft_reply: read replies over IMAP (read-only), classify, act, alert Ray, draft answers.

- INBOX of sales@ and every outreach mailbox, opened read-only (EXAMINE + BODY.PEEK): nothing is marked read,
  moved or deleted. Only messages that arrived after the bot first looked are handled (tracked by UID + Message-ID).
- sales@ is Ray's own inbox: only replies to the bot's own messages (In-Reply-To/References = our Message-IDs, or
  from an address/domain the bot emailed) are touched; bounces only if they quote one of our Message-IDs.
- bounce: hard -> address dead + bounce counted for the sending mailbox; spam-block (5.7.x blocked/spam) ->
  spam_blocks (stops the mailbox). out-of-office -> return date noted (follow-up waits). stop -> permanent DNC + ONE
  apology (template F) from the same mailbox in the same thread. complaint -> DNC + alert Ray + complaint counted
  (or leadbot.forms.on_complaint if the last touch was a form); no reply is sent. Everything else -> instant alert
  with buttons and a draft (templates A-E) saved in sales@ Drafts, never stating anything only Ray knows.
- Runs while paused too (opt-outs must always be honoured); apologies wait until the pause ends.
"""
from __future__ import annotations

import email
import html
import imaplib
import json
import re
import time
from datetime import date, timedelta
from email import policy
from email.utils import parseaddr

from leadbot.db import norm_domain
from leadbot.facts import SIGN_OFF, SIGNATURE, check_text

from .caps import record_bounce, record_complaint
from .common import (COLD_KINDS, FREEMAIL, STATUS_RE, all_mailboxes, alert_once, build_email, bump, find_folder,
                     imap_close, imap_fetch, imap_open, imap_search, is_spam_block, now_uk, smtp_send,
                     today, utc_str)
from .writer import APOLOGY, clean_first, greeting, write_message

LEAD_CATS = ("interested", "job", "price", "certs", "call", "keep_on_file", "question", "other")
COMPLAINT_RE = re.compile(r"\bspam\b|\btout(?:ing)?\b|\breport(?:ed|ing)? (?:you|this|it)\b|data protection|"
                          r"information commissioner|\bhow did you get\b|\bwhere did you get\b|\bunsolicited\b|\bharass",
                          re.I)
COMPLAINT_CS = re.compile(r"\bGDPR\b|\bICO\b")
# BLOCKB 16 Dec: our own opt-out sentence (facts.OPT_OUT_LINE / SAFE_OPT_OUT), echoed back in a site's copy of our form
# (live: AJ Estate Agent, Yasmeen Residential -> 'stop', DNC). Only this exact sentence of ours is taken out (also
# cut short by a box limit); their own 'no thanks' anywhere else still stops at once.
OUR_OPT_OUT = re.compile(r"(?i)if\s+you(?:['\u2019]d|\s+would)\s+rather\s+not\s+hear\s+from\s+us,?\s+just\s+reply\s+"
                         r"['\u2018\u2019\"]?no\s+thanks\b['\u2018\u2019\"]?(?:\s+and\s+we\s+(?:won['\u2019]t|will\s+not)\s+"
                         r"contact\s+you\s+again\.?)?")
STOP_RE = re.compile(r"\bno,? thanks?\b|\bno thank you\b|\bunsubscribe\b|\bremove (?:me|us|our|my)\b|"
                     r"\btake (?:me|us) off\b|\bnot interested\b|\bdo not (?:contact|e-?mail)\b|"
                     r"\bdon'?t (?:contact|e-?mail)\b|\bstop (?:e-?mailing|contacting|sending|messaging)\b|"
                     r"^\s*stop\W*$|\bopt(?:ed)?[ -]?out\b", re.I | re.M)
# ENH-C 17 Dec (live 16 Dec: MSR Surveying 'No thanks', Longbow, Brinpat; The Royal Parks 'we only buy through
# procurement'): a polite NO that is not one of the stop words above - they have their own / an in-house team, buy only
# through procurement or tenders, aren't taking on contractors, are not a property business, or don't need us. Same
# effect as a stop for every lane (firm-wide do-not-contact: domain + company name, so forms, email AND the AI-call
# consent list), but counted as 'declined', never as an opt-out of the sending mailbox, and Ray gets one short
# Telegram line (a procurement route may be worth his own look). A reply that ALSO asks for something / keeps us on
# file (POSITIVE_ASK) is never a decline: it stays a lead for Ray.
_CONTRACTORS = (r"(?:contractors?|sub-?contractors?|suppliers?|tradesm[ae]n|trades(?:people|persons?)?|vendors?|"
                r"maintenance (?:team|staff|company|companies|provider)|repairs? (?:team|company)|handym[ae]n|"
                r"(?:property )?maintenance|team|panel|people)")
DECLINE_RE = re.compile(
    r"\b(?:we|i)(?:'ve| have| use| work with| already have| already use| already work with| currently (?:have|use|"
    r"work with))\s+(?:our\s+own|an?\s+in[- ]?house|in[- ]?house|(?:a\s+)?(?:set|panel|list|team|pool|network)\s+of|"
    r"(?:our\s+|an?\s+)?(?:own|existing|established|approved|preferred|regular|usual|trusted|dedicated|full)\b)"
    r"(?:[\s-]+[\w-]+){0,4}?\s+" + _CONTRACTORS + r"\b|"
    r"\b(?:we|i)\s+(?:do\s*n[o'\u2019]?t|do\s+not|won'?t|will\s+not|are\s+not|aren'?t|'re\s+not)\s+(?:currently\s+|"
    r"at\s+(?:the\s+|this\s+)?(?:moment|time|present)\s+)?(?:need|require|use|looking\s+for|in\s+need\s+of|take\s+on|"
    r"taking\s+on|accept(?:ing)?|engage|engaging|appoint(?:ing)?|recruit(?:ing)?|onboard(?:ing)?)\s+(?:any\s+)?(?:new\s+|"
    r"more\s+|additional\s+|further\s+|external\s+|outside\s+|third[- ]party\s+|other\s+)?(?:contractors?|"
    r"suppliers?|services?|trades(?:people)?|companies|maintenance|help|vendors?)\b|"
    r"\b(?:not|no\s+longer)\s+(?:currently\s+)?(?:looking\s+for|taking\s+on|accepting|recruiting|onboarding|"
    r"appointing|adding|seeking)\s+(?:any\s+)?(?:new\s+|more\s+|additional\s+)?(?:contractors?|suppliers?|trades|"
    r"vendors?|companies)\b|"
    r"\b(?:panel|list|framework|supplier\s+list|contractor\s+list)\s+is\s+(?:currently\s+|now\s+)?(?:full|closed)\b|"
    r"\b(?:all\s+(?:of\s+)?|any\s+)?(?:our\s+)?(?:procurement|purchasing|contracts?|tenders?|supplier\s+appointments?|"
    r"contractor\s+appointments?)\s+(?:is|are|goes?|go|must\s+go|has\s+to\s+go|have\s+to\s+go)\s+(?:only\s+)?"
    r"(?:done\s+|managed\s+|handled\s+|run\s+|carried\s+out\s+)?(?:only\s+)?(?:through|via|by|on)\b|"
    r"\b(?:only|solely|exclusively)\s+(?:(?:procure|buy|purchase|appoint|engage|use|accept)s?|works?\s+with)\b"
    r"(?:\s+[\w-]+){0,4}?\s+(?:through|via|by|on)\s+(?:our\s+|a\s+|the\s+)?(?:formal\s+)?(?:procurement|tender|"
    r"framework|portal|e-?tendering)|"
    r"\b(?:procurement|tender(?:ing)?)\s+(?:process|portal|route|framework|team)\s+only\b|"
    r"\b(?:we|i)\s+(?:do\s*n[o'\u2019]?t|do\s+not|don't)\s+(?:manage|deal\s+with|look\s+after|own|handle|carry\s+out)"
    r"\s+(?:any\s+)?(?:property|properties|blocks?|buildings?|residential|lettings|repairs|maintenance)\b|"
    r"\bnot\s+(?:relevant|applicable|something\s+we\s+(?:need|require|use|do))\s+(?:to|for)\s+(?:us|our\s+"
    r"(?:business|company|firm|organi[sz]ation))\b|"
    r"\b(?:you(?:'ve| have)\s+(?:got|contacted|reached|emailed)\s+)?(?:the\s+)?wrong\s+(?:company|business|"
    r"organi[sz]ation|firm)\b|"
    r"\bno\s+(?:need|requirement)\s+for\s+(?:your|these|this|such|any|external|outside)\b|"
    r"\bplease\s+(?:do\s+not|don'?t)\s+(?:send|email|e-mail|write|message|contact)\b|"
    r"\b(?:we|i)(?:'ll| will)\s+(?:pass|decline)\b|\b(?:we|i)\s+(?:must|have\s+to|will\s+have\s+to)\s+decline\b|"
    r"\b(?:unable|not\s+able)\s+to\s+(?:help|assist|take\s+(?:this|it|you)\s+(?:forward|further))\b|"
    # live 16 Dec, The Royal Parks: 'All commercial activity ... is awarded via a competitive procurement process'
    r"\b(?:awarded|appointed|procured|tendered|let|selected|contracted)\s+(?:only\s+)?(?:via|through|by|under)\s+"
    r"(?:an?\s+|our\s+|the\s+)?(?:competitive\s+|formal\s+|open\s+|public\s+)?(?:procurement|tender(?:ing)?|bidding)\b|"
    r"\bnot\s+the\s+(?:answer|response|news)\s+you\s+(?:were|are|may\s+have\s+been|might\s+have\s+been)\s+hoping\s+for\b|"
    # live 16 Dec, Brinpat: 'this is something we would not be interested in' (STOP_RE has the plain 'not interested')
    r"\b(?:would|will|are|am|'d|'re)\s*(?:not|n't)\s+be\s+interested\b|\bwouldn'?t\s+be\s+interested\b|"
    r"\b(?:is|isn'?t|not)\s+(?:really\s+)?(?:something|anything)\s+(?:we|i)(?:'d|\s+would|\s+are|'re)?\s+(?:be\s+)?"
    r"(?:interested\s+in|need|require|looking\s+for)\b(?<!\bis something we need)(?<!\bis something we require)|"
    r"\b(?:is|are)\s+not\s+of\s+interest\b|\bnot\s+(?:of\s+)?(?:any\s+)?interest\s+to\s+(?:us|me)\b",
    re.I)
# A decline that ALSO asks for something / keeps us on file stays a lead (Ray decides): 'we have our own contractors
# but please send your insurance' / '... we'll keep your details on file'.
POSITIVE_ASK = re.compile(
    r"\b(?:keep|kept|hold|have)\s+(?:your|you|the)\s+(?:details\s+|info\w*\s+|contact\s+)?(?:on\s+file|on\s+record)|"
    r"\bon\s+file\b|\bbear\s+(?:you|it|this)\s+in\s+mind\b|\b(?:back-?up|reserve|overflow|emergency\s+cover)\b|"
    r"\b(?:please|kindly)\s+(?:send|forward|share|complete|fill)\b|\bsend\s+(?:me|us|over|through)\b|"
    r"(?<!not )(?<!n't )(?<!not be )(?<!n't be )(?<!never )(?<!longer )\binterested\b|\bhappy\s+to\b|\bin\s+touch\s+(?:if|when|should)\b|"
    r"\b(?:register|apply|sign\s+up)\s+(?:on|via|through|with|at)\b|\bapplication\s+form\b|"
    r"\bsupplier\s+(?:form|application|questionnaire|registration)\b|\bcall\s+(?:me|us)\b|"
    r"\b(?:what|how\s+much)\b.{0,40}\?", re.I)


def declined(text: str) -> bool:
    """Their polite no (DECLINE_RE) with no ask in the same reply (POSITIVE_ASK); 'not interested' etc. are STOP_RE."""
    t = OUR_OPT_OUT.sub(" ", text or "")
    if not DECLINE_RE.search(t):
        return False
    return not POSITIVE_ASK.search(t)


# They've approved us / added us to their list: cross them off all cold outreach (Ray, 15 Dec) and tell Ray.
APPROVED_RE = re.compile(
    r"\b(?:you(?:'ve| have) (?:now )?been|you are now|you're now|you've now been|constfix(?: ltd)? (?:has|have) "
    r"(?:now )?been|your (?:company|firm|application) (?:has|have) (?:now )?been) (?:an? )?(?:fully )?approved\b|"
    r"\bare now (?:an? )?approved (?:contractor|supplier)\b|"
    r"\b(?:added|put|placed|set up|registered|included) (?:you|constfix(?: ltd)?|your (?:company|firm|details)) "
    r"(?:on|to|onto|as|in) (?:our|the|an?) (?:approved |preferred )?(?:contractors?|suppliers?|vendors?)"
    r"(?: list| panel| database| framework)?\b|"
    r"\bwelcome (?:on ?board|to (?:our|the) (?:approved |preferred )?(?:contractor|supplier)s?)\b|"
    r"\bapproved (?:contractor|supplier) (?:status|account) (?:has been|is) (?:now )?(?:granted|confirmed|set up)\b",
    re.I)
# Words before the match in the same sentence that mean it hasn't happened (yet): "once you're approved",
# "we haven't added you to our approved contractor list", "if you are approved".
_NOT_YET = re.compile(r"\b(?:if|once|when|until|before|after|unless|whether|provided|subject to|pending|not|never|"
                      r"no longer|unable|cannot|can't|won't|wouldn't|haven't|hasn't|isn't|aren't|weren't|wasn't|"
                      r"didn't|don't|yet to|in order to|so that|to be|will|would|could|might|may)\b", re.I)


def approved_us(text: str) -> bool:
    """True only for a plain statement that they've approved us / added us to their list."""
    for m in APPROVED_RE.finditer(text or ""):
        start = max((text.rfind(ch, 0, m.start()) for ch in ".!?\n"), default=-1) + 1
        ends = [i for i in (text.find(ch, m.end()) for ch in ".!?\n") if i != -1]
        end = min(ends) if ends else len(text)
        before, after = text[start:m.start()], text[m.end():end + 1]
        if _NOT_YET.search(before) or after.rstrip().endswith("?") or text[m.end():m.end() + 1] == "?":
            continue
        if re.match(r"\s+by\s+(?:chas|safecontractor|constructionline|acclaim|smas|trustmark|nic\w*|gas safe)",
                    after, re.I):
            continue                                  # an accreditation scheme, not their own approval
        return True
    return False


RULES = [
    ("job", r"\b(?:leak(?:s|ing)?|burst|blocked drain|no (?:hot water|heating|power)|attend|come (?:out|and)|"
            r"have a look|quote for|flat \d+|address is|purchase order|works? order|job)\b"),
    ("price", r"\b(?:prices?|pricing|rates?|costs?|how much|charges?|fees?|tariff)\b"),
    ("certs", r"\b(?:insurance|certificates?|certs?|accreditations?|accredited|chas|safecontractor|constructionline|"
              r"documents?|pqq|questionnaire|rams|method statements?|health and safety)\b"),
    ("keep_on_file", r"\b(?:on file|on record|keep your details|in touch (?:if|when)|future reference|bear you in mind)\b"),
    ("call", r"\b(?:call|ring|phone|meeting|meet|teams|zoom|catch up)\b"),
    ("interested", r"\b(?:interested|sounds good|happy to|please send|send (?:me|us|over)|approved (?:contractor|supplier)|"
                   r"supplier (?:form|list)|application|register|onboard\w*)\b"),
]
QUOTE_MARKERS = [re.compile(p, re.M | re.S | re.I) for p in (
    r"^On .{0,300}?wrote:", r"^-{2,}\s*Original Message", r"^_{10,}", r"^From:\s.+", r"^Sent from my ",
    r"If you'd rather not hear from us", r"^Manager, ConstFix Ltd")]
BOUNCE_SUBJ = re.compile(r"undeliver|delivery status notification|delivery (?:has )?failed|mail delivery (?:failed|"
                         r"subsystem)|returned mail|failure notice|could not be delivered", re.I)
GENERIC_WORDS = {"info", "admin", "office", "team", "the", "sales", "enquiries", "accounts", "reception", "property",
                 "estates", "management", "lettings", "housing", "customer", "support", "mail", "hello", "contact"}
MON = "jan feb mar apr may jun jul aug sep oct nov dec".split()
# Reply drafts (MEMORY 6.4, the lead-handling guide). Ray reads every draft and sends it with "Send draft" (text only:
# no attachments), so documents go as the public contractor pack link and nothing says "attached". House style: same
# thread, "Hi [first name]," or "Hello," (added by _make_draft), 3-6 short paragraphs, no fluff, no exclamation marks,
# "Kind regards," + the exact signature. Facts only from MEMORY; the only price is the £120 + VAT call-out (A, D).
# Every template nudges towards the approved contractor list.
CONTRACTOR_PACK = "https://constfix.co.uk/wp-content/uploads/2026/12/ConstFix-contractor-pack.zip"   # MEMORY 6.1
SUPPLIER_FORM = ("If you have a contractor application or supplier form, send it over and I'll complete it so we can "
                 "be added to your approved contractor list.")
TEMPLATES = {
    # A: price / price list question
    "A": ["Thanks for getting back to me.",
          "We don't work to set rates, as every job is different. Our call-out is £120 + VAT, which covers "
          "attending, investigating, finding the problem and preparing a quote. It's the same price every day, "
          "including evenings, weekends and bank holidays, and every job is quoted before work starts.",
          "If you have a job in mind, send me the address and a short description, with photos if you have them, and "
          "I'll come back to you.",
          SUPPLIER_FORM],
    # B: certificates / contractor list
    "B": ["Thanks for your reply.",
          "ConstFix Ltd is SafeContractor and CHAS accredited and fully insured. You can check our accreditations on "
          "the SSIP Portal by searching for Constfix.",
          f"Our contractor pack is here: {CONTRACTOR_PACK}\nIf your system needs them as separate files, I can also "
          "send our capability statement, insurance certificate and accreditation certificates.",
          SUPPLIER_FORM],
    # C: "we'll keep you on file" -> offer to be back-up, find the person who appoints contractors
    "C": ["Thanks for letting me know, and for keeping our details on file.",
          "Could you add us as a back-up contractor for when your usual contractors are busy or can't attend? We cover "
          "London and the towns within about an hour of it, with a 24/7 emergency call-out, and every job is quoted "
          "before work starts.",
          "Who is the best person to send our details to, and is there a supplier form we should fill in?",
          f"Our contractor pack is here if it's useful: {CONTRACTOR_PACK}"],
    # D: job request -> ask address, flat, problem, photos, access, PO (Ray is told straight away by the alert)
    "D": ["Thanks for sending this over.",
          "So we can look into it, could you send me:\n- the property address and flat number\n- a short description "
          "of the problem\n- photos or a short video, if you have them\n- access details (who to contact, keys or "
          "concierge)\n- your purchase order number, if you use one",
          "Once I have these I'll come back to you with next steps. Our call-out is £120 + VAT, which covers "
          "attending, finding the problem and preparing a quote, and every job is quoted before work starts.",
          "If you'd like us set up as an approved contractor at the same time, send over your supplier form and I'll "
          "complete it."],
    # E: call / meeting -> ask for an invite
    "E": ["Thanks for your reply, I'd be glad to talk.",
          "Could you send me a calendar invite for a time that suits you? My number is below if a call is easier.",
          f"If it helps before we speak, our contractor pack is here: {CONTRACTOR_PACK}"],
    # F: "don't contact us" -> one apology (sent by _send_pending_apologies via writer.APOLOGY; never a draft)
    "F": [APOLOGY],
    # G: anything else -> Ray answers; the draft holds the thread and keeps the approved-list ask
    "G": ["Thanks for your reply.",
          "I'll look into this and come back to you shortly.",
          SUPPLIER_FORM],
    # H: they approved us -> make the first job and invoice go smoothly
    "H": ["Thank you for adding ConstFix Ltd to your approved contractor list.",
          "So jobs and invoices go smoothly, could you let me know:\n- how you'll send jobs to us (email, phone or a "
          "portal)\n- who we should send quotes and invoices to\n- whether you need a purchase order or job number "
          "on every invoice",
          "For anything urgent we have a 24/7 emergency call-out, and every job is quoted before work starts."],
    # I: interested -> the next step to the approved list, and who appoints contractors
    "I": ["Thanks for getting back to me.",
          "What's the best way for us to be added to your approved contractor list? " + SUPPLIER_FORM.split(", ")[0] +
          ", send it over and I'll complete it.",
          f"ConstFix Ltd is SafeContractor and CHAS accredited and fully insured, and our contractor pack is here: "
          f"{CONTRACTOR_PACK}",
          "Could you also let me know who looks after contractor appointments, and how you usually send out jobs?"],
}
TEMPLATE_FOR = {"price": "A", "certs": "B", "interested": "I", "keep_on_file": "C", "job": "D", "call": "E",
                "approved": "H", "question": "G", "other": "G"}
_ASKS_DOCS = re.compile(r"insurance|certificate|\bcerts?\b|accreditation|\bchas\b|safe\s?contractor|"
                        r"capability|\bpqq\b|supplier form|contractor (?:form|application)|documents?|paperwork", re.I)


def pick_template(cat: str, text: str = "") -> str:
    """Draft template for a real reply. The category decides; an 'interested'/'question'/'other' reply that asks
    for documents or a supplier form gets B (pack link + 'I'll complete your form')."""
    tpl = TEMPLATE_FOR.get(cat, "G")
    if tpl in ("I", "G") and _ASKS_DOCS.search(text or ""):
        return "B"
    return tpl


LABEL = {"declined": "Declined", "job": "JOB REQUEST", "interested": "Interested", "price": "Price question",
         "certs": "Certificates asked",
         "call": "Call/meeting asked", "keep_on_file": "Keep on file", "question": "Question", "other": "Reply",
         "approved": "✅ APPROVED US (crossed off cold outreach)"}


# ------------------------------------------------------------------ text helpers
def strip_quoted(body: str) -> str:
    text = "\n".join(l for l in (body or "").replace("\r\n", "\n").split("\n") if not l.lstrip().startswith(">"))
    cut = min([m.start() for rx in QUOTE_MARKERS if (m := rx.search(text))] or [len(text)])
    return text[:cut].strip()


def body_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        txt = part.get_content()
    except Exception:
        txt = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore")
    if part.get_content_type() == "text/html":
        txt = re.sub(r"<br\s*/?>|</p>|</div>", "\n", txt, flags=re.I)
        txt = html.unescape(re.sub(r"<[^>]+>", " ", txt))
    return txt


def _all_text(msg) -> str:
    """Every readable part of a bounce, including the delivery-status and the quoted original headers."""
    chunks = []
    for part in msg.walk():
        ct = part.get_content_type()
        try:
            if ct == "message/delivery-status":
                chunks += [str(p) for p in part.get_payload()]
            elif ct == "message/rfc822":
                chunks += ["\n".join(f"{k}: {v}" for k, v in part.get_payload(0).items())]
            elif ct.startswith("text/"):
                chunks.append(part.get_content())
        except Exception:
            continue
    return "\n".join(chunks)


def return_date(text: str, day: date) -> str | None:
    t = (text or "").lower()
    kw = r"(?:back|return\w*|until|till)\b[^.\n]{0,40}?\b"
    mon = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    if m := re.search(kw + r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?", t):
        d, mo, y = int(m[1]), int(m[2]), m[3]
    elif m := re.search(kw + r"(\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?\s+" + mon + r"(?:,?\s+(\d{4}))?", t):
        d, mo, y = int(m[1]), MON.index(m[2]) + 1, m[3]
    elif m := re.search(kw + mon + r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", t):
        mo, d, y = MON.index(m[1]) + 1, int(m[2]), m[3]
    else:
        return None
    try:
        yr = int(y) + (2000 if y and int(y) < 100 else 0) if y else day.year
        rd = date(yr, mo, d)
        if not y and rd < day:
            rd = date(yr + 1, mo, d)
    except ValueError:
        return None
    return rd.isoformat() if day <= rd <= day + timedelta(days=180) else None


def classify(ctx, subject: str, clean: str) -> tuple[str, str, str | None]:
    """(category, one-line summary, first name or None). Keyword stop/complaint always wins (safe side)."""
    text = f"{subject}\n{clean}"
    summary = " ".join(clean.split())[:160] or subject[:160]
    first, llm_cat = None, None
    if getattr(ctx.llm, "available", False):
        try:
            d = ctx.llm.json("Classify a reply to a cold email from a London repairs contractor. category is one of: "
                             "stop, complaint, approved (they have approved us or added us to their contractor/supplier list), "
                             "declined (a polite no that asks for nothing: they have their own contractors, buy only "
                             "through procurement or tenders, are not taking on contractors, or are not a property "
                             "business), "
                             "interested, job, price, certs, call, keep_on_file, question, other. "
                             "Return {\"category\", \"summary\" (one line, under 25 words), \"first_name\" (sender's, "
                             "or null)}.", text[:3000], max_tokens=300, purpose="reply_classify")
            llm_cat = d.get("category")
            summary = " ".join(str(d.get("summary") or summary).split())[:200]
            first = clean_first(d.get("first_name"))
        except Exception:
            pass
    if COMPLAINT_RE.search(clean) or COMPLAINT_CS.search(clean):
        return "complaint", summary, first
    if STOP_RE.search(OUR_OPT_OUT.sub(" ", text)):    # our own 'reply no thanks' line echoed back is not theirs
        return "stop", summary, first
    if approved_us(clean):
        return "approved", summary, first
    if declined(clean):            # ENH-C 17 Dec: their polite no (own contractors, procurement only ...), no ask
        return "declined", summary, first
    if llm_cat == "approved":     # the AI alone never crosses a firm off: without a plain statement it's a lead
        llm_cat = "interested"
    if llm_cat == "declined" and POSITIVE_ASK.search(OUR_OPT_OUT.sub(" ", clean)):
        llm_cat = None            # they also asked for something / keep us on file: a lead, Ray decides
    if llm_cat in ("stop", "complaint", "declined") or llm_cat in LEAD_CATS:
        return llm_cat, summary, first
    for cat, rx in RULES:
        if re.search(rx, clean, re.I):
            return cat, summary, first
    return ("question" if "?" in clean else "other"), summary, first


def _display_first(msg, firm_name: str | None) -> str | None:
    name = parseaddr(str(msg.get("From", "")))[0].strip().strip('"')
    if "," in name:
        last, _, given = name.partition(",")
        name = f"{given.strip()} {last.strip()}"
    parts = name.split()
    if (len(parts) >= 2 and re.fullmatch(r"[A-Z][a-z'\-]+", parts[0]) and parts[0].lower() not in GENERIC_WORDS
            and parts[0].lower() not in (firm_name or "").lower()):
        return parts[0]
    return None


def _re(subject: str) -> str:
    s = (subject or "").strip()
    return s if re.match(r"(?i)re:", s) else f"Re: {s}"


# ------------------------------------------------------------------ automatic acknowledgements and newsletters
# Our forms give sales@ as the email, so firms' websites and CRMs send "thanks, we've received your enquiry" mails,
# ticket numbers, and sometimes add sales@ to their newsletter. None of that is a reply: stored as 'autoack' or
# 'newsletter', never alerted, never counted, firm status unchanged.
NOT_A_REPLY = ("bounce", "ooo", "autoack", "newsletter")
BOOKING_WHY = "booking confirmation (valuation / viewing / appointment)"
OUR_KINDS = tuple(dict.fromkeys(COLD_KINDS + ("rotation",)))
CRM_DOMAINS = (
    "reapit.com", "reapit.net", "reapit.cloud", "reapitcloud.com", "alto.co.uk", "altosoftware.co.uk", "vebra.com",
    "vebra.co.uk", "jupix.co.uk", "jupix.com", "street.co.uk", "arthuronline.co.uk", "fixflo.com", "fixflo.co.uk",
    "dezrez.com", "expertagent.co.uk", "agentos.com", "goodlord.co", "rezi.cloud", "loop.software",
    "hubspot.com", "hubspotemail.net", "hs-email.net", "hubspotstarter.net", "hubspotfree.net", "zendesk.com",
    "freshdesk.com", "freshservice.com", "freshworks.com", "zohodesk.com", "zohodesk.eu", "zoho.com", "zoho.eu",
    "helpscout.net", "intercom-mail.com", "intercom.io", "gorgias.com", "mailchimp.com", "mcsv.net", "mcdlv.net",
    "mailchimpapp.net", "rsgsv.net", "list-manage.com", "sendgrid.net", "mailgun.org", "mailgun.net", "amazonses.com",
    "sparkpostmail.com", "mandrillapp.com", "postmarkapp.com", "sendinblue.com", "brevo.com", "constantcontact.com",
    "createsend.com", "campaign-archive.com", "wix.com", "wixforms.com", "wixemails.com", "squarespace.com",
    "squarespace-mail.com", "shared1.ccsend.com", "formspree.io", "jotform.com", "typeform.com",
    "123formbuilder.com", "salesforce.com", "force.com", "pipedrive.com", "pipedrivemail.com", "activecampaign.com",
    "acems1.com", "klaviyomail.com", "dotdigital.com", "dotmailer.com", "mailjet.com", "mailerlite.com", "wordpress.com")
NOREPLY_RE = re.compile(
    r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|noreply|notifications?|notify|mailer|automated?|"
    r"auto[-_.]?(?:reply|responder|response)|system|alerts?|wordpress|web[-_.]?forms?|website[-_.]?forms?|"
    r"forms?|robot|daemon|bounces?|news(?:letter)?s?|marketing|e?news)(?:[-_.+][^@]*)?@", re.I)
SYSTEM_HEADERS = re.compile(r"^X-(?:Zendesk|Freshdesk|HelpScout|HubSpot|Mailgun|SES|SG-EID|MC-User|Mailchimp|"
                            r"Campaign|Reapit|Jupix|Alto|Fixflo|Salesforce|Pipedrive|Intercom|Zoho)", re.I)
SYSTEM_MAILER = re.compile(r"wordpress|phpmailer|wpforms|gravity ?forms|contact form 7|ninja ?forms|zendesk|freshdesk|"
                           r"hubspot|reapit|jupix|alto|vebra|mailchimp|salesforce|sendgrid|mailgun|zoho|helpscout", re.I)
OOO_RE = re.compile(r"\bout of (?:the )?office\b|\bon (?:annual |parental |maternity |paternity )?leave\b|"
                    r"\baway from (?:the|my) (?:office|desk)\b|\blimited access to (?:my )?e-?mails?\b|"
                    r"\bon holiday\b|\bback in the office\b|\bwill return on\b|\breturning (?:on|to the office)\b", re.I)
OOO_SUBJ = re.compile(r"(?i)\s*(automatic reply|auto[- ]?reply|autoreply|out of (the )?office|ooo\b)")
ACK_SUBJ = re.compile(
    r"(?i)thank(?:s| you) for (?:your |the )?(?:enquiry|inquiry|message|email|e-mail|contacting|getting in touch|"
    r"submission|request|interest|reaching out)|"
    r"\b(?:we(?:'ve| have) )?received your (?:enquiry|inquiry|message|email|request|submission|details)|"
    r"\b(?:enquiry|inquiry|request|message|submission|form|ticket|case)\s+(?:has been\s+)?(?:received|confirmation|"
    r"submitted|logged|created|acknowledg\w*)|\bauto(?:matic|mated)?[- ]?(?:response|acknowledg\w*)|"
    r"\backnowledg(?:e)?ment\b|\bnew (?:contact )?form submission\b|\bwebsite (?:enquiry|form|contact)\b|"
    r"\b(?:ticket|case|request|reference|ref|enquiry)\s*(?:#|no\.?|number|id)\s*:?\s*[A-Z]{0,4}-?\d{3,}|"
    r"[\[(]#\s?\d{3,}[\])]")
AUTO_BODY = re.compile(
    r"(?i)\bthis is an? (?:automated|automatic|auto-generated|computer[- ]generated|system[- ]generated) "
    r"(?:response|reply|message|e-?mail|notification|acknowledg\w*)|\b(?:please )?do not reply (?:directly )?"
    r"(?:to )?this (?:e-?mail|message|address)|\bthis (?:e-?mail|mailbox|inbox|address) (?:address )?is "
    r"(?:not monitored|unmonitored|not checked|send[- ]only)|\breplies to this (?:e-?mail|message) "
    r"(?:will not|won't|are not|cannot)|\bthis (?:message|e-?mail) was (?:sent|generated) automatically\b")
ACK_BODY = [re.compile(p, re.I) for p in (
    r"\bthank(?:s| you) for (?:your |the )?(?:enquiry|inquiry|message|email|e-mail|contacting|getting in touch|"
    r"reaching out|submission|interest)\b",
    r"\bwe(?:'ve| have) (?:successfully )?received your\b",
    r"\byour (?:enquiry|inquiry|message|request|submission|email|form) (?:has been|was|is being) (?:received|submitted|"
    r"logged|passed|forwarded|reviewed|sent)\b",
    r"\b(?:one of our|a member of (?:our|the)) (?:team|staff|advisers|advisors|agents|consultants|colleagues)\b"
    r".{0,60}\b(?:will|shall)\b",
    r"\bwe (?:will|'ll|aim to|endeavour to|try to|shall) (?:respond|reply|get back to you|be in touch|contact you)\b",
    r"\bwithin (?:\d+|one|two|three|five) (?:working |business )?(?:hours|days)\b",
    r"\b(?:your|a) (?:ticket|case|reference|enquiry) (?:number|no\.?|id|reference)\b",
    r"\b(?:a )?copy of your (?:submission|enquiry|message|form)\b|\byou (?:submitted|sent) the following\b|"
    r"\bhere(?:'s| is) (?:a copy of )?(?:what|the details) you (?:sent|submitted)\b",
)]
MKT_BODY = [re.compile(p, re.I) for p in (
    r"\bunsubscribe\b", r"\bview (?:this )?(?:e-?mail |newsletter )?(?:in|on) (?:your |a )?(?:web )?browser\b",
    r"\b(?:update|manage) (?:your )?(?:e-?mail )?(?:preferences|subscription)\b",
    r"\byou(?:'re| are)? receiv(?:ing|ed) this (?:e-?mail|newsletter|message)\b", r"\bnewsletter\b",
    r"\b(?:market update|property market|latest (?:news|properties|listings)|new instructions|just listed|"
    r"featured propert(?:y|ies))\b", r"\bfollow us on\b", r"©|\bcopyright \d{4}\b", r"\bopt[- ]?in\b")]
HUMAN_ASK = re.compile(
    r"(?i)\b(?:insurance|public liability|certificates?|accreditations?|chas|safecontractor|constructionline|pqq|"
    r"price list|day rates?|your rates|quote for|(?:send|provide) (?:us |me )?(?:a |your )?quot(?:e|ation)|"
    r"approved contractor (?:form|application|pack)|supplier (?:form|application|pack|questionnaire)|"
    r"register (?:as|on|with) our|are you available|(?:can|could) you (?:attend|quote|come|send|provide|call)|"
    r"give (?:me|us) a (?:call|ring)|call me\b|meet (?:up|you)|teams call|zoom call|interested in (?:using|working))")
_DOMAIN_IN_TEXT = re.compile(r"(?i)(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+(?:co\.uk|org\.uk|london|uk|com|net|co))\b")


def _dom_in(domain: str | None, suffixes) -> bool:
    d = (domain or "").lower()
    return any(d == x or d.endswith("." + x) for x in suffixes)


def _addr_dom(value: str) -> str:
    return parseaddr(value or "")[1].lower().rpartition("@")[2]


_OUR_ECHO = re.compile(r"(?i)constfix|sales@|020\s?3290\s?8568|repairs and maintenance contractor")


def _before_our_echo(text: str) -> str:
    """The part of an automated mail before it starts repeating our own form details back (our name, address, phone
    or pitch). Everything after that point is our text, not theirs."""
    m = _OUR_ECHO.search(text or "")
    return (text or "")[:m.start()] if m else (text or "")


REPLY_PREFIX = re.compile(r"(?i)^\s*(?:re|aw|sv|antw|fw|fwd)\s*:")
# ENH-C 17 Dec (live 15 Dec: Defoe Lettings 'Valuation confirmed - Wednesday 16 December at 17:00 ... Your valuation is
# booked', read as a person's reply: firm 'replied', a lead alert): a site's confirmation of a booking its form made.
# Never a lead (not counted, firm unchanged), but Ray is told once: ConstFix never books, he may want to cancel it.
BOOKING = re.compile(
    r"(?i)\b(?:valuation|viewing|appointment|consultation|survey|inspection|call ?back|meeting|visit)\s+(?:is\s+|has\s+"
    r"been\s+)?(?:now\s+)?(?:confirmed|booked|scheduled|arranged|reserved)\b|\b(?:booking|appointment)\s+"
    r"(?:confirmation|confirmed|reference)\b|\byour\s+(?:valuation|viewing|appointment|consultation|call|survey|visit|"
    r"booking)\s+(?:is|has\s+been)\s+(?:booked|confirmed|scheduled|arranged)\b|\bcalendar\s+invite\b|"
    r"\badd\s+(?:it\s+|this\s+)?to\s+your\s+(?:calendar|diary)\b")


CALENDAR = re.compile(r"(?i)\bcalendar\s+invit\w*|\badd\s+(?:it\s+|this\s+)?to\s+your\s+(?:calendar|diary)\b|"
                      r"\b(?:reschedule|cancel)\s+(?:your\s+)?(?:booking|appointment|valuation|viewing)\b")


def booking_confirmation(subject: str, full: str) -> bool:
    """A system's 'your valuation / viewing / appointment is booked' (subject or the first lines), never a 'Re:'."""
    return not REPLY_PREFIX.match(subject or "") and bool(BOOKING.search(f"{subject or ''}\n{(full or '')[:800]}"))
# BLOCKB 16 Dec (live 14:17 UTC: Yasmeen Residential's 'WPForms' notification and AJ Estate Agent's 'The message was
# sent successfully.' - copies of the form WE filled in - were read as 'stop', the firms marked DNC and suppressed):
# a site's copy of our form submission, never a person's reply.
FORM_COPY = re.compile(r"(?i)\bwpforms\b|\b(?:message|enquiry|inquiry|form|submission|request)\s+(?:was|has been)\s+"
                       r"(?:sent|submitted)\b|\bsent successfully\b|\bnew (?:form )?(?:entry|submission)\b")


def form_marker(subject: str, full: str) -> bool:
    """Form-system wording in the subject or the first lines ('The message was sent successfully.', a WPForms
    notification, 'New form entry') of a mail that is not a 'Re:' / 'Fw:'. A SIGN only - never enough on its own to
    overrule a stop (form_copy); source_score uses it to count automatic mail."""
    return not REPLY_PREFIX.match(subject or "") and bool(FORM_COPY.search(f"{subject or ''}\n{(full or '')[:600]}"))


def their_stop_words(subject: str, full: str) -> bool:
    """Stop / remove / unsubscribe / complaint words anywhere OUTSIDE our own opt-out sentence: their words."""
    rest = OUR_OPT_OUT.sub(" ", f"{subject or ''}\n{full or ''}")
    return bool(STOP_RE.search(rest) or COMPLAINT_RE.search(rest) or COMPLAINT_CS.search(rest))


def form_copy(subject: str, full: str) -> bool:
    """A site's copy of the form we filled in - ONLY when all hold (review B1, 16 Dec: a real opt-out written as a
    fresh email must never be read as one): not a 'Re:' / 'Fw:'; form-system wording (form_marker); our own message
    quoted in it ('ConstFix' with our opt-out sentence or our 'repairs and maintenance contractor' line); and no
    stop / remove / unsubscribe / complaint word anywhere outside our own opt-out sentence - such a word is a real
    stop and always wins."""
    low = (full or "").lower()
    ours = "constfix" in low and (bool(OUR_OPT_OUT.search(full or "")) or "repairs and maintenance contractor" in low)
    return form_marker(subject, full) and ours and not their_stop_words(subject, full)


def automated_kind(msg, from_addr: str, subject: str, full: str, clean: str) -> tuple[str | None, str]:
    """('autoack' | 'newsletter' | 'ooo' | None, why). None = a person wrote it (classify as a real reply)."""
    h = lambda k: str(msg.get(k, "") or "")  # noqa: E731
    auto_sub = h("Auto-Submitted").strip().lower()
    prec = h("Precedence").strip().lower()
    auto_hdr = (auto_sub not in ("", "no") or bool(msg.get("X-Autoreply")) or bool(msg.get("X-Autorespond"))
                or prec in ("auto_reply", "bulk", "junk", "list"))
    list_hdr = bool(msg.get("List-Unsubscribe") or msg.get("List-Id")) or prec in ("bulk", "list")
    noreply = bool(NOREPLY_RE.match(from_addr or ""))
    senders = {_addr_dom(from_addr), _addr_dom(h("Sender")), _addr_dom(h("Return-Path"))}
    crm = any(_dom_in(d, CRM_DOMAINS) for d in senders if d)
    sys_hdr = any(SYSTEM_HEADERS.match(k) for k in msg.keys()) or bool(SYSTEM_MAILER.search(h("X-Mailer")))
    text = f"{subject}\n{full}"
    ack_subj = bool(ACK_SUBJ.search(subject or ""))
    auto_body = bool(AUTO_BODY.search(full or ""))
    weak = sum(1 for rx in ACK_BODY if rx.search(full or ""))
    quoted_ours = "constfix" in (full or "").lower() and "repairs and maintenance contractor" in (full or "").lower()
    mkt = sum(1 for rx in MKT_BODY if rx.search(full or ""))
    score = 2 * crm + 2 * sys_hdr + 2 * ack_subj + 3 * auto_body + bool(msg.get("X-Auto-Response-Suppress")) \
        + quoted_ours + min(weak, 3)
    ask_text = clean or ""
    if quoted_ours and not re.match(r"(?i)\s*(?:re|aw|sv|antw|fw|fwd)\s*:", subject or ""):
        # INV2, 15 Dec live: a form system echoing our own submission back (my-webform 'Submission Confirmation':
        # "| Message: | ... SafeContractor and CHAS accredited ...") was read as a person asking about our
        # accreditation ('certs'): firm marked 'replied', Ray alerted. Our own words can't be their question, so
        # only the text before the echo of our details counts as theirs.
        ask_text = _before_our_echo(ask_text)
    human = bool(HUMAN_ASK.search(ask_text)) and not auto_body
    if approved_us(clean):
        return None, "approval statement"                      # even from a portal: Ray must know
    if form_copy(subject, full):
        return "autoack", "a copy of the form we filled in"     # never their stop / question (BLOCKB 16 Dec)
    if booking_confirmation(subject, full) and not their_stop_words(subject, clean) and not HUMAN_ASK.search(
            _before_our_echo(clean or "")) and (crm or sys_hdr or auto_hdr or noreply or list_hdr or quoted_ours
                                                or bool(CALENDAR.search(full or ""))):
        return "autoack", BOOKING_WHY                           # ENH-C: a system's, never a person's; Ray told once
    if re.match(r"(?i)\s*(?:out of (?:the )?office|ooo\b)", subject or "") or (
            (auto_hdr or OOO_SUBJ.match(subject or "")) and OOO_RE.search(text)):
        return "ooo", "out of office"                   # 'Automatic reply:' alone is not enough: check the words
    if OOO_SUBJ.match(subject or ""):
        auto_hdr = True                                 # 'Automatic reply: ...' without leave wording = an ack
    ack_like = ack_subj or auto_body or weak >= 2
    if auto_hdr:
        return ("newsletter", "bulk mail") if (list_hdr and mkt and not ack_like) else ("autoack", "auto-submitted")
    if noreply:
        reply_to = parseaddr(h("Reply-To"))[1].lower()
        if human and reply_to and not NOREPLY_RE.match(reply_to):
            return None, "person via a no-reply relay"
        return ("newsletter", "no-reply marketing") if (mkt >= 2 and not ack_like) else ("autoack", "no-reply sender")
    if list_hdr:
        if score >= 2 or ack_like:
            return "autoack", "list mail acknowledging the form"
        return (None, "person on a list server") if human else ("newsletter", "mailing list")
    if score >= 3 and not human and not their_stop_words(subject, ask_text):
        # review B1 (16 Dec): stop / remove / complaint words in THEIR part (outside our echoed message and our own
        # opt-out sentence) make it a person's answer, however much it looks like an acknowledgement
        return "autoack", f"acknowledgement (score {score})"
    if mkt >= 3 and not human and not re.match(r"(?i)\s*re\s*:", subject or "") and not STOP_RE.search(clean[:300]):
        return "newsletter", "marketing"
    return None, "person"


# ------------------------------------------------------------------ matching form replies from CRMs
_RECENT: dict = {}


def _recent_firms(ctx, days: int = 90) -> list[tuple[int, str, str | None]]:
    """(firm_id, normalised name, domain) for firms we've really contacted lately; cached for 5 minutes."""
    key = id(ctx.db)
    hit = _RECENT.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    kinds = ",".join(f"'{k}'" for k in OUR_KINDS)
    rows = ctx.db.all(f"SELECT DISTINCT f.id, f.name, f.domain FROM firms f JOIN messages m ON m.firm_id=f.id "
                      f"WHERE m.status IN ('sent','sent_unconfirmed') AND m.kind IN ({kinds}) AND m.sent_at>=datetime('now', ?)",
                      (f"-{days} days",))
    out = []
    for r in rows:
        n = _norm_name(r["name"])
        if len(n) >= 6 and (" " in n or len(n) >= 8):          # short one-word names match too much
            out.append((r["id"], n, r["domain"]))
    _RECENT[key] = (time.time(), out)
    return out


SIBLING_MIN_LABEL = 5          # 'brinpat' yes; 'abc' / 'home' style labels are too common to match on


def _sibling_firm(ctx, domain: str | None, days: int = 90) -> int | None:
    """ENH-C 17 Dec (live 16 Dec: Brinpat said 'not interested' from brinpat.co.uk; the bot had written to brinpat.com,
    so the answer matched nothing and was left alone as Ray's own mail): the ONE firm we really contacted lately whose
    domain has the same name with another ending (.com / .co.uk / .london / .uk ...). Freemail, CRMs, our own domain,
    short names and two or more candidates -> None."""
    from leadbot.finder.store import main_label, registrable
    d = (domain or "").lower().strip(".")
    if not d or "." not in d or d in FREEMAIL or _dom_in(d, CRM_DOMAINS) or d.endswith("constfix.co.uk"):
        return None
    label = main_label(d)
    if len(label) < SIBLING_MIN_LABEL:
        return None
    kinds = ",".join(f"'{k}'" for k in OUR_KINDS)
    rows = ctx.db.all(f"SELECT DISTINCT f.id, f.domain FROM firms f JOIN messages m ON m.firm_id=f.id WHERE f.domain "
                      f"LIKE ? AND m.status IN ('sent','sent_unconfirmed') AND m.kind IN ({kinds}) AND "
                      "m.sent_at>=datetime('now', ?)", (f"%{label}.%", f"-{days} days"))
    hits = {r["id"] for r in rows if r["domain"] and main_label(r["domain"]) == label
            and registrable(r["domain"]) != registrable(d)}
    return hits.pop() if len(hits) == 1 else None


def siblings(a: str | None, b: str | None) -> bool:
    """Two different domains with the same name ('brinpat.com' / 'brinpat.co.uk')."""
    from leadbot.finder.store import main_label, registrable
    if not a or not b or "." not in a or "." not in b:
        return False
    la = main_label(a)
    return len(la) >= SIBLING_MIN_LABEL and la == main_label(b) and registrable(a) != registrable(b)


def _norm_name(name: str | None) -> str:
    n = re.sub(r"(?i)\b(?:limited|ltd|llp|plc|cic|the)\b\.?", " ", name or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", n).split())


def _last_sent(ctx, firm_id: int) -> dict | None:
    kinds = ",".join(f"'{k}'" for k in OUR_KINDS)
    r = ctx.db.one(f"SELECT * FROM messages WHERE firm_id=? AND status IN ('sent','sent_unconfirmed') AND kind IN ({kinds}) "
                   "ORDER BY sent_at DESC LIMIT 1", (firm_id,))
    return dict(r) if r else None


def match_form_reply(ctx, msg, from_addr: str, full: str) -> tuple[dict | None, str]:
    """For mail that didn't match by thread / address / domain (e.g. sent by a CRM): find the firm we sent a form to.
    Order: a form token, Reply-To domain, firm domains in the text, the sender's display name, the firm's name in
    an automated mail or one that quotes our form back. Ambiguous -> no match."""
    db = ctx.db
    tok = re.search(r"\b(CF[0-9A-F]{10})\b", full or "")
    if tok:
        r = db.one("SELECT firm_id FROM messages WHERE body LIKE ? AND status IN ('sent','sent_unconfirmed') "
                   "ORDER BY id DESC LIMIT 1",
                   (f"%{tok.group(1)}%",))
        if r:
            return _last_sent(ctx, r["firm_id"]), "form token"
    doms = []
    for addr in (str(msg.get("Reply-To", "") or "").split(",")):
        d = norm_domain(parseaddr(addr)[1]) if "@" in addr else None
        if d and d not in FREEMAIL and not _dom_in(d, CRM_DOMAINS):
            doms.append(d)
    low_full = (full or "").lower()
    automated = bool(NOREPLY_RE.match(from_addr or "") or _dom_in(_addr_dom(from_addr), CRM_DOMAINS)
                     or str(msg.get("Auto-Submitted", "no")).lower() not in ("", "no") or msg.get("List-Unsubscribe"))
    ours_quoted = "constfix" in low_full and "repairs and maintenance contractor" in low_full
    if automated or ours_quoted:      # Ray's own mail that merely mentions a firm's website is never claimed
        text_doms = [norm_domain(m.group(1)) for m in _DOMAIN_IN_TEXT.finditer((full or "")[:20000])]
        doms += [d for d in text_doms if d and d not in FREEMAIL and not _dom_in(d, CRM_DOMAINS)
                 and not d.endswith("constfix.co.uk")]
    for d in dict.fromkeys(doms):
        r = db.one("SELECT id FROM firms WHERE domain=?", (d,))
        if r:
            m = _last_sent(ctx, r["id"])
            if m:
                return m, f"domain {d}"
    sib = _sibling_firm(ctx, _addr_dom(from_addr))
    if sib:
        m = _last_sent(ctx, sib)
        if m:
            return m, "sibling domain"
    firms = _recent_firms(ctx)
    display = _norm_name(re.split(r"(?i)\s+(?:via|from|\(|-|\|)\s*", parseaddr(str(msg.get("From", "")))[0])[0])
    if display:
        hits = {fid for fid, n, _ in firms if n == display}
        if len(hits) == 1:
            return _last_sent(ctx, hits.pop()), "display name"
    low = " " + _norm_name(full or "") + " "
    if automated or ours_quoted:
        hits = {}
        for fid, n, _ in firms:
            if f" {n} " in low:
                hits[fid] = max(hits.get(fid, 0), len(n))
        if hits:
            best = max(hits.values())
            top = [f for f, ln in hits.items() if ln == best]
            if len(top) == 1:
                return _last_sent(ctx, top[0]), "firm name in the text"
    return None, ""


# ------------------------------------------------------------------ matching to our messages
def _ids(text: str) -> list[str]:
    return re.findall(r"<[^<>\s]+>", text or "")


def _msg_by_ids(ctx, ids: list[str]) -> dict | None:
    if not ids:
        return None
    r = ctx.db.one(f"SELECT * FROM messages WHERE message_id_header IN ({','.join('?' * len(ids))}) "
                   "ORDER BY id DESC LIMIT 1", ids)
    return dict(r) if r else None


def _match(ctx, hdr, from_addr: str) -> dict | None:
    m = _msg_by_ids(ctx, _ids(f"{hdr.get('In-Reply-To', '')} {hdr.get('References', '')}"))
    if m:
        return m
    kinds = ",".join(f"'{k}'" for k in OUR_KINDS)    # really sent only: a dry run never acts on Ray's real mail
    r = ctx.db.one(f"SELECT m.* FROM messages m JOIN contacts c ON c.id=m.contact_id WHERE lower(c.email)=? "
                   f"AND m.status IN ('sent','sent_unconfirmed') AND m.kind IN ({kinds}) ORDER BY m.sent_at DESC LIMIT 1", (from_addr,))
    dom = norm_domain(from_addr)
    if r is None and dom and dom not in FREEMAIL:
        r = ctx.db.one(f"SELECT m.* FROM messages m JOIN firms f ON f.id=m.firm_id WHERE f.domain=? "
                       f"AND m.status IN ('sent','sent_unconfirmed') AND m.kind IN ({kinds}) ORDER BY m.sent_at DESC LIMIT 1", (dom,))
    return dict(r) if r else None


# ------------------------------------------------------------------ polling
def poll_replies(ctx) -> dict:
    out = {"new": 0, "bounce": 0, "ooo": 0, "autoack": 0, "newsletter": 0, "stop": 0, "complaint": 0, "declined": 0,
           "lead": 0, "drafts": 0, "errors": 0}
    for mb in all_mailboxes(ctx):
        try:
            _poll_mailbox(ctx, mb, out)
        except Exception as e:
            out["errors"] += 1
            ctx.db.log_event("imap_error", source=mb.address, data={"error": type(e).__name__})
            alert_once(ctx, f"imap:{mb.address}", f"Email: could not read {mb.address} ({type(e).__name__}).")
    try:
        out["relinked"] = relink_form_replies(ctx)
    except Exception as e:
        ctx.db.log_event("relink_error", source="replies", data={"error": type(e).__name__})
    try:                    # BLOCKB 16 Dec: stops that were a site's copy of our form (once per reply; marks only)
        clear_misclassified_form_copies(ctx)
    except Exception as e:
        ctx.db.log_event("stop_clear_error", source="replies", data={"error": type(e).__name__})
    if not ctx.paused:
        _send_pending_apologies(ctx)
    return out


def _poll_mailbox(ctx, mb, out: dict) -> None:
    M = imap_open(mb)
    try:
        _poll_inbox(ctx, mb, M, out)
        try:
            _scan_junk(ctx, mb, M, out)
        except Exception as e:          # Spam is a second look: never let it stop the inbox
            ctx.db.log_event("junk_scan_error", source=mb.address, data={"error": type(e).__name__})
    finally:
        imap_close(M)


def _poll_inbox(ctx, mb, M, out: dict) -> None:
    key = f"imap_uid:{mb.address}"
    _, data = M.status("INBOX", "(UIDNEXT UIDVALIDITY)")
    s = data[0].decode() if isinstance(data[0], bytes) else str(data[0])
    uidnext, validity = int(re.search(r"UIDNEXT (\d+)", s)[1]), re.search(r"UIDVALIDITY (\d+)", s)[1]
    saved = json.loads(ctx.db.kv_get(key) or "{}")
    if saved.get("v") != validity:       # first look (or mailbox rebuilt): start from now, never the backlog
        ctx.db.kv_set(key, json.dumps({"v": validity, "last": uidnext - 1}))
        return
    last = int(saved["last"])
    if uidnext - 1 <= last:
        return
    typ, _ = M.select("INBOX", readonly=True)
    if typ != "OK":
        raise RuntimeError("cannot open INBOX")
    for uid in sorted(u for u in imap_search(M, "UID", f"{last + 1}:*") if u > last):
        try:
            _process(ctx, mb, M, uid, out)
        except Exception as e:
            fkey = f"imap_fail:{mb.address}:{uid}"
            fails = int(ctx.db.kv_get(fkey) or 0) + 1
            ctx.db.kv_set(fkey, str(fails))
            ctx.db.log_event("reply_error", source=mb.address, data={"uid": uid, "error": type(e).__name__})
            if fails < 3:
                break             # retry this message next poll, in order
            alert_once(ctx, f"reply_skip:{mb.address}:{uid}",
                       f"Email: skipped one message in {mb.address} after 3 failed attempts; please check it.")
        ctx.db.kv_set(key, json.dumps({"v": validity, "last": uid}))


def _process(ctx, mb, M, uid: int, out: dict) -> None:
    raw_hdr = imap_fetch(M, uid, "BODY.PEEK[HEADER]")
    if not raw_hdr:
        return
    hdr = email.message_from_bytes(raw_hdr, policy=policy.default)
    from_addr = parseaddr(str(hdr.get("From", "")))[1].lower()
    rfc_id = str(hdr.get("Message-ID", "")).strip() or f"<uid{uid}.{mb.address}>"
    if ctx.db.one("SELECT 1 FROM replies WHERE rfc_message_id=?", (rfc_id,)):
        return
    if from_addr in {m.address.lower() for m in all_mailboxes(ctx)}:
        _copy_as_us(ctx, mb, M, uid, rfc_id, hdr, from_addr, out)
        return
    from leadbot.bounces import is_ndr
    strong = hdr.get_content_type() == "multipart/report" or bool(
        re.match(r"(?:mailer-?daemon|postmaster|mail-?daemon|microsoftexchange[0-9a-f]{20,})@", from_addr))
    bounce = strong or is_ndr(hdr, from_addr)
    orig = None if bounce else _match(ctx, hdr, from_addr)
    msg = None
    if not bounce and not orig:
        # Maybe a reply / acknowledgement to one of our forms sent by the firm's CRM (read-only, nothing marked).
        msg = email.message_from_bytes(imap_fetch(M, uid, "BODY.PEEK[]") or raw_hdr, policy=policy.default)
        orig, how = match_form_reply(ctx, msg, from_addr, body_text(msg))
        if orig:
            ctx.db.log_event("reply_matched", orig.get("firm_id"), "reply", {"how": how, "from": from_addr})
    if mb.kind == "sales" and not bounce and not orig:
        return                                  # Ray's own mail: never touched
    if msg is None:
        msg = email.message_from_bytes(imap_fetch(M, uid, "BODY.PEEK[]") or raw_hdr, policy=policy.default)
    out["new"] += 1
    if bounce:
        if _on_bounce(ctx, mb, uid, rfc_id, msg, from_addr, out) != "ignored" or strong:
            return
        orig = _match(ctx, hdr, from_addr)      # only the subject looked like a notice: treat it as mail
        if not orig:
            orig, _how = match_form_reply(ctx, msg, from_addr, body_text(msg))
        if mb.kind == "sales" and not orig:
            return
    _on_reply(ctx, mb, uid, rfc_id, msg, from_addr, orig, out)


def _copy_as_us(ctx, mb, M, uid, rfc_id, hdr, from_addr, out) -> None:
    """Mail in the inbox 'From' our own address that we didn't send: many WordPress forms send the visitor's copy
    'from' the visitor's own address. Such a copy proves the form arrived, so it confirms the form (proof 'email');
    it is never a reply, never alerted, never counted (INV2, 15 Dec). Our own sends are skipped by Message-ID."""
    subject = str(hdr.get("Subject", "") or "")
    if ctx.db.one("SELECT 1 FROM messages WHERE message_id_header=?", (rfc_id,)):
        return                                             # one of the bot's own emails (sent to ourselves)
    raw = imap_fetch(M, uid, "BODY.PEEK[]")
    if not raw:
        return
    msg = email.message_from_bytes(raw, policy=policy.default)
    full = body_text(msg)
    if not (ACK_SUBJ.search(subject) or re.search(r"\b(CF[0-9A-F]{10})\b", full or "")
            or ("constfix" in full.lower() and "repairs and maintenance contractor" in full.lower())):
        return
    orig, how = match_form_reply(ctx, msg, from_addr, full)
    if not orig or orig.get("channel") != "form":
        return
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (orig.get("firm_id"),))
    if confirm_form_by_email(ctx, firm, orig, from_addr, subject, "copy sent as us") is None:
        return
    _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, subject, f"[form copy sent as us; {how}]", "autoack",
                  handled=1)
    out["autoack"] = out.get("autoack", 0) + 1
    ctx.db.log_event("form_copy_as_us", orig.get("firm_id"), "reply", {"how": how})


def relink_form_replies(ctx, days: int = 7) -> int:
    """Replies already stored that prove a form arrived but whose form isn't marked 'email' yet (e.g. a firm that
    answered a form before form proof existed: stayzenpm.co.uk, 15 Dec 16:05). Any reply/ack/out-of-office from the
    firm within 72 h after the form counts. Idempotent; cheap; runs after every poll."""
    n = 0
    rows = ctx.db.all(
        "SELECT r.id, r.firm_id, r.from_addr, r.subject, r.category, r.received_at, om.channel AS ochan, f.domain "
        "FROM replies r JOIN firms f ON f.id=r.firm_id LEFT JOIN messages om ON om.id=r.message_id "
        "WHERE r.category NOT IN ('bounce','newsletter') AND r.received_at >= ?",
        (utc_str(now_uk(ctx) - timedelta(days=int(days))),))
    for r in rows:
        dom = norm_domain(r["from_addr"] or "") or ""
        if dom != (r["domain"] or "") and r["ochan"] != "form":
            continue
        m = ctx.db.one("SELECT id, proof_net FROM messages WHERE firm_id=? AND channel='form' AND status='sent' "
                       "AND sent_at <= ? AND sent_at >= datetime(?, '-72 hours') AND COALESCE(proof_level,'')!='email' "
                       "ORDER BY sent_at DESC LIMIT 1", (r["firm_id"], r["received_at"], r["received_at"]))
        if not m:
            continue
        subj = re.sub(r"['\s]+", " ", r["subject"] or "").strip()[:60]
        net = (f"email: {dom or 'their system'} '{subj}'; " + (m["proof_net"] or ""))[:200]
        ctx.db.execute("UPDATE messages SET proof_level='email', proof_net=? WHERE id=?", (net, m["id"]))
        ctx.db.log_event("form_confirmed_email", r["firm_id"], "reply",
                         {"message_id": m["id"], "by": f"relink:{r['category']}", "from_domain": dom})
        n += 1
    return n


def _scan_junk(ctx, mb, M, out: dict) -> None:
    """Replies and form acknowledgements that the mail provider put in Spam/Junk (INV2, 15 Dec: the bot only read
    INBOX, so an ack or a real reply in Spam was invisible). Read-only: nothing is moved, marked or deleted. Only
    mail that matches a firm we contacted is handled (Ray's own spam is never touched); a person's reply found there
    is alerted to Ray with a 'check Spam' note."""
    folder = find_folder(M, "\\Junk", None)
    if not folder:
        return
    typ, _ = M.select(f'"{folder}"', readonly=True)
    if typ != "OK":
        return
    key = f"imap_junk:{mb.address}"
    _, data = M.status(f'"{folder}"', "(UIDNEXT UIDVALIDITY)")
    st = data[0].decode() if data and isinstance(data[0], bytes) else str((data or [""])[0])
    nxt, val = re.search(r"UIDNEXT (\d+)", st), re.search(r"UIDVALIDITY (\d+)", st)
    if not nxt:
        return
    uidnext, validity = int(nxt[1]), (val[1] if val else "")
    saved = json.loads(ctx.db.kv_get(key) or "{}")
    last = int(saved["last"]) if saved.get("v") == validity else max(0, uidnext - 1 - JUNK_MAX)  # first look: newest
    typ, _ = M.select(f'"{folder}"', readonly=True)
    if typ != "OK":
        return
    own = {m.address.lower() for m in all_mailboxes(ctx)}
    for uid in sorted(u for u in imap_search(M, "UID", f"{last + 1}:*") if u > last)[:JUNK_MAX]:
        ctx.db.kv_set(key, json.dumps({"v": validity, "last": uid}))     # a bad message is never retried forever
        raw_hdr = imap_fetch(M, uid, "BODY.PEEK[HEADER]")
        if not raw_hdr:
            continue
        hdr = email.message_from_bytes(raw_hdr, policy=policy.default)
        rfc_id = str(hdr.get("Message-ID", "")).strip() or f"<junk{uid}.{mb.address}>"
        if ctx.db.one("SELECT 1 FROM replies WHERE rfc_message_id=?", (rfc_id,)):
            continue
        from_addr = parseaddr(str(hdr.get("From", "")))[1].lower()
        if not from_addr or from_addr in own:
            continue
        from leadbot.bounces import is_ndr
        if hdr.get_content_type() == "multipart/report" or is_ndr(hdr, from_addr):
            continue                                     # bounces are handled from INBOX only
        orig = _match(ctx, hdr, from_addr)
        msg = email.message_from_bytes(imap_fetch(M, uid, "BODY.PEEK[]") or raw_hdr, policy=policy.default)
        how = "thread / address / domain"
        if not orig:
            orig, how = match_form_reply(ctx, msg, from_addr, body_text(msg))
        if not orig:
            continue                                     # not about a firm we contacted: not ours to look at
        out["spam"] = out.get("spam", 0) + 1
        out["new"] += 1
        ctx.db.log_event("reply_in_spam", orig.get("firm_id"), "reply",
                         {"from": from_addr, "how": how, "mailbox": mb.address})
        _on_reply(ctx, mb, uid, rfc_id, msg, from_addr, orig, out)
        r = ctx.db.one("SELECT category FROM replies WHERE rfc_message_id=?", (rfc_id,))
        if r and r["category"] not in ("autoack", "newsletter", "ooo"):
            alert_once(ctx, f"spam_reply:{rfc_id}", f"📥 The reply from {from_addr} was in {mb.address}'s Spam folder. "
                                                     "Please open it there and mark it 'Not spam'.")


JUNK_MAX = 300           # Spam messages looked at per poll (headers only, unless they match a firm we contacted)


def _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, subject, snippet, category, return_date_=None,
                  handled=0, firm_id=None) -> int:
    rid = ctx.db.insert(
        "INSERT INTO replies(firm_id, message_id, mailbox, imap_uid, rfc_message_id, from_addr, subject, snippet, "
        "category, return_date, handled, received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (firm_id or (orig or {}).get("firm_id"), (orig or {}).get("id"), mb.address, str(uid), rfc_id, from_addr,
         subject[:300], (snippet or "")[:500], category, return_date_, handled, utc_str(now_uk(ctx))))
    try:                                   # BLOCKB P3: the classified answer as an outcome (lead_outcomes, never text)
        from leadbot.lead_outcomes import from_reply
        from_reply(ctx.db, rid)
    except Exception:                      # noqa: BLE001 - an outcome row never stops reply handling
        pass
    return rid


def _on_bounce(ctx, mb, uid, rfc_id, msg, from_addr, out) -> str:
    """Delivery notices: parsed and acted on in leadbot.bounces (the bot's own -> dead address, suppression, form
    channel, mailbox health; Ray's own -> his dead-address list, never counted). Returns 'bot', 'ray' or 'ignored'."""
    from leadbot.bounces import handle
    return handle(ctx, mb, uid, rfc_id, msg, from_addr, out)


def _on_reply(ctx, mb, uid, rfc_id, msg, from_addr, orig, out) -> None:
    subject = str(msg.get("Subject", ""))
    clean = strip_quoted(body_text(msg))
    firm_id = (orig or {}).get("firm_id")
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,)) if firm_id else None
    kind, why = automated_kind(msg, from_addr, subject, body_text(msg), clean)
    if kind != "newsletter":
        confirm_form_by_email(ctx, firm, orig, from_addr, subject, kind or "reply")
    if kind == "ooo":
        _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, subject, clean, "ooo", return_date(clean, today(ctx)), 1)
        out["ooo"] += 1
        return
    if kind in ("autoack", "newsletter"):     # stored for the record; no alert, no count, firm status unchanged
        _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, subject, f"[{why}] {clean}", kind, handled=1)
        out[kind] = out.get(kind, 0) + 1
        if why == BOOKING_WHY:                # ENH-C: a booking our form made by mistake - Ray may want to cancel
            who = firm["name"] if firm else (_addr_dom(from_addr) or from_addr)
            alert_once(ctx, f"booking_made:{firm_id or _addr_dom(from_addr)}:{rfc_id}",
                       f"Check: {who} sent a booking confirmation ('{subject[:90]}') for something our contact form "
                       "set up. ConstFix never books valuations or viewings - you may want to cancel it.", kind="reply")
        return
    cat, summary, first = classify(ctx, subject, clean)
    first = first or _display_first(msg, firm["name"] if firm else None)
    rid = _insert_reply(ctx, mb, uid, rfc_id, orig, from_addr, subject, clean, cat)
    counted = (orig or {}).get("mailbox") if (orig or {}).get("channel") == "email" else None
    counted = counted or (mb.address if mb.kind == "outreach" else None)
    if counted:
        bump(ctx, counted, "replies")
    refs = f"{msg.get('References', '')} {rfc_id}".strip()
    who = f"{firm['name'] if firm else from_addr}"
    if cat in ("stop", "complaint"):
        _dnc(ctx, firm_id, [from_addr], "asked us to stop" if cat == "stop" else "complained")
        if cat == "stop":
            out["stop"] += 1
            if counted:
                bump(ctx, counted, "optouts")
            ctx.db.kv_set(f"apology_ctx:{rid}", json.dumps({"first": first, "refs": refs}))
            ctx.db.log_event("opt_out", firm_id, "reply", {"from": from_addr})
            return                    # apology goes out from _send_pending_apologies (not while paused)
        out["complaint"] += 1
        if _last_touch_was_form(ctx, firm_id, firm):
            try:
                from leadbot.forms import on_complaint
                on_complaint(ctx, firm_id)
            except ImportError:
                pass
            except Exception as e:
                ctx.db.log_event("forms_on_complaint_error", firm_id, data={"error": type(e).__name__})
        elif counted:
            record_complaint(ctx, counted)
        ctx.db.queue_for_ray("complaint", f"Complaint from {who}", summary, firm_id=firm_id)
        ctx.notifier.alert(f"Complaint from {who} <{from_addr}>: {summary}\nAdded to do-not-contact. "
                           "No reply sent; please handle it yourself.", kind="complaint")
        ctx.db.execute("UPDATE replies SET handled=1, alerted_at=? WHERE id=?", (utc_str(now_uk(ctx)), rid))
        return
    if cat == "declined":
        # ENH-C 17 Dec: a polite no -> firm-wide do-not-contact in every lane (domain + company name: forms, email and
        # the AI-call consent list), never counted as the mailbox's opt-out, no apology, no draft; one line to Ray.
        _dnc(ctx, firm_id, [from_addr], DECLINED_REASON)
        out["declined"] = out.get("declined", 0) + 1
        ctx.db.log_event("declined", firm_id, "reply", {"domain": norm_domain(from_addr) or ""})
        ctx.db.execute("UPDATE replies SET handled=1, alerted_at=? WHERE id=?", (utc_str(now_uk(ctx)), rid))
        ctx.notifier.alert(f"Declined: {who} - {summary}\nAdded to do-not-contact (forms, email and AI calls). "
                           "No reply sent.", kind="reply")
        return
    if cat == "approved" and firm_id:
        cross_off_approved(ctx, firm_id, "they approved us (reply)")
    out["lead"] += 1
    try:
        from leadbot.warm import on_reply
        on_reply(ctx, rid, clean)
    except Exception as e:          # never block reply handling
        ctx.db.log_event("warm_on_reply_error", firm_id, data={"error": type(e).__name__})
    tpl = pick_template(cat, clean)
    draft = _make_draft(ctx, firm_id, from_addr, subject, rfc_id, refs, first, tpl) \
        if firm_id and REPLIES_TO_LEADS else None
    if draft:
        out["drafts"] += 1
    if firm_id:
        ctx.db.execute("UPDATE firms SET status='replied', updated_at=datetime('now') WHERE id=? AND status NOT IN ('dnc','approved')",
                       (firm_id,))
    person = f"{first} " if first else ""
    note = f"Draft reply (template {tpl}) saved in sales@ Drafts." if draft else "No draft saved."
    buttons = ([[("Send draft", f"send_draft:{rid}"), ("Interested", f"outcome:{firm_id}:interested"),
                 ("Job", f"outcome:{firm_id}:job")]] if draft else
               [[("Interested", f"outcome:{firm_id}:interested"), ("Job", f"outcome:{firm_id}:job")]] if firm_id else None)
    if cat in POSITIVE and interested_alert_on(ctx):    # BOARD BACKLOG: the interested-reply alert
        text, buttons, quick = interested_alert(ctx, rid, cat, firm, from_addr, person, mb.address, orig, clean,
                                                summary, note if draft else "", buttons)
        ctx.notifier.alert(text, kind="reply", buttons=buttons, quick=quick)
    else:
        ctx.notifier.alert(f"{LABEL.get(cat, 'Reply')} from {who}: {person}<{from_addr}>\n{summary}\n{note}",
                           kind="reply", **({"buttons": buttons} if buttons else {}))
    ctx.db.execute("UPDATE replies SET alerted_at=?, draft_ref=? WHERE id=?",
                   (utc_str(now_uk(ctx)), str(draft) if draft else None, rid))
    try:            # IMP2c: documents + a suggested answer for Ray to forward himself (never sent to the lead)
        from .reply_kit import offer as _reply_kit
        _reply_kit(ctx, firm_id, cat, clean, who)
    except Exception as e:
        ctx.db.log_event("reply_kit_error", firm_id, data={"error": type(e).__name__})


# ---- the interested-reply alert (BOARD BACKLOG, 16 Dec): a person's interested / positive reply -> one Telegram alert
# to Ray at once with the firm, how we reached them (which form or which mailbox, when), a short snippet of their
# words and a one-tap "I've answered" (warm_done: the same record as the warm reminders' 'Answered already', so the
# 2-hour hot reminder stops). It replaces the plain reply alert for these categories (never a second message). The bot
# still never replies. Switch: limits contact_rules.interested_alert (false = the plain alert as before).
POSITIVE = ("interested", "job", "call", "price", "certs", "approved")     # = writer.POSITIVE_REPLY
SNIPPET_MAX = 280
ANSWERED_LABEL = "✅ I've answered"


def interested_alert_on(ctx) -> bool:
    try:
        return bool(ctx.limits.get("contact_rules", "interested_alert", default=True))
    except Exception:                      # noqa: BLE001
        return True


def snippet_of(text: str, limit: int = SNIPPET_MAX) -> str:
    """Their own words, one line, at most `limit` characters (cut at a word)."""
    s = re.sub(r"\s+", " ", text or "").strip()
    if len(s) <= limit:
        return s
    cut = s[: limit - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut[limit // 2:] else cut).rstrip(" ,.;:") + "…"


def _day(ts: str | None) -> str:
    t = (ts or "")[:10]
    try:
        d = date.fromisoformat(t)
    except ValueError:
        return ""
    return f"{d.day} {d.strftime('%b')}"


def how_we_reached(ctx, firm, orig) -> str:
    """'our contact form (https://…/contact), 16 Dec' / 'our email from sales@…, 16 Dec' - the message the reply
    answers, else the last one we sent the firm."""
    m = dict(orig) if orig and orig.get("channel") else None
    if m is None and firm is not None:
        m = _last_sent(ctx, firm["id"])
    if not m:
        return "nothing of ours on record (they wrote in)"
    when = _day(m.get("sent_at") or m.get("created_at"))
    when = f", {when}" if when else ""
    if m.get("channel") == "form":
        url = m.get("mailbox") or (firm["form_url"] if firm is not None and "form_url" in firm.keys() else None)
        return f"our contact form{f' ({url})' if url else ''}{when}"
    if m.get("channel") == "email":
        return f"our email from {m.get('mailbox') or 'sales@'}{when}"
    return f"our {m.get('channel') or 'message'}{when}"


def interested_alert(ctx, rid: int, cat: str, firm, from_addr: str, person: str, mailbox: str, orig, clean: str,
                     summary: str, note: str, buttons) -> tuple[str, list, list]:
    """(text, buttons, quick buttons for the chat line) of the interested-reply alert."""
    name = firm["name"] if firm is not None else from_addr
    dom = firm["domain"] if firm is not None else None
    snip = snippet_of(clean)
    lines = [f"🔥 {LABEL.get(cat, 'Reply')} from {name}" + (f" ({dom})" if dom else ""),
             f"From: {person}<{from_addr}> · to {mailbox}",
             f"We reached them by {how_we_reached(ctx, firm, orig)}",
             f"“{snip}”" if snip else "(no text)"]
    if summary and summary.strip() and summary.strip()[:60] not in snip:
        lines.append(summary.strip())
    lines.append("The bot never replies: answer from sales@, then tap “I've answered”.")
    if note:
        lines.append(note)
    answered = (ANSWERED_LABEL, f"warm_done:{rid}")
    return "\n".join(lines), [*(buttons or []), [answered]], [answered]


def confirm_form_by_email(ctx, firm, orig, from_addr: str, subject: str, kind: str) -> int | None:
    """Mail back from a firm within 72 h of a form we sent them (their auto-reply, an out-of-office from the inbox
    the form goes to, or a real reply) proves the form arrived: that form's proof_level becomes 'email' (the best
    level, agent 2, 15 Dec). From the firm's own domain, or mail already matched to a form (a CRM sending for them).
    -> the form message id, or None."""
    try:
        if firm is None:
            return None
        dom = norm_domain(from_addr) or ""
        if dom != (firm["domain"] or "") and (orig or {}).get("channel") != "form":
            return None
        since = utc_str(now_uk(ctx) - timedelta(hours=72))
        m = ctx.db.one("SELECT id, proof_net FROM messages WHERE firm_id=? AND channel='form' AND status='sent' "
                       "AND sent_at>=? AND COALESCE(proof_level,'')!='email' ORDER BY sent_at DESC LIMIT 1",
                       (firm["id"], since))
        if m is None:
            return None
        subj = re.sub(r"['\s]+", " ", subject or "").strip()[:60]
        net = (f"email: {dom or 'their system'} '{subj}'; " + (m["proof_net"] or ""))[:200]
        ctx.db.execute("UPDATE messages SET proof_level='email', proof_net=? WHERE id=?", (net, m["id"]))
        ctx.db.log_event("form_confirmed_email", firm["id"], "reply",
                         {"message_id": m["id"], "by": kind, "from_domain": dom})
        return m["id"]
    except Exception:          # evidence only: never let it stop reply handling
        return None


def cross_off_approved(ctx, firm_id: int, why: str) -> None:
    """Ray (15 Dec): once a firm approves us, no more cold emails or rotation forms. Work comes through Ray now."""
    f = ctx.db.one("SELECT name, domain FROM firms WHERE id=?", (firm_id,))
    reason = f"approved ConstFix as contractor ({why}): no cold outreach"
    if f and f["domain"] and f["domain"] not in FREEMAIL:
        ctx.db.suppress("domain", f["domain"], reason, "approved")
    if f and f["name"]:
        ctx.db.suppress("name", f["name"], reason, "approved")
    ctx.db.execute("UPDATE firms SET status='approved', updated_at=datetime('now') WHERE id=?", (firm_id,))
    ctx.db.log_event("approved", firm_id, "reply", {"why": why})


def _dnc(ctx, firm_id, emails: list[str], reason: str) -> None:
    f = None
    if firm_id:
        f = ctx.db.one("SELECT name, domain FROM firms WHERE id=?", (firm_id,))
        if f and f["domain"] and f["domain"] not in FREEMAIL:
            ctx.db.suppress("domain", f["domain"], reason, "reply")
        if f and f["name"]:
            ctx.db.suppress("name", f["name"], reason, "reply")
        ctx.db.execute("UPDATE firms SET status='dnc', updated_at=datetime('now') WHERE id=?", (firm_id,))
    for e in {e for e in emails if e}:
        ctx.db.suppress("email", e, reason, "reply")
        if not firm_id and norm_domain(e) not in FREEMAIL:
            ctx.db.suppress("domain", e, reason, "reply")
        elif firm_id and f and siblings(norm_domain(e), f["domain"]):
            ctx.db.suppress("domain", norm_domain(e), reason, "reply")     # ENH-C: their other domain too


DECLINED_REASON = "declined (own contractors / procurement only / not for them)"
CLEAR_REASON = "cleared: misclassified form copy"
CLEARED_KEY = "stop_cleared:"                     # stop_cleared:<reply id> = what was changed (json; for the undo)
# Review B1 (16 Dec): the clean-up never re-reads stored stops by rule - only the replies the lead checked by hand:
# reply id -> its firm id (live: #50 AJ Estate Agent 'The message was sent successfully.', #49 Yasmeen Residential
# WPForms notification). A row whose firm differs (another database) is never touched.
CLEAR_ALLOWLIST = {49: 4046, 50: 4019}


def clear_misclassified_form_copies(ctx, apply: bool = True) -> list[dict]:
    """BLOCKB 16 Dec: undo the stop recorded for a site's copy of OUR form - only for the replies in CLEAR_ALLOWLIST
    (checked by hand by the lead; review B1: never a general re-read of stored stops). Each must still be a stop /
    complaint of that firm with form-system wording, and its firm / sender must have no other stop or complaint.
    Nothing is deleted: the reply's category becomes 'autoack' (kept as a record), the suppression rows that stop
    wrote (source 'reply': the firm's domain / name and the sender address) get the mark cleared = CLEAR_REASON
    (db.is_suppressed and the gate skip marked rows; a later real suppression of the value is in force again), and
    the firm goes back from 'dnc' to 'contacted' / 'verified' - never while any other suppression (Telegram /stop,
    Ray's inbox, a forms complaint, the lists) names it. Once per reply (kv stop_cleared:<id>); event stop_cleared;
    undo_cleared() puts it all back. -> what was (or, with apply=False, would be) cleared."""
    db = ctx.db
    out: list[dict] = []
    if not CLEAR_ALLOWLIST:
        return out
    ids = ",".join(str(int(i)) for i in CLEAR_ALLOWLIST)
    stops = db.all(f"SELECT * FROM replies WHERE category IN ('stop','complaint') AND id IN ({ids}) ORDER BY id")
    for r in stops:
        if r["firm_id"] != CLEAR_ALLOWLIST.get(r["id"]) or db.kv_get(f"{CLEARED_KEY}{r['id']}"):
            continue
        if not form_marker(r["subject"] or "", r["snippet"] or ""):
            continue
        sender = (parseaddr(r["from_addr"] or "")[1] or r["from_addr"] or "").strip().lower()
        others = db.all("SELECT id, from_addr FROM replies WHERE category IN ('stop','complaint') AND id != ? AND "
                        "(firm_id = ? OR lower(from_addr) LIKE ?)", (r["id"], r["firm_id"], f"%{sender}%"))
        if others:
            continue                                   # they did ask us to stop as well: leave everything
        f = db.one("SELECT id, name, domain, status FROM firms WHERE id=?", (r["firm_id"],)) if r["firm_id"] else None
        values = [("email", sender)]
        if f:
            values += [("domain", norm_domain(f["domain"] or "") or (f["domain"] or "").lower()),
                       ("name", (f["name"] or "").strip().lower())]
        rows = [x for k, v in values if v for x in db.all(
            "SELECT id, kind, value FROM suppression WHERE kind=? AND value=? AND source='reply' AND cleared IS NULL",
            (k, v))]
        other_sup = [x for k, v in values if v for x in db.all(
            "SELECT id FROM suppression WHERE kind=? AND value=? AND COALESCE(source,'') != 'reply' AND cleared IS NULL",
            (k, v))]
        new_status = None
        if f and f["status"] == "dnc" and not other_sup:
            sent = db.one("SELECT 1 FROM messages WHERE firm_id=? AND status IN ('sent','sent_unconfirmed') LIMIT 1",
                          (f["id"],))
            new_status = "contacted" if sent else "verified"
        item = {"reply_id": r["id"], "firm_id": r["firm_id"], "firm": f["name"] if f else None,
                "category_was": r["category"], "from": r["from_addr"], "subject": (r["subject"] or "")[:80],
                "suppression": [f"{x['kind']}:{x['value']}" for x in rows], "suppression_ids": [x["id"] for x in rows],
                "status_was": f["status"] if f else None, "status_now": new_status or (f["status"] if f else None),
                "other_suppression": len(other_sup)}
        out.append(item)
        if not apply:
            continue
        mark = f"{CLEAR_REASON} (reply #{r['id']})"
        for x in rows:
            db.execute("UPDATE suppression SET cleared=? WHERE id=? AND cleared IS NULL", (mark, x["id"]))
        db.execute("UPDATE replies SET category='autoack', handled=1 WHERE id=?", (r["id"],))
        if new_status:
            db.execute("UPDATE firms SET status=?, updated_at=datetime('now') WHERE id=? AND status='dnc'",
                       (new_status, f["id"]))
        db.kv_set(f"{CLEARED_KEY}{r['id']}", json.dumps(item))
        db.log_event("stop_cleared", r["firm_id"], "reply", item)
    return out


def undo_cleared(ctx, reply_id: int) -> bool:
    """Put one clearing back exactly as it was (category, suppression in force, firm status)."""
    db = ctx.db
    raw = db.kv_get(f"{CLEARED_KEY}{reply_id}")
    if not raw or raw == "undone":
        return False
    item = json.loads(raw)
    for sid in item.get("suppression_ids") or []:
        db.execute("UPDATE suppression SET cleared=NULL WHERE id=?", (sid,))
    db.execute("UPDATE replies SET category=? WHERE id=?", (item["category_was"], reply_id))
    if item.get("firm_id") and item.get("status_was"):
        db.execute("UPDATE firms SET status=?, updated_at=datetime('now') WHERE id=?", (item["status_was"],
                                                                                         item["firm_id"]))
    db.kv_set(f"{CLEARED_KEY}{reply_id}", "undone")
    db.log_event("stop_clear_undone", item.get("firm_id"), "reply", {"reply_id": reply_id})
    return True


def _last_touch_was_form(ctx, firm_id, firm) -> bool:
    if not firm_id:
        return False
    r = ctx.db.one("SELECT channel FROM messages WHERE firm_id=? AND status IN ('sent','dry_run') AND kind IN "
                   "('first','followup','prospect') ORDER BY COALESCE(sent_at, created_at) DESC LIMIT 1", (firm_id,))
    if r:
        return r["channel"] == "form"
    h = ctx.db.one("SELECT channel FROM contact_history WHERE domain=? ORDER BY contacted_on DESC LIMIT 1",
                   (firm["domain"],)) if firm else None
    return bool(h and h["channel"] == "form")


# Ray, 15 Dec 17:28: "bot should never reply to our leads i have a ai for this soo remove from system".
# The bot still READS replies (cross-offs, do-not-contact, stats, alerts) but never writes, drafts or sends anything
# back to a lead: no apology emails, no reply drafts in sales@ Drafts, no 'Send draft' button, no warm follow-ups.
REPLIES_TO_LEADS = False


# ------------------------------------------------------------------ apology (template F), exactly one per firm
def _send_pending_apologies(ctx) -> None:
    if not REPLIES_TO_LEADS:              # never reply to leads; the stop is already applied (do-not-contact)
        ctx.db.execute("UPDATE replies SET handled=1 WHERE category='stop' AND handled=0")
        return
    for r in ctx.db.all("SELECT * FROM replies WHERE category='stop' AND handled=0 ORDER BY id"):
        mb = next((m for m in all_mailboxes(ctx) if m.address == r["mailbox"]), None)
        extra = json.loads(ctx.db.kv_get(f"apology_ctx:{r['id']}") or "{}")
        done = r["firm_id"] and ctx.db.one("SELECT 1 FROM messages WHERE firm_id=? AND kind='apology' AND status IN "
                                           "('sent','sending','dry_run','failed')", (r["firm_id"],))
        if mb is None or not r["firm_id"] or done:
            ctx.db.execute("UPDATE replies SET handled=1 WHERE id=?", (r["id"],))
            continue
        mid = write_message(ctx, r["firm_id"], "apology", "email", subject=_re(r["subject"]),
                            first_name=extra.get("first"))
        m = ctx.db.one("SELECT * FROM messages WHERE id=?", (mid,))
        status = m["status"]
        if status != "blocked":
            em = build_email(ctx, mb.address, r["from_addr"], m["subject"], m["body"], in_reply_to=r["rfc_message_id"],
                             references=extra.get("refs") or r["rfc_message_id"], cold=False)
            status = "dry_run"
            if not ctx.dry_run:
                ctx.db.execute("UPDATE messages SET status='sending' WHERE id=?", (mid,))   # never twice
                try:
                    smtp_send(mb, em)
                    status = "sent"
                except Exception as e:
                    status = "failed"
                    alert_once(ctx, f"apology:{r['firm_id']}", f"Email: the apology to {r['from_addr']} failed "
                               f"({type(e).__name__}). They are on do-not-contact; you may want to reply yourself.")
            ctx.db.execute("UPDATE messages SET status=?, mailbox=?, sent_at=?, message_id_header=? WHERE id=?",
                           (status, mb.address, utc_str(now_uk(ctx)), em["Message-ID"], mid))
        ctx.db.execute("UPDATE replies SET handled=1 WHERE id=?", (r["id"],))


# ------------------------------------------------------------------ drafts for Ray
def _make_draft(ctx, firm_id, to, subject, their_id, refs, first, tpl) -> int | None:
    sales = ctx.settings.sales_mailbox
    if not sales:
        return None
    body = "\n\n".join([greeting(first), *TEMPLATES[tpl]]) + f"\n\n{SIGN_OFF}\n{SIGNATURE}"
    chk = check_text(body, "", first_email=False, require_opt_out=False, max_words=None)
    if not chk.ok:
        ctx.db.log_event("draft_blocked", firm_id, data={"problems": chk.problems})
        return None
    subj = _re(subject)
    em = build_email(ctx, sales.address, to, subj, body, in_reply_to=their_id, references=refs, cold=False)
    contact = ctx.db.one("SELECT id FROM contacts WHERE lower(email)=?", (to,))
    mid = ctx.db.insert(
        "INSERT INTO messages(firm_id, contact_id, channel, kind, mailbox, subject, body, variant, status, "
        "message_id_header, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (firm_id, contact["id"] if contact else None, "email", "reply", sales.address, subj, body, tpl, "drafted",
         em["Message-ID"], utc_str(now_uk(ctx))))
    if not ctx.dry_run:   # dry run: the draft lives in the DB only
        M = None
        try:
            M = imap_open(sales)
            folder = find_folder(M, "\\Drafts", "[Gmail]/Drafts")
            typ, _ = M.append(f'"{folder}"', "(\\Draft)", imaplib.Time2Internaldate(time.time()),
                              em.as_bytes(policy=em.policy.clone(linesep="\r\n")))
            if typ != "OK":
                raise RuntimeError("APPEND refused")
        except Exception as e:
            ctx.db.log_event("draft_append_error", firm_id, data={"error": type(e).__name__})
        finally:
            if M is not None:
                imap_close(M)
    return mid


def _already_replied(sales, their_id: str) -> bool:
    M = imap_open(sales)
    try:
        folder = find_folder(M, "\\Sent", "[Gmail]/Sent Mail")
        typ, _ = M.select(f'"{folder}"', readonly=True)
        if typ != "OK":
            raise RuntimeError("cannot open Sent")
        return bool(imap_search(M, "HEADER", "In-Reply-To", their_id))
    finally:
        imap_close(M)


def send_draft_reply(ctx, reply_id: int) -> bool:
    """Ray tapped 'Send draft': send the saved draft from sales@ in the same thread. Fails closed.
    Switched off (REPLIES_TO_LEADS): the bot never replies to leads."""
    if not REPLIES_TO_LEADS:
        return False
    r = ctx.db.one("SELECT * FROM replies WHERE id=?", (reply_id,))
    sales = ctx.settings.sales_mailbox
    if ctx.paused or not r or r["handled"] or not r["draft_ref"] or not sales:
        return False
    m = ctx.db.one("SELECT * FROM messages WHERE id=? AND kind='reply'", (int(r["draft_ref"]),))
    if not m or m["status"] != "drafted" or ctx.db.is_suppressed("email", r["from_addr"]):
        return False
    if not check_text(m["body"], "", first_email=False, require_opt_out=False, max_words=None).ok:
        return False
    if ctx.dry_run:
        ctx.db.execute("UPDATE messages SET status='dry_run', sent_at=? WHERE id=?", (utc_str(now_uk(ctx)), m["id"]))
        ctx.db.execute("UPDATE replies SET handled=1 WHERE id=?", (reply_id,))
        return True
    try:
        if _already_replied(sales, r["rfc_message_id"]):
            ctx.db.execute("UPDATE replies SET handled=1 WHERE id=?", (reply_id,))
            ctx.notifier.send(f"Not sent: sales@ already has a reply to {r['from_addr']} in Sent.")
            return False
        em = build_email(ctx, sales.address, r["from_addr"], m["subject"], m["body"], msgid=m["message_id_header"],
                         in_reply_to=r["rfc_message_id"], cold=False)
        smtp_send(sales, em)
    except Exception as e:
        ctx.db.log_event("draft_send_error", r["firm_id"], data={"error": type(e).__name__})
        ctx.notifier.send(f"Could not send the draft to {r['from_addr']} ({type(e).__name__}). It is still in Drafts.")
        return False
    ctx.db.execute("UPDATE messages SET status='sent', sent_at=? WHERE id=?", (utc_str(now_uk(ctx)), m["id"]))
    ctx.db.execute("UPDATE replies SET handled=1 WHERE id=?", (reply_id,))
    ctx.db.log_event("draft_sent", r["firm_id"], "sales", {"reply_id": reply_id})
    ctx.notifier.send(f"Sent your reply to {r['from_addr']}. The Gmail draft is still in Drafts; discard it there.")
    return True
