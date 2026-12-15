"""Read-only numbers for Ray's dashboard. Every query runs on a connection opened with mode=ro + query_only, so the
dashboard can never change the bot's data. Each section is computed on its own: one failing section shows an error
card instead of breaking the page. Nothing secret is ever selected (no passwords, keys, tokens, email bodies)."""
from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
NOT_REAL = ("bounce", "ooo", "autoack", "newsletter")
LEAD_CATS = ("approved", "job", "interested", "price", "certs", "call", "keep_on_file", "question", "other")
POSITIVE = ("interested", "job", "price", "certs", "call", "approved")
COLD_KINDS = ("first", "followup", "rotation", "prospect")
BRAVE_FREE_PER_MONTH = 1000
CAT_LABEL = {"approved": "Approved us", "job": "Job request", "interested": "Interested", "price": "Price question",
             "certs": "Certificates asked", "call": "Call asked", "keep_on_file": "Keep on file",
             "question": "Question", "other": "Reply", "stop": "Asked to stop", "complaint": "Complaint"}


def connect_ro(path: str | Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=10, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    return c


def utc_str(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def day_bounds(day: date) -> tuple[str, str]:
    nxt = day + timedelta(days=1)
    return (utc_str(datetime(day.year, day.month, day.day, tzinfo=UK)),
            utc_str(datetime(nxt.year, nxt.month, nxt.day, tzinfo=UK)))


def uk_day(utc: str | None) -> date | None:
    if not utc:
        return None
    try:
        return datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK).date()
    except ValueError:
        return None


def uk_time(utc: str | None) -> str:
    if not utc:
        return ""
    try:
        d = datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK)
    except ValueError:
        return utc[:16]
    return d.strftime("%d %b %H:%M")


def _lim(limits: dict, *keys, default=None):
    v = limits
    for k in keys:
        if not isinstance(v, dict) or k not in v:
            return default
        v = v[k]
    return v


def _scalar(c, sql, params=(), default=0):
    r = c.execute(sql, params).fetchone()
    return default if r is None or r[0] is None else r[0]


def _kv(c, key, default=None):
    try:
        r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    except sqlite3.Error:
        return default
    return default if r is None or r[0] is None else r[0]


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def mask_email(addr: str | None) -> str:
    """seed inboxes are ours, but keep them out of screenshots: adz***@gmail.com."""
    if not addr or "@" not in addr:
        return addr or ""
    local, dom = addr.split("@", 1)
    return f"{local[:3]}***@{dom}"


def short_reason(r: str | None) -> str:
    r = (r or "unknown").strip()
    r = re.sub(r"\s*\(.*$", "", r)
    r = re.split(r":\s", r, maxsplit=1)[0]
    return r[:60] or "unknown"


# ------------------------------------------------------------------ sections
def meta(c, limits, now: datetime, dry_run: bool) -> dict:
    last = _scalar(c, "SELECT MAX(value) FROM kv WHERE key LIKE 'job_last:%'", default=None)
    return {"dry_run": dry_run, "generated": now.strftime("%a %d %b %H:%M"),
            "paused": _kv(c, "paused") == "1", "forms_paused": _kv(c, "forms_paused") == "1",
            "last_activity": (last or "")[:16].replace("T", " ")}


