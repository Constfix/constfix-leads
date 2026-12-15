"""Warm leads: firms that really replied, tracked until they approve us (or we lose them).

Forms and emails bring replies. This module turns them into "you're on our approved list" and jobs by keeping
Ray on top of every live conversation. It never sends anything cold and never sends anything on its own:

- stage of each warm lead, worked out from the replies table (real replies only: no bounces, out-of-office,
  automatic acknowledgements or newsletters), what we sent back, Ray's Telegram outcome buttons and his own
  sales@ Sent mail (contact_history channel 'email_ray', when ray_sync has filled it):
      new -> waiting_on_us -> waiting_on_them -> onboarding -> approved / lost
- nudges for Ray (Telegram, once each):
      * a reply has waited on us for more than 24 working hours (weekend hours don't count): reminder, with the
        'Send draft' button when a draft is waiting
      * we've waited on them for 5 working days: offer a polite follow-up DRAFT. It is only made when Ray taps the
        button, lands in sales@ Drafts (the existing draft mechanism), and Ray sends it himself from Gmail.
- onboarding: supplier portals, PQQs and supplier forms found in replies become 'portal' tasks in Ray's queue
  (MEMORY: Ray signs up to portals and accepts terms himself), and when a firm asks for documents Ray gets the
  checklist of what to attach, pre-filled with the facts in docs/MEMORY.md only.

Never contacts anyone on the do-not-contact list; nothing here is cold outreach.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from .db import norm_domain
from .facts import SIGN_OFF, SIGNATURE, check_text
from .outreach_mail.common import (FREEMAIL, UK, build_email, find_folder, imap_close, imap_open, now_uk,
                                   parse_utc, utc_str)

STAGES = ("new", "waiting_on_us", "waiting_on_them", "onboarding", "approved", "lost")
STAGE_LABEL = {"new": "new", "waiting_on_us": "waiting on us", "waiting_on_them": "waiting on them",
               "onboarding": "onboarding", "approved": "approved us", "lost": "lost"}
NOT_REAL = ("bounce", "ooo", "autoack", "newsletter")     # automatic mail is never a conversation
LOST_CATS = ("stop", "complaint")
APPROVED_OUTCOMES = ("approved", "added_to_list")
LOST_OUTCOMES = ("not_interested", "wrong_contact")
OUR_REPLY_STATUSES = ("sent", "dry_run")                  # messages kind='reply' / 'warm_followup' that went out

NUDGE_US_HOURS = 24          # working hours a reply may wait on us before Ray is reminded
NUDGE_THEM_DAYS = 5          # working days we wait on them before offering a follow-up draft
QUIET_LOST_DAYS = 20         # working days of silence after a follow-up was offered -> 'lost' (label only)
ONBOARDING_REMIND_DAYS = 3   # working days an open portal task may sit before one reminder
LOOKBACK_DAYS = 180          # warm leads older than this are ignored
GMAIL_DRAFTS = "https://mail.google.com/mail/?authuser=sales@constfix.co.uk#drafts"

# ------------------------------------------------------------------ supplier portals and onboarding signals
# (name, url pattern, note for Ray). Notes come from docs/MEMORY.md (section 3/4 'Supplier portals').
PORTALS: tuple[tuple[str, str, str], ...] = (
    ("Fixflo", r"[a-z0-9-]+\.fixflo\.com", "jobs and quotes come through Fixflo (as with ELM Group and Reactik)"),
    ("Delta eSourcing", r"delta-esourcing\.com", ""),
    ("Atamis", r"[a-z0-9-]*\.?atamis\.co\.uk|atamis\.com", ""),
    ("In-Tend", r"in-tend(?:host)?\.co\.uk|intendhost\.co\.uk", ""),
    ("ProContract", r"procontract\.due-north\.com|due-north\.com", ""),
    ("Constructionline", r"constructionline\.co\.uk", "paid membership: you skipped it before (MEMORY)"),
    ("CHAS", r"\bchas\.co\.uk", "we're already CHAS accredited (CHAS-29025871): usually they just need our certificate"),
    ("SafeContractor", r"safecontractor\.com", "we're already SafeContractor accredited (UP0952): usually they just "
                                               "need our certificate"),
    ("SSIP Portal", r"ssip-?portal\.org\.uk|ssip\.org\.uk", "search 'Constfix' there to show our accreditations"),
    ("Achilles", r"achilles\.com", ""),
    ("Avetta", r"avetta\.com", ""),
    ("Alcumus", r"alcumus\.com", ""),
    ("Builders' Profile", r"buildersprofile\.co\.uk", ""),
    ("SMAS Worksafe", r"smasltd\.com|smas\.co\.uk", ""),
    ("Acclaim", r"acclaimaccreditation\.co\.uk", ""),
    ("Jaggaer", r"jaggaer\.com|bravosolution\.co\.uk", ""),
    ("Proactis", r"proactis\.com|proactisplatform\.com", ""),
    ("SAP Ariba", r"ariba\.com", ""),
    ("Coupa", r"coupahost\.com|coupa\.com", ""),
    ("Arthur Online", r"arthuronline\.co\.uk", ""),
)
_PORTAL_RX = [(n, re.compile(p, re.I), note) for n, p, note in PORTALS]
_URL = re.compile(r"https?://[^\s<>\"')\]]+|\bwww\.[^\s<>\"')\]]+", re.I)
_FORM_HOSTS = re.compile(r"forms\.office\.com|forms\.gle|docs\.google\.com/forms|jotform|typeform\.com|"
                         r"forms\.microsoft\.com|surveymonkey", re.I)
# A link counts as a supplier sign-up when its address says so.
_SUPPLIER_URL = re.compile(r"(?:supplier|contractor|vendor|subcontractor)s?[-_/]?(?:registration|register|"
                           r"application|apply|onboarding|portal|form|signup|sign-up)|"
                           r"(?:registration|register|apply|onboarding)[-_/](?:supplier|contractor|vendor)", re.I)
ONBOARDING_TEXT = re.compile(
    r"\bPQQ\b|pre-?qualification(?: questionnaire)?|supplier (?:form|registration|application|questionnaire|"
    r"onboarding|pack|set[- ]?up)|new supplier|contractor (?:application|form|questionnaire|registration|"
    r"onboarding|pack)|approved contractor (?:form|application)|sub-?contractor (?:agreement|application|form)|"
    r"onboarding (?:form|pack|process)|register (?:on|with|via) our (?:portal|system|supplier)|"
    r"(?:complete|fill in|fill out|return) (?:the|our|this|the attached) (?:form|questionnaire|application)",
    re.I)
DOC_ASK = re.compile(r"insurance|certificate|\bcerts?\b|accreditation|\bchas\b|safe\s?contractor|\bssip\b|"
                     r"capability|h\s?&\s?s|health (?:and|&) safety|waste carrier|\brams\b|risk assessments?|"
                     r"method statements?|documents?|paperwork|\bpolicy\b|references?|bank details|\bvat\b|\butr\b",
                     re.I)


# ------------------------------------------------------------------ time helpers (weekends don't count)
def _uk(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        if len(ts) == 10:                                   # a plain date (contact_history.contacted_on)
            d = datetime.strptime(ts, "%Y-%m-%d")
            return datetime(d.year, d.month, d.day, 23, 59, tzinfo=UK)
        return parse_utc(ts).astimezone(UK)
    except ValueError:
        return None


def working_hours_between(a: datetime, b: datetime) -> float:
    """Hours from a to b, counting Monday-Friday only (Friday 16:00 -> Monday 16:00 = 24 h)."""
    if b <= a:
        return 0.0
    a, b = a.astimezone(UK), b.astimezone(UK)
    total, cur = 0.0, a
    while cur < b:
        nxt = min(b, (cur + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0))
        if cur.weekday() < 5:
            total += (nxt - cur).total_seconds() / 3600
        cur = nxt
    return total


def working_days_between(a: datetime, b: datetime) -> int:
    """Weekdays after a's date, up to and including b's date."""
    da, db_ = a.astimezone(UK).date(), b.astimezone(UK).date()
    n, d = 0, da + timedelta(days=1)
    while d <= db_:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return n


def _fmt_wait(hours: float) -> str:
    return f"{int(hours)} working hours" if hours < 48 else f"{hours / 24:.0f} working days"


# ------------------------------------------------------------------ text scanning
def detect_portals(text: str) -> list[dict]:
    """Supplier portals / sign-up links in a reply. -> [{'name', 'url', 'note'}] (deduped, in order)."""
    out: list[dict] = []
    seen: set[str] = set()
    text = text or ""
    urls = [u.rstrip(".,;:") for u in _URL.findall(text)]
    for u in urls:
        hit = next(((n, note) for n, rx, note in _PORTAL_RX if rx.search(u)), None)
        if hit is None and (_SUPPLIER_URL.search(u) or (_FORM_HOSTS.search(u) and ONBOARDING_TEXT.search(text))):
            hit = ("supplier sign-up form" if _FORM_HOSTS.search(u) else "supplier registration page", "")
        if hit and hit[0] + u not in seen:
            seen.add(hit[0] + u)
            out.append({"name": hit[0], "url": u if u.lower().startswith("http") else "https://" + u, "note": hit[1]})
    for n, rx, note in _PORTAL_RX:                   # portal named without a link ("please register on Fixflo")
        if n not in {p["name"] for p in out} and re.search(r"\b" + re.escape(n) + r"\b", text, re.I) and \
                re.search(r"regist|sign up|join|portal|account|onboard", text, re.I) and \
                n not in ("CHAS", "SafeContractor", "SSIP Portal"):
            out.append({"name": n, "url": None, "note": note})
    return out


def onboarding_signals(text: str) -> list[str]:
    return sorted({m.group(0).strip().lower() for m in ONBOARDING_TEXT.finditer(text or "")})


# Every fact below is copied word for word from docs/MEMORY.md (line numbers as of 15 Dec); a test checks each one
# is still there. Items with an expiry date are always flagged 'check this is still current'.
DOC_FACTS = {
    "insurance": "£5m public liability, £10m employers' liability (Zurich), PL to 04/07/2027. PI is £100k.",   # l.34
    "chas": "CHAS (CHAS-29025871)",                                                                          # l.33
    "safecontractor": "SafeContractor (cert UP0952)",                                                        # l.33
    "accreditation_expiry": "valid to 01/04/2027",                                                           # l.33
    "ssip": "Public check: SSIP Portal search \"Constfix\".",                                                 # l.33
    "pack": "constfix.co.uk/wp-content/uploads/2026/12/ConstFix-contractor-pack.zip",                        # l.77
    "company": "company no. 12550743",                                                                       # l.28
    "office": "71-75 Shelton Street, London WC2H 9JQ",                                                       # l.28
}
EXPIRIES = {"insurance": (2027, 7, 4), "chas": (2027, 4, 1), "safecontractor": (2027, 4, 1)}   # from DOC_FACTS


def _expiry_note(key: str, today_) -> str:
    y, m, d = EXPIRIES[key]
    exp = datetime(y, m, d).date()
    if today_ and today_ > exp:
        return f" ⚠️ EXPIRED {exp:%d/%m/%Y}: renew before sending"
    if today_ and (exp - today_).days <= 60:
        return f" ⚠️ expires {exp:%d/%m/%Y}: check this is still current"
    return " (check this is still current)"


def checklist(text: str = "", firm_name: str = "", today_=None) -> str:
    """What Ray attaches when a firm asks for documents. Facts from docs/MEMORY.md only, word for word.
    Never contains bank, VAT or UTR details (MEMORY: Ray types those himself)."""
    t = text or ""

    def asked(rx: str) -> bool:
        return bool(re.search(rx, t, re.I))

    def box(rx: str) -> str:
        return "☑" if asked(rx) else "☐"

    f = DOC_FACTS
    lines = [f"📎 Documents for {firm_name or 'this firm'} (from MEMORY; ☑ = they asked for it):",
             box(r"capabilit") + " Capability statement",
             box(r"insur|liabilit|indemnity") + " Insurance certificate 2026-27: " + f["insurance"] +
             _expiry_note("insurance", today_),
             box(r"chas|accredit|ssip|certif") + f" CHAS certificate: {f['chas']}, {f['accreditation_expiry']}" +
             _expiry_note("chas", today_),
             box(r"safe\s?contractor|accredit|ssip|certif") + f" SafeContractor certificate: {f['safecontractor']}, "
             f"{f['accreditation_expiry']}" + _expiry_note("safecontractor", today_),
             "   " + f["ssip"]]
    if asked(r"h\s?&\s?s|health (?:and|&) safety|\bpolicy\b"):
        lines.append("☑ H&S Policy (on request)")
    if asked(r"waste"):
        lines.append("☑ Waste carrier licence (on request)")
    lines.append(f"🔗 Public contractor pack (no Ray number): {f['pack']}")
    lines.append(f"Known details: ConstFix Ltd, {f['company']}, registered office {f['office']}")
    ray_only = []
    if asked(r"\brams\b|risk assessments?|method statements?"):
        ray_only.append("RAMS / method statements (not in our document list)")
    if asked(r"references?"):
        ray_only.append("references (ask the client first)")
    if asked(r"bank|\bvat\b|\butr\b|sort code|account (?:number|details)|payment details"):
        ray_only.append("bank, VAT or UTR details: you fill these in yourself (never kept here)")
    if asked(r"terms|agreement|contract|sign"):
        ray_only.append("terms or agreements to sign (your decision)")
    if ray_only:
        lines.append("✋ Only you: " + "; ".join(ray_only))
    return "\n".join(lines)


# ------------------------------------------------------------------ stage of one warm lead
def _real_replies(ctx, firm_id: int) -> list:
    return ctx.db.all(f"SELECT * FROM replies WHERE firm_id=? AND received_at IS NOT NULL "
                      f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_REAL))}) "
                      f"ORDER BY received_at, id", (firm_id, *NOT_REAL))


def _our_answers(ctx, firm, inbound) -> list[datetime]:
    """Times we answered: replies sent from the bot, Ray's own sales@ mail (ray_sync), or 'answered' taps."""
    db, out = ctx.db, []
    for m in db.all("SELECT sent_at FROM messages WHERE firm_id=? AND kind IN ('reply','warm_followup') "
                    f"AND status IN ({','.join('?' * len(OUR_REPLY_STATUSES))}) AND sent_at IS NOT NULL",
                    (firm["id"], *OUR_REPLY_STATUSES)):
        t = _uk(m["sent_at"])
        if t:
            out.append(t)
    domains = {d for d in (firm["domain"], norm_domain(firm["website"] or "")) if d}
    domains |= {r["from_addr"].split("@")[-1].lower() for r in inbound
                if r["from_addr"] and "@" in r["from_addr"] and r["from_addr"].split("@")[-1].lower() not in FREEMAIL}
    for d in domains:
        for h in db.all("SELECT contacted_on FROM contact_history WHERE domain=? AND channel='email_ray'", (d,)):
            t = _uk(h["contacted_on"])
            if t:
                out.append(t)
    for r in inbound:                                     # Ray tapped 'Answered' (or sent the bot's draft)
        v = db.kv_get(f"warm_answered:{r['id']}")
        t = _uk(v) if v else None
        if t:
            out.append(t)
    return sorted(out)


