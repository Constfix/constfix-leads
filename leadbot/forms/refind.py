"""One more look at firms parked for 'no contact form found' (FIND1, Ray 16 Dec 13:55 Tbilisi 'make it faster
finding forms').

The forms lane parks a verified firm on channel 'none' when, right before sending, its browser saw no general
enquiry form (or the site was too slow to look through). Live 16 Dec: 214 verified firms on 'none'; ~31 of them for
'no form' / a slow site, the rest for a CAPTCHA, a broken form, a wrong-purpose form or an email-program form - those
stay where they are (Ray's rules). The finder has improved since (FIND1: the crawl's contact pages and the sitemap's
contact page are looked at with the browser; a look that runs out of time is not 'no form'), so each of these firms
gets ONE more look with it:

  - a usable general enquiry form (no CAPTCHA, not a booking / valuation / viewing / tenant / residents' / careers
    form, no 'no sales approaches' notice, every required box honestly fillable) -> channel 'form' (event
    'form_refound'); the forms lane looks at the live form again right before it sends, with every rule;
  - anything else -> stays on 'none' (event 'form_refind' with what the finder saw).

Who (once per firm ever, kv refind:<id>): status 'verified' (never contacted), channel 'none', domain not on the
do-not-contact / exclude lists, and the forms lane's LAST skip reason is 'no general enquiry form found', 'time
limit hit (site hung)', 'site not loading' or 'site too slow to look through' - never when the firm's notes say
CAPTCHA, a refusal (firewall / bot check / blocked), a broken or wrong-purpose form, an email-program form or 'no
sales approaches'.
How: inspect_form - the polite browser look the checker uses (robots.txt, honest user agent, the normal time limit,
one site at a time, its own watchdog); nothing is typed, ticked or pressed.
Caps (config/limits.yaml forms.refind): enabled, per_day 40, per_run 8; job 'refind' every 30 minutes (check lane).

BLOCKB task 12 (research R1 round 5, R1 / R2): the email lane holds 261 verified firms whose crawl found NO form URL
at check time (form_notes empty) and 34 whose form page showed no usable form; the browser look found a usable form for
8 of 36 'no form' firms (22%). Ray (15 Dec): 'form' whenever there is a usable form without a CAPTCHA. Each such
firm (verified, never contacted, channel 'email') gets the same ONE look, at most email_per_day (80) a day,
email_per_run (6) a run; a usable general enquiry form -> channel 'form' (event form_refound, from 'email'); anything
else -> it stays on email. Never: big block managers / Fixflo / Dwellant users (Ray's email rule), a CAPTCHA or any
other never-mark in its notes, a domain on the exclude lists.

Read-only report (diagnostics allowlist):  python -m leadbot.forms.refind --report
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

PER_DAY = 40
PER_RUN = 8
BUDGET_S = 300.0
KV = "refind:"                      # refind:<firm id> = the day it was looked at (once per firm, never again)
DAY_KEY = "refind_day:"             # refind_day:<date> = firms looked at that day
EVENT_FOUND = "form_refound"
EVENT_LOOK = "form_refind"
# the forms lane's last skip reasons that mean 'it saw no form' or 'the site was too slow' (not a refusal)
NO_FORM = re.compile(r"^(?:no general enquiry form found|time limit hit \(site hung\)|site not loading|"
                     r"site too slow to look through)", re.I)
# never looked at again (Ray's rules): CAPTCHA, firewall / bot check / blocked, broken, wrong-purpose, email program
NEVER_NOTES = ("captcha", "browser_blocked", "blocked", "form_problem", "booking_form", "resident_repair_form",
               "careers", "mailto", "mailto_form", "no_solicitation", "tenant_form", "human_check")
NEVER_REASON = re.compile(r"captcha|firewall|blocked|robots|refus|human|bot check|challenge|403|429", re.I)

LAST_SKIP = ("SELECT json_extract(e.data,'$.reason') FROM events e WHERE e.firm_id=f.id AND e.type='form_skipped' "
             "ORDER BY e.id DESC LIMIT 1")
CANDIDATES = (f"SELECT f.*, ({LAST_SKIP}) AS last_skip FROM firms f WHERE f.status='verified' AND f.channel='none' "
              "AND f.website IS NOT NULL AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id) ORDER BY f.score IS NULL, "
              "f.score DESC, f.id")
# BLOCKB task 12: email-lane firms whose check found no form (no notes) or a form page with no usable form
EMAIL_CANDIDATES = ("SELECT f.*, NULL AS last_skip FROM firms f WHERE f.status='verified' AND f.channel='email' "
                    "AND f.website IS NOT NULL AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id) "
                    "AND (f.form_notes IS NULL OR f.form_notes='' OR COALESCE(json_extract(f.form_notes, '$.has_form'), 0) "
                    "IN (0, 'false')) ORDER BY f.score IS NULL, f.score DESC, f.id")
# CONV1 (lead 16 Dec): email-lane firms put there ONLY because of a reCAPTCHA script nothing on the page uses (group
# captcha_unused) and never emailed - nothing drafted, queued or sent by email; an emailed firm stays as it is
NOT_EMAILED = ("NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='email' "
               "AND m.status NOT IN ('blocked','failed','dry_run'))")
EMAIL_CAPTCHA_CANDIDATES = (f"SELECT f.*, NULL AS last_skip FROM firms f WHERE f.status='verified' AND f.channel='email' "
                            f"AND f.website IS NOT NULL AND f.form_notes LIKE '%reCAPTCHA%' AND {NOT_EMAILED} "
                            "AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id) ORDER BY f.score IS NULL, "
                            "f.score DESC, f.id")
EMAIL_PER_DAY = 80
EMAIL_PER_RUN = 6
EMAIL_DAY_KEY = "refind_email_day:"


def _cfg(ctx) -> dict:
    try:
        return dict(ctx.limits.get("forms", "refind", default={}) or {})
    except Exception:                                            # noqa: BLE001
        return {}


def _int(ctx, key: str, default: int) -> int:
    try:
        return int(_cfg(ctx).get(key, default))
    except (TypeError, ValueError):
        return default


def on(ctx) -> bool:
    return bool(_cfg(ctx).get("enabled", True))


def _notes(row) -> dict:
    try:
        return json.loads(row["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


# CONV1 (R1 round 5 R3): the ONLY CAPTCHA evidence was Google's reCAPTCHA script loaded on the page, used by no form
# there ('page:reCAPTCHA script, no other form on the page uses it', '... loaded in the browser ...'). The browser
# look now tells a script nothing uses (no reCAPTCHA client) from a CAPTCHA (forms/captcha.py), so these get the one
# look too; a CAPTCHA in or bound to the form, a widget, a badge, a token, another vendor never does.
SCRIPT_ONLY = re.compile(r"^page:reCAPTCHA (?:script|loaded in the browser)\b[^,]*(?:, no other form on the page uses it)?$")


def captcha_script_only(notes: dict) -> bool:
    sig = [str(x) for x in notes.get("captcha_signals") or []]
    return bool(sig) and all(SCRIPT_ONLY.match(x) for x in sig) and not notes.get("human_check") and \
        not notes.get("captcha_refused") and not any(notes.get(k) for k in NEVER_NOTES if k not in ("captcha",))


def group(row) -> str:
    """Why a channel-'none' firm is there, in the report's words: no_form | captcha_unused | captcha | refused | broken |
    wrong_form | mailto | other. Only 'no_form' and 'captcha_unused' are ever looked at again."""
    notes, why = _notes(row), str(row["last_skip"] or "")
    if notes.get("captcha") and captcha_script_only(notes) and (
            not why.strip() or re.fullmatch(r"captcha form \(we only use forms without a CAPTCHA\)", why.strip(), re.I)):
        return "captcha_unused"                  # skipped only for that script (never refused by their site)
    if notes.get("captcha") or re.search(r"captcha", why, re.I):
        return "captcha"
    if notes.get("browser_blocked") or notes.get("blocked") or NEVER_REASON.search(why):
        return "refused"
    if notes.get("mailto") or notes.get("mailto_form") or re.search(r"email program|mailto|whatsapp", why, re.I):
        return "mailto"
    if any(notes.get(k) for k in ("booking_form", "resident_repair_form", "careers", "tenant_form")) or \
            re.search(r"repair|tenant|booking|careers|valuation|wrong", why, re.I):
        return "wrong_form"
    if NO_FORM.search(why) and not any(notes.get(k) for k in NEVER_NOTES):
        return "no_form"
    if notes.get("form_problem") or re.search(r"gave up|failed|broken|error|required fields|too small|no box",
                                              why, re.I):
        return "broken"
    return "other"


def done_today(ctx) -> int:
    return int(ctx.db.kv_get(DAY_KEY + ctx.now().date().isoformat(), "0") or 0)


def candidates(ctx, limit: int) -> list:
    from leadbot.checker import rules
    out = []
    for r in ctx.db.all(CANDIDATES, (KV,)):
        if len(out) >= limit:
            break
        if group(r) not in ("no_form", "captcha_unused") or rules.suppressed_domain(ctx.db, r["domain"], r["website"]):
            continue
        out.append(r)
    return out


def email_candidates(ctx, limit: int) -> list:
    """Email-lane firms with no form found at check time - never Ray's big managers / portal users, never a firm
    whose notes carry a CAPTCHA, a refusal, a broken / wrong-purpose / email-program form or 'no sales approaches'."""
    from leadbot.checker import big_managers, rules
    out = []
    for r in ctx.db.all(EMAIL_CANDIDATES, (KV,)):
        if len(out) >= limit:
            break
        notes = _notes(r)
        if any(notes.get(k) for k in NEVER_NOTES) or rules.suppressed_domain(ctx.db, r["domain"], r["website"]):
            continue
        try:
            if big_managers.lane(ctx, r):
                continue                                         # Ray: such leads get emails
        except Exception:                                        # noqa: BLE001
            pass
        out.append(r)
    seen = {r["id"] for r in out}
    for r in ctx.db.all(EMAIL_CAPTCHA_CANDIDATES, (KV,)):       # CONV1: only an unused reCAPTCHA script kept them out
        if len(out) >= limit:
            break
        if r["id"] in seen or group(r) != "captcha_unused" or _notes(r).get("platform_widget") \
                or rules.suppressed_domain(ctx.db, r["domain"], r["website"]):
            continue
        try:
            if big_managers.lane(ctx, r):
                continue                                         # Ray: big managers / portal users get emails
        except Exception:                                        # noqa: BLE001 - can't tell: it stays in email
            continue
        out.append(r)
    return out


def email_done_today(ctx) -> int:
    return int(ctx.db.kv_get(EMAIL_DAY_KEY + ctx.now().date().isoformat(), "0") or 0)


def usable(notes: dict) -> bool:
    """A form the forms lane may use: the checker's own rule plus every wrong-purpose mark the finder sets."""
    from leadbot.checker.check import usable_form
    if not (isinstance(notes, dict) and notes.get("has_form") and notes.get("form_url")):
        return False
    if any(notes.get(k) for k in ("wrong_form", "tenant_form", "booking_form", "mailto_form", "human_check",
                                  "transient", "blocked")):
        return False
    return usable_form({**notes, "inspected": True}) and notes.get("form_kind", "general") in ("general", None)


