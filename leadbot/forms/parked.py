"""Parked firms: why each one is outside the forms pool, and ONE more look with today's detection where the record
says detection may have been wrong (SUPPLY-RECHECK, 17 Dec; Ray's goal: 1,000 accepted forms a day; live 17 Dec 13:31
UTC: ~650 form-capable firms in all, ~4,150 parked - rejected 2,935, verified 'email' 935, verified 'none' 279).

classify() puts every parked firm in ONE bucket from what was recorded (reject_reason, form_notes, the forms lane's
last skip) and says what the bucket is:
  recheck    detection may be wrong and nothing recorded says a human check or a refusal - one more look:
               * rejected 'no usable form without CAPTCHA, no email' with no form seen (the firm passed EVERY other
                 rule: segment, area, PECR, still alive, fact - only the channel was missing);
               * a CAPTCHA label with no evidence on the form: nothing the live page showed, no human check, no
                 refusal, no widget / token / question inside the form (old page-wide labels: a script or the word
                 'captcha' somewhere on the page). Such a firm moves only if NOTHING on the page runs a person-check
                 at all - live verdict 'none', nothing elsewhere on the page but a cookie banner's list / settings that
                 load nothing, and the cached page agrees (Ray: reCAPTCHA v3 or any human check = skipped);
               * a site that didn't load when its form was looked for;
               * a link on the firm's own page to its own HOSTED form (HubSpot / Jotform / Typeform / Google /
                 Microsoft / Zoho / Tally ... form pages): the finder only follows same-site links (new detection,
                 switch forms.follow_hosted_forms, OFF: forms/hosted.py).
  parked     correctly parked under Ray's rules: a CAPTCHA / human check the LIVE page showed (incl. reCAPTCHA v3 and
             Wix's check after Send), a refusal (403 / challenge / robots.txt), 'no sales approaches', only a
             booking / valuation / tenant / repair / careers / email-app form, no box for a message, PECR, area,
             inactive company, a site that is down or broken ...
  routing    a usable form exists but a routing rule sends the firm to email (big block managers, Fixflo / Dwellant
             users, estate-agency platform widgets) or the send gate holds it: Ray's decision, listed only
  rules      rejected by a targeting rule (segment / firm type): Ray's decision, listed only - never changed here
  other_job  another job already looks again (retryable network errors, refind / relook queues, the 30-day re-watch
             of broken forms)

    python -m leadbot.forms.parked --report      read-only, NO web requests: buckets + the CURRENT static detection
                                                 re-run on the checker's cached pages for every 'recheck' firm (and the
                                                 hosted-form links on the no-form firms' cached pages)
    python -m leadbot.forms.parked --sample N    read-only: the browser look (inspect.inspect_page - robots.txt, the
                                                 bot's honest identity, the normal time limit, nothing typed, ticked,
                                                 pressed or stored) on N 'recheck' firms
    python -m leadbot.forms.parked --undo [--apply]

Job 'parked_recheck' (limits forms.parked_recheck, enabled: false - built OFF): per_run / per_day firms, once per firm
(kv parked1:<id>), only while the checker has little waiting (the same browser). Only a general enquiry form with no
CAPTCHA and no human check (relook.judge: prefilter's learned checks and Wix included) moves a firm:
verified, never emailed -> channel 'form'; rejected for 'no channel' -> back to the checker ('found': every rule runs
again, nothing is skipped). Nobody is contacted here, nothing is deleted; event 'parked_recheck' per look,
'parked_moved' per move (what the firm had before, for --undo).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from urllib.parse import urlparse

VERSION = "1"
KEY = "parked1:"                      # kv parked1:<firm id> = '<verdict> <date>' (once per firm and VERSION)
DAY_KEY = "parked1_day:"
EVENT_LOOK = "parked_recheck"
EVENT_MOVED = "parked_moved"
DEFAULTS = {"enabled": False, "per_run": 8, "per_day": 200, "budget_s": 240, "max_waiting": 20}
SAMPLE_BUDGET_S = 420                 # the read-only --sample stays inside the diagnostics 10-minute limit
SCAN_BUDGET_S = 360                   # the --report's cached-page scan, likewise
HOSTED_SCAN_S = 90                    # a run's scan of no-form firms' cached pages for hosted-form links
NO_CHANNEL = "no usable form without CAPTCHA, no email"

# ---------------------------------------------------------------------------------------------- reasons -> buckets
RECHECK, PARKED, ROUTING, RULES, OTHER_JOB = "recheck", "parked", "routing", "rules", "other_job"
NETWORK = re.compile(r"^site unreachable or blocks bots \((?:ConnectTimeout|ReadTimeout|PoolTimeout|WriteTimeout|"
                     r"ConnectError|RemoteProtocolError)\)$")
REFUSAL = re.compile(r"^site unreachable or blocks bots \((?:blocked|blocked HTTP \d+|blocked challenge page|"
                     r"HTTP 202|robots\.txt disallows)\)$")
RULE_REJECT = re.compile(r"^no target segment fit|^not a firm type|^segment '[^']+' is switched off|competes with us|"
                         r"another trade|competitor|not a lead|doesn't hire|^not a firm that (?:orders|hires)|"
                         r"^home-care|^fire-protection|^first-aid|^contractor network|^council / large housing|"
                         r"^software / web|^removals firm|^security|^surveyor", re.I)
AREA = re.compile(r"^outside area|^area unknown|outside our area|^works abroad", re.I)
PECR = re.compile(r"^not confirmed corporate|^sole trader|^registered name matches|PECR", re.I)
# the live page judged the CAPTCHA (inspect.captcha_signals / browser kinds); a cached copy never overrules these
LIVE_SIG = ("form:", "page:", "node:", "inline:", "global:", "script:", "iframe:", "field:", "refused")


def _notes(row) -> dict:
    try:
        d = json.loads(row["form_notes"] or "{}")
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError, KeyError, IndexError):
        return {}


IN_FORM = re.compile(r"in the form|covers every|for this form|question|picture code|quiz|code to type", re.I)


def captcha_real(notes: dict, reason: str = "") -> bool:
    """True when the record shows a real person-check on OUR form: seen on the live page (any CAPTCHA signal the
    browser stored, its 'browser' kind), after Send, learned (Wix, prefilter's human checks), or found INSIDE the form
    by the static per-form check (a widget / token / question in the form, a plugin that covers every form). Ray's
    rule: the firm stays skipped. Only a label with none of these (an old page-wide label: a script or a 'captcha'
    word somewhere on the page) is worth one more look."""
    kinds = {str(k).lower() for k in (notes.get("captcha_kind") or [])}
    m = re.search(r"form has a CAPTCHA: ([^)]*)\)", reason or "")
    if m:
        kinds |= {k.strip().lower() for k in m.group(1).split(",")}
    if kinds & {"browser", "human check", "question"} or notes.get("human_check") or notes.get("captcha_refused"):
        return True
    if [s for s in (notes.get("captcha_signals") or []) if str(s).strip()]:
        return True                                  # only the browser stores captcha_signals (inspect.py)
    ev = " ".join(str(x) for x in (notes.get("captcha_evidence") or []))
    if IN_FORM.search(ev):
        return True
    if not notes and m is None:
        return True                                  # nothing recorded: can't tell - stays as it is
    return False


def bucket(row, looked: bool = False) -> tuple[str, str, str]:
    """-> (pool, reason, decision) for one parked firm. looked: refind / relook already gave it one more look."""
    status, channel = row["status"], (row["channel"] or "")
    reason = (row["reject_reason"] or "").strip()
    n = _notes(row)
    if status == "rejected":
        pool = "rejected"
        if reason == NO_CHANNEL:
            return pool, "no channel: no form seen (passed every other rule)", RECHECK
        if reason.startswith(NO_CHANNEL + " (form has a CAPTCHA"):
            if not n:
                return pool, "no channel: CAPTCHA (no notes kept: as recorded)", PARKED
            if captcha_real(n, reason):
                return pool, "no channel: real CAPTCHA / human check on the form", PARKED
            return pool, "no channel: CAPTCHA label without evidence on the form", RECHECK
        if reason.startswith(NO_CHANNEL + " (site says no sales"):
            return pool, "no channel: site says no sales approaches", PARKED
        if reason.startswith(NO_CHANNEL):
            return pool, "no channel: only a wrong-purpose form", PARKED
        if NETWORK.match(reason):
            return pool, "site didn't answer (network error)", OTHER_JOB
        if REFUSAL.match(reason):
            return pool, "site refused the bot (403 / challenge / bot check / robots.txt)", PARKED
        if reason.startswith("site unreachable"):
            return pool, "site broken (HTTP 4xx / 5xx home page)", PARKED
        if reason.endswith("retry later"):
            return pool, "retry later (our error / Companies House)", OTHER_JOB
        if PECR.search(reason):
            return pool, "PECR: not shown to be a corporate body", PARKED
        if RULE_REJECT.search(reason):
            return pool, "targeting rule: " + re.split(r"[(:]", reason)[0].strip()[:60], RULES
        if AREA.search(reason):
            return pool, "outside / unknown area", PARKED
        if reason.startswith(("looks inactive", "parked or for-sale")):
            return pool, "inactive company / dead site", PARKED
        return pool, "other: " + reason[:50], PARKED
    pool = f"verified/{channel or 'none'}"
    last = str(row["last_skip"] if "last_skip" in row.keys() and row["last_skip"] else "")
    if n.get("no_solicitation") or n.get("no_solicitation_site"):
        return pool, "site says no sales approaches", PARKED
    if (n.get("browser_blocked") or n.get("blocked")) and not n.get("transient"):
        return pool, "site refused the bot", PARKED
    fp = str(n.get("form_problem") or "")
    if fp:
        if re.search(r"email program|mailto|email app", fp, re.I):
            return pool, "form only opens an email app", PARKED
        return pool, "form broken on their side (30-day re-watch)", OTHER_JOB
    if n.get("captcha") or n.get("human_check"):
        if captcha_real(n):
            return pool, "real CAPTCHA / human check on the form", PARKED
        return pool, "CAPTCHA label without evidence on the form", RECHECK
    if n.get("mailto") or n.get("mailto_form"):
        return pool, "form only opens an email app", PARKED
    if any(n.get(k) for k in ("booking_form", "resident_repair_form", "tenant_form", "careers", "wrong_form",
                              "signup_form")) or n.get("form_kind") in ("valuation", "booking", "repair", "careers"):
        return pool, "only a booking / valuation / tenant / repair / careers form", PARKED
    if n.get("no_message_form"):
        return pool, "form has no box for a message", PARKED
    unf = n.get("unfillable_required")
    if unf and unf not in ([], "", "[]"):
        return pool, "a required box we can't fill honestly", PARKED
    if n.get("platform_widget"):
        return pool, "estate-agency platform widget (checker: email is better)", ROUTING
    if n.get("transient") or n.get("inspect_transient"):
        return pool, "site didn't load when the form was looked for", RECHECK
    lev = str(row["last_form_ev"] if "last_form_ev" in row.keys() and row["last_form_ev"] else "")
    if channel == "none" and lev == "form_failed":
        return pool, "tried: form failed after Send (forms lane / FORMS-SPEED)", OTHER_JOB
    if channel == "none" and re.search(r"Error|Timeout|too small", last):
        return pool, "tried: the bot couldn't fill it (" + ("box too small" if "too small" in last else
                                                            "fill error") + ")", OTHER_JOB
    if n.get("usable") in (True, 1, "true") and n.get("has_form", True):
        if channel == "email":
            return pool, "usable form, routed to email (big manager / Fixflo / Dwellant user)", ROUTING
        return pool, "usable form, held by the send gate: " + (last.replace("send_gate: ", "")[:50] or "?"), ROUTING
    if not n or not n.get("has_form", True) or str(n.get("reason") or "").startswith("no general enquiry form"):
        if looked:
            return pool, "no form seen (looked at again since)", PARKED
        return pool, "no form seen (refind / relook queue)", OTHER_JOB
    return pool, "other", PARKED


# ---------------------------------------------------------------------------------------------- hosted forms
def hosted_links(html: str, page_url: str) -> list[str]:
    """Links on one of the firm's own pages to its own hosted general form (forms/hosted.py)."""
    from .hosted import from_html
    return from_html(html, page_url)


# ---------------------------------------------------------------------------------------------- the cached pages
def _pages_of(ctx, row) -> list[tuple[str, str]]:
    """(url, kind) the checker's crawl read for this firm (its last verified / rejected event), else the usual ones."""
    urls: list[tuple[str, str]] = []
    try:
        r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND source='checker' AND type IN ('verified','rejected') "
                       "ORDER BY id DESC LIMIT 1", (row["id"],))
        d = json.loads(r["data"] or "{}") if r else {}
        pages = list(d.get("pages") or []) + list((d.get("form") or {}).get("pages") or [])
    except Exception:                                            # noqa: BLE001
        pages = []
    site = row["website"] or (f"https://{row['domain']}/" if row["domain"] else None)
    if site:
        urls.append((site, "home"))
    if row["form_url"]:
        urls.append((row["form_url"], "contact"))
    for u in pages:
        if isinstance(u, str) and u.startswith("http"):
            path = urlparse(u).path
            urls.append((u, "home" if path in ("", "/") else "contact"))
    if site:
        base = f"{urlparse(site).scheme}://{urlparse(site).netloc}"
        urls += [(base + p, "contact") for p in ("/contact-us", "/contact", "/get-in-touch")]
    seen, out = set(), []
    for u, k in urls:
        key = u.rstrip("/")
        if key not in seen:
            seen.add(key)
            out.append((u, k))
    return out[:8]


