"""write_message: short, true, plain-text first emails, follow-ups, apologies and form messages.

Deterministic templates built only from leadbot.facts; the LLM (if configured) may only smooth the fact sentence,
and every message must pass the phrase checker or it is stored as 'blocked' with the reasons.
"""
from __future__ import annotations

import re
from datetime import date

from leadbot.facts import (MAY_NAME_CLIENTS, OPT_OUT_LINE, SIGN_OFF, SIGNATURE, check_form_message,
                           check_text)

from leadbot.checker.rules import bad_fact, is_fact_fallback, quotes_on, why_bad_fact

from .common import now_uk, parse_utc, pick_contact, utc_str

# Ray (16 Dec 02:01): forms carry the full contact details (website, phone, email); MEMORY section 3 outreach line
# and email only. The website is plain text, not a link (links make some sites' anti-spam block the form).
FORM_SIGN = ("Ray\nManager, ConstFix Ltd\n"
             "Call or WhatsApp 020 3290 8568 · sales@constfix.co.uk · constfix.co.uk\n"   # '·' not '|': pipes look like
             "SafeContractor and CHAS accredited · Fully insured · 24/7 emergency call-out")  # shell injection to WAFs
INTRO = "I'm Ray from ConstFix Ltd, a London repairs and maintenance contractor"
# segment angle -> (what we do for this kind of firm, the one clear ask). Facts only (MEMORY section 2).
ANGLES = {
    "approved_contractor": (
        "We look after blocks of flats across London and the towns within about an hour of it, from leaks and "
        "electrics to damp, roofs and fire doors, and every job is quoted before work starts.",
        "Could we be added to your approved contractor list?"),
    "two_way_referrals": (
        "When your visits turn up repairs, from leaks and damp to fire doors, we can take them on, and we can pass "
        "on work in your field from our jobs.",
        "Would you be open to referring work both ways?"),
    "white_label_install_support": (
        "When you're short of hands, we can attend under your brand for plumbing, electrics, carpentry, tiling, "
        "plastering and decorating, and every job is quoted before work starts.",
        "Would it help to have us as back-up for jobs you can't cover?"),
    "reinstatement": (
        "We handle leak detection, escape-of-water make-safe and reinstatement, and damp and mould, across London "
        "and the towns within about an hour of it.",
        "Could we be added to your list of repair contractors?"),
}
CLIENTS = "Urang, Crabtree, IPM and Rendall & Rittner"      # MEMORY 2: the only clients we may name
FORM_MAX_WORDS = 90

# ---- Ray's chosen first contact-form messages (16 Dec 02:02, "those type of ones are good"): professional, open with
# "I'm Ray", no call-out price, no firm quote, MEMORY facts only (same price evenings/weekends/bank holidays and
# Christmas, 24/7 emergencies, SafeContractor + CHAS, fully insured, 12-month warranty; never an arrival time; no gas).
# Used for every angle while forms.message_set is "pro" (default). pro-1 is seasonal: Dec only, off from 2 January.
PRO_INTRO = "I'm Ray, Manager at ConstFix Ltd"
FORM_PRO_VARIANTS: dict[str, tuple[str, str]] = {
    "form-pro-1": (
        f"{PRO_INTRO}, a London repairs and maintenance contractor.",
        "Over Christmas and New Year, when many contractors close until January, we keep working, with no extra "
        "charge for bank holidays, evenings or weekends. We're SafeContractor and CHAS accredited, fully insured, and "
        "every job comes with a 12-month warranty. Could we be added to your approved contractor list, so you have "
        "cover over the holidays and beyond?"),
    "form-pro-2": (
        f"{PRO_INTRO}, a London repairs and maintenance contractor with a 24/7 emergency call-out.",
        "Leaks, damp, drainage, doors and locks, electrics and fire doors: one contractor for all of it, with no extra "
        "charge for evenings, weekends or bank holidays, and a 12-month warranty on every job. Could we be added to "
        "your approved contractor list?"),
    "form-pro-3": (
        f"{PRO_INTRO}, a repairs and maintenance contractor covering London and the towns within about an hour of it.",
        "We're SafeContractor and CHAS accredited and fully insured, we work 24/7 including Christmas, and every job "
        "comes with a 12-month warranty. Would it be useful to have us as a backup or first-call contractor for the "
        "buildings you manage?"),
}
PRO_SEASONAL = {"form-pro-1": ((12, 1), (1, 1))}      # label -> (first month/day on, last month/day on), wraps the year

# ---- SUBCONTRACT LANE (segment 'subcontract_partner': repairs / FM contractors that subcontract; checker/subcontract.py).
# Ray approved the lead type on 16 Dec ('yes target' again 17 Dec 14:26 UK) and APPROVED THIS WORDING AS WRITTEN on
# 17 Dec 14:28 UK (reply "approve" to the exact text below, relayed by the lead; SOURCES-ON). Nothing in this lane is
# sent while SUBCONTRACT_WORDING_APPROVED is False, the text no longer matches SUBCONTRACT_APPROVED_SHA (any edit =
# not approved until Ray reads it again) or limits contact_rules.subcontract_lane is false (send gate + writer).
# FIRST MESSAGES ONLY (Ray approved one message; rotations / follow-ups need his OK); the normal opt-out line follows;
# subject: the approved neutral FORM_SUBJECT_DEFAULT.
SUBCONTRACT_WORDING_APPROVED = True           # APPROVED by Ray 17 Dec 14:28 UK (only Ray's approval changes this)
SUBCONTRACT_VARIANT = "sub-draft"             # label kept (the stored variant name of this exact text)
SUBCONTRACT_DRAFT = (                         # APPROVED 17 Dec 14:28 UK - keep byte-for-byte (see the SHA below)
    f"{PRO_INTRO}, a London repairs and maintenance contractor.",
    "We take on subcontract work for maintenance and facilities companies across London and the towns within about "
    "an hour of it: leaks, damp and mould, drainage, doors and locks, electrics, brickwork and general repairs. We're "
    "SafeContractor and CHAS accredited and fully insured, there's no extra charge for evenings, weekends or bank "
    "holidays, and every job comes with a 12-month warranty. Could we be added to your subcontractor list for "
    "overflow or London jobs?")
SUBCONTRACT_MAX_WORDS = 110                   # Ray's draft is never trimmed (84 words + the opt-out line)
# sha256 of "\n".join(SUBCONTRACT_DRAFT) as Ray approved it (17 Dec 14:28 UK): a changed text is NOT approved.
SUBCONTRACT_APPROVED_SHA = "dd2456be1489e9667533be41e5f3191b190d69f1c0f5f1e6a211db369f87e9a4"


def subcontract_text_approved() -> bool:
    """SUBCONTRACT_WORDING_APPROVED and the text is still byte-for-byte the one Ray approved."""
    import hashlib
    return bool(SUBCONTRACT_WORDING_APPROVED) and \
        hashlib.sha256("\n".join(SUBCONTRACT_DRAFT).encode()).hexdigest() == SUBCONTRACT_APPROVED_SHA

# ---- the Companies House block-count line (Ray, 16 Dec 03:25). A firm with BLOCK_LINE_MIN+ ACTIVE residents' / RTM
# block companies registered care of it (ch_agents.blocks: counted from ch_bulk, which keeps only CompanyStatus
# 'Active', one row per company number) gets this sentence straight after the "I'm Ray, Manager at ConstFix Ltd, ..."
# intro in Ray's big-manager email and his 'pro' first forms. Over BLOCK_LINE_CAP: "more than 50". Only STRICT proof
# counts (finder/agent_relink.line_blocks: a link the strict matcher made, or the matcher proving it when the message
# is written - company number, or exact name + the agent's office / registered postcode); a name-only link never. Rotation forms only with contact_rules.block_count_line_rotation (OFF). Never names a block or a person,
# never "already working in ...". Coordinator 16 Dec: the shorter line (no repeated area clause) and a little more room
# for messages that carry it - forms FORM_MAX_WORDS_WITH_LINE (105; Ray's base messages still checked at 90), emails
# email.max_body_words_with_line (135; 120 without). Over that, the line is left out - never one of Ray's sentences.
# messages.personal_line=1 when it's in. Switch: contact_rules.block_count_line.
BLOCK_LINE = "Companies House lists {n} residents' block companies with you as managing agent."
BLOCK_LINE_MIN, BLOCK_LINE_CAP = 3, 50
FORM_MAX_WORDS_WITH_LINE = 105
EMAIL_MAX_WORDS_WITH_LINE = 135


