"""Daily supply watch (B6, 16 Dec): `python -m leadbot.supply --watch` - read-only, one line per day for the last 7
days, so the lead sees at a glance what the 7-day form rotation (Ray, 16 Dec 15:14 UK: forms.rotation_days 14 -> 7)
and the new sources do:

- new form-ready firms by source: checker 'verified' events with channel form (distinct firms), by the firm's source
  ('directory:safeagent' -> safeagent, 'companies_house:...' -> companies_house), plus firms moved back to forms by
  the re-looks (form_found_again / form_refound events);
- forms tried / accepted, first vs rotation: the bot's own Send clicks (forms/clicks.py: by clicked_at, older rows by
  sent_at; never Ray's CAPTCHA queue or send-by-hand rows) and of those the ones the site accepted (the cap's own
  rule, forms/submit._ACCEPTED). Rotation forms are split by the gap since the firm's previous touch (our messages
  that reached them + Ray's contact history): 7-13 days = due ONLY because of the 7-day rotation (the wave),
  14 days or more = due under the old 14-day rule as well;
- opt-outs ('stop' replies) and complaints per 100 touches: reply categories stop / complaint, Ray's inbox stops
  (ray_inbox_stop, always a stop) and the do-not-contact rows the bot's own complaint handlers wrote (reason
  'complained...'), one per firm domain a day; touches = the bot's form clicks + cold emails sent that day. How many came after a 7-13 day rotation form is shown separately.

Days are UTC days (= UK days in winter); today is counted so far. Nothing is written: it works on a read-only
database (supply.main opens one). Allowlisted for the diag channel: `leadbot supply --watch`."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, timedelta, timezone

DAYS = 7
WAVE = (7, 14)               # rotation gap in days [7, 14): only due because rotation_days went 14 -> 7
TOP_SOURCES = 4
COLD_KINDS = ("first", "followup", "prospect", "rotation")      # checker.gate.COLD_KINDS
NOT_A_TOUCH = "forms_used:worked_not_sent"                      # Ray's 8-10 Dec list: nothing reached them


def _utc_day(ctx) -> date:
    return ctx.now().astimezone(timezone.utc).date()


def _ts(d: date) -> str:
    return f"{d.isoformat()} 00:00:00"


def _cols(db, table: str) -> set[str]:
    try:
        return {r["name"] for r in db.all(f"PRAGMA table_info({table})")}
    except Exception:                                    # noqa: BLE001
        return set()


def source_label(source: str | None) -> str:
    s = (source or "").strip()
    if not s:
        return "unknown"
    if s.startswith("directory:"):
        return s.split(":", 1)[1] or "directory"
    return s.split(":", 1)[0] or "unknown"


def _domain_key(d: str | None) -> str | None:
    d = (d or "").strip().lower()
    if not d:
        return None
    d = d.split("@")[-1].removeprefix("www.").strip(".")
    try:
        from .finder.store import registrable
        return registrable(d) if "." in d else d
    except Exception:                                    # noqa: BLE001
        return d


def _day_of(ts: str | None) -> str | None:
    return (ts or "")[:10] or None


# ------------------------------------------------------------------ supply
def new_form_ready(ctx, lo: str, hi: str) -> dict[str, Counter]:
    out: dict[str, Counter] = {}
    rows = ctx.db.all(
        "SELECT substr(e.ts, 1, 10) AS d, f.source AS source, COUNT(DISTINCT e.firm_id) AS n FROM events e "
        "LEFT JOIN firms f ON f.id = e.firm_id WHERE e.type='verified' AND e.ts >= ? AND e.ts < ? "
        "AND json_extract(e.data, '$.channel')='form' GROUP BY d, f.source", (lo, hi))
    for r in rows:
        out.setdefault(r["d"], Counter())[source_label(r["source"])] += int(r["n"] or 0)
    return out


def back_to_forms(ctx, lo: str, hi: str) -> Counter:
    c: Counter = Counter()
    for r in ctx.db.all("SELECT substr(ts, 1, 10) AS d, COUNT(DISTINCT firm_id) AS n FROM events WHERE type IN "
                        "('form_found_again','form_refound') AND ts >= ? AND ts < ? GROUP BY d", (lo, hi)):
        c[r["d"]] += int(r["n"] or 0)
    return c


# ------------------------------------------------------------------ forms tried / accepted
def _previous_touch(ctx, firm_id: int, domain: str | None, msg_id: int, t: str) -> date | None:
    """The firm's last touch before this message: our messages that reached them (the gate's touches() rule) or Ray's
    contact history for its domain."""
    prev = ctx.db.scalar(
        "SELECT MAX(COALESCE(sent_at, created_at)) FROM messages WHERE firm_id=? AND id != ? AND "
        "(status IN ('sent','sending') OR (channel='form' AND status='failed' AND sent_at IS NOT NULL)) "
        "AND COALESCE(sent_at, created_at) < ?", (firm_id, msg_id, t))
    best = None
    if prev:
        try:
            best = date.fromisoformat(prev[:10])
        except ValueError:
            best = None
    dom = _domain_key(domain)
    if dom:
        h = ctx.db.scalar("SELECT MAX(contacted_on) FROM contact_history WHERE domain IN (?, ?) AND source != ? "
                          "AND contacted_on < ?", (dom, f"www.{dom}", NOT_A_TOUCH, t[:10]))
        try:
            hd = date.fromisoformat(str(h)[:10]) if h else None
        except ValueError:
            hd = None
        if hd and (best is None or hd > best):
            best = hd
    return best


def rotation_class(ctx, firm_id: int, domain: str | None, msg_id: int, t: str) -> str:
    prev = _previous_touch(ctx, firm_id, domain, msg_id, t)
    if prev is None:
        return "rot?"
    gap = (date.fromisoformat(t[:10]) - prev).days
    return "rot7" if WAVE[0] <= gap < WAVE[1] else "rot14" if gap >= WAVE[1] else "rot<7"


def form_clicks(ctx, lo: str, hi: str) -> list[dict]:
    """The bot's own Send clicks in [lo, hi): day, kind class (first / rot7 / rot14 / other), accepted."""
    from .forms import clicks as K
    cols = _cols(ctx.db, "messages")
    try:
        from .forms.submit import _ACCEPTED
    except Exception:                                    # noqa: BLE001
        _ACCEPTED = "status='sent'"
    if "proof_level" not in cols:
        _ACCEPTED = "status='sent'"
    if K.COL in cols:
        t_expr, where, args = f"COALESCE({K.COL}, sent_at)", K.WHERE, (lo, hi, lo, hi)
    else:
        t_expr, where, args = "sent_at", f"{K.CLICK} AND sent_at >= ? AND sent_at < ?", (lo, hi)
    rows = ctx.db.all(f"SELECT id, firm_id, kind, {t_expr} AS t, CASE WHEN {_ACCEPTED} THEN 1 ELSE 0 END AS acc "
                      f"FROM messages WHERE {where} ORDER BY t", args)
    doms = {}
    out = []
    for r in rows:
        kind = r["kind"] or ""
        t = r["t"] or lo
        if kind == "first":
            cls = "first"
        elif kind == "rotation":
            if r["firm_id"] not in doms:
                f = ctx.db.one("SELECT domain FROM firms WHERE id=?", (r["firm_id"],))
                doms[r["firm_id"]] = f["domain"] if f else None
            cls = rotation_class(ctx, r["firm_id"], doms[r["firm_id"]], r["id"], t)
        else:
            cls = "other"
        out.append({"id": r["id"], "firm_id": r["firm_id"], "day": _day_of(t), "t": t, "cls": cls,
                    "acc": int(r["acc"] or 0)})
    return out