def cached_look(ctx, row) -> dict:
    """The CURRENT static detection on the fetcher's cached copies of the firm's pages - no web request.
    -> {pages, static_form, embed, hosted, captcha_unsupported}"""
    from leadbot.checker.site import Site, _parse, choose_form
    from leadbot.db import norm_domain
    from .captcha_audit import cached_html, recheck_html
    out = {"pages": 0, "static_form": None, "embed": None, "hosted": [], "captcha_unsupported": None}
    dom = row["domain"] or norm_domain(row["website"] or "") or ""
    site = Site(domain=dom, domains={dom} if dom else set())
    for url, kind in _pages_of(ctx, row):
        html, final = cached_html(ctx, url)
        if not html:
            continue
        out["pages"] += 1
        fd = norm_domain(final)
        if fd:
            site.domains.add(fd)
        try:
            _parse(site, final, html, kind)
        except Exception:                                        # noqa: BLE001 - one odd page never stops the look
            continue
        for h in hosted_links(html, final):
            if h not in out["hosted"]:
                out["hosted"].append(h)
        if row["form_url"] and url == row["form_url"]:
            try:
                res = recheck_html(html, final, dom)
                out["captcha_unsupported"] = not res.get("protected")
            except Exception:                                    # noqa: BLE001
                pass
    if out["pages"]:
        url, fl = choose_form(site)
        if url and fl.get("form_kind") == "general" and not fl.get("captcha") and not fl.get("no_solicitation"):
            out["static_form"] = url
        elif url and fl.get("unknown_js") and not fl.get("captcha"):
            out["embed"] = url
    return out


