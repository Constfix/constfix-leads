"""Entry point: python -m leadbot.main [run|once <job>|import|selftest]

One process: Telegram thread + a job loop that ticks every 30 seconds. Every job checks ctx.paused,
so /pause stops everything within a minute.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta

from .context import build_context
from .importer import import_forms_rotation, import_seed

log = logging.getLogger("leadbot")
TICK_SECONDS = 30


def _in_window(ctx) -> bool:
    """The email send window (send_window: Mon-Fri 08:00-17:30)."""
    now = ctx.now()
    days = ctx.limits.get("send_window", "days")
    start = ctx.limits.get("send_window", "start")
    end = ctx.limits.get("send_window", "end")
    return now.weekday() in days and start <= now.strftime("%H:%M") <= end


def _in_email_window(ctx) -> bool:
    """Cold email (job 'send', 'prospects'): email.cold_window, Mon-Fri 08:00-12:00 since Ray's 16 Dec 03:14 message;
    else send_window. The sender checks it again before every email."""
    from .outreach_mail.common import in_window
    return in_window(ctx)


def _in_forms_window(ctx) -> bool:
    """The forms lane's own window (forms.window: 24/7 since Ray's 15 Dec 17:40 message; else send_window).
    submit_due_forms checks it again (plus bank holidays, pause) before every form."""
    from .forms.submit import forms_window
    win, now = forms_window(ctx), ctx.now()
    return now.weekday() in tuple(win.get("days", (0, 1, 2, 3, 4))) and \
        win.get("start", "08:00") <= now.strftime("%H:%M") < win.get("end", "17:30")


EMAIL_JOBS = ("send", "prospects")          # cold email jobs ('Pause cold emails' in the app's Settings)


class Job:
    def __init__(self, name, fn, every: timedelta | None = None, at: str | None = None, weekday: int | None = None,
                 when=None, pausable: bool = True, lane: str = "main", urgent=None, urgent_every: timedelta | None = None):
        self.name, self.fn, self.every, self.at, self.weekday = name, fn, every, at, weekday
        self.urgent = urgent              # (ctx) -> bool: run again after only `urgent_every` (e.g. checker short)
        self.urgent_every = urgent_every
        self.lane = lane            # main | work | forms: each lane runs in its own thread
        self.when = when            # extra condition (ctx) -> bool
        self.pausable = pausable
        self.failures = 0

    def due(self, ctx) -> bool:
        if self.pausable and ctx.paused:
            return False
        if self.name in EMAIL_JOBS and getattr(ctx, "emails_paused", False):   # IMP5: Settings -> Pause cold emails
            return False
        if self.when and not self.when(ctx):
            return False
        now = ctx.now()
        key = f"job_last:{self.name}"
        last = ctx.db.kv_get(key)
        if self.every:
            if not last:
                return True
            age = now - datetime.fromisoformat(last)
            if age >= self.every:
                return True
            if self.urgent and self.urgent_every and age >= self.urgent_every:
                try:
                    return bool(self.urgent(ctx))
                except Exception:
                    return False
            return False
        # daily/weekly at a time
        if self.weekday is not None and now.weekday() != self.weekday:
            return False
        if now.strftime("%H:%M") < self.at:
            return False
        return not last or datetime.fromisoformat(last).date() < now.date()

    def run(self, ctx) -> None:
        ctx.db.kv_set(f"job_last:{self.name}", ctx.now().isoformat())
        try:
            self.fn(ctx)
            self.failures = 0
        except Exception as e:
            self.failures += 1
            # the frames nearest the error (limit=3 used to log the OUTERMOST three: the job runner, not the cause)
            log.error("job %s failed: %s\n%s", self.name, type(e).__name__, traceback.format_exc(limit=-8))
            info = failure_info(e)
            ctx.db.log_event("job_failed", data={"job": self.name, **info})
            if self.failures == 3:
                at = f" at {info['where']}" if info.get("where") else ""
                ctx.notifier.alert(f"The '{self.name}' job has failed 3 times in a row ({type(e).__name__}{at}). "
                                   f"I'll keep retrying.", kind="problem")


_SECRET = re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|token|secret|password|passwd|pwd|authorization|bearer|"
                     r"cookie|session)\b(\s*[=:]\s*|\s+)['\"]?[^\s'\",;)]+")
_LONG = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,}\b|[A-Za-z0-9+/_=-]{32,}")      # bot tokens, keys, long blobs


def redact(text: str) -> str:
    """No secrets in events: key=value style secrets and long token-like strings become '…'."""
    t = _SECRET.sub(lambda m: f"{m.group(1)}=…", str(text or ""))
    return _LONG.sub("…", t)


def failure_info(e: BaseException) -> dict:
    """What a job_failed event records (BUG 16 Dec: 'KeyError' alone was undiagnosable): the exception type, its
    message (redacted, <=200), where it happened in OUR code (file:line function + that code line) and, when the
    innermost frame is in a library, that frame too. Never variable values, request bodies or settings."""
    tb = traceback.extract_tb(e.__traceback__) if e.__traceback__ else []
    ours = [f for f in tb if "/leadbot/" in f.filename.replace("\\", "/")]

    def at(f) -> str:
        return f"{f.filename.replace(chr(92), '/').split('/leadbot/')[-1]}:{f.lineno} {f.name}"
    out = {"error": type(e).__name__, "message": redact(str(e))[:200]}
    if ours:
        out["where"] = at(ours[-1])
        out["line"] = redact((ours[-1].line or "").strip())[:160]
    if tb and (not ours or tb[-1] is not ours[-1]):
        out["innermost"] = f"{tb[-1].filename.replace(chr(92), '/').split('/')[-1]}:{tb[-1].lineno} {tb[-1].name}"
    return out


# ---------------- job functions ----------------
DISCOVERY_EVERY = timedelta(minutes=20)
TOPUP_EVERY = timedelta(minutes=2)       # checker running short: discovery again 2 min after the last one started


def _checker_short(ctx) -> bool:
    from .finder.pipeline import topup_need
    return topup_need(ctx) > 0


def _bulk_load_urgent(ctx) -> bool:
    from .finder.ch_bulk import load_urgent
    return _checker_short(ctx) and load_urgent(ctx)


def job_discovery(ctx):
    """Every 20 minutes a regular run (all sources). In between, while the checker queue is short in the day
    (under finder.topup_queue, 300), a top-up run every couple of minutes: free sources only (bulk file, Companies
    House, OpenStreetMap, directories; each keeps its own per-run and daily limits), so paid spend doesn't grow."""
    from .finder import run_discovery
    from .finder.pipeline import topup_need
    need = topup_need(ctx)
    now = ctx.now()
    full_at = ctx.db.kv_get("discovery_full_at")
    regular = not full_at or now - datetime.fromisoformat(full_at) >= DISCOVERY_EVERY
    if regular:
        ctx.db.kv_set("discovery_full_at", now.isoformat())
    # the finder's pipeline controller decides how many (0 = rest)
    run_discovery(ctx, max_new=max(150, need), topup=need > 0, free_only=not regular)


def job_supply(ctx):
    """Every 15 min: form supply vs today's 500, forecast to midnight, and fixes within Ray's rules (leadbot.supply)."""
    from .supply import run
    run(ctx)


def job_new_companies(ctx):
    """Companies House: our SIC codes incorporated in the last 3 days, our postcode areas -> the bulk queue (free).
    ENH1: while the register file is used up, once per snapshot the last 3 weeks too (finder/gap.py)."""
    from .finder.new_companies import run
    run(ctx)
    try:
        from .finder.gap import backfill
        res = backfill(ctx)
        if res:
            log.info("gap backfill: %s new companies queued from %s SIC codes", res["queued"], res["codes"])
    except Exception:
        log.exception("gap backfill failed")


