"""Pure logic for the ConstFix Leads server updater (stdlib only: it runs on the host's python3, not in the bot image).

Everything here is side-effect free or read-only, so it can be tested without docker, git or a server:
  - release tag selection and tag-message parsing
  - "is it quiet?" (no CAPTCHA/assist activity, no form mid-send) from a READ-ONLY view of the bot's database
  - the health decision after a switch (ok / wait / fail -> roll back)
  - the diagnostics allowlist parser (diag/requests/<id>.sh -> fixed commands, never a shell)
  - redaction of tokens and secrets in anything that leaves the server
"""
from __future__ import annotations

import re
import shlex
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------- release tags
TAG_RE = re.compile(r"^release-(\d{8})-(\d{4})(?:-(\d{1,3}))?$")
AREAS = ("forms", "leads", "email", "dashboard", "safety", "spam", "replies", "reports", "server", "other")


def tag_key(tag: str) -> tuple[str, str, int] | None:
    m = TAG_RE.match(tag or "")
    if not m:
        return None
    day, hm, n = m.groups()
    try:
        datetime.strptime(day + hm, "%Y%m%d%H%M")
    except ValueError:
        return None
    return day, hm, int(n or 0)


def select_release(tags: list[str], deployed: str | None, failed: set[str] | list[str] = ()) -> str | None:
    """Newest valid release tag that is newer than the deployed one and has not failed before. Never goes back."""
    failed = set(failed or ())
    valid = sorted((t.strip() for t in tags if tag_key(t.strip())), key=tag_key)
    if not valid:
        return None
    floor = tag_key(deployed) if deployed and tag_key(deployed) else None
    for t in reversed(valid):
        if t in failed:
            continue
        if floor is not None and tag_key(t) <= floor:
            return None
        return t
    return None


def parse_tag_message(msg: str) -> dict:
    """First line = title for "What's new"; an 'area: forms' line sets the area; the rest is the plain-English text."""
    lines = [ln.rstrip() for ln in (msg or "").strip().splitlines()]
    lines = [ln for ln in lines if not ln.startswith("-----BEGIN") and not ln.startswith("-----END")]
    title = (lines[0].strip() if lines else "") or "Update"
    area, body = "other", []
    for ln in lines[1:]:
        m = re.match(r"^\s*area\s*:\s*([a-z]+)\s*$", ln, re.I)
        if m and AREA_ALIASES.get(m.group(1).lower(), m.group(1).lower()) in AREAS:
            area = AREA_ALIASES.get(m.group(1).lower(), m.group(1).lower())
            continue
        body.append(ln)
    text = " ".join(" ".join(body).split())
    # APP1: titles were cut at 100 characters and texts at 600 mid-word (5 of 11 notes on 15-16 Dec)
    return {"title": _cut(title, 160), "text": _cut(text, 1500), "area": area}


# release notes use these words too (APP1: 'checker', 'finder', 'app' all showed as 'other')
AREA_ALIASES = {"checker": "leads", "finder": "leads", "supply": "leads", "quality": "leads", "app": "dashboard",
                "webapp": "dashboard", "mail": "email", "emails": "email", "reply": "replies", "report": "reports",
                "ops": "server", "deploy": "server"}