# ---------------------------------------------------------------------------------------------- pools
LAST_SKIP = ("SELECT json_extract(e.data,'$.reason') FROM events e WHERE e.firm_id=f.id AND e.type='form_skipped' "
             "ORDER BY e.id DESC LIMIT 1")
LAST_FORM_EV = ("SELECT e.type FROM events e WHERE e.firm_id=f.id AND e.type IN ('form_failed','form_skipped',"
                "'form_rerouted','form_given_up','form_refound','form_found_again') ORDER BY e.id DESC LIMIT 1")
POOL_SQL = (f"SELECT f.*, ({LAST_SKIP}) AS last_skip, ({LAST_FORM_EV}) AS last_form_ev, "
            "EXISTS(SELECT 1 FROM kv WHERE kv.key='relook1:'||f.id) OR EXISTS(SELECT 1 FROM kv WHERE kv.key='refind:'||f.id) "
            "AS looked FROM firms f WHERE f.status='rejected' OR (f.status='verified' AND COALESCE(f.channel,'') IN "
            "('email','none',''))")


def pools(db) -> list:
    return db.all(POOL_SQL)


def _held(ctx, row) -> str | None:
    """Why a firm never moves whatever its form: suppressed, Ray's email-only firms, already emailed, in Ray's history."""
    try:
        if ctx.db.is_suppressed("domain", row["domain"]):
            return "suppressed"
    except Exception:                                            # noqa: BLE001
        pass
    if row["status"] == "verified":
        try:
            from ..checker import big_managers as BM
            if BM.lane(ctx, row):
                return "Ray: email for big managers / Fixflo / Dwellant users"
        except Exception:                                        # noqa: BLE001 - can't tell: it stays where it is
            return "routing unknown"
        if ctx.db.one("SELECT 1 FROM messages m WHERE m.firm_id=? AND (m.channel='email' OR m.sent_at IS NOT NULL OR "
                      "m.status IN ('sent','queued','drafted','sending'))", (row["id"],)):
            return "already has a message"
    return None


