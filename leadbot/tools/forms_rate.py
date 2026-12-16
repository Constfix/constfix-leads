"""Why are forms going out at the rate they are? A read-only hour-by-hour breakdown of the forms lane and the checker.

    python -m leadbot.tools.forms_rate [--hours 3] [--db PATH]

Per clock hour (UK time), for the forms lane:
  - forms sent / sent but unconfirmed / failed after the click / filled in dry run
  - skips by reason: CAPTCHA, send-gate refusal (and which rule), fields we can't fill honestly, no usable form,
    transient (site not loading, retried another day), gave up, other
  - time inside the send window spent pacing (the locked gap between forms), loading + filling forms, or idle
    (no forms run going: nothing to pick, cap reached, paused)
  - forms runs and how many ran out of firms before their batch was done
  - per forms worker (forms.workers, one browser each): runs, forms, firms tried, pacing / filling / idle
  - a one-line verdict: the main thing holding the rate back
and for the checker: firms checked per minute and what they became (form-ready / email / rejected, top reasons).
Also the form candidates available right now (new firms, rotation due, already tried today).

Only reads: the database is opened read-only (query_only) and nothing else is touched.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MAX_WORKERS = 8          # = leadbot.forms.submit.MAX_WORKERS (a test keeps them equal)

UK = ZoneInfo("Europe/London")
RUN_BATCH = 10                       # main.job_forms: submit_due_forms(ctx, max_n=10)
FULL_RATE = 30                       # forms/hour the design allows (80 s gap + jitter + ~25 s per form ≈ 34-36)

# ------------------------------------------------------------------ reasons
SKIP_ORDER = ("CAPTCHA", "gate refusal", "fields we can't fill", "no usable form", "transient", "gave up",
              "stopped (pause / window closed / cap)", "other")


def norm_reason(r: str | None) -> str:
    """'send_gate: gsp.uk.com found in sales@ Gmail (1 sent, 0 received)' -> '<domain> found in sales@ Gmail (# sent, # received)'"""
    r = (r or "").strip()
    r = re.sub(r"^send_gate:\s*", "", r)
    r = re.sub(r"[\w.+-]+@[\w.-]+", "<email>", r)
    r = re.sub(r"(?<![@\w])(?:[a-z0-9-]+\.)+(?:co\.uk|org\.uk|com|uk|net|org|london|lease|co)\b", "<domain>", r)
    r = re.sub(r"\b\d{4}-\d\d-\d\d\b", "<date>", r)
    r = re.sub(r"'[^']*'", "'…'", r)
    r = re.sub(r"\d+", "#", r)
    return r[:90]


def skip_category(reason: str | None, data: dict | None = None) -> str:
    r = (reason or "").lower()
    if (data or {}).get("captcha") or "captcha" in r:
        return "CAPTCHA"
    if r.startswith("send_gate:"):
        return "gate refusal"
    if r.startswith("gave up"):
        return "gave up"
    if "stopped while pacing" in r or "window closed" in r or r.startswith("paused") or "cap reached" in r:
        return "stopped (pause / window closed / cap)"
    if re.search(r"retry another day|second time|site not loading|timeout|timed out|net::|connect|5\d\d|"
                 r"result unknown|browser", r):
        return "transient"
    if re.search(r"can.t fill|privacy tick|tick box|no fitting option|message box too small|required field|"
                 r"field", r):
        return "fields we can't fill"
    if re.search(r"no form|no usable|no contact form|no_solicitation|no sales|resident_repair|repair form|careers|"
                 r"blocks the bot|bot_blocked|robots|no message box", r):
        return "no usable form"
    return "other"


# ------------------------------------------------------------------ time helpers
def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            d = datetime.fromisoformat(ts)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def _utc_str(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _hm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def window_seconds(start_uk: datetime, end_uk: datetime, days, w_start: int, w_end: int) -> float:
    """Seconds of [start_uk, end_uk) that fall inside the weekday send window (UK times, same day)."""
    if end_uk <= start_uk or start_uk.weekday() not in days:
        return 0.0
    day0 = start_uk.replace(hour=0, minute=0, second=0, microsecond=0)
    ws, we = day0 + timedelta(minutes=w_start), day0 + timedelta(minutes=w_end)
    a, b = max(start_uk, ws), min(end_uk, we)
    return max(0.0, (b - a).total_seconds())


# ------------------------------------------------------------------ result shapes
@dataclass
class WorkerHour:
    """One forms worker's share of an hour (from its forms_run events)."""
    runs: int = 0
    real: int = 0                        # sent + unconfirmed + failed after the click + dry-run fills
    attempted: float = 0.0
    busy_secs: float = 0.0
    pacing_secs: float = 0.0
    claimed_elsewhere: int = 0           # firms another worker had already taken

    @property
    def working_secs(self) -> float:
        return max(0.0, self.busy_secs - self.pacing_secs)