def _cut(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    if len(s) <= n:
        return s
    head = s[: n - 1]
    sp = head.rfind(" ")
    return (head[:sp] if sp > n // 2 else head).rstrip(" ,;:-") + "…"


# ---------------------------------------------------------------- AI calls (voice profiles), git-controlled
# B4 16 Dec (lead): the voice services start / stop from git, not from the server's config.env: the DEPLOYED
# config/limits.yaml decides (voice.enabled true -> 'voice' for transport sip, 'voice-twilio' for twilio; false or
# missing -> none). The main deploy, its health check and roll back never include them.
VOICE_SERVICES = {"voice": ("asterisk", "voice-agent"), "voice-twilio": ("voice-relay",)}
VOICE_IMAGES = {"voice": ("constfix-asterisk:latest", "constfix-voice:latest"), "voice-twilio": ()}


def parse_container_state(svc: str, inspect_line: str) -> dict:
    """One voice container's state from `docker inspect -f '{{.State.Status}}|{{.State.Restarting}}|{{.RestartCount}}
    |{{.State.ExitCode}}'`. An empty line (no such container) -> 'absent'."""
    parts = (inspect_line or "").strip().split("|")
    if not inspect_line or not inspect_line.strip():
        return {"svc": svc, "status": "absent", "restarting": False, "restarts": 0, "exit": None}
    status = (parts[0] or "").strip() or "unknown"
    restarting = len(parts) > 1 and parts[1].strip().lower() == "true"
    try:
        restarts = int(parts[2]) if len(parts) > 2 and parts[2].strip() else 0
    except ValueError:
        restarts = 0
    try:
        code = int(parts[3]) if len(parts) > 3 and parts[3].strip() else None
    except ValueError:
        code = None
    return {"svc": svc, "status": status, "restarting": restarting, "restarts": restarts, "exit": code}


def voice_health(states: list[dict]) -> tuple[bool, str]:
    """(all voice containers running and not crash-looping, else why not). A container that is restarting, has
    restarted at least once, or is not 'running' is unhealthy - so deploy.json never reports 'up' for a voice-agent
    that is crash-looping on startup."""
    bad = []
    for s in states:
        if s["status"] == "absent":
            bad.append(f"{s['svc']} not created")
        elif s["restarting"] or s["status"] == "restarting" or (s["restarts"] or 0) >= 1:
            bad.append(f"{s['svc']} crash-looping (status {s['status']}, exit {s['exit']}, {s['restarts']} restarts)")
        elif s["status"] != "running":
            bad.append(f"{s['svc']} {s['status']} (exit {s['exit']})")
    return (not bad, "; ".join(bad))


def voice_profile(limits_text: str | None) -> str | None:
    """The compose profile the deployed limits.yaml asks for: 'voice' | 'voice-twilio' | None. Reads only the direct
    children of the top-level 'voice:' block (stdlib: the host has no PyYAML). Anything unclear -> None (off)."""
    inside, child, vals = False, None, {}
    for ln in (limits_text or "").splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        indent = len(ln) - len(ln.lstrip(" "))
        if indent == 0:
            inside, child = bool(re.match(r"^voice\s*:\s*(?:#.*)?$", ln)), None
            continue
        if not inside:
            continue
        child = indent if child is None else child
        if indent != child:
            continue
        m = re.match(r"^\s*([A-Za-z_]+)\s*:\s*([^#]*?)\s*(?:#.*)?$", ln)
        if m:
            vals[m.group(1)] = m.group(2).strip().strip('"').strip("'").lower()
    if vals.get("enabled") not in ("true", "yes"):
        return None
    return "voice-twilio" if vals.get("transport") == "twilio" else "voice"


def call_in_progress(db_path: str, now: datetime, minutes: int = 15) -> bool:
    """An AI call being dialled or talking (started in the last `minutes`): never stop / rebuild under it. A database
    that can't be read counts as busy."""
    try:
        con = open_ro(db_path)
    except sqlite3.Error:
        return True
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voice_calls'").fetchone():
            return False
        return bool(con.execute("SELECT COUNT(*) FROM voice_calls WHERE state IN ('dialing','in_call') AND "
                                "started_at >= ?", (_utc(now - timedelta(minutes=minutes)),)).fetchone()[0])
    except sqlite3.Error:
        return True
    finally:
        con.close()


# ---------------------------------------------------------------- quiet window
def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def open_ro(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    con.execute("PRAGMA query_only=1")
    return con


def quiet_status(db_path: str, now: datetime, quiet_minutes: int = 15,
                 busy_prefixes: tuple[str, ...] = ("assist",)) -> tuple[bool, str]:
    """Safe to restart? No form mid-send, and no Ray-facing session (CAPTCHA assist, registration finish...) in the
    last `quiet_minutes`. A database that can't be read counts as NOT quiet (never restart blind)."""
    try:
        con = open_ro(db_path)
    except sqlite3.Error as e:
        return False, f"database not readable ({type(e).__name__})"
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "messages" in tables:
            n = con.execute("SELECT COUNT(*) FROM messages WHERE status='sending'").fetchone()[0]
            if n:
                return False, f"{n} form(s) mid-send"
        if "events" in tables and busy_prefixes:
            since = _utc(now - timedelta(minutes=quiet_minutes))
            where = " OR ".join("type LIKE ?" for _ in busy_prefixes)
            row = con.execute(f"SELECT type, MAX(ts) FROM events WHERE ts >= ? AND ({where})",
                              (since, *[p + "%" for p in busy_prefixes])).fetchone()
            if row and row[1]:
                return False, f"Ray active: last {row[0]} at {row[1]} UTC (waiting for {quiet_minutes} quiet minutes)"
        return True, "quiet"
    except sqlite3.Error as e:
        return False, f"database query failed ({type(e).__name__})"
    finally:
        con.close()


def started_since(db_path: str, since: datetime) -> bool:
    try:
        con = open_ro(db_path)
    except sqlite3.Error:
        return False
    try:
        return bool(con.execute("SELECT 1 FROM events WHERE type='started' AND ts >= ? LIMIT 1",
                                (_utc(since),)).fetchone())
    except sqlite3.Error:
        return False
    finally:
        con.close()


# ---------------------------------------------------------------- health decision
def traceback_errors(log_text: str, benign: str | None = None) -> list[str]:
    """The final exception line of every Traceback in the log text, minus benign ones (regex)."""
    out, lines = [], (log_text or "").splitlines()
    bre = re.compile(benign) if benign else None
    for i, ln in enumerate(lines):
        if "Traceback (most recent call last)" not in ln:
            continue
        last = ""
        for nxt in lines[i + 1:i + 80]:
            body = re.sub(r"^[\w.-]+\s+\| ?", "", nxt)      # strip 'leadbot-1  | ' compose prefixes
            if body.startswith((" ", "\t")) or not body.strip():
                continue
            if "Traceback (most recent call last)" in body:
                break
            last = body.strip()
            break
        if last and not (bre and bre.search(last)):
            out.append(last[:200])
    return out


@dataclass
class Observation:
    elapsed_s: float
    running: bool
    restarts: int = 0
    started_event: bool = False
    tracebacks: list[str] = field(default_factory=list)
    healthz: bool | None = None          # None = no dashboard in this deploy


def health_decision(o: Observation, min_watch_s: int = 120, max_wait_s: int = 240,
                    healthz_grace_s: int = 60) -> tuple[str, str]:
    """-> ('ok' | 'wait' | 'fail', why). 'fail' means roll back now."""
    if not o.running:
        return "fail", "the bot container is not running"
    if o.restarts > 0:
        return "fail", f"the bot container restarted {o.restarts}x"
    if o.tracebacks:
        return "fail", "error after start: " + o.tracebacks[0]
    if o.healthz is False and o.elapsed_s >= healthz_grace_s:
        return "fail", "dashboard /healthz not answering"
    if not o.started_event:
        if o.elapsed_s >= max_wait_s:
            return "fail", f"no 'started' event after {int(o.elapsed_s)} s"
        return "wait", "waiting for the 'started' event"
    if o.elapsed_s < min_watch_s:
        return "wait", f"watching ({int(o.elapsed_s)}/{min_watch_s} s)"
    return "ok", "healthy"


# ---------------------------------------------------------------- diagnostics allowlist
class RequestRejected(ValueError):
    pass


INT = ("int",)
WORD = ("word",)
DATE = ("date",)          # YYYY-MM-DD
CRAWL = ("crawl",)        # Common Crawl crawl id CC-MAIN-YYYY-WW


def _int(lo: int, hi: int):
    return ("int", lo, hi)


def _choice(*names: str):
    return ("choice", frozenset(names))


# leadbot/finder/directories.py DIRECTORIES names (a test keeps the two lists equal). The updater runs on the host
# without the bot's code, so the names are listed here.
CH_CODES = ("68320", "68310", "68201", "68209", "55900", "98000", "74909", "70229", "71122", "71129", "71200",
            "74901", "74902", "66210", "66220", "66290",   # finder/companies_house.SIC (+ 98000)
            "81100", "43999", "43390", "43290")            # LEAD3: SUBCONTRACT_SIC (lane OFF), read-only measuring
# tpo and rics left out on purpose: their terms forbid reading them (16 Dec 2026, R1 round 13 / REVIEW1 S5)
DIRECTORY_NAMES = ("tpi", "prs", "020", "propertymark", "safeagent", "lca", "fia", "ipla", "atac", "arhm", "ukala")


# module -> {"pos": allowed positionals, "flags": {flag: None (bare) | validator}}
MODULES: dict[str, dict] = {
    "ops": {"pos": {"smoke"}, "flags": {"--quick": None}},
    "finder.doctor": {"pos": set(), "flags": {}},
    "tools.forms_rate": {"pos": set(), "flags": {"--hours": _int(1, 72)}},
    "forms.proof_audit": {"pos": set(), "flags": {"--days": _int(1, 14)}},
    # INV3: honest form tracking, DRY RUN only (no --apply here: the bot's own 15-minute job writes the columns)
    "forms.tracking": {"pos": set(), "flags": {"--since": DATE}},
    "forms.captcha_audit": {"pos": set(), "flags": {"--limit": _int(1, 5000)}},
    "forms.requeue_fixed": {"pos": set(), "flags": {"--days": _int(1, 7)}},      # dry run only (no --apply)
    "tools.reject_sample": {"pos": set(), "flags": {"--reason": WORD, "--n": _int(1, 2000), "--hours": _int(1, 336),
                                                    "--count": None, "--summary": None, "--ch": None,
                                                    "--ch-max": _int(1, 200)}},
    "audit": {"pos": {"checks", "rotation", "all"}, "flags": {}},
    "livewatch": {"pos": set(), "flags": {"--minutes": _int(1, 1440)}},
    "golive_check": {"pos": set(), "flags": {}},
    "checker.recheck": {"pos": set(), "flags": {"--limit": _int(1, 5000), "--refact-all": None,
                                                "--no-sales-cache": None}},
    "checker.email_cleanup": {"pos": set(), "flags": {}},
    # --loosened: read-only list; --watch (B6): read-only per-day supply / rotation-wave / opt-out watch, last 7 days
    "supply": {"pos": set(), "flags": {"--report": None, "--loosened": None, "--watch": None}},
    "finder.source_score": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 120)}},  # IMP1 (read-only)
    # B6 (R3 card A): what each source is worth per shared budget unit; weights / shares it would set (read-only)
    "finder.value": {"pos": set(), "flags": {"--report": None}},
    "finder.claude_sites": {"pos": set(), "flags": {"--measure": None, "--days": _int(1, 120)}},  # BLOCKB (read-only)
    # BLOCKB (R2 round 7 card A): contractor lane dry-run count - one snapshot part / summary / a <=50 website sample;
    # nothing stored in the database, nobody contacted
    "finder.sub_count": {"pos": set(), "flags": {"--part": _int(0, 20), "--summary": None, "--sample": _int(1, 50)}},
    "checker.segment_rescue": {"pos": set(), "flags": {"--limit": _int(1, 2000)}},   # IMP1: dry run only (no --apply)
    # read-only live parse of one directory config (no URL argument: the config's own start URLs; nothing stored)
    "tools.dircheck": {"pos": set(), "flags": {"--source": _choice(*DIRECTORY_NAMES), "--pages": _int(1, 3),
                                               "--profiles": _int(0, 20), "--calls": None, "--anchors": None}},
    "finder.portal_users": {"pos": set(), "flags": {"--report": None, "--sources": None}},
    # ENH2: read-only - does Certificate Transparency name each agent's Fixflo / Dwellant portal, or only a wildcard?
    # (crt.sh / Cert Spotter, a few polite requests, throw-away cache, nothing stored) + the portal sources' robots.txt
    "finder.portal_ct": {"pos": set(), "flags": {"--report": None, "--portal": _choice("fixflo", "dwellant", "all")}},
    # ENH2: read-only - agents' portals in Common Crawl's PUBLISHED index files (data.commoncrawl.org byte ranges of
    # cluster.idx + the few index blocks for *.fixflo.com / *.dwellant.com; terms passages + robots.txt printed; a
    # small sample of portal landing pages + agents' home pages for the area estimate; throw-away cache, no writes)
    # ENH2: read-only - may the bot read a member directory's public listing? robots.txt rules + verdicts, the site's
    # terms passages, the listing as served (no JavaScript, nothing clicked), at most one allowed page-2 GET, sitemaps
    # ENH2: read-only - today's cold-email queue (send order) judged by the address rules: sendable before / after,
    # held back by reason with examples, the past bounces judged again; DNS MX lookups only (no SMTP, nothing stored)
    "outreach_mail.address_rules": {"pos": set(), "flags": {"--report": None, "--examples": _int(1, 50),
                                                            "--no-mx": None}},
    # ENH2: read-only - parked firms that get today's route (plan, no --apply here) + the waiting pool for Ray
    "checker.recover": {"pos": set(), "flags": {"--report": None}},
    # ENH2: read-only - email-lane firms with only general inboxes: one polite read of their own team page each (throw-
    # away cache), the named addresses it publishes; nothing stored
    "checker.team_page": {"pos": set(), "flags": {"--report": None, "--limit": _int(1, 80)}},
    # ENH2: read-only - today's cold emails in send order (first N, why each, skipped, best left out, near-duplicates)
    "outreach_mail.send_order": {"pos": set(), "flags": {"--report": None, "--n": _int(1, 200), "--left": _int(0, 50),
                                                         "--no-mx": None}},
    "tools.sitepolicy": {"pos": set(), "flags": {"--source": _choice(*DIRECTORY_NAMES), "--sitemaps": _int(0, 10)}},
    # BUG1 16 Dec: which Companies House names the name rule skips, and why (read-only; <= 3 CH requests, nothing stored)
    "finder.ch_names": {"pos": set(), "flags": {"--code": _choice(*CH_CODES), "--kw": _int(1, 999999),
                                                "--start": _int(0, 9900), "--pages": _int(1, 3)}},
    # BUG1 16 Dec: why looked-up register companies got no website; before / after wider domain shapes (read-only,
    # <= 50 companies, the finder's own polite lookups; nothing stored)
    "finder.guess_sample": {"pos": set(), "flags": {"--sic": _choice(*CH_CODES), "--n": _int(1, 50),
                                                    "--seed": _int(1, 1000),
                                                    "--slug-only": None}},   # LEAD3: F1 spot-check material
    "finder.cc_files": {"pos": set(), "flags": {"--report": None, "--portal": _choice("fixflo", "dwellant", "all"),
                                                "--sample": _int(0, 40), "--crawl": CRAWL}},
    "forms.prefilter": {"pos": set(), "flags": {"--report": None}},     # agent 10: learned form success rates
    # Ray 16 Dec 04:30 ('firewall turns the bot around, check why'): refusals by class + plain-words resend results.
    # Read-only (messages / kv only, no network).
    "forms.firewall_report": {"pos": set(), "flags": {"--days": _int(1, 14)}},
    # BACKLOG 16 Dec ('site unreachable or blocks bots (blocked)'): READ-ONLY probe of a sample of those firms' home
    # pages with the checker's own client (same honest identity, robots.txt, per-site delay, nothing stored, no
    # second try at the same address). At most 40 firms.
    "tools.blockprobe": {"pos": set(), "flags": {"--limit": _int(1, 40), "--days": _int(1, 14), "--agents": None}},
    # Ray 16 Dec 04:30 ('no contact form found'): re-look at the sites skipped that way with the current finder.
    # READ-ONLY: loads their pages like the checker does (robots.txt, honest user agent), types / ticks / presses nothing,
    # stores nothing. At most 30 sites.
    "forms.formfind": {"pos": set(), "flags": {"--days": _int(1, 7), "--limit": _int(1, 30)}},
    # CONV1 16 Dec: what ONE failed form is made of (its controls, and what the bot's own list / choice finders see),
    # to fix our-side failures from the real page, not a guessed one. READ-ONLY like formfind: loads the form page the
    # way the forms lane does (robots.txt, honest user agent), types / ticks / sends nothing, stores nothing.
    "forms.outline": {"pos": set(), "flags": {"--message": _int(1, 99_999_999)}},
    "forms.retry_gate": {"pos": set(), "flags": {"--report": None}},    # CONV1: retries held back (read-only)
    # CONV1: the AI opening line for Ray to approve - 10 real examples, nothing stored or sent (its own $0.05 allowance)
    "outreach_mail.ai_line": {"pos": set(), "flags": {"--preview": None, "--n": _int(1, 10)}},
    # CONV1 (R3 live-chat card 1): chat widgets on firms without a usable form - page cache only, no network, no writes
    "tools.chatprobe": {"pos": set(), "flags": {"--report": None, "--examples": _int(1, 50)}},
    # SUPPLY1 16 Dec: email-lane firms looked at again with today's form finder. --report reads counts only; --sample
    # loads up to 30 waiting firms' pages like the checker does (robots.txt, honest user agent), stores nothing.
    # (No --undo / --apply here.)
    "forms.relook": {"pos": set(), "flags": {"--report": None, "--examples": _int(1, 30), "--sample": _int(1, 30)}},
    "checker.activity": {"pos": set(), "flags": {"--report": None}},  # still-alive check counts (read-only, agent 6)
    # INV4 (15 Dec investigation): bot vs 8-10 Dec Edge batch ack rates by website platform; page cache only, no network
    "tools.cohort_platforms": {"pos": set(), "flags": {"--days": _int(1, 14), "--list": None}},
    # INV4: the ONE entry that can submit a form - only to ConstFix's own website (hard-coded in the module), a fixed
    # TEST text, at most once per 20 h, nothing recorded as a contact. Without --send it is a dry run (no click).
    "forms.selftest": {"pos": set(), "flags": {"--send": None, "--confirm": _choice("OWN-SITE-TEST")}},
    "checker.potential": {"pos": set(), "flags": {"--report": None, "--top": _int(1, 100)}},  # IMP2d job potential (read-only)
    # INV2 (15 Dec, why so few auto-replies): read-only. ack_audit reads sales@ with BODY.PEEK on read-only folders;
    # ack_dns only does DNS lookups for the sites we sent forms to.
    "tools.ack_audit": {"pos": set(), "flags": {"--days": _int(1, 14), "--imap": None}},
    # IMP2c: dry run only (no --apply here) - stored replies an automated mail misread as a person
    "outreach_mail.reclassify": {"pos": set(), "flags": {"--days": _int(1, 90)}},
    "tools.ack_dns": {"pos": set(), "flags": {"--days": _int(1, 14), "--limit": _int(1, 300)}},
    "finder.ctlog": {"pos": set(), "flags": {"--report": None}},        # agent 10: CT new-website feed (read-only)
    "finder.new_blocks": {"pos": set(), "flags": {"--report": None}},   # IMP6: new block companies (read-only)
    # BLOCK1 16 Dec: self-managed residents' block companies - report, or --measure: up to --pages Companies House
    # advanced-search pages counted in memory + up to --sample own-website lookups (polite, nothing stored)
    "finder.rmc_self": {"pos": set(), "flags": {"--report": None, "--measure": None, "--pages": _int(1, 40),
                                                "--sample": _int(0, 60)}},
    "finder.rewatch": {"pos": set(), "flags": {"--report": None}},      # agent 10: 60-day re-watch (read-only)
    "forms.refind": {"pos": set(), "flags": {"--report": None}},        # FIND1: one more look at 'no form' firms (read-only)
    # SUPPLY-RECHECK 17 Dec: parked firms by recorded reason + today's static detection on the CACHED pages (no web
    # request); --sample N: a read-only browser look at N 'recheck' firms (nothing stored). No --apply / --undo here.
    "forms.parked": {"pos": set(), "flags": {"--report": None, "--no-cache-scan": None, "--sample": _int(1, 30)}},
    "finder.ico": {"pos": set(), "flags": {"--report": None}},          # read-only report (agent 6)
    # IMP6 16 Dec: registered providers of social housing - report, or fetch the gov.uk list to a temp file and count
    # (nothing stored; --ch = up to N exact-name Companies House searches, 1 per second)
    "finder.rsh": {"pos": set(), "flags": {"--report": None, "--measure": None, "--ch": _int(0, 250)}},
    # BLOCKB 16 Dec: Charity Commission housing charities - report, or the read-only measure (two register files to a
    # temp folder, counts per filter step, 20 example names; nothing stored)
    "finder.charities": {"pos": set(), "flags": {"--report": None, "--measure": None}},
    # R2 round 9 card D: Brave name look-ups for the Companies House pool - spends up to --n Brave searches, stores
    # nothing else (results are pointers; the hardened website proof decides)
    "finder.brave_pool": {"pos": set(), "flags": {"--measure": None, "--n": _int(1, 30)}},
    # BLOCKB 16 Dec: Co-operatives UK housing co-ops - report, or the read-only measure (the CSV to a temp folder)
    "finder.coops": {"pos": set(), "flags": {"--report": None, "--measure": None}},
    # BLOCKB 16 Dec: CQC care directory - report, or the read-only measure (the ODS to a temp folder, counts)
    "finder.cqc": {"pos": set(), "flags": {"--report": None, "--measure": None}},
    "finder.schools": {"pos": set(), "flags": {"--report": None, "--measure": None}},   # SOURCES: dry run only
    "finder.block_secretaries": {"pos": set(), "flags": {"--report": None, "--offices": _int(1, 150)}},  # SOURCES
    # BLOCKB P3 16 Dec: automatic outcomes (lead_outcomes) - read-only report
    "lead_outcomes": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 365)}},
    # IMP6 16 Dec: SafeAgent - report, or the read-only probe (robots, the terms' lines on automated use, one search)
    "finder.safeagent": {"pos": set(), "flags": {"--report": None, "--probe": None}},
    # SOURCE1 16 Dec: member-search registers (Property Redress Scheme, client money protection schemes) - report, or
    # the read-only probe: robots.txt as served, the search / legal links, terms lines on automated use, the search
    # page's forms + endpoints, one test search typed into the public search box of a headless browser (the calls it
    # makes, robots verdict per call, members per answer); throw-away cache, nothing stored
    "finder.member_search": {"pos": set(), "flags": {"--report": None, "--probe": None, "--no-browser": None,
                                                     "--register": _choice("prs", "cmp", "moneyshield"),
                                                     "--term": WORD}},
    # SOURCE1 16 Dec: council licence registers - read-only probe: catalogue searches (data.gov.uk, London Datastore)
    # with each dataset's publisher / licence / notes, and inside up to --files our-area CSV / XLSX files: columns,
    # rows, company holders / managers (company names only); throw-away files, nothing stored
    "finder.licensing": {"pos": set(), "flags": {"--probe": None, "--report": None, "--files": _int(0, 12),
                                                 "--councils": None}},
    # B4 16 Dec: council business-rates (NNDR) lists - read-only probe: catalogue searches + each London borough's own
    # site (sitemaps -> business-rates data / FOI pages, their re-use / 'not for marketing' sentences, files linked),
    # inside up to --files CSV / XLSX files: columns, company ratepayers only (counts, company names), nothing stored.
    # --part 1..3 = a third of the boroughs per run (each under the 10-minute limit); --council = one borough.
    # Barnet and Camden are never read. --report: what the (OFF) source loaded and why rows were left (read-only).
    # --check (B4 16 Dec): each file listed in limits finder.rates.files as the source reads it, what it gives (read-only)
    "finder.rates": {"pos": set(), "flags": {"--probe": None, "--report": None, "--check": None,
                                             "--files": _int(0, 12), "--part": _int(1, 3), "--council": WORD,
                                             "--names": None}},
    # IMP6 16 Dec: would the society / regulator registration-number proof confirm the housing providers still 'not
    # confirmed corporate'? Crawl cache only, read-only Companies House look-ups (at most --ch-max)
    "checker.society": {"pos": set(), "flags": {"--housing": None, "--limit": _int(1, 200), "--ch-max": _int(0, 100)}},
    "checker.records": {"pos": set(), "flags": {"--limit": _int(1, 5000)}},   # dry run only: no --apply here
    # B4 16 Dec: role words stored as first names (cleared nightly, kept in first_name_was) and firms whose only
    # addresses are valuations / sales / new-homes / careers / accounts inboxes (held) - read-only report
    "checker.contact_names": {"pos": set(), "flags": {"--report": None, "--examples": _int(1, 60)}},
    # B4 16 Dec: AI calls (OFF) - counts only (consent rows by state, calls by outcome, the reply gap); never a number.
    # No --test-calls here: calls are never placed from the diag channel.
    "voice.calls": {"pos": set(), "flags": {"--report": None}},
    "voice.quality": {"pos": set(), "flags": {"--report": None, "--n": _int(1, 50)}},   # HUMAN-D: how human calls sound
    # V4-TTD 17 Dec: sets kv voice.reresolve only (the voice-agent re-checks Sarah's ElevenLabs voice) + prints it
    "voice.reresolve": {"pos": set(), "flags": {"--report": None}},
    # PHONE-AUDIO 17 Dec: Grace's voice presets rendered (cached; at most --max-credits ElevenLabs credits a run),
    # put through a G.711 phone line and measured (LUFS, level, peak, clipping, hiss) - numbers only, never a key
    "voice.phonecheck": {"pos": set(), "flags": {"--report": None, "--max-credits": _int(100, 5000)}},
    # HEARING-10 17 Dec: the hearing bench - fixed synthetic caller lines (robot voices, G.711) heard by each option
    # (local whisper, Scribe realtime / batch, Deepgram only with its key); never dials; hosted audio capped per run
    # (~25 min, cents); --run asks the voice-agent to start it (background), --report prints the last result
    "voice.hearbench": {"pos": set(), "flags": {"--report": None, "--run": None, "--set": _choice(
        "quick", "local", "hosted", "full"), "--clean-only": None, "--lines": _int(5, 80), "--wait": _int(0, 540),
        "--rescore": None, "--detail": _choice("trade", "firm", "email", "number", "short", "open")}},
    # SIM 17 Dec: Sarah's words against scripted callers - text only, a throwaway database with one made-up row, never
    # dials or emails; model spend on the live database (cap), at most 120 model calls and one run per 15 min
    "voice.simulate": {"pos": set(), "flags": {"--report": None, "--max-calls": _int(1, 120), "--persona": _choice(
        "all", "tests", "managers", "test1", "test2", "test3", "test4", "test5", "test6", "test7", "receptionist",
        "friendly", "fixflo", "procurement", "notinterested", "listen", "call9", "garbled", "confused", "busy",
        "silent")}},
    # LATENCY 17 Dec: how fast the model / voice answer (made-up firm and call; ~$0.01 a round on the AI cap, at most
    # 5 rounds, one run per 10 min; a few hundred ElevenLabs characters); prints numbers only, never a key or number
    "voice.latency": {"pos": set(), "flags": {"--report": None, "--n": _int(1, 5)}},
    # LOOPBACK 17 Dec: Sarah rings the robot test caller (never a real number: Local/<id>@constfix-robot or, when Ray
    # turns it on, our own number back in), on its own database (never leads / attempts), capped per day in limits
    # voice.loopback (calls, ElevenLabs characters, Telnyx £); waits up to --wait s and prints the scores + credits.
    # --max-calls 0 = the stored results only
    "voice.loopback": {"pos": set(), "flags": {"--report": None, "--max-calls": _int(0, 10), "--persona": _choice(
        "all", "core", "quick", "silent", "hello_first", "busy", "who_is_this", "are_you_ai", "interested_email",
        "no_thanks", "talks_over", "echo", "noise", "llm", "game", "bughunt", "decider", "hold"),
        "--mode": _choice("local", "telnyx"),
        "--v4": None, "--wait": _int(0, 540), "--grace": None, "--summary": None, "--day": DATE,
        "--since-id": _int(1, 9_999_999), "--call": _int(1, 9_999_999), "--bugs": None,
        "--archive": None}},   # SARAH-TEACH: --archive [--since-id N] - every robot call + Ray's test calls, compact   # BUG-HUNT: --bugs table          # LOOPBACK4: one call by id                                        # LOOPBACK3: one release's calls   # SCALE: --summary [--day]
    # SARAH-CALIBRATE 18 Dec: the naturalness judge's scale - --calibrate N runs the judge (robot model, inside the robot
    # day budget) on N real exchanges + N re-scores of recent robot calls (N <= 20, ~$0.002 a judge call, one run per
    # judge version per 12 h); --report alone prints the last result for free
    # + --score-test-calls N: Ray's own test calls on the same judge (read-only on voice_calls, N <= 10, ~$0.002 each,
    # each call judged once per judge version)
    "voice.robot_natural": {"pos": set(), "flags": {"--report": None, "--calibrate": _int(1, 20),
                                                    "--score-test-calls": _int(1, 10)}},
    # BRAIN 18 Dec: Opus prep + coach - read-only report (briefs, ready-before-answer, carry notes live, cost per call,
    # spend per day, the robot A/B, lessons for the agents); never calls a model, never changes anything
    "voice.brain": {"pos": set(), "flags": {"--report": None, "--since-id": _int(1, 9_999_999)}},
    # B4 16 Dec: rotation watch (rules W1-W3 over the 7-day rotation forms) - read-only numbers + which rule holds
    "rotation_watch": {"pos": set(), "flags": {"--report": None}},
    # BUG1: read-only - what the 'not a property business' / 'works abroad' rules would drop now (crawl cache, no AI)
    "checker.oddities": {"pos": set(), "flags": {"--report": None, "--status": _choice("verified", "contacted"),
                                                 "--limit": _int(1, 5000)}},
    # BUG1: read-only dry run of the one-time re-judge of verified, never-contacted firms (crawl cache, no AI; no
    # --undo / --apply here)
    "checker.rejudge": {"pos": set(), "flags": {"--report": None, "--limit": _int(1, 5000), "--examples": _int(1, 50)}},
    # BUG1: read-only dry run of the stored proof-level re-judge (no --undo / --apply here)
    "forms.proof_rejudge": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 30), "--examples": _int(1, 50)}},
    # IMP3: read-only - the last N hours' form failures grouped by what went wrong (no --db, nothing written)
    "tools.failure_report": {"pos": set(), "flags": {"--hours": _int(1, 168), "--top": _int(1, 30)}},
    # IMP3: read-only - AI spend this month, pace, the date the monthly cap would run out, spend by purpose
    "ai_guard": {"pos": set(), "flags": {"--report": None}},
    "checker.big_managers": {"pos": set(), "flags": {"--report": None}},   # IMP4: big block managers (read-only)
    # ENH1: read-only replay of the 'name+domain+postcode' PECR proof on recent PECR rejects (crawl cache only,
    # read-only Companies House look-ups capped by --ch-max); never changes anything
    # ENH1: read-only - past segment / 'property sourcing' rejects that are landlord companies / home managers now,
    # and verified finance-only firms (crawl cache only, no AI, no Companies House)
    "checker.landlords": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 14), "--examples": _int(1, 30)}},
    # ENH1: read-only - past 'mortgage broker / conveyancer' rejects judged again on their own pages (crawl cache)
    "checker.finance_legal": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 14)}},
    # ENH1: read-only - past area rejects decided again (crawl cache; --fetch-extra: one polite page per firm into a
    # throw-away cache, max 200, nothing stored)
    # ENH1: read-only - umbrella / membership bodies among verified-not-contacted firms and recent rejects (cache)
    "checker.umbrella": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 14), "--n": _int(1, 3000),
                                                 "--examples": _int(1, 30)}},
    "finder.quota": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 30)}},   # ENH1: source yield (read-only)
    "finder.agent_fold": {"pos": set(), "flags": {"--report": None, "--top": _int(1, 50)}},  # ENH1: agent fold (read-only)
    "finder.agent_relink": {"pos": set(), "flags": {"--report": None, "--top": _int(1, 80)}},  # LEAD3: lost agents (read-only)
    "finder.wrong_site": {"pos": set(), "flags": {"--report": None}},   # LEAD3: R6 / R7 wrong-site sweep (read-only)
    "finder.brave": {"pos": set(), "flags": {"--report": None}},   # LEAD3: what is kept from Brave results (read-only)
    "finder.slug_rerun": {"pos": set(), "flags": {"--report": None}},   # LEAD3 F1: re-run tiers (read-only)
    "finder.legal_relook": {"pos": set(), "flags": {"--report": None, "--measure": None, "--n": _int(1, 50),
                                                    "--tier": _choice("L1", "L2", "L3", "L4", "L5")}},
    "finder.relook": {"pos": set(), "flags": {"--report": None, "--measure": None, "--n": _int(1, 30)}},  # LEAD3
    "finder.claude_search": {"pos": set(), "flags": {"--report": None, "--probe": None, "--n": _int(1, 5)}},  # LEAD3
    # LEAD3: subcontract judge dry run on the last days' competitor rejects (crawl cache, no AI; <= 60 CH profiles)
    "checker.subcontract": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 30), "--top": _int(1, 100),
                                                    "--ch-max": _int(0, 60)}},
    "checker.area": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 14), "--examples": _int(1, 30),
                                             "--fetch-extra": None, "--misses": None}},
    # --fetch-extra: at most one more page per firm (max 200), politely, into a throw-away cache (nothing stored)
    "checker.namepostcode": {"pos": set(), "flags": {"--report": None, "--days": _int(1, 14), "--n": _int(1, 2000),
                                                     "--ch-max": _int(1, 3000), "--examples": _int(1, 30),
                                                     "--no-postcode-only": None, "--fetch-extra": None,
                                                     "--agents": None}},
}
SERVICES = ("leadbot", "webapp", "settings", "caddy", "voice-agent", "asterisk")
# B6 16 Dec (voice-agent crash loop): voice-agent and asterisk may be read via `logs`. They never print the SIP / ARI
# password or an API key (checked: the voice code logs only exception type names; ARI auth is HTTP Basic, not in the
# URL), but a call's phone number reaches a log line - httpx's INFO request log of the ARI originate URL
# (?endpoint=PJSIP/+44...&callerId=+44...) and Asterisk's own channel names. The project never logs a called number
# (voice/calls.py), so core.redact below masks phone numbers from ALL diag output before it is pushed.
BUILTINS = ("ps", "status", "df", "uptime", "free", "version", "nproc", "stats", "firewall", "listening",
            "sipreg", "sipcontacts", "asterisklog")   # TC1 17 Dec: why an AI call never rang (read-only)   # nproc / stats: SPEED1 16 Dec,