def candidates(ctx, limit: int | None = None, follow_hosted: bool | None = None, skip_done: bool = True) -> list:
    """'recheck' firms not yet looked at (best score first), plus - with follow_hosted - no-form firms whose cached
    page links to their own hosted form. Each row gets ._why and ._hosted."""
    if follow_hosted is None:
        from .hosted import on
        follow_hosted = on(ctx)
    out = []
    rows = ctx.db.all(POOL_SQL + " ORDER BY f.score IS NULL, f.score DESC, f.id")
    t0 = time.monotonic()
    for r in rows:
        if limit is not None and len(out) >= limit:
            break
        if skip_done and ctx.db.kv_get(KEY + str(r["id"])):
            continue
        pool, reason, dec = bucket(r, bool(r["looked"]))
        hosted: list[str] = []
        if dec != RECHECK:
            if not (follow_hosted and reason.startswith("no form seen")):
                continue
            if time.monotonic() - t0 > HOSTED_SCAN_S:
                continue                     # the cached-page scan for hosted links is bounded (one run)
            hosted = cached_look(ctx, r)["hosted"]
            if not hosted:
                continue
        elif follow_hosted and reason.startswith("no channel: no form seen"):
            hosted = cached_look(ctx, r)["hosted"]
        if _held(ctx, r):
            continue
        out.append({"row": r, "why": reason, "hosted": hosted})
    return out