def job_new_blocks(ctx):
    """Weekly (IMP6): residents' block companies set up in the last 14 days -> their managing agent gets a 'new block'
    boost and goes to the front of the agent queue (finder/new_blocks.py; Companies House, free). ENH1: checked daily,
    runs daily while the register file is used up, weekly otherwise (finder/gap.py)."""
    from .finder.gap import new_blocks_due
    if not new_blocks_due(ctx):
        return
    from .finder.new_blocks import run
    run(ctx)


def job_awards(ctx):
    """Contract award notices (Contracts Finder / Find a Tender): repairs contract winners -> firms; daily."""
    from .finder import awards, guess
    awards.run(ctx)
    guess.prune_cache(ctx.db)              # website-finder DNS cache: drop rows older than 30 days


def job_bulk_load(ctx):
    from .finder.ch_bulk import load_job
    load_job(ctx)                          # monthly Companies House file, <= 240 s per run, carries on next run


def job_recheck(ctx):
    from .checker.check import requeue_retryable
    requeue_retryable(ctx)
    try:                                    # BLOCKB R8: firms verified on the SIC code alone, checked once more
        from .checker.records import requeue_sic_only
        requeue_sic_only(ctx)
    except Exception as e:                  # noqa: BLE001 - never stops the other re-checks
        log.warning("sic-only re-check: %s", e)
    try:                                    # REVIEW1 S1-r: one-off, cached pages only (no web request), until done
        from .checker.recheck import no_sales_from_cache
        no_sales_from_cache(ctx)
    except Exception as e:                  # noqa: BLE001
        log.warning("no-sales cache sweep: %s", e)
    try:                                    # BLOCKB R3 round 4: 'no sales approaches' / blocks-bots sites -> 'none'
        from .checker.recheck import sweep_no_contact
        sweep_no_contact(ctx)
    except Exception as e:                  # noqa: BLE001
        log.warning("no-contact sweep: %s", e)
    from .finder.second_chance import second_chance
    second_chance(ctx)
    from .checker.recheck import hourly     # CAPTCHA form leads off the form queue; bad facts re-picked
    hourly(ctx)


CHECK_WORKERS = 4          # firms checked side by side: different sites, so each stays polite (3 s per host)


def job_check(ctx, workers: int = CHECK_WORKERS):
    """Up to 30 found firms, best first, `workers` at a time. Each firm is its own site and its own DB rows;
    the fetcher's per-host delay keeps every site at one request per 3 s."""
    from concurrent.futures import ThreadPoolExecutor
    from .checker import check_firm
    rows = ctx.db.all("SELECT id FROM firms WHERE status='found' ORDER BY CASE WHEN source='forms_used' THEN 0.9 "
                      "ELSE COALESCE(score, 0) END DESC, id LIMIT 30")

    from . import ch_rate

    def one(fid: int) -> None:
        if ctx.paused or ch_rate.LIMITER.backing_off():   # STARTUP1: Companies House said 429 - wait it out
            return
        try:
            check_firm(ctx, fid)
        except Exception as e:          # check_firm already records errors; never let one firm stop the batch
            log.error("check %s failed: %s", fid, type(e).__name__)

    if workers <= 1:
        for r in rows:
            one(r["id"])
        return
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="check") as pool:
        list(pool.map(one, [r["id"] for r in rows]))


def job_send(ctx):
    from .outreach_mail import send_due
    send_due(ctx)


def job_big_managers(ctx):
    """IMP4 (Ray 16 Dec 03:12 / 03:34): verified form-lane firms managing 20+ blocks, and Fixflo / Dwellant users,
    move to the email lane."""
    from .checker.big_managers import sweep
    try:                     # ENH2 16 Dec: once - firms parked on closed routes get today's route (checker/recover.py)
        from .checker.recover import auto_once
        auto_once(ctx)
    except Exception as e:   # noqa: BLE001 - never stops the sweep
        log.warning("park_recover failed: %s", type(e).__name__)
    try:                     # lead 16 Dec (one-off): name-only links of 3+ block agents get one strict re-check
        from .finder.agent_relink import recheck_by_company_search, recheck_name_links
        recheck_name_links(ctx)
        recheck_by_company_search(ctx)   # then one Companies House search for the ones still not proved
    except Exception as e:   # noqa: BLE001 - never stops the sweep
        log.warning("link re-check failed: %s", type(e).__name__)
    res = sweep(ctx)
    if res.get("moved"):
        log.info("email lane: %s moved (%s Fixflo / Dwellant users; %s without an address)", res["moved"],
                 res.get("portal_moved", 0), res["no_address"])


def job_prospects(ctx):
    if ctx.db.kv_get("prospects_ok") == "1" and ctx.db.kv_get("prospects_done") != "1":
        from .outreach_mail import send_prospect_batch
        send_prospect_batch(ctx)


FORMS_PER_RUN = 25      # SPEED1: forms per run of one worker (was 10: the lane then idled a 30 s tick every 10 forms)


def job_forms(ctx, worker: int = 0):
    if ctx.forms_paused:
        return
    from .forms import submit_due_forms
    submit_due_forms(ctx, max_n=FORMS_PER_RUN, worker=worker)   # own lane per worker; pacing inside


def _forms_worker_job(worker: int):
    def job(ctx):
        return job_forms(ctx, worker=worker)
    job.__name__ = f"job_forms_w{worker}"
    return job


def _forms_worker_on(worker: int):
    """An extra worker's job runs only inside the forms window AND while 'Forms side by side' (forms.workers, Ray's
    Settings) includes it - so a change in the app applies within a minute, without a restart."""
    def when(ctx) -> bool:
        from .forms.submit import forms_workers
        return worker < forms_workers(ctx) and _in_forms_window(ctx)
    when.__name__ = f"_forms_worker_on_{worker}"
    return when


def forms_worker_lanes(ctx=None) -> list[str]:
    """Lanes for forms workers 2..MAX_WORKERS (worker 1 is the 'forms' lane). SPEED1: all of them exist from the start;
    those above forms.workers stay idle (their job is not due) until the setting includes them."""
    if ctx is None:
        return []
    from .forms.submit import MAX_WORKERS
    return [f"forms{i + 1}" for i in range(1, MAX_WORKERS)]


def job_replies(ctx):
    from .outreach_mail import poll_replies
    poll_replies(ctx)


def job_placement(ctx):
    from .outreach_mail import run_placement_tests
    res = run_placement_tests(ctx)
    if res.get("checked") and ctx.db.kv_get("placement_report_pending") == "1":
        ctx.db.kv_set("placement_report_pending", "0")
        ctx.notifier.send(f"Spam check: {res.get('inbox', 0)} in inbox, {res.get('spam', 0)} in spam, "
                          f"{res.get('missing', 0)} missing.", kind="report")


def _placement_hours(ctx) -> bool:
    if ctx.db.kv_get("placement_force") == "1" or ctx.db.scalar(
            "SELECT COUNT(*) FROM placement_tests WHERE checked_at IS NULL", (), 0):
        return True
    now = ctx.now()
    return now.weekday() in ctx.limits.get("send_window", "days") and "07:30" <= now.strftime("%H:%M") <= "18:00"


def job_tenders(ctx):
    from .finder import run_tenders
    run_tenders(ctx)


def job_health(ctx):
    from .outreach_mail import health_check
    summary = health_check(ctx)
    ctx.db.kv_set("last_health", __import__("json").dumps(summary, default=str))


def job_variants(ctx):
    from .variant_review import job
    job(ctx)


def job_report(ctx):
    import json
    from .report import daily_report
    health = json.loads(ctx.db.kv_get("last_health") or "{}")
    caps = None
    try:
        from .outreach_mail import daily_caps
        caps = daily_caps(ctx)
    except Exception:
        pass
    ctx.notifier.send(daily_report(ctx, health, caps), kind="report")