def today(c, limits, now: datetime, dry_run: bool) -> dict:
    d = now.date()
    a, b = day_bounds(d)
    target = int(_lim(limits, "forms", "start_per_day", default=250))
    cap = target // 2 if _kv(c, "forms_cap_halved_on") == d.isoformat() else target
    sent_status = "dry_run" if dry_run else "sent"
    time_col = "created_at" if dry_run else "sent_at"
    forms = Counter()
    for r in c.execute(f"SELECT kind FROM messages WHERE channel='form' AND status=? AND {time_col}>=? AND "
                       f"{time_col}<?", (sent_status, a, b)):
        forms["rotation" if r["kind"] == "rotation" else "new"] += 1
    failed = _scalar(c, "SELECT COUNT(*) FROM messages WHERE channel='form' AND status='failed' AND "
                        "COALESCE(sent_at, created_at)>=? AND COALESCE(sent_at, created_at)<?", (a, b))
    emails = _scalar(c, f"SELECT COUNT(*) FROM messages WHERE channel='email' AND status=? AND {time_col}>=? "
                        f"AND {time_col}<? AND kind IN ({','.join('?' * len(COLD_KINDS))})",
                     (sent_status, a, b, *COLD_KINDS))
    per_wd = _lim(limits, "email", "sales_mailbox", "per_weekday", default={}) or {}
    email_cap = int(per_wd.get(now.weekday(), per_wd.get(str(now.weekday()), 0)) or 0)
    try:
        email_cap += int(_scalar(c, "SELECT SUM(daily_cap) FROM mailboxes WHERE kind='outreach' AND state!='stopped'"))
    except sqlite3.Error:
        pass
    replies = Counter(r["category"] or "other" for r in c.execute(
        "SELECT category FROM replies WHERE received_at>=? AND received_at<?", (a, b)) if r["category"] not in NOT_REAL)
    approvals = _scalar(c, "SELECT COUNT(*) FROM events WHERE type='approved' AND ts>=? AND ts<?", (a, b))
    stops = _scalar(c, "SELECT COUNT(*) FROM events WHERE type='opt_out' AND ts>=? AND ts<?", (a, b))
    complaints = replies.get("complaint", 0) + _scalar(
        c, "SELECT COUNT(*) FROM events WHERE type='form_complaint' AND ts>=? AND ts<?", (a, b))
    return {"forms": {"new": forms["new"], "rotation": forms["rotation"], "total": sum(forms.values()),
                      "target": target, "cap": cap, "failed": failed, "halved": cap < target},
            "emails": {"sent": emails, "cap": email_cap},
            "replies": {"total": sum(v for k, v in replies.items() if k not in ("stop", "complaint")),
                        "by_type": [{"type": CAT_LABEL.get(k, k), "n": v} for k, v in replies.most_common()]},
            "approvals": approvals, "stops": stops, "complaints": complaints,
            "counting": "would have sent (dry run)" if dry_run else "really sent"}


def forms_by_day(c, limits, now: datetime, dry_run: bool, days: int = 14) -> list[dict]:
    start = now.date() - timedelta(days=days - 1)
    a = day_bounds(start)[0]
    status, col = ("dry_run", "created_at") if dry_run else ("sent", "sent_at")
    buckets: dict[date, Counter] = defaultdict(Counter)
    for r in c.execute(f"SELECT kind, {col} AS t FROM messages WHERE channel='form' AND status=? AND {col}>=?",
                       (status, a)):
        day = uk_day(r["t"])
        if day:
            buckets[day]["rotation" if r["kind"] == "rotation" else "new"] += 1
    out = []
    for i in range(days):
        day = start + timedelta(days=i)
        out.append({"day": day.strftime("%d %b"), "dow": day.strftime("%a")[:2],
                    "new": buckets[day]["new"], "rotation": buckets[day]["rotation"]})
    return out


def spam_check(c, limits, now: datetime, dry_run: bool) -> dict:
    since = utc_str(now - timedelta(days=14))
    rows = c.execute("SELECT mailbox, seed, sent_at, checked_at, result FROM placement_tests WHERE sent_at>=? "
                     "ORDER BY sent_at DESC, id DESC LIMIT 200", (since,)).fetchall()
    per: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        per[r["mailbox"]][r["result"] or "pending"] += 1
    boxes = []
    for mb, cnt in per.items():
        last = next(r for r in rows if r["mailbox"] == mb)
        try:
            state = c.execute("SELECT state, reason FROM mailboxes WHERE address=?", (mb,)).fetchone()
        except sqlite3.Error:
            state = None
        boxes.append({"mailbox": mb, "inbox": cnt["inbox"], "spam": cnt["spam"], "missing": cnt["missing"],
                      "error": cnt["error"], "pending": cnt["pending"],
                      "last_result": last["result"] or "pending", "last_at": uk_time(last["sent_at"]),
                      "state": state["state"] if state else "active",
                      "state_reason": (state["reason"] if state else None) or ""})
    tests = [{"mailbox": r["mailbox"], "seed": mask_email(r["seed"]), "sent": uk_time(r["sent_at"]),
              "result": r["result"] or "pending"} for r in rows[:20]]
    return {"mailboxes": boxes, "tests": tests}