# ---------------------------------------------------------------------------------------------- settings
def settings(ctx) -> dict:
    out = dict(DEFAULTS)
    try:
        cfg = ctx.limits.get("forms", "parked_recheck", default=None)
    except Exception:                                            # noqa: BLE001
        cfg = None
    try:
        from collections.abc import Mapping
        if isinstance(cfg, Mapping):
            out.update({k: cfg[k] for k in cfg if k in DEFAULTS})
    except Exception:                                            # noqa: BLE001
        pass
    return out


def _flag(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "on", "1", "yes")


def enabled(ctx) -> bool:
    return _flag(settings(ctx).get("enabled"))


def done_today(ctx) -> int:
    return int(ctx.db.kv_get(DAY_KEY + ctx.now().date().isoformat(), "0") or 0)


def due(ctx) -> bool:
    """For the job: switched on, room today, and the checker has little waiting (the same browser budget)."""
    if not enabled(ctx) or getattr(ctx, "paused", False):
        return False
    cfg = settings(ctx)
    if done_today(ctx) >= int(cfg["per_day"]):
        return False
    try:
        from ..finder.pipeline import in_check
        return in_check(ctx) <= int(cfg["max_waiting"])
    except Exception:                                            # noqa: BLE001
        return False


# ---------------------------------------------------------------------------------------------- the look and the move
def _firm_for_look(row, hosted: list[str]) -> dict:
    """The firm as inspect_page reads it; a hosted form link becomes the page it starts on (its own home page and
    contact links are still tried after it, as for any stored form page)."""
    d = {k: row[k] for k in row.keys()}
    if hosted:
        d["form_url"] = hosted[0]
    return d


def _robots_ok(ctx, url: str) -> bool:
    try:
        return bool(ctx.fetcher.allowed(url))
    except Exception:                                            # noqa: BLE001 - can't read it: not looked at
        return False


def look_one(ctx, sess, cand: dict, deadline: float) -> dict:
    """One firm's look with today's finder (relook.look: the polite browser look, never raises)."""
    from .relook import look
    hosted = [h for h in cand.get("hosted") or [] if _robots_ok(ctx, h)]
    firm = _firm_for_look(cand["row"], hosted)
    notes = look(ctx, sess, firm, deadline)
    if hosted and notes.get("blocked") and not notes.get("transient") and \
            str(notes.get("form_url") or "").split("#")[0] == hosted[0]:
        # a refusal from the FORM HOST is not the firm's site refusing us: the firm is just not looked at that way
        notes = {"has_form": False, "reason": f"hosted form page refused ({notes.get('reason') or 'blocked'})"}
    if hosted:
        notes["hosted"] = hosted[0]
    return notes


