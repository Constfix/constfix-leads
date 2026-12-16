"""Tidy-ups for firms already checked (live audit 15 Dec). Runs hourly from job_recheck, or once by hand:

    python -m leadbot.checker.recheck            # read-only: lists what would change
    python -m leadbot.checker.recheck --apply    # makes the changes (never deletes; old values go in the event log)

1. CAPTCHA form leads: a verified firm still queued for a form ('form' channel) whose form has a CAPTCHA noted moves
   to email when it has a sendable published address, else to 'none'. form_notes are kept (they say why).
2. Bad facts: facts picked before the boilerplate / person / address filter (rules.bad_fact) get fact selection run
   again from the fetcher's 14-day cache (no browser, no Companies House, no MillionVerifier). Verified firm: a good
   fact replaces it; none -> as the checker decides (Ray's past form firms keep no fact, others 'no verifiable
   fact'). Contacted firm: a good fact replaces it, else it stays (the writer never uses a bad fact).
3. Parked / for-sale websites that were verified before the checker rejected them.
4. REVIEW1 S1-r (one-off, hourly until done): firms verified before release 10 whose CACHED home / contact / about
   pages say 'no sales approaches' get the sticky no_sales:<id> marker (no web request); sweep_no_contact then moves
   them to 'none'. Read-only count: python -m leadbot.checker.recheck --no-sales-cache [--limit N]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from ..db import norm_domain
from . import rules
from .check import PARKED, _fact, contact_sendable, home_text
from .site import crawl

CAPTCHA_MOVE = "form has a CAPTCHA (we only use forms without one)"


def _notes(f) -> dict:
    try:
        return json.loads(f["form_notes"] or "{}") or {}
    except (ValueError, TypeError):
        return {}


# a firm whose form is broken, dead or behind a firewall, or whose site blocks the bot, is never emailed (Ray 00:13)
NO_EMAIL_NOTES = ("form_problem", "blocked", "browser_blocked", "no_solicitation")


def captcha_route(ctx, firm_id: int) -> str:
    """CONV1 (lead 16 Dec): ONE rule for a verified firm whose only form has a CAPTCHA / human check - found at check
    time, seen on the page, or shown after Send ('confirm you're human'): Ray's CAPTCHA queue while he has it allowed
    (forms.captcha_queue; off live since 16 Dec 04:57); otherwise the email lane when the firm has an address that
    passes every email rule (contact_sendable: address rules, own domain, MX, never free-mail ...) and nothing marks its
    site as broken, firewalled or 'no sales approaches'; else no channel. -> 'assist' | 'email' | 'none'."""
    try:
        from leadbot.assist.core import queue_allowed
        if queue_allowed(ctx):
            return "assist"
    except Exception:                                            # noqa: BLE001 - can't tell: no queue
        pass
    db = ctx.db
    f = db.one("SELECT id, form_notes FROM firms WHERE id=?", (firm_id,))
    n = _notes(f) if f else {}
    if any(n.get(k) for k in NO_EMAIL_NOTES):
        return "none"
    try:
        from leadbot.forms.prefilter import filtered
        d = filtered(db, firm_id) or {}
        if d.get("kind") in ("broken", "notfound", "mailto"):
            return "none"                                        # their form / mail is broken: never emailed
    except Exception:                                            # noqa: BLE001
        pass
    contacts = db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0", (firm_id,))
    return "email" if any(contact_sendable(ctx, c) for c in contacts) else "none"


def channel_after_captcha(ctx, firm_id: int, apply: bool = True) -> str | None:
    """A verified form lead whose form has a CAPTCHA: 'assist' (Ray's CAPTCHA queue) unless the form is unusable for other reasons, then email if sendable, else none.
    Returns the new channel, or None when nothing changes (not verified / not 'form' / no CAPTCHA noted)."""
    db = ctx.db
    f = db.one("SELECT id, status, channel, form_notes FROM firms WHERE id=?", (firm_id,))
    if not f or f["status"] != "verified" or f["channel"] != "form" or not _notes(f).get("captcha"):
        return None
    n = _notes(f)
    if n.get("no_solicitation"):
        new = "none"            # CONV1: 'no sales approaches' - never contacted, by form or by email
    elif not (n.get("resident_repair_form") or n.get("careers")):
        new = captcha_route(ctx, firm_id)   # CONV1: Ray's queue while allowed, else email if it passes, else none
    else:
        contacts = db.all("SELECT * FROM contacts WHERE firm_id=? AND dead=0", (firm_id,))
        new = "email" if any(contact_sendable(ctx, c) for c in contacts) else "none"
    if not apply:
        return new
    cur = db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=? AND status='verified' "
                     "AND channel='form'", (new, firm_id))
    if not cur.rowcount:
        return None
    db.log_event("channel_changed", firm_id, "checker", {"from": "form", "to": new, "reason": CAPTCHA_MOVE})
    return new


def requeue_captcha_forms(ctx, apply: bool = True) -> dict:
    out = {"assist": 0, "email": 0, "none": 0, "firms": []}
    for f in ctx.db.all("SELECT id, name FROM firms WHERE status='verified' AND channel='form' "
                        "AND form_notes LIKE '%captcha%'"):
        new = channel_after_captcha(ctx, f["id"], apply)
        if new:
            out[new] += 1
            out["firms"].append((f["name"], new))
    return out


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _places(ctx) -> list[str]:
    return (ctx.tunables.get("areas", "boroughs", default=[]) or []) + \
        (ctx.tunables.get("areas", "towns", default=[]) or [])


def _reject(ctx, f, reason: str, data: dict) -> bool:
    cur = ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=?, checked_at=datetime('now'), "
                         "updated_at=datetime('now') WHERE id=? AND status='verified'", (reason, f["id"]))
    if cur.rowcount:
        ctx.db.log_event("rejected", f["id"], "checker", {**data, "reason": reason, "recheck": True})
    return bool(cur.rowcount)


def refact_bad_facts(ctx, limit: int | None = 30, retry_days: int = 7, apply: bool = True) -> dict:
    """See module doc (2). At most `limit` firms a run; a firm whose fact couldn't be fixed is left for `retry_days`
    (kv refact:<id> = the day it was tried)."""
    db = ctx.db
    out = {"checked": 0, "new_fact": 0, "cleared": 0, "rejected": 0, "parked": 0, "kept": 0, "unreachable": 0,
           "firms": []}
    today = _today()
    rows = db.all("SELECT * FROM firms WHERE status IN ('verified','contacted') AND "
                  "(COALESCE(fact_text,'')!='' OR COALESCE(fact_quote,'')!='') "
                  "ORDER BY status='verified' DESC, score DESC, id")
    for f in rows:
        if not (rules.bad_fact(f["fact_text"] or "") or rules.bad_fact(f["fact_quote"] or "")):
            continue
        tried = db.kv_get(f"refact:{f['id']}")
        if tried:
            try:
                if (datetime.fromisoformat(today) - datetime.fromisoformat(tried)).days < retry_days:
                    continue
            except ValueError:
                pass
        if limit is not None and out["checked"] >= limit:
            break
        out["checked"] += 1
        old = {"fact_text": f["fact_text"], "fact_quote": f["fact_quote"], "fact_url": f["fact_url"]}
        why = rules.why_bad_fact(f["fact_text"] or "") or rules.why_bad_fact(f["fact_quote"] or "") or "bad fact"
        was = f"[{why}] '{(f['fact_text'] or f['fact_quote'] or '')[:70]}'"
        domain = f["domain"] or norm_domain(f["website"])
        site = crawl(ctx.fetcher, f["website"], domain) if domain else None
        if not site or not site.pages:
            out["unreachable"] += 1
            out["firms"].append((f["name"], f"{was} -> site unreachable: fact left (the writer won't use it)"))
            if apply:
                db.kv_set(f"refact:{f['id']}", today)
            continue
        parked = rules.parked_reason(home_text(site), site.domains)
        if parked and f["status"] == "verified":
            out["parked"] += 1
            out["firms"].append((f["name"], f"{was} -> rejected: {PARKED} ({parked})"))
            if apply:
                _reject(ctx, f, PARKED, {"parked": parked, **old})
            continue
        fact = _fact(ctx, f["name"], site, _places(ctx))
        if fact and (rules.bad_fact(fact[0]) or rules.bad_fact(fact[1])):
            fact = None
        if fact:
            out["new_fact"] += 1
            out["firms"].append((f["name"], f"{was} -> new fact: {fact[0][:90]}"))
            if apply:
                cur = db.execute("UPDATE firms SET fact_text=?, fact_quote=?, fact_url=?, updated_at=datetime('now') "
                                 "WHERE id=? AND status=? AND fact_text IS ?",
                                 (*fact, f["id"], f["status"], f["fact_text"]))
                if cur.rowcount:
                    db.log_event("refact", f["id"], "checker", {"outcome": "new fact", "old": old,
                                                                "new": fact[0], "url": fact[2]})
            continue
        if apply:
            db.kv_set(f"refact:{f['id']}", today)
        if f["status"] != "verified":
            out["kept"] += 1
            out["firms"].append((f["name"], f"{was} -> contacted: no better fact, kept (the writer won't use it)"))
            continue
        if (f["source"] or "") == "forms_used":     # Ray's past form firms: rotation wording needs no fact
            out["cleared"] += 1
            out["firms"].append((f["name"], f"{was} -> no good fact: cleared (Ray's past form firm)"))
            if apply:
                cur = db.execute("UPDATE firms SET fact_text=NULL, fact_quote=NULL, fact_url=NULL, "
                                 "updated_at=datetime('now') WHERE id=? AND status='verified' AND fact_text IS ?",
                                 (f["id"], f["fact_text"]))
                if cur.rowcount:
                    db.log_event("refact", f["id"], "checker", {"outcome": "cleared", "old": old})
            continue
        if rules.fact_fallback_on(ctx):     # agent 13: a verified firm isn't dropped for want of a fact
            out["fallback"] = out.get("fallback", 0) + 1
            out["firms"].append((f["name"], f"{was} -> no good fact: cleared, no-fact wording (fact fallback)"))
            if apply:
                cur = db.execute("UPDATE firms SET fact_text=NULL, fact_quote=NULL, fact_url=NULL, fact_fallback=1, "
                                 "updated_at=datetime('now') WHERE id=? AND status='verified' AND fact_text IS ?",
                                 (f["id"], f["fact_text"]))
                if cur.rowcount:
                    db.log_event("refact", f["id"], "checker", {"outcome": "fact fallback", "old": old})
            continue
        out["rejected"] += 1
        out["firms"].append((f["name"], f"{was} -> rejected: no verifiable fact"))
        if apply:
            _reject(ctx, f, "no verifiable fact", {"refact": True, **old})
    if apply and out["checked"]:
        db.log_event("refact_run", source="checker", data={k: v for k, v in out.items() if k != "firms"})
    return out


def reject_parked_verified(ctx, limit: int | None = None, apply: bool = True) -> dict:
    """See module doc (3): every verified firm's home page (the fetcher's cache first; one page, no crawl)."""
    out = {"checked": 0, "parked": 0, "firms": []}
    for f in ctx.db.all("SELECT * FROM firms WHERE status='verified' AND website IS NOT NULL ORDER BY id"):
        if limit is not None and out["checked"] >= limit:
            break
        domain = f["domain"] or norm_domain(f["website"])
        if not domain:
            continue
        out["checked"] += 1
        site = crawl(ctx.fetcher, f["website"], domain, max_pages=1)
        if not site.pages:
            continue
        parked = rules.parked_reason(home_text(site), site.domains)
        if parked:
            out["parked"] += 1
            out["firms"].append((f["name"], parked))
            if apply:
                _reject(ctx, f, PARKED, {"parked": parked})
    return out


def hourly(ctx) -> dict:
    """job_recheck: CAPTCHA form leads off the form queue, up to 30 bad facts re-picked, and junk placeholder names
    ('London EC2M') renamed or sent back to the checker (IMP6, checker/names.py)."""
    out = {"captcha": requeue_captcha_forms(ctx), "refact": refact_bad_facts(ctx, limit=30)}
    from . import fixflags, names
    if fixflags.ON.get("junk_names"):
        try:
            nm = names.sweep(ctx)
            out["names"] = {k: v for k, v in nm.items() if k != "firms"}
        except Exception as e:      # noqa: BLE001 - a tidy-up, never stops the job
            out["names"] = {"error": type(e).__name__}
    return out


def _print_refact(rf: dict) -> None:
    print(f"bad facts: {rf['checked']} looked at: {rf['new_fact']} new fact, {rf['cleared']} cleared, "
          f"{rf['rejected']} rejected, {rf['parked']} parked, {rf['kept']} kept, {rf['unreachable']} unreachable")
    for name, what in rf["firms"]:
        print(f"  {name}: {what}")


def main(argv: list[str] | None = None, ctx=None) -> int:
    ap = argparse.ArgumentParser(description="Tidy firms already checked: CAPTCHA form leads, bad facts, parked sites")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: read-only list)")
    ap.add_argument("--limit", type=int, default=None, help="at most this many firms per part")
    ap.add_argument("--refact-all", action="store_true",
                    help="only re-pick facts: every verified/contacted firm whose fact fails the current rule "
                         "(listings, fluff, boilerplate, people, addresses), ignoring the 7-day wait")
    ap.add_argument("--no-sales-cache", action="store_true",
                    help="only count (read-only) the firms whose CACHED home / contact / about pages say no sales "
                         "approaches - what the one-off REVIEW1 S1-r sweep marks")
    a = ap.parse_args(argv)
    if a.no_sales_cache:
        return no_sales_cache_main(["--limit", str(a.limit)] if a.limit else [], ctx)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    if a.refact_all:
        _print_refact(refact_bad_facts(ctx, limit=a.limit, retry_days=0, apply=a.apply))
        if not a.apply:
            print("read-only run: add --apply to make these changes")
        return 0
    cap = requeue_captcha_forms(ctx, apply=a.apply)
    print(f"CAPTCHA form leads moved off the form queue: {cap.get('assist', 0)} to Ray's CAPTCHA queue (assist), "
          f"{cap['email']} to email, {cap['none']} to none")
    for name, ch in cap["firms"]:
        print(f"  {name}: -> {ch}")
    _print_refact(refact_bad_facts(ctx, limit=a.limit, retry_days=0 if not a.apply else 7, apply=a.apply))
    pk = reject_parked_verified(ctx, limit=a.limit, apply=a.apply)
    print(f"parked / for-sale websites among {pk['checked']} verified firms: {pk['parked']}")
    for name, why in pk["firms"]:
        print(f"  {name}: {why}")
    from . import names
    nm = names.sweep(ctx, apply=a.apply, limit=a.limit or 500)
    print(f"page-title names: {nm['looked']} found, {nm['renamed']} renamed from Companies House, "
          f"{nm['recheck']} back to the checker, {nm['kept']} already contacted (kept)")
    for name, what in nm["firms"]:
        print(f"  {name}: {what}")
    if not a.apply:
        print("read-only run: add --apply to make these changes")
    return 0



NO_CONTACT_KEY = "no_contact_swept:"          # no_contact_swept:<firm id> = the channel it had (json; for the undo)


def sweep_no_contact(ctx, apply: bool = True) -> list[dict]:
    """R3 round 4 (16 Dec): verified / contacted firms still on a contact channel whose own site says 'no sales
    approaches' or blocks bots (check.stop_note; live: #687, #870, #2164, #2168, #3424, #3551, #4159 no sales, #694
    blocks bots) -> channel 'none'. Reversible: kv no_contact_swept:<id> keeps the channel it had, event
    channel_changed; undo_no_contact() puts it back. Nothing deleted. Hourly in job recheck (idempotent)."""
    from .check import NO_SALES_KV, firm_stop
    out = []
    for f in ctx.db.all("SELECT id, name, channel, form_notes FROM firms f WHERE status IN ('verified','contacted') "
                        "AND channel IN ('email','form','assist','ray') AND ((form_notes IS NOT NULL AND "
                        "(form_notes LIKE '%no_solicitation%' OR form_notes LIKE '%blocked%')) OR EXISTS (SELECT 1 "
                        "FROM kv WHERE kv.key=?||f.id))", (NO_SALES_KV,)):
        why = firm_stop(ctx.db, f)
        if not why:
            continue
        out.append({"id": f["id"], "name": f["name"], "was": f["channel"], "why": why})
        if not apply:
            continue
        cur = ctx.db.execute("UPDATE firms SET channel='none', updated_at=datetime('now') WHERE id=? AND channel=?",
                             (f["id"], f["channel"]))
        if cur.rowcount:
            ctx.db.kv_set(f"{NO_CONTACT_KEY}{f['id']}", json.dumps({"was": f["channel"], "why": why}))
            ctx.db.log_event("channel_changed", f["id"], "checker", {"from": f["channel"], "to": "none", "reason": why})
    return out


def undo_no_contact(ctx, firm_id: int) -> bool:
    raw = ctx.db.kv_get(f"{NO_CONTACT_KEY}{firm_id}")
    if not raw or raw == "undone":
        return False
    was = json.loads(raw).get("was")
    ctx.db.execute("UPDATE firms SET channel=?, updated_at=datetime('now') WHERE id=? AND channel='none'",
                   (was, firm_id))
    ctx.db.kv_set(f"{NO_CONTACT_KEY}{firm_id}", "undone")
    ctx.db.log_event("channel_changed", firm_id, "checker", {"from": "none", "to": was, "reason": "undo no-contact sweep"})
    return True


# ---------------------------------------------------------------- REVIEW1 S1-r: 'no sales approaches' from the cache
NO_SALES_CACHE_KEY = "no_sales_cache_sweep:v1"     # = 'done ...' when finished; ':cursor' = the last firm id read
NO_SALES_CACHE_MARK = "no_sales_cache:"            # no_sales_cache:<firm id> = the page (this sweep set the marker)
NO_SALES_CACHE_BUDGET_S = 150                      # per hourly run (job_recheck runs in the check lane)
CONTACT_CHANNELS = ("email", "form", "assist", "ray")


class CacheOnly:
    """The crawl cache only: a page that isn't cached is 'not cached' - never fetched (no web request)."""

    def __init__(self, cache_dir):
        from pathlib import Path
        self.cache_dir = Path(cache_dir)

    def _cache_path(self, url: str):
        import hashlib
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def get(self, url: str, use_cache: bool = True):
        from ..http import Page
        cp = self._cache_path(url)
        try:
            if cp.exists():
                return Page(**json.loads(cp.read_text()))
        except Exception:                          # noqa: BLE001 - a broken cache file: as not cached
            pass
        return Page(url, url, 0, "", error="not cached")


