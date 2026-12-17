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
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from .db import norm_domain
from .facts import SIGN_OFF, SIGNATURE, check_text
from .outreach_mail.common import (FREEMAIL, UK, build_email, find_folder, imap_close, imap_open, now_uk,
                                   parse_utc, utc_str)

STAGES = ("new", "waiting_on_us", "waiting_on_them", "onboarding", "approved", "lost")
STAGE_LABEL = {"new": "new", "waiting_on_us": "waiting on us", "waiting_on_them": "waiting on them",
               "onboarding": "onboarding", "approved": "approved us", "lost": "lost"}
NOT_REAL = ("bounce", "ooo", "autoack", "newsletter")     # automatic mail is never a conversation
LOST_CATS = ("stop", "complaint", "declined")     # ENH-C 17 Dec: a polite no is lost too
APPROVED_OUTCOMES = ("approved", "added_to_list")
LOST_OUTCOMES = ("not_interested", "wrong_contact")
OUR_REPLY_STATUSES = ("sent", "dry_run")                  # messages kind='reply' / 'warm_followup' that went out

WORK_START, WORK_END = 8, 18  # UK working hours, Monday to Friday (nudges only inside them)
WORK_DAY_HOURS = WORK_END - WORK_START
NUDGE_US_HOURS = WORK_DAY_HOURS   # one working day waiting on us -> one reminder (e.g. Mon 10:00 -> Tue 10:00)
HOT_CATS = ("job", "call", "interested", "price", "approved")   # IMP2 (16 Dec): a hot reply shouldn't wait a whole
HOT_NUDGE_HOURS = 2               # working day for its reminder: 2 working hours (tunable warm.hot_nudge_hours)
NUDGE_THEM_DAYS = 5          # working days we wait on them before offering a follow-up draft
QUIET_LOST_DAYS = 20         # working days of silence after a follow-up was offered -> 'lost' (label only)
ONBOARDING_REMIND_DAYS = 3   # working days an open portal task may sit before one reminder
LOOKBACK_DAYS = 180          # warm leads older than this are ignored
DONE_HIDE_DAYS = 90          # approved/lost leads whose last real reply is older than this drop out of lists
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
# Portals named without a link ("please register on Fixflo"): our own accreditations don't count as an ask.
_PORTAL_NAMES = [(n, re.compile(r"\b" + re.escape(n) + r"\b", re.I), note) for n, _p, note in PORTALS
                 if n not in ("CHAS", "SafeContractor", "SSIP Portal")]
_SIGNUP_WORDS = re.compile(r"regist|sign up|join|portal|account|onboard", re.I)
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
            d = date.fromisoformat(ts)
            return datetime(d.year, d.month, d.day, 23, 59, tzinfo=UK)
        if len(ts) == 19 and ts[4] == "-" and ts[10] in " T":   # fast path: our own UTC 'YYYY-MM-DD HH:MM:SS'
            return datetime.fromisoformat(ts).replace(tzinfo=timezone.utc).astimezone(UK)
        return parse_utc(ts).astimezone(UK)
    except ValueError:
        return None


def _weekdays(d1, d2) -> int:
    """Monday-Friday dates from d1 to d2 inclusive (0 if d2 < d1). Closed form, no day loop."""
    days = (d2 - d1).days + 1
    if days <= 0:
        return 0
    weeks, rem = divmod(days, 7)
    return weeks * 5 + sum(1 for i in range(rem) if (d1.weekday() + i) % 7 < 5)


def _day_overlap(day, a: datetime, b: datetime) -> float:
    if day.weekday() >= 5:
        return 0.0
    lo = datetime(day.year, day.month, day.day, WORK_START, tzinfo=UK)
    hi = datetime(day.year, day.month, day.day, WORK_END, tzinfo=UK)
    start_, end_ = max(lo, a), min(hi, b)
    return max(0.0, (end_ - start_).total_seconds() / 3600)


def working_hours_between(a: datetime, b: datetime, holidays=frozenset()) -> float:
    """Working hours from a to b: Monday-Friday 08:00-18:00 UK only, bank holidays (if given) skipped (a reply on
    Saturday starts the clock at Monday 08:00; Friday 17:00 -> Monday 09:00 = 2 h)."""
    if b <= a:
        return 0.0
    a, b = a.astimezone(UK), b.astimezone(UK)
    if a.date() == b.date():
        total = _day_overlap(a.date(), a, b)
    else:
        total = _day_overlap(a.date(), a, b) + _day_overlap(b.date(), a, b)
        total += WORK_DAY_HOURS * _weekdays(a.date() + timedelta(days=1), b.date() - timedelta(days=1))
    for h in holidays:                       # a bank holiday on a weekday is not a working day
        if a.date() <= h <= b.date():
            total -= _day_overlap(h, a, b)
    return max(0.0, total)