HARMLESS_ELSEWHERE = re.compile(r"^(?:cookie banner lists|plugin settings mention)|nothing on this page uses it", re.I)


def no_check_anywhere(ctx, row, notes: dict) -> bool:
    """For a CAPTCHA label being cleared: the live look found no person-check on the form AND none anywhere on the
    page (a CAPTCHA that belongs to another form still runs on this site: stays skipped), and the cached copy of the
    form page shows none either."""
    if notes.get("captcha") or notes.get("human_check") or notes.get("captcha_kind"):
        return False
    if str(notes.get("captcha_type") or "none") != "none":
        return False
    if any(not HARMLESS_ELSEWHERE.search(str(x)) for x in notes.get("captcha_elsewhere") or []):
        return False
    try:
        look = cached_look(ctx, row)
    except Exception:                                            # noqa: BLE001 - can't tell: stays
        return False
    return look.get("captcha_unsupported") is not False


def judge(ctx, row, notes: dict, why: str = "") -> tuple[str, dict | None]:
    """relook.judge (a general enquiry form, no CAPTCHA, no human check, every rule the checker uses) - and for a
    CAPTCHA label being cleared, nothing on the page runs a person-check at all (no_check_anywhere)."""
    from .relook import judge as rj
    verdict, merged = rj(ctx, row, notes)
    if verdict == "form" and "CAPTCHA" in why and not no_check_anywhere(ctx, row, notes):
        return "captcha", None
    return verdict, merged


def move(ctx, row, merged: dict, why: str) -> bool:
    """verified email / none -> 'form' (relook.move_to_forms: never a firm with a message); rejected for 'no channel'
    -> 'found' (the checker runs every rule again). Event parked_moved with what the firm had before."""
    db = ctx.db
    if row["status"] == "verified":
        from .relook import move_to_forms
        ok = move_to_forms(ctx, row, {**merged, "parked_recheck": VERSION})
    else:
        cur = db.execute("UPDATE firms SET status='found', reject_reason=NULL, updated_at=datetime('now') WHERE id=? "
                         "AND status='rejected' AND reject_reason LIKE ?", (row["id"], NO_CHANNEL + "%"))
        ok = bool(cur.rowcount)
    if ok:
        db.log_event(EVENT_MOVED, row["id"], "forms", {
            "version": VERSION, "why": why[:90], "from_status": row["status"], "from_channel": row["channel"],
            "was_reason": row["reject_reason"], "form_url": str(merged.get("form_url") or "")[:200],
            "hosted": merged.get("hosted")})
    return ok


def run(ctx, *, apply: bool = True, limit: int | None = None, session_factory=None) -> dict:
    """One short batch. apply=False: look, store nothing (the read-only --sample)."""
    from . import browser as B
    cfg = settings(ctx)
    if apply and not enabled(ctx):
        return {}
    room = int(cfg["per_run"]) if limit is None else int(limit)
    if apply:
        room = min(room, int(cfg["per_day"]) - done_today(ctx))
    if room <= 0:
        return {}
    from .hosted import on as hosted_on
    cands = candidates(ctx, room, follow_hosted=hosted_on(ctx) if apply else True)
    if not cands:
        return {"looked": 0}
    budget = SAMPLE_BUDGET_S if not apply else float(cfg["budget_s"])
    deadline = time.monotonic() + budget
    out = {"looked": 0, "moved": 0, "verdicts": Counter(), "rows": []}
    make = session_factory or B.managed_session
    with make() as sess:
        for c in cands:
            if getattr(ctx, "paused", False) or deadline - time.monotonic() < 15:
                break
            row = c["row"]
            notes = look_one(ctx, sess, c, deadline)
            verdict, merged = judge(ctx, row, notes, c["why"])
            out["looked"] += 1
            out["verdicts"][verdict] += 1
            moved = False
            if apply:
                day = DAY_KEY + ctx.now().date().isoformat()
                ctx.db.kv_set(day, str(int(ctx.db.kv_get(day, "0") or 0) + 1))
                ctx.db.kv_set(KEY + str(row["id"]), f"{verdict} {ctx.now().date().isoformat()}")
                if verdict == "form" and merged:
                    moved = move(ctx, row, {**merged, "hosted": notes.get("hosted")}, c["why"])
                    out["moved"] += int(moved)
                ctx.db.log_event(EVENT_LOOK, row["id"], "forms", {
                    "version": VERSION, "why": c["why"][:90], "verdict": verdict, "moved": moved,
                    "hosted": notes.get("hosted"), "reason": str(notes.get("reason") or "")[:90],
                    "seen": list(notes.get("seen") or [])[:3]})
            out["rows"].append({"firm": row["id"], "site": row["domain"], "status": row["status"],
                                "channel": row["channel"], "why": c["why"], "verdict": verdict,
                                "form_url": (merged or {}).get("form_url"), "hosted": notes.get("hosted"),
                                "reason": str(notes.get("reason") or "")[:80], "seen": list(notes.get("seen") or [])[:2]})
    out["verdicts"] = dict(out["verdicts"])
    if apply and out["looked"]:
        ctx.db.log_event("parked_recheck_run", None, "forms", {k: v for k, v in out.items() if k != "rows"})
    return out