def _funnel(c, since: str, where: str = "", params: tuple = ()) -> dict:
    kinds = ",".join("?" * len(COLD_KINDS))
    firms = [r[0] for r in c.execute(
        f"SELECT DISTINCT m.firm_id FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.status='sent' "
        f"AND m.sent_at>=? AND m.kind IN ({kinds}) {where}", (since, *COLD_KINDS, *params))]
    if not firms:
        return {"contacted": 0, "replied": 0, "positive": 0, "approved": 0,
                "reply_rate": 0.0, "positive_rate": 0.0, "approved_rate": 0.0}
    ids = ",".join(str(int(i)) for i in firms)
    cats = defaultdict(set)
    for r in c.execute(f"SELECT firm_id, category FROM replies WHERE firm_id IN ({ids}) AND received_at>=?", (since,)):
        cats[r["firm_id"]].add(r["category"] or "other")
    replied = sum(1 for s in cats.values() if s - set(NOT_REAL))
    positive = sum(1 for s in cats.values() if s & set(POSITIVE))
    approved = _scalar(c, f"SELECT COUNT(*) FROM firms WHERE id IN ({ids}) AND status='approved'")
    n = len(firms)
    return {"contacted": n, "replied": replied, "positive": positive, "approved": approved,
            "reply_rate": _pct(replied, n), "positive_rate": _pct(positive, n), "approved_rate": _pct(approved, n)}


def success(c, limits, now: datetime, dry_run: bool) -> dict:
    out = {}
    for label, days in (("7d", 7), ("30d", 30)):
        since = utc_str(now - timedelta(days=days))
        segs = [r[0] or "unknown" for r in c.execute(
            "SELECT DISTINCT COALESCE(f.segment,'unknown') FROM messages m JOIN firms f ON f.id=m.firm_id "
            "WHERE m.status='sent' AND m.sent_at>=?", (since,))]
        out[label] = {
            "channels": {ch: _funnel(c, since, "AND m.channel=?", (ch,)) for ch in ("form", "email")},
            "segments": sorted(({"segment": s, **_funnel(c, since, "AND COALESCE(f.segment,'unknown')=?", (s,))}
                                for s in segs), key=lambda x: -x["contacted"]),
        }
    since = utc_str(now - timedelta(days=30))
    ab = []
    for r in c.execute("SELECT variant, COUNT(DISTINCT firm_id) n FROM messages WHERE channel='email' AND "
                       "status='sent' AND sent_at>=? AND variant IS NOT NULL GROUP BY variant ORDER BY variant",
                       (since,)):
        f = _funnel(c, since, "AND m.channel='email' AND m.variant=?", (r["variant"],))
        ab.append({"variant": r["variant"], "sent": r["n"], "reply_rate": f["reply_rate"],
                   "positive_rate": f["positive_rate"]})
    out["subjects"] = ab
    return out


def pipeline(c, limits, now: datetime, dry_run: bool) -> dict:
    status = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM firms GROUP BY status")}
    ready = {r[0] or "none": r[1] for r in c.execute(
        "SELECT channel, COUNT(*) FROM firms WHERE status='verified' GROUP BY channel")}
    since = utc_str(now - timedelta(days=7))
    reasons = Counter(short_reason(r[0]) for r in c.execute(
        "SELECT reject_reason FROM firms WHERE status='rejected' AND COALESCE(checked_at, updated_at)>=?", (since,)))
    sources = Counter((r[0] or "?").split(":")[0] for r in c.execute(
        "SELECT source FROM firms WHERE created_at>=?", (since,)))
    found_today = _scalar(c, "SELECT COUNT(*) FROM firms WHERE created_at>=?", (day_bounds(now.date())[0],))
    return {"by_status": status, "ready_forms": ready.get("form", 0), "ready_email": ready.get("email", 0),
            "found_today": found_today,
            "reject_reasons": [{"reason": k, "n": v} for k, v in reasons.most_common(8)],
            "sources_7d": [{"source": k, "n": v} for k, v in sources.most_common(6)]}


