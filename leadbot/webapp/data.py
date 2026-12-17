"""Read-only numbers for Ray's dashboard. Every query runs on a connection opened with mode=ro + query_only, so the
dashboard can never change the bot's data. Each section is computed on its own: one failing section shows an error
card instead of breaking the page. Nothing secret is ever selected (no passwords, keys, tokens, email bodies)."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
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
             "question": "Question", "other": "Reply", "stop": "Asked to stop", "complaint": "Complaint",
             "declined": "Declined (no thanks)"}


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
            "emails_paused": _kv(c, "emails_paused") == "1",
            "last_activity": (last or "")[:16].replace("T", " ")}


def today(c, limits, now: datetime, dry_run: bool) -> dict:
    d = now.date()
    a, b = day_bounds(d)
    target = int(_lim(limits, "forms", "start_per_day", default=250))
    cap = target // 2 if _kv(c, "forms_cap_halved_on") == d.isoformat() else target
    sent_status = "dry_run" if dry_run else "sent"
    time_col = "created_at" if dry_run else "sent_at"
    forms = Counter()
    accepted = 0                     # APP1: the target counts accepted forms (Ray 02:41), as on Forms / Live / the bot
    for r in c.execute(f"SELECT m.kind, m.status, m.blocked_reason, {proof_cols(c)} FROM messages m WHERE "
                       f"m.channel='form' AND m.status=? AND m.{time_col}>=? AND m.{time_col}<?", (sent_status, a, b)):
        forms["rotation" if r["kind"] == "rotation" else "new"] += 1
        accepted += _form_state(r["status"], r["blocked_reason"], r["proof_level"]) in ("sent", "dry run")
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
    stops = _scalar(c, "SELECT COUNT(*) FROM events WHERE type IN ('opt_out','declined') AND ts>=? AND ts<?", (a, b))
    complaints = replies.get("complaint", 0) + _scalar(
        c, "SELECT COUNT(*) FROM events WHERE type='form_complaint' AND ts>=? AND ts<?", (a, b))
    return {"forms": {"new": forms["new"], "rotation": forms["rotation"], "total": sum(forms.values()),
                      "accepted": accepted, "target": target, "cap": cap, "failed": failed, "halved": cap < target},
            "emails": {"sent": emails, "cap": email_cap},
            "replies": {"total": sum(v for k, v in replies.items() if k not in ("stop", "complaint", "declined")),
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


def success(c, limits, now: datetime, dry_run: bool) -> dict:
    """Funnels per channel / segment (7 and 30 days) and the email subject A/B. Same numbers as one _funnel() query
    per channel, segment and subject, from ONE grouped query over the last 30 days + one replies query (agent 11:
    ~17 queries over messages+firms per refresh -> 2). The 7-day figures are filtered from the same rows."""
    since30, since7 = utc_str(now - timedelta(days=30)), utc_str(now - timedelta(days=7))
    kinds = ",".join("?" * len(COLD_KINDS))
    # one row per (firm, channel, subject variant, cold-or-not) with the latest send in the 30 days
    rows = c.execute(
        f"SELECT m.firm_id, m.channel, m.variant, m.kind IN ({kinds}) AS cold, MAX(m.sent_at) AS last, "
        f"COALESCE(f.segment,'unknown') AS seg, f.status FROM messages m JOIN firms f ON f.id=m.firm_id "
        f"WHERE m.status='sent' AND m.sent_at>=? GROUP BY m.firm_id, m.channel, m.variant, cold",
        (*COLD_KINDS, since30)).fetchall()
    ids = {r["firm_id"] for r in rows if r["cold"]}
    reply_rows = []
    if ids:
        reply_rows = c.execute(f"SELECT firm_id, category, received_at FROM replies WHERE firm_id IN "
                               f"({','.join(str(int(i)) for i in ids)}) AND received_at>=?", (since30,)).fetchall()
    approved = {r["firm_id"] for r in rows if r["status"] == "approved"}

    def funnel(firms: set, since: str) -> dict:
        if not firms:
            return {"contacted": 0, "replied": 0, "positive": 0, "approved": 0,
                    "reply_rate": 0.0, "positive_rate": 0.0, "approved_rate": 0.0}
        cats = defaultdict(set)
        for r in reply_rows:
            if r["firm_id"] in firms and (r["received_at"] or "") >= since:
                cats[r["firm_id"]].add(r["category"] or "other")
        replied = sum(1 for x in cats.values() if x - set(NOT_REAL))
        positive = sum(1 for x in cats.values() if x & set(POSITIVE))
        appr = len(firms & approved)
        n = len(firms)
        return {"contacted": n, "replied": replied, "positive": positive, "approved": appr,
                "reply_rate": _pct(replied, n), "positive_rate": _pct(positive, n), "approved_rate": _pct(appr, n)}

    out = {}
    for label, since in (("7d", since7), ("30d", since30)):
        win = [r for r in rows if (r["last"] or "") >= since]
        cold = [r for r in win if r["cold"]]
        segs = list(dict.fromkeys(r["seg"] for r in win))
        out[label] = {
            "channels": {ch: funnel({r["firm_id"] for r in cold if r["channel"] == ch}, since) for ch in ("form", "email")},
            "segments": sorted(({"segment": sg, **funnel({r["firm_id"] for r in cold if r["seg"] == sg}, since)}
                                for sg in segs), key=lambda x: (-x["contacted"], x["segment"])),
        }
    sent_by_variant: dict = {}
    for r in rows:
        if r["channel"] == "email" and r["variant"] is not None:
            sent_by_variant.setdefault(r["variant"], set()).add(r["firm_id"])
    ab = []
    for v in sorted(sent_by_variant):
        f = funnel({r["firm_id"] for r in rows if r["cold"] and r["channel"] == "email" and r["variant"] == v}, since30)
        ab.append({"variant": v, "sent": len(sent_by_variant[v]), "reply_rate": f["reply_rate"],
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
    from leadbot.budget import OWN_LINES                 # review B6: the AI finders' own lines, one list
    paid = float(_scalar(c, "SELECT SUM(cost_usd) FROM spend WHERE provider NOT IN ('llm'," +
                            ",".join(f"'{p}'" for p in OWN_LINES) + ") AND ts>=?", (month,), 0.0))
    web_ai = float(_scalar(c, "SELECT SUM(cost_usd) FROM spend WHERE provider='anthropic_ws' AND ts>=?", (month,), 0.0))
    return {"brave_used": brave, "brave_free": BRAVE_FREE_PER_MONTH,
            "brave_left": max(0, BRAVE_FREE_PER_MONTH - brave), "brave_today": brave_today,
            "ai_usd": round(llm, 2), "ai_cap_usd": float(_lim(limits, "llm", "monthly_cap_usd", default=5)),
            "paid_usd": round(paid, 2), "paid_cap_usd": float(_lim(limits, "budget", "default_monthly_usd", default=0)),
            "claude_search_usd": round(web_ai, 2),      # LEAD3: Claude web-search finder, its own cap
            "claude_search_cap_usd": float(_lim(limits, "finder", "claude_search", "monthly_cap_usd", default=0))}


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


# ------------------------------------------------------------------ forms (Ray: only no-CAPTCHA form leads matter)
# 'Probably sent' forms are status 'sent' with a 'sent_unconfirmed: ...' reason (report.py's markers, one source).
from ..proof_words import ICON as PROOF_ICON, caption as proof_caption, level_of as proof_level_of  # noqa: E402
from ..report import M_UNCONF_SQL  # noqa: E402

from ..proof_words import OLD_UNCONF  # noqa: E402

# probably sent: 'sent' + 'sent_unconfirmed: ...'; builds before 15 Dec wrote 'failed' + 'no success message...'
UNCONFIRMED_SQL = "((" + M_UNCONF_SQL + ") OR (m.status='failed' AND (" + " OR ".join(
    f"COALESCE(m.blocked_reason,'') LIKE '{x}%'" for x in OLD_UNCONF) + ")))"


def _form_state(status: str, reason: str | None, level: str | None = None) -> str:
    """'sent' (confirmed: site, server or email said so) | 'unconfirmed' (no thank-you) | 'failed' | 'dry run'."""
    if status == "dry_run":
        return "dry run"
    lv = proof_level_of(status, reason, level)
    if lv == "unconfirmed":
        return "unconfirmed"
    return "sent" if status == "sent" else "failed"


def proof_cols(c, alias: str = "m") -> str:
    """The proof columns, or NULLs on a database the bot hasn't upgraded yet (the dashboard may start first)."""
    try:
        have = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
    except sqlite3.Error:
        have = set()
    cols = ("proof_level", "proof_text", "proof_net", "full_shot_path")
    return ", ".join(f"{alias}.{x}" if x in have else f"NULL AS {x}" for x in cols)