def _manual(ctx, firm_id: int) -> dict | None:
    v = ctx.db.kv_get(f"warm_set:{firm_id}")
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def _suppressed_not_approved(ctx, firm) -> bool:
    for kind, val in (("domain", firm["domain"]), ("name", (firm["name"] or "").strip().lower())):
        if not val:
            continue
        for r in ctx.db.all("SELECT source, reason FROM suppression WHERE kind=? AND value=?",
                            (kind, norm_domain(val) or val if kind == "domain" else val)):
            if r["source"] != "approved" and "approved" not in (r["reason"] or "").lower():
                return True
    return False


def stage_of(ctx, firm_id: int) -> dict | None:
    """Where one warm lead stands. None if the firm never really replied."""
    db = ctx.db
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    inbound = _real_replies(ctx, firm_id) if firm else []
    if not firm or not inbound:
        return None
    now = now_uk(ctx)
    last_in_row = inbound[-1]
    last_in = _uk(last_in_row["received_at"])
    answers = _our_answers(ctx, firm, inbound)
    last_out = answers[-1] if answers else None
    outcomes = [r["outcome"] for r in db.all("SELECT outcome FROM outcomes WHERE firm_id=? ORDER BY ts, id",
                                             (firm_id,))]
    cats = [r["category"] or "other" for r in inbound]
    text = "\n".join(f"{r['subject'] or ''}\n{r['snippet'] or ''}" for r in inbound)
    stored = db.kv_get(f"warm_onb:{firm_id}")
    onb = json.loads(stored) if stored else {}
    portals = onb.get("portals") or detect_portals(text)
    signals = onb.get("signals") or onboarding_signals(text)
    info = {"firm_id": firm_id, "name": firm["name"], "domain": firm["domain"], "first_reply": inbound[0]["received_at"],
            "last_in": last_in_row["received_at"], "last_in_reply_id": last_in_row["id"],
            "last_category": cats[-1], "snippet": (last_in_row["snippet"] or "")[:160],
            "last_out": utc_str(last_out) if last_out else None, "replies": len(inbound),
            "portals": portals, "signals": signals, "reason": ""}
    manual = _manual(ctx, firm_id)
    stage = None
    if firm["status"] == "approved" or "approved" in cats or any(o in APPROVED_OUTCOMES for o in outcomes) or \
            (manual and manual.get("stage") == "approved"):
        stage, info["reason"] = "approved", "they approved us"
    elif any(c in LOST_CATS for c in cats) or firm["status"] in ("dnc", "excluded") or \
            (outcomes and outcomes[-1] in LOST_OUTCOMES) or (manual and manual.get("stage") == "lost") or \
            _suppressed_not_approved(ctx, firm):
        stage, info["reason"] = "lost", ("asked us to stop" if any(c in LOST_CATS for c in cats) else
                                         "marked lost" if manual else "not interested / do-not-contact")
    waiting_us = last_out is None or (last_in is not None and last_in > last_out)
    if waiting_us:
        info["waiting_hours"] = round(working_hours_between(last_in, now), 1) if last_in else 0.0
    else:
        info["waiting_days"] = working_days_between(last_out, now)
    if stage is None:
        if portals or signals or (manual and manual.get("stage") == "onboarding"):
            stage = "onboarding"
        elif last_out is None:
            stage = "new"
        elif waiting_us:
            stage = "waiting_on_us"
        else:
            stage = "waiting_on_them"
            offered = db.kv_get(f"warm_offer:{firm_id}")
            if offered and working_days_between(_uk(offered) or now, now) >= QUIET_LOST_DAYS:
                stage, info["reason"] = "lost", f"no answer for {QUIET_LOST_DAYS}+ working days after a follow-up"
    info["stage"] = stage
    info["waiting_on"] = None if stage in ("approved", "lost") else ("us" if waiting_us else "them")
    info["next_action"] = _next_action(info)
    return info