def job_morning_digest(ctx):
    """DAILY1 17 Dec: Ray's morning digest of yesterday + his open decisions, at 09:00 Tbilisi (limits morning_digest)."""
    from .morning import run
    run(ctx)


def _morning_due(ctx) -> bool:
    from .morning import due
    return due(ctx)


def job_brain(ctx):
    from .brain import weekly
    ctx.notifier.send(weekly(ctx), kind="report")


def job_trial(ctx):
    from .brain import source_trial_report
    first = ctx.db.kv_get("first_run_on")
    if first and (ctx.now().date() - datetime.fromisoformat(first).date()).days >= 28:
        last = ctx.db.kv_get("trial_report_on")
        if not last or (ctx.now().date() - datetime.fromisoformat(last).date()).days >= 28:
            ctx.notifier.send(source_trial_report(ctx), kind="report")
            ctx.db.kv_set("trial_report_on", ctx.now().date().isoformat())


def job_doc_expiry(ctx):
    from .portals import expiry_watch
    expiry_watch(ctx)


def job_portals(ctx):
    from .portals import run_monthly
    run_monthly(ctx)


def job_registrations_find(ctx):
    from .registrations.discover import run
    run(ctx, limit=40)


def job_registrations_networks(ctx):
    """Agent 5: contractor networks / marketplaces / main contractors' supply chains -> registrations table."""
    from .registrations.networks import run
    run(ctx)


def job_portal_users(ctx):
    """Agent 5 (Ray, 16 Dec 00:15): agents that use the Fixflo repair portal -> finder, tagged (forms queue first)."""
    from .finder.portal_users import run
    run(ctx)


def job_ctlog(ctx):
    """Agent 10 (idea #3): new letting / block-management websites from Certificate Transparency (crt.sh), one
    keyword per run, handed to the finder in batches (source 'ctlog')."""
    from .finder.ctlog import run
    run(ctx)


def job_rewatch(ctx):
    """Agent 10 (idea #7): firms set aside 60+ days ago for a CAPTCHA or no contact form get one cheap look; a plain
    form now -> back to the checker (and out of Ray's CAPTCHA queue). At most 300 a day."""
    from .finder.rewatch import run
    run(ctx)


def job_refind(ctx):
    """FIND1 16 Dec: verified firms the forms lane parked on 'none' because it saw no form (or the site was too slow)
    get ONE more look with the improved form finder; a usable general form -> back on the form route. CAPTCHA,
    refused, broken and wrong-purpose forms never (leadbot/forms/refind.py; limits forms.refind, 40 a day)."""
    from .forms.refind import run
    run(ctx)


def job_potential(ctx):
    """IMP2d (Ray 16 Dec 02:58: 'it's about the lead'): score verified firms that have no job-potential score yet,
    from their last check evidence and the page cache (no web requests)."""
    from .checker.potential import backfill
    res = backfill(ctx)
    if res.get("scored"):
        log.info("job potential: %s leads scored", res["scored"])


def job_activity_sweep(ctx):
    """Agent 6 (Ray 16 Dec 02:18): the still-alive check over verified firms nobody has contacted yet, one batch per
    run, once per checker.activity.ACTIVITY_VERSION (dead / forgotten companies out, stale ones ranked lower)."""
    from .checker.activity import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("activity sweep: %s looked at, %s dropped, %s ranked lower", res["looked"], res["dropped"],
                 res["ranked_low"])


def job_claude_search(ctx):
    """LEAD3: the Claude web-search finder (finder/claude_search.py): a few paced runs; limits finder.claude_search
    (switch, monthly cap, pilot gate)."""
    from .finder import claude_search
    res = claude_search.tick(ctx)
    if res and res.get("runs"):
        log.info("claude search (%s): %s runs, %s new firms, $%.3f", res["stage"], res["runs"], res["added"],
                 res["cost"])


def job_brave_names(ctx):
    """LEAD3 (Brave's terms: results are transient pointers): firms found by web search get their names from
    Companies House or their own site once, never a result's title (finder/brave.py rename_sweep; no web request)."""
    from .finder.brave import rename_sweep
    res = rename_sweep(ctx, apply=True)
    if res and res.get("renamed"):
        log.info("brave names: %s renamed (%s)", res["renamed"], res["by"])


def job_wrong_site_sweep(ctx):
    """LEAD3 (R2 round 3, R6 / R7): firms whose guessed website is another business at the same registered office or
    a hosting staging copy are rejected, once per rules version, no web request (finder/wrong_site.py)."""
    from .finder.wrong_site import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("rejected"):
        log.info("wrong-site sweep: %s rejected (R6 %s, R7 %s)", res["rejected"], res["R6"], res["R7"])


def job_pecr_name_sweep(ctx):
    """ENH1 (16 Dec): the 7 days of 'not confirmed corporate (PECR)' rejects before this release, once per firm, in
    batches: the 'name+domain+postcode' proof runs first (dry run) and only the firms it passes go back to the
    checker for a full re-check (checker/namepostcode.py)."""
    from .checker.namepostcode import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("PECR name+domain+postcode sweep: %s looked at, %s pass, %s back to the checker", res["looked"],
                 res["passed"], res["requeued"])


def job_landlord_sweep(ctx):
    """ENH1 (Ray 16 Dec 03:00 'its about lead'): the 7 days of 'no target segment fit' rejects and 'property sourcing'
    drops before this release that are now landlord companies / home managers go back to the checker; verified
    finance-only firms nobody has contacted are taken out (checker/landlords.py, once per firm)."""
    from .checker.landlords import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("landlord sweep: %s looked at, %s now target types (%s back to the checker), %s finance-only out",
                 res["looked"], res["leads"], res["requeued"], res["finance_out"])


def job_finance_legal_sweep(ctx):
    """ENH1: the 9 days of 'mortgage broker / conveyancer' rejects before this release that are really property firms
    (surveyors, estate / letting agents) go back to the checker, once per firm (checker/finance_legal.py)."""
    from .checker.finance_legal import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("mortgage/conveyancer re-judge: %s looked at, %s property firms back to the checker", res["looked"],
                 res["requeued"])


def job_rejudge(ctx):
    """BUG1 (coordinator 16 Dec): verified firms nobody has contacted, judged once with the CURRENT fit rules (not a
    property business, works abroad, finance-only, the second look at the mortgage / sourcing drops) - a clear reject
    is taken out (rejected + reason, reversible: checker/rejudge.py --undo). Switch + pace: limits checker.rejudge
    {on, per_hour} (off by default: read the dry-run report first)."""
    from .checker.rejudge import run
    res = run(ctx)
    if res and res.get("looked"):
        log.info("re-judge: %s verified firms looked at, %s dropped %s, %s without pages", res["looked"],
                 res["dropped"], res["rules"], res["no_site"])


def job_team_page(ctx):
    """ENH2 (16 Dec): email-lane firms with only general inboxes - a named person's address their own team page
    publishes (checker/team_page.py). Switch: limits checker.team_page.on (off by default) / app Settings."""
    from .checker.team_page import run
    res = run(ctx)
    if res and res.get("looked"):
        log.info("team pages: %s firms looked at, %s with a named address, %s stored", res["looked"],
                 res["firms_found"], res["stored"])


def job_proof_rejudge(ctx):
    """BUG1 (coordinator 16 Dec): the daily cap counts ACCEPTED forms, so the last days' stored proof levels are judged
    again with today's rules on their stored evidence (refused-only thank-yous, FormSubmit with no thank-you):
    accepted -> not sure, the old level kept (forms/proof_rejudge.py; undo there). Switch: limits forms.proof_rejudge."""
    from .forms.proof_rejudge import apply
    res = apply(ctx)
    if res and res.get("changed"):
        log.info("proof re-judge: %s stored proofs changed %s (today's accepted count -%s)", res["changed"],
                 res["by_rule"], res["today_accepted_less"])