def look(ctx, row, inspect=None, from_channel: str = "none") -> dict:
    """One firm: the improved finder's look, and the firm back on the form route if it now shows a usable form."""
    fid = row["id"]
    ctx.db.kv_set(KV + str(fid), ctx.now().date().isoformat())          # once per firm, even if this look fails
    key = (EMAIL_DAY_KEY if from_channel == "email" else DAY_KEY) + ctx.now().date().isoformat()
    ctx.db.kv_set(key, str(int(ctx.db.kv_get(key, "0") or 0) + 1))
    if inspect is None:
        from .inspect import inspect_form as inspect
    try:
        notes = inspect(ctx, fid)
    except Exception as e:                                       # noqa: BLE001 - one site never stops the sweep
        notes = {"has_form": False, "transient": True, "reason": f"look failed ({type(e).__name__})"}
    notes = notes if isinstance(notes, dict) else {}
    if usable(notes):
        cur = ctx.db.execute("UPDATE firms SET channel='form', form_url=?, updated_at=datetime('now') WHERE id=? "
                             "AND status='verified' AND channel=? AND (channel='none' OR " + NOT_EMAILED.replace(
                                 "f.id", "firms.id") + ")", (notes["form_url"], fid, from_channel))
        if cur.rowcount:
            ctx.db.log_event(EVENT_FOUND, fid, "forms", {"form_url": notes["form_url"][:200], "was": row["last_skip"],
                                                         "via_hint": bool(notes.get("via_hint")),
                                                         "from": from_channel})
            try:                                                 # agent 10's check-time filter, as the checker does
                from . import prefilter
                prefilter.after_verify(ctx, fid)
            except Exception:                                    # noqa: BLE001
                pass
            return {"outcome": "found", "form_url": notes["form_url"]}
        return {"outcome": "moved"}                              # changed while we looked: theirs wins
    outcome = "down" if notes.get("transient") or notes.get("blocked") else \
        "unusable" if notes.get("has_form") else "none"
    ctx.db.log_event(EVENT_LOOK, fid, "forms", {"outcome": outcome, "from": from_channel,
                                                "reason": str(notes.get("reason") or notes.get("wrong_form") or "")[:90],
                                                "pages": list(notes.get("pages") or [])[:4],
                                                "seen": list(notes.get("seen") or [])[:4]})
    return {"outcome": outcome}


