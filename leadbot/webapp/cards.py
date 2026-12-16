"""More dashboard cards, read-only (a mode=ro, query_only connection): warm leads, tenders & portals, and what's
stopping forms. Each function takes (conn, limits, now, dry_run) and returns plain JSON-able data; server.py adds
them to the /api/dashboard answer (each one fails on its own, never the whole page)."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _uk_time(utc: str | None) -> str:
    try:
        return datetime.strptime(utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK) \
            .strftime("%d %b %H:%M")
    except (TypeError, ValueError):
        return ""


def _wait(hours: float | None, days: int | None) -> str:
    if hours is not None:
        h = float(hours)
        return f"{int(h)} working hours" if h < 48 else f"{int(h // 8)} working days"
    if days is not None:
        return f"{days} working day{'s' if days != 1 else ''}"
    return ""


# ------------------------------------------------------------------ warm leads
class _ReadOnlyDB:
    """Just enough of leadbot.db.DB for leadbot.warm's read paths, over the read-only connection."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def all(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchall()

    def one(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql, params=(), default=None):
        r = self.one(sql, params)
        return default if r is None or r[0] is None else r[0]

    def kv_get(self, key, default=None):
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return default if r is None or r[0] is None else r[0]


class _ReadOnlyCtx:
    def __init__(self, conn, now: datetime):
        self.db = _ReadOnlyDB(conn)
        self._now = now

    def now(self) -> datetime:
        return self._now


def warm_leads(conn, limits, now: datetime, dry_run: bool) -> dict:
    """Stages, the oldest reply waiting on us and the next actions. Uses agent 9's warm_card.card_data(conn) when
    it exists, else leadbot.warm's own (read-only) stage logic."""
    try:
        from . import warm_card                                     # type: ignore[attr-defined]
        if hasattr(warm_card, "card_data"):
            try:
                d = warm_card.card_data(conn, now)
            except TypeError:
                d = warm_card.card_data(conn)
            if isinstance(d, dict):
                return {**_from_warm_card(d), "source": "warm_card"}
    except ImportError:
        pass
    from .. import warm
    rows = warm.leads(_ReadOnlyCtx(conn, now))
    counts = Counter(r["stage"] for r in rows)
    stages = [{"stage": s, "label": warm.STAGE_LABEL[s], "n": counts.get(s, 0)} for s in warm.STAGES]
    open_rows = [r for r in rows if r["stage"] not in ("approved", "lost")]
    us = [r for r in open_rows if r.get("waiting_on") == "us"]
    oldest = max(us, key=lambda r: r.get("waiting_hours") or 0) if us else None
    actions = [{"firm": r["name"], "domain": r.get("domain") or "", "stage": warm.STAGE_LABEL[r["stage"]],
                "waiting_on": r.get("waiting_on"), "wait": _wait(r.get("waiting_hours"), r.get("waiting_days")),
                "next": r["next_action"], "last": (r.get("snippet") or "")[:160],
                "when": _uk_time(r.get("last_in"))} for r in open_rows[:10]]
    return {"source": "warm", "total": len(rows), "stages": stages,
            "oldest_on_us": {"firm": oldest["name"], "wait": _wait(oldest.get("waiting_hours"), None)} if oldest else None,
            "actions": actions}


def _from_warm_card(d: dict) -> dict:
    """Agent 9's card_data ({counts, labels, rows, urgent, won_this_week}) in this card's shape (extra keys kept)."""
    if "stages" in d and "actions" in d:
        return d
    labels = d.get("labels") or {}
    counts = d.get("counts") or {}
    order = list(labels) or list(counts)
    stages = [{"stage": s, "label": labels.get(s, s.replace("_", " ")), "n": int(counts.get(s, 0) or 0)} for s in order]
    rows = d.get("rows") or []
    open_rows = [r for r in rows if r.get("stage") not in ("approved", "lost")]
    on_us = [r for r in open_rows if str(r.get("waiting", "")).startswith("waiting on us")]
    oldest = on_us[0] if on_us else None                       # warm.leads already puts the longest wait first
    actions = [{"firm": r.get("firm", ""), "domain": r.get("domain", ""), "stage": r.get("stage_label") or r.get("stage"),
                "waiting_on": "us" if r in on_us else "them", "wait": r.get("waiting", ""), "next": r.get("next", ""),
                "urgent": bool(r.get("urgent")), "portals": r.get("portals") or [], "last": r.get("text", ""),
                "when": r.get("last_when", "")} for r in open_rows[:10]]
    return {**d, "stages": stages, "actions": actions,
            "oldest_on_us": {"firm": oldest.get("firm", ""), "wait": str(oldest.get("waiting", ""))
                             .replace("waiting on us ", "")} if oldest else None}