# CPUs of the server and each container's CPU / memory right now (read-only, no arguments)
SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.,:=/@%+-]{1,120}$")
BAD_CHARS = re.compile(r"[;|&$`<>\\(){}\[\]!*?~\"']")
SQL_FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|"
                           r"ANALYZE|BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|load_extension|writefile|readfile|"
                           r"fts3_tokenizer)\b", re.I)
DURATION = re.compile(r"^(\d{1,4})([mh])$")
GREP_OK = re.compile(r"^[A-Za-z0-9 _|.:'-]{1,80}$")
MAX_LINES = 25


@dataclass
class Cmd:
    kind: str                      # module | logs | sql | shot | builtin
    args: list[str] = field(default_factory=list)
    text: str = ""                 # sql statement / grep pattern
    line: str = ""

    def argv(self, compose: list[str]) -> list[str] | None:
        """The exact argv to run (no shell). sql/shot/builtin status are done in Python by the updater."""
        if self.kind == "module":
            return compose + ["exec", "-T", "leadbot", "python", "-m", "leadbot." + self.args[0], *self.args[1:]]
        if self.kind == "logs":
            return compose + ["logs", "--no-color", *self.args]
        if self.kind == "builtin":
            return {"ps": compose + ["ps"], "df": ["df", "-h", "/"], "uptime": ["uptime"], "free": ["free", "-m"],
                    "nproc": ["nproc"],
                    "stats": ["docker", "stats", "--no-stream", "--format",
                              "{{.Name}} cpu {{.CPUPerc}} mem {{.MemUsage}} ({{.MemPerc}}) pids {{.PIDs}}"],
                    # B4 16 Dec (AI calls): is a host firewall active, and what listens (SIP 5062, RTP 10000-10100)
                    "firewall": ["ufw", "status", "verbose"], "listening": ["ss", "-lntup"],
                    # TC1 17 Dec: the line's registration and contact status, and Asterisk's own log (call
                    # progress, hang-up causes). No passwords are printed; numbers are masked by redact.
                    "sipreg": compose + ["exec", "-T", "asterisk", "asterisk", "-rx", "pjsip show registrations"],
                    "sipcontacts": compose + ["exec", "-T", "asterisk", "asterisk", "-rx", "pjsip show contacts"],
                    "asterisklog": compose + ["exec", "-T", "asterisk", "tail", "-n", "150",
                                              "/var/log/asterisk/messages"],
                    }.get(self.args[0])
        return None