def _next_action(i: dict) -> str:
    st = i["stage"]
    if st == "approved":
        return "on their list: invoice/job details as they come"
    if st == "lost":
        return "nothing (" + (i.get("reason") or "lost") + ")"
    if st == "onboarding":
        names = ", ".join(p["name"] for p in i["portals"]) or "their supplier form/PQQ"
        return f"complete {names}" + (" and answer them" if i["waiting_on"] == "us" else "")
    if i["waiting_on"] == "us":
        return "answer them (draft in sales@ Drafts)" if i["last_category"] not in ("other", "question") else "answer them"
    return "wait; a follow-up draft is offered after 5 working days"


# ------------------------------------------------------------------ all warm leads
def _warm_firm_ids(ctx) -> list[int]:
    since = utc_str(now_uk(ctx) - timedelta(days=LOOKBACK_DAYS))
    return [r["firm_id"] for r in ctx.db.all(
        f"SELECT DISTINCT firm_id FROM replies WHERE firm_id IS NOT NULL AND received_at >= ? "
        f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_REAL))}) ORDER BY firm_id",
        (since, *NOT_REAL))]


def leads(ctx, stages: tuple[str, ...] | None = None) -> list[dict]:
    """Every warm lead (for the dashboard), most urgent first."""
    rows = [s for fid in _warm_firm_ids(ctx) if (s := stage_of(ctx, fid))]
    if stages:
        rows = [r for r in rows if r["stage"] in stages]
    order = {"new": 0, "waiting_on_us": 1, "onboarding": 2, "waiting_on_them": 3, "approved": 4, "lost": 5}
    rows.sort(key=lambda r: (order[r["stage"]], -(r.get("waiting_hours") or 0), -(r.get("waiting_days") or 0)))
    return rows