def email_line_limit(ctx) -> int:
    try:
        return int(ctx.limits.get("email", "max_body_words_with_line", default=EMAIL_MAX_WORDS_WITH_LINE))
    except Exception:          # noqa: BLE001
        return EMAIL_MAX_WORDS_WITH_LINE


def block_count_line(ctx, firm) -> str | None:
    """The Companies House sentence for this firm, or None (switch off, fewer than 3 block companies, no proof).
    BLOCKLINE (16 Dec): it states a number to a lead, so only STRICT proof counts (agent_relink.line_blocks): a link
    the strict matcher made (checker / agents job, ch_agents.link_how), or the matcher proving it now - company
    number, or exact name + the agent's office / registered postcode. A name-only or unproved link never does."""
    try:
        if not ctx.limits.get("contact_rules", "block_count_line", default=False):
            return None
        from leadbot.checker.pro_firms import firm_reason        # lead 16 Dec (R3 round 7): a solicitor / accountant /
        if firm_reason(ctx.db, firm):                            # secretarial firm is the RMCs' office, not their agent
            return None
        from leadbot.finder.agent_relink import line_blocks      # lead 16 Dec: STRICT proof only - a link made by
        n = line_blocks(ctx.db, firm)                            # the strict matcher, or the matcher proving it now;
    except Exception:          # noqa: BLE001 - no ch_agents table / stub firm: no line   (a name-only link never)
        return None
    if n < BLOCK_LINE_MIN:
        return None
    return BLOCK_LINE.format(n="more than 50" if n > BLOCK_LINE_CAP else str(n))


def rotation_line_on(ctx) -> bool:
    """contact_rules.block_count_line_rotation (BLOCKLINE, OFF by default - Ray's call, research R1 round 8 (3)): the
    2-week rotation forms may carry the Companies House line under the same rules as first forms (switch
    contact_rules.block_count_line too, 3+ block companies, firm link or strict match, within 105 words)."""
    try:
        return bool(ctx.limits.get("contact_rules", "block_count_line_rotation", default=False))
    except Exception:          # noqa: BLE001
        return False


def with_block_line(first, p1: str, p2: str, channel: str, line, limit: int) -> str:
    """Ray's intro + the Companies House line + the rest, if it stays within `limit` words (the with-the-line limit);
    else without the line."""
    if line:
        body = _fit(first, f"{p1} {line}", p2, channel)
        if words_before_signoff(body) <= limit:
            return body
    return _fit(first, p1, p2, channel)


def _message_set(ctx) -> str:
    """forms.message_set: 'pro' (Ray's set, default) or 'angles' (the older per-angle versions)."""
    try:
        return str(ctx.limits.get("forms", "message_set", default="pro") or "pro")
    except Exception:
        return "pro"


def pro_labels(ctx) -> list[str]:
    """Ray's set, minus seasonal versions out of season (pro-1: 1 Dec - 1 Jan)."""
    d = now_uk(ctx).date()
    out = []
    for v in FORM_PRO_VARIANTS:
        if v in PRO_SEASONAL:
            (m1, d1), (m2, d2) = PRO_SEASONAL[v]
            md = (d.month, d.day)
            in_season = (md >= (m1, d1) or md <= (m2, d2)) if (m1, d1) > (m2, d2) else ((m1, d1) <= md <= (m2, d2))
            if not in_season:
                continue
        out.append(v)
    return out


# ---- form Subject boxes (IMP2c, 16 Dec). 'single' (default): every form's Subject box gets FORM_SUBJECT_DEFAULT
# (= forms.submit.SUBJECT, what the box has always had) and messages.subject records exactly that (before this, form
# rows stored an unused EMAIL subject). 'ab' (forms.subject_set, needs Ray's OK on the wording AND forms.submit typing
# the message's own subject - submit.USES_MESSAGE_SUBJECT): balanced between FORM_SUBJECTS, fs-2 in December only.
FORM_SUBJECT_DEFAULT = "Repairs and maintenance contractor"
FORM_SUBJECTS = {"fs-1": FORM_SUBJECT_DEFAULT,
                 "fs-2": "Repairs contractor available over Christmas and New Year",
                 "fs-3": "Round-the-clock repairs and maintenance contractor"}   # lead 03:08: no fees; no "24/7" (WAF)
FS_SEASONAL = {"fs-2": ((12, 1), (1, 1))}


def _subject_set(ctx) -> str:
    try:
        return str(ctx.limits.get("forms", "subject_set", default="single") or "single")
    except Exception:
        return "single"


def form_subject_labels(ctx) -> list[str]:
    d = now_uk(ctx).date()
    return [k for k in FORM_SUBJECTS if k not in FS_SEASONAL or _in_season(d, FS_SEASONAL[k])]


def form_subject(ctx) -> str:
    """The text for a form's Subject box (and messages.subject). A/B only when switched on AND the forms lane types
    the message's own subject (otherwise the record would say one thing and the box another)."""
    if _subject_set(ctx) != "ab":
        return FORM_SUBJECT_DEFAULT
    try:
        from leadbot.forms import submit as _submit
        if not getattr(_submit, "USES_MESSAGE_SUBJECT", False):
            return FORM_SUBJECT_DEFAULT
    except Exception:
        return FORM_SUBJECT_DEFAULT
    labels = form_subject_labels(ctx)
    counts = {k: ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE channel='form' AND subject=? AND status!='blocked'",
                               (FORM_SUBJECTS[k],), 0) for k in labels}
    return FORM_SUBJECTS[min(labels, key=lambda k: (counts[k], labels.index(k)))]


