"""Give firms skipped or failed for reasons fixed on 15-16 Dec one more normal try (once per firm).

    python -m leadbot.forms.requeue_fixed            # dry run: what would change (read-only)
    python -m leadbot.forms.requeue_fixed --apply    # do it
    python -m leadbot.forms.requeue_fixed --days 3   # look back 3 days (default 2)

Fixed reasons (INV1 16 Dec 01:28-01:44: phone / postcode formats, the site's words box by box, choices on a
placeholder, tick-box questions, 'Web', app state; Ray 15 Dec 23:50 'many of these shouldn't be blocking'; the coordinator's live failure list):
- skipped for a box we answer now: property address, address, street, postcode, 'who are you', an unknown required
  question, a date, a budget, a required consent / terms box (his 23:53 yes), a privacy tick
- 'multi-step form: never reached a message box' (pages filled one by one now; one-page sites' boxes are no longer
  taken for spam traps)
- our own bugs: 'browser validation stopped the form' (boxes shown on scroll), 'Locator.fill: Timeout',
  'Locator.check: outside of the viewport', 'error or validation message', 'stopped while pacing', 'form is
  unchanged' / grey Send button
- an expired page: 'Please refresh the page', Contact Form 7 HTTP 403 / 404 / 409 -> one try on a fresh page
- HTTP 5xx -> one more try (a second error marks the form broken)
Their side, never retried by the bot: their own mail is broken, a firewall / form-service 403 -> Ray's 'send by
hand' list (forms/by_hand.py). Nobody is moved to email (Ray 16 Dec 00:13).

Nothing is deleted. Each firm is requeued at most once (kv requeued_fixed:<id>); every change is logged as an
event 'form_requeued_fixed'. The forms lane runs --apply by itself once after this release (auto_once).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone

RUN_KEY = "requeue_fixed_ran"
RUN_VERSION = "2026-12-16b"   # INV1: runs again once after the field-format / choice fixes
FIXED_CATS = {"property_address", "address", "street", "postcode", "town", "county", "who_are_you", "who",
              "unknown_text", "date", "time", "budget", "count", "heard_about", "dropdown", "radio", "other_tickbox",
              "privacy_tick", "multi_step", "house_number", "address_line2", "house_name", "block_name"}
# messages.blocked_reason -> what to do (first match wins)
RETRY = [
    (re.compile(r"multi-step form: never reached a message box", re.I), "multi-step form"),
    (re.compile(r"required fields we can't fill honestly", re.I), "required question we answer now"),
    (re.compile(r"Locator\.(?:fill|check)|outside of the viewport|TimeoutError", re.I), "our typing / ticking bug"),
    (re.compile(r"stopped while pacing", re.I), "stopped while pacing"),
    (re.compile(r"browser validation stopped the form", re.I), "boxes we missed"),
    # INV1 (Ray 01:28-01:44): boxes in the format the site wants, the site's own words read box by box, every choice
    # off its placeholder, tick-box questions, 'Web', apps that need real typing, hidden 'confirm you're human' checks
    # (they now go to Ray's CAPTCHA queue by themselves on the retry)
    (re.compile(r"the site said: |please select|field is required|required fields|valid (?:phone )?number|"
                r"user\.(?:email|mobile)|app didn't receive|could not submit your enquiry|confirm you(?:'|’)?re human",
                re.I), "a box / question we answer properly now"),
    (re.compile(r"Send button went grey|form is unchanged|error or validation message|left empty", re.I),
     "no result / validation"),
]
FRESH = [(re.compile(r"refresh the page|Contact Form 7, HTTP (?:403|404|409)|HTTP 409|HTTP 404", re.I),
          "expired page: one try on a fresh page")]
SERVER = [(re.compile(r"HTTP 5\d\d", re.I), "their server error: one more try")]
HAND = [(re.compile(r"SMTP|own email is broken|mail_failed|could not authenticate|e-?mail us (?:directly )?at|"
                    r"please e-?mail", re.I), "their website's email is broken"),
        (re.compile(r"form service refused it \(HTTP 403\)|server refused it \(HTTP 40[36]\)|HTTP 429", re.I),
         "their firewall / form service turned the bot away")]
# APP1 (16 Dec): a SECOND chance, once, for forms that failed only because a required choice was left unanswered
# BEFORE the fixes for those choices went live (release-20261216-0719, 03:22 UTC: late / styled / snapped-back lists,
# tile groups, a hidden Region list - bug2@87424b1, blockers@babcb08). Their one normal requeue (23:58) still ran on
# the old code, so the once-per-firm rule left them given up without ever meeting the fixed code (live: wfs.uk.com
# 'Which sector', fernbuildingsurveyors Wix 'Survey Type', burstone 'region'). Only firms never tried since the fix;
# one try each (kv requeued_fixed2:<id>), then the normal rules. Run once by auto_once (RUN2_VERSION).
RUN2_KEY = "requeue_fixed2_ran"
RUN2_VERSION = "2026-12-16c"
CHOICES_FIXED_AT = "2026-12-16 03:22:00"          # UTC, release-20261216-0719 deployed
CHOICE_LEFT = re.compile(r"(?:browser validation stopped the form|Send button stayed greyed out)[\s\S]*"
                         r"(?:Please select an item in the list|Please select one of these options|Please check this box|"
                         r"Please fill out this field)", re.I)
NOT_AGAIN = re.compile(r"captcha|resident|careers|no sales|no_solicitation|bank|tax|password|fact looks|sample for Ray|"
                       r"superseded|assist:|phrase checker|check_form_message|forbidden address|own buying / selling position", re.I)


# CONV1 (R1 round 5 R11, live 15-16 Dec): forms skipped as 'required fields we can't fill honestly' for boxes the
# current code answers - data-processing consents ('I hereby agree <...> be stored and processed for the purpose of
# establishing contact ... revoke my consent' x10, 'YES, I AM OKAY WITH THIS', 'Consent for storing submitted data'),
# privacy acceptances, a REQUIRED marketing box (Ray 04:30), and our own message box ('Message *', judged by older
# code). Most were requeued once on the code of that night and failed again; the fixes came after. Firms parked on
# 'none' only by such boxes get ONE look with today's code (kv requeued_fixed3:<id>). A box still unanswerable -> the
# same skip, never sent; a legal declaration, an 'I am a ...' box, a CAPTCHA question never counts as answerable.
RUN3_KEY, RUN3_VERSION = "requeue_fixed3_ran", "2026-12-16d"
UNFILLABLE = re.compile(r"required fields we can't fill honestly:\s*(.+)$", re.I | re.S)


def answerable_now(label: str) -> bool:
    """A box the current forms code answers honestly (by the label alone; odd tokens in it are just text)."""
    from leadbot.forms import answers as A
    from leadbot.forms.inspect import DECLARATION, MESSAGE_LABEL, tick_kind
    t = re.sub(r"<[^<>]{0,40}>", " ", label or "")             # e.g. a stray '<app-password?>' in the label
    if not t.strip() or DECLARATION.search(t) or A.is_captcha_box(t.lower()) or A.forbidden(t.lower()):
        return False
    if tick_kind(t) in ("privacy", "consent", "marketing"):
        # 'I am happy / okay / aware ...' is no claim about who we are; 'I am a landlord ...' is
        t2 = re.sub(r"\bi\s*(?:am|'m)\s+(?:ok(?:ay)?|happy|fine|content|aware)\b", " ", t, flags=re.I)
        return not A.CLAIM.search(t2)
    return bool(re.fullmatch(r"\s*(?:your\s+)?(?:message|enquiry|inquiry)\s*\*?\s*(?:\(required\))?\s*", t, re.I)) \
        or bool(MESSAGE_LABEL.fullmatch(t.strip(" *")))


def _labels(reason: str) -> list[str]:
    m = UNFILLABLE.search(reason or "")
    if not m:
        return []
    return [x.strip() for x in re.split(r",\s+(?=[A-Z<])", m.group(1).strip()) if x.strip()]


def plan_third(ctx) -> list[dict]:
    """Verified firms on 'none' whose last form skip was 'can't fill honestly' for boxes answerable now (read-only)."""
    rows = []
    for f in ctx.db.all("SELECT * FROM firms WHERE status='verified' AND channel='none' AND form_url IS NOT NULL"):
        if ctx.db.kv_get(f"requeued_fixed3:{f['id']}"):
            continue
        n = _notes(f)
        if n.get("captcha") or n.get("form_problem") or n.get("blocked") or n.get("no_solicitation") \
                or n.get("resident_repair_form") or n.get("careers") or n.get("mailto") or n.get("booking_form"):
            continue
        r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND type='form_skipped' ORDER BY id DESC LIMIT 1",
                       (f["id"],))
        try:
            reason = (json.loads(r["data"] or "{}") or {}).get("reason") or "" if r else ""
        except ValueError:
            reason = ""
        if reason and not UNFILLABLE.search(reason):
            continue                               # parked for something else (broken, gave up, ...)
        # the stored list first (the skip reason joins labels with ', ' - 'YES, I AM OKAY WITH THIS' is ONE label)
        labels = [str(x) for x in n.get("unfillable_required") or []] or _labels(reason)
        if not labels or not all(answerable_now(x) for x in labels):
            continue
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent'", (f["id"],), 0):
            continue
        rows.append({"firm_id": f["id"], "name": f["name"], "status": f["status"], "channel": f["channel"],
                     "form_url": f["form_url"], "action": "retry", "key": f"requeued_fixed3:{f['id']}",
                     "why": "boxes answered now: " + "; ".join(x[:40] for x in labels[:3])})
    return sorted(rows, key=lambda r: r["firm_id"])


