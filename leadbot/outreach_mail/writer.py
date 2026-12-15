"""write_message: short, true, plain-text first emails, follow-ups, apologies and form messages.

Deterministic templates built only from leadbot.facts; the LLM (if configured) may only smooth the fact sentence,
and every message must pass the phrase checker or it is stored as 'blocked' with the reasons.
"""
from __future__ import annotations

import re
from datetime import date

from leadbot.facts import (MAY_NAME_CLIENTS, OPT_OUT_LINE, SIGN_OFF, SIGNATURE, check_form_message,
                           check_text)

from .common import now_uk, parse_utc, pick_contact, utc_str

FORM_SIGN = "Ray, ConstFix Ltd"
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
    return re.sub(r"[\s,]+(?:ltd\.?|limited|llp|plc)$", "", (name or "").strip(), flags=re.I).strip()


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
                     sentence, max_tokens=120, purpose="smooth_fact")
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
    fact = _smooth(ctx, fact_sentence(firm["fact_text"]))
    c = MAY_NAME_CLIENTS[:4]
    with_clients = f"{INTRO} already working for {', '.join(c[:-1])} and {c[-1]}."
    body = ""
    for intro, what in ((with_clients, line), (INTRO + ".", line), (INTRO + ".", "")):
        body = compose(first, [f"{fact} {intro}".strip(), f"{what} {ask}".strip()], channel)
        if words_before_signoff(body) <= max_words:
            break
    return body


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


def rotation_body(ctx, firm, first: str | None, channel: str = "form") -> str:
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
    line, ask = ANGLES[angle_of(ctx, firm)]
    c = MAY_NAME_CLIENTS[:4]
    clients = f"{', '.join(c[:-1])} and {c[-1]}"
    fact = fact_sentence(firm["fact_text"]) if (firm["fact_text"] or "").strip() else ""
    variants = [
        [f"I got in touch through your website {when} and wanted to make sure it reached the right "
         f"person. {INTRO}, already working for {clients}.", f"{line} {ask}"],
        [f"{fact} {INTRO}. We wrote before, so apologies if this has already reached you.".strip(),
         f"We already work for {clients}. {ask}"],
        [f"A short note again from ConstFix Ltd, a London repairs and maintenance contractor already working for "
         f"{clients}.", f"{line} {ask}"],
    ]
    if not fact:
        variants.pop(1)
    return compose(first, variants[past % len(variants)], channel)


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
    max_words = int(ctx.limits.get("email", "max_body_words", default=120))
    problems: list[str] = []
    variant = None
    if kind == "apology":
        body = compose(first, [APOLOGY], channel, opt_out=False)
        subj = subject or "Sorry for the unwanted email"
        check = check_text(body, "", first_email=False, require_opt_out=False, max_words=None)
    else:
        if kind == "rotation":
            body = rotation_body(ctx, firm, first, channel)
            variant, subj = pick_subject(ctx, firm)
            subj = subject or subj
        elif kind == "followup":
            body = followup_body(ctx, firm, first, channel)
            prev_subject = prev_touch(ctx, firm)[2]
            subj = subject or prev_subject or ""
            if not subj:
                variant, subj = pick_subject(ctx, firm)
        else:
            if not (firm["fact_text"] or "").strip():
                problems.append("no personal fact from the firm's own site")
            elif not fact_sentence(firm["fact_text"]):
                problems.append("fact doesn't read cleanly after 'I saw that' (needs re-check)")
            if ctx.limits.get("contact_rules", "require_fact_quote", default=True) and not (firm["fact_quote"] or "").strip():
                problems.append("no exact quote backing the fact (no quote, no send)")
            body = first_body(ctx, firm, first, channel, max_words)
            if subject:
                subj = subject
            else:
                variant, subj = pick_subject(ctx, firm)
        if channel == "form":
            check = check_form_message(body)
            problems += [p for p in check_text("", subj, require_signature=False, require_opt_out=False,
                                               max_words=None).problems if p.startswith("subject")]
        else:
            check = check_text(body, subj, first_email=(kind == "first"), max_words=max_words)
        if words_before_signoff(body) > max_words:
            problems.append(f"over {max_words} words before the sign-off")
    problems += check.problems
    status = "blocked" if problems else "drafted"
    mid = ctx.db.insert(
        "INSERT INTO messages(firm_id, contact_id, channel, kind, subject, body, variant, status, blocked_reason, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (firm_id, contact["id"] if contact else None, channel, kind, subj, body, variant, status,
         "; ".join(dict.fromkeys(problems)) or None, utc_str(now_uk(ctx))))
    if problems:
        ctx.db.log_event("message_blocked", firm_id, "outreach_mail", {"message_id": mid, "problems": problems})
    return mid