def _validate_value(v: str, rule) -> bool:
    if rule == WORD:
        return bool(re.fullmatch(r"[a-z_]{1,30}", v))
    if rule == CRAWL:
        return bool(re.fullmatch(r"CC-MAIN-20\d\d-\d\d", v))
    if rule == DATE:
        return bool(re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", v))
    if isinstance(rule, tuple) and rule and rule[0] == "choice":
        return v in rule[1]
    if isinstance(rule, tuple) and rule and rule[0] == "int":
        if not re.fullmatch(r"\d{1,6}", v):
            return False
        return rule[1] <= int(v) <= rule[2]
    return False


def _module_cmd(mod: str, rest: list[str], line: str) -> Cmd:
    spec = MODULES.get(mod)
    if spec is None:
        raise RequestRejected(f"module not allowed: {mod}")
    out, i = [mod], 0
    while i < len(rest):
        tok = rest[i]
        if tok.startswith("--"):
            name, _, inline = tok.partition("=")
            if name not in spec["flags"]:
                raise RequestRejected(f"{mod}: option not allowed: {name}")
            rule = spec["flags"][name]
            if rule is None:
                if inline:
                    raise RequestRejected(f"{mod}: {name} takes no value")
                out.append(name)
            else:
                val = inline or (rest[i + 1] if i + 1 < len(rest) else "")
                if not inline:
                    i += 1
                if not _validate_value(val, rule):
                    raise RequestRejected(f"{mod}: bad value for {name}: {val!r}")
                out += [name, val]
        else:
            if tok not in spec["pos"]:
                raise RequestRejected(f"{mod}: argument not allowed: {tok!r}")
            out.append(tok)
        i += 1
    return Cmd("module", out, line=line)


def _logs_cmd(rest: list[str], line: str) -> Cmd:
    if not rest or rest[0] not in SERVICES:
        raise RequestRejected("logs: service must be one of " + ", ".join(SERVICES))
    svc, since, tail, grep, i = rest[0], "30m", "400", "", 1
    while i < len(rest):
        tok, val = rest[i], (rest[i + 1] if i + 1 < len(rest) else "")
        if tok == "--since":
            m = DURATION.match(val)
            if not m or (m.group(2) == "h" and int(m.group(1)) > 48) or (m.group(2) == "m" and int(m.group(1)) > 2880):
                raise RequestRejected(f"logs: bad --since {val!r} (e.g. 30m, 6h; max 48h)")
            since = val
        elif tok == "--tail":
            if not re.fullmatch(r"\d{1,5}", val) or not 1 <= int(val) <= 5000:
                raise RequestRejected(f"logs: bad --tail {val!r} (1-5000)")
            tail = val
        elif tok == "--grep":
            raise RequestRejected("logs: put --grep last, as: --grep pattern words")
        else:
            raise RequestRejected(f"logs: option not allowed: {tok!r}")
        i += 2
    return Cmd("logs", ["--since", since, "--tail", tail, svc], text=grep, line=line)


def parse_request(text: str) -> list[Cmd]:
    """diag/requests/<id>.sh -> commands. One command per line, '#' comments. Accepted lines:
         leadbot <module> [args]            (or the full 'docker compose exec -T leadbot python -m leadbot.<module> ...')
         logs <service> [--since 30m] [--tail 400] [--grep words|more]
         sql: SELECT ...                    (one read-only statement; the database is opened read-only)
         shot <message id>                  (that form's proof picture, as a file next to the result)
         ps | status | df | uptime | free | version | nproc | stats | firewall | listening
       Anything else -> RequestRejected (the whole request is refused; nothing runs)."""
    cmds: list[Cmd] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("sql:"):
            stmt = line[4:].strip().rstrip(";").strip()
            if not re.match(r"^(SELECT|WITH)\b", stmt, re.I):
                raise RequestRejected("sql: only SELECT / WITH statements")
            if ";" in stmt or SQL_FORBIDDEN.search(stmt):
                raise RequestRejected("sql: one read-only statement only")
            cmds.append(Cmd("sql", text=stmt, line=line))
            continue
        grep = ""
        if " --grep " in f" {line} ":
            line_main, _, grep = line.partition("--grep")
            grep = grep.strip()
            if not GREP_OK.match(grep):
                raise RequestRejected("logs: --grep may use letters, digits, spaces and | . : _ - only")
            line = line_main.strip()
        if BAD_CHARS.search(line):
            raise RequestRejected(f"characters not allowed in: {raw.strip()[:80]!r}")
        try:
            toks = shlex.split(line)
        except ValueError as e:
            raise RequestRejected(f"can't read line: {e}") from None
        if any(not SAFE_TOKEN.match(t) for t in toks):
            raise RequestRejected(f"token not allowed in: {raw.strip()[:80]!r}")
        full = ["docker", "compose", "exec", "-T", "leadbot", "python", "-m"]
        if toks[:7] == full and len(toks) > 7 and toks[7].startswith("leadbot."):
            toks = ["leadbot", toks[7][len("leadbot."):], *toks[8:]]
        if toks[:3] == ["docker", "compose", "logs"]:
            toks = ["logs", *[t for t in toks[3:] if t != "--no-color"]]
        head = toks[0]
        if grep and head != "logs":
            raise RequestRejected("--grep only works with logs")
        if head == "leadbot" and len(toks) >= 2:
            cmds.append(_module_cmd(toks[1], toks[2:], raw.strip()))
        elif head == "logs":
            c = _logs_cmd(toks[1:], raw.strip())
            c.text = grep
            cmds.append(c)
        elif head == "shot" and len(toks) == 2 and re.fullmatch(r"\d{1,9}", toks[1]):
            cmds.append(Cmd("shot", [toks[1]], line=raw.strip()))
        elif head in BUILTINS and len(toks) == 1:
            cmds.append(Cmd("builtin", [head], line=raw.strip()))
        else:
            raise RequestRejected(f"command not allowed: {raw.strip()[:80]!r}")
        if len(cmds) > MAX_LINES:
            raise RequestRejected(f"at most {MAX_LINES} commands per request")
    if not cmds:
        raise RequestRejected("empty request")
    return cmds


REQUEST_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_-]{0,63})\.sh$")