def auto_third_once(ctx) -> dict | None:
    """CONV1: plan_third, applied once by the forms lane after this release. Never twice."""
    if ctx.dry_run or ctx.db.kv_get(RUN3_KEY) == RUN3_VERSION:
        return None
    ctx.db.kv_set(RUN3_KEY, RUN3_VERSION)
    done = apply(ctx, plan_third(ctx))
    ctx.db.log_event("requeue_fixed_auto", None, "forms", {**done, "third_chance": True})
    return done


def _since(ctx, days: int) -> str:
    return (ctx.now().astimezone(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _notes(f) -> dict:
    try:
        return json.loads(f["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


def _match(rules, text: str) -> str | None:
    for rx, why in rules:
        if rx.search(text or ""):
            return why
    return None


def plan(ctx, days: int = 2) -> list[dict]:
    """-> [{firm_id, name, action: retry|fresh|server|hand, why, form_url}] (read-only)."""
    since = _since(ctx, days)
    out: dict[int, dict] = {}
    # 1. skipped for boxes we answer now (the forms lane's per-skip events)
    for r in ctx.db.all("SELECT firm_id, data FROM events WHERE type='form_field_blockers' AND ts >= ?", (since,)):
        try:
            cats = set(json.loads(r["data"] or "{}").get("fields") or [])
        except ValueError:
            continue
        if cats and cats <= FIXED_CATS and r["firm_id"]:
            out.setdefault(r["firm_id"], {"action": "retry", "why": "skipped for: " + ", ".join(sorted(cats))})
    # 2. the forms lane's own blocked / failed messages
    for m in ctx.db.all("SELECT firm_id, status, blocked_reason FROM messages WHERE channel='form' AND created_at >= ? "
                        "AND status IN ('blocked','failed') AND COALESCE(variant,'') NOT IN ('assist','by_hand') "
                        "ORDER BY id", (since,)):
        reason = m["blocked_reason"] or ""
        if not m["firm_id"] or NOT_AGAIN.search(reason):
            continue
        for action, rules in (("hand", HAND), ("fresh", FRESH), ("server", SERVER), ("retry", RETRY)):
            why = _match(rules, reason)
            if why:
                out[m["firm_id"]] = {"action": action, "why": why}
                break
    rows = []
    for fid, act in out.items():
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None or f["status"] not in ("verified", "contacted") or ctx.db.kv_get(f"requeued_fixed:{fid}"):
            continue
        if f["status"] == "verified" and f["channel"] not in ("form", "none"):
            continue                                   # moved elsewhere since (CAPTCHA queue, Ray, email)
        url = f["form_url"] or _notes(f).get("form_url")
        if not url:
            continue
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent' AND sent_at >= ?",
                         (fid, since), 0):
            continue                                   # contacted since: nothing to redo
        rows.append({"firm_id": fid, "name": f["name"], "status": f["status"], "channel": f["channel"],
                     "form_url": url, **act})
    return sorted(rows, key=lambda r: (r["action"], r["firm_id"]))


def plan_second(ctx, days: int = 2) -> list[dict]:
    """APP1: firms whose form failed on a required choice left unanswered before CHOICES_FIXED_AT and that the fixed
    code never tried (see CHOICE_LEFT). Read-only. -> rows like plan(), action 'retry', key requeued_fixed2:<id>."""
    since = _since(ctx, days)
    last: dict[int, str] = {}
    for m in ctx.db.all("SELECT firm_id, blocked_reason FROM messages WHERE channel='form' AND status='failed' AND "
                        "created_at >= ? AND created_at < ? AND COALESCE(variant,'') NOT IN ('assist','by_hand') "
                        "ORDER BY id", (since, CHOICES_FIXED_AT)):
        if m["firm_id"]:
            last[m["firm_id"]] = m["blocked_reason"] or ""
    rows = []
    for fid, reason in last.items():
        if not CHOICE_LEFT.search(reason) or NOT_AGAIN.search(reason) or ctx.db.kv_get(f"requeued_fixed2:{fid}"):
            continue
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None or f["status"] not in ("verified", "contacted"):
            continue
        if f["status"] == "verified" and f["channel"] not in ("form", "none"):
            continue                                   # moved elsewhere since (email lane, Ray)
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND channel='form' AND created_at >= ?",
                         (fid, CHOICES_FIXED_AT), 0):
            continue                                   # the fixed code has had its go already
        if ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE firm_id=? AND status='sent' AND sent_at >= ?",
                         (fid, since), 0):
            continue                                   # contacted since: nothing to redo
        url = f["form_url"] or _notes(f).get("form_url")
        if not url:
            continue
        rows.append({"firm_id": fid, "name": f["name"], "status": f["status"], "channel": f["channel"],
                     "form_url": url, "action": "retry", "key": f"requeued_fixed2:{fid}",
                     "why": "a required choice we left unanswered before the fix went live"})
    return sorted(rows, key=lambda r: r["firm_id"])


def apply(ctx, rows: list[dict]) -> dict:
    from leadbot.forms import by_hand
    today = ctx.now().date().isoformat()
    done = {"retry": 0, "fresh": 0, "server": 0, "hand": 0}
    for r in rows:
        fid = r["firm_id"]
        key = r.get("key") or f"requeued_fixed:{fid}"    # APP1: the second chance has its own once-only key
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,))
        if f is None or ctx.db.kv_get(key):
            continue
        ctx.db.kv_set(key, today)
        if r["action"] == "hand":
            mid = ctx.db.scalar("SELECT id FROM messages WHERE firm_id=? AND channel='form' ORDER BY id DESC LIMIT 1",
                                (fid,))
            by_hand.add(ctx, f, r["why"], r["form_url"], mid)            # a no-op when the list is off
            if f["status"] == "verified":
                ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=?",
                               ("ray" if by_hand.enabled(ctx.limits) else "none", fid))
            else:
                ctx.db.execute("UPDATE firms SET form_url=NULL, updated_at=datetime('now') WHERE id=?", (fid,))
        else:
            if f["status"] == "verified":
                ctx.db.execute("UPDATE firms SET channel='form', form_url=COALESCE(form_url, ?), "
                               "updated_at=datetime('now') WHERE id=?", (r["form_url"], fid))
            else:
                ctx.db.execute("UPDATE firms SET form_url=COALESCE(form_url, ?), updated_at=datetime('now') WHERE id=?",
                               (r["form_url"], fid))
            if r["action"] == "fresh":
                ctx.db.kv_set(f"form_fresh:{fid}", "1")
            if r["action"] == "server":
                ctx.db.kv_set(f"form_5xx:{fid}", "1")
            for key in (f"form_try:{fid}", f"form_dry:{fid}", f"rot_defer:{fid}"):    # free for today
                ctx.db.execute("DELETE FROM kv WHERE key=?", (key,))
        done[r["action"]] += 1
        ctx.db.log_event("form_requeued_fixed", fid, "forms", {"action": r["action"], "why": r["why"][:120],
                                                               "from_channel": f["channel"]})
    return done


