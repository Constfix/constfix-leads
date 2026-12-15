"""Why do so few of our contact forms get an automatic "thanks, we got your message" email back? A read-only look.

    python -m leadbot.tools.ack_audit [--days 2] [--db PATH] [--imap]

For every form the bot sent in the last --days days (and, separately, forms Ray sent through the assist lane):
  - which form tool the site uses (from the site's own answer: Contact Form 7, Elementor, WPForms, Fluent Forms...)
  - how sure we are it arrived (proof level: email / server / page / unconfirmed)
  - whether anything came back from that firm within 72 h (auto-reply, out-of-office, a person) - from the replies
    the bot has already read, plus forms already proved by email
  - expected auto-replies for this mix of form tools (rough rates, NOT measured - see ASSUMED_ACK) next to what came,
    and how unlikely so few would be by chance (Poisson)
  - forms whose page had no email box we filled (they can't email us back), the page-open time before Send (dwell,
    logged from 15 Dec), the site's hidden check fields left empty, and the site's own server saying "spam" or
    "our mail is broken" (Contact Form 7 spam / mail_failed)
With --imap it also opens sales@ read-only (folders selected read-only, headers fetched with BODY.PEEK, nothing marked
read) and counts mail from those firms in the inbox, archived out of the inbox, and in Spam, with its DMARC result -
plus mail that claims to come from sales@ itself but was sent by another server: form auto-replies that copy our
address into From. The bot's reply reader only reads the INBOX and skips mail "from" its own address, so it never
sees either kind.

Only reads: the database is opened read-only (query_only). Nothing is sent, written, moved or marked.
"""
from __future__ import annotations

import argparse
import email
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email import policy
from pathlib import Path

from .forms_rate import _parse, _utc_str

ACK_WINDOW_H = 72                      # outreach_mail.replies.confirm_form_by_email uses the same 72 h

# (pattern over the site's answer / our proof notes, form tool). First match wins.
PLUGINS = (
    (r"contact form 7|\bcf7\b|wpcf7", "Contact Form 7"),
    (r"elementor", "Elementor"),
    (r"wpforms", "WPForms"),
    (r"fluent ?forms?|fluentform", "Fluent Forms"),
    (r"ninja forms", "Ninja Forms"),
    (r"gravity", "Gravity Forms"),
    (r"formidable", "Formidable"),
    (r"everest", "Everest Forms"),
    (r"hubspot|hsforms", "HubSpot"),
    (r"\bwix\b", "Wix"),
    (r"squarespace", "Squarespace"),
    (r"jotform", "Jotform"),
    (r"formspree|form service", "Formspree / form service"),
    (r"wordpress form", "other WordPress form"),
)
NOT_KNOWN = "not identified"

# Share of sends we'd expect to get an automatic acknowledgement, by form tool. ROUGH ASSUMPTIONS, not measured:
# the tool's default (CF7 Mail (2), Elementor "Email 2", WPForms / Gravity / Fluent confirmation notifications are all
# OFF until the site owner turns them on; HubSpot / Wix / Jotform sites are more often run with marketing automation)
# times the chance a small firm's WordPress mail reaches a Google inbox at all. Replace with measured rates once
# `--days 30` has enough sends per tool (the report prints the measured rate next to these).
ASSUMED_ACK = {
    "Contact Form 7": 0.06, "Elementor": 0.06, "WPForms": 0.10, "Fluent Forms": 0.10, "Ninja Forms": 0.12,
    "Gravity Forms": 0.12, "Formidable": 0.10, "Everest Forms": 0.08, "HubSpot": 0.40, "Wix": 0.20,
    "Squarespace": 0.05, "Jotform": 0.25, "Formspree / form service": 0.10, "other WordPress form": 0.08,
    NOT_KNOWN: 0.08,
}
PROOF_ORDER = ("email", "server", "page", "unconfirmed", "failed", "")
DWELL_BUCKETS = ((0, 10, "under 10 s"), (10, 20, "10-20 s"), (20, 40, "20-40 s"), (40, 1e9, "40 s or more"))


def plugin_of(*texts: str | None) -> str:
    low = " ".join(t for t in texts if t).lower()
    for rx, name in PLUGINS:
        if re.search(rx, low):
            return name
    return NOT_KNOWN


def dom_match(dom: str | None, firm_dom: str | None) -> bool:
    if not dom or not firm_dom:
        return False
    dom, firm_dom = dom.lower().strip("."), firm_dom.lower().strip(".")
    return dom == firm_dom or dom.endswith("." + firm_dom)