def job_umbrella_sweep(ctx):
    """ENH1: verified firms nobody has contacted that are membership / umbrella bodies, directories or redress schemes
    are taken out, once per firm (checker/umbrella.py; reversible with its --undo)."""
    from .checker.umbrella import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("umbrella re-check: %s verified firms looked at, %s taken out", res["looked"], res["out"])


def job_email_relook(ctx):
    """SUPPLY1 (Ray 16 Dec 13:52 'make it much faster'): verified email-lane firms judged before the form-finder fixes
    are looked at once more with today's finder; a real general enquiry form with no CAPTCHA moves them to the forms
    lane (forms/relook.py: once per firm, daily cap, only while the checker has little waiting)."""
    from .forms.relook import run
    res = run(ctx)
    if res and res.get("looked"):
        log.info("email-lane re-look: %s firms looked at, %s moved to forms (%s)", res["looked"], res["moved"],
                 res.get("verdicts"))


def _email_relook_due(ctx) -> bool:
    from .forms.relook import due
    return due(ctx)


def job_parked_recheck(ctx):
    """SUPPLY-RECHECK (17 Dec): parked firms whose record says detection may have been wrong (rejected only for 'no
    channel' with no form seen, CAPTCHA labels with no evidence on the form, sites that didn't load) get ONE more
    look with today's finder; a usable general enquiry form with no person-check anywhere moves them into the forms
    pool (forms/parked.py; limits forms.parked_recheck, OFF until Ray says yes)."""
    from .forms.parked import run
    res = run(ctx)
    if res and res.get("looked"):
        log.info("parked re-check: %s firms looked at, %s moved (%s)", res["looked"], res.get("moved"),
                 res.get("verdicts"))


def _parked_recheck_due(ctx) -> bool:
    from .forms.parked import due
    return due(ctx)


def job_area_sweep(ctx):
    """ENH1: the 9 days of 'area unknown' / 'outside area' rejects before this release that the area check now places
    in London + about an hour go back to the checker, once per firm (checker/area.py)."""
    from .checker.area import sweep
    res = sweep(ctx, apply=True)
    if res and res.get("looked"):
        log.info("area re-check: %s looked at, %s now in area, %s back to the checker", res["looked"], res["in_area"],
                 res["requeued"])


def job_ico(ctx):
    """Agent 6 (idea #8): ICO register of fee payers -> companies with a property name in our areas -> finder.
    The register is downloaded at most once a day (only when the ICO's file changed); lookups every run."""
    from .finder.ico import run
    run(ctx)


def job_rsh(ctx):
    """IMP6 (16 Dec): Regulator of Social Housing list of registered providers -> providers registered in our area
    -> finder. The list is fetched at most every 28 days (only when it changed); lookups every run (tunables
    finder.rsh, on since 16 Dec after the read-only measure)."""
    from .finder.rsh import run
    run(ctx)


def job_safeagent(ctx):
    """IMP6 (16 Dec): SafeAgent member agents (store-locator JSON, polite fetcher; a refusal stops it 30 days) ->
    finder. Off until the probe (robots + terms) has been read: tunables finder.safeagent."""
    from .finder.safeagent import run
    run(ctx)


def job_rmc_self(ctx):
    """BLOCK1 (Ray 16 Dec 11:34 'block directors are also good leads'): self-managed residents' block companies (RMC /
    RTM, Companies House, our area) -> their OWN website (proved) -> the checker. One bounded scan step and bounded
    lookups a run (tunables finder.rmc_self: switch + daily cap); blocks run by an agent go to the agent path."""
    from .finder.rmc_self import run
    run(ctx)


def _rsh_urgent(ctx) -> bool:
    """Every 2 h instead of 12 while the list was never loaded or providers are still waiting for a lookup (the
    first month's ~1,345 rows drain in about a day; each run keeps its own 6-minute and Companies House budgets)."""
    from .finder.rsh import pending
    return pending(ctx)


def _safeagent_urgent(ctx) -> bool:
    """SOURCE1: every 30 min instead of 6 h while SafeAgent is on and its sweep / lookups are not finished."""
    from .finder.safeagent import pending
    return pending(ctx)


def _ico_urgent(ctx) -> bool:
    """SOURCE1: every 2 h instead of 6 while ICO register rows still wait for a lookup."""
    from .finder.ico import pending
    return pending(ctx)


def job_member_search(ctx):
    """SOURCE1 (16 Dec): member-search registers (Property Redress Scheme, client money protection schemes) -> member
    agents in London + ~1 h -> finder. Each register is off until a person has read its terms + the read-only probe
    and set tunables finder.member_search.<register> (enabled + the search call)."""
    from .finder.member_search import run
    run(ctx)


def _member_search_urgent(ctx) -> bool:
    """Every 30 min instead of 6 h while a switched-on register has places left to search or members waiting for a
    website lookup (a first sweep of ~190 places at 30 searches a run then takes hours, not days)."""
    from .finder.member_search import pending
    return pending(ctx)


def job_licensing(ctx):
    """SOURCE1 (16 Dec): council licence registers (HMO / selective) -> company licence holders / managers ->
    Companies House (active corporate, registered in our area) -> finder. Off until a person lists a council's file
    after reading its terms: tunables finder.licensing {enabled, files}."""
    from .finder.licensing import run
    run(ctx)


def _licensing_urgent(ctx) -> bool:
    from .finder.licensing import pending
    return pending(ctx)


def job_rates(ctx):
    """B4 (16 Dec): council business-rates lists -> company ratepayers with property names, rated in our area ->
    Companies House (active corporate) -> finder with the rated office postcode as proof -> checker. Reads only the
    files listed in limits finder.rates.files of the councils cleared for re-use (rates.CLEARED: Brent, Sutton,
    Hounslow - Open Government Licence v3.0, attribution stored with each firm)."""
    from .finder.rates import run
    run(ctx)


def _rates_urgent(ctx) -> bool:
    from .finder.rates import pending
    return pending(ctx)


def job_charities(ctx):
    """BLOCKB (16 Dec): Charity Commission register extract -> housing charities that are bodies corporate (CIOs,
    charitable companies) in our area with a website -> the checker. OFF until the lead has read the read-only
    measure: tunables finder.charities.enabled."""
    from .finder.charities import run
    run(ctx)


def _charities_urgent(ctx) -> bool:
    from .finder.charities import pending
    return pending(ctx)


def job_coops(ctx):
    """BLOCKB (16 Dec): Co-operatives UK open data (ODC-by) -> housing co-ops that are bodies corporate (registered
    societies, companies) in our area with a website -> the checker. OFF until the lead has read the read-only
    measure: tunables finder.coops.enabled."""
    from .finder.coops import run
    run(ctx)


def _coops_urgent(ctx) -> bool:
    from .finder.coops import pending
    return pending(ctx)


def job_cqc(ctx):
    """BLOCKB task 14: CQC care directory (OGL, 'uses CQC information') -> independent care-home operators (companies,
    1-9 homes, our area, own website) -> the checker. OFF until the lead has read the read-only measure and Ray has
    decided: tunables finder.cqc.enabled."""
    from .finder.cqc import run
    run(ctx)


def job_claude_sites(ctx):
    """BLOCKB (lead 16 Dec): Claude web-search website finder for register rows with no site. OFF until Ray's cap
    (limits finder.claude_sites.monthly_cap_usd, 0 = off) is set; paced per hour; its own spend line."""
    from .finder.claude_sites import run
    run(ctx)


def _claude_sites_on(ctx) -> bool:
    try:
        from .finder.claude_sites import enabled
        return enabled(ctx)
    except Exception:          # noqa: BLE001
        return False