# ---- contact-form first messages: 3 honest variants per angle (MEMORY 2 facts only). '{fact}' is the firm's own
# fact sentence ("I saw that ..."), '{who}' is INTRO plus (when it fits) "already working for <4 clients>",
# '{fixes}' is a repair list without the finder's own field. Balanced by sends; the brain may weight winners.
FORM_VARIANTS: dict[str, dict[str, tuple[str, str]]] = {
    "approved_contractor": {
        "form-approved-1": ("{fact} {who}.",
                            "We look after blocks of flats, from leaks and electrics to damp, roofs and fire doors. "
                            "Could we be added to your approved contractor list?"),
        "form-approved-2": ("{fact} {intro}, SafeContractor and CHAS accredited.",
                            "We cover electrics, damp and mould, roofs and fire doors across London and the towns "
                            "within about an hour of it. Would you add us to your contractor list?"),
        "form-approved-3": ("{fact} {intro}.",
                            "Our call-out is £120 + VAT to attend, find the problem and quote, the same price every "
                            "day. Could we be added to your approved contractor list?"),
        # agent 8 (docs/IDEAS_LEADS_2.md): interest asks ("Would it be useful...", "Are you open to...") - Gong found
        # them the best-performing ask on cold emails. Judged per version by leadbot/variant_review.py.
        "form-approved-4": ("{fact} {intro}.",
                            "When a leak, damp or a fire door needs sorting, we attend, find the cause and quote "
                            "before any work starts. Would it be useful to have us on your contractor list?"),
        "form-approved-5": ("{fact} {intro}.",
                            "We're SafeContractor and CHAS accredited and fully insured, with a 12-month warranty on "
                            "every job and a 24/7 emergency call-out. Are you open to adding another contractor for "
                            "your London blocks?"),
        "form-approved-6": ("{fact} {intro}.",
                            "Our call-out is £120 + VAT to attend, find the problem and quote, the same price on "
                            "evenings, weekends and bank holidays. Would that be useful for the buildings you look "
                            "after?"),
    },
    "two_way_referrals": {
        "form-referral-1": ("{fact} {intro}.",
                            "When your inspections find repairs such as {fixes}, we can quote and fix them, and pass "
                            "work in your field to you. Could we refer work both ways?"),
        "form-referral-2": ("{fact} {intro}.",
                            "Your reports often lead to remedials such as {fixes}. We can carry them out and send "
                            "clients needing your services your way. Could we refer work both ways?"),
        "form-referral-3": ("{fact} {intro}.",
                            "If you find defects you don't fix yourselves, from {fixes}, we can put them right. We're "
                            "SafeContractor and CHAS accredited. Would referring work both ways help?"),
    },
    "reinstatement": {
        "form-reinstate-1": ("{fact} {intro}.",
                             "We handle escape-of-water make-safe and reinstatement, and damp and mould, across London "
                             "and the towns within about an hour of it. Could we be added to your list of repair "
                             "contractors?"),
        "form-reinstate-2": ("{fact} {who}.",
                             "On escape-of-water claims we can find the leak, make safe and reinstate, with a 12-month "
                             "warranty on every job. Would you add us to your contractor panel?"),
        "form-reinstate-3": ("{fact} {intro}.",
                             "We offer 24/7 emergency call-out, make-safe and reinstatement, and we are fully insured, "
                             "SafeContractor and CHAS accredited. Could we quote on your next claim in London?"),
    },
    "white_label_install_support": {
        "form-whitelabel-1": ("{fact} {intro}.",
                              "When you're short of hands, we can attend under your brand for plumbing, electrics, "
                              "carpentry, tiling, plastering and decorating. Would it help to have us as back-up?"),
        "form-whitelabel-2": ("{fact} {who}.",
                              "We can take on installs and repairs you can't cover, under your brand if you prefer, "
                              "and every job is quoted before work starts. Could we be your back-up?"),
        "form-whitelabel-3": ("{fact} {intro}.",
                              "We do kitchens, bathrooms, flooring, tiling and plastering, and can attend under your "
                              "brand. Would you like a reliable back-up team for busy weeks?"),
    },
}
# ---- first emails from sales@ (50-70 a day): 3 honest body variants per angle. The subject A/B test stays separate
# (messages.variant); the body label goes in messages.body_variant as email-<angle>-N. Max 120 words before sign-off.
EMAIL_VARIANTS: dict[str, dict[str, tuple[str, str]]] = {
    "approved_contractor": {
        "email-approved_contractor-1": (
            "{fact} {who}.",
            "We look after blocks of flats across London and the towns within about an hour of it, from leaks and "
            "electrics to damp, roofs and fire doors, and every job is quoted before work starts. Could we be added "
            "to your approved contractor list?"),
        "email-approved_contractor-2": (
            "{fact} {intro}.",
            "Our call-out is £120 + VAT to attend, find the problem and quote, the same price every day including "
            "evenings and weekends, and every job has a 12-month warranty. Could we be added to your approved "
            "contractor list?"),
        "email-approved_contractor-3": (
            "{fact} {who}.",
            "If you ever need another pair of hands for leaks, damp and mould, electrics or fire doors, we'd be glad "
            "to help, with 24/7 emergency call-out. Would you consider us for your contractor list?"),
    },
    "two_way_referrals": {
        "email-two_way_referrals-1": (
            "{fact} {intro}.",
            "When your inspections find repairs such as {fixes}, we can quote and fix them for your clients, and "
            "we pass work in your field to you from our jobs. Would you be open to referring work both ways?"),
        "email-two_way_referrals-2": (
            "{fact} {intro}.",
            "We already refer work both ways with fire safety firms: they inspect, we put right what they find, such "
            "as {fixes}. Could we set up the same with you?"),
        "email-two_way_referrals-3": (
            "{fact} {intro}, SafeContractor and CHAS accredited.",
            "Your clients often need remedial work after a visit, from {fixes}. We can quote it and carry it out, "
            "and send clients who need your services your way. Would that be useful?"),
    },
    "reinstatement": {
        "email-reinstatement-1": (
            "{fact} {intro}.",
            "We handle leak detection, escape-of-water make-safe and reinstatement, and damp and mould, across London "
            "and the towns within about an hour of it. Could we be added to your list of repair contractors?"),
        "email-reinstatement-2": (
            "{fact} {who}.",
            "On escape-of-water claims we can find the leak, make safe and reinstate, with a 12-month warranty on "
            "every job and every job quoted before work starts. Would you add us to your contractor panel?"),
        "email-reinstatement-3": (
            "{fact} {intro}.",
            "We offer 24/7 emergency call-out, make-safe and reinstatement, and can attend under a partner's brand "
            "if you prefer. Could we quote on your next claim in London?"),
    },
    "white_label_install_support": {
        "email-white_label_install_support-1": (
            "{fact} {intro}.",
            "When you're short of hands, we can attend under your brand for plumbing, electrics, carpentry, tiling, "
            "plastering and decorating, and every job is quoted before work starts. Would it help to have us as "
            "back-up for jobs you can't cover?"),
        "email-white_label_install_support-2": (
            "{fact} {who}.",
            "We do kitchens, bathrooms, flooring, tiling and plastering, and can work under your brand. Could we be "
            "your back-up team for busy weeks?"),
        "email-white_label_install_support-3": (
            "{fact} {intro}.",
            "We can take on the repairs and installs you can't fit in, quoted before work starts, with a 12-month "
            "warranty on every job. Would that be useful?"),
    },
}
EMAIL_VARIANT_NAMES = {
    "email-approved_contractor-1": "Approved list · blocks of flats", "email-approved_contractor-2":
    "Approved list · £120 + VAT call-out", "email-approved_contractor-3": "Approved list · another pair of hands",
    "email-two_way_referrals-1": "Referrals · inspections", "email-two_way_referrals-2": "Referrals · we already do this",
    "email-two_way_referrals-3": "Referrals · remedials after a visit", "email-reinstatement-1": "Claims · leak to "
    "reinstatement", "email-reinstatement-2": "Claims · warranty + quoted first", "email-reinstatement-3":
    "Claims · 24/7 + your brand", "email-white_label_install_support-1": "Back-up · under your brand",
    "email-white_label_install_support-2": "Back-up · busy weeks", "email-white_label_install_support-3":
    "Back-up · jobs you can't fit in",
    "email-big-1": "Big block managers · approved contractor (Ray's email)",
    "email-big-1p": "Fixflo / Dwellant users · approved contractor (Ray's email, 'properties')",
}
# 2-week rotation (forms): honest second-and-later notes. '{when}' is the true time since our last form.
ROTATION_VARIANTS: dict[str, tuple[str, str]] = {
    "rot-1": ("I got in touch through your website {when} and wanted to check it reached the right person. "
              "{intro}, already working for {clients}.", "{ask}"),
    "rot-2": ("{fact} {intro}. We wrote before, so apologies if this already reached you.",
              "We work for {clients}. {ask}"),
    "rot-3": ("A short note again from ConstFix Ltd, a London repairs and maintenance contractor already working for "
              "{clients}.", "{line} {ask}"),
}
VARIANT_NAMES = {
    "form-pro-1": "Ray's set · Christmas and New Year cover", "form-pro-2": "Ray's set · 24/7, one contractor",
    "form-pro-3": "Ray's set · accredited, backup or first call",
    "form-approved-1": "Approved list · blocks of flats", "form-approved-2": "Approved list · services + CHAS",
    "form-approved-3": "Approved list · £120 + VAT call-out",
    "form-approved-4": "Approved list · leaks, damp, fire doors + interest ask",
    "form-approved-5": "Approved list · accreditation + interest ask",
    "form-approved-6": "Approved list · £120 call-out + interest ask", "form-referral-1": "Referrals · inspections",
    "form-referral-2": "Referrals · reports to remedials", "form-referral-3": "Referrals · defects you don't fix",
    "form-reinstate-1": "Claims · make-safe + reinstatement", "form-reinstate-2": "Claims · find the leak + warranty",
    "form-reinstate-3": "Claims · 24/7 + accredited", "form-whitelabel-1": "Back-up · under your brand",
    "form-whitelabel-2": "Back-up · jobs you can't cover", "form-whitelabel-3": "Back-up · busy weeks",
    "rot-1": "Rotation · reached the right person?", "rot-2": "Rotation · their fact + apology",
    "rot-3": "Rotation · short note again",
    "rot-pro-1": "Rotation (Ray's style) · reached the right person?",
    "rot-pro-2": "Rotation (Ray's style) · Christmas cover", "rot-pro-3": "Rotation (Ray's style) · accredited backup",
    **EMAIL_VARIANT_NAMES,
}
# ---- fact fallback (agent 13, 15 Dec): firms the checker verified with no quotable fact from their own site get the
# same first wordings without the '{fact}' sentence, labelled '<label>-nf' (own A/B groups, own reply counts;
# messages.fact_fallback=1). Each one opens with who we are and stays MEMORY-only; the phrase checker is unchanged.
NOFACT = "-nf"
VARIANT_NAMES.update({v + NOFACT: VARIANT_NAMES.get(v, v) + " · no site fact"
                      for g in (*FORM_VARIANTS.values(), *EMAIL_VARIANTS.values()) for v in g})