list_leads = leads


def summary(ctx) -> str:
    """One line for the daily report."""
    rows = leads(ctx)
    if not rows:
        return "🤝 Warm leads: none yet"
    n = {s: sum(r["stage"] == s for r in rows) for s in STAGES}
    parts = [f"{n[s]} {STAGE_LABEL[s]}" for s in STAGES if n[s]]
    us = [r for r in rows if r["waiting_on"] == "us" and r["stage"] not in ("approved", "lost")]
    line = "🤝 Warm leads: " + " · ".join(parts)
    if us:
        oldest = max(us, key=lambda r: r.get("waiting_hours") or 0)
        line += f" · oldest waiting on us: {oldest['name']} ({_fmt_wait(oldest.get('waiting_hours') or 0)})"
    return line


# ------------------------------------------------------------------ hooks: a new real reply arrived
def on_reply(ctx, reply_id: int, full_text: str = "") -> dict:
    """Call right after a real (lead) reply is stored, with its full cleaned text (portal links often sit below
    the 500-character snippet). Queues portal tasks and sends Ray the document checklist when asked."""
    db = ctx.db
    r = db.one("SELECT * FROM replies WHERE id=?", (reply_id,))
    if not r or not r["firm_id"] or (r["category"] or "other") in NOT_REAL + LOST_CATS:
        return {}
    db.kv_set(f"warm_scanned:{reply_id}", "1")
    firm = db.one("SELECT * FROM firms WHERE id=?", (r["firm_id"],))
    text = f"{r['subject'] or ''}\n{full_text or r['snippet'] or ''}"
    portals, signals = detect_portals(text), onboarding_signals(text)
    out = {"portals": portals, "signals": signals, "checklist": False, "tasks": 0}
    if portals or signals:
        prev = json.loads(db.kv_get(f"warm_onb:{r['firm_id']}") or "{}")
        merged = {"portals": prev.get("portals", []) + [p for p in portals if p not in prev.get("portals", [])],
                  "signals": sorted(set(prev.get("signals", [])) | set(signals)), "reply_id": reply_id,
                  "ts": utc_str(now_uk(ctx))}
        db.kv_set(f"warm_onb:{r['firm_id']}", json.dumps(merged))
        name = firm["name"] if firm else r["from_addr"]
        for p in portals or [{"name": "their supplier form / PQQ", "url": None, "note": ""}]:
            title = f"Register on {p['name']} for {name}"
            detail = ("They asked us to sign up / fill in their supplier paperwork. MEMORY: you sign up to portals "
                      "and accept terms yourself." + (f" Note: {p['note']}." if p.get("note") else "") +
                      (f" Their words: {', '.join(signals[:3])}." if signals else ""))
            db.queue_for_ray("portal", title, detail, p.get("url"), firm_id=r["firm_id"])
            out["tasks"] += 1
        db.log_event("warm_onboarding", r["firm_id"], "warm", {"reply_id": reply_id,
                                                               "portals": [p["name"] for p in portals],
                                                               "signals": signals[:5]})
    if (r["category"] in ("certs", "interested") or signals) and DOC_ASK.search(text) and \
            not db.kv_get(f"warm_checklist:{reply_id}"):
        db.kv_set(f"warm_checklist:{reply_id}", utc_str(now_uk(ctx)))
        ctx.notifier.send(checklist(text, firm["name"] if firm else "", now_uk(ctx).date()))
        out["checklist"] = True
    return out