def _cqc_urgent(ctx) -> bool:
    from .finder.cqc import pending
    return pending(ctx)


def job_schools(ctx):
    """SOURCES 17 Dec: DfE schools register (via planning.data.gov.uk, OGL) -> independent schools (+ academies on a
    second switch) within ~an hour of London, their own website -> the checker. OFF until Ray says yes:
    config/limits.yaml finder.schools.enabled."""
    from .finder.schools import run
    run(ctx)


def _schools_urgent(ctx) -> bool:
    from .finder.schools import pending
    return pending(ctx)


def job_block_secretaries(ctx):
    """SOURCES 17 Dec: block companies at shared offices -> their corporate company secretary (a managing agent,
    companies only) -> its own website -> the checker. OFF until Ray says yes: limits finder.block_secretaries."""
    from .finder.block_secretaries import run
    run(ctx)


def _block_secretaries_on(ctx) -> bool:
    try:
        from .finder.block_secretaries import enabled
        return enabled(ctx)
    except Exception:          # noqa: BLE001
        return False


def job_form_predict(ctx):
    """Agent 10 (Ray 16 Dec 02:11): nightly - learn real form delivery rates per tool / builder / human check, filter
    firms whose forms proved broken, and re-order the forms queue by predicted success x score."""
    from .forms.prefilter import nightly
    nightly(ctx)


def job_form_filter(ctx):
    """Agent 10: every 30 min - firms whose form just failed with 'confirm you're human' -> Ray's CAPTCHA queue;
    their mail broken / 404 -> Ray's send-by-hand list (never retried by the lane)."""
    from .forms.prefilter import sweep_failures
    sweep_failures(ctx, hours=6)
    try:                                   # Ray 16 Dec 04:12 Tbilisi: firewall refusals -> one plain resend
        from .forms import reword
        reword.run(ctx)
    except Exception as e:                 # noqa: BLE001 - never stops the job
        log.warning("plain resend: %s", e)
    try:                                   # Ray 16 Dec 04:57 Tbilisi: no CAPTCHA queue - skip those forms
        from .assist.core import close_queue
        close_queue(ctx)
    except Exception as e:                 # noqa: BLE001 - never stops the job
        log.warning("captcha queue close: %s", e)
    try:                                   # Ray 16 Dec 04:04 Tbilisi: no send-by-hand list - close what is open
        from .forms import by_hand
        by_hand.close_open(ctx)
    except Exception as e:                 # noqa: BLE001 - never stops the job
        log.warning("by-hand close: %s", e)


def job_member_lists(ctx):
    """Agent 5: short trade-body member lists (ARCO) -> finder, once per member."""
    from .finder.member_lists import run
    run(ctx)


def job_registrations(ctx):
    if ctx.forms_paused:
        return
    from .registrations.run import run
    run(ctx)


def job_warm(ctx):
    from .warm import run
    run(ctx)


def job_ray_sync(ctx):
    from .ray_sync import run
    run(ctx)


def job_ops(ctx):
    from .ops import run_nightly
    run_nightly(ctx)


def job_ack_rates(ctx):
    """INV3: each form tool's real automatic-reply rate from our own sends (last 30 days), used by the pre-send
    prediction once a tool has 10+ sends with a known outcome."""
    from .forms.ack_predict import learn_rates
    learn_rates(ctx)


def job_tracking(ctx):
    """INV3 (15 Dec): honest form tracking - accepted / no clear answer / refused, and automatic replies expected vs
    received - recomputed from stored evidence for the last 7 days (cheap: no network)."""
    from .forms.tracking import refresh
    refresh(ctx)


def job_reclassify(ctx):
    """IMP2c: once per detector version - stored replies that were automated mail misread as a person (e.g. a form
    system echoing our message) get their real category back; the firm returns to rotation. Never sends anything."""
    from .outreach_mail.reclassify import auto
    res = auto(ctx)
    if res:
        log.info("reclassify: %s misreads, %s changed, %s firms back in rotation", res["misreads"], res["changed"],
                 res["firms_restored"])


def job_contact_names(ctx):
    """B4 (16 Dec, R2 round 5 #335 Mylako 'Valuations'): stored first names that are role / department / place words
    are moved to contacts.first_name_was (never deleted; checker/contact_names.py)."""
    from .checker.contact_names import recheck
    recheck(ctx)


def job_voice_calls(ctx):
    """B4 (16 Dec): AI calls to firms that agreed to hear from ConstFix - OFF (limits voice.enabled, wording approval,
    line, budget, window; leadbot/voice/calls.py). One call per run, one at a time."""
    from .voice.calls import run
    run(ctx)


def job_firm_briefs(ctx):
    """FIRM-BRIEF 17 Dec (Ray 16:41 UK): a short brief for every firm on the call list (call_consent) from our own data,
    refreshed weekly; a firm with little data gets one polite read of its own home / about page (voice/firmbrief.py)."""
    from .voice.firmbrief import run
    run(ctx)


def job_voice_handoff(ctx):
    """B4: finished AI calls -> summary + transcript to sales@ and a Telegram alert (leadbot/voice/handoff.py)."""
    from .voice.handoff import pending
    pending(ctx)


def job_voice_followup(ctx):
    """FOLLOWUP 17 Dec (Ray approved the idea 16:42 UK): a caller who gave (and confirmed) an email on an AI call gets
    Ray's approved intro + the insurance certificate from sales@ about a minute after the call (leadbot/voice/
    followup.py; sends nothing until Ray approves the new wording). Its own lane, so it never waits behind replies."""
    from .voice.followup import run
    run(ctx)


def job_rotation_watch(ctx):
    """B4 (16 Dec, BOARD backlog #5) + lead 17 Dec (#2): the daily rotation watch - an event + ONE Telegram message to
    Ray when repeat forms bring complaints or more stops than first contacts (rules W1-W3, leadbot/rotation_watch.py;
    at most one a UK day per cause, none when no rule holds). Changes no setting."""
    from .rotation_watch import run
    run(ctx)


def job_hygiene(ctx):
    from .hygiene import run_nightly
    run_nightly(ctx)
    try:
        from .bounces import quarantine_glued
        quarantine_glued(ctx)
    except Exception as e:
        log.warning("quarantine_glued failed: %s", type(e).__name__)
    try:            # BLOCKB review A1: residents' block office-holders' addresses (directors@ ...) marked 'bad'
        from .checker.blocks import recheck_contacts
        recheck_contacts(ctx)
    except Exception as e:
        log.warning("block recheck_contacts failed: %s", type(e).__name__)
    try:            # BLOCKB (Ray: never directors' emails): officers of email-lane firms with named addresses, before 08:00
        from .checker.officers import warm as warm_officers
        warm_officers(ctx)
    except Exception as e:
        log.warning("officers warm failed: %s", type(e).__name__)
    try:            # BLOCKB 16 Dec: addresses read from a page without their first letter ('troudgreen@')
        from .checker.email_cleanup import recheck_cut
        recheck_cut(ctx)
    except Exception as e:
        log.warning("recheck_cut failed: %s", type(e).__name__)
    try:
        from .checker.rescue import startup as rescue_daily      # agent 13 re-run: next daily batch, if any left
        rescue_daily(ctx)
    except Exception as e:
        log.warning("rescue daily batch failed: %s", type(e).__name__)
    try:            # agent 6: past segment rejects an official record shows are a target type, once per firm
        from .checker.records import sweep as record_sweep
        record_sweep(ctx, apply=True)
    except Exception as e:
        log.warning("segment record sweep failed: %s", type(e).__name__)
    try:
        from .checker.segment_rescue import daily as segment_rescue_daily    # IMP1: AI-segment false rejects
        segment_rescue_daily(ctx)
    except Exception as e:
        log.warning("segment rescue batch failed: %s", type(e).__name__)