def run(ctx, limit: int | None = None, budget_s: float = BUDGET_S, inspect=None) -> dict:
    out = {"looked": 0, "found": 0, "none": 0, "unusable": 0, "down": 0, "moved": 0}
    if getattr(ctx, "paused", False) or not on(ctx):
        return out
    room = min(_int(ctx, "per_run", PER_RUN) if limit is None else int(limit),
               _int(ctx, "per_day", PER_DAY) - done_today(ctx))
    t0 = time.monotonic()
    for row in (candidates(ctx, room) if room > 0 else []):
        if getattr(ctx, "paused", False) or time.monotonic() - t0 > budget_s:
            break
        res = look(ctx, row, inspect)
        out["looked"] += 1
        out[res["outcome"]] = out.get(res["outcome"], 0) + 1
    # BLOCKB task 12: then the email-lane firms with no form found at check time, on their own polite cap
    room_e = min(_int(ctx, "email_per_run", EMAIL_PER_RUN) if limit is None else int(limit),
                 _int(ctx, "email_per_day", EMAIL_PER_DAY) - email_done_today(ctx))
    for row in (email_candidates(ctx, room_e) if room_e > 0 else []):
        if getattr(ctx, "paused", False) or time.monotonic() - t0 > budget_s:
            break
        res = look(ctx, row, inspect, from_channel="email")
        out["email_looked"] = out.get("email_looked", 0) + 1
        out[f"email_{res['outcome']}"] = out.get(f"email_{res['outcome']}", 0) + 1
    out["seconds"] = round(time.monotonic() - t0, 1)
    if out["looked"] or out.get("email_looked"):
        ctx.db.log_event("refind_run", source="forms", data=out)
    return out