def _base_label(label: str) -> str:
    return label[:-len(NOFACT)] if label.endswith(NOFACT) else label
# Finders' own field is never offered back to them (no leak-tracing to leak detection firms, no electrics to
# EICR firms ...). Leak detection is never offered to finders at all.
FINDER_FIXES = [("fire doors", r"fire\s*door"), ("damp and mould", r"damp|mould|mold"),
                ("electrics", r"electric|eicr|testing"), ("roofs", r"roof"), ("plumbing", r"plumb|drain|leak")]

APOLOGY = "Sorry for the unwanted email. I've taken your details off our list and we won't contact you again."
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def words_before_signoff(body: str) -> int:
    return len(body.split(SIGN_OFF)[0].split())


def clean_first(name: str | None) -> str | None:
    n = (name or "").strip()
    return n[:1].upper() + n[1:] if re.fullmatch(r"[A-Za-z][A-Za-z'\-]{1,30}", n) else None


def greeting(first: str | None) -> str:
    return f"Hi {first}," if first else "Hello,"


def short_name(name: str) -> str:
    return _not_shouting(re.sub(r"[\s,]+(?:ltd\.?|limited|llp|plc)$", "", (name or "").strip(), flags=re.I).strip())


_SMALL_WORDS = {"and", "of", "the", "for", "at", "in", "on", "to", "by"}


def _not_shouting(name: str) -> str:
    """BUG2 email pre-flight (16 Dec): a Companies House name in capitals ('LANDMARK CONCEPTS') in normal case for the
    subject line - 'Landmark Concepts'; letter groups of 3 or fewer stay as they are (IDM, PPR, RBW, UK), small words
    lower case. Names that already have lower-case letters are left exactly as the firm writes them."""
    if not name or re.search(r"[a-z]", name) or not re.search(r"[A-Z]{4}", name):
        return name

    seen = []

    def word(m):
        w = m.group(0)
        if len(w) <= 3 and w.lower() not in _SMALL_WORDS:
            out = w                                   # IDM, PPR, ABC, UK
        elif w.lower() in _SMALL_WORDS and seen:
            out = w.lower()                           # 'Barking and Dagenham'
        else:
            out = re.sub(r"'([a-z])", lambda x: "'" + x.group(1).upper(), w[:1] + w[1:].lower())   # O'Brien
        seen.append(w)
        return out
    return re.sub(r"[A-Z][A-Z']*", word, name)


def compose(first: str | None, paras: list[str], channel: str = "email", opt_out: bool = True) -> str:
    parts = [greeting(first), *[p for p in paras if p]] + ([OPT_OUT_LINE] if opt_out else [])
    return "\n\n".join(parts) + f"\n\n{SIGN_OFF}\n{SIGNATURE if channel == 'email' else FORM_SIGN}"


def fact_sentence(text: str | None) -> str:
    t = (text or "").strip().rstrip(".").strip()
    if not t:
        return ""
    if re.match(r"(?i)i (saw|noticed|read|see)\b", t):
        return t[0].upper() + t[1:] + "."
    if re.match(r"(?i)(but|and|so|or|because|since|however|although|while|when|if)\b", t) or \
            re.search(r"(?i)\b(we|we're|we've|our|ours|us|my)\b", t):
        return ""                   # reads badly as 'I saw that ...' -> caller blocks the message
    if t.split(" ", 1)[0] in ("The", "Their", "Its", "A", "An", "This", "That"):
        t = t[0].lower() + t[1:]
    return f"I saw that {t}."


def _smooth(ctx, sentence: str) -> str:
    """Optional LLM tidy of the fact sentence; rejected unless it adds no new numbers or names."""
    llm = getattr(ctx, "llm", None)
    if not sentence or not getattr(llm, "available", False):
        return sentence
    try:
        d = llm.json("You tidy one sentence for a short UK business email. Keep every fact, number and name exactly; "
                     "add nothing; plain UK English; no exclamation marks; at most 30 words. Return {\"sentence\": ...}.",
                     sentence, max_tokens=200, purpose="smooth_fact")
        new = str(d.get("sentence", "")).strip()
    except Exception:
        return sentence
    old_caps = set(re.findall(r"\b[A-Z][\w'&-]*", sentence)) | {"I"}
    new_caps = set(re.findall(r"\b[A-Z][\w'&-]*", new.split(" ", 1)[-1]))
    if (not new.startswith("I ") or len(new.split()) > 35 or not new_caps <= old_caps
            or not set(re.findall(r"\d+", new)) <= set(re.findall(r"\d+", sentence))):
        return sentence
    return new if new.endswith(".") else new + "."


def angle_of(ctx, firm) -> str:
    a = firm["angle"] if firm["angle"] in ANGLES else ctx.tunables.get("segments", firm["segment"] or "", "angle")
    return a if a in ANGLES else "approved_contractor"


def first_body(ctx, firm, first: str | None, channel: str = "email", max_words: int = 120) -> str:
    line, ask = ANGLES[angle_of(ctx, firm)]
    fact = _smooth(ctx, fact_sentence(firm["fact_text"])) if quotes_on(ctx) else ""
    c = MAY_NAME_CLIENTS[:4]
    with_clients = f"{INTRO} already working for {', '.join(c[:-1])} and {c[-1]}."
    body = ""
    for intro, what in ((with_clients, line), (INTRO + ".", line), (INTRO + ".", "")):
        body = compose(first, [f"{fact} {intro}".strip(), f"{what} {ask}".strip()], channel)
        if words_before_signoff(body) <= max_words:
            break
    return body


def finder_fixes(firm, most: int = 3) -> str:
    own = " ".join(str(firm[k] or "") for k in ("firm_type", "name") if k in firm.keys()).lower()
    fixes = [f for f, rx in FINDER_FIXES if not re.search(rx, own)][:most]
    if len(fixes) < 2:
        return fixes[0] if fixes else "repairs"
    last = ", and " if any(" and " in f for f in fixes) else " and "      # "damp and mould, and electrics"
    return ", ".join(fixes[:-1]) + last + fixes[-1]


def _variant_counts(ctx, labels, column: str = "variant") -> dict[str, int]:
    col = "body_variant" if column == "body_variant" else "variant"
    return {v: ctx.db.scalar(f"SELECT COUNT(*) FROM messages WHERE {col}=? AND status!='blocked'", (v,), 0)
            for v in labels}


def pick_variant(ctx, labels: list[str], exclude: set[str] = frozenset(), *, column: str = "variant",
                 weights_key: tuple[str, str] = ("forms", "variant_weights")) -> str:
    """Fewest sends first (balanced), divided by the brain's weight for the variant (default 1)."""
    weights = ctx.tunables.get(*weights_key, default={}) or {}
    pool = [v for v in labels if v not in exclude] or list(labels)
    counts = _variant_counts(ctx, pool, column)
    return min(pool, key=lambda v: ((counts[v] + 1) / max(0.1, float(weights.get(v, 1.0))), labels.index(v)))


def _fit(first: str | None, p1: str, p2: str, channel: str) -> str:
    return compose(first, [" ".join(p1.split()), " ".join(p2.split())], channel)


def form_first(ctx, firm, first: str | None, nofact: bool = False, line: str | None = None) -> tuple[str, str]:
    """(variant label, body) of a first contact-form message for the firm's angle. nofact: the fact fallback's
    wording (no firm-specific sentence), labelled '<label>-nf'. forms.message_set 'pro' (default, Ray 16 Dec): Ray's
    chosen set for every angle, no firm quote."""
    if _message_set(ctx) == "pro":
        from leadbot.variant_review import active as _active_variants
        label = pick_variant(ctx, _active_variants(ctx, pro_labels(ctx)))
        p1, p2 = FORM_PRO_VARIANTS[label]
        return label, with_block_line(None, p1, p2, "form", line, FORM_MAX_WORDS_WITH_LINE)   # CH line if it fits
    angle = angle_of(ctx, firm)
    group = FORM_VARIANTS.get(angle) or FORM_VARIANTS["approved_contractor"]
    from leadbot.variant_review import active as _active_variants     # weak versions retired after 150+ sends
    live = _active_variants(ctx, list(group))
    label = pick_variant(ctx, [v + NOFACT for v in live] if nofact else live)
    p1, p2 = group[_base_label(label)]
    fact = "" if nofact else _smooth(ctx, fact_sentence(firm["fact_text"]))
    vals = {"fact": fact, "intro": INTRO, "who": f"{INTRO}, already working for {CLIENTS}", "fixes": finder_fixes(firm)}
    body = _fit(first, p1.format(**vals), p2.format(**vals), "form")
    for shorter in ({"who": INTRO}, {"who": INTRO, "fixes": finder_fixes(firm, 2)}):   # long fact: trim, never pad
        if words_before_signoff(body) <= FORM_MAX_WORDS:
            break
        body = _fit(first, p1.format(**{**vals, **shorter}), p2.format(**{**vals, **shorter}), "form")
    return label, body