# ------------------------------------------------------------------ the periodic job (nudges)
def run(ctx) -> dict:
    """Every ~30 minutes in working hours: scan new replies, remind Ray, offer follow-up drafts. Sends Telegram
    messages to Ray only; never emails anyone."""
    out = {"leads": 0, "nudged_us": 0, "offered_followup": 0, "onboarding_reminders": 0, "scanned": 0}
    if getattr(ctx, "paused", False):
        return {**out, "note": "paused"}
    db, now = ctx.db, now_uk(ctx)
    for r in db.all(f"SELECT id FROM replies WHERE firm_id IS NOT NULL AND received_at >= ? "
                    f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_REAL + LOST_CATS))})",
                    (utc_str(now - timedelta(days=LOOKBACK_DAYS)), *NOT_REAL, *LOST_CATS)):
        if not db.kv_get(f"warm_scanned:{r['id']}"):
            on_reply(ctx, r["id"])
            out["scanned"] += 1
    for lead in leads(ctx):
        out["leads"] += 1
        if lead["stage"] in ("approved", "lost"):
            continue
        fid = lead["firm_id"]
        if lead["waiting_on"] == "us" and (lead.get("waiting_hours") or 0) > NUDGE_US_HOURS:
            key = f"warm_nudge_us:{lead['last_in_reply_id']}"
            if not db.kv_get(key):
                db.kv_set(key, utc_str(now))
                _nudge_us(ctx, lead)
                out["nudged_us"] += 1
        elif lead["waiting_on"] == "them" and (lead.get("waiting_days") or 0) >= NUDGE_THEM_DAYS:
            key = f"warm_offer:{fid}"
            last = db.kv_get(key)
            if (not last or (lead["last_out"] and last < lead["last_out"])) and \
                    not db.kv_get(f"warm_skip:{fid}:{lead['last_out']}"):
                db.kv_set(key, utc_str(now))
                ctx.notifier.send(
                    f"🤝 {lead['name']} hasn't answered for {lead['waiting_days']} working days "
                    f"(last from them: “{lead['snippet'][:100]}”). Want a short follow-up draft in sales@ Drafts? "
                    "You send it yourself from Gmail.",
                    buttons=[[("📝 Make follow-up draft", f"warm_draft:{fid}"), ("✖ Leave it", f"warm_skip:{fid}")]])
                out["offered_followup"] += 1
        if lead["stage"] == "onboarding":
            for t in db.all("SELECT id, title, url, created_at FROM ray_queue WHERE kind='portal' AND firm_id=? "
                            "AND status='open'", (fid,)):
                created = _uk(t["created_at"])
                if created and working_days_between(created, now) >= ONBOARDING_REMIND_DAYS and \
                        not db.kv_get(f"warm_onb_remind:{t['id']}"):
                    db.kv_set(f"warm_onb_remind:{t['id']}", utc_str(now))
                    ctx.notifier.send(f"📝 Still open: {t['title']}" + (f"\n{t['url']}" if t["url"] else "") +
                                      "\nFirms that send a supplier form usually approve once it's back.",
                                      buttons=[[("✅ Done", f"warm_onb_done:{t['id']}")]])
                    out["onboarding_reminders"] += 1
    db.log_event("warm_run", source="warm", data=out)
    return out