def in_working_hours(t: datetime, holidays=frozenset()) -> bool:
    t = t.astimezone(UK)
    return t.weekday() < 5 and WORK_START <= t.hour < WORK_END and t.date() not in holidays


def working_days_between(a: datetime, b: datetime, holidays=frozenset()) -> int:
    """Working days after a's date, up to and including b's date (weekdays; bank holidays skipped if given)."""
    da, db_ = a.astimezone(UK).date() + timedelta(days=1), b.astimezone(UK).date()
    n = _weekdays(da, db_)
    return n - sum(1 for h in holidays if da <= h <= db_ and h.weekday() < 5)


def _holidays(ctx) -> frozenset:
    """England & Wales bank holidays from the tenders module's cache (never fetches); built-in list as fallback."""
    try:
        from .finder.tenders import bank_holidays
        return bank_holidays(ctx, refresh=False)
    except Exception:
        try:
            from .finder.tenders import FALLBACK_HOLIDAYS
            return FALLBACK_HOLIDAYS
        except Exception:
            return frozenset()


def _fmt_wait(hours: float) -> str:
    return f"{int(hours)} working hours" if hours < 2 * WORK_DAY_HOURS else \
        f"{hours / WORK_DAY_HOURS:.0f} working days"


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
    if _SIGNUP_WORDS.search(text):                  # portal named without a link ("please register on Fixflo")
        for n, name_rx, note in _PORTAL_NAMES:
            if n not in {p["name"] for p in out} and name_rx.search(text):
                out.append({"name": n, "url": None, "note": note})
    return out


_ONB_HINT = re.compile(r"pqq|qualif|supplier|contractor|onboard|regist|form|questionnaire|application", re.I)