def email_first(ctx, firm, first: str | None, max_words: int = 120, nofact: bool = False) -> tuple[str, str]:
    """(body variant label, body) of a first email for the firm's angle. Balanced on messages.body_variant.
    nofact: the fact fallback's wording, labelled '<label>-nf'."""
    angle = angle_of(ctx, firm)
    group = EMAIL_VARIANTS.get(angle) or EMAIL_VARIANTS["approved_contractor"]
    label = pick_variant(ctx, [v + NOFACT for v in group] if nofact else list(group), column="body_variant",
                         weights_key=("email", "body_variant_weights"))
    p1, p2 = group[_base_label(label)]
    fact = "" if nofact else _smooth(ctx, fact_sentence(firm["fact_text"]))
    vals = {"fact": fact, "intro": INTRO, "who": f"{INTRO}, already working for {CLIENTS}", "fixes": finder_fixes(firm)}
    body = _fit(first, p1.format(**vals), p2.format(**vals), "email")
    for shorter in ({"who": INTRO}, {"who": INTRO, "fixes": finder_fixes(firm, 2)}):
        if words_before_signoff(body) <= max_words:
            break
        body = _fit(first, p1.format(**{**vals, **shorter}), p2.format(**{**vals, **shorter}), "email")
    return label, body


# ---- 2-week rotation in Ray's professional style (IMP2, 16 Dec). Same rules as FORM_PRO_VARIANTS: opens with
# "I'm Ray, Manager at ConstFix Ltd", honest that we wrote before, no price, no firm quote, no client names, MEMORY
# facts only. OFF until Ray approves the wording: forms.rotation_set 'pro' switches it on ('old' = ROTATION_VARIANTS).
ROTATION_PRO_VARIANTS: dict[str, tuple[str, str]] = {
    "rot-pro-1": (
        f"{PRO_INTRO}, a London repairs and maintenance contractor. I got in touch through your website {{when}} and "
        "wanted to make sure it reached the right person.",
        "We cover leaks, damp, drainage, doors and locks, electrics and fire doors, 24/7, with no extra charge for "
        "evenings, weekends or bank holidays. Could we be added to your approved contractor list?"),
    "rot-pro-2": (
        f"{PRO_INTRO}. We wrote {{when}}, so apologies if this has already reached you.",
        "Over Christmas and New Year, when many contractors close until January, we keep working, with no extra "
        "charge for bank holidays. Could we be added to your approved contractor list, so you have cover over the "
        "holidays?"),
    "rot-pro-3": (
        f"{PRO_INTRO}, a repairs and maintenance contractor covering London and the towns within about an hour of it. "
        "A short note again, as we wrote {when}.",
        "We're SafeContractor and CHAS accredited and fully insured, and every job comes with a 12-month warranty. "
        "Would it be useful to have us as a backup contractor for the buildings you manage?"),
}
ROTATION_PRO_SEASONAL = {"rot-pro-2": ((12, 1), (1, 1))}


def _rotation_set(ctx) -> str:
    """forms.rotation_set: 'old' (ROTATION_VARIANTS), 'pro' (ROTATION_PRO_VARIANTS) or 'both' (Ray 16 Dec: side by side)."""
    try:
        return str(ctx.limits.get("forms", "rotation_set", default="old") or "old")
    except Exception:
        return "old"


def _in_season(d, window) -> bool:
    (m1, d1), (m2, d2) = window
    md = (d.month, d.day)
    return (md >= (m1, d1) or md <= (m2, d2)) if (m1, d1) > (m2, d2) else ((m1, d1) <= md <= (m2, d2))


def rotation_pro_labels(ctx) -> list[str]:
    d = now_uk(ctx).date()
    return [v for v in ROTATION_PRO_VARIANTS if v not in ROTATION_PRO_SEASONAL or _in_season(d, ROTATION_PRO_SEASONAL[v])]


def rotation_pick(ctx, firm, first: str | None, when: str, line: str | None = None) -> tuple[str, str]:
    """(variant label, body) for the 2-week rotation: never the wording this firm got last time; else fewest sends.
    line: the Companies House line (rotation_line_on), after the opening paragraph when it fits in 105 words."""
    rset = _rotation_set(ctx)
    last = ctx.db.scalar("SELECT variant FROM messages WHERE firm_id=? AND channel='form' AND kind='rotation' "
                         "AND status!='blocked' ORDER BY id DESC LIMIT 1", (firm["id"],), None)
    angle_line, ask = ANGLES[angle_of(ctx, firm)]
    quote = firm["fact_quote"] if "fact_quote" in firm.keys() else ""
    fact = fact_sentence(firm["fact_text"]) if quotes_on(ctx) and (firm["fact_text"] or "").strip() \
        and not bad_fact(firm["fact_text"]) and not bad_fact(quote or "") else ""   # quotes off / bad 'fact': none
    old_labels = [v for v in ROTATION_VARIANTS if fact or v != "rot-2"]
    if rset in ("pro", "both"):
        # Ray (16 Dec 02:42): "old versions and new versions both are good, you decide" -> 'both': his new style and
        # the older wording run side by side, balanced, and the weekly review keeps whichever gets more replies
        from leadbot.variant_review import active as _active_variants
        pool = rotation_pro_labels(ctx) + (old_labels if rset == "both" else [])
        label = pick_variant(ctx, _active_variants(ctx, pool), exclude={last} if last else set())
        if label in ROTATION_PRO_VARIANTS:
            p1, p2 = ROTATION_PRO_VARIANTS[label]
            return label, with_block_line(None, p1.format(when=when), p2.format(when=when), "form", line,
                                          FORM_MAX_WORDS_WITH_LINE)
    else:
        label = pick_variant(ctx, old_labels, exclude={last} if last else set())
    p1, p2 = ROTATION_VARIANTS[label]
    vals = {"fact": fact, "intro": INTRO, "clients": CLIENTS, "when": when, "line": angle_line, "ask": ask}
    return label, with_block_line(first, p1.format(**vals), p2.format(**vals), "form", line, FORM_MAX_WORDS_WITH_LINE)


# ---- which wording gets replies (dashboard 'Messages' card + the weekly brain)
NOT_A_REPLY = ("bounce", "ooo", "autoack", "newsletter")
POSITIVE_REPLY = ("interested", "job", "call", "price", "certs", "approved")
MIN_SENDS_PER_FORM_VARIANT = 30


