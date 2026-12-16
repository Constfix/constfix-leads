"""Read-only data-quality audit. Run on the server:

    docker compose exec -T leadbot python -m leadbot.audit            # plain lines, PASS/WARN per check
    docker compose exec -T leadbot python -m leadbot.audit --strict   # exit 1 if anything is WARN

Opens the database read-only (query_only) and never touches the web: homepages are read from the fetcher's cache.
Each check prints PASS/WARN with a count and up to 5 examples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from .checker import rules
from .db import norm_domain

EXAMPLES = 5
PARKED = re.compile(r"(?i)domain (?:name )?(?:is|may be) for sale|buy this domain|this domain (?:is|has been) "
                    r"(?:parked|registered)|parked (?:free|domain)|sedoparking|hugedomains|dan\.com|afternic|"
                    r"domain has expired|account (?:has been )?suspended|future home of|website coming soon|"
                    r"under construction|index of /|default web site page|it works!|welcome to nginx|"
                    r"apache2 (?:ubuntu|debian) default page|godaddy|this site can.t be reached")
TINY_TEXT = 300          # characters of visible text: less than this is not a real firm's homepage


class RODB:
    """The few read helpers the checks need, on a read-only connection."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        try:
            self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=30)
        except sqlite3.OperationalError:
            self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA query_only=ON")          # belt and braces: no writes possible

    def all(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchall()

    def one(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql, params=(), default=None):
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return default if r is None or r[0] is None else r[0]

    def kv_get(self, key, default=None):
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return r["value"] if r else default

    def history_for(self, domains, name):
        """Read-only twin of DB.history_for (the gate's touches() uses it): domain or shared name variant. Rows the
        bot hasn't given a name key yet are matched in Python instead of being written."""
        names = rules.name_variants(name or "")
        doms = [d for d in dict.fromkeys(domains) if d]
        cols = {r["name"] for r in self.all("PRAGMA table_info(contact_history)")}
        parts, params = [], []
        if doms:
            parts.append(f"SELECT * FROM contact_history WHERE domain IN ({','.join('?' * len(doms))})")
            params += doms
        if names and "name_key" in cols:
            q = ",".join("?" * len(names))
            parts.append(f"SELECT * FROM contact_history WHERE name_key IN ({q})")
            params += names
            if "name_key2" in cols:
                parts.append(f"SELECT * FROM contact_history WHERE name_key2 IN ({q})")
                params += names
        rows = {r["id"]: r for r in (self.all(" UNION ".join(parts), params) if parts else [])}
        if names:
            todo = ("SELECT * FROM contact_history WHERE firm_name IS NOT NULL AND name_key IS NULL"
                    if "name_key" in cols else "SELECT * FROM contact_history WHERE firm_name IS NOT NULL")
            want = set(names)
            for r in self.all(todo):
                if r["id"] not in rows and want & set(rules.name_variants(r["firm_name"] or "")):
                    rows[r["id"]] = r
        return [rows[k] for k in sorted(rows)]

    def is_suppressed(self, kind, value):
        if not value:
            return False
        v = value.strip().lower()
        if kind == "domain":
            v = norm_domain(v) or v
        return self.one("SELECT 1 FROM suppression WHERE kind=? AND value=? AND COALESCE(cleared, '')=''",
                        (kind, v)) is not None


class Result:
    def __init__(self, n: int, title: str):
        self.n, self.title = n, title
        self.count = 0
        self.examples: list[str] = []
        self.note = ""
        self.warn = False
        self.count_is_problem = True       # False: the count is a volume (check 5), only `warn` makes it WARN

    @property
    def is_warn(self) -> bool:
        return self.warn or (self.count_is_problem and self.count > 0)

    def add(self, text: str) -> None:
        self.count += 1
        if len(self.examples) < EXAMPLES:
            self.examples.append(text)

    def lines(self) -> list[str]:
        status = "WARN" if self.is_warn else "PASS"
        head = f"[{status}] {self.n}. {self.title}: {self.count}"
        out = [head + (f" · {self.note}" if self.note else "")]
        out += [f"      - {e}" for e in self.examples]
        if self.count_is_problem and self.count > len(self.examples):
            out.append(f"      … and {self.count - len(self.examples)} more")
        return out


def _f(r) -> str:
    return f"{(r['name'] or '')[:40]} ({r['domain']})"


def _phones(v) -> set[str]:
    from .hygiene import norm_phone
    try:
        return {p for p in (norm_phone(x) for x in json.loads(v or "[]")) if p}
    except ValueError:
        return set()


# ------------------------------------------------------------------ checks
def check_suppressed_verified(db) -> Result:
    from .hygiene import ClientGuard, guard_names
    r = Result(1, "Verified firms on a do-not-contact list or matching a client (must be 0)")
    guard = ClientGuard(guard_names(SimpleNamespace(db=db)))
    for f in db.all("SELECT * FROM firms WHERE status='verified'"):
        why = rules.suppressed_domain(db, f["domain"], norm_domain(f["website"]), norm_domain(f["form_url"]))
        if why:
            r.add(f"{_f(f)}: domain {why} is suppressed")
            continue
        hit = guard.match(f["name"], f["domain"])
        if hit:
            r.add(f"{_f(f)}: {hit[1]} matches {hit[0]}")
    return r


def check_unmarked_dups(db) -> Result:
    from .hygiene import norm_company_no, site_key
    r = Result(2, "Verified/contacted firms that share a website, company number or phone (dups not yet marked)")
    groups: dict[tuple, list] = defaultdict(list)
    for f in db.all("SELECT id, name, domain, website, company_no, phones FROM firms "
                    "WHERE status IN ('verified','contacted')"):
        keys = {("website", site_key(d)) for d in (f["domain"], f["website"])} - {("website", None)}
        no = norm_company_no(f["company_no"])
        if no:
            keys.add(("company", no))
        keys |= {("phone", p) for p in _phones(f["phones"])}
        for k in keys:
            groups[k].append(f)
    seen: set[frozenset] = set()
    firms = 0
    for (kind, key), members in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        ids = frozenset(m["id"] for m in members)
        if len(ids) < 2 or ids in seen or (kind == "phone" and len(ids) > 4):
            continue
        seen.add(ids)
        firms += len(ids)
        r.add(f"same {kind} {key}: " + ", ".join(_f(m) for m in members[:3]))
    r.note = f"{firms} firms" if r.count else ""
    return r


def check_form_ready(db) -> Result:
    from .checker.check import usable_form
    r = Result(3, "Form-ready firms with no form_url, a CAPTCHA noted, or not a general enquiry form")
    for f in db.all("SELECT * FROM firms WHERE status='verified' AND channel='form'"):
        try:
            notes = json.loads(f["form_notes"] or "{}")
        except ValueError:
            notes = {}
        if not f["form_url"]:
            r.add(f"{_f(f)}: no form_url")
        elif notes.get("captcha"):
            r.add(f"{_f(f)}: CAPTCHA noted ({', '.join(notes.get('captcha_kind') or ['yes'])})")
        elif notes.get("form_kind") not in (None, "general") and not notes.get("unknown_js"):
            r.add(f"{_f(f)}: form_kind '{notes.get('form_kind')}'")
        elif not usable_form(notes):
            r.add(f"{_f(f)}: form not usable ({', '.join(k for k in ('no_solicitation', 'resident_repair_form', 'careers') if notes.get(k)) or 'see notes'})")
    return r


def check_sent_but_verified(db) -> Result:
    r = Result(4, "Firms with sends but status still 'verified'")
    for f in db.all(
            "SELECT f.*, MAX(m.sent_at) last FROM firms f JOIN messages m ON m.firm_id=f.id "
            "WHERE f.status='verified' AND m.sent_at IS NOT NULL AND (m.status='sent' OR "
            "(m.channel='form' AND m.status IN ('failed','sending','sent_unconfirmed'))) GROUP BY f.id"):
        r.add(f"{_f(f)}: last send {f['last']}")
    return r


def check_ray_sync(db, today: date) -> Result:
    r = Result(5, "Ray's own emails synced (domains per day, last 14 days)")
    r.count_is_problem = False
    rows = {x["d"]: x["n"] for x in db.all(
        "SELECT contacted_on d, COUNT(*) n FROM contact_history WHERE source='ray_sent' AND contacted_on>=? "
        "GROUP BY contacted_on", ((today - timedelta(days=13)).isoformat(),))}
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    r.note = " ".join(f"{d.strftime('%d/%m')}:{rows.get(d.isoformat(), 0)}" for d in days)
    ok_at = db.kv_get("ray_sync:ok_at")
    weekdays = [d for d in days[:-1] if d.weekday() < 5][-2:]       # the last two full weekdays
    if not ok_at:
        r.warn = True
        r.examples.append("ray_sync has never finished a run")
    else:
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(ok_at)
            if age > timedelta(hours=6):
                r.warn = True
                r.examples.append(f"last successful sync {ok_at[:16]} ({int(age.total_seconds() // 3600)} h ago)")
        except ValueError:
            pass
    if weekdays and all(rows.get(d.isoformat(), 0) == 0 for d in weekdays):
        r.warn = True
        r.examples.append("no rows for the last two weekdays: is Ray's Sent mail being read?")
    # the sales@ inbox scan (firms that asked Ray to stop; people who answered him)
    stops = db.scalar("SELECT COUNT(*) FROM suppression WHERE source='ray_inbox' AND kind='domain'") or 0
    replied = db.scalar("SELECT COUNT(DISTINCT domain) FROM contact_history WHERE source='ray_inbox'") or 0
    r.note += f" · inbox: {stops} firms asked Ray to stop, {replied} domains answered him"
    inbox_at = db.kv_get("ray_inbox:ok_at")
    if ok_at and not inbox_at:
        r.warn = True
        r.examples.append("the sales@ inbox scan has never finished a run")
    elif inbox_at:
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(inbox_at)
            if age > timedelta(hours=6):
                r.warn = True
                r.examples.append(f"last inbox scan {inbox_at[:16]} ({int(age.total_seconds() // 3600)} h ago)")
        except ValueError:
            pass
    r.count = sum(rows.values())
    return r


def check_ray_vs_form_ready(db, today: date) -> Result:
    r = Result(6, "Domains Ray emailed in the last 30 days that are also form-ready (should be 0)")
    since = (today - timedelta(days=30)).isoformat()
    rows = db.all(
        "SELECT f.name, f.domain, MAX(h.contacted_on) last, COUNT(*) n FROM firms f JOIN contact_history h "
        "ON h.domain=f.domain AND h.source='ray_sent' AND h.contacted_on>=? "
        "WHERE f.status='verified' AND f.channel='form' GROUP BY f.id ORDER BY n DESC, last DESC LIMIT 20", (since,))
    for f in rows:
        r.add(f"{_f(f)}: Ray emailed {f['n']}× (last {f['last']})")
    if rows:
        r.count = db.scalar(
            "SELECT COUNT(DISTINCT f.id) FROM firms f JOIN contact_history h ON h.domain=f.domain AND "
            "h.source='ray_sent' AND h.contacted_on>=? WHERE f.status='verified' AND f.channel='form'", (since,), 0)
        r.note = "the send gate blocks them for 30 days; they shouldn't sit in the form queue"
    return r


def check_facts(db) -> Result:
    r = Result(7, "Verified facts that look like boilerplate, people or addresses")
    for f in db.all("SELECT * FROM firms WHERE status IN ('verified','contacted') AND fact_text IS NOT NULL "
                    "AND fact_text!=''"):
        if rules.bad_fact(f["fact_text"]) or rules.bad_fact(f["fact_quote"] or ""):
            r.add(f"{_f(f)}: \"{f['fact_text'][:90]}\"")
    return r


def _cached(cache_dir: Path, url: str) -> dict | None:
    p = cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _visible(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html or "")
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def check_parked(db, cache_dir: Path | None) -> Result:
    r = Result(8, "Fake or parked websites (from cached homepages)")
    not_cached = 0
    for f in db.all("SELECT * FROM firms WHERE status IN ('verified','contacted','found') AND website IS NOT NULL"):
        page = None
        if cache_dir:
            for u in dict.fromkeys([f["website"], f["website"].rstrip("/") + "/", f["website"].rstrip("/")]):
                page = _cached(cache_dir, u)
                if page:
                    break
        if not page:
            not_cached += 1
            continue
        text = _visible(page.get("text") or "")
        m = PARKED.search(text[:4000])
        if m:
            r.add(f"{_f(f)} [{f['status']}]: says '{m.group(0)}'")
        elif len(text) < TINY_TEXT:
            r.add(f"{_f(f)} [{f['status']}]: homepage has only {len(text)} characters of text")
    r.note = f"{not_cached} homepages not in the cache (not checked)" if not_cached else ""
    return r


# ------------------------------------------------------------------ rotation readiness
def rotation_report(db, limits, today: date | None = None, days: int = 14) -> str:
    """Ray's 8-10 Dec form firms (source 'forms_used') before they come due: what will rotate, what won't and why,
    what is still unchecked, and how many are due per send day (natural due date / planned after the spread)."""
    from .checker.check import usable_form
    from .hygiene import natural_due
    today = today or datetime.now(timezone.utc).date()
    ctx = SimpleNamespace(db=db, limits=limits)
    rows = db.all("SELECT * FROM firms WHERE source='forms_used'")
    status = defaultdict(int)
    for f in rows:
        status[f["status"]] += 1
    will, unusable = [], defaultdict(int)
    for f in rows:
        if f["status"] not in ("verified", "contacted"):
            continue
        try:
            notes = json.loads(f["form_notes"] or "{}")
        except ValueError:
            notes = {}
        if not f["form_url"] or notes.get("captcha") or not usable_form(notes) or f["is_corporate"] != 1:
            why = ("CAPTCHA" if notes.get("captcha") else "no form" if not f["form_url"]
                   else "not corporate" if f["is_corporate"] != 1 else notes.get("form_kind") or "form not usable")
            unusable[why] += 1
            continue
        due = natural_due(ctx, f)
        if due is None:
            unusable["no earlier form / replied"] += 1
            continue
        will.append((f, due))
    reasons = db.all("SELECT COALESCE(reject_reason,'?') r, COUNT(*) n FROM firms WHERE source='forms_used' AND "
                     "status='rejected' GROUP BY 1 ORDER BY 2 DESC LIMIT 6")
    defer = {int(r["key"].split(":", 1)[1]): r["value"] for r in
             db.all("SELECT key, value FROM kv WHERE key LIKE 'rot_defer:%' AND value IS NOT NULL")}
    nat, plan = defaultdict(int), defaultdict(int)
    for f, due in will:
        d0 = max(due, today)
        nat[d0.isoformat()] += 1
        plan[max(d0.isoformat(), defer.get(f["id"], ""))] += 1
    lines = [f"Rotation readiness · Ray's 8-10 Dec forms · {today:%a %d %b %Y}",
             f"  Firms: {len(rows)} · will rotate (verified, usable form, no CAPTCHA): {len(will)} · "
             f"not checked yet: {status['found'] + status['checking']} · rejected: {status['rejected']} · "
             f"dup: {status['dup']} · excluded (client/group): {status['excluded']} · "
             f"other: {sum(v for k, v in status.items() if k not in ('found', 'checking', 'rejected', 'dup', 'excluded', 'verified', 'contacted'))}"]
    if unusable:
        lines.append("  Verified but won't rotate: " + ", ".join(f"{k} {v}" for k, v in
                                                              sorted(unusable.items(), key=lambda kv: -kv[1])))
    if reasons:
        lines.append("  Top rejection reasons: " + " · ".join(f"{r['n']}× {r['r'][:60]}" for r in reasons))
    span = [today + timedelta(days=i) for i in range(days)]
    lines.append("  Due per day (natural/planned): " + " ".join(
        f"{d.strftime('%d/%m')}:{nat.get(d.isoformat(), 0)}/{plan.get(d.isoformat(), 0)}" for d in span
        if d.weekday() < 5 or nat.get(d.isoformat()) or plan.get(d.isoformat())))
    later = sum(v for k, v in nat.items() if k > span[-1].isoformat())
    if later:
        lines.append(f"  Due after {span[-1]:%d %b}: {later}")
    lines.append(f"  Pushed back by the spread: {sum(1 for f, _ in will if f['id'] in defer)}")
    unchecked = status["found"] + status["checking"]
    lines.append(("[WARN] " if unchecked else "[PASS] ") +
                 (f"{unchecked} firms still to check before they can rotate" if unchecked
                  else "every 8-10 Dec firm has been checked"))
    return "\n".join(lines)


# ------------------------------------------------------------------ run
def run(db, cache_dir: Path | None = None, today: date | None = None) -> list[Result]:
    today = today or datetime.now(timezone.utc).date()
    return [check_suppressed_verified(db), check_unmarked_dups(db), check_form_ready(db),
            check_sent_but_verified(db), check_ray_sync(db, today), check_ray_vs_form_ready(db, today),
            check_facts(db), check_parked(db, cache_dir)]


def report(results: list[Result], db_path: str = "") -> str:
    lines = [f"ConstFix Leads data audit · {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · read-only"
             + (f" · {db_path}" if db_path else "")]
    for r in results:
        lines += r.lines()
    warn = sum(1 for r in results if r.is_warn)
    lines.append(f"Summary: {len(results) - warn} PASS, {warn} WARN")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.audit", description="Read-only data-quality audit.")
    ap.add_argument("section", nargs="?", default="checks", choices=("checks", "rotation", "all"),
                    help="checks (default): the 8 PASS/WARN checks · rotation: 8-10 Dec rotation readiness · all")
    ap.add_argument("--db", help="database path (default: the bot's)")
    ap.add_argument("--cache", help="fetcher cache folder (default: the bot's)")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any check is WARN")
    a = ap.parse_args(argv)
    from .config import load_settings
    from .limits import Limits
    st = load_settings()
    if a.db:
        db_path, cache = Path(a.db), Path(a.cache) if a.cache else None
    else:
        db_path, cache = st.db_path, Path(a.cache) if a.cache else st.cache_dir
    db = RODB(db_path)
    bad = False
    if a.section in ("checks", "all"):
        results = run(db, cache if cache and cache.exists() else None)
        print(report(results, str(db_path)))
        bad = any(r.is_warn for r in results)
    if a.section in ("rotation", "all"):
        text = rotation_report(db, Limits(st.limits_path))
        print(text)
        bad = bad or "[WARN]" in text
    return 1 if (a.strict and bad) else 0


if __name__ == "__main__":
    sys.exit(main())