def _nudge_us(ctx, lead: dict) -> None:
    r = ctx.db.one("SELECT * FROM replies WHERE id=?", (lead["last_in_reply_id"],))
    draft = ctx.db.one("SELECT id FROM messages WHERE id=? AND kind='reply' AND status='drafted'",
                       (int(r["draft_ref"]),)) if r and r["draft_ref"] and str(r["draft_ref"]).isdigit() else None
    text = (f"⏰ {lead['name']} has waited {_fmt_wait(lead.get('waiting_hours') or 0)} for an answer "
            f"({lead['last_category']}): “{lead['snippet'][:120]}”")
    buttons = []
    if draft and r and not r["handled"]:
        text += f"\nA draft is ready in sales@ Drafts: {GMAIL_DRAFTS}"
        buttons.append(("Send draft", f"send_draft:{r['id']}"))
    buttons.append(("✅ Answered already", f"warm_done:{lead['last_in_reply_id']}"))
    ctx.notifier.send(text, buttons=[buttons])


# ------------------------------------------------------------------ follow-up draft (only on Ray's tap)
FOLLOWUP = {
    "certs": ["I just wanted to check that our documents reached you, and whether there's anything else you need "
              "from us to add ConstFix Ltd to your approved contractor list."],
    "onboarding": ["I just wanted to check whether there's anything else you need from us to complete your supplier "
                   "set-up for ConstFix Ltd."],
    "keep_on_file": ["I wanted to check in, in case any jobs have come up where your usual contractors are busy. "
                     "We're always glad to be your back-up."],
    "default": ["I just wanted to follow up on my last email about ConstFix Ltd joining your approved contractor "
                "list. Is there anything else you need from us?"],
}


def followup_body(lead: dict, first: str | None = None) -> str:
    key = "onboarding" if lead["stage"] == "onboarding" else lead["last_category"] if lead["last_category"] in FOLLOWUP \
        else "default"
    paras = [f"Hi {first}," if first else "Hello,", *FOLLOWUP[key], "Happy to help whenever suits you."]
    return "\n\n".join(paras) + f"\n\n{SIGN_OFF}\n{SIGNATURE}"


def _first_name(ctx, email: str | None) -> str | None:
    if not email:
        return None
    c = ctx.db.one("SELECT first_name FROM contacts WHERE lower(email)=?", (email.lower(),))
    return c["first_name"] if c and c["first_name"] else None