def onboarding_signals(text: str) -> list[str]:
    if not text or not _ONB_HINT.search(text):        # cheap pre-check: every signal contains one of these words
        return []
    return sorted({m.group(0).strip().lower() for m in ONBOARDING_TEXT.finditer(text)})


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
class _Bulk:
    """Everything the stage logic reads, loaded in a handful of queries for one firm or for all warm firms
    (was ~8 queries per firm). ids_sql selects the firm ids; it is used as a sub-query, never as a Python list."""

    def __init__(self, ctx, ids_sql: str, ids_params: tuple = (), single: bool = False):
        db, nr = ctx.db, ",".join("?" * len(NOT_REAL))
        self.ctx, self.single = ctx, single
        self.holidays = _holidays(ctx)
        self.firms = {r["id"]: r for r in db.all(f"SELECT * FROM firms WHERE id IN ({ids_sql})", ids_params)}
        self.inbound: dict[int, list] = defaultdict(list)
        for r in db.all(f"SELECT * FROM replies WHERE firm_id IN ({ids_sql}) AND received_at IS NOT NULL "
                        f"AND COALESCE(category,'other') NOT IN ({nr}) ORDER BY firm_id, received_at, id",
                        (*ids_params, *NOT_REAL)):
            self.inbound[r["firm_id"]].append(r)
        self.sent: dict[int, list] = defaultdict(list)
        for m in db.all(f"SELECT firm_id, sent_at FROM messages WHERE firm_id IN ({ids_sql}) "
                        f"AND kind IN ('reply','warm_followup') AND status IN ({','.join('?' * len(OUR_REPLY_STATUSES))}) "
                        f"AND sent_at IS NOT NULL", (*ids_params, *OUR_REPLY_STATUSES)):
            self.sent[m["firm_id"]].append(m["sent_at"])
        self.outcomes: dict[int, list] = defaultdict(list)
        for o in db.all(f"SELECT firm_id, outcome FROM outcomes WHERE firm_id IN ({ids_sql}) ORDER BY firm_id, ts, id",
                        ids_params):
            self.outcomes[o["firm_id"]].append(o["outcome"])
        # Ray's own sales@ mail (ray_sync) for every domain these firms could answer from
        self.domains = {fid: self._domains(f) for fid, f in self.firms.items()}
        wanted = sorted({d for ds in self.domains.values() for d in ds})
        self.ray_mail: dict[str, list] = defaultdict(list)
        if wanted:
            for h in db.all("SELECT domain, contacted_on FROM contact_history WHERE channel='email_ray' "
                            "AND domain IN (SELECT value FROM json_each(?))", (json.dumps(wanted),)):
                self.ray_mail[h["domain"]].append(h["contacted_on"])
        self.kv: dict[str, str] = {}
        if not single:                    # warm_* keys by PK range scans (no LIKE, no per-firm lookups)
            for pre in ("warm_answered:", "warm_set:", "warm_onb:", "warm_offer:"):
                for r in db.all("SELECT key, value FROM kv WHERE key >= ? AND key < ?", (pre, pre[:-1] + ";")):
                    self.kv[r["key"]] = r["value"]
            self.blocked = {(r["kind"], r["value"]) for r in db.all(
                "SELECT kind, value FROM suppression WHERE kind IN ('domain','name') AND source IS NOT 'approved' "
                "AND instr(lower(COALESCE(reason,'')), 'approved') = 0")}

    def _domains(self, firm) -> set[str]:
        ds = {d for d in (firm["domain"], norm_domain(firm["website"] or "")) if d}
        ds |= {r["from_addr"].split("@")[-1].lower() for r in self.inbound.get(firm["id"], ())
               if r["from_addr"] and "@" in r["from_addr"] and r["from_addr"].split("@")[-1].lower() not in FREEMAIL}
        return ds

    def kv_get(self, key: str) -> str | None:
        return self.ctx.db.kv_get(key) if self.single else self.kv.get(key)

    def answers(self, firm, inbound) -> list[datetime]:
        """Times we answered: replies sent from the bot, Ray's own sales@ mail (ray_sync), or 'answered' taps."""
        out = [t for v in self.sent.get(firm["id"], ()) if (t := _uk(v))]
        for d in self.domains[firm["id"]]:
            out += [t for v in self.ray_mail.get(d, ()) if (t := _uk(v))]
        for r in inbound:                                 # Ray tapped 'Answered' (or sent the bot's draft)
            v = self.kv_get(f"warm_answered:{r['id']}")
            t = _uk(v) if v else None
            if t:
                out.append(t)
        return sorted(out)

    def manual(self, firm_id: int) -> dict | None:
        v = self.kv_get(f"warm_set:{firm_id}")
        try:
            return json.loads(v) if v else None
        except ValueError:
            return None

    def suppressed_not_approved(self, firm) -> bool:
        keys = [("domain", norm_domain(firm["domain"]) or firm["domain"]) if firm["domain"] else None,
                ("name", (firm["name"] or "").strip().lower()) if (firm["name"] or "").strip() else None]
        if not self.single:
            return any(k in self.blocked for k in keys if k)
        for k in keys:
            if k and self.ctx.db.one("SELECT 1 FROM suppression WHERE kind=? AND value=? AND source IS NOT 'approved' "
                                     "AND instr(lower(COALESCE(reason,'')), 'approved') = 0", k):
                return True
        return False


_Data = _Bulk          # older name