def job_deliverability(ctx):
    from .deliverability import run_daily
    run_daily(ctx)


def job_ai_guard(ctx):
    """IMP3 (16 Dec): AI spend vs the monthly cap - one Telegram warning at 70% / 90% / running out early / cap
    reached, each at most once a month (leadbot/ai_guard.py)."""
    from .ai_guard import check
    check(ctx)


def job_failure_report(ctx):
    """IMP3 (16 Dec): the last 24 hours' form failures grouped by what went wrong (our side / their side / unclear),
    new kinds marked, sent to Ray on Telegram (leadbot/tools/failure_report.py)."""
    from .tools.failure_report import nightly
    nightly(ctx)


def job_weekly_report(ctx):
    from .report import weekly_report
    ctx.notifier.send(weekly_report(ctx), kind="report")


def job_backup(ctx):
    dest = ctx.settings.data_dir / "backups"
    dest.mkdir(exist_ok=True)
    target = dest / f"leadbot-{ctx.now():%Y%m%d}.sqlite3"
    src = sqlite3.connect(str(ctx.settings.db_path))
    out = sqlite3.connect(str(target))
    with out:
        src.backup(out)
    src.close()
    out.close()


def jobs(ctx=None) -> list[Job]:
    """All jobs. With a ctx, one extra forms job per extra forms worker (forms.workers), each in its own lane."""
    extra = [Job(f"forms_{lane[5:]}", _forms_worker_job(int(lane[5:]) - 1), every=timedelta(minutes=1),
                 when=_forms_worker_on(int(lane[5:]) - 1), lane=lane) for lane in forms_worker_lanes(ctx)]
    return extra + [
        Job("replies", job_replies, every=timedelta(minutes=10), pausable=False),   # opt-outs must always be honoured
        Job("health", job_health, at="07:30", pausable=False),
        Job("placement", job_placement, every=timedelta(minutes=10), when=_placement_hours, pausable=False),
        Job("tenders", job_tenders, at="07:00"),
        Job("supply", job_supply, every=timedelta(minutes=15), lane="find"),   # before discovery: its boost applies
        Job("discovery", job_discovery, every=DISCOVERY_EVERY, lane="find", urgent=_checker_short,
            urgent_every=TOPUP_EVERY),
        Job("bulk_load", job_bulk_load, every=timedelta(minutes=20), lane="find", urgent=_bulk_load_urgent,
            urgent_every=TOPUP_EVERY),
        Job("new_companies", job_new_companies, every=timedelta(hours=6), lane="find"),
        Job("new_blocks", job_new_blocks, every=timedelta(days=1), lane="find"),   # IMP6 weekly; ENH1: daily in the gap
        Job("awards", job_awards, at="07:40", lane="find"),
        Job("check", job_check, every=timedelta(minutes=1), lane="check"),
        Job("recheck", job_recheck, every=timedelta(hours=1), lane="check"),
        Job("send", job_send, every=timedelta(minutes=1), when=_in_email_window),
        Job("prospects", job_prospects, every=timedelta(minutes=15), when=_in_email_window),
        Job("big_managers", job_big_managers, every=timedelta(minutes=30), lane="find"),
        Job("forms", job_forms, every=timedelta(minutes=1), when=_in_forms_window, lane="forms"),
        Job("tracking", job_tracking, every=timedelta(minutes=15), pausable=False),
        Job("ack_rates", job_ack_rates, at="06:50", pausable=False),
        Job("report", job_report, at="18:00", pausable=False),
        Job("morning_digest", job_morning_digest, every=timedelta(minutes=10), when=_morning_due,
            pausable=False),                                                 # DAILY1: 09:00 Ray's time, yesterday
        Job("failure_report", job_failure_report, at="06:45", pausable=False),   # IMP3: yesterday's failures grouped
        Job("ai_guard", job_ai_guard, every=timedelta(hours=1), pausable=False),   # IMP3: AI budget warnings
        Job("variants", job_variants, at="18:05"),
        Job("weekly_report", job_weekly_report, at="08:00", weekday=0, pausable=False),
        Job("deliverability", job_deliverability, at="07:15", pausable=False),
        Job("hygiene", job_hygiene, at="02:30"),
        Job("contact_names", job_contact_names, at="02:50"),                # B4: role words never a first name
        Job("rotation_watch", job_rotation_watch, at="03:35", pausable=False),   # B4 + lead 17 Dec: daily watch,
        # Telegram alert to Ray only when a rule holds (no setting change); read-only, so it runs while paused too
        Job("voice_calls", job_voice_calls, every=timedelta(minutes=10)),    # B4: AI calls, OFF (voice.enabled)
        Job("voice_handoff", job_voice_handoff, every=timedelta(minutes=5)),  # B4: finished calls -> sales@
        Job("voice_followup", job_voice_followup, every=timedelta(seconds=30), lane="voice"),   # FOLLOWUP: the
        # details email to the caller's confirmed address ~60 s after the call (own lane: never behind replies / send)
        Job("firm_briefs", job_firm_briefs, every=timedelta(hours=6), lane="find"),   # FIRM-BRIEF: call list briefs
        Job("reclassify", job_reclassify, every=timedelta(hours=6)),
        Job("ops", job_ops, at="03:15", pausable=False),
        Job("ray_sync", job_ray_sync, every=timedelta(hours=2), pausable=False),
        Job("warm", job_warm, every=timedelta(minutes=30), when=_in_window),
        Job("portals", job_portals, at="07:20"),
        Job("registrations_find", job_registrations_find, every=timedelta(hours=4), when=_in_window, lane="find"),
        Job("registrations", job_registrations, every=timedelta(minutes=30), when=_in_window, lane="forms"),
        Job("registrations_networks", job_registrations_networks, every=timedelta(hours=12), lane="find"),
        Job("member_lists", job_member_lists, every=timedelta(hours=24), lane="find"),
        Job("portal_users", job_portal_users, every=timedelta(hours=4), lane="find"),
        Job("ctlog", job_ctlog, every=timedelta(hours=6), lane="find"),
        Job("rewatch", job_rewatch, every=timedelta(hours=2), lane="find"),
        Job("refind", job_refind, every=timedelta(minutes=30), lane="check"),     # FIND1: once per firm, 40 a day
        Job("ico", job_ico, every=timedelta(hours=6), lane="find", urgent=_ico_urgent,
            urgent_every=timedelta(hours=2)),                                    # SOURCE1: while rows wait
        Job("member_search", job_member_search, every=timedelta(hours=6), lane="find", urgent=_member_search_urgent,
            urgent_every=timedelta(minutes=30)),                                 # SOURCE1: off until switched on
        Job("licensing", job_licensing, every=timedelta(hours=12), lane="find", urgent=_licensing_urgent,
            urgent_every=timedelta(hours=2)),                                    # SOURCE1: off until switched on
        Job("rates", job_rates, every=timedelta(hours=12), lane="find", urgent=_rates_urgent,
            urgent_every=timedelta(hours=2)),                                    # B4: off until a file is listed
        Job("rsh", job_rsh, every=timedelta(hours=12), lane="find", urgent=_rsh_urgent,
            urgent_every=timedelta(hours=2)),
        Job("charities", job_charities, every=timedelta(hours=12), lane="find", urgent=_charities_urgent,
            urgent_every=timedelta(hours=2)),                                    # BLOCKB: off until switched on
        Job("coops", job_coops, every=timedelta(hours=12), lane="find", urgent=_coops_urgent,
            urgent_every=timedelta(hours=2)),                                    # BLOCKB: off until switched on
        Job("cqc", job_cqc, every=timedelta(hours=12), lane="find", urgent=_cqc_urgent,
            urgent_every=timedelta(hours=2)),                                    # BLOCKB: off until switched on
        Job("schools", job_schools, every=timedelta(hours=12), lane="find", urgent=_schools_urgent,
            urgent_every=timedelta(hours=2)),                                    # SOURCES: off until switched on
        Job("block_secretaries", job_block_secretaries, every=timedelta(hours=1), lane="find",
            when=_block_secretaries_on),                                         # SOURCES: off until switched on
        Job("claude_sites", job_claude_sites, every=timedelta(minutes=10), lane="find",
            when=_claude_sites_on),                                              # BLOCKB: off (cap 0) until Ray's budget
        Job("safeagent", job_safeagent, every=timedelta(hours=6), lane="find", urgent=_safeagent_urgent,
            urgent_every=timedelta(minutes=30)),                                 # SOURCE1: while work is left
        Job("rmc_self", job_rmc_self, every=timedelta(hours=1), lane="find"),     # BLOCK1: switch + daily cap
        Job("form_predict", job_form_predict, at="02:40"),
        Job("form_filter", job_form_filter, every=timedelta(minutes=30)),
        Job("activity_sweep", job_activity_sweep, every=timedelta(hours=2), lane="find"),
        Job("pecr_name_sweep", job_pecr_name_sweep, every=timedelta(hours=2), lane="find"),   # ENH1: once per firm
        Job("wrong_site_sweep", job_wrong_site_sweep, every=timedelta(hours=2), lane="find"),  # LEAD3: once (R6/R7)
        Job("brave_names", job_brave_names, every=timedelta(hours=2), lane="find"),            # LEAD3: once
        Job("claude_search", job_claude_search, every=timedelta(minutes=20), lane="find"),     # LEAD3: paced
        Job("landlord_sweep", job_landlord_sweep, every=timedelta(hours=2), lane="find"),     # ENH1: once per firm
        Job("finance_legal_sweep", job_finance_legal_sweep, every=timedelta(hours=2), lane="find"),  # ENH1: once
        Job("area_sweep", job_area_sweep, every=timedelta(hours=2), lane="find"),             # ENH1: once per firm
        Job("email_relook", job_email_relook, every=timedelta(minutes=5), lane="check",     # SUPPLY1: once per
            when=_email_relook_due),                                                         # firm, daily cap
        Job("parked_recheck", job_parked_recheck, every=timedelta(minutes=30), lane="check",   # SUPPLY-RECHECK:
            when=_parked_recheck_due),                                               # OFF (forms.parked_recheck)
        Job("umbrella_sweep", job_umbrella_sweep, every=timedelta(hours=2), lane="find"),     # ENH1: once per firm
        Job("rejudge", job_rejudge, every=timedelta(hours=1), lane="find"),     # BUG1: once per firm, off by default
        Job("team_page", job_team_page, every=timedelta(hours=1), lane="find"),     # ENH2: off by default
        Job("proof_rejudge", job_proof_rejudge, every=timedelta(hours=1)),       # BUG1: idempotent, off by default
        Job("potential", job_potential, every=timedelta(hours=1), lane="find"),
        Job("doc_expiry", job_doc_expiry, at="07:25"),
        Job("brain", job_brain, at="06:30", weekday=0),
        Job("trial", job_trial, at="06:45", weekday=0),
        Job("backup", job_backup, at="02:00", pausable=False),
    ]


