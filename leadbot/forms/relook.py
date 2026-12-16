"""Email-only firms looked at again with today's form finder (SUPPLY1, Ray 16 Dec 13:52 Tbilisi 'make it much faster').

Live 16 Dec 10:00 UTC: 742 verified firms sat in the email lane ('channel email': the checker found no usable form
without a CAPTCHA, but a sendable address). 704 of them were judged BEFORE the form-finder fixes released that
morning (release-0625 / 0654, live from ~03:00 UTC): contact pages linked as 'Let's connect / Talk to us / Reach out',
the home page after a dead contact page, Google / Microsoft / Pipedrive form embeds, one-line message boxes, contact
boxes with no <form> around them. 200 of those had no form found at all; 74 only a careers / valuation / repair /
booking form. Ray's rule (15 Dec): form leads first - email only when there is no usable form. The forms lane had
also set aside (channel 'none') firms whose site the OLD finder saw no form on at send time; the current finder finds
a usable form on 5 of 30 of those (diag 20261216-sup1-i, forms.formfind --days 7): they are in the same pool.

Each such firm is looked at ONCE more with the current finder (forms.inspect.inspect_page - the checker's and the
forms lane's own code: robots.txt, the bot's honest identity, its own pages only, the normal page time limit;
at most a 'Contact us' button is opened to show a pop-up form, as the checker does - nothing is typed or sent).
A real GENERAL-ENQUIRY form with no CAPTCHA moves the firm to the forms lane (channel 'form'), exactly as the
checker would route it today. Never moved:
  - a CAPTCHA / 'are you human' form (learned human checks too), a booking / valuation / viewing / tenant /
    residents' repair / careers form, a form that only opens an email app, a sign-up form, a 'no sales approaches'
    site, a form with a required box we can't fill honestly, a form with no box for a message;
  - big block managers and Fixflo / Dwellant users (Ray 16 Dec 03:12 / 03:34: email for them);
  - firms in Ray's contact history (his 8-10 Dec forms, his own emails - the same test as the forms lane's picker),
    firms with any message already, suppressed domains.
CAPTCHA-form firms are not looked at here (Ray: never CAPTCHA forms; finder/rewatch.py looks again after 60 days).
A refusal (robots.txt, 403, a bot challenge) is final for that firm: never retried around. A site that didn't load
gets one more try on a later day.

Once per firm (kv relook1:<id>), at most forms.email_relook.per_day a day, short runs in the checker's lane only
while the checker has little waiting (it is the same browser budget). Nothing is deleted: contacts stay; the event
'form_found_again' records what the firm had before, so --undo can put it back.

    python -m leadbot.forms.relook --report             read-only: waiting, done, moved (per hour), examples
    python -m leadbot.forms.relook --sample 20          read-only: look at 20 waiting firms now, store nothing
    python -m leadbot.forms.relook --undo [--apply]     moved firms not contacted since -> back to email
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections import Counter

VERSION = "1"
SINCE = "2026-12-16 02:55:00"      # UTC: release-20261216-0654 live (bot started 02:55; finder fixes of 0625 + widgets)
KEY = "relook1:"                   # kv relook1:<firm id> = '<verdict> <date>'  (once per firm)
TRY_KEY = "relook1_try:"           # kv: the day a site didn't load (one more try on a later day)
DAY_KEY = "relook1_day:"           # kv relook1_day:<date> = firms looked at that day
EVENT = "form_found_again"
DEFAULTS = {"enabled": True, "per_run": 12, "per_day": 400, "budget_s": 240, "max_waiting": 20, "workers": 1}
SAMPLE_BUDGET_S = 420              # the read-only --sample stays inside the diagnostics 10-minute limit
PAGE_S = 45                        # one site (formfind's limit); the checker's own look allows 60
FINAL = ("form", "none", "details_only", "captcha", "wrong_form", "mailto", "signup", "no_sales", "unfillable",
         "not_usable", "refused", "down", "skipped")
WHY = {"form": "general enquiry form, no CAPTCHA -> forms lane", "none": "still no contact form",
       "details_only": "form with no box for a message", "captcha": "CAPTCHA / human check on the form",
       "wrong_form": "only a booking / valuation / tenant / repair / careers form",
       "mailto": "form only opens an email app", "signup": "sign-up / account form",
       "no_sales": "site says no sales approaches", "unfillable": "a required box we can't fill honestly",
       "not_usable": "form not usable", "refused": "robots.txt / refused / bot check: never retried",
       "down": "site didn't load (twice)", "skipped": "no longer in the email lane"}


def settings(ctx) -> dict:
    """tunables forms.email_relook {enabled, per_run, per_day, budget_s, max_waiting, workers}; code defaults
    otherwise (the live bot reads tunables from its database copy, which a new file version replaces)."""
    out = dict(DEFAULTS)
    try:
        cfg = ctx.tunables.get("forms", "email_relook", default=None) if getattr(ctx, "tunables", None) else None
    except Exception:                       # noqa: BLE001 - tests / a fresh install
        cfg = None
    if isinstance(cfg, dict):
        if True in cfg and "enabled" not in cfg:          # a bare 'on:' in YAML reads as the boolean True
            cfg = {**cfg, "enabled": cfg[True]}
        out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    elif cfg is False:
        out["enabled"] = False
    return out


def enabled(ctx) -> bool:
    v = settings(ctx).get("enabled")
    return v is True or str(v).lower() in ("true", "on", "1", "yes")


def _today(ctx) -> str:
    return ctx.now().date().isoformat()


def done_today(ctx) -> int:
    return int(ctx.db.kv_get(DAY_KEY + _today(ctx), "0") or 0)


# ------------------------------------------------------------------ who is looked at
def _pool_sql(ctx) -> tuple[str, list]:
    """Verified firms judged before the fixes that the forms lane can't use now: the email lane's (no message at all
    yet), and firms the forms lane itself set aside (channel 'none') because the OLD finder said 'no general enquiry
    form found' at send time - never a firewall / broken-mail / given-up / human-check one, never one with a message
    sent or waiting. No contact history that would keep them out of the forms lane's picker (forms.submit.pick_firms:
    Ray's own emails older than the 30-day gap and 'worked, not sent' rows don't count)."""
    from datetime import timedelta
    gap = int(ctx.limits.get("contact_rules", "min_days_between_messages", default=30))
    gap_cutoff = (ctx.now().date() - timedelta(days=gap)).isoformat()
    sql = ("FROM firms f WHERE f.status='verified' AND f.checked_at < ? "
           "AND f.domain IS NOT NULL AND COALESCE(f.website, f.domain) IS NOT NULL "
           "AND ((f.channel='email' AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id)) "
           "  OR (f.channel='none' "
           "      AND EXISTS (SELECT 1 FROM events e WHERE e.firm_id=f.id AND e.type='form_skipped' AND e.ts < ? "
           "                  AND json_extract(e.data,'$.reason') LIKE 'no general enquiry form found%') "
           "      AND NOT EXISTS (SELECT 1 FROM events r WHERE r.firm_id=f.id AND r.type IN "
           "                      ('form_rerouted','form_given_up','form_filtered','form_by_hand_added')) "
           "      AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=f.id AND (m.sent_at IS NOT NULL "
           "                      OR m.status IN ('sent','queued','drafted','sending'))))) "
           "AND NOT EXISTS (SELECT 1 FROM contact_history h WHERE h.domain=f.domain "
           "                AND h.source!='forms_used:worked_not_sent' "
           "                AND NOT (h.source='ray_sent' AND h.contacted_on < ?)) ")
    return sql, [SINCE, SINCE, gap_cutoff]


CAPTCHA_SQL = "COALESCE(json_extract(f.form_notes,'$.captcha'),0) IN (1,'true')"


def _held_back(ctx, f) -> str | None:
    """Why a firm of the pool stays in the email lane whatever its form (None = it may move)."""
    try:
        if ctx.db.is_suppressed("domain", f["domain"]):
            return "suppressed"
    except Exception:                       # noqa: BLE001
        pass
    try:                                    # the checker chose email over an estate-agency platform's widget
        if json.loads(f["form_notes"] or "{}").get("platform_widget"):
            return "estate-agency platform form (checker: email is better)"
    except (ValueError, TypeError, AttributeError):
        pass
    try:
        from ..checker import big_managers as BM
        if BM.is_big(ctx, f):
            return "big block manager (Ray: email)"
        if BM.portal_of(ctx, f):
            return "Fixflo / Dwellant user (Ray: email)"
    except Exception:                       # noqa: BLE001 - routing data missing: the firm may move as usual
        pass
    return None


def candidates(ctx, limit: int | None = None, skip_done: bool = True) -> list:
    """Firms to look at next: no form found first, then those with only a wrong-purpose / unusable form; best score
    first. CAPTCHA-form firms are left out (Ray: never CAPTCHA forms; the 60-day re-watch covers them)."""
    sql, params = _pool_sql(ctx)
    where = f"AND NOT {CAPTCHA_SQL} "
    if skip_done:
        where += ("AND NOT EXISTS (SELECT 1 FROM kv k WHERE k.key='" + KEY + "'||f.id) "
                  "AND NOT EXISTS (SELECT 1 FROM kv t WHERE t.key='" + TRY_KEY + "'||f.id AND t.value=?) ")
        params = params + [_today(ctx)]
    rows = ctx.db.all("SELECT f.* " + sql + where + "ORDER BY f.form_url IS NOT NULL, COALESCE(f.score, 0) DESC, f.id "
                      + ("LIMIT ?" if limit is not None else ""),
                      (*params, *(() if limit is None else (max(0, int(limit)) * 3 + 10,))))
    out = []
    for f in rows:
        if _held_back(ctx, f):
            continue
        out.append(f)
        if limit is not None and len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ what the finder says now
def judge(ctx, firm, notes: dict | None) -> tuple[str, dict | None]:
    """(verdict, notes to store). 'form' only for a real general enquiry form with no CAPTCHA that the checker would
    route to the forms lane today; anything else keeps the firm where it is."""
    n = dict(notes or {})
    if n.get("blocked") and not n.get("transient"):
        return "refused", None
    if n.get("transient"):
        return "down", None
    if not n.get("has_form"):
        return ("details_only" if n.get("no_message_form") else "none"), None
    try:                                    # learned human checks / mailto, like the checker (prefilter.at_check)
        from . import prefilter
        n = prefilter.at_check(ctx, firm["id"], n)
    except Exception:                       # noqa: BLE001 - the filter is extra
        pass
    if n.get("captcha") or n.get("human_check"):
        return "captcha", None
    if n.get("wrong_form") or n.get("booking_form") or n.get("tenant_form") or n.get("resident_repair_form") \
            or n.get("careers"):
        return "wrong_form", None
    if n.get("mailto_form") or n.get("mailto"):
        return "mailto", None
    if n.get("signup_form"):
        return "signup", None
    if n.get("no_solicitation"):
        return "no_sales", None
    if n.get("unfillable_required"):
        return "unfillable", None
    if not n.get("usable") or not n.get("form_url"):
        return "not_usable", None
    from ..checker.check import usable_form
    merged = {**n, "inspected": True, "form_kind": "general", "captcha": False, "captcha_kind": [],
              "unknown_js": False, "no_solicitation": False, "usable": True, "relook": VERSION}
    if not usable_form(merged):
        return "not_usable", None
    return "form", merged


def look(ctx, sess, firm, deadline: float) -> dict:
    """One firm's site with the current finder; never raises (a hang ends as 'site hung', worth one more try)."""
    from . import browser as B
    from .inspect import inspect_page
    left = deadline - time.monotonic()
    if left < 10:
        return {"has_form": False, "transient": True, "reason": "run time used up", "not_started": True}
    per = min(PAGE_S, left)
    with B.Watchdog(sess, per + 15) as wd:
        try:
            page = B.new_page(sess.get())
            try:
                notes, _, _ = inspect_page(ctx, firm, page, time.monotonic() + per)
            finally:
                B.close_page(page)
        except Exception as e:              # noqa: BLE001 - one site's trouble never stops the run
            notes = {"has_form": False, "transient": True,
                     "reason": f"site hung ({type(e).__name__})" if wd.fired else f"browser error ({type(e).__name__})"}
    return notes or {"has_form": False, "transient": True, "reason": "nothing returned"}