def _manual(ctx, firm_id: int) -> dict | None:
    v = ctx.db.kv_get(f"warm_set:{firm_id}")
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def _stage(d: "_Bulk", firm_id: int, now: datetime, hide_done_before: str | None = None,
           light: bool = False) -> dict | None:
    """The stage logic (one place, used by stage_of and leads). hide_done_before: approved/lost leads whose last
    real reply is older than this are not built at all (None)."""
    firm = d.firms.get(firm_id)
    inbound = d.inbound.get(firm_id, []) if firm else []
    if not firm or not inbound:
        return None
    last_in_row = inbound[-1]
    last_in = _uk(last_in_row["received_at"])
    answers = d.answers(firm, inbound)
    last_out = answers[-1] if answers else None
    outcomes = d.outcomes.get(firm_id, [])
    cats = [r["category"] or "other" for r in inbound]
    manual = d.manual(firm_id)
    done = firm["status"] == "approved" or "approved" in cats or any(o in APPROVED_OUTCOMES for o in outcomes) or \
        (manual and manual.get("stage") == "approved") or any(c in LOST_CATS for c in cats) or \
        firm["status"] in ("dnc", "excluded") or (outcomes and outcomes[-1] in LOST_OUTCOMES) or \
        (manual and manual.get("stage") == "lost") or d.suppressed_not_approved(firm)
    if done and hide_done_before and last_in_row["received_at"] < hide_done_before:
        return None
    if light and done:                       # counts only (summary): approved/lost never need the text scan
        portals, signals = [], []
    else:
        text = "\n".join(f"{r['subject'] or ''}\n{r['snippet'] or ''}" for r in inbound)
        stored = d.kv_get(f"warm_onb:{firm_id}")
        onb = json.loads(stored) if stored else {}
        portals = onb.get("portals") or detect_portals(text)
        signals = onb.get("signals") or onboarding_signals(text)
    info = {"firm_id": firm_id, "name": firm["name"], "domain": firm["domain"], "first_reply": inbound[0]["received_at"],
            "last_in": last_in_row["received_at"], "last_in_reply_id": last_in_row["id"],
            "last_category": cats[-1], "snippet": (last_in_row["snippet"] or "")[:160],
            "last_out": utc_str(last_out) if last_out else None, "replies": len(inbound),
            "portals": portals, "signals": signals, "reason": ""}
    stage = None
    if firm["status"] == "approved" or "approved" in cats or any(o in APPROVED_OUTCOMES for o in outcomes) or \
            (manual and manual.get("stage") == "approved"):
        stage, info["reason"] = "approved", "they approved us"
    elif any(c in LOST_CATS for c in cats) or firm["status"] in ("dnc", "excluded") or \
            (outcomes and outcomes[-1] in LOST_OUTCOMES) or (manual and manual.get("stage") == "lost") or \
            d.suppressed_not_approved(firm):
        stage, info["reason"] = "lost", ("asked us to stop" if any(c in LOST_CATS for c in cats) else
                                         "marked lost" if manual else "not interested / do-not-contact")
    waiting_us = last_out is None or (last_in is not None and last_in > last_out)
    if waiting_us:
        info["waiting_hours"] = round(working_hours_between(last_in, now, d.holidays), 1) if last_in else 0.0
    else:
        info["waiting_days"] = working_days_between(last_out, now, d.holidays)
    if stage is None:
        if portals or signals or (manual and manual.get("stage") == "onboarding"):
            stage = "onboarding"
        elif last_out is None:
            stage = "new"
        elif waiting_us:
            stage = "waiting_on_us"
        else:
            stage = "waiting_on_them"
            offered = d.kv_get(f"warm_offer:{firm_id}")
            if offered and working_days_between(_uk(offered) or now, now, d.holidays) >= QUIET_LOST_DAYS:
                stage, info["reason"] = "lost", f"no answer for {QUIET_LOST_DAYS}+ working days after a follow-up"
    info["stage"] = stage
    info["waiting_on"] = None if stage in ("approved", "lost") else ("us" if waiting_us else "them")
    info["next_action"] = _next_action(info)
    return info


def stage_of(ctx, firm_id: int) -> dict | None:
    """Where one warm lead stands. None if the firm never really replied."""
    return _stage(_Bulk(ctx, "?", (firm_id,), single=True), firm_id, now_uk(ctx))


def _nudge_after(ctx, lead: dict) -> float:
    """Working hours a reply may wait on us before Ray's one reminder: hot replies (a job, a call, interest, a price
    question) after warm.hot_nudge_hours (default 2), everything else after one working day."""
    if (lead.get("last_category") or "other") in HOT_CATS:
        try:
            return float(ctx.tunables.get("warm", "hot_nudge_hours", default=HOT_NUDGE_HOURS))
        except Exception:
            return float(HOT_NUDGE_HOURS)
    return float(NUDGE_US_HOURS)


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
        return "answer them"
    return "wait; a follow-up draft is offered after 5 working days"


# ------------------------------------------------------------------ all warm leads
def _warm_ids_sql(ctx) -> tuple[str, tuple]:
    since = utc_str(now_uk(ctx) - timedelta(days=LOOKBACK_DAYS))
    return (f"SELECT DISTINCT firm_id FROM replies WHERE firm_id IS NOT NULL AND received_at >= ? "
            f"AND COALESCE(category,'other') NOT IN ({','.join('?' * len(NOT_REAL))})", (since, *NOT_REAL))


def _warm_firm_ids(ctx) -> list[int]:
    sql, params = _warm_ids_sql(ctx)
    return [r["firm_id"] for r in ctx.db.all(sql + " ORDER BY firm_id", params)]