def leads(c, limits, now: datetime, dry_run: bool) -> dict:
    cats = ",".join("?" * len(LEAD_CATS))
    rows = c.execute(
        f"SELECT r.id, r.category, r.snippet, r.subject, r.received_at, r.handled, r.from_addr, f.name, f.domain "
        f"FROM replies r LEFT JOIN firms f ON f.id=r.firm_id WHERE r.category IN ({cats}) "
        f"ORDER BY r.id DESC LIMIT 20", LEAD_CATS).fetchall()
    replies = [{"firm": r["name"] or (r["from_addr"] or "").split("@")[-1], "domain": r["domain"] or "",
                "type": CAT_LABEL.get(r["category"], r["category"]), "cat": r["category"],
                "text": " ".join((r["snippet"] or r["subject"] or "").split())[:220],
                "when": uk_time(r["received_at"]), "handled": bool(r["handled"])} for r in rows]
    q = c.execute("SELECT kind, title, url, created_at FROM ray_queue WHERE status='open' ORDER BY id DESC LIMIT 40"
                  ).fetchall()
    counts = Counter(r["kind"] for r in c.execute("SELECT kind FROM ray_queue WHERE status='open'"))
    queue = [{"kind": r["kind"], "title": r["title"],
              "url": r["url"] if (r["url"] or "").startswith(("https://", "http://")) else "",
              "when": uk_time(r["created_at"])} for r in q]
    return {"replies": replies, "queue": queue, "queue_counts": dict(counts)}


def rotation(c, limits, now: datetime, dry_run: bool) -> dict:
    rot = int(_lim(limits, "forms", "rotation_days", default=14))
    today_ = now.date()
    last_touch = (
        "SELECT f.id, f.status, MAX("
        " COALESCE((SELECT MAX(substr(m.sent_at,1,10)) FROM messages m WHERE m.firm_id=f.id AND m.status='sent'),''),"
        " COALESCE((SELECT MAX(h.contacted_on) FROM contact_history h WHERE h.domain=f.domain "
        "           AND h.source!='forms_used:worked_not_sent'),'')) AS lt "
        "FROM firms f WHERE f.status IN ('verified','contacted') AND f.form_url IS NOT NULL AND f.is_corporate=1")
    due_today = due_tomorrow = waiting = 0
    cut_today = (today_ - timedelta(days=rot)).isoformat()
    cut_tomorrow = (today_ + timedelta(days=1) - timedelta(days=rot)).isoformat()
    for r in c.execute(last_touch):
        lt = r["lt"] or ""
        if not lt:
            continue
        if lt <= cut_today:
            due_today += 1
        elif lt <= cut_tomorrow:
            due_tomorrow += 1
        else:
            waiting += 1
    a, b = day_bounds(today_)
    status, col = ("dry_run", "created_at") if dry_run else ("sent", "sent_at")
    done_today = _scalar(c, f"SELECT COUNT(*) FROM messages WHERE channel='form' AND kind='rotation' AND status=? "
                            f"AND {col}>=? AND {col}<?", (status, a, b))
    st = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM firms GROUP BY status")}
    imported = _scalar(c, "SELECT COUNT(*) FROM firms WHERE source='forms_used'")
    checked = _scalar(c, "SELECT COUNT(*) FROM firms WHERE source='forms_used' AND status NOT IN ('found','checking')")
    return {"days": rot, "due_today": due_today, "due_tomorrow": due_tomorrow, "waiting": waiting,
            "sent_today": done_today, "crossed_off": {"approved": st.get("approved", 0), "dnc": st.get("dnc", 0),
                                                      "replied": st.get("replied", 0)},
            "past_forms": {"imported": imported, "checked": checked}}