def _look_all(ctx, firms: list, budget_s: float, workers: int, session_factory=None) -> list[tuple]:
    """[(firm, notes)] - `workers` browsers side by side (different firms = different sites), until the budget ends."""
    from . import browser as B
    make = session_factory or B.managed_session
    deadline = time.monotonic() + max(15.0, float(budget_s))
    todo = list(firms)
    lock = threading.Lock()
    out: list[tuple] = []

    def work():
        with make() as sess:
            while not getattr(ctx, "paused", False):
                with lock:
                    if not todo:
                        return
                    f = todo.pop(0)
                notes = look(ctx, sess, f, deadline)
                with lock:
                    if notes.get("not_started"):
                        return
                    out.append((f, notes))

    n = max(1, min(int(workers or 1), len(todo)))
    if n == 1:
        work()
    else:
        ts = [threading.Thread(target=work, name=f"relook-{i}", daemon=True) for i in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    return out


# ------------------------------------------------------------------ the move
def move_to_forms(ctx, firm, merged: dict) -> bool:
    """email / none -> form, only while the firm is still verified, still where it was and still not contacted."""
    db = ctx.db
    base = None
    have = {r["name"] for r in db.all("PRAGMA table_info(firms)")}
    sets, vals = ["channel='form'", "form_url=?", "form_notes=?"], [merged["form_url"], json.dumps(merged)]
    try:
        from . import prefilter
        base = firm["check_score"] if "check_score" in have and firm["check_score"] is not None else firm["score"]
        score, pred, why = prefilter.score_for(ctx, base, merged)
        sets.append("score=?")
        vals.append(score)
        if "check_score" in have:
            sets += ["check_score=COALESCE(check_score, ?)", "form_pred=?", "form_pred_why=?"]
            vals += [base, pred, why[:120]]
    except Exception:                       # noqa: BLE001 - the score stays as it was
        pass
    frm = firm["channel"]
    if frm not in ("email", "none"):
        return False
    cur = db.execute(f"UPDATE firms SET {', '.join(sets)}, updated_at=datetime('now') WHERE id=? AND status='verified' "
                     "AND channel=? AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.firm_id=firms.id AND (?='email' "
                     "OR m.sent_at IS NOT NULL OR m.status IN ('sent','queued','drafted','sending')))",
                     (*vals, firm["id"], frm, frm))
    if not cur.rowcount:
        return False
    db.log_event(EVENT, firm["id"], "forms", {
        "version": VERSION, "from": frm, "form_url": merged["form_url"], "widget": bool(merged.get("widget")),
        "pages": (merged.get("pages") or [])[:4], "was_form_url": firm["form_url"],
        "was_form_notes": (firm["form_notes"] or "")[:4000], "was_score": firm["score"]})
    return True


def _mark(ctx, firm, verdict: str) -> str:
    """Once per firm; a site that didn't load gets one more try on a later day."""
    today = _today(ctx)
    if verdict == "down":
        first = ctx.db.kv_get(TRY_KEY + str(firm["id"]))
        if not first:
            ctx.db.kv_set(TRY_KEY + str(firm["id"]), today)
            return "down_once"
    ctx.db.kv_set(KEY + str(firm["id"]), f"{verdict} {today}")
    return verdict


def due(ctx) -> bool:
    """Cheap test for the job: switched on, room today, and the checker has little waiting (same browser budget)."""
    if not enabled(ctx) or getattr(ctx, "paused", False):
        return False
    cfg = settings(ctx)
    if done_today(ctx) >= int(cfg["per_day"]):
        return False
    try:
        from ..finder.pipeline import in_check
        return in_check(ctx) <= int(cfg["max_waiting"])
    except Exception:                       # noqa: BLE001
        return False


def run(ctx, *, apply: bool = True, limit: int | None = None, session_factory=None) -> dict:
    """One short batch. apply=False looks without storing anything (the read-only --sample)."""
    cfg = settings(ctx)
    if apply and not enabled(ctx):
        return {}
    room = int(cfg["per_run"]) if limit is None else int(limit)
    if apply:
        room = min(room, int(cfg["per_day"]) - done_today(ctx))
    if room <= 0:
        return {}
    firms = candidates(ctx, room)
    if not firms:
        return {}
    t0 = time.monotonic()
    budget = float(cfg["budget_s"]) if apply else min(SAMPLE_BUDGET_S, 60.0 + PAGE_S * len(firms) / 2)
    looked = _look_all(ctx, firms, budget, int(cfg["workers"]) if apply else 2, session_factory)
    out: dict = {"looked": len(looked), "moved": 0, "verdicts": Counter(), "rows": []}
    for f, notes in looked:
        verdict, merged = judge(ctx, f, notes)
        row = {"firm": f["id"], "site": f["domain"], "verdict": verdict, "had_form_url": f["form_url"],
               "form_url": (merged or {}).get("form_url") or (notes.get("form_url") if verdict != "none" else None),
               "widget": bool((merged or {}).get("widget")), "reason": (notes.get("reason") or "")[:80],
               "pages": (notes.get("pages") or [])[:4]}
        if apply:
            cur = ctx.db.one("SELECT * FROM firms WHERE id=?", (f["id"],))
            if cur is None or cur["status"] != "verified" or cur["channel"] != f["channel"]:
                verdict = "skipped"
            elif verdict == "form" and not move_to_forms(ctx, cur, merged):
                verdict = "skipped"
            verdict = _mark(ctx, f, verdict)
            row["verdict"] = verdict
        out["moved"] += row["verdict"] == "form"
        out["verdicts"][row["verdict"]] += 1
        out["rows"].append(row)
    out["seconds"] = round(time.monotonic() - t0, 1)
    if apply:
        ctx.db.kv_set(DAY_KEY + _today(ctx), str(done_today(ctx) + len(looked)))
        if looked:
            ctx.db.log_event("relook_run", source="forms", data={
                "looked": len(looked), "moved": out["moved"], "verdicts": dict(out["verdicts"]),
                "seconds": out["seconds"]})
    out["verdicts"] = dict(out["verdicts"])
    return out


# ------------------------------------------------------------------ read-only report / undo
def report(ctx, examples: int = 10) -> str:
    db = ctx.db
    cfg = settings(ctx)
    sql, params = _pool_sql(ctx)
    pool = db.all("SELECT f.* " + sql, params)
    left, captcha, held, done = Counter(), 0, Counter(), 0
    for f in pool:
        if db.kv_get(KEY + str(f["id"])):
            done += 1
            continue
        try:
            cap = bool(json.loads(f["form_notes"] or "{}").get("captcha"))
        except (ValueError, TypeError):
            cap = False
        if cap:
            captcha += 1
            continue
        why = _held_back(ctx, f)
        if why:
            held[why] += 1
            continue
        left[("set aside by the forms lane ('no form found', old finder)" if f["channel"] == "none" else
              "no form found" if not f["form_url"] else "only a wrong-purpose / unusable form")] += 1
    email_all = db.scalar("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel='email'", default=0)
    marks = Counter()
    for r in db.all("SELECT value FROM kv WHERE key LIKE ?", (KEY + "%",)):
        marks[(r["value"] or "?").split(" ")[0]] += 1
    moved = db.all("SELECT e.firm_id, e.ts, e.data, f.name, f.domain, f.status, f.channel FROM events e "
                   "LEFT JOIN firms f ON f.id=e.firm_id WHERE e.type=? ORDER BY e.id DESC", (EVENT,))
    sent = sum(1 for m in moved if db.one("SELECT 1 FROM messages WHERE firm_id=? AND channel='form' AND "
                                          "status='sent' AND sent_at >= ?", (m["firm_id"], m["ts"])))
    waiting = sum(1 for m in moved if m["status"] == "verified" and m["channel"] == "form")
    hours = db.all("SELECT substr(ts,1,13) hr, COUNT(*) n FROM events WHERE type=? AND ts >= datetime('now','-24 hours') "
                   "GROUP BY hr ORDER BY hr", (EVENT,))
    runs = db.all("SELECT ts, data FROM events WHERE type='relook_run' ORDER BY id DESC LIMIT 5")
    out = [f"Email-only firms looked at again with today's form finder (forms/relook.py v{VERSION}; judged before "
           f"{SINCE} UTC)",
           f"Switch: {'ON' if enabled(ctx) else 'OFF'} · {cfg['per_run']} a run (every 5 min while <= "
           f"{cfg['max_waiting']} firms wait for the checker) · {cfg['per_day']} a day · today {done_today(ctx)}",
           f"Email lane now: {email_all} verified firms. In this one-off pool (email lane + forms-lane 'no form found' "
           f"set-asides, checked before the fixes, nothing sent, no contact history): {len(pool)}",
           f"  waiting to be looked at: {sum(left.values())}"
           + "".join(f" · {k} {n}" for k, n in left.most_common()),
           f"  left out: CAPTCHA forms {captcha} (Ray: never; the 60-day re-watch looks again)"
           + "".join(f" · {k} {n}" for k, n in held.most_common()),
           f"  looked at already and still in the email lane: {done}",
           f"Looked at so far: {sum(marks.values())} -> "
           + (" · ".join(f"{WHY.get(k, k)} {n}" for k, n in marks.most_common()) or "none yet"),
           f"Moved to the forms lane: {len(moved)} (form sent since {sent}, waiting in the forms queue {waiting})",
           "Moved per hour (last 24 h, UTC): " + (" ".join(f"{h['hr'][11:]}h:{h['n']}" for h in hours) or "none")]
    if runs:
        out.append("Last runs: " + " | ".join(f"{r['ts'][5:16]} {r['data']}" for r in runs))
    if moved:
        out.append(f"Last moved (up to {examples}):")
        for m in moved[:examples]:
            d = json.loads(m["data"] or "{}")
            out.append(f"  #{m['firm_id']} {(m['name'] or '')[:40]} ({m['domain']}) -> {d.get('form_url')}"
                       + (" [contact box without <form>]" if d.get("widget") else "")
                       + f" · now {m['status']}/{m['channel']}")
    return "\n".join(out)


def undo(ctx, apply: bool = False) -> dict:
    """Firms this moved that nobody has contacted since go back where they were, with what they had before."""
    out = {"found": 0, "restored": 0, "kept_contacted": 0}
    for ev in ctx.db.all("SELECT firm_id, ts, data FROM events WHERE type=? ORDER BY id", (EVENT,)):
        out["found"] += 1
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (ev["firm_id"],))
        if f is None or f["status"] != "verified" or f["channel"] != "form" or ctx.db.one(
                "SELECT 1 FROM messages WHERE firm_id=? AND created_at >= ?", (ev["firm_id"], ev["ts"])):
            out["kept_contacted"] += 1
            continue
        if not apply:
            continue
        d = json.loads(ev["data"] or "{}")
        ctx.db.execute("UPDATE firms SET channel=?, form_url=?, form_notes=?, score=COALESCE(?, score), "
                       "updated_at=datetime('now') WHERE id=?",
                       (d.get("from") or "email", d.get("was_form_url"), d.get("was_form_notes") or None,
                        d.get("was_score"), ev["firm_id"]))
        ctx.db.log_event("form_found_again_undone", ev["firm_id"], "forms", {"version": d.get("version")})
        out["restored"] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.relook", description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", action="store_true", help="read-only counts")
    ap.add_argument("--examples", type=int, default=10)
    ap.add_argument("--sample", type=int, default=0, help="read-only: look at N waiting firms now (max 30)")
    ap.add_argument("--undo", action="store_true", help="moved firms not contacted since -> back to email")
    ap.add_argument("--apply", action="store_true", help="with --undo: do it (default: dry run)")
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    if a.undo:
        print(json.dumps(undo(ctx, apply=a.apply)))
        return 0
    if a.sample:
        n = min(max(a.sample, 1), 30)
        res = run(ctx, apply=False, limit=n)
        c = Counter((res or {}).get("verdicts") or {})
        print(f"Read-only look at {res.get('looked', 0) if res else 0} waiting email-lane firms with today's finder "
              f"(nothing stored): would move to forms {c.get('form', 0)}; "
              + " · ".join(f"{WHY.get(k, k)} {v}" for k, v in c.most_common() if k != "form"))
        for r in (res or {}).get("rows") or []:
            print(json.dumps(r, default=str))
        return 0
    if not a.report:
        ap.error("give --report, --sample N or --undo")
    print(report(ctx, a.examples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