def _dom(addr: str | None) -> str | None:
    from ..db import norm_domain
    return norm_domain(addr)


def poisson_le(k: int, lam: float) -> float:
    """P(X <= k) for X ~ Poisson(lam): how likely this few (or fewer) acks would be by chance."""
    if lam <= 0:
        return 1.0
    term = total = math.exp(-lam)
    for i in range(1, k + 1):
        term *= lam / i
        total += term
    return min(1.0, total)


@dataclass
class Send:
    mid: int
    firm_id: int
    domain: str
    name: str
    sent_at: datetime
    assist: bool
    proof: str
    plugin: str
    detail: str = ""
    back: str = ""                    # "" | autoack | ooo | reply | newsletter | email-proof
    email_box: bool | None = None     # did the form we filled have an email box (firms.form_notes)?
    dwell: float | None = None
    secs: float | None = None
    tokens_empty: list = field(default_factory=list)

    @property
    def acked(self) -> bool:
        return bool(self.back) and self.back != "newsletter"


def _email_box(notes_json: str | None) -> bool | None:
    try:
        fields = (json.loads(notes_json or "{}") or {}).get("fields")
    except (ValueError, TypeError):
        return None
    if not isinstance(fields, list) or not fields:
        return None
    return any((f or {}).get("role") == "email" or (f or {}).get("type") == "email" for f in fields)


def load_sends(db, since: datetime, until: datetime) -> list[Send]:
    rows = db.all(
        "SELECT m.id, m.firm_id, m.sent_at, m.variant, m.proof_level, m.proof_text, m.proof_net, m.blocked_reason, "
        "f.domain, f.name, f.form_notes FROM messages m JOIN firms f ON f.id=m.firm_id "
        "WHERE m.channel='form' AND m.status='sent' AND m.sent_at>=? AND m.sent_at<? ORDER BY m.sent_at",
        (_utc_str(since), _utc_str(until)))
    ev = {}
    for r in db.all("SELECT data FROM events WHERE type IN ('form_sent','form_sent_unconfirmed') AND ts>=? AND ts<?",
                    (_utc_str(since - timedelta(hours=1)), _utc_str(until + timedelta(hours=1)))):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        if d.get("message_id") is not None:
            ev[int(d["message_id"])] = d
    out = []
    for r in rows:
        d = ev.get(int(r["id"]), {})
        out.append(Send(
            mid=r["id"], firm_id=r["firm_id"], domain=(r["domain"] or "").lower(), name=r["name"] or "",
            sent_at=_parse(r["sent_at"]) or since, assist=(r["variant"] or "") == "assist",
            proof=r["proof_level"] or "",
            plugin=plugin_of(r["proof_net"], r["proof_text"], r["blocked_reason"], d.get("net"), d.get("detail")),
            detail=(d.get("detail") or r["blocked_reason"] or "")[:120], email_box=_email_box(r["form_notes"]),
            dwell=d.get("dwell"), secs=d.get("secs"), tokens_empty=list(d.get("tokens_empty") or [])))
    return out


def mark_backs(db, sends: list[Send], now: datetime) -> None:
    """What came back within ACK_WINDOW_H of each send: a mail the bot already read (replies) from that firm, or the
    form already proved by email (proof_level 'email', set by replies.confirm_form_by_email)."""
    if not sends:
        return
    by_firm: dict[int, list[Send]] = defaultdict(list)
    by_dom: dict[str, list[Send]] = defaultdict(list)
    for s in sends:
        by_firm[s.firm_id].append(s)
        if s.domain:
            by_dom[s.domain].append(s)
    first = min(s.sent_at for s in sends)
    rank = {"reply": 4, "autoack": 3, "ooo": 3, "email-proof": 2, "newsletter": 1, "": 0}
    for r in db.all("SELECT firm_id, from_addr, category, received_at FROM replies WHERE received_at>=? "
                    "OR received_at IS NULL", (_utc_str(first),)):
        cat = (r["category"] or "").lower()
        if cat == "bounce":
            continue
        kind = cat if cat in ("autoack", "ooo", "newsletter") else "reply"
        when = _parse(r["received_at"])
        cands = list(by_firm.get(r["firm_id"], [])) if r["firm_id"] is not None else []
        dom = _dom(r["from_addr"])
        if dom:
            for d, ss in by_dom.items():
                if dom_match(dom, d):
                    cands += ss
        for s in cands:
            if when is None or s.sent_at <= when <= s.sent_at + timedelta(hours=ACK_WINDOW_H):
                if rank[kind] > rank[s.back]:
                    s.back = kind
    for s in sends:
        if s.proof == "email" and rank[s.back] < rank["email-proof"]:
            s.back = "email-proof"