def _quiet_http_logs() -> None:
    """httpx logs every request URL at INFO, and Telegram puts the bot token in the URL: never log those."""
    for name in ("httpx", "httpcore", "urllib3", "playwright"):
        logging.getLogger(name).setLevel(logging.WARNING)


PREIMPORT = ("outreach_mail.reclassify", "outreach_mail.reply_kit",
             "finder", "finder.pipeline", "finder.ch_bulk", "finder.second_chance", "finder.doctor", "forms.submit",
             "forms.inspect", "forms.captcha", "forms.proof", "forms.tracking", "forms.ack_predict", "checker.check", "checker.legal", "checker.rescue", "checker.segment_rescue",
             "checker.recheck", "outreach_mail.sender",
             "outreach_mail.replies", "ray_sync", "bounces", "report", "hygiene", "assist.core", "assist.server",
             "supply", "registrations.discover", "registrations.networks", "finder.member_lists",
             "portal_hosts", "finder.portal_users", "finder.portal_sources", "finder.ctlog", "finder.rewatch",
             "finder.ico", "checker.records", "forms.signals", "forms.prefilter", "checker.activity", "checker.potential", "checker.namepostcode", "checker.landlords", "checker.finance_legal", "checker.area", "checker.umbrella", "tools.failure_report",
             "ai_guard", "checker.big_managers", "finder.rmc_self", "checker.blocks")
PREIMPORT_SKIP = ("webapp.__main__",)       # entry points run code when imported


def _every_module() -> tuple[str, ...]:
    """Every module of the leadbot package (relative names), found on disk - nothing to keep up to date by hand."""
    import pkgutil
    pkg = sys.modules[__package__]
    out = []
    for m in pkgutil.walk_packages(pkg.__path__, f"{__package__}."):
        rel = m.name.split(".", 1)[1]
        if not rel.endswith("__main__") and rel not in PREIMPORT_SKIP:
            out.append(rel)
    return tuple(sorted(out))


# BUG 16 Dec (job_failed KeyError x3 / ImportError x2 on 15 Dec at 13:07, 14:38, 16:44 UTC - each right after a
# restart): two lane threads importing the same module for the first time at once. The hand list above missed every
# module added since (forms.widgets, forms.reword, forms.unblock, checker.gate ...), so now EVERY module of the package
# is imported in the main thread before any lane starts (154 modules, ~0.5 s). Known ones first, in their old order.
try:
    PREIMPORT = PREIMPORT + tuple(m for m in _every_module() if m not in PREIMPORT)
except Exception:                                # walking the package must never stop the bot
    pass