def _cache_dir(ctx):
    return getattr(getattr(ctx, "fetcher", None), "cache_dir", None) or ctx.settings.cache_dir


def cached_notice(fetcher, firm) -> str | None:
    """The firm's home / contact / about page that says no sales approaches, read from the cache exactly as the
    checker's crawl reads the site (same links, same page kinds; legal pages never count), else None."""
    from .site import site_no_solicit
    domain = firm["domain"] or norm_domain(firm["website"])
    if not domain:
        return None
    site = crawl(fetcher, firm["website"], domain, name=firm["name"])
    return site_no_solicit(site) if site.pages else None


def no_sales_from_cache(ctx, apply: bool = True, budget_s: float | None = NO_SALES_CACHE_BUDGET_S,
                        limit: int | None = None, resume: bool = True) -> dict:
    """REVIEW1 S1-r (16 Dec): firms verified before release 10 keep their old notes, so a 'no sales approaches' notice
    on a page the old checker read but did not judge site-wide (a contact page next to a footer form, an about page)
    left them contactable until re-checked. One-off: replay the crawl over CACHED pages only (no web request) for
    verified / contacted firms still on a contact channel; a notice on a home / contact / about page sets the sticky
    kv no_sales:<id> (as a check would) and no_sales_cache:<id>, event no_sales_marked. sweep_no_contact (hourly)
    then moves them to 'none' (reversible: undo_no_sales_cache()). Nothing deleted. apply=False writes nothing.
    -> {'looked', 'marked', 'no_cache', 'left', 'firms': [(id, name, page)]}"""
    from .check import NO_SALES_KV, firm_stop
    db = ctx.db
    out = {"looked": 0, "marked": 0, "no_cache": 0, "left": 0, "firms": []}
    if apply and resume and str(db.kv_get(NO_SALES_CACHE_KEY) or "").startswith("done"):
        return out
    after = int(db.kv_get(f"{NO_SALES_CACHE_KEY}:cursor") or 0) if (apply and resume) else 0
    ph = ",".join("?" * len(CONTACT_CHANNELS))
    rows = db.all(f"SELECT id, name, domain, website, form_notes FROM firms f WHERE status IN ('verified','contacted') "
                  f"AND channel IN ({ph}) AND id > ? AND NOT EXISTS (SELECT 1 FROM kv WHERE kv.key=?||f.id "
                  f"AND COALESCE(kv.value,'')!='') ORDER BY id", (*CONTACT_CHANNELS, after, NO_SALES_KV))
    fetcher = CacheOnly(_cache_dir(ctx))
    t0 = time.monotonic()
    last = after
    for i, f in enumerate(rows):
        if (limit is not None and out["looked"] >= limit) or \
                (budget_s is not None and time.monotonic() - t0 > budget_s):
            out["left"] = len(rows) - i
            break
        out["looked"] += 1
        last = f["id"]
        if firm_stop(db, f):                       # already stopped by its notes: the hourly sweep has it
            continue
        try:
            page = cached_notice(fetcher, f)
        except Exception:                          # noqa: BLE001 - one bad cache file never stops the sweep
            page = None
        start = f["website"] if (f["website"] or "").startswith("http") else f"https://{f['domain']}/"
        if page is None and not fetcher._cache_path(start).exists():
            out["no_cache"] += 1
        if not page:
            continue
        out["marked"] += 1
        out["firms"].append((f["id"], f["name"], page))
        if apply:
            db.kv_set(f"{NO_SALES_KV}{f['id']}", page)
            db.kv_set(f"{NO_SALES_CACHE_MARK}{f['id']}", page)
            db.log_event("no_sales_marked", f["id"], "checker",
                         {"page": page, "how": "cached pages (REVIEW1 S1-r): home / contact / about notice"})
    if apply and resume:
        db.kv_set(f"{NO_SALES_CACHE_KEY}:cursor", str(last))
        total = int(db.kv_get(f"{NO_SALES_CACHE_KEY}:marked") or 0) + out["marked"]
        db.kv_set(f"{NO_SALES_CACHE_KEY}:marked", str(total))
        if not out["left"]:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
            db.kv_set(NO_SALES_CACHE_KEY, f"done {stamp} UTC, {total} marked")
            db.log_event("no_sales_cache_sweep", None, "checker", {"marked": total})
    return out


