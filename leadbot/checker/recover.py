"""Firms parked on routes that closed tonight, put back on the route the CURRENT rules give them (ENH2, 16 Dec;
coordinator, with Ray's rules):

  - Ray 16 Dec 00:13 ("we cannot send on email all those it hurts smtp"): a firm whose form doesn't work - its own mail
    is broken, the form address is dead (404 / 409 / 410), 'something went wrong', a firewall refused it - is NOT moved
    to email. Ray 04:57: bot-wall sites never emailed; CAPTCHA forms skipped.
  - The ONLY exception: a 'form' that just opens an email program / WhatsApp (mailto; Ray 04:04 + the coordinator) takes
    the normal no-form route - the email lane when the firm has an address passing contact_sendable (with the address
    rules: outreach_mail/address_rules.py), else no channel.

What it does:
 1. channel 'ray' (Ray's send-by-hand list): the list is off (forms.by_hand_list false) and close_open() only moved
    firms whose item was still OPEN - 17 verified firms whose item had already been dismissed were left on 'ray', a
    route that no longer exists (diag 20261216-enh2-g). Mailto ones -> the normal no-form route; every other one ->
    channel 'none' with its reason kept in form_notes.form_problem (form doesn't work). Never email.
 2. channel 'none' whose reason is a mailto / email-app-only form -> the normal no-form route. Everything else stays.
 3. channel 'assist' left over while the CAPTCHA queue is off (Ray 04:57 'skip'; 1 live at 04:22) -> 'none'.
Every move is an event 'park_recovered' {from, to, why}; nothing is deleted; undo: python -m leadbot.checker.recover
--undo --apply (a firm moved since is left alone). Runs once by itself after the release (auto_once, from job
big_managers, before its sweep).

Read-only report (diagnostics allowlist): python -m leadbot.checker.recover --report
  the plan above + the WAITING POOL for Ray: verified / contacted firms by what they wait on (the bot's 2-week form
  rotation, the 30-day gap after an email, Ray's own 8-14 Dec forms and emails, tried today) and when each group can
  be contacted again - the same rules as the send gate (gate.touches), dates in weekly groups.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

RUN_KEY = "park_recover_ran"
RUN_VERSION = "2026-12-16a"
EVENT = "park_recovered"
MAILTO = re.compile(r"(?i)mailto|email program|email app|e-?mail client|whatsapp|opens an email|composer")


def _notes(f) -> dict:
    try:
        return json.loads(f["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


def _last(db, fid: int, type_: str, key: str) -> str:
    r = db.one("SELECT data FROM events WHERE firm_id=? AND type=? ORDER BY id DESC LIMIT 1", (fid, type_))
    try:
        return str((json.loads(r["data"] or "{}") or {}).get(key) or "") if r else ""
    except (ValueError, TypeError):
        return ""


def reason_of(db, f) -> tuple[str, bool]:
    """(why the firm's form route stopped, is it a mailto / email-app-only form)."""
    n = _notes(f)
    q = db.one("SELECT detail FROM ray_queue WHERE kind='form_by_hand' AND firm_id=? ORDER BY id DESC LIMIT 1",
               (f["id"],))
    hand = ""
    if q:
        try:
            hand = str((json.loads(q["detail"] or "{}") or {}).get("why") or "")
        except (ValueError, TypeError):
            hand = ""
    why = (n.get("form_problem") or hand or _last(db, f["id"], "form_rerouted", "why")
           or _last(db, f["id"], "form_skipped", "reason") or "")
    mailto = bool(n.get("mailto") or n.get("mailto_form") or n.get("composer")) or bool(MAILTO.search(why))
    blocked = bool(n.get("captcha")) or (bool(re.search(r"(?i)captcha|challenge|bot check|firewall|HTTP 4\d\d", why))
                                         and not MAILTO.search(why))
    return why[:240], mailto and not blocked           # a CAPTCHA / bot wall / firewall reason wins: stays skipped


def _sendable(ctx, fid: int) -> list:
    from .check import contact_sendable
    return [c for c in ctx.db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0 ORDER BY is_generic, id", (fid,))
            if contact_sendable(ctx, c)]


def plan(ctx) -> list[dict]:
    """-> [{firm_id, name, status, from, to, why, kind}] (read-only)."""
    from leadbot.forms import by_hand
    db = ctx.db
    out = []
    if not by_hand.enabled(ctx.limits):
        for f in db.all("SELECT * FROM firms WHERE channel='ray' AND status IN ('verified','contacted') ORDER BY id"):
            if db.one("SELECT 1 FROM ray_queue WHERE kind='form_by_hand' AND firm_id=? AND status='open'", (f["id"],)):
                continue                                   # still open: close_open() handles it as before
            why, mailto = reason_of(db, f)
            to = ("email" if _sendable(ctx, f["id"]) else "none") if mailto else "none"
            out.append({"firm_id": f["id"], "name": f["name"], "status": f["status"], "from": "ray", "to": to,
                        "why": why or "send-by-hand list closed", "kind": "mailto" if mailto else "form doesn't work"})
    try:                                                   # CAPTCHA queue off (Ray 04:57 'skip'): an 'assist' left
        from leadbot.assist.core import queue_allowed      # over is a closed route too -> 'none' (CAPTCHA: skipped)
        captcha_off = not queue_allowed(ctx)
    except Exception:                                      # noqa: BLE001
        captcha_off = False
    if captcha_off:
        for f in db.all("SELECT * FROM firms WHERE channel='assist' AND status IN ('verified','contacted') ORDER BY id"):
            out.append({"firm_id": f["id"], "name": f["name"], "status": f["status"], "from": "assist", "to": "none",
                        "why": "CAPTCHA form: skipped (CAPTCHA queue closed)", "kind": "captcha"})
    for f in db.all("SELECT * FROM firms WHERE channel='none' AND status='verified' ORDER BY id"):
        why, mailto = reason_of(db, f)
        if not mailto:
            continue                                       # Ray: no email because a form doesn't work
        if _sendable(ctx, f["id"]):
            out.append({"firm_id": f["id"], "name": f["name"], "status": f["status"], "from": "none", "to": "email",
                        "why": why, "kind": "mailto"})
    return out


def apply(ctx, rows: list[dict]) -> dict:
    done = Counter()
    for r in rows:
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (r["firm_id"],))
        if f is None or f["channel"] != r["from"]:
            continue                                       # moved since the plan
        notes = _notes(f)
        if r["to"] == "none" and not notes.get("form_problem"):
            notes = {**notes, "usable": False, "form_problem": r["why"][:240]}
        if r["kind"] == "mailto":
            notes = {**notes, "usable": False, "mailto": True}
        ctx.db.execute("UPDATE firms SET channel=?, form_notes=?, updated_at=datetime('now') WHERE id=? AND channel=?",
                       (r["to"], json.dumps(notes), r["firm_id"], r["from"]))
        ctx.db.log_event(EVENT, r["firm_id"], "checker", {"from": r["from"], "to": r["to"], "why": r["why"][:200],
                                                          "kind": r["kind"]})
        if r["to"] == "email":
            ctx.db.log_event("form_mailto_to_email", r["firm_id"], "checker", {"why": r["why"][:80], "via": EVENT})
        done[f"{r['from']}->{r['to']}"] += 1
    return dict(done)