def leads(ctx, stages: tuple[str, ...] | None = None, include_old_done: bool = False,
          light: bool = False) -> list[dict]:
    """Every warm lead (for the dashboard and nudges), most urgent first. Bulk: a fixed handful of queries
    whatever the number of firms. Approved/lost leads whose last real reply is over DONE_HIDE_DAYS old are left
    out unless include_old_done (nothing more can happen with them)."""
    now = now_uk(ctx)
    sql, params = _warm_ids_sql(ctx)
    d = _Bulk(ctx, sql, params)
    old = None if include_old_done else utc_str(now - timedelta(days=DONE_HIDE_DAYS))
    rows = []
    for fid in sorted(d.firms):
        st = _stage(d, fid, now, old, light)
        if not st:
            continue
        if old and st["stage"] in ("approved", "lost") and st["last_in"] < old:
            continue                                   # e.g. lost through 20 quiet working days
        rows.append(st)
    if stages:
        rows = [r for r in rows if r["stage"] in stages]
    order = {"new": 0, "waiting_on_us": 1, "onboarding": 2, "waiting_on_them": 3, "approved": 4, "lost": 5}
    rows.sort(key=lambda r: (order[r["stage"]], -(r.get("waiting_hours") or 0), -(r.get("waiting_days") or 0)))
    return rows


list_leads = leads


def summary(ctx) -> str:
    """One line for the daily report (light: approved/lost leads skip the portal/onboarding text scan)."""
    rows = leads(ctx, light=True)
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
            db.queue_for_ray("portal", title, detail, p.get("url"), firm_id=r["firm_id"],
                             created_at=now_uk(ctx).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            out["tasks"] += 1
        db.log_event("warm_onboarding", r["firm_id"], "warm", {"reply_id": reply_id,
                                                               "portals": [p["name"] for p in portals],
                                                               "signals": signals[:5]})
    if (r["category"] in ("certs", "interested") or signals) and DOC_ASK.search(text) and \
            not db.kv_get(f"warm_checklist:{reply_id}"):
        db.kv_set(f"warm_checklist:{reply_id}", utc_str(now_uk(ctx)))
        cl = checklist(text, firm["name"] if firm else "", now_uk(ctx).date())
        if in_working_hours(now_uk(ctx), _holidays(ctx)):
            ctx.notifier.send(cl, kind="warm")
        else:                                              # sent by run() at the next working-hours run
            db.kv_set(f"warm_checklist_due:{reply_id}", cl)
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
    for r in db.all(f"SELECT r.id FROM replies r LEFT JOIN kv ON kv.key = 'warm_scanned:' || r.id "
                    f"WHERE kv.key IS NULL AND r.firm_id IS NOT NULL AND r.received_at >= ? "
                    f"AND COALESCE(r.category,'other') NOT IN ({','.join('?' * len(NOT_REAL + LOST_CATS))})",
                    (utc_str(now - timedelta(days=LOOKBACK_DAYS)), *NOT_REAL, *LOST_CATS)):
        on_reply(ctx, r["id"])
        out["scanned"] += 1
    hols = _holidays(ctx)
    if not in_working_hours(now, hols):    # Ray hears from this module Mon-Fri 08:00-18:00, not on bank holidays
        db.log_event("warm_run", source="warm", data={**out, "note": "outside working hours"})
        return {**out, "note": "outside working hours"}
    for r in db.all("SELECT key, value FROM kv WHERE key >= 'warm_checklist_due:' AND key < 'warm_checklist_due;'"):
        if r["value"]:
            ctx.notifier.send(r["value"], kind="warm")    # checklists for replies that came in out of hours
            out["checklists"] = out.get("checklists", 0) + 1
        db.kv_set(r["key"], "")
    for lead in leads(ctx):
        out["leads"] += 1
        if lead["stage"] in ("approved", "lost"):
            continue
        fid = lead["firm_id"]
        if lead["waiting_on"] == "us" and (lead.get("waiting_hours") or 0) > _nudge_after(ctx, lead):
            key = f"warm_nudge_us:{lead['last_in_reply_id']}"
            if not db.kv_get(key):
                db.kv_set(key, utc_str(now))
                _nudge_us(ctx, lead)
                out["nudged_us"] += 1
        elif lead["waiting_on"] == "them" and (lead.get("waiting_days") or 0) >= NUDGE_THEM_DAYS:
            key = f"warm_offer:{fid}"
            last = db.kv_get(key)
            from .outreach_mail.replies import REPLIES_TO_LEADS
            if REPLIES_TO_LEADS and (not last or (lead["last_out"] and last < lead["last_out"])) and \
                    not db.kv_get(f"warm_skip:{fid}:{lead['last_out']}"):
                db.kv_set(key, utc_str(now))
                ctx.notifier.send(
                    f"🤝 {lead['name']} hasn't answered for {lead['waiting_days']} working days "
                    f"(last from them: “{lead['snippet'][:100]}”). Want a short follow-up draft in sales@ Drafts? "
                    "You send it yourself from Gmail.",
                    buttons=[[("📝 Make follow-up draft", f"warm_draft:{fid}"), ("✖ Leave it", f"warm_skip:{fid}")]],
                    kind="warm")
                out["offered_followup"] += 1
        if lead["stage"] == "onboarding":
            for t in db.all("SELECT id, title, url, created_at FROM ray_queue WHERE kind='portal' AND firm_id=? "
                            "AND status='open'", (fid,)):
                created = _uk(t["created_at"])
                if created and working_days_between(created, now, hols) >= ONBOARDING_REMIND_DAYS and \
                        not db.kv_get(f"warm_onb_remind:{t['id']}"):
                    db.kv_set(f"warm_onb_remind:{t['id']}", utc_str(now))
                    ctx.notifier.send(f"📝 Still open: {t['title']}" + (f"\n{t['url']}" if t["url"] else "") +
                                      "\nFirms that send a supplier form usually approve once it's back.",
                                      buttons=[[("✅ Done", f"warm_onb_done:{t['id']}")]], kind="warm")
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
    ctx.notifier.send(text, buttons=[buttons], kind="warm")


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
    from .outreach_mail.replies import REPLIES_TO_LEADS
    if not REPLIES_TO_LEADS:
        return None, "The bot doesn't write replies or follow-ups to leads any more (your own AI handles replies)."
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
            r = db.one("SELECT firm_id FROM replies WHERE id=?", (rid,))
            if not r:
                return "That reply isn't known."
            if db.kv_get(f"warm_answered:{rid}"):
                return "Already noted: answered."
            db.kv_set(f"warm_answered:{rid}", utc_str(now_uk(ctx)))
            db.log_event("reply_answered", r["firm_id"], "telegram", {"reply_id": rid})   # interested-reply alert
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
                "forms_used": "8-10 Dec forms", "seed_prospects": "Ray's prospects", "tenders": "tenders",
                "ico": "ICO register", "rsh": "social housing register",
                "agent_relink": "Companies House (block agents)", "claude_ws": "Claude web search"}
