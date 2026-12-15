"""Live-safety watch (read-only). Run every hour on go-live day:

    docker compose exec -T leadbot python -m leadbot.livewatch            # last 60 minutes
    docker compose exec -T leadbot python -m leadbot.livewatch --minutes 180

Prints every email / form actually sent in the window, then the MUST-BE-0 checks:
  A. a send to a firm that was already blocked at the time (suppressed domain / name / email / phone, or status
     excluded / dup / approved set before the send)
  B. two cold sends to the same firm less than 14 days apart
  C. a sent message containing info@constfix.co.uk or 020 8144 8113 (any spelling)
then gate refusals by reason (top 10) and forms / emails per hour. Exit code 1 if any MUST-BE-0 check fails.
Changes nothing; prints no secrets.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

from .context import UK, build_context
from .facts import identity_problem

COLD = ("first", "followup", "rotation", "prospect")
SENTLIKE = "(m.status IN ('sent','sending') OR (m.status='failed' AND m.sent_at IS NOT NULL))"
BLOCKING_STATUS = ("excluded", "dup", "approved")


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _uk(ts: str | None) -> str:
    try:
        return datetime.strptime((ts or "")[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) \
            .astimezone(UK).strftime("%d %b %H:%M")
    except ValueError:
        return ts or ""


def _norm_reason(r: str) -> str:
    r = re.sub(r"[\w.-]+@[\w.-]+", "<email>", r or "")
    r = re.sub(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\.[a-z]{2,}\b", "<domain>", r)
    r = re.sub(r"\b\d{4}-\d\d-\d\d\b", "<date>", r)
    r = re.sub(r"'[^']*'", "'…'", r)
    return re.sub(r"\d+", "#", r)[:90]


def _blocked_before(db, m) -> list[str]:
    """Why this firm was already off-limits when we sent to it (rows created before the send). Empty = fine."""
    from .checker import rules
    from .checker.gate import firm_phones
    sent_at, why = m["sent_at"], []
    firm = db.one("SELECT * FROM firms WHERE id=?", (m["firm_id"],))
    if firm is None:
        return why

    def sup(kind, value):
        r = db.one("SELECT created_at FROM suppression WHERE kind=? AND value=?", (kind, value))
        return r is not None and r["created_at"] <= sent_at
    for d in rules.domain_chain(firm["domain"] or "") if firm["domain"] else []:
        if sup("domain", d):
            why.append(f"domain {d} suppressed")
    hit = rules.suppressed_name(db, firm["name"])
    if hit and sup("name", hit):
        why.append(f"name '{hit}' suppressed")
    if m["contact_id"]:
        c = db.one("SELECT email FROM contacts WHERE id=?", (m["contact_id"],))
        if c and sup("email", c["email"].lower()):
            why.append(f"email {c['email']} suppressed")
    for p in firm_phones(db, firm):
        digits = re.sub(r"\D", "", str(p))
        for v in {digits, "0" + digits[2:] if digits.startswith("44") else digits}:
            if sup("phone", v):
                why.append("phone suppressed")
    if firm["status"] in BLOCKING_STATUS:
        ev = db.one("SELECT ts FROM events WHERE firm_id=? AND type=? ORDER BY id LIMIT 1", (firm["id"], firm["status"]))
        when = ev["ts"] if ev else firm["updated_at"]
        if when and when <= sent_at:
            why.append(f"status {firm['status']} since {_uk(when)}")
    return why


def watch(ctx, minutes: int = 60) -> dict:
    db, now = ctx.db, ctx.now()
    since = _utc(now - timedelta(minutes=minutes))
    sends = db.all(
        f"SELECT m.*, f.name AS firm, f.domain FROM messages m LEFT JOIN firms f ON f.id=m.firm_id "
        f"WHERE {SENTLIKE} AND m.sent_at>=? AND m.kind IN ({','.join('?' * len(COLD))}) ORDER BY m.sent_at",
        (since, *COLD))
    out: dict = {"minutes": minutes, "dry_run": ctx.dry_run, "sends": [], "blocked_sends": [], "duplicates": [],
                 "identity": [], "refusals": [], "rates": {}}
    for m in sends:
        out["sends"].append({"time": _uk(m["sent_at"]), "firm": m["firm"], "domain": m["domain"], "channel": m["channel"],
                             "kind": m["kind"], "variant": m["variant"], "status": m["status"]})
        why = _blocked_before(db, m)
        if why:
            out["blocked_sends"].append({"message": m["id"], "firm": m["firm"], "why": why})
        prev = db.one(f"SELECT m.id, m.sent_at, m.channel FROM messages m WHERE m.firm_id=? AND m.id!=? AND {SENTLIKE} "
                      f"AND m.kind IN ({','.join('?' * len(COLD))}) AND m.sent_at<=? AND m.sent_at>? ORDER BY m.sent_at DESC",
                      (m["firm_id"], m["id"], *COLD, m["sent_at"],
                       _utc(datetime.strptime(m["sent_at"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                            - timedelta(days=14))))
        if prev:
            out["duplicates"].append({"firm": m["firm"], "this": f"{m['channel']} {_uk(m['sent_at'])}",
                                      "earlier": f"{prev['channel']} {_uk(prev['sent_at'])}"})
        bad = identity_problem(f"{m['subject'] or ''}\n{m['body'] or ''}")
        if bad:
            out["identity"].append({"message": m["id"], "firm": m["firm"], "problem": bad})
    reasons = Counter()
    for e in db.all("SELECT data FROM events WHERE type='send_gate' AND ts>=?", (since,)):
        try:
            d = json.loads(e["data"] or "{}")
        except ValueError:
            continue
        if not d.get("ok"):
            reasons[_norm_reason(str(d.get("reason", "")))] += 1
    out["refusals"] = reasons.most_common(10)
    hours = max(minutes / 60.0, 1e-9)
    forms = sum(1 for s in out["sends"] if s["channel"] == "form")
    emails = sum(1 for s in out["sends"] if s["channel"] == "email")
    out["rates"] = {"forms": forms, "emails": emails, "forms_per_hour": round(forms / hours, 1),
                    "emails_per_hour": round(emails / hours, 1)}
    out["ok"] = not (out["blocked_sends"] or out["duplicates"] or out["identity"])
    return out


def render(r: dict) -> str:
    lines = [f"== ConstFix live watch: last {r['minutes']} min{' (DRY RUN)' if r['dry_run'] else ''} =="]
    lines.append(f"Sent: {len(r['sends'])} ({r['rates']['forms']} forms, {r['rates']['emails']} emails)")
    for s in r["sends"]:
        lines.append(f"  {s['time']}  {s['channel']:5} {s['kind']:8} {s['variant'] or '-':10} {s['firm']} ({s['domain']})"
                     + ("" if s["status"] == "sent" else f"  [{s['status']}]"))
    for title, key in (("A. sent to a firm already blocked", "blocked_sends"),
                       ("B. same firm twice within 14 days", "duplicates"),
                       ("C. info@ / 020 8144 8113 in a sent message", "identity")):
        rows = r[key]
        lines.append(f"{'PASS' if not rows else 'FAIL'}  {title}: {len(rows)}")
        for x in rows[:20]:
            lines.append(f"      {x}")
    lines.append("Gate refusals (top 10):")
    for reason, n in r["refusals"] or [("none", 0)]:
        lines.append(f"  {n:4}  {reason}")
    lines.append(f"Rate: {r['rates']['forms_per_hour']} forms/hour, {r['rates']['emails_per_hour']} emails/hour")
    lines.append("ALL MUST-BE-0 CHECKS PASS" if r["ok"] else "FAIL: send /pause in Telegram and look before going on")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.livewatch")
    ap.add_argument("--minutes", type=int, default=60)
    args = ap.parse_args(argv)
    r = watch(build_context(), args.minutes)
    print(render(r))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