def costs(c, limits, now: datetime, dry_run: bool) -> dict:
    month = utc_str(datetime(now.year, now.month, 1, tzinfo=UK))
    brave = int(_scalar(c, "SELECT SUM(units) FROM spend WHERE provider='brave' AND ts>=?", (month,)))
    brave_today = int(_scalar(c, "SELECT SUM(units) FROM spend WHERE provider='brave' AND ts>=?",
                              (day_bounds(now.date())[0],)))
    llm = float(_scalar(c, "SELECT SUM(cost_usd) FROM spend WHERE provider='llm' AND ts>=?", (month,), 0.0))
    paid = float(_scalar(c, "SELECT SUM(cost_usd) FROM spend WHERE provider!='llm' AND ts>=?", (month,), 0.0))
    return {"brave_used": brave, "brave_free": BRAVE_FREE_PER_MONTH,
            "brave_left": max(0, BRAVE_FREE_PER_MONTH - brave), "brave_today": brave_today,
            "ai_usd": round(llm, 2), "ai_cap_usd": float(_lim(limits, "llm", "monthly_cap_usd", default=5)),
            "paid_usd": round(paid, 2), "paid_cap_usd": float(_lim(limits, "budget", "default_monthly_usd", default=0))}


def deliverability(c, limits, now: datetime, dry_run: bool) -> dict:
    """The daily DNS/blocklist check (leadbot/deliverability.py, kv 'deliverability_last') + 14 days of spam checks."""
    import json
    raw = _kv(c, "deliverability_last")
    try:
        res = json.loads(raw) if raw else None
    except ValueError:
        res = None
    start = now.date() - timedelta(days=13)
    per: dict[date, Counter] = defaultdict(Counter)
    for r in c.execute("SELECT result, sent_at FROM placement_tests WHERE sent_at>=?", (day_bounds(start)[0],)):
        d = uk_day(r["sent_at"])
        if d:
            per[d][r["result"] if r["result"] in ("inbox", "spam") else "other"] += 1
    days = [{"day": (start + timedelta(days=i)).strftime("%d %b"), "dow": (start + timedelta(days=i)).strftime("%a")[:2],
             **{k: per[start + timedelta(days=i)][k] for k in ("inbox", "spam", "other")}} for i in range(14)]
    out = {"days": days, "inbox_14d": sum(d["inbox"] for d in days), "spam_14d": sum(d["spam"] for d in days)}
    if not res:
        return {**out, "checked": None}
    checks = [{"name": n.upper(), "status": res.get(n, {}).get("status", "unknown"),
               "note": res.get(n, {}).get("note", ""), "fix": res.get(n, {}).get("fix", "")}
              for n in ("spf", "dkim", "dmarc", "mx")]
    bl = [{"name": b.get("name"), "target": b.get("target"), "result": b.get("result", "unknown")}
          for b in res.get("blocklists", [])]
    return {**out, "checked": uk_time(res.get("checked_at")), "domain": res.get("domain"),
            "overall": res.get("overall", "unknown"), "checks": checks, "blocklists": bl,
            "problems": [{"text": p.get("text"), "fix": p.get("fix")} for p in res.get("problems", [])]}


SECTIONS = {"today": today, "forms_by_day": forms_by_day, "spam": spam_check, "deliverability": deliverability, "success": success,
            "pipeline": pipeline, "leads": leads, "rotation": rotation, "costs": costs}


def dashboard(conn: sqlite3.Connection, limits: dict, now: datetime, dry_run: bool) -> dict:
    now = now.astimezone(UK) if now.tzinfo else now.replace(tzinfo=UK)
    out: dict = {"meta": {"dry_run": dry_run}}
    try:
        out["meta"] = meta(conn, limits, now, dry_run)
    except sqlite3.Error:
        out["meta"] = {"dry_run": dry_run, "generated": now.strftime("%a %d %b %H:%M")}
    for name, fn in SECTIONS.items():
        try:
            out[name] = fn(conn, limits, now, dry_run)
        except (sqlite3.Error, ValueError, TypeError, KeyError) as e:
            out[name] = {"error": f"not available yet ({type(e).__name__})"}
    return out