def _preimport() -> None:
    """15 Dec live: 'job forms failed: KeyError: leadbot.finder' right after start - two threads importing the same
    package at once. Import them all here (every module of the package), in the main thread, before any thread
    starts."""
    import importlib
    for ext in ("lxml.etree", "bs4", "bs4.builder"):   # 15 Dec live: 'checker error (FeatureNotFound)' after restarts -
        try:                                            # lxml half-imported by two threads, so bs4 had no lxml builder
            importlib.import_module(ext)
        except Exception as e:
            log.warning("pre-import %s failed: %s", ext, type(e).__name__)
    try:
        from bs4 import BeautifulSoup
        BeautifulSoup("<p>ok</p>", "lxml")
    except Exception as e:
        log.error("lxml parser not available: %s", type(e).__name__)
    for m in PREIMPORT:
        try:
            importlib.import_module(f"{__package__}.{m}")
        except Exception as e:                       # a missing optional module must never stop the bot
            log.warning("pre-import %s failed: %s", m, type(e).__name__)


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _quiet_http_logs()
    from .telegram_bot import TelegramBot, TelegramNotifier
    _preimport()                     # load every lane's modules before any thread starts (no import races)
    ctx = build_context()
    import_seed(ctx.db, ctx.settings.seed_dir)
    import_forms_rotation(ctx.db, ctx.settings.seed_dir)
    if not ctx.db.kv_get("first_run_on"):
        ctx.db.kv_set("first_run_on", ctx.now().date().isoformat())
    try:        # INV3: backfill honest form tracking for every real send so far (once, kv tracking_backfill)
        from .forms.tracking import refresh as _tracking_refresh
        if ctx.db.kv_get("tracking_backfill") != "1":
            res = _tracking_refresh(ctx, since="2026-12-09 00:00:00")
            ctx.db.kv_set("tracking_backfill", "1")
            log.info("form tracking backfill: %s", res)
    except Exception:
        log.exception("form tracking backfill failed")
    try:        # once per release (kv flag): last 7 days' no-fact / PECR rejects back through the new checks (agent 13)
        from .checker.rescue import startup as rescue_startup
        res = rescue_startup(ctx)
        if res:
            log.info("rescue requeue: %s no-fact + %s PECR rejects back to the checker", res["fact"], res["pecr"])
    except Exception:
        log.exception("rescue requeue failed")
    try:        # IMP1 16 Dec: firms rejected as 'no target segment fit' while the AI segment check was failing
        from .checker.segment_rescue import daily as segment_rescue_daily
        res = segment_rescue_daily(ctx)
        if res:
            log.info("segment rescue: %s back to the checker, %s left", res["requeued"], res["left"])
    except Exception:
        log.exception("segment rescue failed")
    if ctx.settings.telegram_token:
        notifier = TelegramNotifier(ctx.settings.telegram_token, ctx.db)
        ctx.notifier = notifier
        TelegramBot(ctx, notifier).start_thread()
        try:
            from .assist.server import start_server as start_assist_api
            start_assist_api(ctx)
        except Exception:
            log.exception("assist API failed to start")
    log.info("leadbot started (dry_run=%s, limits sha256=%s)", ctx.dry_run, ctx.limits.sha256[:12])
    ctx.db.log_event("started", data={"dry_run": ctx.dry_run, "limits_sha256": ctx.limits.sha256})
    if ctx.db.kv_get("telegram_owner_id"):
        ctx.notifier.send("🤖 ConstFix Leads started" + (" in DRY RUN (nothing is really sent)." if ctx.dry_run else "."))
    all_jobs = [j for j in jobs(ctx) if j.lane == "main"]
    stop = threading.Event()
    lanes = start_lanes(ctx, stop)
    term = install_sigterm(stop)
    from .config import secrets_path
    sp = secrets_path(ctx.settings.data_dir)
    stamp = sp.stat().st_mtime if sp.exists() else None
    main_ctx = LaneCtx(ctx, stop)       # reads as paused once a stop is asked for: a send loop ends after this email
    while True:
        for j in all_jobs:
            if term.is_set():
                break
            if j.due(main_ctx):
                j.run(main_ctx)
        if term.is_set():               # docker stop / redeploy: the current email or form has finished
            log.info("stop requested, finishing the lanes' current step")
            stop_lanes(stop, lanes)
            raise SystemExit(0)
        # Ray saved new settings (or /golive): exit; Docker restarts us with the new values.
        now_stamp = sp.stat().st_mtime if sp.exists() else None
        if now_stamp != stamp:
            log.info("settings changed, restarting (letting the lanes finish their current step)")
            stop_lanes(stop, lanes)
            raise SystemExit(0)
        term.wait(TICK_SECONDS)


def install_sigterm(stop: threading.Event) -> threading.Event:
    """SIGTERM (docker stop, compose up) no longer kills the bot mid-send: it asks every lane to stop after its
    current step (LaneCtx reads as paused) and the main loop to exit after its current job. Compose gives it
    stop_grace_period to do so."""
    import signal
    term = threading.Event()

    def handler(signum, frame):
        term.set()
        stop.set()
    try:
        signal.signal(signal.SIGTERM, handler)
    except ValueError:                  # not the main thread (tests)
        pass
    return term


LANES = ("find", "check", "forms", "voice")   # slow jobs, each in its own thread so they never hold up sending/replies;
# FOLLOWUP 17 Dec: 'voice' holds the details email after a call (every 30 s, so it goes ~60 s after the call)
LANE_STOP_SECONDS = 180


class LaneCtx:
    """The shared context as one lane sees it. 'paused' is also true once the bot is restarting, so a lane stops
    at its next check (forms check between forms and while pacing; the checker before each firm) instead of
    being killed in the middle of submitting a form. Everything else is the shared context."""

    def __init__(self, ctx, stop: threading.Event):
        object.__setattr__(self, "_ctx", ctx)
        object.__setattr__(self, "_stop", stop)

    def __getattr__(self, name):
        return getattr(self._ctx, name)

    def __setattr__(self, name, value):
        setattr(self._ctx, name, value)

    @property
    def paused(self) -> bool:
        return self._stop.is_set() or self._ctx.paused


# STARTUP1 17 Dec (six releases = six restarts; after the 03:32Z one, 22 firms were rejected 'Companies House HTTP
# 429'): the job schedule already resumes from kv job_last, but every lane started at the same instant and ran every
# job that fell due during the restart in one pass. Now each lane waits its own few seconds before its first pass, and
# for CATCH_UP_S after start a lane runs at most ONE job per pass (the next one on the following tick), so the
# Companies House / site load of a restart is spread over minutes, not seconds.
LANE_START_DELAY_S = {"check": 20, "find": 60, "forms": 10, "voice": 5}
CATCH_UP_S = 600


def _lane_loop(ctx, lane_jobs, stop: threading.Event, start_delay: float = 0.0, catch_up_s: float = 0.0) -> None:
    """Never dies: a failure in due()/run() (e.g. 'database is locked') is logged and the lane carries on."""
    if start_delay and stop.wait(start_delay):
        return
    started = time.monotonic()
    while not stop.is_set():
        try:
            one_only = catch_up_s and time.monotonic() - started < catch_up_s
            jobs_now = lane_jobs
            if lane_jobs and getattr(lane_jobs[0], "lane", "") == "find":
                try:                                     # B6 (R3 card A): highest source value first, when on
                    from .finder.value import order_jobs
                    jobs_now = order_jobs(ctx, lane_jobs)
                except Exception:                        # noqa: BLE001
                    jobs_now = lane_jobs
            for j in jobs_now:
                if stop.is_set():
                    break
                if j.due(ctx):
                    j.run(ctx)
                    if one_only:                         # STARTUP1: catching up after a restart - one per pass
                        break
        except Exception as e:
            log.error("lane error: %s\n%s", type(e).__name__, traceback.format_exc(limit=3))
        stop.wait(TICK_SECONDS)


def start_lanes(ctx, stop: threading.Event, lane_names=None) -> list[threading.Thread]:
    """One thread per lane: find, check, forms, plus forms2.. for extra forms workers (forms.workers)."""
    threads = []
    if lane_names is None:
        lane_names = tuple(LANES) + tuple(forms_worker_lanes(ctx))
    all_jobs = jobs(ctx)
    for lane in lane_names:
        lane_jobs = [j for j in all_jobs if j.lane == lane]
        delay = LANE_START_DELAY_S.get(lane, LANE_START_DELAY_S["forms"] if lane.startswith("forms") else 0)
        t = threading.Thread(target=_lane_loop, args=(LaneCtx(ctx, stop), lane_jobs, stop, delay, CATCH_UP_S),
                             name=f"lane-{lane}", daemon=True)
        t.start()
        threads.append(t)
    return threads


def stop_lanes(stop: threading.Event, threads: list[threading.Thread], timeout: float = LANE_STOP_SECONDS) -> bool:
    """Ask every lane to stop and wait (up to timeout in total). True if they all finished."""
    stop.set()
    deadline = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    return not any(t.is_alive() for t in threads)


def once(name: str):
    logging.basicConfig(level=logging.INFO)
    _quiet_http_logs()
    ctx = build_context()
    import_seed(ctx.db, ctx.settings.seed_dir)
    for j in jobs(ctx):
        if j.name == name:
            j.run(ctx)
            print(ctx.notifier.sent[-5:] if ctx.notifier.sent else "done")
            return
    raise SystemExit(f"unknown job {name}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        run()
    elif cmd == "once":
        once(sys.argv[2])
    elif cmd == "import":
        c = build_context()
        print(import_seed(c.db, c.settings.seed_dir))
    else:
        raise SystemExit(__doc__)