def undo_no_sales_cache(ctx, firm_id: int) -> bool:
    """Undo one firm marked by no_sales_from_cache: the marker is cleared (kept as '' - nothing deleted) and its
    channel put back (undo_no_contact). A notice a later check sees again sets it again."""
    from .check import NO_SALES_KV
    db = ctx.db
    page = db.kv_get(f"{NO_SALES_CACHE_MARK}{firm_id}")
    if not page or page == "undone" or db.kv_get(f"{NO_SALES_KV}{firm_id}") != page:
        return False
    db.kv_set(f"{NO_SALES_KV}{firm_id}", "")
    db.kv_set(f"{NO_SALES_CACHE_MARK}{firm_id}", "undone")
    db.log_event("no_sales_unmarked", firm_id, "checker", {"page": page, "how": "undo cache sweep"})
    undo_no_contact(ctx, firm_id)
    return True


def no_sales_cache_main(argv: list[str] | None = None, ctx=None) -> int:
    """Read-only count (allowlisted as checker.recheck --no-sales-cache): what the one-off sweep marks / has marked."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    a, _ = ap.parse_known_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    state = ctx.db.kv_get(NO_SALES_CACHE_KEY) or "not run yet"
    print(f"one-off cache sweep: {state}; cursor {ctx.db.kv_get(f'{NO_SALES_CACHE_KEY}:cursor') or 0}")
    r = no_sales_from_cache(ctx, apply=False, budget_s=520, limit=a.limit, resume=False)
    print(f"firms read from the cache: {r['looked']} (home page not cached: {r['no_cache']}; not reached in time: "
          f"{r['left']}); a 'no sales approaches' notice on a home / contact / about page: {r['marked']}")
    for fid, name, page in r["firms"]:
        print(f"  #{fid} {name}: {page}")
    print("read-only: nothing written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
