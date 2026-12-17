"""Retries only where something changed on our side (CONV1, 16 Dec).

Live 7 days (diag conv1r-evid-1/2): a firm whose form had already failed was accepted on its retry 0.23 of the time
(29 of 127 on 16 Dec) against 0.60 for first tries. By the first failure: 'no confirmation and the form is unchanged'
2 of 23 (18 failed again, 7 with the very same words), Send button greyed out 0 of 3, 'Please select an interest'
0 of 3, 'Which sector' 0 of 2, 'Survey Type' 0 of 2, 'This field is required' 0 of 3, their 'something went wrong'
0 of 4 - the same page answered the same code the same way. Retries that DO come back are kept: a form over several
pages (7 of 12), the firewall's plain-wording resend (5 of 14, its own rule), 'error or validation message' with no
words (2 of 3), a box we couldn't reach / timeouts, stale pages and server errors (their own rules).

The rule, at an ordinary failure that would get 'one more try another day' (submit._failed_submit):
  - the failure's class (tools.failure_report.classify) and our code's fix mark for that class (fix_mark) are
    written down (kv form_fail:<firm id>);
  - a class in REPEATS is not retried while our side is unchanged: the firm is PARKED (kv form_parked:<firm id>):
    the forms lane never picks it (pick_firms / rotation_due), nothing is sent, nothing is deleted, its channel stays;
  - a release that fixes a class bumps that class's mark in FIX_MARK below; unpark() (every forms run) then frees
    the parked firms of that class once - their one retry runs on the fixed code. A second failure gives up as before.
Failures from before this rule (no record) keep their retry as before. Switch: limits forms.retry_gate (true).

    python -m leadbot.forms.retry_gate --report          (read-only; on the diagnostics allowlist)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timezone

PARK = "form_parked:"           # form_parked:<firm id> = JSON record while parked; 'released <date> ...' after
FAIL = "form_fail:"             # form_fail:<firm id> = the last ordinary failure's class + fix mark
EVENT_PARKED, EVENT_FREED = "form_retry_parked", "form_retry_unparked"

# failure classes whose retry repeats on the same page with the same code (tools.failure_report group keys)
REPEATS = frozenset({
    "send_did_nothing",         # 'no confirmation and the form is unchanged': 2 of 23 retries accepted
    "send_grey",                # Send button stayed greyed out: 0 of 3
    "choice_missing",           # a required list / choice left unanswered: 'select an interest' 0/3, sector 0/2 ...
    "required_missing",         # 'This field is required': 0 of 3
    "validation_failed",        # their form rejected one of our answers
    "wrong_format",             # an answer in the wrong format
    "cant_answer",              # a required question we can't answer honestly
    "answers_wiped",            # their page kept emptying our answers
    "box_too_small",            # message box too small (also permanent by its own rule)
    "site_said_try_again",      # their 'something went wrong' (after the fresh-page try): 0 of 4
    # FORMRATE1 17 Dec: their page acted as if it sent (a thank-you / moved on / emptied the form) but no request was
    # seen leaving. A second try repeats the same nothing - or, if a request slipped past us, sends it TWICE (live:
    # ejstewartproperties, goldlandsurveyors, snedition, krisleakdetection, mdlettings, step4property, moritaestates
    # were each tried twice in 3 days). Parked until a release changes how we see their requests.
    "their_not_connected",
    "page_moved_no_request",
})

BASE_MARK = "2026-12-16"
# Bump a class's mark in the release that fixes it (e.g. "choice_missing": "2026-12-17a"): firms parked on that class
# get their one retry on the fixed code. Classes not listed have BASE_MARK.
FIX_MARK: dict[str, str] = {}


def fix_mark(cls: str) -> str:
    return FIX_MARK.get(cls, BASE_MARK)


def on(ctx) -> bool:
    try:
        v = ctx.limits.get("forms", "retry_gate", default=True)
    except (TypeError, AttributeError):
        return True
    return v is not False and str(v).strip().lower() not in ("false", "no", "off", "0")


def _utc(ctx) -> str:
    return ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def classify(detail: str | None) -> str | None:
    from leadbot.tools.failure_report import classify as _c
    c = _c(detail)
    return c[0] if c else None


def on_failure(ctx, fid: int, detail: str) -> dict | None:
    """An ordinary failure that would get 'one more try another day'. Writes the class down; returns the parked
    record when the retry is held back (a class that repeats, our side unchanged), else None (retry as before)."""
    cls = classify(detail)
    if not cls:
        return None
    rec = {"cls": cls, "mark": fix_mark(cls), "at": _utc(ctx), "why": (detail or "")[:120]}
    ctx.db.kv_set(f"{FAIL}{fid}", json.dumps(rec))
    if not on(ctx) or cls not in REPEATS:
        return None
    ctx.db.kv_set(f"{PARK}{fid}", json.dumps(rec))
    ctx.db.log_event(EVENT_PARKED, fid, "forms", {"cls": cls, "mark": rec["mark"], "why": rec["why"]})
    return rec


def parked(ctx, fid: int) -> dict | None:
    raw = ctx.db.kv_get(f"{PARK}{fid}") or ""
    if not raw.startswith("{"):
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def unpark(ctx) -> int:
    """Parked firms whose class has a new fix mark since they failed: free for their one retry (kept as history:
    the kv value becomes 'released <date> <old mark> -> <new mark>'). Switch off: every parked firm is freed."""
    n = 0
    gate = on(ctx)
    for r in ctx.db.all(f"SELECT key, value FROM kv WHERE key LIKE '{PARK}%' AND value LIKE '{{%'"):
        try:
            rec = json.loads(r["value"])
        except ValueError:
            continue
        cls, old = rec.get("cls") or "", rec.get("mark") or ""
        if gate and fix_mark(cls) == old:
            continue
        new = fix_mark(cls)
        ctx.db.kv_set(r["key"], f"released {_utc(ctx)[:10]} {old} -> {new if gate else 'gate off'}")
        fid = int(r["key"].split(":", 1)[1])
        ctx.db.log_event(EVENT_FREED, fid, "forms", {"cls": cls, "from": old, "to": new if gate else "gate off"})
        n += 1
    return n


# SQL for the forms lane's pickers: firms parked right now are not picked
NOT_PARKED_SQL = f"NOT EXISTS (SELECT 1 FROM kv pk WHERE pk.key='{PARK}'||f.id AND pk.value LIKE '{{%')"


def report(db) -> str:
    rows = db.all(f"SELECT value FROM kv WHERE key LIKE '{PARK}%'")
    now: dict[str, int] = {}
    released = 0
    for r in rows:
        v = r["value"] or ""
        if not v.startswith("{"):
            released += 1
            continue
        try:
            cls = json.loads(v).get("cls") or "?"
        except ValueError:
            cls = "?"
        now[cls] = now.get(cls, 0) + 1
    lines = ["Retries held back because the same failure would repeat (our side unchanged since):"]
    if not now:
        lines.append("  none parked now")
    for cls, n in sorted(now.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"  {cls}: {n} firm(s) (fix mark {fix_mark(cls)})")
    lines.append(f"Freed for their retry after a fix: {released}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.retry_gate",
                                 description="Read-only: form retries held back until our side changes.")
    ap.add_argument("--report", action="store_true", help="print the report (the default; nothing is changed)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from pathlib import Path
    from ..audit import RODB
    from ..config import load_settings
    print(report(RODB(Path(a.db) if a.db else load_settings().db_path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