COLD_KINDS_SENT = ("first", "followup", "rotation", "prospect")


def _source_label(src: str | None) -> str:
    s = (src or "unknown").split(":")[0]
    s = "directories" if s.startswith("director") else s
    return SOURCE_LABEL.get(s, s)


def approved_at_many(ctx, firm_ids) -> dict[int, str]:
    """When each firm approved us (UTC string), from the earliest sign: an approval reply, Ray's outcome button,
    the 'approved' event (cross_off_approved / /approved) or Ray marking the warm lead approved. Bulk."""
    db, ids, out = ctx.db, sorted({int(i) for i in firm_ids}), {}

    def keep(fid, ts):
        if ts and (fid not in out or ts[:19] < out[fid]):
            out[fid] = ts[:19]

    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for sql in (f"SELECT firm_id, MIN(received_at) t FROM replies WHERE firm_id IN ({q}) AND category='approved' "
                    f"GROUP BY firm_id",
                    f"SELECT firm_id, MIN(ts) t FROM outcomes WHERE firm_id IN ({q}) "
                    f"AND outcome IN ('approved','added_to_list') GROUP BY firm_id",
                    f"SELECT firm_id, MIN(ts) t FROM events WHERE firm_id IN ({q}) AND type='approved' GROUP BY firm_id"):
            for r in db.all(sql, chunk):
                keep(r["firm_id"], r["t"])
    wanted = set(ids)
    for r in db.all("SELECT key, value FROM kv WHERE key >= 'warm_set:' AND key < 'warm_set;'"):
        try:
            fid, v = int(r["key"].split(":", 1)[1]), json.loads(r["value"] or "{}")
        except ValueError:
            continue
        if fid in wanted and v.get("stage") == "approved":
            keep(fid, v.get("ts"))
    return out


def approved_at(ctx, firm_id: int) -> str | None:
    return approved_at_many(ctx, [firm_id]).get(firm_id)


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
    when = approved_at_many(ctx, [r["firm_id"] for r in rows])
    for r in rows:
        f = db.one("SELECT id, name, source, status FROM firms WHERE id=?", (r["firm_id"],))
        if not f:
            continue
        at = when.get(f["id"])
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