def undo(ctx, apply_: bool = False) -> list[dict]:
    """Every park_recovered move back, unless the firm has moved again since."""
    out = []
    for e in ctx.db.all("SELECT id, firm_id, data FROM events WHERE type=? ORDER BY id DESC", (EVENT,)):
        d = json.loads(e["data"] or "{}")
        f = ctx.db.one("SELECT channel FROM firms WHERE id=?", (e["firm_id"],))
        if f is None or f["channel"] != d.get("to") or ctx.db.kv_get(f"park_undone:{e['id']}"):
            continue
        out.append({"firm_id": e["firm_id"], "back_to": d.get("from"), "from": d.get("to")})
        if apply_:
            ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?", (d.get("from"),
                                                                                              e["firm_id"]))
            ctx.db.kv_set(f"park_undone:{e['id']}", "1")
            ctx.db.log_event("park_recover_undone", e["firm_id"], "checker", d)
    return out


def auto_once(ctx) -> dict | None:
    """Once after the release (no laptop on the server). Never twice."""
    if getattr(ctx, "dry_run", False) or ctx.db.kv_get(RUN_KEY) == RUN_VERSION:
        return None
    ctx.db.kv_set(RUN_KEY, RUN_VERSION)
    done = apply(ctx, plan(ctx))
    ctx.db.log_event("park_recover_auto", None, "checker", done)
    return done