def undo(ctx, apply: bool = False) -> dict:
    """Firms this moved that nobody has contacted since go back where they were."""
    out = {"found": 0, "restored": 0, "kept": 0}
    for ev in ctx.db.all("SELECT firm_id, ts, data FROM events WHERE type=? ORDER BY id", (EVENT_MOVED,)):
        out["found"] += 1
        d = json.loads(ev["data"] or "{}")
        f = ctx.db.one("SELECT * FROM firms WHERE id=?", (ev["firm_id"],))
        if f is None or ctx.db.one("SELECT 1 FROM messages WHERE firm_id=? AND created_at >= ?", (ev["firm_id"], ev["ts"])):
            out["kept"] += 1
            continue
        if not apply:
            continue
        if d.get("from_status") == "rejected":
            cur = ctx.db.execute("UPDATE firms SET status='rejected', reject_reason=?, updated_at=datetime('now') "
                                 "WHERE id=? AND status IN ('found','checking','rejected','verified')",
                                 (d.get("was_reason"), ev["firm_id"]))
        else:
            from .relook import EVENT as RELOOK_EVENT
            r = ctx.db.one("SELECT data FROM events WHERE firm_id=? AND type=? ORDER BY id DESC LIMIT 1",
                           (ev["firm_id"], RELOOK_EVENT))
            was = json.loads(r["data"] or "{}") if r else {}
            cur = ctx.db.execute("UPDATE firms SET channel=?, form_url=?, form_notes=?, updated_at=datetime('now') "
                                 "WHERE id=? AND status='verified' AND channel='form'",
                                 (d.get("from_channel") or "email", was.get("was_form_url"),
                                  was.get("was_form_notes") or None, ev["firm_id"]))
        if cur.rowcount:
            ctx.db.log_event("parked_moved_undone", ev["firm_id"], "forms", {"version": d.get("version")})
            out["restored"] += 1
        else:
            out["kept"] += 1
    return out


# ---------------------------------------------------------------------------------------------- read-only report
def breakdown(rows) -> dict:
    """{pool: Counter((reason, decision))} and decision totals per pool."""
    by: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        pool, reason, dec = bucket(r, bool(r["looked"]))
        by[pool][(reason, dec)] += 1
    return by