def emails_sent(ctx, lo: str, hi: str) -> Counter:
    c: Counter = Counter()
    q = ",".join("?" * len(COLD_KINDS))
    for r in ctx.db.all(f"SELECT substr(sent_at, 1, 10) AS d, COUNT(*) AS n FROM messages WHERE channel='email' AND "
                        f"status='sent' AND kind IN ({q}) AND sent_at >= ? AND sent_at < ? GROUP BY d",
                        (*COLD_KINDS, lo, hi)):
        c[r["d"]] += int(r["n"] or 0)
    return c


# ------------------------------------------------------------------ opt-outs / complaints
def stops(ctx, lo: str, hi: str) -> list[dict]:
    """One row per firm domain (or address) a day: kind 'stop' | 'complaint' (a complaint wins), firm_id, first time."""
    seen: dict[tuple[str, str], dict] = {}

    def add(day, key, kind, firm_id, t):
        if not day or not key:
            return
        cur = seen.get((day, key))
        if cur is None:
            seen[(day, key)] = {"day": day, "key": key, "kind": kind, "firm_id": firm_id, "t": t}
            return
        if kind == "complaint":
            cur["kind"] = "complaint"
        cur["firm_id"] = cur["firm_id"] or firm_id
        cur["t"] = min(cur["t"] or t, t or cur["t"])

    rcols = _cols(ctx.db, "replies")
    dom_col = "r.from_domain" if "from_domain" in rcols else "NULL"
    for r in ctx.db.all(f"SELECT r.firm_id, r.from_addr, {dom_col} AS from_domain, r.category, r.received_at, "
                        "f.domain FROM replies r LEFT JOIN firms f ON f.id = r.firm_id WHERE r.category IN "
                        "('stop','complaint') AND r.received_at >= ? AND r.received_at < ?", (lo, hi)):
        key = _domain_key(r["domain"]) or _domain_key(r["from_domain"]) or _domain_key(r["from_addr"])
        add(_day_of(r["received_at"]), key, r["category"], r["firm_id"], r["received_at"])
    # Ray's own inbox (ray_sync): keyword-sorted 'please stop' mails - always STOPS here. Its 'complaint' verdict is a
    # keyword guess and wrote no complaint anywhere (B6 16 Dec: 15 Dec showed 'complaint 5' while the replies table
    # held 0 complaints that day: 1 stop reply + 12 stops from Ray's inbox).
    for r in ctx.db.all("SELECT e.ts, e.firm_id, e.data, f.domain FROM events e LEFT JOIN firms f ON f.id = e.firm_id "
                        "WHERE e.type='ray_inbox_stop' AND e.ts >= ? AND e.ts < ?", (lo, hi)):
        try:
            d = json.loads(r["data"] or "{}") or {}
        except ValueError:
            d = {}
        key = _domain_key(r["domain"]) or _domain_key(d.get("domain")) or _domain_key(d.get("address"))
        firm_id = r["firm_id"]
        if firm_id is None and key:
            f = ctx.db.one("SELECT id FROM firms WHERE domain IN (?, ?) ORDER BY id LIMIT 1", (key, f"www.{key}"))
            firm_id = f["id"] if f else None
        add(_day_of(r["ts"]), key, "stop", firm_id, r["ts"])
    # real complaints only: a reply classified 'complaint' (above), or a do-not-contact row the bot's own complaint
    # handlers wrote (replies._dnc 'complained', forms.on_complaint 'complained about form'; sources reply / forms) -
    # never Ray's exclusion lists, never a cleared row
    scols = _cols(ctx.db, "suppression")
    cleared = "AND COALESCE(s.cleared, '') = ''" if "cleared" in scols else ""
    for r in ctx.db.all(f"SELECT s.kind, s.value, s.created_at FROM suppression s WHERE s.kind IN ('domain','email') "
                        f"AND s.source IN ('reply','forms') AND lower(s.reason) LIKE '%complain%' {cleared} "
                        "AND s.created_at >= ? AND s.created_at < ?", (lo, hi)):
        key = _domain_key(r["value"])
        f = ctx.db.one("SELECT id FROM firms WHERE domain IN (?, ?) ORDER BY id LIMIT 1", (key, f"www.{key}")) \
            if key else None
        add(_day_of(r["created_at"]), key, "complaint", f["id"] if f else None, r["created_at"])
    return sorted(seen.values(), key=lambda x: (x["day"], x["key"]))