def request_id(filename: str) -> str | None:
    if ".." in filename:
        return None
    m = REQUEST_NAME.match(filename.rsplit("/", 1)[-1])
    return m.group(1) if m else None


# ---------------------------------------------------------------- redaction
REDACT = [
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer <redacted>"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"), "<telegram-token>"),
    (re.compile(r"(?i)\b(bot)(\d{8,10}:)[A-Za-z0-9_-]{30,}"), r"\1<telegram-token>"),
    (re.compile(r"(?i)((?:api[_-]?key|token|secret|password|passwd|authorization|app[_-]?password|x-assist-key)"
                r"[\"']?\s*[:=]\s*[\"']?)(?!Bearer <redacted>)[^\s\"',;]+"), r"\1<redacted>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "<api-key>"),
    (re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}\b"), "<github-token>"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "<private-key>"),
    (re.compile(r"\b[a-z]{4} [a-z]{4} [a-z]{4} [a-z]{4}\b"), "<app-password?>"),
    # phone numbers (voice-agent / asterisk logs; a called number is never logged - voice/calls.py): E.164 with an
    # optional separator, UK national (0 + 10 digits), intl00, and any bare 11-15 digit run. IP octets (dotted) and
    # small numbers (ports, line numbers, HTTP codes, 8-digit company numbers) are left alone.
    (re.compile(r"\+\d[\d().-]{6,}\d"), "<phone>"),
    (re.compile(r"(?<!\d)(?:0\d{9,11}|00\d{9,13}|\d{11,15})(?!\d)"), "<phone>"),
]


def redact(text: str) -> str:
    for rx, rep in REDACT:
        text = rx.sub(rep, text)
    return text