def variant_stats(query, dry_run: bool = False, channel: str = "form", column: str | None = None) -> dict[str, dict]:
    """{variant: {sent, replied, positive, stops}} for contact-form messages (label in messages.variant) or first
    emails (label in messages.body_variant). `query(sql, params)` -> rows (works with ctx.db.all and a read-only
    sqlite3 connection). A reply counts for the latest message of that channel the firm got before it;
    auto-acknowledgements and newsletters are not replies."""
    if channel == "email":
        col, ok = "m.body_variant", "m.status='sent'" + (" OR m.status='dry_run'" if dry_run else "")
    else:
        col = "m.variant"
        ok = "m.status='sent' OR (m.status='failed' AND (m.blocked_reason LIKE 'no success message%' " \
             "OR m.blocked_reason LIKE 'result unknown%'))" + (" OR m.status='dry_run'" if dry_run else "")
    col = column or col                          # IMP2c: e.g. 'm.subject' for the form subject A/B
    ch = "email" if channel == "email" else "form"
    where = f"m.channel='{ch}' AND {col} IS NOT NULL AND {col}!='ray' AND ({ok})"
    nr = ",".join("?" * len(NOT_A_REPLY))
    # sends per variant counted in SQL; per-firm message lists only for firms with a real reply (agent 11: the
    # rest can't be credited, and loading every form message on each dashboard refresh was the slow part)
    stats: dict[str, dict] = {r["variant"]: {"sent": r["n"], "replied": 0, "positive": 0, "stops": 0} for r in
                              query(f"SELECT {col} AS variant, COUNT(*) AS n FROM messages m WHERE {where} "
                                    f"GROUP BY {col}", ())}
    if not stats:
        return stats
    msgs = query(f"SELECT m.firm_id, {col} AS variant, COALESCE(m.sent_at, m.created_at) AS t FROM messages m "
                 f"WHERE {where} AND m.firm_id IN (SELECT firm_id FROM replies WHERE firm_id IS NOT NULL "
                 f"AND COALESCE(category,'other') NOT IN ({nr})) ORDER BY m.firm_id, t", NOT_A_REPLY)
    per_firm: dict[int, list] = {}
    for m in msgs:
        per_firm.setdefault(m["firm_id"], []).append((m["t"] or "", m["variant"]))
    if not per_firm:
        return stats
    ids = ",".join(str(int(i)) for i in per_firm)
    credited: set = set()
    for r in query(f"SELECT firm_id, category, received_at FROM replies WHERE firm_id IN ({ids}) "
                   f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_A_REPLY))})", NOT_A_REPLY):
        before = [x for x in per_firm[r["firm_id"]] if x[0] <= (r["received_at"] or "9999")]
        if not before:
            continue
        t, variant = before[-1]
        key = (r["firm_id"], t)
        cat = r["category"] or "other"
        st = stats[variant]
        if key not in credited:
            credited.add(key)
            st["replied"] += 1
        if cat in POSITIVE_REPLY and (key, "pos") not in credited:
            credited.add((key, "pos"))
            st["positive"] += 1
        if cat in ("stop", "complaint", "declined") and (key, "stop") not in credited:
            credited.add((key, "stop"))
            st["stops"] += 1
    return stats


def variant_acks(query, dry_run: bool = False, channel: str = "form", column: str | None = None) -> dict[str, int]:
    """{variant: auto-replies} (IMP2b, 16 Dec): automatic acknowledgements credited, like replies, to the latest
    message of that channel the firm got before the ack. Kept apart from person replies: an auto-reply only proves the
    form arrived, it says nothing about whether the wording works."""
    if channel == "email":
        col, ok = "m.body_variant", "m.status='sent'" + (" OR m.status='dry_run'" if dry_run else "")
    else:
        col = "m.variant"
        ok = "m.status='sent' OR (m.status='failed' AND (m.blocked_reason LIKE 'no success message%' " \
             "OR m.blocked_reason LIKE 'result unknown%'))" + (" OR m.status='dry_run'" if dry_run else "")
    col = column or col
    ch = "email" if channel == "email" else "form"
    where = f"m.channel='{ch}' AND {col} IS NOT NULL AND {col}!='ray' AND ({ok})"
    acks = query("SELECT firm_id, received_at FROM replies WHERE firm_id IS NOT NULL AND category='autoack'", ())
    if not acks:
        return {}
    ids = ",".join(sorted({str(int(r["firm_id"])) for r in acks}))
    per_firm: dict[int, list] = {}
    for m in query(f"SELECT m.firm_id, {col} AS variant, COALESCE(m.sent_at, m.created_at) AS t FROM messages m "
                   f"WHERE {where} AND m.firm_id IN ({ids}) ORDER BY m.firm_id, t", ()):
        per_firm.setdefault(m["firm_id"], []).append((m["t"] or "", m["variant"]))
    out: dict[str, int] = {}
    seen: set = set()
    for r in acks:
        before = [x for x in per_firm.get(r["firm_id"], []) if x[0] <= (r["received_at"] or "9999")]
        if not before:
            continue
        t, variant = before[-1]
        if (r["firm_id"], t) in seen:                  # one ack per message, however many the site sent
            continue
        seen.add((r["firm_id"], t))
        out[variant] = out.get(variant, 0) + 1
    return out


def subject_stats(query, dry_run: bool = False) -> dict[str, dict]:
    """{form Subject text: {sent, replied, positive, stops, acks}} (IMP2c, the form subject A/B): same crediting as the
    wording card, keyed by the Subject box text recorded in messages.subject."""
    st = variant_stats(query, dry_run, column="m.subject")
    acks = variant_acks(query, dry_run, column="m.subject")
    for k, v in st.items():
        v["acks"] = acks.get(k, 0)
    return st


def personal_line_stats(query, dry_run: bool = False) -> dict[str, dict]:
    """Ray 03:25: reply rates with vs without the Companies House line, over the messages that can carry it (Ray's
    'pro' first forms; the email lane's first emails). {'form:with'|'form:without'|'email:with'|'email:without':
    {sent, replied, positive, stops, acks}} - same crediting as the wording card."""
    labels = {"form": ("m.variant", FORM_PRO_VARIANTS),
              "email": ("m.body_variant", [*BIG_MANAGER_VARIANTS, *(v + PROPERTIES_SUFFIX for v in BIG_MANAGER_VARIANTS)])}
    out: dict[str, dict] = {}
    for ch, (col, vs) in labels.items():
        expr = (f"(CASE WHEN {col} IN ({','.join(repr(v) for v in vs)}) THEN (CASE WHEN COALESCE(m.personal_line,0)=1 "
                "THEN 'with' ELSE 'without' END) END)")
        st = variant_stats(query, dry_run, channel=ch, column=expr)
        acks = variant_acks(query, dry_run, channel=ch, column=expr)
        for k, v in st.items():
            out[f"{ch}:{k}"] = {**v, "acks": acks.get(k, 0)}
    return out


def variant_groups() -> dict[str, list[str]]:
    """'form:pro' (Ray's live set, 16 Dec), 'rotation:pro', 'form:<angle>', 'rotation' (forms) and 'email:<angle>'
    groups: forms and emails are judged separately. The fact fallback's wordings are their own groups
    ('form:nf:<angle>', 'email:nf:<angle>')."""
    return {"form:pro": list(FORM_PRO_VARIANTS), "rotation:pro": list(ROTATION_PRO_VARIANTS),
            **{f"form:{a}": list(g) for a, g in FORM_VARIANTS.items()}, "rotation": list(ROTATION_VARIANTS),
            **{f"email:{a}": list(g) for a, g in EMAIL_VARIANTS.items()},
            "email:big_managers": list(BIG_MANAGER_VARIANTS),                        # IMP4: the email lane, apart
            "email:portal_users": [v + PROPERTIES_SUFFIX for v in BIG_MANAGER_VARIANTS],
            **{f"form:nf:{a}": [v + NOFACT for v in g] for a, g in FORM_VARIANTS.items()},
            **{f"email:nf:{a}": [v + NOFACT for v in g] for a, g in EMAIL_VARIANTS.items()}}


def best_variants(ctx, min_sends: int = MIN_SENDS_PER_FORM_VARIANT) -> dict[str, dict]:
    """Per group (each angle for forms and for emails, and the rotation): the variant with the best
    interested/approved rate (reply rate breaks ties), only once every variant in the group has min_sends sends.
    {group: {"best": label|None, "stats": {...}}}"""
    stats = {"form": variant_stats(ctx.db.all), "email": variant_stats(ctx.db.all, channel="email")}
    out = {}
    for group, labels in variant_groups().items():
        cs = stats["email" if group.startswith("email:") else "form"]
        st = {v: cs.get(v, {"sent": 0, "replied": 0, "positive": 0, "stops": 0}) for v in labels}
        ready = all(x["sent"] >= min_sends for x in st.values())
        best = max(labels, key=lambda v: (st[v]["positive"] / st[v]["sent"], st[v]["replied"] / st[v]["sent"],
                                          -labels.index(v))) if ready else None
        out[group] = {"best": best, "stats": st}
    return out