# ------------------------------------------------------------------ tenders & portals
_CLOSES = re.compile(r"Closes\s+(?:[A-Za-z]{3,9}\s+)?(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})")


def tender_deadline(detail: str | None) -> date | None:
    m = _CLOSES.search(detail or "")
    if not m:
        return None
    try:
        return date(int(m.group(3)), MONTHS.index(m.group(2)[:3].lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


def _link(url: str | None) -> str:
    return url if (url or "").startswith(("https://", "http://")) else ""


_SHEET_KEY = re.compile(r"/sheet\s+([a-z0-9][a-z0-9_-]{0,40})\b")
SHEET_MAX = 4000


def portal_sheet(conn, detail: str | None) -> tuple[str, str]:
    """(key, copy-ready registration sheet) for a portal queue item: the key comes from the item's
    'send /sheet <key>' hint, the text from kv portal_sheet:<key> (agent 10). ('', '') when there is none."""
    m = _SHEET_KEY.search(detail or "")
    if not m:
        return "", ""
    key = m.group(1)
    try:
        r = conn.execute("SELECT value FROM kv WHERE key=?", (f"portal_sheet:{key}",)).fetchone()
    except sqlite3.Error:
        return key, ""
    text = (r[0] if r else "") or ""
    return key, text[:SHEET_MAX]


def tenders_portals(conn, limits, now: datetime, dry_run: bool) -> dict:
    today = now.date()
    week_end = today + timedelta(days=7)
    rows = conn.execute("SELECT id, kind, title, detail, url, status, created_at FROM ray_queue "
                        "WHERE kind IN ('tender','portal') ORDER BY id DESC LIMIT 500").fetchall()
    open_t, closing, no_date, open_p = [], [], 0, []
    done = Counter()
    month_ago = _utc(now - timedelta(days=30))
    for r in rows:
        if r["status"] != "open":
            if r["status"] == "done" and (r["created_at"] or "") >= month_ago:
                done[r["kind"]] += 1
            continue
        if r["kind"] == "tender":
            dl = tender_deadline(r["detail"])
            if dl is not None and dl < today:
                continue                                  # closed already: not worth showing
            item = {"title": r["title"], "url": _link(r["url"]), "added": _uk_time(r["created_at"]),
                    "deadline": dl.strftime("%a %d %b") if dl else "", "days_left": (dl - today).days if dl else None}
            open_t.append(item)
            if dl is None:
                no_date += 1
            elif dl <= week_end:
                closing.append(item)
        else:
            d = r["detail"] or ""
            key, sheet = portal_sheet(conn, d)
            note = _SHEET_KEY.sub("", d).replace("Copy-ready answers: send", "").strip()
            open_p.append({"title": r["title"], "url": _link(r["url"]), "added": _uk_time(r["created_at"]),
                           "paid": bool(re.search(r"\bPAID\b", d)), "note": " ".join(note.split())[:200],
                           "key": key, "sheet": sheet})
    closing.sort(key=lambda x: x["days_left"])
    open_t.sort(key=lambda x: (x["days_left"] is None, x["days_left"] if x["days_left"] is not None else 0))
    return {"tenders_open": len(open_t), "closing_this_week": closing[:10], "no_deadline": no_date,
            "tenders": open_t[:10], "portals_open": len(open_p), "portals": open_p[:10],
            "done_30d": {"tenders": done["tender"], "portals": done["portal"]}}


# ------------------------------------------------------------------ what's stopping forms
# category -> (plain words, one-line hint). Categories come from forms/inspect.py and forms/submit.py.
# Still stopping a form today:
BLOCKERS = {
    "captcha": ("Has a CAPTCHA", "goes to your CAPTCHA queue: the bot never solves one"),
    "date_of_birth": ("Asks for a date of birth", "personal data we never give"),
    "bank_details": ("Asks for bank details", "never typed by the bot"),
    "tax_number": ("Asks for a UTR / tax number", "never typed by the bot"),
    "password": ("Wants an account and password", "sign-ups are for you to do, never the bot"),
    "file_upload": ("Needs a file upload", "we don't attach files to first enquiries"),
    "last_name": ("Needs a surname", "set the surname for forms in the bot's settings"),
    "phone_format": ("Phone box wants a format we can't match", "our number is tried in 5 formats first"),
    "declaration_tickbox": ("Requires a legal declaration tick", "declarations, credit checks and signatures need you"),
    "signup_tickbox": ("Tick box on a sign-up / payment page", "nothing is ticked on sign-up or payment pages"),
    "other_tickbox": ("Requires an odd tick box", "'I'm over 18', 'happy to be contacted', 'Yes' are ticked now (true for "
                      "us); only boxes that would be untrue for us (e.g. 'I am a tenant') still stop a form"),
    "multi_step_stuck": ("A page of the form wouldn't move on", "one more try another day; the proof lists the boxes"),
    "message_box": ("Message box too small", "even the shortest honest version doesn't fit"),
    "field_length": ("A box too small for our details", "e.g. a 10-character email box"),
    "firewall": ("Their firewall turns the bot away", "never got round: it's on your 'send by hand' list"),
    "mail_broken": ("Their website's email is broken", "the message never reaches them: on your 'send by hand' list"),
    "not_connected": ("Their form shows a thank-you but sends nothing", "nothing leaves the browser, even pressed "
                      "again: not tried again, the form is marked broken"),
    "server_error": ("Their site had an error (HTTP 5xx)", "can't tell if it arrived: one more try in 6 hours, "
                     "then the form is marked broken"),
    "stale_page": ("Their page had gone stale (expired security code)", "one more try on a freshly loaded page"),
    "no_form": ("No contact form found", "none on their home or contact pages (now also checked: 'Let's talk' / "
                "'Talk to us' links, pop-up forms, Google / Jotform / HubSpot / Microsoft forms, one-line message boxes)"),
    "id_number": ("Asks for ID (date of birth, NI, passport)", "personal data we never give"),
    "bot_blocked": ("Site blocks the bot", "their firewall turns us away"),
    "no_solicitation": ("Says 'no sales enquiries'", "we respect it and don't send"),
    "residents_form": ("Residents' repair form", "meant for tenants, not suppliers"),
    "careers_form": ("Careers form", "not for business enquiries"),
}
# Used to stop forms, answered now (Ray 15 Dec: 'many of these shouldn't be blocking'): shown apart, with what the
# bot does instead
FIXED = {
    "property_address": ("Asks for a property address", "answered with our office address"),
    "address": ("Asks for a street address", "answered with our office address (71-75 Shelton Street)"),
    "postcode": ("Asks for a postcode", "answered with our postcode (WC2H 9JQ)"),
    "budget": ("Asks for a budget", "answered 'Not sure – every job is quoted'"),
    "who_are_you": ("'Who are you?' list with no fitting option", "answered with the closest property option"),
    "heard_about": ("'How did you hear about us?'", "answered 'Online search'"),
    "dropdown": ("A required list", "answered with the closest option"),
    "radio": ("Required options", "answered with the closest option"),
    "unknown_text": ("A required question we couldn't answer", "answered from our details ('New enquiry' for "
                     "reference numbers); a 'prove you're human' question goes to your CAPTCHA queue"),
    "date": ("Asks for a date", "answered with the next working day"),
    "time": ("Asks for a time", "answered 10:00"),
    "multi_step": ("Form spread over several pages", "filled page by page now"),
    "privacy_tick": ("Needs a privacy-policy tick", "ticked (you said yes)"),
    # Ray 16 Dec 04:30 / 04:33
    "marketing_tickbox": ("Requires a marketing opt-in tick", "ticked only when the form requires it (your rule); "
                          "optional ones stay unticked"),
    "flat_number": ("Asks for a flat / house number", "our office: 71-75 Shelton Street ('N/A' for a flat, '71' where "
                    "only digits fit); residents' repair forms still skipped"),
    "age": ("Asks for an age", "answered 28 (your figure); a date of birth is never given"),
    "county": ("Asks for a region / county", "London / Greater London, or the closest option in their list"),
}
# Ray 16 Dec 04:30 ('no box for our message if not ignore'): left alone on purpose - not tried, not a failure, not red
SKIPPED = {
    "no_message_box": ("No box for our message", "skipped: the form only takes contact details (call-back forms)"),
    "no_honest_answer": ("Insists on a tick that isn't true for us", "skipped: e.g. every box of 'Praise / Complaint / "
                         "I am a Landlord' required - never ticked"),
}


def blocker_words(cat: str) -> tuple[str, str]:
    if cat in BLOCKERS:
        return BLOCKERS[cat]
    if cat in FIXED:
        return FIXED[cat]
    words = re.sub(r"[^a-z0-9]+", " ", (cat or "other").lower()).strip() or "other"
    return (f"Required '{words}' field", "a field we can't fill honestly")


def form_blockers(conn, limits, now: datetime, dry_run: bool) -> dict:
    out = {}
    for label, days in (("day", 1), ("week", 7)):
        since = _utc(now - timedelta(days=days))
        cnt, skips, found, attempted = Counter(), Counter(), 0, 0
        for r in conn.execute("SELECT data FROM events WHERE type='forms_run' AND ts>=?", (since,)):
            try:
                d = json.loads(r[0] or "{}")
            except ValueError:
                continue
            for k, v in (d.get("blocked_by") or {}).items():
                try:
                    cnt[str(k)] += int(v)
                except (TypeError, ValueError):
                    continue
            for k, v in (d.get("skipped_by") or {}).items():
                try:
                    skips[str(k)] += int(v)
                except (TypeError, ValueError):
                    continue
            found += int(d.get("forms_found") or 0)
            attempted += int(d.get("attempted") or 0)
        out[label] = {"counts": dict(cnt), "skips": dict(skips), "attempted": attempted, "forms_found": found}
    cats = sorted(set(out["day"]["counts"]) | set(out["week"]["counts"]),
                  key=lambda c: (-out["week"]["counts"].get(c, 0), -out["day"]["counts"].get(c, 0), c))
    rows, fixed, skipped = [], [], []
    for c in cats:
        if c in SKIPPED:
            continue
        words, hint = blocker_words(c)
        row = {"cat": c, "label": words, "hint": hint, "day": out["day"]["counts"].get(c, 0),
               "week": out["week"]["counts"].get(c, 0)}
        (fixed if c in FIXED else rows).append(row)
    for c in SKIPPED:                       # older runs counted these as blockers: shown apart either way
        day = out["day"]["skips"].get(c, 0) + out["day"]["counts"].get(c, 0)
        week = out["week"]["skips"].get(c, 0) + out["week"]["counts"].get(c, 0)
        if week:
            skipped.append({"cat": c, "label": SKIPPED[c][0], "hint": SKIPPED[c][1], "day": day, "week": week})
    res = {"rows": rows[:10], "fixed": fixed[:10], "skipped": skipped, "attempted_day": out["day"]["attempted"],
           "attempted_week": out["week"]["attempted"]}
    try:                            # Ray 04:30: why the firewall refusals happen (by class), last 7 days
        from leadbot.forms import firewall_report as FW
        fw = FW.report(lambda sql, p: conn.execute(sql, p).fetchall(), _utc(now - timedelta(days=7)))
        line = FW.card_line(fw)
        if line:
            res["firewall_line"] = line
    except Exception:               # noqa: BLE001 - extra line only
        pass
    try:                            # agent 10: filtered before sending today (human check / mailto / broken)
        from leadbot.forms.prefilter import filtered_line
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        from leadbot.forms import by_hand as _bh
        line = filtered_line(_ReadOnlyDB(conn), _utc(day0), hand_on=_bh.enabled(limits))
        if line:
            res["filtered_line"] = line
    except Exception:               # noqa: BLE001 - extra line only
        pass
    return res


def send_by_hand(conn, limits, now: datetime, dry_run: bool) -> dict:
    """📮 Forms the bot must not send (their firewall, their broken mail): Ray sends them from his phone."""
    from leadbot.forms import by_hand
    t = by_hand.todays(conn, limits, now)
    for it in t["items"]:
        it["url"] = _link(it["url"])
        it["message"] = (it["message"] or "")[:3000]
    return t


from .registrations_card import safe_card as registrations   # noqa: E402  (agent 7)
CARDS = {"warm": warm_leads, "tenders": tenders_portals, "blockers": form_blockers, "registrations": registrations,
         "byhand": send_by_hand}


def all_cards(conn, limits, now: datetime, dry_run: bool) -> dict:
    now = now.astimezone(UK) if now.tzinfo else now.replace(tzinfo=UK)
    out = {}
    for name, fn in CARDS.items():
        try:
            out[name] = fn(conn, limits, now, dry_run)
        except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, ImportError) as e:
            out[name] = {"error": f"not available yet ({type(e).__name__})"}
    return out
