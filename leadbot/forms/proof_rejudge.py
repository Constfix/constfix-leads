"""Re-judge the STORED proof levels of recent form sends with today's rules (BUG1, coordinator 16 Dec).

The daily cap counts forms the site ACCEPTED (proof level email / server / page), so a stored level that today's rules
would not give must not keep counting. Only what the stored evidence shows is re-judged - no browser, no network:

  refused_thanks  a thank-you (page / server) whose only network evidence is refusals - 'the site's server refused it
                  (HTTP 405)', 'their site had an error (HTTP 500)', 'failed in the browser' - and nothing taken
                  (live #432 ecolionhousing: 'Success!' was the Send link's own label, the only request got HTTP 405)
  formsubmit      a 'form service: accepted' proof with no thank-you words, on a form that posts to FormSubmit
                  (firms.form_notes signals action_host): FormSubmit's 'This form needs Activation' page holds the
                  message (live #403 leawayservices)

A re-judged level is never stronger than before and never 'failed' (old rows don't show every request; their status
and contact history stay as they are): accepted -> 'unconfirmed' (not sure). What today's rules would also say but
the stored evidence can't show is only counted in the report (email-app forms - already 'failed', their reason
differs; 'thank-you with no request carrying our message' - older sends kept no such record).

Each change: messages.proof_level_before keeps the old level (added column, nothing deleted), proof_net gets a
'rejudged: ...' note in front, a 'proof_rejudged' event. Idempotent (a row with proof_level_before is never touched
again). Undo: python -m leadbot.forms.proof_rejudge --undo [--apply]. Switch: limits forms.proof_rejudge
{on: false, days: 7} (also in the app's Settings); the bot applies it hourly while on. Read-only report (allowlisted):
    python -m leadbot.forms.proof_rejudge --report [--days 7] [--examples 20]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter

VERSION = "1"
COL = "proof_level_before"
ACCEPTED_LEVELS = ("email", "server", "page")
TAKEN = re.compile(r"took the form|accepted|said ok|mail_sent|success|is_valid|carrier: (?!none|unknown)", re.I)
REFUSED = re.compile(r"refused it|had an error|failed in the browser|forbidden|blocked|said no|"
                     r"\bhttp (?:4\d\d|5\d\d)\b|\b(?:403|404|405|406|409|410|429|5\d\d)\b", re.I)
FORM_SERVICE = re.compile(r"form service: accepted|formsubmit", re.I)
MAIL_BTN_HINT = re.compile(r"^\W*(?:prepare|compose|draft)\b.{0,25}\b(?:e-?mail|enquiry|inquiry|message|note)\b", re.I)


def settings(ctx) -> dict:
    try:
        cfg = ctx.limits.get("forms", "proof_rejudge", default={}) or {}
    except Exception:                 # noqa: BLE001
        cfg = {}
    try:
        days = max(1, min(30, int(cfg.get("days", 7))))
    except (TypeError, ValueError):
        days = 7
    return {"on": cfg.get("on", False) is True, "days": days}


def has_column(db) -> bool:
    try:
        return COL in {r["name"] for r in db.all("PRAGMA table_info(messages)")}
    except Exception:                 # noqa: BLE001 - a read-only connection may refuse PRAGMA
        return False


def ensure_column(db) -> None:
    """Additive: messages.proof_level_before (the stored level before a re-judge). Never drops anything."""
    if not has_column(db):
        db.execute(f"ALTER TABLE messages ADD COLUMN {COL} TEXT")


def _action_host(form_notes: str | None) -> str:
    try:
        d = json.loads(form_notes or "{}")
    except ValueError:
        return ""
    sig = d.get("signals") if isinstance(d, dict) else None
    return str((sig or {}).get("action_host") or "") if isinstance(sig, dict) else ""


def judge(row) -> tuple[str, str, str] | None:
    """(new level, rule, why) when today's rules - on the stored evidence - wouldn't accept this proof, else None."""
    level = row["proof_level"]
    if level not in ("page", "server"):
        return None
    net = row["proof_net"] or ""
    if net.startswith(("carrier:", "rejudged:")):        # judged with today's rules when it was sent / already done
        return None
    notes = [n.strip() for n in net.split(";") if n.strip()]
    taken = [n for n in notes if TAKEN.search(n)]
    refused = [n for n in notes if REFUSED.search(n) and not TAKEN.search(n)]
    if refused and not taken:
        return "unconfirmed", "refused_thanks", \
            f"the thank-you was shown but their server only refused it ({refused[0][:60]}) - not sure it arrived"
    if FORM_SERVICE.search(net) and not (row["proof_text"] or "").strip() and \
            "formsubmit" in (_action_host(row["form_notes"]) + " " + net).lower():
        return "unconfirmed", "formsubmit", \
            "FormSubmit answered with no thank-you (its 'This form needs Activation' page holds messages) - not sure"
    return None


def candidates(db, days: int, include_done: bool = False) -> list:
    done = "" if include_done or not has_column(db) else f" AND m.{COL} IS NULL"
    return db.all("SELECT m.id, m.firm_id, m.status, m.proof_level, m.proof_text, m.proof_net, m.sent_at, m.variant, "
                  "m.blocked_reason, f.name, f.domain, f.form_notes FROM messages m JOIN firms f ON f.id=m.firm_id "
                  "WHERE m.channel='form' AND m.status='sent' AND m.proof_level IN ('page','server') "
                  f"AND m.created_at >= datetime('now', ?){done} ORDER BY m.id", (f"-{int(days)} days",))


def _today_bounds(now) -> tuple[str, str]:
    from datetime import timedelta, timezone
    day = now.astimezone(timezone.utc).date()
    return f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"


def plan(db, days: int, now) -> dict:
    """What a re-judge would change (nothing is written)."""
    lo, hi = _today_bounds(now)
    own = lambda r: (r["variant"] or "") not in ("assist", "by_hand")         # noqa: E731 - as the cap counts
    out = {"looked": 0, "changes": [], "by_rule": Counter(), "moves": Counter(), "today_accepted_less": 0}
    for r in candidates(db, days):
        out["looked"] += 1
        j = judge(r)
        if not j:
            continue
        new, rule, why = j
        out["changes"].append({"id": r["id"], "firm": r["name"], "domain": r["domain"], "from": r["proof_level"],
                               "to": new, "rule": rule, "why": why, "sent_at": r["sent_at"]})
        out["by_rule"][rule] += 1
        out["moves"][f"{r['proof_level']} -> {new}"] += 1
        if own(r) and lo <= (r["sent_at"] or "") < hi and not (r["blocked_reason"] or "").startswith("sent_unconfirmed"):
            out["today_accepted_less"] += 1
    return out


def apply(ctx, days: int | None = None) -> dict | None:
    """Apply the plan (the hourly job while switched on). Idempotent; None when switched off."""
    st = settings(ctx)
    if days is None:
        if not st["on"]:
            return None
        days = st["days"]
    db = ctx.db
    ensure_column(db)
    p = plan(db, days, ctx.now())
    done = 0
    for c in p["changes"]:
        cur = db.execute(f"UPDATE messages SET {COL}=proof_level, proof_level=?, "
                         "proof_net='rejudged: ' || ? || '; ' || COALESCE(proof_net,'') "
                         f"WHERE id=? AND proof_level=? AND {COL} IS NULL", (c["to"], c["why"], c["id"], c["from"]))
        if cur.rowcount:
            done += 1
            db.log_event("proof_rejudged", None, "forms", {"message_id": c["id"], "from": c["from"], "to": c["to"],
                                                           "rule": c["rule"], "why": c["why"], "version": VERSION})
    if done:
        db.log_event("proof_rejudge", source="forms", data={"changed": done, "by_rule": dict(p["by_rule"]),
                                                            "today_accepted_less": p["today_accepted_less"]})
    return {"looked": p["looked"], "changed": done, "by_rule": dict(p["by_rule"]),
            "today_accepted_less": p["today_accepted_less"]}


def undo(ctx, apply_it: bool = False) -> dict:
    """Put every re-judged level back (proof_level_before -> proof_level; the 'rejudged:' note is taken off)."""
    db = ctx.db
    if not has_column(db):
        return {"found": 0, "restored": 0}
    rows = db.all(f"SELECT id, proof_level, {COL} AS before, proof_net FROM messages WHERE {COL} IS NOT NULL")
    out = {"found": len(rows), "restored": 0}
    if not apply_it:
        return out
    for r in rows:
        net = re.sub(r"^rejudged: [^;]*; ?", "", r["proof_net"] or "")
        cur = db.execute(f"UPDATE messages SET proof_level={COL}, {COL}=NULL, proof_net=? WHERE id=? AND {COL}=?",
                         (net or None, r["id"], r["before"]))
        if cur.rowcount:
            out["restored"] += 1
            db.log_event("proof_rejudge_undo", None, "forms", {"message_id": r["id"], "back_to": r["before"]})
    return out


def not_judgeable(db, days: int) -> dict:
    """What today's rules would also say but the stored evidence can't show (report only)."""
    out = {"page_without_network": 0, "email_app_failed": 0}
    out["page_without_network"] = db.scalar(
        "SELECT COUNT(*) FROM messages WHERE channel='form' AND status='sent' AND proof_level='page' AND "
        "COALESCE(proof_net,'')='' AND created_at >= datetime('now', ?)", (f"-{int(days)} days",), 0) or 0
    for r in db.all("SELECT data FROM events WHERE type='form_failed' AND ts >= datetime('now', ?)", (f"-{int(days)} days",)):
        try:
            d = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        btn = ((d.get("send_button") or {}).get("text") or "") if isinstance(d.get("send_button"), dict) else ""
        if MAIL_BTN_HINT.search(btn) and "form is unchanged" in (d.get("detail") or ""):
            out["email_app_failed"] += 1
    return out


def report(a) -> str:
    """Read-only dry run: how many stored proofs change, from what to what, how many leave today's accepted count."""
    from datetime import datetime, timezone

    from ..audit import RODB
    from ..config import load_settings
    st = load_settings()
    db = RODB(a.db or st.db_path)
    p = plan(db, a.days, datetime.now(timezone.utc))
    nj = not_judgeable(db, a.days)
    applied = db.scalar(f"SELECT COUNT(*) FROM messages WHERE {COL} IS NOT NULL", (), 0) if has_column(db) else 0
    out = [f"Proof re-judge dry run (version {VERSION}, last {a.days} days): {p['looked']} accepted form proofs "
           f"(page / server) looked at; {len(p['changes'])} would change; today's accepted count would drop by "
           f"{p['today_accepted_less']}. Already re-judged: {applied}.",
           "Moves: " + (", ".join(f"{k} {v}" for k, v in p["moves"].most_common()) or "none"),
           "By rule: " + (", ".join(f"{k} {v}" for k, v in p["by_rule"].most_common()) or "none"),
           f"Not re-judgeable from stored evidence: {nj['page_without_network']} 'page' proofs with no network record "
           f"(older sends); {nj['email_app_failed']} email-app forms already 'failed' (only their reason differs).", ""]
    for c in p["changes"][: a.examples]:
        out.append(f"  #{c['id']}  {c['firm'][:40]} ({c['domain']})  {c['from']} -> {c['to']}  [{c['rule']}]  "
                   f"{c['why'][:110]}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.proof_rejudge",
                                 description="Re-judge stored form proof levels with today's rules.")
    ap.add_argument("--report", action="store_true", help="read-only dry run")
    ap.add_argument("--undo", action="store_true", help="put re-judged levels back (dry run without --apply)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--examples", type=int, default=20)
    ap.add_argument("--db")
    a = ap.parse_args(argv)
    if a.report:
        print(report(a))
        return 0
    if a.undo:
        from ..context import build_context
        print(json.dumps(undo(build_context(), a.apply)))
        return 0
    ap.error("give --report (read-only) or --undo [--apply]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