# ---------------------------------------------------------------- the waiting pool (read-only)
def _week(d: date, today: date) -> str:
    if d <= today:
        return "now"
    if d == today + timedelta(days=1):
        return "tomorrow"
    monday = d - timedelta(days=d.weekday())
    return f"week of {monday.strftime('%d %b')}"


def waiting(ctx, today: date | None = None) -> list[str]:
    """Verified / contacted firms by what they wait on and when they can be contacted again (send-gate rules)."""
    from .big_managers import email_gap_days, lane
    from .gate import RAY_CHANNEL, bot_touches, touches
    db = ctx.db
    today = today or ctx.now().date()
    lim = ctx.limits
    rot = int(lim.get("forms", "rotation_days", default=14) or 14)
    gap = int(lim.get("contact_rules", "min_days_between_messages", default=30) or 30)
    fup = int(lim.get("contact_rules", "followup_min_days", default=30) or 30)
    max_fup = int(lim.get("contact_rules", "max_cold_followups", default=1) or 1)
    groups: dict[str, list[date | None]] = defaultdict(list)
    for f in db.all("SELECT * FROM firms WHERE status IN ('verified','contacted') ORDER BY id"):
        ch = f["channel"] or "none"
        if ch not in ("form", "email"):
            groups[f"no route ({ch})"].append(None)
            continue
        past, replied = touches(ctx, f)
        if replied:
            groups["they replied: never cold again (Ray's conversation)"].append(None)
            continue
        bot = bot_touches(past)
        last = past[-1] if past else None
        if ch == "form":
            if not past:
                tried = db.kv_get(f"form_try:{f['id']}") == today.isoformat()
                groups["form: new, tried today -> again tomorrow" if tried else "form: new, ready"].append(
                    today + timedelta(days=1) if tried else today)
                continue
            if not any(c == "form" for _, c in past):
                groups["form: only emailed before (email rules apply, not the rotation)"].append(None)
                continue
            src = _source(db, f, last)
            wait = rot if last[1] == "form" else gap
            groups[f"form rotation: last touch {src} -> +{wait} days"].append(last[0] + timedelta(days=wait))
            continue
        # email lane
        if not bot and not past:
            groups["email: new, ready (08:00-12:00 weekdays, daily caps)"].append(today)
        elif not bot:                                     # only Ray's own emails so far
            groups[f"email: Ray emailed them -> +{gap} days"].append(last[0] + timedelta(days=gap))
        elif not any(c == "email" for _, c in bot):        # forms only (the bot's or Ray's December forms)
            big = bool(lane(ctx, f))
            wait = email_gap_days(ctx) if big else gap
            label = "big manager / Fixflo-Dwellant user" if big else "ordinary firm"
            src = _source(db, f, last)
            groups[f"email ({label}): last touch {src} -> +{wait} days"].append(last[0] + timedelta(days=wait))
        else:
            emails = [d for d, c in bot if c == "email"]
            if len(bot) - 1 >= max_fup:
                groups["email: first + follow-up used (no more cold email)"].append(None)
            else:
                after_ray = last[0] + timedelta(days=gap) if last[1] == RAY_CHANNEL else last[0]
                groups[f"email: follow-up after the first email -> +{fup} days"].append(
                    max(emails[0] + timedelta(days=fup), after_ray))
    lines = ["Waiting pool (verified + contacted firms; send-gate rules; dates = first day they can be contacted)"]
    for k in sorted(groups, key=lambda k: -len(groups[k])):
        ds = groups[k]
        dated = sorted(d for d in ds if d)
        if not dated:
            lines.append(f"  {len(ds):5}  {k}")
            continue
        by = Counter(_week(d, today) for d in dated)
        order = sorted(by, key=lambda w: (w != "now", w != "tomorrow", min(d for d in dated if _week(d, today) == w)))
        lines.append(f"  {len(ds):5}  {k}: " + ", ".join(f"{w} {by[w]}" for w in order))
    return lines