def after_what(ctx, firm_id: int | None, t: str) -> str:
    """What the firm last got from the bot before this stop / complaint: first | rot7 | rot14 | email | ..."""
    if not firm_id:
        return "unknown"
    m = ctx.db.one("SELECT id, channel, kind, COALESCE(sent_at, created_at) AS t FROM messages WHERE firm_id=? AND "
                   "(status IN ('sent','sending') OR (channel='form' AND status='failed' AND sent_at IS NOT NULL)) "
                   "AND COALESCE(sent_at, created_at) <= ? ORDER BY COALESCE(sent_at, created_at) DESC, id DESC "
                   "LIMIT 1", (firm_id, t))
    if m is None:
        return "nothing from the bot"
    if m["channel"] != "form":
        return "email"
    if m["kind"] == "rotation":
        f = ctx.db.one("SELECT domain FROM firms WHERE id=?", (firm_id,))
        return rotation_class(ctx, firm_id, f["domain"] if f else None, m["id"], m["t"])
    return "first" if m["kind"] == "first" else "other form"


# ------------------------------------------------------------------ the watch
def _pct(a: int, b: int) -> str:
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "0/0"


def collect(ctx, days: int = DAYS) -> dict:
    today = _utc_day(ctx)
    ds = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
    lo, hi = _ts(ds[0]), _ts(today + timedelta(days=1))
    new = new_form_ready(ctx, lo, hi)
    again = back_to_forms(ctx, lo, hi)
    clicks = form_clicks(ctx, lo, hi)
    mails = emails_sent(ctx, lo, hi)
    st = stops(ctx, lo, hi)
    for s in st:
        s["after"] = after_what(ctx, s["firm_id"], s["t"] or hi)
    out = {"days": [], "today": today.isoformat()}
    for d in ds:
        k = d.isoformat()
        cl = [c for c in clicks if c["day"] == k]
        by = {cls: (sum(c["acc"] for c in cl if c["cls"] == cls), sum(1 for c in cl if c["cls"] == cls))
              for cls in ("first", "rot7", "rot14", "rot<7", "rot?", "other")}
        ss = [s for s in st if s["day"] == k]
        out["days"].append({
            "day": k, "new": dict(new.get(k, Counter()).most_common()), "again": again.get(k, 0),
            "forms": by, "tried": len(cl), "accepted": sum(c["acc"] for c in cl), "emails": mails.get(k, 0),
            "stops": sum(1 for s in ss if s["kind"] == "stop"),
            "complaints": sum(1 for s in ss if s["kind"] == "complaint"),
            "after_rot7": sum(1 for s in ss if s["after"] == "rot7")})
    return out