def proof_info(r, data_dir: Path | None) -> dict:
    """What the Proof button shows: tone (good / warn / bad), one caption line, and whether a full page exists."""
    keys = r.keys() if hasattr(r, "keys") else r
    get = (lambda k: r[k] if k in keys else None)
    lv = proof_level_of(get("status"), get("blocked_reason"), get("proof_level"))
    tone, cap = proof_caption(lv, get("proof_text"), get("proof_net"), get("blocked_reason"))
    return {"level": lv, "tone": tone, "caption": cap, "icon": PROOF_ICON.get(lv or "", ""),
            "legacy": get("proof_level") is None,       # sent before proof levels existed (15 Dec)
            "full": _shot_ok(get("full_shot_path"), data_dir) and get("full_shot_path") != get("screenshot_path")}


def _hm(s: str, default: str) -> tuple[int, int]:
    try:
        h, m = (s or default).split(":")
        return int(h), int(m)
    except ValueError:
        h, m = default.split(":")
        return int(h), int(m)


def _shot_ok(path: str | None, data_dir: Path | None) -> bool:
    if not path or data_dir is None:
        return False
    return safe_shot(path, data_dir) is not None


def safe_shot(path: str, data_dir: Path) -> Path | None:
    """The screenshot file, only if it really is a picture inside <data>/screenshots (no ../, no links out)."""
    try:
        root = (Path(data_dir) / "screenshots").resolve(strict=True)
        p = Path(path)
        if not p.is_absolute():
            p = root / p
        rp = p.resolve(strict=True)
        rp.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return None
    if rp.suffix.lower() not in (".png", ".jpg", ".jpeg") or not rp.is_file() or rp.stat().st_size > 15_000_000:
        return None
    return rp