# ---------------------------------------------------------------- read-only report
def report(db, per_day: int = PER_DAY) -> str:
    lines = ["One more look at firms parked for 'no contact form found' (verified, channel 'none')"]
    try:
        rows = db.all(f"SELECT f.*, ({LAST_SKIP}) AS last_skip FROM firms f WHERE f.status='verified' "
                      "AND f.channel='none'")
        by: dict[str, int] = {}
        for r in rows:
            g = group(r)
            by[g] = by.get(g, 0) + 1
        order = ("no_form", "captcha_unused", "captcha", "refused", "broken", "wrong_form", "mailto", "other")
        lines.append(f"Verified on 'none' now: {len(rows)} - " + " · ".join(f"{g} {by[g]}" for g in order if by.get(g)))
        lines.append("Only 'no_form' (no form seen / site too slow) is looked at again; CAPTCHA, refused (firewall / "
                     "bot check), broken, wrong-purpose and email-program forms stay skipped.")
        looked = db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE 'refind:%'", default=0) or 0
        left = sum(1 for r in rows if group(r) == "no_form" and db.kv_get(KV + str(r["id"])) is None)
        found = db.scalar(f"SELECT COUNT(DISTINCT firm_id) FROM events WHERE type='{EVENT_FOUND}'", default=0) or 0
        lines.append(f"Looked at so far: {looked} · usable form found {found} · still to look at {left} "
                     f"(at most {per_day} a day)")
        outs = db.all(f"SELECT json_extract(data,'$.outcome') o, COUNT(*) n FROM events WHERE type='{EVENT_LOOK}' "
                      "GROUP BY o ORDER BY n DESC")
        if outs:
            lines.append("Not found: " + " · ".join(f"{r['o']} {r['n']}" for r in outs))
        now = db.all(f"SELECT f.status, f.channel, COUNT(*) n FROM events e JOIN firms f ON f.id=e.firm_id WHERE "
                     f"e.type='{EVENT_FOUND}' GROUP BY f.status, f.channel ORDER BY n DESC")
        if now:
            lines.append("Found ones now: " + " · ".join(f"{r['status']}/{r['channel']} {r['n']}" for r in now))
        em = db.all(EMAIL_CANDIDATES.replace("SELECT f.*, NULL AS last_skip", "SELECT f.id, f.form_notes"),
                    (KV,))
        e_found = db.scalar(f"SELECT COUNT(DISTINCT firm_id) FROM events WHERE type='{EVENT_FOUND}' AND "
                            "json_extract(data,'$.from')='email'", default=0) or 0
        e_looked = db.scalar(f"SELECT COUNT(DISTINCT firm_id) FROM events WHERE type IN ('{EVENT_FOUND}','{EVENT_LOOK}') "
                             "AND json_extract(data,'$.from')='email'", default=0) or 0
        lines.append(f"Email lane, no form found at check time (BLOCKB): still to look at {len(em)} (before the big-"
                     f"manager / Fixflo filter) · looked at {e_looked} · usable form found {e_found} "
                     f"(at most {EMAIL_PER_DAY} a day)")
    except Exception as e:                                       # noqa: BLE001 - read-only: never fails
        lines.append(f"(report unavailable: {type(e).__name__})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.refind",
                                 description="Read-only: the one-more-look sweep of 'no contact form found' firms.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    path = Path(a.db) if a.db else load_settings().db_path
    print(report(RODB(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