def site_refusals(db, since: datetime, until: datetime) -> Counter:
    """Forms the site's own server turned down after the click, by kind (these never count as sent)."""
    c: Counter = Counter()
    for r in db.all("SELECT data FROM events WHERE type='form_failed' AND ts>=? AND ts<?",
                    (_utc_str(since), _utc_str(until))):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        txt = f"{d.get('detail') or ''} {d.get('net') or ''}".lower()
        if "captcha refused" in txt:
            c["their hidden CAPTCHA said no"] += 1
        elif "spam filter" in txt or "contact form 7: spam" in txt or re.search(r"\bspam\b", txt):
            c["their spam filter said no"] += 1
        elif "mail_failed" in txt or "own email is broken" in txt:
            c["their own email is broken (they never got it)"] += 1
        else:
            c["other failure"] += 1
    return c


def token_events(db, since: datetime, until: datetime) -> Counter:
    c: Counter = Counter()
    for r in db.all("SELECT data FROM events WHERE type='form_token_empty' AND ts>=? AND ts<?",
                    (_utc_str(since), _utc_str(until))):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        for f in d.get("fields") or ["?"]:
            c[str(f)] += 1
    return c


def analyse(db, days: float = 2, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    sends = load_sends(db, since, now)
    mark_backs(db, sends, now)
    bot = [s for s in sends if not s.assist]
    res = {"since": since, "now": now, "days": days, "bot": bot, "assist": [s for s in sends if s.assist],
           "refusals": site_refusals(db, since, now), "tokens": token_events(db, since, now)}
    res["expected"] = sum(ASSUMED_ACK.get(s.plugin, ASSUMED_ACK[NOT_KNOWN]) for s in bot)
    res["acked"] = sum(s.acked for s in bot)
    res["p_low"] = poisson_le(res["acked"], res["expected"])
    res["young"] = sum(s.sent_at > now - timedelta(hours=1) for s in bot)
    return res


# ------------------------------------------------------------------ sales@ over IMAP, read-only
HDR_FIELDS = "FROM REPLY-TO RETURN-PATH SENDER SUBJECT DATE MESSAGE-ID AUTHENTICATION-RESULTS AUTO-SUBMITTED"


def _auth(ar: str) -> dict:
    out = {}
    for k in ("dmarc", "spf", "dkim"):
        m = re.search(rf"\b{k}=(\w+)", ar or "", re.I)
        out[k] = m.group(1).lower() if m else "none"
    return out


def _cand_domains(hdr, ar: str) -> list[str]:
    from email.utils import getaddresses
    doms = []
    for h in ("From", "Reply-To", "Return-Path", "Sender"):
        for _, a in getaddresses([str(hdr.get(h, "") or "")]):
            d = _dom(a)
            if d:
                doms.append(d)
    doms += [d.lower() for d in re.findall(r"(?:header\.d|header\.i|smtp\.mailfrom)=@?(?:[^@\s;]*@)?([\w.-]+)",
                                           ar or "", re.I)]
    return doms


def _fetch_headers(M, uids: list[int], batch: int = 100) -> list[bytes]:
    out = []
    for i in range(0, len(uids), batch):
        part = ",".join(str(u) for u in uids[i:i + batch])
        typ, data = M.uid("FETCH", part, f"(BODY.PEEK[HEADER.FIELDS ({HDR_FIELDS})])")
        if typ != "OK":
            continue
        out += [it[1] for it in data or [] if isinstance(it, tuple) and len(it) > 1 and it[1]]
    return out


def imap_scan(mb, since: datetime, firm_domains: set[str], own_addrs: set[str], *, opener=None,
              max_per_folder: int = 3000) -> dict:
    """Read-only: sales@ INBOX, All Mail and Spam since `since`. -> counts of mail from the firms we sent forms to,
    by where it sits (inbox / archived / spam) and its DMARC result, and mail claiming to be from our own address
    that another server sent."""
    from ..outreach_mail.common import find_folder, imap_close, imap_open, imap_search
    M = (opener or imap_open)(mb)
    res = {"scanned": Counter(), "firm": Counter(), "firm_dmarc_fail": Counter(), "self_from": Counter(),
           "examples": [], "errors": []}
    seen: dict[str, str] = {}
    try:
        folders = [("inbox", "INBOX"), ("spam", find_folder(M, "\\Junk", "[Gmail]/Spam")),
                   ("all", find_folder(M, "\\All", "[Gmail]/All Mail"))]
        for where, name in folders:
            if not name:
                continue
            try:
                typ, _ = M.select(f'"{name}"', readonly=True)
                if typ != "OK":
                    res["errors"].append(f"cannot open {name}")
                    continue
                uids = imap_search(M, "SINCE", since.strftime("%d-%b-%Y"))[-max_per_folder:]
                for raw in _fetch_headers(M, uids):
                    hdr = email.message_from_bytes(raw, policy=policy.default)
                    mid = str(hdr.get("Message-ID", "") or "").strip() or f"{where}:{len(seen)}"
                    if mid in seen:                   # All Mail repeats the inbox: first folder wins
                        continue
                    bucket = "archived" if where == "all" else where
                    seen[mid] = bucket
                    res["scanned"][bucket] += 1
                    ar = " ".join(str(v) for v in (hdr.get_all("Authentication-Results") or []))
                    au = _auth(ar)
                    from email.utils import parseaddr
                    frm = parseaddr(str(hdr.get("From", "") or ""))[1].lower()
                    doms = _cand_domains(hdr, ar)
                    hit = next((fd for fd in firm_domains for d in doms if dom_match(d, fd)), None)
                    # "from sales@" yet received from outside (Google adds Authentication-Results to incoming mail
                    # only; our own sent mail in All Mail has none) and not authenticated as us
                    spoof = frm in own_addrs and bool(ar.strip()) and au["dmarc"] != "pass"
                    if spoof:
                        res["self_from"][bucket] += 1
                    if hit:
                        res["firm"][bucket] += 1
                        if au["dmarc"] == "fail":
                            res["firm_dmarc_fail"][bucket] += 1
                    if (hit or spoof) and len(res["examples"]) < 12:
                        res["examples"].append({"where": bucket, "firm": hit or "", "from": frm,
                                                "subject": str(hdr.get("Subject", "") or "")[:60], **au})
            except Exception as e:               # one folder failing never stops the others
                res["errors"].append(f"{name}: {type(e).__name__}")
    finally:
        imap_close(M)
    return res


# ------------------------------------------------------------------ report
def _pct(a: float, b: float) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def render(res: dict, imap: dict | None = None) -> str:
    bot, assist = res["bot"], res["assist"]
    L = [f"Auto-reply audit: forms sent {res['since']:%d %b %H:%M} - {res['now']:%d %b %H:%M} UTC "
         f"({res['days']:g} days). Read-only.", ""]
    if not bot and not assist:
        return "\n".join(L + ["No forms sent in this window."])
    L.append(f"Bot forms sent: {len(bot)}. Anything back within {ACK_WINDOW_H} h: {res['acked']} "
             f"({_pct(res['acked'], len(bot))}).")
    kinds = Counter(s.back for s in bot if s.back)
    if kinds:
        L.append("  what came back: " + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))
    L.append(f"Expected for this mix of form tools (rough assumed rates, not measured): about {res['expected']:.1f}. "
             f"Chance of {res['acked']} or fewer if those rates were right: {res['p_low']:.1%}.")
    if res["p_low"] < 0.05:
        L.append("  -> fewer than even the low default rates explain: something is stopping replies on the way "
                 "(their spam check, their mail server, or ours). See docs/AUTOACK_FINDINGS.md.")
    if res["young"]:
        n = res["young"]
        L.append(f"  ({n} {'was' if n == 1 else 'were'} sent in the last hour; auto-replies usually come within minutes.)")
    if assist:
        a_ack = sum(s.acked for s in assist)
        L.append(f"Forms Ray sent through the assist lane: {len(assist)}, back: {a_ack} ({_pct(a_ack, len(assist))}).")

    L += ["", "By form tool (from the site's own answer)       sent  back  rate  assumed"]
    per = defaultdict(list)
    for s in bot:
        per[s.plugin].append(s)
    for name, ss in sorted(per.items(), key=lambda kv: -len(kv[1])):
        b = sum(s.acked for s in ss)
        L.append(f"  {name:<44} {len(ss):>4}  {b:>4}  {_pct(b, len(ss)):>4}  "
                 f"{ASSUMED_ACK.get(name, ASSUMED_ACK[NOT_KNOWN]):.0%}")

    L += ["", "By proof it arrived                               sent  back"]
    per = defaultdict(list)
    for s in bot:
        per[s.proof].append(s)
    names = {"email": "email (they mailed us)", "server": "server (their server said sent)",
             "page": "page (thank-you shown)", "unconfirmed": "unconfirmed (no clear answer)", "": "not recorded"}
    for p in PROOF_ORDER:
        if per.get(p):
            ss = per[p]
            L.append(f"  {names.get(p, p):<47} {len(ss):>4}  {sum(s.acked for s in ss):>4}")
    srv = [s for s in bot if s.plugin == "Contact Form 7" and s.proof in ("server", "email")]
    if srv:
        L.append(f"  Contact Form 7 said mail_sent for {len(srv)}: the spam plugins that hook into it (Akismet, CleanTalk, "
                 "WP Armour) passed them and their server handed the email on. A missing auto-reply there is most "
                 "likely their set-up (no auto-reply switched on) or their mail not reaching us.")

    no_box = [s for s in bot if s.email_box is False]
    if no_box:
        L.append(f"\nForms with no email box we filled: {len(no_box)} (they can't email an auto-reply).")
    with_dwell = [s for s in bot if isinstance(s.dwell, (int, float))]
    if with_dwell:
        L.append("\nPage open before Send (dwell)                     sent  back")
        for lo, hi, label in DWELL_BUCKETS:
            ss = [s for s in with_dwell if lo <= s.dwell < hi]
            if ss:
                L.append(f"  {label:<47} {len(ss):>4}  {sum(s.acked for s in ss):>4}")
    else:
        secs = [s.secs for s in bot if isinstance(s.secs, (int, float))]
        if secs:
            L.append(f"\nNo dwell logged yet (added 15 Dec). Active load+fill+send time: median "
                     f"{sorted(secs)[len(secs) // 2]:.0f} s; under 10 s: {sum(x < 10 for x in secs)} forms.")
    if res["tokens"]:
        L.append("\nSite check fields left empty (never filled by us): " +
                 ", ".join(f"{k} {n}" for k, n in res["tokens"].most_common(6)))
    if res["refusals"]:
        L.append("\nTurned down by the site after the click (not counted as sent): " +
                 ", ".join(f"{k} {n}" for k, n in res["refusals"].most_common()))

    if imap is not None:
        sc, fm = imap["scanned"], imap["firm"]
        L += ["", f"sales@ read-only ({sum(sc.values())} messages since {res['since']:%d %b}): "
              f"inbox {sc['inbox']}, archived {sc['archived']}, spam {sc['spam']}."]
        L.append(f"  From firms we sent forms to: inbox {fm['inbox']}, archived (skipped the inbox) {fm['archived']}, "
                 f"Spam {fm['spam']}; failed DMARC: {sum(imap['firm_dmarc_fail'].values())}.")
        sf = imap["self_from"]
        L.append(f"  Claiming to be from sales@ but sent by another server: {sum(sf.values())} "
                 f"(inbox {sf['inbox']}, archived {sf['archived']}, Spam {sf['spam']}) - typical of a form's auto-reply "
                 "that copies the sender's address into From. The bot's reply reader skips these.")
        for ex in imap["examples"][:8]:
            L.append(f"    [{ex['where']}] {ex['firm'] or ex['from']}: '{ex['subject']}' dmarc={ex['dmarc']} "
                     f"spf={ex['spf']}")
        if imap["errors"]:
            L.append("  (could not read: " + "; ".join(imap["errors"][:3]) + ")")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.ack_audit",
                                 description="Read-only: why so few auto-replies come back from our contact forms.")
    ap.add_argument("--days", type=float, default=2, help="how many days of sent forms (default 2)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    ap.add_argument("--imap", action="store_true", help="also look in sales@ (read-only): inbox, archived, Spam")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    res = analyse(db, a.days)
    imap = None
    if a.imap:
        mb = getattr(st, "sales_mailbox", None)
        if mb is None:
            print("(--imap: sales@ IMAP is not configured here; skipped)")
        else:
            doms = {s.domain for s in res["bot"] + res["assist"] if s.domain}
            imap = imap_scan(mb, res["since"], doms, {mb.address.lower()})
    print(render(res, imap))
    return 0


if __name__ == "__main__":
    sys.exit(main())