def _source(db, f, last) -> str:
    """Who made the last touch, in words."""
    if last is None:
        return "-"
    d, ch = last
    if ch == "email_ray":
        return f"Ray's email {d:%d %b}"
    h = db.one("SELECT source FROM contact_history WHERE domain=? AND contacted_on LIKE ? ORDER BY id DESC LIMIT 1",
               (f["domain"], f"{d.isoformat()}%")) if f["domain"] else None
    if h and str(h["source"]).startswith("forms_used"):
        return f"Ray's Dec form run {d:%d %b}"
    return f"bot {ch} {d:%d %b}"


# ---------------------------------------------------------------- read-only CLI
class _RO:
    """The read-only database plus the one DB method the gate needs (history_for), without its key backfill."""

    def __init__(self, path):
        from leadbot.audit import RODB
        self._db = RODB(path)
        self.path = path

    def __getattr__(self, name):
        return getattr(self._db, name)

    def history_for(self, domains, name):
        from .rules import name_variants
        doms = [d for d in dict.fromkeys(domains) if d]
        names = name_variants(name or "")
        parts, params = [], []
        if doms:
            parts.append(f"SELECT * FROM contact_history WHERE domain IN ({','.join('?' * len(doms))})")
            params += doms
        if names:
            q = ",".join("?" * len(names))
            parts += [f"SELECT * FROM contact_history WHERE name_key IN ({q})",
                      f"SELECT * FROM contact_history WHERE name_key2 IN ({q})"]
            params += names + names
        return self._db.all(" UNION ".join(parts) + " ORDER BY id", params) if parts else []


def report(ctx) -> str:
    rows = plan(ctx)
    lines = [f"Parked firms that get the route today's rules give them (read-only plan): {len(rows)}"]
    by = Counter(f"{r['from']} -> {r['to']} ({r['kind']})" for r in rows)
    lines += [f"  {v:4}  {k}" for k, v in by.most_common()]
    lines += [f"    #{r['firm_id']} {r['name'][:38]} ({r['status']}): {r['from']} -> {r['to']} - {r['why'][:80]}"
              for r in rows[:40]]
    lines.append("  (Ray 00:13 / 04:57: firms whose form doesn't work, firewall refusals, bot walls and CAPTCHA forms "
                 "are never moved to email; only mailto / email-app-only forms take the no-form route)")
    return "\n".join(lines + waiting(ctx))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.checker.recover")
    ap.add_argument("--report", action="store_true", help="read-only: the plan + the waiting pool (default)")
    ap.add_argument("--apply", action="store_true", help="make the moves (or, with --undo, undo them)")
    ap.add_argument("--undo", action="store_true", help="put every park_recovered move back")
    a = ap.parse_args(argv)
    if a.apply or a.undo:
        from leadbot.context import build_context
        ctx = build_context()
        if a.undo:
            rows = undo(ctx, a.apply)
            print(f"{'UNDONE' if a.apply else 'would undo'}: {len(rows)}")
            return 0
        print("done:", apply(ctx, plan(ctx)))
        return 0
    from types import SimpleNamespace

    from leadbot.config import load_settings
    from leadbot.outreach_mail.address_rules import _ro_ctx
    base = _ro_ctx()
    s = load_settings()
    ctx = SimpleNamespace(**{**vars(base), "db": _RO(s.db_path)})
    print(report(ctx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