@dataclass
class FormsHour:
    start: datetime                       # UK, on the hour
    end: datetime                         # UK, next hour or 'now' for the current one
    window_secs: float = 0.0
    sent: int = 0
    unconfirmed: int = 0
    failed: int = 0
    dry_run: int = 0
    errors: int = 0
    skips: Counter = field(default_factory=Counter)
    gate: Counter = field(default_factory=Counter)
    reasons: Counter = field(default_factory=Counter)
    runs: int = 0
    ran_out: int = 0
    attempted: float = 0.0
    busy_secs: float = 0.0
    pacing_secs: float = 0.0
    capped_secs: float = 0.0             # window time after today's forms cap was reached
    tried_new: int = 0                   # firms tried that had never had a form from us before that day
    tried_rotation: int = 0              # firms tried again on the 2-week rotation
    n_workers: int = 1                   # forms workers (browsers) side by side in this hour
    capacity_secs: float = 0.0           # window time x workers: what the lane could have used
    workers: dict = field(default_factory=dict)    # worker index -> WorkerHour

    @property
    def real(self) -> int:
        return self.sent + self.unconfirmed + self.failed + self.dry_run

    @property
    def skipped(self) -> int:
        return sum(self.skips.values())

    @property
    def working_secs(self) -> float:
        return max(0.0, self.busy_secs - self.pacing_secs)

    @property
    def cap_secs(self) -> float:
        return self.capacity_secs or self.window_secs

    @property
    def idle_secs(self) -> float:
        return max(0.0, self.cap_secs - self.busy_secs)

    @property
    def per_hour(self) -> float:
        return self.real * 3600 / self.window_secs if self.window_secs >= 60 else 0.0

    def verdict(self) -> str:
        return forms_verdict(self)


@dataclass
class CheckHour:
    start: datetime
    end: datetime
    checked: int = 0
    form: int = 0
    email: int = 0
    other_verified: int = 0
    rejected: int = 0
    reasons: Counter = field(default_factory=Counter)

    @property
    def per_min(self) -> float:
        mins = max(1.0, (self.end - self.start).total_seconds() / 60)
        return self.checked / mins


def forms_verdict(h) -> str:
    """The main thing holding the form rate back in this period (an hour or the whole report)."""
    if h.window_secs < 60:
        return "outside the send window"
    attempted = h.real + h.skipped
    top = (h.skips.most_common(1) or [("", 0)])[0][0]
    if attempted == 0 and h.runs == 0:
        return "not enough form-ready firms (the lane had nothing to send all hour)"
    if h.per_hour >= FULL_RATE:
        return "running at full speed"
    if h.capped_secs >= 0.5 * h.window_secs:
        return "daily forms cap reached (nothing more allowed today)"
    idle = h.idle_secs / h.cap_secs
    if idle >= 0.4 or (h.runs and h.ran_out / h.runs >= 0.5 and idle >= 0.2):
        why = f"lane idle {idle:.0%} of the window"
        if h.ran_out:
            why += f", {h.ran_out} of {h.runs} runs ran out of firms"
        return f"not enough form-ready firms ({why})"
    if attempted and h.skipped / attempted >= 0.5:
        detail = top
        if top == "gate refusal" and h.gate:
            detail += f" ({h.gate.most_common(1)[0][0]})"
        return f"too many skips: {detail} ({h.skips[top]} of {attempted} tried)"
    avg = h.working_secs / attempted if attempted else 0.0
    if avg >= 60:
        return f"slow sites ({avg:.0f} s per form loading and filling)"
    if h.busy_secs and h.pacing_secs / h.busy_secs >= 0.5:
        return "pacing (the locked minimum gap between forms)"
    if attempted and h.skipped:
        return f"skips: {top} ({h.skips[top]} of {attempted} tried)"
    return "running normally"