def apply_best_variants(ctx, boost: float = 2.0) -> list[str]:
    """For the weekly brain: the winner of each ready group gets weight `boost` (sent about twice as often), the
    others 1.0, so every wording keeps being tested. Returns human-readable changes."""
    keys = {"form": ("forms", "variant_weights"), "email": ("email", "body_variant_weights")}
    weights = {k: dict(ctx.tunables.get(*path, default={}) or {}) for k, path in keys.items()}
    changed = {"form": False, "email": False}
    changes = []
    for group, res in best_variants(ctx).items():
        if not res["best"]:
            continue
        ch = "email" if group.startswith("email:") else "form"
        for v in res["stats"]:
            want = boost if v == res["best"] else 1.0
            if float(weights[ch].get(v, 1.0)) != want:
                weights[ch][v] = want
                changed[ch] = True
                if v == res["best"]:
                    st = res["stats"][v]
                    changes.append(f"{ch} wording '{VARIANT_NAMES.get(v, v)}' favoured "
                                   f"({st['positive']}/{st['sent']} interested or approved)")
    for ch, path in keys.items():
        if changed[ch]:
            ctx.tunables.set(list(path), weights[ch], f"weekly brain: best {ch} wording")
    return changes


def prev_touch(ctx, firm) -> tuple[str | None, date | None, str | None]:
    """(channel, date, email subject) of the firm's first cold touch: ours, or the Dec forms-used list."""
    m = ctx.db.one("SELECT channel, sent_at, subject FROM messages WHERE firm_id=? AND status='sent' "
                   "AND kind IN ('first','prospect') ORDER BY sent_at DESC LIMIT 1", (firm["id"],))
    if m:
        when = parse_utc(m["sent_at"]).date() if m["sent_at"] else None
        return m["channel"], when, m["subject"] if m["channel"] == "email" else None
    h = ctx.db.one("SELECT contacted_on FROM contact_history WHERE domain=? AND source IN "
                   "('forms_used:sent','forms_used:probably_sent') ORDER BY contacted_on DESC LIMIT 1", (firm["domain"],))
    if h:
        return "form", date.fromisoformat(h["contacted_on"][:10]), None
    return None, None, None


def followup_body(ctx, firm, first: str | None, channel: str = "email") -> str:
    ch, when, _ = prev_touch(ctx, firm)
    where = " through your website contact form" if ch == "form" else ""
    month = f" in {MONTHS[when.month - 1]}" if when else ""
    p1 = (f"I sent you a short note{where}{month} about ConstFix Ltd, a London repairs and maintenance contractor. "
          "This is my only follow-up.")
    return compose(first, [p1, ANGLES[angle_of(ctx, firm)][1]], channel)


def rotation_body(ctx, firm, first: str | None, channel: str = "form", line: str | None = None) -> tuple[str, str]:
    """Ray's 2-week form rotation: the same firms again, so the wording changes each round. Honest: it says we got
    in touch before. Round 1 opens with the firm's own fact (fresh eyes may not have seen the first one)."""
    past = ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND channel='form' AND status='sent'",
                         (firm["id"],), 0) + ctx.db.scalar(
        "SELECT COUNT(*) FROM contact_history WHERE domain=? AND channel='form' AND source!='forms_used:worked_not_sent'",
        (firm["domain"],), 0)
    last = max([x for x in (
        ctx.db.scalar("SELECT MAX(substr(sent_at,1,10)) FROM messages WHERE firm_id=? AND channel='form' "
                      "AND status='sent'", (firm["id"],), None),
        ctx.db.scalar("SELECT MAX(contacted_on) FROM contact_history WHERE domain=? AND channel='form' "
                      "AND source!='forms_used:worked_not_sent'", (firm["domain"],), None)) if x] or [""])
    try:
        days = (now_uk(ctx).date() - date.fromisoformat(last[:10])).days
    except ValueError:
        days = None
    # say when, truthfully: the rotation is every 2 weeks, but a firm can come round later than that
    when = ("a couple of weeks ago" if days is not None and days <= 21 else "a few weeks ago"
            if days is not None and days <= 45 else f"in {MONTHS[date.fromisoformat(last[:10]).month - 1]}"
            if days is not None and days <= 300 else "a while ago")
    return rotation_pick(ctx, firm, first, when, line)


# ---- big block managers by email (IMP4, Ray 16 Dec 03:12-03:14: "the ones controlling that many blocks ... a
# professional email with a good signature"). Firms managing 20+ blocks (checker/big_managers.py) get this first email
# from sales@ instead of forms. MEMORY facts only: managing agents across London + the hour around it, services list,
# 24/7 emergency call-out, same price evenings / weekends / bank holidays, SafeContractor + CHAS, fully insured,
# 12-month warranty. No price, no links, no attachments; the full email SIGNATURE (facts.SIGNATURE).
BIG_MANAGER_VARIANTS: dict[str, tuple[str, str]] = {
    "email-big-1": (
        "I'm Ray, Manager at ConstFix Ltd, a London repairs and maintenance contractor working with managing agents "
        "across London and the towns within about an hour of it.",
        "We handle leaks and escape of water, damp and mould, drainage, doors and locks, electrics and fire doors, "
        "with a 24/7 emergency call-out and no extra charge for evenings, weekends or bank holidays. We're "
        "SafeContractor and CHAS accredited, fully insured, and every job comes with a 12-month warranty. Could we be "
        "added to your approved contractor list for the blocks you manage? I'm happy to send our insurance and "
        "accreditation documents."),
}
BIG_MANAGER_SUBJECTS = {"bm-A": "Repairs contractor for your blocks",
                        "bm-B": "Approved contractor enquiry – ConstFix Ltd"}
# Fixflo / Dwellant users that aren't block managers (Ray 16 Dec 03:34): the same email asking about "the properties
# you manage"; subject A says "properties" too. Own labels (…p) so the wording card shows them apart.
PROPERTIES_SUFFIX = "p"
BLOCKS_ASK, PROPERTIES_ASK = "for the blocks you manage?", "for the properties you manage?"
PROPERTIES_SUBJECT_A = "Repairs contractor for your properties"


def _is_big_manager(ctx, firm) -> bool:
    """In the email lane as a big block manager or a Fixflo / Dwellant user (checker/big_managers.lane)."""
    try:
        from leadbot.checker.big_managers import lane
        return (firm["channel"] or "") == "email" and lane(ctx, firm) is not None
    except Exception:          # noqa: BLE001 - no column yet: not a big manager
        return False


def _manages_blocks(ctx, firm) -> bool:
    try:
        from leadbot.checker.big_managers import manages_blocks
        return manages_blocks(ctx, firm)
    except Exception:          # noqa: BLE001 - unknown: "properties" is true of every managing / letting agent
        return False


def big_manager_first(ctx, first: str | None, blocks: bool = True, line: str | None = None,
                      limit: int = 120) -> tuple[str, str]:
    """(body variant label, body) of the email lane's first email (balanced on messages.body_variant). blocks=False:
    the 'properties' wording for Fixflo / Dwellant users that aren't block managers (label + 'p')."""
    label = pick_variant(ctx, list(BIG_MANAGER_VARIANTS), column="body_variant",
                         weights_key=("email", "body_variant_weights"))
    p1, p2 = BIG_MANAGER_VARIANTS[label]
    if not blocks:
        label, p2 = label + PROPERTIES_SUFFIX, p2.replace(BLOCKS_ASK, PROPERTIES_ASK)
    return label, with_block_line(first, p1, p2, "email", line, limit)        # the CH line only if it fits