def make_followup_draft(ctx, firm_id: int) -> tuple[int | None, str]:
    """Ray tapped 'Make follow-up draft': save a polite follow-up in sales@ Drafts (the existing draft mechanism),
    in the same thread. Never sends. Returns (message id or None, text for Ray)."""
    db = ctx.db
    if getattr(ctx, "paused", False):
        return None, "The bot is paused; no draft made."
    lead = stage_of(ctx, firm_id)
    if not lead or lead["stage"] in ("approved", "lost"):
        return None, "No draft: this lead is " + (STAGE_LABEL.get(lead["stage"], "not active") if lead else "not active") + "."
    r = db.one("SELECT * FROM replies WHERE id=?", (lead["last_in_reply_id"],))
    to = (r["from_addr"] or "").lower() if r else ""
    firm = db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
    if not to or db.is_suppressed("email", to) or (to.split("@")[-1] not in FREEMAIL and
                                                   db.is_suppressed("domain", to.split("@")[-1])) or \
            firm["status"] in ("dnc", "excluded"):
        return None, "No draft: they're on the do-not-contact list."
    body = followup_body(lead, _first_name(ctx, to))
    chk = check_text(body, "", first_email=False, require_opt_out=False, max_words=None)
    if not chk.ok:
        db.log_event("warm_draft_blocked", firm_id, "warm", {"problems": chk.problems})
        return None, "No draft: the wording failed the checker (" + "; ".join(chk.problems[:2]) + ")."
    sales = ctx.settings.sales_mailbox
    subj = r["subject"] or "ConstFix Ltd"
    subj = subj if re.match(r"(?i)re:", subj.strip()) else f"Re: {subj.strip()}"
    from_addr = sales.address if sales else "sales@constfix.co.uk"
    em = build_email(ctx, from_addr, to, subj, body, in_reply_to=r["rfc_message_id"], cold=False)
    mid = db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, subject, body, status, message_id_header, "
                    "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (firm_id, "email", "warm_followup", from_addr, subj, body, "drafted", em["Message-ID"],
                     utc_str(now_uk(ctx))))
    if not ctx.dry_run and sales:
        M = None
        try:
            import imaplib
            import time
            M = imap_open(sales)
            folder = find_folder(M, "\\Drafts", "[Gmail]/Drafts")
            typ, _ = M.append(f'"{folder}"', "(\\Draft)", imaplib.Time2Internaldate(time.time()),
                              em.as_bytes(policy=em.policy.clone(linesep="\r\n")))
            if typ != "OK":
                raise RuntimeError("APPEND refused")
        except Exception as e:
            db.log_event("warm_draft_append_error", firm_id, "warm", {"error": type(e).__name__})
            return mid, f"Draft written but Gmail refused it ({type(e).__name__}); nothing was sent."
        finally:
            if M is not None:
                imap_close(M)
    db.log_event("warm_draft", firm_id, "warm", {"message_id": mid, "to": to})
    where = "saved here (dry run: not in Gmail)" if ctx.dry_run else f"in sales@ Drafts: {GMAIL_DRAFTS}"
    return mid, f"📝 Follow-up draft to {to} {where}. Check it and send it yourself if it looks right."


# ------------------------------------------------------------------ Telegram buttons (owner only, via the bot)
def set_stage(ctx, firm_id: int, stage: str, by: str = "ray") -> bool:
    if stage not in STAGES:
        return False
    ctx.db.kv_set(f"warm_set:{firm_id}", json.dumps({"stage": stage, "by": by, "ts": utc_str(now_uk(ctx))}))
    ctx.db.log_event("warm_stage_set", firm_id, "warm", {"stage": stage, "by": by})
    if stage == "approved":
        try:
            from .outreach_mail.replies import cross_off_approved
            cross_off_approved(ctx, firm_id, "Ray: warm lead approved")
        except Exception as e:                                # the label still stands
            ctx.db.log_event("warm_cross_off_error", firm_id, "warm", {"error": type(e).__name__})
    return True


def handle_callback(ctx, data: str) -> str:
    """'warm_*' button presses. Returns the text to send back to Ray."""
    db = ctx.db
    try:
        kind, _, rest = data.partition(":")
        if kind == "warm_done":
            rid = int(rest)
            if not db.one("SELECT 1 FROM replies WHERE id=?", (rid,)):
                return "That reply isn't known."
            db.kv_set(f"warm_answered:{rid}", utc_str(now_uk(ctx)))
            return "Noted: answered."
        if kind == "warm_draft":
            return make_followup_draft(ctx, int(rest))[1]
        if kind == "warm_skip":
            fid = int(rest)
            lead = stage_of(ctx, fid)
            db.kv_set(f"warm_skip:{fid}:{lead['last_out'] if lead else ''}", utc_str(now_uk(ctx)))
            return "OK, no follow-up for now."
        if kind == "warm_onb_done":
            tid = int(rest)
            db.execute("UPDATE ray_queue SET status='done' WHERE id=? AND kind='portal'", (tid,))
            return "Noted: done. I'll mark them approved when they confirm."
        if kind == "warm_stage":
            fid_s, _, stage = rest.partition(":")
            if not db.one("SELECT 1 FROM firms WHERE id=?", (int(fid_s),)):
                return "That firm isn't known."
            return f"Marked {STAGE_LABEL.get(stage, stage)}." if set_stage(ctx, int(fid_s), stage) else "Unknown stage."
    except (ValueError, TypeError):
        pass
    return "That button has expired."


