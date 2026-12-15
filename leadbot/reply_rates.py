"""Reply rates: of the firms the bot contacted by contact form, and by email, how many wrote back for real.

A real reply is anything except an automatic 'thanks for your enquiry', a newsletter, an out-of-office or a bounce.
A reply whose subject looks like the notification a firm's website sent them about our form ('RE: New message
from Ray ConstFix', 'Re: New Form Entry: Contact Form', 'RE: Website Enquiry - ConstFix Ltd', 'Re: New Enquiry
from ...') counts as a form reply, even when it came from another domain, as long as it can be tied to a firm we
sent a form to (by the firm the reply was matched to, or the firm's name in the reply).

Counts are firms, by the day the bot contacted them (a reply on Wednesday to Tuesday's form counts for Tuesday).
Read-only, from the database. Used by the 18:00 report and /forms.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

NOT_REAL = ("bounce", "ooo", "autoack", "newsletter")
SITE_NOTICE = re.compile(r"new\s+(?:message|enquiry|inquiry|form\s+entry|submission|contact\s+request)\b|"
                         r"website\s+(?:enquiry|inquiry)|contact\s+form|form\s+submission|enquiry\s+form", re.I)
CHANNELS = ("form", "email")
_LEGAL = re.compile(r"\b(?:ltd|limited|llp|plc|llc|inc|co|company|group|uk)\b")


def _norm(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", (name or "").lower().replace("&", " and "))
    return " ".join(_LEGAL.sub(" ", s).split())


def _day(ctx, utc: str | None) -> str | None:
    """A stored UTC time ('YYYY-MM-DD HH:MM:SS') as the UK date."""
    if not utc:
        return None
    try:
        dt = datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return utc[:10]
    tz = ctx.now().tzinfo
    return (dt.astimezone(tz) if tz else dt).date().isoformat()


def is_site_notice(subject: str) -> bool:
    return bool(SITE_NOTICE.search(subject or ""))


def reply_rates(ctx) -> dict:
    """{'since': first send day, 'days': {day: {'form': [sent, replied], 'email': [...]}},
    'total': {'form': [sent, replied], 'email': [...]},
    'by_fact': {'form': {'fact': [sent, replied], 'nofact': [...]}, 'email': {...}}} - firms, not messages.
    by_fact compares firms whose first message had their own fact with the fact fallback's firms (agent 13:
    messages.fact_fallback=1 on any of the firm's sends on that channel)."""
    db = ctx.db
    sends = db.all("SELECT m.firm_id, m.channel, m.sent_at, f.name, COALESCE(m.fact_fallback, 0) AS ff "
                   "FROM messages m LEFT JOIN firms f ON f.id=m.firm_id "
                   "WHERE m.status='sent' AND m.sent_at IS NOT NULL AND m.channel IN ('form','email') "
                   "AND m.kind NOT IN ('reply','apology') ORDER BY m.sent_at")
    by_firm: dict[tuple[int, str], list[str]] = {}          # (firm, channel) -> send times (UTC, ascending)
    sent_day: dict[tuple[str, str], set] = {}                # (day, channel) -> firms
    form_names: dict[str, set] = {}                          # normalised firm name -> firm ids sent a form
    nofact: set[tuple[int, str]] = set()                     # (firm, channel) that got the fact fallback's wording
    for s in sends:
        by_firm.setdefault((s["firm_id"], s["channel"]), []).append(s["sent_at"])
        if s["ff"] == 1:
            nofact.add((s["firm_id"], s["channel"]))
        sent_day.setdefault((_day(ctx, s["sent_at"]), s["channel"]), set()).add(s["firm_id"])
        if s["channel"] == "form" and len(_norm(s["name"])) >= 6:
            form_names.setdefault(_norm(s["name"]), set()).add(s["firm_id"])
    replied_day: dict[tuple[str, str], set] = {}
    q = ",".join("?" * len(NOT_REAL))
    for r in db.all("SELECT r.firm_id, r.subject, r.snippet, r.received_at, m.firm_id AS mfirm, m.channel AS mch "
                    f"FROM replies r LEFT JOIN messages m ON m.id=r.message_id WHERE r.category IS NOT NULL "
                    f"AND r.category NOT IN ({q})", NOT_REAL):
        firm = r["firm_id"] or r["mfirm"]
        notice = is_site_notice(r["subject"])
        if firm is None and notice:                          # not matched to a firm: the firm's name in the reply
            text = " " + _norm(f"{r['subject'] or ''} {r['snippet'] or ''}") + " "
            hits = {f for n, ids in form_names.items() if f" {n} " in text for f in ids}
            firm = hits.pop() if len(hits) == 1 else None
        if firm is None:
            continue
        if notice and (firm, "form") in by_firm:
            ch = "form"
        elif r["mch"] in CHANNELS and (firm, r["mch"]) in by_firm:
            ch = r["mch"]
        else:                                                # the channel the bot last used before the reply
            last = [(t, c) for c in CHANNELS for t in by_firm.get((firm, c), []) if t <= (r["received_at"] or "~")]
            if not last:
                continue
            ch = max(last)[1]
        times = by_firm.get((firm, ch), [])
        before = [t for t in times if t <= (r["received_at"] or "~")] or times
        if not before:
            continue
        replied_day.setdefault((_day(ctx, before[-1]), ch), set()).add(firm)
    days: dict[str, dict] = {}
    for (d, ch), firms in sent_day.items():
        days.setdefault(d, {c: [0, 0] for c in CHANNELS})[ch][0] = len(firms)
    for (d, ch), firms in replied_day.items():
        days.setdefault(d, {c: [0, 0] for c in CHANNELS})[ch][1] = len(firms)
    total, by_fact = {}, {}
    for ch in CHANNELS:
        sent_firms = {f for (_d, c), fs in sent_day.items() if c == ch for f in fs}
        rep_firms = {f for (_d, c), fs in replied_day.items() if c == ch for f in fs}
        total[ch] = [len(sent_firms), len(rep_firms & sent_firms)]
        nf = {f for f in sent_firms if (f, ch) in nofact}
        by_fact[ch] = {"fact": [len(sent_firms - nf), len((rep_firms & sent_firms) - nf)],
                       "nofact": [len(nf), len(rep_firms & nf)]}
    return {"since": min(days) if days else None, "days": days, "total": total, "by_fact": by_fact}