def _row_text(r: dict, today: str) -> str:
    d = date.fromisoformat(r["day"])
    label = d.strftime("%a %d %b") + (" (so far)" if r["day"] == today else "")
    n_new = sum(r["new"].values())
    top = list(r["new"].items())
    src = ", ".join(f"{k} {v}" for k, v in top[:TOP_SOURCES])
    if len(top) > TOP_SOURCES:
        src += f", +{sum(v for _, v in top[TOP_SOURCES:])} more"
    f = r["forms"]
    rot_other = sum(f[k][1] for k in ("rot<7", "rot?"))
    touches = r["tried"] + r["emails"]
    bad = r["stops"] + r["complaints"]
    rate = f"{100 * bad / touches:.1f}/100" if touches else "-"
    parts = [f"{label}: new form-ready {n_new}" + (f" ({src})" if src else "")
             + (f" +{r['again']} back to forms" if r["again"] else ""),
             f"first {_pct(*f['first'])}", f"rotation 7-13 d {_pct(*f['rot7'])}", f"14 d+ {_pct(*f['rot14'])}"]
    if rot_other:
        parts.append(f"other rotation {_pct(f['rot<7'][0] + f['rot?'][0], rot_other)}")
    if f["other"][1]:
        parts.append(f"other {_pct(*f['other'])}")
    parts.append(f"stop {r['stops']}, complaint {r['complaints']} / {touches} touches = {rate}"
                 + (f" ({r['after_rot7']} after a 7-13 d rotation form)" if r["after_rot7"] else ""))
    return " · ".join(parts)


def watch(ctx, days: int = DAYS) -> str:
    data = collect(ctx, days)
    try:
        rot = ctx.limits.get("forms", "rotation_days", default=14) if ctx.limits is not None else "?"
    except Exception:                                    # noqa: BLE001
        rot = "?"
    try:
        at = ctx.now().strftime("%a %d %b %H:%M")
    except Exception:                                    # noqa: BLE001
        at = "?"
    lines = [f"Supply watch {at} (UK) - last {days} days, UTC days; forms 'tried' = our Send clicks, 'accepted' = "
             f"the site took it; rotation split by days since the firm's last touch (now forms.rotation_days "
             f"{rot})"]
    lines += [_row_text(r, data["today"]) for r in data["days"]]
    tot = Counter()
    for r in data["days"]:
        for k in ("first", "rot7", "rot14"):
            tot[k + "_acc"] += r["forms"][k][0]
            tot[k + "_n"] += r["forms"][k][1]
        tot["new"] += sum(r["new"].values())
        tot["again"] += r["again"]
        tot["touches"] += r["tried"] + r["emails"]
        tot["bad"] += r["stops"] + r["complaints"]
        tot["after_rot7"] += r["after_rot7"]
    src = Counter()
    for r in data["days"]:
        src.update(r["new"])
    lines.append(f"{days} days: new form-ready {tot['new']}"
                 + (f" ({', '.join(f'{k} {v}' for k, v in src.most_common(6))})" if src else "")
                 + (f" +{tot['again']} back to forms" if tot["again"] else "")
                 + f" · first {_pct(tot['first_acc'], tot['first_n'])} · rotation 7-13 d "
                   f"{_pct(tot['rot7_acc'], tot['rot7_n'])} · 14 d+ {_pct(tot['rot14_acc'], tot['rot14_n'])} · "
                   f"stops + complaints {tot['bad']} / {tot['touches']} touches"
                 + (f" = {100 * tot['bad'] / tot['touches']:.1f}/100" if tot["touches"] else ""))
    wave_days = [r["day"] for r in data["days"] if r["forms"]["rot7"][1]]
    if wave_days:
        n, acc = tot["rot7_n"], tot["rot7_acc"]
        lines.append(f"7-day rotation wave (forms due only because of the 7-day rotation) since "
                     f"{date.fromisoformat(wave_days[0]).strftime('%a %d %b')}: {n} tried, {acc} accepted "
                     f"({100 * acc / n:.0f}%) vs first forms "
                     f"{(100 * tot['first_acc'] / tot['first_n']) if tot['first_n'] else 0:.0f}% · "
                     f"{tot['after_rot7']} stop / complaint after a wave form "
                     f"({100 * tot['after_rot7'] / n:.1f} per 100 wave forms)")
    else:
        lines.append("7-day rotation wave: no rotation form with a 7-13 day gap yet")
    return "\n".join(lines)