# ------------------------------------------------------------------ analysis
def _buckets(now_uk: datetime, hours: int) -> list[tuple[datetime, datetime]]:
    top = now_uk.replace(minute=0, second=0, microsecond=0)
    starts = [top - timedelta(hours=i) for i in range(hours - 1, -1, -1)]
    return [(s, min(s + timedelta(hours=1), now_uk)) for s in starts]


def _bucket_of(ts: datetime | None, buckets) -> int | None:
    if ts is None:
        return None
    t = ts.astimezone(UK)
    for i, (s, e) in enumerate(buckets):
        if s <= t < (s + timedelta(hours=1)):
            return i
    return None


def _data(row) -> dict:
    try:
        d = json.loads(row["data"] or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def analyse(db, limits=None, now: datetime | None = None, hours: int = 3, settings=None,
            tunables_path: Path | None = None) -> dict:
    """db: a read-only audit.RODB (or anything with all/one/scalar/kv_get/history_for). Reads only."""
    now = (now or datetime.now(timezone.utc)).astimezone(UK)
    hours = max(1, int(hours))
    w = {}
    if limits is not None:      # the forms lane's own window (forms.window, e.g. 24/7), else the email send_window
        w = limits.get("forms", "window", default=None) or limits.get("send_window", default={}) or {}
    days = list(w.get("days", (0, 1, 2, 3, 4)))
    w_start, w_end = _hm(w.get("start", "08:00")), _hm(w.get("end", "17:30"))
    buckets = _buckets(now, hours)
    since, until = buckets[0][0].astimezone(timezone.utc), now.astimezone(timezone.utc)
    lo, hi = _utc_str(since - timedelta(hours=1)), _utc_str(until + timedelta(minutes=1))
    fh = [FormsHour(s, e, window_secs=window_seconds(s, e, days, w_start, w_end)) for s, e in buckets]
    ch = [CheckHour(s, e) for s, e in buckets]

    # ---- form outcomes and skips
    kinds = ("form_sent", "form_sent_unconfirmed", "form_failed", "form_dry_run", "form_skipped", "form_error")
    rows = db.all(f"SELECT e.ts, e.type, e.data, e.firm_id, (SELECT 1 FROM messages m WHERE m.firm_id=e.firm_id "
                  "AND m.channel='form' AND m.sent_at IS NOT NULL AND m.status IN ('sent','sending','failed') "
                  "AND m.sent_at < substr(e.ts,1,10) LIMIT 1) AS before "
                  f"FROM events e WHERE e.type IN ({','.join('?' * len(kinds))}) "
                  "AND e.ts >= ? AND e.ts < ?", (*kinds, lo, hi))
    for r in rows:
        i = _bucket_of(_parse(r["ts"]), buckets)
        if i is None:
            continue
        h, t = fh[i], r["type"]
        if r["firm_id"] is not None and t != "form_error":
            if r["before"]:
                h.tried_rotation += 1
            else:
                h.tried_new += 1
        if t == "form_sent":
            h.sent += 1
        elif t == "form_sent_unconfirmed":
            h.unconfirmed += 1
        elif t == "form_failed":
            h.failed += 1
        elif t == "form_dry_run":
            h.dry_run += 1
        elif t == "form_error":
            h.errors += 1
        else:
            d = _data(r)
            reason = str(d.get("reason") or "")
            cat = skip_category(reason, d)
            h.skips[cat] += 1
            h.reasons[(cat, norm_reason(reason))] += 1
            if cat == "gate refusal":
                h.gate[norm_reason(reason)] += 1

    # ---- runs: time split across the hours they overlap
    new_style = False                    # runs that say which worker ran them (forms.workers, 15 Dec)
    for r in db.all("SELECT ts, data FROM events WHERE type='forms_run' AND ts >= ? AND ts < ?", (lo, hi)):
        end = _parse(r["ts"])
        if end is None:
            continue
        d = _data(r)
        new_style |= "worker" in d
        w = int(d.get("worker") or 0)
        secs = float(d.get("secs") or 0.0)
        pacing = min(float(d.get("pacing_secs") or 0.0), secs)
        attempted = float(d.get("attempted") or 0)
        start = end - timedelta(seconds=secs)
        real = sum(int(d.get(k) or 0) for k in ("sent", "sent_unconfirmed", "failed", "dry_run"))
        out = real < RUN_BATCH and not d.get("note")
        e_uk, s_uk = end.astimezone(UK), start.astimezone(UK)
        i_end = _bucket_of(end, buckets)
        if i_end is not None:
            fh[i_end].runs += 1
            fh[i_end].ran_out += int(out)
            wh = fh[i_end].workers.setdefault(w, WorkerHour())
            wh.runs += 1
            wh.real += real
            wh.claimed_elsewhere += int(d.get("claimed_elsewhere") or 0)
        for i, (bs, be) in enumerate(buckets):
            bend = bs + timedelta(hours=1)
            ov = (min(e_uk, bend) - max(s_uk, bs)).total_seconds()
            if secs <= 0 or ov <= 0:
                continue
            f = ov / secs
            fh[i].busy_secs += secs * f
            fh[i].pacing_secs += pacing * f
            fh[i].attempted += attempted * f
            wh = fh[i].workers.setdefault(w, WorkerHour())
            wh.busy_secs += secs * f
            wh.pacing_secs += pacing * f
            wh.attempted += attempted * f
    cfg_workers = 1
    if limits is not None:
        try:
            cfg_workers = max(1, min(MAX_WORKERS, int(limits.get("forms", "workers", default=1) or 1)))
        except (TypeError, ValueError):
            cfg_workers = 1
    for h in fh:          # old events (one lane, no 'worker' field) count as one worker
        h.n_workers = max(len(h.workers), cfg_workers if new_style else 1, 1)
        h.capacity_secs = h.window_secs * h.n_workers

    # ---- checker
    for r in db.all("SELECT checked_at, status, channel, reject_reason FROM firms "
                    "WHERE checked_at >= ? AND checked_at < ?", (lo, hi)):
        i = _bucket_of(_parse(r["checked_at"]), buckets)
        if i is None:
            continue
        c = ch[i]
        st = r["status"] or ""
        if st == "checking" or st == "found":
            continue
        c.checked += 1
        if st == "rejected":
            c.rejected += 1
            c.reasons[norm_reason(r["reject_reason"])] += 1
        elif r["channel"] == "form":
            c.form += 1
        elif r["channel"] == "email":
            c.email += 1
        else:
            c.other_verified += 1

    total = FormsHour(buckets[0][0], now)
    for h in fh:
        for k in ("window_secs", "sent", "unconfirmed", "failed", "dry_run", "errors", "runs", "ran_out",
                  "attempted", "busy_secs", "pacing_secs", "capped_secs", "tried_new", "tried_rotation",
                  "capacity_secs"):
            setattr(total, k, getattr(total, k) + getattr(h, k))
        total.n_workers = max(total.n_workers, h.n_workers)
        for w, wh in h.workers.items():
            tw = total.workers.setdefault(w, WorkerHour())
            for k in ("runs", "real", "attempted", "busy_secs", "pacing_secs", "claimed_elsewhere"):
                setattr(tw, k, getattr(tw, k) + getattr(wh, k))
        total.skips.update(h.skips)
        total.gate.update(h.gate)
        total.reasons.update(h.reasons)
    ctx = RoCtx(db, limits, settings, now, tunables_path)
    state = lane_state(ctx)
    capped = cap_reached_at(db, now, state.get("cap"))
    if capped is not None:
        for h in fh:
            a = max(h.start, capped.astimezone(UK))
            h.capped_secs = window_seconds(a, h.end, days, w_start, w_end) if a < h.end else 0.0
        total.capped_secs = sum(h.capped_secs for h in fh)
    state["cap_reached_at"] = capped
    state["workers"] = cfg_workers
    return {"now": now, "hours": hours, "forms": fh, "checker": ch, "total": total, "lane": state}


class _RoTunables:
    """Read-only twin of limits.Tunables (that one may write on load): the live copy in `tunables`, else the file."""

    def __init__(self, db, path: Path | None = None):
        self._data: dict = {}
        try:
            row = db.one("SELECT value FROM tunables WHERE key='all'")
            if row:
                self._data = json.loads(row["value"])
            elif path is not None and Path(path).exists():
                import yaml
                self._data = yaml.safe_load(Path(path).read_text()) or {}
        except Exception:
            self._data = {}

    def get(self, *keys, default=None):
        cur = self._data
        for k in keys:
            try:
                cur = cur[k]
            except (KeyError, TypeError):
                return default
        return cur


class RoCtx:
    """Just enough of leadbot.context.Context for the forms lane's own read helpers (pick_firms, rotation_due,
    forms_cap_today, done_today), on a read-only database. Any write would raise (query_only)."""

    def __init__(self, db, limits, settings=None, now: datetime | None = None, tunables_path: Path | None = None):
        self.db, self.limits, self.settings = db, limits, settings
        self._now = (now or datetime.now(timezone.utc)).astimezone(UK)
        self.tunables = _RoTunables(db, tunables_path)

    def now(self) -> datetime:
        return self._now

    @property
    def dry_run(self) -> bool:
        return bool(getattr(self.settings, "dry_run", False))

    @property
    def paused(self) -> bool:
        return self.db.kv_get("paused") == "1"

    @property
    def forms_paused(self) -> bool:
        return self.db.kv_get("forms_paused") == "1"


BIG = 100_000


def lane_state(ctx: RoCtx) -> dict:
    """Form candidates right now, picked exactly as the lane would (new firms / 2-week rotation), today's forms vs
    cap and whether the lane may run at all. Falls back to plain counts if the lane's code can't be used."""
    out: dict = {"exact": False}
    try:
        from ..forms.submit import _attempt_key, _not_now, done_today, pick_firms, rotation_due
        rot = {r["id"] for r in rotation_due(ctx, BIG)}
        picked = pick_firms(ctx, BIG)
        out["rotation_due"] = sum(1 for r in picked if r["id"] in rot)
        out["new"] = len(picked) - out["rotation_due"]
        out["not_now"] = _not_now(ctx)
        out["done_today"] = done_today(ctx)
        key = _attempt_key(ctx)
        out["exact"] = True
    except Exception as e:                                   # old code / odd DB: approximate, and say so
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        key = "form_try:"
        out["new"] = ctx.db.scalar(
            "SELECT COUNT(*) FROM firms f WHERE f.status='verified' AND f.channel='form' AND NOT EXISTS ("
            "SELECT 1 FROM messages m WHERE m.firm_id=f.id AND m.channel='form' AND m.sent_at IS NOT NULL)", (), 0)
        out["rotation_due"] = None
    try:
        from ..forms.caps import forms_cap_today
        out["cap"] = forms_cap_today(ctx)
    except Exception:
        out["cap"] = None
    today = ctx.now().date().isoformat()
    out["tried_today"] = ctx.db.scalar("SELECT COUNT(*) FROM kv WHERE key LIKE ? AND value=?", (key + "%", today), 0)
    out["verified_form"] = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status='verified' AND channel='form'", (), 0)
    out["waiting_for_checker"] = ctx.db.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('found','checking')", (), 0)
    return out


def cap_reached_at(db, now: datetime, cap: int | None) -> datetime | None:
    """When today's cap-th real form went out (UTC), if it has."""
    if not cap:
        return None
    day = now.astimezone(timezone.utc).date()
    lo, hi = f"{day.isoformat()} 00:00:00", f"{(day + timedelta(days=1)).isoformat()} 00:00:00"
    r = db.all("SELECT sent_at FROM messages WHERE channel='form' AND status IN ('sent','failed','sending') "
               "AND sent_at >= ? AND sent_at < ? ORDER BY sent_at LIMIT 1 OFFSET ?", (lo, hi, cap - 1))
    return _parse(r[0]["sent_at"]) if r else None


# ------------------------------------------------------------------ output
def _pct(a: float, b: float) -> str:
    return f"{a / b:.0%}" if b else "-"


def _hour_label(h) -> str:
    return f"{h.start:%H:%M}-{h.end:%H:%M}"


def _skips_short(c: Counter) -> str:
    return ", ".join(f"{k} {n}" for k, n in sorted(c.items(), key=lambda kv: (-kv[1], SKIP_ORDER.index(kv[0])
                                                                                 if kv[0] in SKIP_ORDER else 99)))


def _worker_lines(h, window: float, indent: str) -> list[str]:
    """'worker 1: 3 runs, 12 forms (17/h), tried 20 · pacing 40%, loading+filling 35%, idle 25%' per worker."""
    out = []
    for w in range(max(h.n_workers, max(h.workers, default=-1) + 1)):
        wh = h.workers.get(w, WorkerHour())
        idle = max(0.0, window - wh.busy_secs)
        out.append(f"{indent}worker {w + 1}: {wh.runs} runs, {wh.real} forms"
                   + (f" ({wh.real * 3600 / window:.0f}/h)" if window >= 60 else "")
                   + f", tried {wh.attempted:.0f}"
                   + (f", {wh.claimed_elsewhere} already taken by the other worker" if wh.claimed_elsewhere else "")
                   + f" · pacing {_pct(wh.pacing_secs, window)}, loading+filling {_pct(wh.working_secs, window)}, "
                     f"idle {_pct(idle, window)}")
    return out


def render(res: dict) -> str:
    now, out = res["now"], []
    out.append(f"FORMS RATE · last {res['hours']} h to {now:%a %d %b %H:%M} UK · read-only")
    out.append("")
    out.append("Forms lane, hour by hour:")
    for h in res["forms"]:
        attempted = h.real + h.skipped
        line = (f"  {_hour_label(h)}  sent {h.sent}"
                + (f" (+{h.unconfirmed} unconfirmed)" if h.unconfirmed else "")
                + (f", {h.failed} failed" if h.failed else "")
                + (f", {h.dry_run} filled (dry run)" if h.dry_run else "")
                + f" · tried {attempted}"
                + (f" ({h.tried_new} new, {h.tried_rotation} rotation)" if h.tried_new + h.tried_rotation else "")
                + (f" · skipped {h.skipped} [{_skips_short(h.skips)}]" if h.skipped else ""))
        out.append(line)
        if h.window_secs >= 60:
            out.append(f"               runs {h.runs}" + (f" ({h.ran_out} ran out of firms)" if h.ran_out else "")
                       + (f" · {h.n_workers} workers" if h.n_workers > 1 else "")
                       + f" · window time: pacing {_pct(h.pacing_secs, h.cap_secs)}, loading+filling "
                       f"{_pct(h.working_secs, h.cap_secs)}, idle {_pct(h.idle_secs, h.cap_secs)}"
                       + (f" · {h.working_secs / attempted:.0f} s per form" if attempted else "")
                       + f" · {h.per_hour:.0f}/h")
            if h.n_workers > 1 or any(w for w in h.workers):
                out.extend(_worker_lines(h, h.window_secs, "               "))
        out.append(f"               -> {h.verdict()}")
    t = res["total"]
    if t.n_workers > 1 or any(w for w in t.workers):
        out.append("")
        out.append(f"Per worker (whole period, {res['lane'].get('workers', 1)} configured):")
        out.extend(_worker_lines(t, t.window_secs, "  "))
    out.append("")
    if t.skips:
        out.append("Skip reasons (whole period):")
        for (cat, reason), n in t.reasons.most_common(12):
            out.append(f"  {n:4}  {cat}: {reason}")
        out.append("")
    if t.gate:
        out.append("Send-gate refusals (whole period):")
        for reason, n in t.gate.most_common(8):
            out.append(f"  {n:4}  {reason}")
        out.append("")
    c = res["lane"]
    rot = "?" if c.get("rotation_due") is None else c["rotation_due"]
    out.append(f"Form candidates now{'' if c.get('exact') else ' (approximate)'}: {c['new']} new form-ready firms · "
               f"{rot} due for the 2-week rotation · {c['tried_today']} already tried today "
               f"(of {c['verified_form']} verified form firms) · {c['waiting_for_checker']} firms waiting for the checker")
    if c.get("cap") is not None:
        line = f"Today: {c.get('done_today', '?')} real forms of a {c['cap']} cap"
        if c.get("cap_reached_at"):
            line += f" (cap reached {c['cap_reached_at'].astimezone(UK):%H:%M})"
        out.append(line + (f" · lane not running now: {c['not_now']}" if c.get("not_now") else ""))
    elif c.get("not_now"):
        out.append(f"Lane not running now: {c['not_now']}")
    out.append("")
    out.append("Checker, hour by hour:")
    for h in res["checker"]:
        top = "; ".join(f"{r} {n}" for r, n in h.reasons.most_common(3))
        out.append(f"  {_hour_label(h)}  {h.checked} checked ({h.per_min:.1f}/min) -> form-ready {h.form} "
                   f"({_pct(h.form, h.checked)}), email {h.email}, rejected {h.rejected}"
                   + (f" [{top}]" if top else ""))
    out.append("")
    ck = CheckHour(res["checker"][0].start, now)
    for h in res["checker"]:
        for k in ("checked", "form", "email", "other_verified", "rejected"):
            setattr(ck, k, getattr(ck, k) + getattr(h, k))
        ck.reasons.update(h.reasons)
    top = "; ".join(f"{r} {n}" for r, n in ck.reasons.most_common(3))
    out.append(f"CHECKER ({res['hours']} h): {checker_verdict(ck)} · {ck.checked} checked = {ck.per_min:.1f}/min · "
               f"form-ready {ck.form} ({_pct(ck.form, ck.checked)}) · email {ck.email} · rejected {ck.rejected}"
               + (f" (top: {top})" if top else ""))
    verdict = forms_verdict(t)
    out.append(f"MAIN LIMIT ({res['hours']} h): {verdict} · {t.real} forms in "
               f"{t.window_secs / 3600:.1f} window-hours = {t.per_hour:.0f}/h (design allows ~{FULL_RATE}+/h)")
    tried = t.real + t.skipped
    if t.skipped and not verdict.startswith("too many skips"):
        cat, n = t.skips.most_common(1)[0]
        out.append(f"  then: skips {_pct(t.skipped, tried)} of {tried} tried (most: {cat} {n})")
    return "\n".join(out)


def checker_verdict(ck: CheckHour) -> str:
    if ck.checked == 0:
        return "checker idle (nothing checked)"
    if ck.form / ck.checked < 0.15:
        top = ck.reasons.most_common(1)
        why = f" - most rejected: {top[0][0]}" if top else ""
        return f"few firms come out form-ready ({_pct(ck.form, ck.checked)}){why}"
    return "checker feeding the forms lane"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m leadbot.tools.forms_rate",
                                 description="Read-only: why forms go out at the rate they do, hour by hour.")
    ap.add_argument("--hours", type=int, default=3, help="how many clock hours back (default 3)")
    ap.add_argument("--db", help="database path (default: the bot's)")
    a = ap.parse_args(argv)
    from ..audit import RODB
    from ..config import load_settings
    from ..limits import Limits
    st = load_settings()
    db = RODB(Path(a.db) if a.db else st.db_path)
    try:
        limits = Limits(st.limits_path)
    except Exception:
        limits = None
    tun = getattr(st, "tunable_path", None) or (Path(st.limits_path).parent / "tunable.yaml")
    print(render(analyse(db, limits, hours=a.hours, settings=st, tunables_path=tun)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