def pick_big_subject(ctx, blocks: bool = True) -> tuple[str, str]:
    """A/B between Ray's two big-manager subjects: the one with fewer messages so far (balanced, deterministic).
    blocks=False: subject A asks about 'your properties' (label bm-Ap, counted with bm-A for the balance)."""
    def n(*labels):
        return sum(ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE variant=?", (k,), 0) for k in labels)
    counts = {"bm-A": n("bm-A", "bm-A" + PROPERTIES_SUFFIX), "bm-B": n("bm-B")}
    label = min(sorted(BIG_MANAGER_SUBJECTS), key=lambda k: counts[k])
    if label == "bm-A" and not blocks:
        return "bm-A" + PROPERTIES_SUFFIX, PROPERTIES_SUBJECT_A
    return label, BIG_MANAGER_SUBJECTS[label]


def pick_subject(ctx, firm) -> tuple[str, str]:
    """A/B subject: the variant with fewer messages so far (balanced, deterministic)."""
    variants = ctx.tunables.get("email", "subject_variants", default=None) or {"A": "Repairs contractor for {firm}"}
    counts = {k: ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE variant=?", (k,), 0) for k in variants}
    label = min(sorted(variants), key=lambda k: counts[k])
    return label, variants[label].replace("{firm}", short_name(firm["name"]))


def sample_message(firm_name: str, fact: str) -> tuple[str, str]:
    """A normal-looking first email to a fictional firm (placement tests). Returns (subject, body)."""
    body = compose(None, [f"{fact_sentence(fact)} {INTRO}.", " ".join(ANGLES["approved_contractor"])])
    return f"Repairs contractor for {short_name(firm_name)}", body


def write_message(ctx, firm_id: int, kind: str = "first", channel: str = "email", *, contact_id: int | None = None,
                  subject: str | None = None, first_name: str | None = None) -> int:
    """Write and store a message (status 'drafted', or 'blocked' with reasons). Returns the messages.id."""
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if firm is None:
        raise ValueError(f"no firm {firm_id}")
    contact = None
    if contact_id:
        r = ctx.db.one("SELECT * FROM contacts WHERE id=?", (contact_id,))
        contact = dict(r) if r else None
    elif channel == "email":
        contact = pick_contact(ctx, firm_id, for_send=False)
    first = clean_first(first_name) or clean_first(contact["first_name"] if contact else None)
    if first:                                       # BUG2 (16 Dec): a real person's name only ('Hi Tottenham,' never)
        from leadbot.checker.rules import person_first_name, place_names
        first = person_first_name(first, contact["email"] if contact else None, place_names(ctx))
    max_words = int(ctx.limits.get("email", "max_body_words", default=120))
    problems: list[str] = []
    variant = body_variant = None
    big = kind == "first" and channel == "email" and _is_big_manager(ctx, firm)   # IMP4: Ray's big-manager email
    nofact = kind == "first" and (big or is_fact_fallback(ctx, firm))   # verified with no quotable fact (agent 13)
    line = None                                     # Ray 03:25: the Companies House block-count line
    if kind == "first" and ((channel == "email" and big) or (channel == "form" and _message_set(ctx) == "pro")):
        line = block_count_line(ctx, firm)
    elif kind == "rotation" and channel == "form" and rotation_line_on(ctx):      # BLOCKLINE: OFF by default
        line = block_count_line(ctx, firm)
    sub = kind != "apology" and (firm["segment"] or "") == "subcontract_partner"
    if kind == "apology":
        body = compose(first, [APOLOGY], channel, opt_out=False)
        subj = subject or "Sorry for the unwanted email"
        check = check_text(body, "", first_email=False, require_opt_out=False, max_words=None)
    else:
        if sub:         # LEAD3: Ray's subcontract text only (approved 17 Dec 14:28 UK), never the property wording
            from leadbot.checker.subcontract import sending_allowed
            body = compose(first if channel == "email" else None, list(SUBCONTRACT_DRAFT), channel)
            variant = body_variant = SUBCONTRACT_VARIANT
            subj = subject or FORM_SUBJECT_DEFAULT
            line = None
            if not sending_allowed(ctx):
                problems.append("subcontract lane is off (switch off, or the wording is not the text Ray approved)")
            if kind != "first":
                problems.append("subcontract lane: first message only")
        elif kind == "rotation":
            variant, body = rotation_body(ctx, firm, first, channel, line)
            subj = subject or (form_subject(ctx) if channel == "form" else pick_subject(ctx, firm)[1])
        elif kind == "followup":
            body = followup_body(ctx, firm, first, channel)
            prev_subject = prev_touch(ctx, firm)[2]
            subj = subject or prev_subject or ""
            if not subj:
                variant, subj = pick_subject(ctx, firm)
        else:
            if nofact:
                pass                # the no-fact wording has no firm-specific sentence to check
            elif not (firm["fact_text"] or "").strip():
                problems.append("no personal fact from the firm's own site")
            elif not fact_sentence(firm["fact_text"]):
                problems.append("fact doesn't read cleanly after 'I saw that' (needs re-check)")
            elif bad_fact(firm["fact_text"]) or bad_fact(firm["fact_quote"] or ""):
                problems.append(f"fact looks like {why_bad_fact(firm['fact_text']) or why_bad_fact(firm['fact_quote'])} "
                                "(boilerplate, a person, an address, a listing or fluff; needs re-check)")
            if not nofact and ctx.limits.get("contact_rules", "require_fact_quote", default=True) \
                    and not (firm["fact_quote"] or "").strip():
                problems.append("no exact quote backing the fact (no quote, no send)")
            if channel == "form":
                variant, body = form_first(ctx, firm, first, nofact=nofact, line=line)
                subj = subject or form_subject(ctx)       # IMP2c: the text the form's Subject box really gets
            else:
                blocks = big and _manages_blocks(ctx, firm)    # Ray 03:34: "properties" for non-block firms
                if big:
                    body_variant, body = big_manager_first(ctx, first, blocks, line, email_line_limit(ctx))
                else:
                    body_variant, body = email_first(ctx, firm, first, max_words, nofact=nofact)
                if subject:
                    subj = subject
                else:
                    variant, subj = pick_big_subject(ctx, blocks) if big else pick_subject(ctx, firm)
        ai_used = False
        if kind == "first" and not sub and not (line and line in body) and (
                (channel == "form" and variant in FORM_PRO_VARIANTS) or (channel == "email" and big)):
            # CONV1 (Ray 16 Dec 16:00, BUILT OFF): Claude's one true sentence about the firm from its own cached site,
            # right after Ray's intro; any guard failure -> Ray's message exactly as before (ai_line.py)
            from . import ai_line
            if ai_line.enabled(ctx):
                if channel == "form":
                    p1, p2 = FORM_PRO_VARIANTS[variant]
                    lim, who = FORM_MAX_WORDS_WITH_LINE, None
                else:
                    base = (body_variant or "").removesuffix(PROPERTIES_SUFFIX)
                    p1, p2 = BIG_MANAGER_VARIANTS.get(base, (None, None))
                    if p2 and (body_variant or "").endswith(PROPERTIES_SUFFIX):
                        p2 = p2.replace(BLOCKS_ASK, PROPERTIES_ASK)
                    lim, who = email_line_limit(ctx), first
                if p1 and p2:
                    ai_body, ai_why = ai_line.apply(ctx, firm, p1, p2, channel, lim, first=who)
                    if ai_body:
                        body, ai_used = ai_body, True
                    else:
                        ctx.db.log_event("ai_line_skipped", firm_id, "outreach_mail", {"why": ai_why[:120]})
        if channel == "form":
            check = check_form_message(body)
            problems += [p for p in check_text("", subj, require_signature=False, require_opt_out=False,
                                               max_words=None).problems if p.startswith("subject")]
        else:
            check = check_text(body, subj, first_email=(kind == "first"),
                               max_words=SUBCONTRACT_MAX_WORDS if sub else
                               email_line_limit(ctx) if line and line in body else max_words)
        limit = FORM_MAX_WORDS if channel == "form" and kind in ("first", "rotation") else max_words
        if sub:
            limit = SUBCONTRACT_MAX_WORDS
        if (line and line in body) or ai_used:          # the CH line's (or the AI line's) own room (16 Dec)
            limit = FORM_MAX_WORDS_WITH_LINE if channel == "form" else email_line_limit(ctx)
        if words_before_signoff(body) > limit:
            problems.append(f"over {limit} words before the sign-off")
    problems += check.problems
    status = "blocked" if problems else "drafted"
    if channel == "form" and kind in ("first", "rotation"):
        body_variant = variant                          # forms: the wording label is the variant
    personal = 1 if line and line in body else 0
    if kind != "apology" and ai_used:                   # CONV1: compared with Ray's pro set in the variant reports
        body_variant, personal = "ai-line", 2
    mid = ctx.db.insert(
        "INSERT INTO messages(firm_id, contact_id, channel, kind, subject, body, variant, body_variant, status, "
        "blocked_reason, created_at, fact_fallback, personal_line) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (firm_id, contact["id"] if contact else None, channel, kind, subj, body, variant, body_variant, status,
         "; ".join(dict.fromkeys(problems)) or None, utc_str(now_uk(ctx)), 1 if nofact else 0, personal))
    if problems:
        ctx.db.log_event("message_blocked", firm_id, "outreach_mail", {"message_id": mid, "problems": problems})
    return mid