def forms_tab(c, limits, now: datetime, dry_run: bool, data_dir: Path | None = None) -> dict:
    d = now.date()
    a, b = day_bounds(d)
    target = int(_lim(limits, "forms", "start_per_day", default=250))
    normal = target
    if _kv(c, "forms_cap_halved_on") == d.isoformat():      # APP1: a complaint halves today's cap (forms/caps.py)
        target //= 2
    pc = proof_cols(c)
    if dry_run:
        rows = c.execute(f"SELECT m.status, m.blocked_reason, m.created_at AS t, {pc} FROM messages m "
                         "WHERE m.channel='form' AND m.status='dry_run' AND m.created_at>=? AND m.created_at<?",
                         (a, b)).fetchall()
    else:
        # sent (incl. probably sent) by sent_at; failed ones have no sent_at, so they are counted by created_at
        rows = c.execute(f"SELECT m.status, m.blocked_reason, COALESCE(m.sent_at, m.created_at) AS t, {pc} "
                         "FROM messages m WHERE m.channel='form' AND ((m.status='sent' AND m.sent_at>=? AND m.sent_at<?) "
                         "OR (m.status='failed' AND m.created_at>=? AND m.created_at<?))", (a, b, a, b)).fetchall()
    cnt = Counter(_form_state(r["status"], r["blocked_reason"], r["proof_level"]) for r in rows)
    by_email = sum(1 for r in rows if r["proof_level"] == "email")
    hour_ago = utc_str(now - timedelta(hours=1))
    last_hour = sum(1 for r in rows if (r["t"] or "") >= hour_ago)
    run = Counter()
    for r in c.execute("SELECT data FROM events WHERE type='forms_run' AND ts>=? AND ts<?", (a, b)):
        try:
            x = json.loads(r["data"] or "{}")
        except ValueError:
            continue
        for k in ("sent", "failed", "dry_run", "skipped_captcha", "queued_captcha", "forms_found", "attempted"):
            run[k] += int(x.get(k) or 0)
        run["secs"] += float(x.get("secs") or 0)
    real = run["sent"] + run["failed"] + run["dry_run"]
    per_hour = round(real * 3600 / run["secs"], 1) if run["secs"] > 0 else 0.0
    found = run["forms_found"]
    no_captcha_rate = round(100.0 * (found - run["skipped_captcha"] - run["queued_captcha"]) / found, 1) if found else None
    # Ray 16 Dec 04:09: forms run on their own hours (forms.window, 24/7 live) - not the email send_window
    fw = _lim(limits, "forms", "window", default=None)
    fw = fw if isinstance(fw, dict) else {}
    days = fw.get("days", _lim(limits, "send_window", "days", default=[0, 1, 2, 3, 4])) or []
    sh, sm = _hm(str(fw.get("start") or _lim(limits, "send_window", "start", default="08:00")), "08:00")
    end_txt = str(fw.get("end") or _lim(limits, "send_window", "end", default="17:30"))
    start = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
    if end_txt.strip() in ("24:00", "00:00"):
        end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        end_label = "midnight"
    else:
        eh, em = _hm(end_txt, "17:30")
        end = now.replace(hour=eh, minute=em, second=0, microsecond=0)
        end_label = end.strftime("%H:%M")
    if not per_hour and rows:                  # no finished forms run yet today: the rate from the sends so far
        firsts = sorted((r["t"] or "") for r in rows if r["t"])
        if firsts:
            try:
                t0 = datetime.strptime(firsts[0][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                hrs = max((now.astimezone(timezone.utc) - t0).total_seconds() / 3600, 0.25)
                per_hour = round(len(rows) / hrs, 1) if hrs < 1 else float(last_hour)
            except ValueError:
                pass
    # Ray (16 Dec 02:41): the 500 counts only forms the site ACCEPTED; 'tried' = every click (forms.cap_counts)
    by_attempts = str(_lim(limits, "forms", "cap_counts", default="accepted") or "accepted").lower().startswith("attempt")
    tried = cnt["sent"] + cnt["unconfirmed"] + cnt["failed"] + cnt["dry run"]
    if not dry_run:                # LEAD3: every real Send click, the same count as the attempts ceiling
        from ..forms.clicks import clicks_between
        try:
            tried = clicks_between(c, a, b)
        except sqlite3.Error:
            pass
    done = (cnt["sent"] + cnt["unconfirmed"] + cnt["dry run"]) if by_attempts else (cnt["sent"] + cnt["dry run"])
    if now.weekday() in days and now < end:
        hours_left = (end - max(now, start)).total_seconds() / 3600
        projected = int(done + per_hour * hours_left) if per_hour else None
        window = "open" if now >= start else f"opens {start.strftime('%H:%M')}"
    else:
        projected, window = done, "closed"
    recent = []
    which = "m.status='dry_run'" if dry_run else "(m.status='sent' AND m.sent_at IS NOT NULL) OR m.status='failed'"
    for r in c.execute(
            f"SELECT m.id, m.kind, m.status, m.blocked_reason, m.screenshot_path, COALESCE(m.sent_at, m.created_at) t, "
            f"{pc}, f.name, f.domain, f.website FROM messages m JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' "
            f"AND ({which}) ORDER BY COALESCE(m.sent_at, m.created_at) DESC, m.id DESC LIMIT 20"):
        site = r["website"] if (r["website"] or "").startswith(("https://", "http://")) else (
            f"https://{r['domain']}/" if r["domain"] else "")
        recent.append({"id": r["id"], "when": uk_time(r["t"]), "firm": r["name"], "site": site,
                       "kind": "rotation" if r["kind"] == "rotation" else "new",
                       "state": _form_state(r["status"], r["blocked_reason"], r["proof_level"]),
                       "proof": _shot_ok(r["screenshot_path"], data_dir),
                       **({} if dry_run else proof_info(r, data_dir))})
    from leadbot.proof_words import side as _side          # Ray: red = only what the bot got wrong
    theirs = sum(1 for r in rows if _form_state(r["status"], r["blocked_reason"], r["proof_level"]) == "failed"
                 and _side(r["blocked_reason"]) == "theirs")
    from ..forms.tracking import summary as _tracking
    tracking = {} if dry_run else _tracking(c, a, b)      # INV3: accepted vs automatic replies, kept apart
    return {"target": target, "normal_target": normal, "halved": target < normal, "tried": tried,
            "counts": "attempts" if by_attempts else "accepted",
            "sent": cnt["sent"], "confirmed": cnt["sent"], "by_email": by_email, "tracking": tracking,
            "unconfirmed": cnt["unconfirmed"], "failed": cnt["failed"] - theirs, "failed_theirs": theirs,
            "failed_all": cnt["failed"],
            "dry_run": cnt["dry run"], "done": done, "last_hour": last_hour, "per_hour": per_hour,
            "projected": projected, "window": window, "end_label": end_label, "captcha_skipped": run["skipped_captcha"] + run["queued_captcha"],
            "forms_found": found, "no_captcha_rate": no_captcha_rate, "recent": recent}


# ------------------------------------------------------------------ lead quality
def _source(s: str | None) -> str:
    s = (s or "unknown").split(":")[0]
    return "directories" if s.startswith("director") else s


# B4 16 Dec: a source whose data is re-used under a licence names it wherever its firms are shown (council business-
# rates lists: Open Government Licence v3.0, attribution required)
SOURCE_NOTES = {"rates": "Council business-rates lists: Contains public sector information licensed under the Open "
                         "Government Licence v3.0 (London Boroughs of Brent, Sutton and Hounslow)."}


def _licence(f) -> str:
    """The attribution line a firm's source stored with it (corporate_evidence 'licence'), else ''."""
    try:
        ev = json.loads(f["corporate_evidence"] or "{}") if "corporate_evidence" in f.keys() else {}
    except (ValueError, TypeError):
        return ""
    v = ev.get("licence") if isinstance(ev, dict) else None
    return str(v)[:300] if v else ""


def lead_quality(c, limits, now: datetime, dry_run: bool) -> dict:
    """Funnel per source and segment for firms found in the last 7 / 30 days. One query for 30 days; the 7-day
    figures are filtered from the same rows (agent 11). Auto-acknowledgements and newsletters are not replies."""
    sent_states = "('sent','dry_run')" if dry_run else "('sent')"
    not_real = ",".join(f"'{x}'" for x in NOT_REAL)
    since30 = utc_str(now - timedelta(days=30))
    all_rows = c.execute(
        "SELECT f.created_at, f.source, COALESCE(f.segment,'unknown') AS seg, f.status, f.form_url, f.reject_reason, "
        " COALESCE(json_extract(f.form_notes,'$.captcha'),0) AS captcha, "
        f" EXISTS(SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND "
        f"        (m.status IN {sent_states} OR {UNCONFIRMED_SQL})) AS form_sent, "
        " EXISTS(SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.status='sent') AS any_sent, "
        f" EXISTS(SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category NOT IN ({not_real})) AS replied, "
        " (f.status='approved' OR EXISTS(SELECT 1 FROM replies r WHERE r.firm_id=f.id AND r.category='approved')) "
        "   AS approved "
        "FROM firms f WHERE f.created_at>=?", (since30,)).fetchall()
    out = {}
    for label, days in (("7d", 7), ("30d", 30)):
        since = utc_str(now - timedelta(days=days))
        rows = [r for r in all_rows if (r["created_at"] or "") >= since]
        by_src: dict[str, Counter] = defaultdict(Counter)
        by_seg: dict[str, Counter] = defaultdict(Counter)
        reasons = Counter()
        for r in rows:
            verified = r["status"] in ("verified", "contacted", "replied", "approved") or bool(r["any_sent"]) \
                or bool(r["form_sent"])
            form = verified and bool(r["form_url"]) and str(r["captcha"]) not in ("1", "true")
            steps = {"found": 1, "verified": verified, "form": form or bool(r["form_sent"]),
                     "sent": bool(r["form_sent"]), "replied": bool(r["replied"]), "approved": bool(r["approved"])}
            for k, v in steps.items():
                by_src[_source(r["source"])][k] += int(bool(v))
                by_seg[r["seg"]][k] += int(bool(v))
            if r["status"] == "rejected":
                reasons[short_reason(r["reject_reason"])] += 1

        def rows_of(groups):
            res = []
            for name, cn in sorted(groups.items(), key=lambda kv: -kv[1]["found"]):
                res.append({"name": name, **{k: cn[k] for k in ("found", "verified", "form", "sent", "replied",
                                                               "approved")},
                            "verified_pct": _pct(cn["verified"], cn["found"]), "form_pct": _pct(cn["form"], cn["verified"]),
                            "sent_pct": _pct(cn["sent"], cn["form"]), "replied_pct": _pct(cn["replied"], cn["sent"]),
                            "approved_pct": _pct(cn["approved"], cn["sent"]),
                            "found_to_sent_pct": _pct(cn["sent"], cn["found"])})
            return res
        out[label] = {"sources": rows_of(by_src), "segments": rows_of(by_seg),
                      "reject_reasons": [{"reason": k, "n": v} for k, v in reasons.most_common(8)]}
    try:                                   # agent 6 (Ray 16 Dec): dead / forgotten / non-English firms dropped today
        from leadbot.checker.activity import count_rows
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if day0.tzinfo is not None:
            day0 = day0.astimezone(timezone.utc)
        n, why = count_rows(c.execute("SELECT data FROM events WHERE type='rejected' AND ts>=?",
                                      (day0.strftime("%Y-%m-%d %H:%M:%S"),)).fetchall())
        out["inactive_today"] = {"n": n, "top": [{"reason": k, "n": v} for k, v in why.most_common(4)]}
    except Exception:
        out["inactive_today"] = {"n": 0, "top": []}
    out["source_notes"] = SOURCE_NOTES
    out["best"] = best_leads(c)
    return out


def best_leads(c, n: int = 15) -> list[dict]:
    """IMP2d (Ray 16 Dec: 'it's about the lead, not the category'): verified leads not yet contacted, strongest job
    potential first, each with its reasons (checker/potential.py)."""
    if "potential" not in _cols(c, "firms"):
        return []
    rows = c.execute("SELECT name, domain, firm_type, segment, potential, potential_why FROM firms "
                     "WHERE status='verified' AND potential IS NOT NULL ORDER BY potential DESC, id DESC LIMIT ?",
                     (int(n),)).fetchall()
    return [{"name": r["name"], "domain": r["domain"] or "", "type": r["firm_type"] or r["segment"] or "",
             "potential": round(float(r["potential"]), 2), "why": r["potential_why"] or ""} for r in rows]


# ------------------------------------------------------------------ health
def health(c, limits, now: datetime, dry_run: bool, data_dir: Path | None = None) -> dict:
    jobs = []
    for r in c.execute("SELECT key, value FROM kv WHERE key LIKE 'job_last:%' ORDER BY key"):
        name = r["key"].split(":", 1)[1]
        try:
            t = datetime.fromisoformat(r["value"])
            t = t if t.tzinfo else t.replace(tzinfo=UK)
            mins = int((now - t).total_seconds() // 60)
        except (TypeError, ValueError):
            mins = None
        jobs.append({"job": name, "mins_ago": mins})
    since = utc_str(now - timedelta(hours=24))
    fails = []
    for r in c.execute("SELECT ts, data FROM events WHERE type='job_failed' AND ts>=? ORDER BY id DESC LIMIT 50",
                       (since,)):
        try:
            x = json.loads(r["data"] or "{}")
        except ValueError:
            x = {}
        fails.append({"job": x.get("job", "?"), "error": x.get("error", "?"), "when": uk_time(r["ts"]),
                      "message": (x.get("message") or "")[:120], "where": (x.get("where") or "")[:80]})
    out = {"jobs": jobs, "failed_24h": len(fails), "failures": fails[:10]}
    if data_dir is not None:
        try:
            du = shutil.disk_usage(data_dir)
            out["disk_used_pct"] = round(100.0 * du.used / du.total, 1) if du.total else None
            out["disk_free_gb"] = round(du.free / 1e9, 1)
        except OSError:
            pass
        size = 0
        for suffix in ("", "-wal"):
            try:
                size += os.path.getsize(Path(data_dir) / f"leadbot.sqlite3{suffix}")
            except OSError:
                pass
        out["db_mb"] = round(size / 1e6, 1)
        from .changelog import read_version
        out["version"] = read_version(data_dir)
    return out


SECTIONS = {"today": today, "forms_by_day": forms_by_day, "spam": spam_check, "deliverability": deliverability, "success": success,
            "pipeline": pipeline, "quality": lead_quality, "leads": leads, "rotation": rotation, "costs": costs}


def messages(c, limits, now: datetime, dry_run: bool) -> dict:
    """Which wording gets replies: per variant, sent -> auto-replies (proof it arrived, kept apart) -> person replies ->
    interested/approved ('too early' < 30). IMP2b (16 Dec): Ray's live sets first (his 'pro' first messages, the 2-week
    repeats in his style), every older per-angle wording folded into one 'older wording' group; emails after."""
    from ..outreach_mail.writer import (MIN_SENDS_PER_FORM_VARIANT, VARIANT_NAMES, variant_acks, variant_groups,
                                        variant_stats)
    q = lambda sql, p: c.execute(sql, p).fetchall()  # noqa: E731
    st = {"form": variant_stats(q, dry_run)}
    acks = {"form": variant_acks(q, dry_run)}
    try:
        st["email"] = variant_stats(q, dry_run, channel="email")
        acks["email"] = variant_acks(q, dry_run, channel="email")
    except sqlite3.OperationalError:            # database from before the body_variant column
        st["email"], acks["email"] = {}, {}
    try:
        row = c.execute("SELECT value FROM tunables WHERE key='all'").fetchone()
        tun = json.loads(row[0]) if row else {}
    except (sqlite3.Error, ValueError):
        tun = {}
    weights = {"form": ((tun.get("forms") or {}).get("variant_weights") or {}),
               "email": ((tun.get("email") or {}).get("body_variant_weights") or {})}
    names = {"approved_contractor": "Approved contractor (block managers, agents)",
             "two_way_referrals": "Referrals (fire, surveyors, H&S)", "reinstatement": "Claims (loss adjusters)",
             "white_label_install_support": "Back-up (installers)",
             "big_managers": "Big block managers (Ray's email)", "portal_users": "Fixflo / Dwellant users (Ray's email)"}
    form_live = str(_lim(limits, "forms", "message_set", default="pro") or "pro") == "pro"
    rot_live = str(_lim(limits, "forms", "rotation_set", default="old") or "old") in ("pro", "both")

    def row_of(ch: str, v: str) -> dict:
        x = st[ch].get(v, {"sent": 0, "replied": 0, "positive": 0, "stops": 0})
        return {"variant": v, "name": VARIANT_NAMES.get(v, v), "sent": x["sent"], "acks": acks[ch].get(v, 0),
                "ack_rate": _pct(acks[ch].get(v, 0), x["sent"]), "replied": x["replied"],
                "positive": x["positive"], "stops": x["stops"], "reply_rate": _pct(x["replied"], x["sent"]),
                "positive_rate": _pct(x["positive"], x["sent"]),
                "too_early": x["sent"] < MIN_SENDS_PER_FORM_VARIANT,
                "favoured": float(weights[ch].get(v, 1.0)) > 1.0}

    groups = variant_groups()
    live, older, emails = [], [], []
    for g, title, on in (("form:pro", "Forms · your messages (live since 16 Dec)", form_live),
                         ("rotation:pro", "Forms · 2-week repeats in your style", rot_live)):
        rows = [row_of("form", v) for v in groups.get(g, [])]
        if on or any(r["sent"] for r in rows):            # a live set is shown before its first send
            live.append({"group": title, "channel": "form", "live": on, "variants": rows})
    for g, labels in groups.items():
        if g in ("form:pro", "rotation:pro"):
            continue
        if g.startswith("email:"):
            angle = g.split(":", 1)[1]
            nf = angle.startswith("nf:")
            angle = angle[3:] if nf else angle
            rows = [row_of("email", v) for v in labels]
            if any(r["sent"] for r in rows):
                emails.append({"group": f"Emails · {names.get(angle, angle)}" + (" · no site fact" if nf else ""),
                               "channel": "email", "variants": rows})
        else:
            older += [r for r in (row_of("form", v) for v in labels) if r["sent"]]
    out = list(live)
    try:                                        # IMP2c: the form Subject-box test, once it's on or has data
        from ..outreach_mail.writer import FORM_SUBJECTS, subject_stats
        sst = subject_stats(q, dry_run)
        texts = list(FORM_SUBJECTS.values())
        sub_on = str(_lim(limits, "forms", "subject_set", default="single") or "single") == "ab"
        if sub_on or sum(1 for t in texts if sst.get(t, {}).get("sent")) > 1:
            rows = []
            for t in texts:
                x = sst.get(t, {"sent": 0, "replied": 0, "positive": 0, "stops": 0, "acks": 0})
                rows.append({"variant": t, "name": f"Subject: {t}", "sent": x["sent"], "acks": x.get("acks", 0),
                             "ack_rate": _pct(x.get("acks", 0), x["sent"]), "replied": x["replied"],
                             "positive": x["positive"], "stops": x["stops"], "reply_rate": _pct(x["replied"], x["sent"]),
                             "positive_rate": _pct(x["positive"], x["sent"]),
                             "too_early": x["sent"] < MIN_SENDS_PER_FORM_VARIANT, "favoured": False})
            out.append({"group": "Forms · subject line test", "channel": "form", "live": sub_on, "variants": rows})
    except (sqlite3.Error, ImportError):
        pass
    if older:
        older.sort(key=lambda r: -r["sent"])
        out.append({"group": "Forms · older wording (before 16 Dec)", "channel": "form", "folded": True,
                    "variants": older})
    out += emails
    try:                                        # Ray 03:25: the Companies House line, with vs without
        from ..outreach_mail.writer import personal_line_stats
        pst = personal_line_stats(q, dry_run)
        pl_on = bool(_lim(limits, "contact_rules", "block_count_line", default=False))
        if pl_on or any(k.endswith(":with") and v["sent"] for k, v in pst.items()):
            rows = []
            for key, name in (("form:with", "Your first forms · with the Companies House line"),
                              ("form:without", "Your first forms · without it"),
                              ("email:with", "Email lane first emails · with the line"),
                              ("email:without", "Email lane first emails · without it")):
                x = pst.get(key, {"sent": 0, "replied": 0, "positive": 0, "stops": 0, "acks": 0})
                rows.append({"variant": key, "name": name, "sent": x["sent"], "acks": x["acks"],
                             "ack_rate": _pct(x["acks"], x["sent"]), "replied": x["replied"], "positive": x["positive"],
                             "stops": x["stops"], "reply_rate": _pct(x["replied"], x["sent"]),
                             "positive_rate": _pct(x["positive"], x["sent"]),
                             "too_early": x["sent"] < MIN_SENDS_PER_FORM_VARIANT, "favoured": False})
            out.append({"group": "Companies House line · reply rate with vs without", "channel": "both",
                        "live": pl_on, "variants": rows})
    except sqlite3.Error:                       # database from before messages.personal_line
        pass
    return {"groups": out, "min_sends": MIN_SENDS_PER_FORM_VARIANT}


SECTIONS["messages"] = messages


# ------------------------------------------------------------------ today, hour by hour
def timeline(c, limits, now: datetime, dry_run: bool) -> dict:
    """Forms (and emails) per UK hour today vs the pace needed for the forms target by the end of the window."""
    target = int(_lim(limits, "forms", "start_per_day", default=250))
    if _kv(c, "forms_cap_halved_on") == now.date().isoformat():     # APP1: halved after a complaint
        target //= 2
    win = _lim(limits, "forms", "window", default=None) or _lim(limits, "send_window", default={}) or {}
    sh, sm = _hm(win.get("start", "08:00"), "08:00")         # forms keep their own window (24/7 since 15 Dec)
    eh, em = _hm(win.get("end", "17:30"), "17:30")
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight + timedelta(hours=sh, minutes=sm)
    end = midnight + timedelta(hours=eh, minutes=em)          # "24:00" = midnight tonight
    span_h = max(0.5, (end - start).total_seconds() / 3600)
    a, b = day_bounds(now.date())
    hours = {h: {"forms": 0, "emails": 0} for h in range(sh, eh + (1 if em else 0))}
    form_ok = ("m.status='dry_run'" if dry_run else
               f"(m.status='sent' OR {UNCONFIRMED_SQL})")
    col = "m.created_at" if dry_run else "m.sent_at"
    accepted = 0                     # APP1: pace vs the target = accepted forms only (the bars show every send)
    for r in c.execute(f"SELECT m.channel, m.status, m.blocked_reason, {proof_cols(c)}, {col} AS t FROM messages m "
                       f"WHERE {col}>=? AND {col}<? AND "
                       f"((m.channel='form' AND {form_ok}) OR (m.channel='email' AND m.status=? AND "
                       f"m.kind IN ('first','followup','rotation','prospect')))",
                       (a, b, "dry_run" if dry_run else "sent")):
        try:
            h = datetime.strptime(r["t"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK).hour
        except (TypeError, ValueError):
            continue
        slot = hours.setdefault(h, {"forms": 0, "emails": 0})
        slot["forms" if r["channel"] == "form" else "emails"] += 1
        if r["channel"] == "form" and _form_state(r["status"], r["blocked_reason"], r["proof_level"]) in ("sent", "dry run"):
            accepted += 1
    sent_all = sum(v["forms"] for v in hours.values())
    done = accepted
    frac = min(1.0, max(0.0, (now - start).total_seconds() / (end - start).total_seconds())) \
        if end > start and now.weekday() in (win.get("days", [0, 1, 2, 3, 4]) or []) else 0.0
    expected = int(round(target * frac))
    return {"hours": [{"h": f"{h:02d}", **v, "now": h == now.hour} for h, v in sorted(hours.items())],
            "need_per_hour": round(target / span_h, 1), "target": target, "done": done, "sent": sent_all,
            "end": "midnight" if (eh, em) == (24, 0) else f"{eh:02d}:{em:02d}",
            "expected_now": expected, "ahead": done - expected, "emails": sum(v["emails"] for v in hours.values())}


SECTIONS["timeline"] = timeline

from .warm_card import card_data as _warm_card                    # agent 9: warm leads card (read-only)
SECTIONS["warm"] = lambda c, limits, now, dry_run: _warm_card(c, now)


# ------------------------------------------------------------------ find a firm (read-only search)
GREY_REPLIES = ("autoack", "newsletter", "ooo", "bounce")


def _like(q: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", q.lower()) + "%"


def find_firms(c, limits, now: datetime, dry_run: bool, q: str, data_dir: Path | None = None,
               limit: int = 20) -> list[dict]:
    """Firms whose name or web address contains q (parameterised LIKE, max 20), with everything the bot did."""
    from ..outreach_mail.writer import VARIANT_NAMES
    q = " ".join((q or "").split())[:60]
    if len(q) < 2:
        return []
    pat = _like(q)
    firms = c.execute(
        "SELECT * FROM firms WHERE lower(name) LIKE ? ESCAPE '\\' OR lower(COALESCE(domain,'')) LIKE ? ESCAPE '\\' "
        "OR lower(COALESCE(website,'')) LIKE ? ESCAPE '\\' "
        "ORDER BY (status IN ('contacted','replied','approved')) DESC, updated_at DESC, id DESC LIMIT ?",
        (pat, pat, pat, max(1, min(int(limit), 20)))).fetchall()
    rot = int(_lim(limits, "forms", "rotation_days", default=14))
    out = []
    for f in firms:
        try:
            notes = json.loads(f["form_notes"] or "{}")
        except ValueError:
            notes = {}
        if not f["form_url"]:
            captcha = "no form found"
        elif notes.get("captcha"):
            captcha = "CAPTCHA (" + (", ".join((notes.get("captcha_signals") or [])[:3]) or "detected") + ")"
        elif "captcha" in notes:
            captcha = "no CAPTCHA"
        else:
            captcha = "not checked yet"
        flags = [k.replace("_", " ") for k in ("tickbox", "no_solicitation", "resident_repair_form", "careers")
                 if notes.get(k)] + ([f"wrong form: {notes['wrong_form']}"] if notes.get("wrong_form") else [])
        msgs = []
        bv = "body_variant" if "body_variant" in _cols(c, "messages") else "NULL AS body_variant"
        pcm = proof_cols(c, "messages")
        for m in c.execute(f"SELECT id, channel, kind, status, blocked_reason, variant, {bv}, subject, body, "
                           f"screenshot_path, {pcm}, COALESCE(sent_at, created_at) t FROM messages WHERE firm_id=? "
                           "ORDER BY id DESC LIMIT 10", (f["id"],)):
            label = m["body_variant"] or (m["variant"] if m["channel"] == "form" else None)
            is_form_send = m["channel"] == "form" and m["status"] in ("sent", "failed")
            msgs.append({"id": m["id"], "when": uk_time(m["t"]), "channel": m["channel"], "kind": m["kind"],
                         "state": _form_state(m["status"], m["blocked_reason"], m["proof_level"])
                         if m["channel"] == "form" else m["status"], "why": (m["blocked_reason"] or "")[:160]
                         if m["status"] in ("blocked", "failed") else "", "wording": VARIANT_NAMES.get(label, label or ""),
                         "subject": m["subject"] or "", "text": (m["body"] or "")[:1500],
                         "proof": _shot_ok(m["screenshot_path"], data_dir) if m["channel"] == "form" else False,
                         **(proof_info(m, data_dir) if is_form_send else {})})
        hist = [{"when": r["contacted_on"], "channel": r["channel"] or "", "what": (r["source"] or "").split(":")[-1]
                 .replace("_", " ")} for r in c.execute(
            "SELECT contacted_on, channel, source FROM contact_history WHERE domain=? ORDER BY contacted_on DESC "
            "LIMIT 10", (f["domain"] or "-",))]
        reps = [{"when": uk_time(r["received_at"]), "type": CAT_LABEL.get(r["category"], r["category"] or "Reply"),
                 "auto": (r["category"] or "") in GREY_REPLIES,
                 "text": " ".join((r["snippet"] or r["subject"] or "").split())[:300]}
                for r in c.execute("SELECT category, snippet, subject, received_at FROM replies WHERE firm_id=? "
                                   "ORDER BY id DESC LIMIT 10", (f["id"],))]
        sup = [r["reason"] for r in c.execute("SELECT reason FROM suppression WHERE kind='domain' AND value=? LIMIT 3",
                                              (f["domain"] or "-",))]
        last = max([x for x in [
            _scalar(c, "SELECT MAX(substr(sent_at,1,10)) FROM messages WHERE firm_id=? AND channel='form' AND "
                       "status IN ('sent','failed') AND sent_at IS NOT NULL", (f["id"],), None),
            _scalar(c, "SELECT MAX(contacted_on) FROM contact_history WHERE domain=? AND channel='form' AND "
                       "source!='forms_used:worked_not_sent'", (f["domain"] or "-",), None)] if x] or [""])
        if f["status"] in ("approved", "dnc", "replied", "rejected") or sup:
            next_rot = {"approved": "never (approved us)", "dnc": "never (do not contact)",
                        "replied": "stopped (they replied)", "rejected": "never (turned away)"}.get(
                f["status"], "never (on the do-not-contact list)")
        elif not f["form_url"]:
            next_rot = "no form"
        elif last:
            nd = date.fromisoformat(last[:10]) + timedelta(days=rot)
            next_rot = "due now" if nd <= now.date() else nd.strftime("%a %d %b")
        else:
            next_rot = "not sent yet"
        queue = [{"kind": r["kind"], "title": r["title"]} for r in c.execute(
            "SELECT kind, title FROM ray_queue WHERE firm_id=? AND status='open' LIMIT 5", (f["id"],))]
        site = f["website"] if (f["website"] or "").startswith(("https://", "http://")) else (
            f"https://{f['domain']}/" if f["domain"] else "")
        out.append({"id": f["id"], "name": f["name"], "domain": f["domain"] or "", "site": site,
                    "status": f["status"], "channel": f["channel"] or "", "segment": f["segment"] or "",
                    "source": _source(f["source"]), "licence": _licence(f),
                    "reject_reason": f["reject_reason"] or "",
                    "form_url": f["form_url"] if (f["form_url"] or "").startswith(("https://", "http://")) else "",
                    "captcha": captcha, "form_flags": flags, "fact": f["fact_text"] or "",
                    "potential": f["potential"] if "potential" in f.keys() else None,
                    "potential_why": (f["potential_why"] or "") if "potential_why" in f.keys() else "",
                    "next_rotation": next_rot, "suppressed": sup, "messages": msgs, "history": hist,
                    "replies": reps, "queue": queue})
    return out


def _cols(c, table: str) -> set:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
def changelog(c, limits, now: datetime, dry_run: bool, data_dir: Path | None = None) -> dict:
    """What changed in the bot (newest first, last 50), from <data>/changelog.json written by each deploy."""
    from .changelog import read_changelog
    entries = read_changelog(data_dir) if data_dir is not None else []
    today = now.date()                         # APP1: 'since yesterday' groups (UK dates, like the entries)
    for e in entries:
        try:
            age = (today - date.fromisoformat(e["date"])).days
        except ValueError:
            age = 99
        e["group"] = "today" if age <= 0 else "yesterday" if age == 1 else "earlier"
    return {"entries": entries, "since_yesterday": sum(1 for e in entries if e["group"] != "earlier")}


WITH_DIR = {"forms": forms_tab, "health": health, "changelog": changelog}


# The page refreshes every 30 s; these tabs are trends that need not be newer than 5 minutes (agent 11).
CACHE_TTL = 300
HEAVY_TABS = ("success", "quality", "messages", "rotation")
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _db_file(conn) -> str:
    try:
        return str(conn.execute("PRAGMA database_list").fetchone()[2])
    except (sqlite3.Error, TypeError, IndexError):
        return "?"


def dashboard(conn: sqlite3.Connection, limits: dict, now: datetime, dry_run: bool,
              data_dir: Path | None = None) -> dict:
    now = now.astimezone(UK) if now.tzinfo else now.replace(tzinfo=UK)
    dbfile = _db_file(conn)
    out: dict = {"meta": {"dry_run": dry_run}}
    try:
        out["meta"] = meta(conn, limits, now, dry_run)
    except sqlite3.Error:
        out["meta"] = {"dry_run": dry_run, "generated": now.strftime("%a %d %b %H:%M")}
    for name, fn in [*WITH_DIR.items(), *SECTIONS.items()]:
        key = (name, dbfile, bool(dry_run))
        if name in HEAVY_TABS and CACHE_TTL > 0:
            with _CACHE_LOCK:
                hit = _CACHE.get(key)
            if hit and hit[0] > time.monotonic():
                out[name] = hit[1]
                continue
        try:
            out[name] = fn(conn, limits, now, dry_run, data_dir) if name in WITH_DIR else fn(conn, limits, now, dry_run)
            if name in HEAVY_TABS and CACHE_TTL > 0:
                with _CACHE_LOCK:
                    if len(_CACHE) > 64:                  # one bot, one database: keep it small regardless
                        _CACHE.clear()
                    _CACHE[key] = (time.monotonic() + CACHE_TTL, out[name])
        except (sqlite3.Error, ValueError, TypeError, KeyError, OSError, ImportError) as e:
            out[name] = {"error": f"not available yet ({type(e).__name__})"}
    return out
