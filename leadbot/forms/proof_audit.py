"""Read-only: did our forms really reach them? Lists every form send with its evidence.

    python -m leadbot.forms.proof_audit [--days 1]

Per send: UK time, evidence level (email / server / page / unconfirmed / failed), firm, form address, the site's
own words or the server's answer, the network summary, and a flag when the form looks like the wrong place
(residents' repairs, jobs, valuations...). Older sends (before proof levels were stored) are read from the
blocked_reason and the form_sent / form_failed event. Changes nothing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from ..proof_words import LEVELS, level_of

UK = ZoneInfo("Europe/London")
EVENT_TYPES = ("form_sent", "form_sent_unconfirmed", "form_failed")
WORDS = {"email": "EMAIL ✉️", "server": "SERVER ✅", "page": "PAGE ✅", "unconfirmed": "NO-THANKS 🟡",
         "failed": "FAILED ❌"}


def _since(ctx, days: int) -> str:
    start = (ctx.now().astimezone(UK) - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0,
                                                                                 microsecond=0)
    return start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _uk(t: str | None) -> str:
    try:
        return datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK) \
            .strftime("%d %b %H:%M")
    except (TypeError, ValueError):
        return "?"


def _wrong(form_url: str | None, notes_json: str | None) -> str | None:
    try:
        notes = json.loads(notes_json or "{}")
    except ValueError:
        notes = {}
    if notes.get("wrong_form"):
        return str(notes["wrong_form"])
    if notes.get("resident_repair_form"):
        return "residents' repair form"
    from .inspect import QUOTE_PATH, WRONG_LINK
    u = urlparse(form_url or "")
    if WRONG_LINK.search(re.sub(r"[-_/=&?]+", " ", f"{u.path} {u.query}")) or QUOTE_PATH.search(u.path):
        return f"address looks special-purpose ({(u.path + ('?' + u.query if u.query else ''))[:50]})"
    return None


def audit(ctx, days: int = 1) -> dict:
    db = ctx.db
    have = {r["name"] for r in db.all("PRAGMA table_info(messages)")}
    cols = ", ".join(f"m.{c}" if c in have else f"NULL AS {c}" for c in ("proof_level", "proof_text", "proof_net"))
    since = _since(ctx, days)
    rows = db.all(
        f"SELECT m.id, m.status, m.blocked_reason, m.mailbox AS form_url, COALESCE(m.sent_at, m.created_at) AS t, "
        f"{cols}, f.name, f.domain, f.form_url AS firm_form_url, f.form_notes FROM messages m "
        "JOIN firms f ON f.id=m.firm_id WHERE m.channel='form' AND m.status IN ('sent','failed') "
        "AND COALESCE(m.sent_at, m.created_at)>=? ORDER BY t, m.id", (since,))
    ev: dict[int, dict] = {}
    marks = ",".join("?" * len(EVENT_TYPES))
    for e in db.all(f"SELECT data FROM events WHERE type IN ({marks}) AND ts>=?", (*EVENT_TYPES, since)):
        try:
            d = json.loads(e["data"] or "{}")
        except ValueError:
            continue
        if d.get("message_id"):
            ev[int(d["message_id"])] = d
    out, totals = [], Counter()
    for r in rows:
        d = ev.get(r["id"], {})
        detail = str(d.get("detail") or "")
        lv = level_of(r["status"], r["blocked_reason"], r["proof_level"])
        old = r["proof_level"] is None
        if old and lv == "page" and re.search(r"confirmation shown: (?!generic:)|server accepted", detail):
            lv = "server"                      # a form builder's own confirmation box only shows on the server's yes
        text = r["proof_text"] or (detail if lv != "failed" else (r["blocked_reason"] or detail))
        net = r["proof_net"] or d.get("net") or ("(not recorded: sent before the 15 Dec update)" if old else "")
        item = {"id": r["id"], "time": _uk(r["t"]), "level": lv, "firm": r["name"],
                "form_url": r["form_url"] or r["firm_form_url"] or "", "proof": (text or "")[:140],
                "net": (net or "")[:200], "wrong_form": _wrong(r["form_url"] or r["firm_form_url"], r["form_notes"]),
                "old": old, "auto": [f"{a.get('label')} → {a.get('as')}" for a in (d.get("auto_answered") or [])
                                     if isinstance(a, dict)][:6],
                "fixes": [str(x)[:60] for x in (d.get("fixes") or [])][:4]}
        out.append(item)
        totals[lv] += 1
        totals["old" if old else "new"] += 1
        totals["wrong_form"] += bool(item["wrong_form"])
        totals["auto"] += bool(item["auto"])
    return {"since": since, "rows": out, "totals": dict(totals)}


def main(argv: list[str] | None = None, ctx=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=1, help="today (1) or today and the days before it")
    a = ap.parse_args(argv)
    if ctx is None:
        from ..context import build_context
        ctx = build_context()
    res = audit(ctx, a.days)
    print(f"Form sends since {_uk(res['since'])} (UK): {len(res['rows'])}")
    for x in res["rows"]:
        print(f"{x['time']}  {WORDS.get(x['level'], x['level'] or '?'):13} {x['firm'][:40]}  {x['form_url'][:80]}")
        if x["proof"]:
            print(f"      said: {x['proof']}")
        if x["net"]:
            print(f"      network: {x['net']}")
        if x["wrong_form"]:
            print(f"      ⚠ wrong form? {x['wrong_form']}")
        if x["auto"]:
            print(f"      answered for us: {'; '.join(x['auto'])}")
        if x["fixes"]:
            print(f"      fixes tried: {'; '.join(x['fixes'])}")
    t = res["totals"]
    print("Totals: " + " · ".join(f"{WORDS[k]} {t.get(k, 0)}" for k in LEVELS)
          + f" · wrong-form flags {t.get('wrong_form', 0)} · with questions answered for us {t.get('auto', 0)}"
          + f" · older sends without network evidence {t.get('old', 0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