def auto_once(ctx) -> dict | None:
    """Run --apply once after this release (the server has no laptop to run it by hand). Never twice."""
    if ctx.dry_run or ctx.db.kv_get(RUN_KEY) == RUN_VERSION:
        return None
    ctx.db.kv_set(RUN_KEY, RUN_VERSION)
    done = apply(ctx, plan(ctx))
    ctx.db.log_event("requeue_fixed_auto", None, "forms", done)
    return done


def auto_second_once(ctx) -> dict | None:
    """APP1: the second chance (plan_second), applied once by the forms lane after this release. Never twice."""
    if ctx.dry_run or ctx.db.kv_get(RUN2_KEY) == RUN2_VERSION:
        return None
    ctx.db.kv_set(RUN2_KEY, RUN2_VERSION)
    done = apply(ctx, plan_second(ctx))
    ctx.db.log_event("requeue_fixed_auto", None, "forms", {**done, "second_chance": True})
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.requeue_fixed")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run, read-only)")
    ap.add_argument("--days", type=int, default=2, help="look back this many days (1-7)")
    a = ap.parse_args(argv)
    from leadbot.context import build_context
    ctx = build_context()
    rows = plan(ctx, max(1, min(7, a.days))) + plan_second(ctx, max(1, min(7, a.days))) + plan_third(ctx)  # + CONV1
    words = {"retry": "one more normal try", "fresh": "one try on a freshly loaded page",
             "server": "one more try (their server erred)", "hand": "to Ray's 'send by hand' list"}
    by = {}
    for r in rows:
        by.setdefault(r["action"], []).append(r)
    print(f"{'APPLY' if a.apply else 'DRY RUN'}: {len(rows)} firm(s) skipped or failed for reasons fixed now "
          f"(last {a.days} days)")
    for act, rs in by.items():
        print(f"  {words[act]}: {len(rs)}")
        for r in rs[:15]:
            print(f"    #{r['firm_id']} {r['name'][:40]} ({r['status']}/{r['channel']}) - {r['why'][:70]}")
    if a.apply:
        print("done:", apply(ctx, rows))
    else:
        print("(nothing changed; add --apply to do it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