def report(ctx, cache_scan: bool = True, examples: int = 8) -> str:
    rows = pools(ctx.db)
    by = breakdown(rows)
    cfg = settings(ctx)
    from .hosted import on as hosted_on
    lines = [f"PARKED FIRMS (forms/parked.py v{VERSION}; read-only, no web requests) - "
             f"switch forms.parked_recheck: {'ON' if _flag(cfg['enabled']) else 'OFF'}, forms.follow_hosted_forms "
             f"{'ON' if hosted_on(ctx) else 'OFF'}, {cfg['per_run']} a run, {cfg['per_day']} a day, "
             f"today {done_today(ctx)}"]
    tot = Counter()
    for pool in ("rejected", "verified/email", "verified/none"):
        c = by.get(pool) or Counter()
        decs = Counter()
        for (_, d), n in c.items():
            decs[d] += n
            tot[d] += n
        lines.append(f"\n{pool}: {sum(c.values())}  ->  " + " · ".join(f"{d} {decs[d]}" for d in
                                                                      (RECHECK, PARKED, ROUTING, RULES, OTHER_JOB) if decs[d]))
        for (reason, d), n in sorted(c.items(), key=lambda x: -x[1]):
            lines.append(f"  {n:5d}  [{d}] {reason}")
    lines.append("\nALL PARKED: " + " · ".join(f"{d} {tot[d]}" for d in (RECHECK, PARKED, ROUTING, RULES, OTHER_JOB)))
    if cache_scan:
        lines += ["", "CURRENT detection on the checker's cached pages (no web request; the browser confirms):"]
        cnt, ex = Counter(), defaultdict(list)
        t0, todo, done = time.monotonic(), 0, 0
        for r in rows:
            pool, reason, dec = bucket(r, bool(r["looked"]))
            nof = reason.startswith(("no form seen", "no channel: no form seen"))
            if dec != RECHECK and not nof:
                continue
            todo += 1
            if time.monotonic() - t0 > SCAN_BUDGET_S:
                continue                       # the diagnostics runner allows 600 s per command
            done += 1
            look = cached_look(ctx, r)
            held = _held(ctx, r)
            key = "recheck" if dec == RECHECK else "no-form (looked)"
            cnt[f"{key}: firms"] += 1
            if not look["pages"]:
                cnt[f"{key}: no cached page"] += 1
                continue
            if look["static_form"]:
                cnt[f"{key}: usable static form now"] += 1
                ex["static"].append(f"#{r['id']} {r['domain']} -> {look['static_form']}")
            if look["embed"]:
                cnt[f"{key}: form embed (browser decides)"] += 1
            if look["hosted"]:
                cnt[f"{key}: link to its own hosted form"] += 1
                ex["hosted"].append(f"#{r['id']} {r['domain']} -> {look['hosted'][0]}")
            if "without evidence" in reason and look["captcha_unsupported"]:
                cnt[f"{key}: CAPTCHA label the cached page doesn't support"] += 1
                ex["captcha"].append(f"#{r['id']} {r['domain']} ({r['status']}/{r['channel']})")
            if held:
                cnt[f"{key}: held whatever its form ({held[:40]})"] += 1
        if done < todo:
            lines.append(f"  (time limit: {done} of {todo} firms scanned)")
        for k in sorted(cnt):
            lines.append(f"  {cnt[k]:5d}  {k}")
        for k, xs in ex.items():
            lines.append(f"  e.g. {k}: " + " | ".join(xs[:examples]))
    looked = ctx.db.scalar(f"SELECT COUNT(*) FROM kv WHERE key LIKE '{KEY}%'", default=0) or 0
    moved = ctx.db.all(f"SELECT json_extract(e.data,'$.from_status') s, COUNT(*) n FROM events e WHERE e.type="
                       f"'{EVENT_MOVED}' GROUP BY s")
    verdicts = ctx.db.all(f"SELECT json_extract(data,'$.verdict') v, COUNT(*) n FROM events WHERE type='{EVENT_LOOK}' "
                          "GROUP BY v ORDER BY n DESC")
    lines.append(f"\nLooked at so far: {looked}" + (" -> " + " · ".join(f"{r['v']} {r['n']}" for r in verdicts)
                                                     if verdicts else "") +
                 (" · moved: " + " · ".join(f"{r['s']} {r['n']}" for r in moved) if moved else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None, ctx=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.forms.parked", description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", action="store_true", help="read-only buckets + cached-page detection (no web)")
    ap.add_argument("--no-cache-scan", action="store_true", help="with --report: buckets only")
    ap.add_argument("--sample", type=int, default=0, help="read-only browser look at N recheck firms (max 30)")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--apply", action="store_true", help="with --undo: do it")
    a = ap.parse_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    if a.undo:
        print(json.dumps(undo(ctx, apply=a.apply)))
        return 0
    if a.sample:
        res = run(ctx, apply=False, limit=min(max(a.sample, 1), 30))
        v = Counter((res or {}).get("verdicts") or {})
        print(f"Read-only browser look at {res.get('looked', 0)} parked 'recheck' firms (nothing stored): would move "
              f"{v.get('form', 0)}; " + " · ".join(f"{k} {n}" for k, n in v.most_common() if k != "form"))
        for r in (res or {}).get("rows") or []:
            print(json.dumps(r, default=str))
        return 0
    if not a.report:
        ap.error("give --report, --sample N or --undo")
    print(report(ctx, cache_scan=not a.no_cache_scan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