def fact_line(r: dict) -> str | None:
    """'with their own fact: forms 3 of 120 (3%) · no site fact: forms 1 of 40 (3%)', only once there are
    fact-fallback sends (agent 13)."""
    bf = r.get("by_fact") or {}
    if not any(bf.get(ch, {}).get("nofact", [0])[0] for ch in CHANNELS):
        return None
    parts = []
    for ch, label in (("form", "forms"), ("email", "emails")):
        x = bf.get(ch) or {}
        if x.get("nofact", [0])[0]:
            parts.append(f"{label}: own fact {x['fact'][1]} of {x['fact'][0]}{_pct(*x['fact'])}, "
                         f"no site fact {x['nofact'][1]} of {x['nofact'][0]}{_pct(*x['nofact'])}")
    return "🧪 Replies with vs without the firm's own fact: " + " · ".join(parts)


def _pct(sent: int, replied: int) -> str:
    if not sent:
        return ""
    p = 100.0 * replied / sent
    return " (<1%)" if 0 < p < 1 else f" ({p:.0f}%)"


def _pair(label: str, sr: list[int]) -> str:
    return f"{label} {sr[1]} of {sr[0]}{_pct(*sr)}"


def _date(d: str) -> str:
    return datetime.strptime(d, "%Y-%m-%d").strftime("%a %d %b")


def report_line(ctx) -> str | None:
    """One line for the 18:00 report."""
    r = reply_rates(ctx)
    if not r["since"]:
        return None
    today = ctx.now().date().isoformat()
    t = r["days"].get(today, {c: [0, 0] for c in CHANNELS})
    tot = r["total"]
    line = ("📮 Real replies (not auto-replies), firms who wrote back: "
            f"{_pair('forms', tot['form'])}, {_pair('emails', tot['email'])} since {_date(r['since'])}"
            f" · sent today: {_pair('forms', t['form'])}, {_pair('emails', t['email'])}")
    fl = fact_line(r)
    return f"{line}\n{fl}" if fl else line


def forms_lines(ctx, last_days: int = 7) -> list[str]:
    """For /forms: the last few days by the day the bot contacted them, then the total since go-live."""
    r = reply_rates(ctx)
    if not r["since"]:
        return []
    out = ["💬 Firms who wrote back for real (not auto-replies), by the day we contacted them:"]
    for d in sorted(r["days"], reverse=True)[:last_days]:
        v = r["days"][d]
        out.append(f" {_date(d)}: {_pair('forms', v['form'])} · {_pair('emails', v['email'])}")
    tot = r["total"]
    out.append(f"Since {_date(r['since'])}: {_pair('forms', tot['form'])} · {_pair('emails', tot['email'])}")
    fl = fact_line(r)
    if fl:
        out.append(fl)
    return out