# ------------------------------------------------------------------ weekly win report (Monday)
SOURCE_LABEL = {"companies_house": "Companies House", "ch_bulk": "Companies House", "osm": "OpenStreetMap",
                "directories": "directories", "brave": "web search", "places": "Google Places",
                "forms_used": "8-10 Dec forms", "seed_prospects": "Ray's prospects", "tenders": "tenders"}
COLD_KINDS_SENT = ("first", "followup", "rotation", "prospect")


def _source_label(src: str | None) -> str:
    s = (src or "unknown").split(":")[0]
    s = "directories" if s.startswith("director") else s
    return SOURCE_LABEL.get(s, s)


def approved_at(ctx, firm_id: int) -> str | None:
    """When a firm approved us (UTC string), from the earliest sign: an approval reply, Ray's outcome button,
    the 'approved' event (cross_off_approved / /approved) or Ray marking the warm lead approved."""
    db, times = ctx.db, []
    for sql in ("SELECT MIN(received_at) FROM replies WHERE firm_id=? AND category='approved'",
                "SELECT MIN(ts) FROM outcomes WHERE firm_id=? AND outcome IN ('approved','added_to_list')",
                "SELECT MIN(ts) FROM events WHERE firm_id=? AND type='approved'"):
        v = db.scalar(sql, (firm_id,))
        if v:
            times.append(v[:19])
    manual = _manual(ctx, firm_id)
    if manual and manual.get("stage") == "approved" and manual.get("ts"):
        times.append(manual["ts"][:19])
    return min(times) if times else None


def _wording(ctx, firm_id: int, first_reply: str) -> str:
    """The wording of the last cold message before their first real reply (form: variant; email: body_variant)."""
    m = ctx.db.one(f"SELECT channel, variant, body_variant FROM messages WHERE firm_id=? "
                   f"AND kind IN ({','.join('?' * len(COLD_KINDS_SENT))}) AND status='sent' AND sent_at IS NOT NULL "
                   f"AND sent_at <= ? ORDER BY sent_at DESC, id DESC LIMIT 1", (firm_id, *COLD_KINDS_SENT, first_reply))
    if not m:
        return "before the bot"
    if m["channel"] == "email":
        return m["body_variant"] or m["variant"] or "email"
    return m["variant"] or "form"


def win_stats(ctx, days: int = 7, lookback_days: int = 90) -> dict:
    """Wins this week + replies -> approved conversion (last `lookback_days`) by source and by wording."""
    db, now = ctx.db, now_uk(ctx)
    since, since_lb = utc_str(now - timedelta(days=days)), utc_str(now - timedelta(days=lookback_days))
    wins, by_source, by_wording = [], {}, {}
    rows = db.all(f"SELECT firm_id, MIN(received_at) first_reply FROM replies WHERE firm_id IS NOT NULL "
                  f"AND received_at >= ? AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_REAL))}) "
                  f"GROUP BY firm_id", (since_lb, *NOT_REAL))
    for r in rows:
        f = db.one("SELECT id, name, source, status FROM firms WHERE id=?", (r["firm_id"],))
        if not f:
            continue
        at = approved_at(ctx, f["id"])
        won = bool(at) or f["status"] == "approved"
        for bucket, key in ((by_source, _source_label(f["source"])), (by_wording, _wording(ctx, f["id"], r["first_reply"]))):
            b = bucket.setdefault(key, {"replied": 0, "approved": 0})
            b["replied"] += 1
            b["approved"] += won
        if at and at >= since:
            wins.append({"firm_id": f["id"], "name": f["name"], "approved_at": at, "source": _source_label(f["source"])})
    wins.sort(key=lambda w: w["approved_at"])
    replied = sum(b["replied"] for b in by_source.values())
    approved = sum(b["approved"] for b in by_source.values())
    return {"days": days, "lookback_days": lookback_days, "wins": wins, "replied": replied, "approved": approved,
            "by_source": by_source, "by_wording": by_wording}


def _rates(bucket: dict, limit: int = 5) -> str:
    items = sorted(bucket.items(), key=lambda kv: (-kv[1]["approved"], -kv[1]["replied"], kv[0]))[:limit]
    return " · ".join(f"{k} {v['approved']}/{v['replied']}" for k, v in items)


def win_report(ctx, days: int = 7, compact: bool = False) -> str:
    """Monday report block. compact=True gives two lines for the weekly report; the full block is <= 6 lines."""
    st = win_stats(ctx, days)
    names = ", ".join(w["name"] for w in st["wins"][:6]) + (f" and {len(st['wins']) - 6} more"
                                                             if len(st["wins"]) > 6 else "")
    lines = [f"🏆 Approved us this week: {len(st['wins'])}" + (f" ({names})" if st["wins"] else "")]
    if st["replied"]:
        pct = round(100 * st["approved"] / st["replied"])
        lines.append(f"   Replies → approved ({st['lookback_days']} days): {st['approved']} of {st['replied']} ({pct}%)")
        if not compact:
            lines.append("   By source: " + _rates(st["by_source"]))
            lines.append("   By wording: " + _rates(st["by_wording"]))
    else:
        lines.append("   No real replies yet to measure.")
    return "\n".join(lines)
