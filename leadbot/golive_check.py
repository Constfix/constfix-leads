"""Read-only checks to run right after /golive (docs/GOLIVE_CHECKLIST.md):

    docker compose exec -T leadbot python -m leadbot.golive_check

Prints PASS / WARN / FAIL per check. Changes nothing. Never prints secrets (setting names only).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .context import UK, build_context
from .facts import OPT_OUT_LINE, SAFE_OPT_OUT, SIGNATURE, identity_problem

COLD = ("first", "followup", "rotation", "prospect")


def _uk(ts: str | None) -> datetime | None:
    try:
        return datetime.strptime((ts or "")[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(UK)
    except ValueError:
        return None


def run(ctx=None) -> list[tuple[str, str, str]]:
    ctx = ctx or build_context()
    db, out = ctx.db, []
    now = ctx.now()
    day0 = datetime(now.year, now.month, now.day, tzinfo=UK).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def add(name, ok, detail, warn=False):
        out.append((name, "PASS" if ok else ("WARN" if warn else "FAIL"), detail))

    # 1 live mode
    add("1 live mode", not ctx.dry_run and db.kv_get("paused") != "1",
        f"dry_run={ctx.dry_run}, paused={db.kv_get('paused') == '1'}, forms_paused={db.kv_get('forms_paused') == '1'}")
    # 2 settings present (names only)
    s = ctx.settings
    have = {"sales@": bool(s.sales_mailbox), "telegram": bool(s.telegram_token), "companies house": bool(s.companies_house_key),
            "spam-check inbox": bool(s.seed_inboxes)}
    add("2 settings", all(have.values()), ", ".join(f"{k}={'yes' if v else 'NO'}" for k, v in have.items()))
    # 3 spam check: an inbox result today for every mailbox before the first cold email
    rows = db.all("SELECT mailbox, result FROM placement_tests WHERE sent_at>=? ORDER BY id DESC", (day0,))
    sales = s.sales_mailbox.address if s.sales_mailbox else None
    res = [r["result"] for r in rows if r["mailbox"] == sales]
    add("3 spam check today", "inbox" in res and "spam" not in res,
        f"sales@ results today: {res[:6] or 'none yet'}", warn=not res)
    # 4 caps
    try:
        from .forms.caps import forms_cap_today
        from .outreach_mail.caps import daily_caps
        caps, fcap = daily_caps(ctx), forms_cap_today(ctx)
        # BUG2 (16 Dec pre-flight): the limits Ray set (sales@ 80-200 a day, forms 500), not the 15 Dec ones (70 / 300)
        # - a false FAIL here says "send /pause"
        smax = int(ctx.limits.get("email", "sales_mailbox", "max_per_day", default=70) or 70)
        fmax = int(ctx.limits.get("forms", "hard_cap_per_day", default=300) or 300)
        tmax = int(ctx.limits.get("email", "total_daily_cap", default=250) or 250)
        add("4 caps", (caps.get(sales, 0) <= smax) and 0 < fcap <= fmax and sum(caps.values()) <= tmax,
            f"email caps {caps} (sales@ max {smax}), forms cap {fcap} (max {fmax})")
    except Exception as e:
        add("4 caps", False, f"could not read caps ({type(e).__name__})")
    # sent today
    msgs = db.all("SELECT m.*, f.name FROM messages m LEFT JOIN firms f ON f.id=m.firm_id "
                  "WHERE m.status IN ('sent','sending','failed') AND m.sent_at>=? AND m.kind IN (?,?,?,?)", (day0, *COLD))
    # 5 every cold send had a send_gate 'ok' first
    no_gate = []
    for m in msgs:
        ev = db.one("SELECT data FROM events WHERE type='send_gate' AND firm_id=? AND ts<=? ORDER BY id DESC LIMIT 1",
                    (m["firm_id"], m["sent_at"]))
        if not ev or not json.loads(ev["data"] or "{}").get("ok"):
            no_gate.append(m["firm_id"])
    add("5 send_gate before every send", not no_gate, f"{len(msgs)} cold sends today; without a gate OK: {no_gate[:10]}")
    # 6 forbidden identity anywhere in today's messages (any status)
    allm = db.all("SELECT id, body, subject FROM messages WHERE created_at>=?", (day0,))
    bad = [r["id"] for r in allm if identity_problem(f"{r['subject'] or ''}\n{r['body'] or ''}")]
    add("6 no info@ / 020 8144 8113", not bad, f"{len(allm)} messages today; bad: {bad[:10]}")
    # 7 signature + opt-out on every cold email / form
    nosig = [m["id"] for m in msgs if not any(x in (m["body"] or "") for x in (OPT_OUT_LINE, SAFE_OPT_OUT))
             or (m["channel"] == "email" and not (m["body"] or "").rstrip().endswith(SIGNATURE))]
    add("7 signature and opt-out", not nosig, f"missing on: {nosig[:10]}")
    # 8 nobody twice, nothing stuck half-sent
    seen, dup = set(), set()
    for m in msgs:
        (dup if m["firm_id"] in seen else seen).add(m["firm_id"])
    stuck = db.scalar("SELECT COUNT(*) FROM messages WHERE status='sending' AND sent_at<=datetime('now','-10 minutes')")
    add("8 no double sends", not dup and not stuck, f"firms twice today: {sorted(dup)[:10]}; stuck 'sending': {stuck}")
    # 9 emails only inside send_window; forms inside forms.window (Ray 15 Dec: forms 24/7)
    from .outreach_mail.common import window_cfg            # IMP4: email.cold_window (Ray 16 Dec: 08:00-12:00)
    ewin = window_cfg(ctx)
    fwin = ctx.limits.get("forms", "window", default=None) or ewin

    def _out(m, t) -> bool:
        win = fwin if m["channel"] == "form" else ewin
        return t.weekday() not in tuple(win.get("days", (0, 1, 2, 3, 4))) \
            or not (win.get("start", "08:00") <= t.strftime("%H:%M") <= win.get("end", "17:30"))
    outside = [m["id"] for m in msgs if (t := _uk(m["sent_at"])) and _out(m, t)]
    add("9 inside the send window", not outside, f"outside: {outside[:10]}")
    # 10 prospects only after Ray's OK, one per firm
    pros = db.all("SELECT firm_id FROM messages WHERE kind='prospect' AND status IN ('sent','sending')")
    ok_ = db.kv_get("prospects_ok") == "1"
    add("10 prospects", (ok_ or not pros) and len(pros) == len({p['firm_id'] for p in pros}),
        f"Ray's OK={ok_}, prospect emails sent={len(pros)}")
    return out


def main() -> None:
    rows = run()
    for name, verdict, detail in rows:
        print(f"{verdict:4}  {name}: {detail}")
    fails = sum(v == "FAIL" for _, v, _ in rows)
    print(f"\n{'ALL GOOD' if not fails else f'{fails} FAIL(S): send /pause in Telegram and look before going on'}")


if __name__ == "__main__":
    main()
