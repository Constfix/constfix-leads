"""run_placement_tests: is our email landing in Inbox or Spam? (config/limits.yaml placement.*)

Every sending mailbox (sales@ too, and stopped ones, so they can prove themselves clean) sends one realistic test
email - a normal first email to a fictional firm, plain text, exact signature, a unique token in the body - to every
seed inbox: once before the first send of the day (from 30 minutes before the window opens) and then every
`every_minutes` inside the window. After `check_after_minutes` each seed's INBOX and spam folder are searched
read-only for the token; not found anywhere after `give_up_after_minutes` = 'missing'.
- 'spam' -> that mailbox's cold sending stops at once (caps.stop, reason 'placement: spam') and Ray is alerted.
- 'missing' in two rounds in a row -> alert.
- Restart only after `clean_tests_to_restart` clean rounds in a row (caps._restart).
A round = one mailbox's tests sent at the same moment (one per seed); it is clean only if every seed got it in Inbox.
"""
from __future__ import annotations

import os
import random
import secrets
from collections import defaultdict
from datetime import date, timedelta

from leadbot.facts import SIGN_OFF

from .common import (all_mailboxes, alert_once, build_email, day_bounds, find_folder, imap_close, imap_open,
                     imap_search, now_uk, parse_utc, send_day, smtp_send, today, utc_str, window)
from .writer import sample_message

FICTIONAL = [
    ("Brookfield Residential Management", "your team looks after blocks of flats in Walthamstow and Leyton"),
    ("Harrowgate Block Management", "you manage purpose-built blocks across Harrow and Pinner"),
    ("Riverside Lettings and Management", "your lettings team manages homes along the river in Putney"),
    ("Kestrel Property Management", "you look after residents' management companies in Croydon"),
]
SPAM_FOLDERS = ["[Gmail]/Spam", "[Google Mail]/Spam", "Junk", "Junk Email", "Bulk Mail", "Spam"]


def _p(ctx, key, default):
    return ctx.limits.get("placement", key, default=default)


def configured(ctx) -> bool:
    return bool(getattr(ctx.settings, "seed_inboxes", None))


# ------------------------------------------------------------------ queries used by caps and health
def landed_inbox_today(ctx, address: str) -> bool:
    a, b = day_bounds(today(ctx))
    return ctx.db.one("SELECT 1 FROM placement_tests WHERE mailbox=? AND result='inbox' AND sent_at>=? AND sent_at<?",
                      (address, a, b)) is not None


def bad_on(ctx, address: str, day: date) -> int:
    a, b = day_bounds(day)
    return int(ctx.db.scalar("SELECT COUNT(*) FROM placement_tests WHERE mailbox=? AND result IN ('spam','missing') "
                             "AND sent_at>=? AND sent_at<?", (address, a, b), 0))


def _round_result(results: list[str]) -> str:
    for r in ("spam", "missing", "error"):
        if r in results:
            return r
    return "inbox" if all(x == "inbox" for x in results) else "dry_run"


def last_rounds(ctx, address: str, n: int) -> list[str]:
    """Results of the latest n finished rounds, newest first."""
    out = []
    for r in ctx.db.all("SELECT GROUP_CONCAT(COALESCE(result,'pending')) rs FROM placement_tests WHERE mailbox=? "
                        "GROUP BY sent_at ORDER BY sent_at DESC LIMIT ?", (address, n + 5)):
        rs = r["rs"].split(",")
        if "pending" not in rs:
            out.append(_round_result(rs))
        if len(out) == n:
            break
    return out


def today_counts(ctx, address: str) -> dict[str, int]:
    a, b = day_bounds(today(ctx))
    out = {"inbox": 0, "spam": 0, "missing": 0, "error": 0, "pending": 0}
    for r in ctx.db.all("SELECT COALESCE(result,'pending') r, COUNT(*) n FROM placement_tests WHERE mailbox=? "
                        "AND sent_at>=? AND sent_at<? GROUP BY 1", (address, a, b)):
        out[r["r"]] = out.get(r["r"], 0) + r["n"]
    return out


# ------------------------------------------------------------------ the job
def run_placement_tests(ctx) -> dict:
    """Check tests that are due a look, then send new test rounds that are due. Safe to call every few minutes."""
    out = {"sent": 0, "checked": 0, "inbox": 0, "spam": 0, "missing": 0, "error": 0}
    if not configured(ctx):
        return {**out, "reason": "spam check not set up (no seed inboxes)"}
    _check_pending(ctx, out)
    _send_due(ctx, out)
    return out


def _send_due(ctx, out: dict) -> None:
    now = now_uk(ctx)
    if ctx.db.kv_get("placement_force") == "1":          # Ray sent /spamcheck
        ctx.db.kv_set("placement_force", "0")
        for mb in all_mailboxes(ctx):
            _send_round(ctx, mb, out)
        return
    _, start, end = window(ctx)
    minute = now.hour * 60 + now.minute
    if not send_day(ctx, now.date()) or not (start - 30 <= minute < end):
        return
    day_start = day_bounds(now.date())[0]
    every = timedelta(minutes=int(_p(ctx, "every_minutes", 120)))
    for mb in all_mailboxes(ctx):
        last = ctx.db.scalar("SELECT MAX(sent_at) FROM placement_tests WHERE mailbox=?", (mb.address,))
        if last and last >= day_start and parse_utc(last) > now - every:
            continue
        _send_round(ctx, mb, out)


def _send_round(ctx, mb, out: dict) -> None:
    sent_at = utc_str(now_uk(ctx))
    firm, fact = random.choice(FICTIONAL)
    for seed in ctx.settings.seed_inboxes:
        token = "CF" + secrets.token_hex(5).upper()
        subject, body = sample_message(firm, fact)
        body = body.replace(f"\n\n{SIGN_OFF}\n", f"\n\nRef {token}\n\n{SIGN_OFF}\n", 1)
        em = build_email(ctx, mb.address, seed.address, subject, body, msgid=f"<{token.lower()}@{mb.address.split('@')[-1]}>")
        # Test emails only go to our own seed inboxes, so they are sent for real even in dry run:
        # that way the spam check is proven before the bot goes live.
        result = None
        if True:
            try:
                smtp_send(mb, em)
                out["sent"] += 1
            except Exception as e:   # fail closed: no Inbox result today means no cold email from this mailbox
                result = "error"
                ctx.db.log_event("placement_send_error", source=mb.address, data={"error": type(e).__name__})
                alert_once(ctx, f"placement_send:{mb.address}",
                           f"Spam check: could not send a test email from {mb.address} ({type(e).__name__}).")
        ctx.db.execute("INSERT INTO placement_tests(mailbox, seed, token, sent_at, checked_at, result) "
                       "VALUES (?,?,?,?,?,?)", (mb.address, seed.address, token, sent_at,
                                                sent_at if result else None, result))


def _spam_folders(M, seed) -> list[str]:
    configured_name = getattr(seed, "spam_folder", None)
    for i in range(1, 6):
        if not configured_name and os.environ.get(f"SEED_{i}_ADDRESS", "").lower() == seed.address.lower():
            configured_name = os.environ.get(f"SEED_{i}_SPAM_FOLDER")
    return list(dict.fromkeys([f for f in (configured_name, find_folder(M, "\\Junk", None)) if f] + SPAM_FOLDERS))


def _locate(seed, tokens: list[str]) -> dict[str, str]:
    """token -> 'inbox' | 'spam' for the tokens found in this seed inbox (read-only)."""
    found: dict[str, str] = {}
    M = imap_open(seed)
    try:
        folders = [("INBOX", "inbox")] + [(f, "spam") for f in _spam_folders(M, seed)]
        for i, (folder, label) in enumerate(folders):
            left = [t for t in tokens if t not in found]
            if not left:
                break
            try:
                typ, _ = M.select(f'"{folder}"', readonly=True)
            except Exception:
                typ = "NO"
            if typ != "OK":
                if i == 0:
                    raise RuntimeError("cannot open INBOX")
                continue
            for t in left:
                if imap_search(M, "BODY", f'"{t}"') or imap_search(M, "HEADER", "Message-ID", t.lower()):
                    found[t] = label
    finally:
        imap_close(M)
    return found


def _check_pending(ctx, out: dict) -> None:
    now = now_uk(ctx)
    after = timedelta(minutes=int(_p(ctx, "check_after_minutes", 10)))
    give_up = timedelta(minutes=int(_p(ctx, "give_up_after_minutes", 60)))
    rows = ctx.db.all("SELECT * FROM placement_tests WHERE result IS NULL AND sent_at<=? ORDER BY id",
                      (utc_str(now - after),))
    by_seed: dict[str, list] = defaultdict(list)
    for r in rows:
        by_seed[r["seed"]].append(r)
    seeds = {s.address: s for s in ctx.settings.seed_inboxes}
    touched = set()
    for seed_addr, items in by_seed.items():
        found, err = {}, seed_addr not in seeds
        if not err:
            try:
                found = _locate(seeds[seed_addr], [r["token"] for r in items])
            except Exception as e:
                err = True
                ctx.db.log_event("placement_check_error", source=seed_addr, data={"error": type(e).__name__})
                alert_once(ctx, f"placement_read:{seed_addr}", f"Spam check: could not read the test inbox "
                           f"{seed_addr} ({type(e).__name__}); cold email waits until a test lands in Inbox.")
        for r in items:
            res = found.get(r["token"])
            if not res and parse_utc(r["sent_at"]) <= now - give_up:
                res = "error" if err else "missing"
            if not res:
                continue
            ctx.db.execute("UPDATE placement_tests SET result=?, checked_at=? WHERE id=?", (res, utc_str(now), r["id"]))
            out[res] += 1
            out["checked"] += 1
            touched.add(r["mailbox"])
            if res == "spam":
                _on_spam(ctx, r["mailbox"], seed_addr)
    for addr in touched:
        _after_round(ctx, addr)


def _on_spam(ctx, address: str, seed: str) -> None:
    from .caps import mailbox_row, stop
    ctx.db.log_event("placement_spam", source=address, data={"seed": seed})
    if _p(ctx, "spam_stops_mailbox", True) and mailbox_row(ctx, address)["state"] != "stopped":
        stop(ctx, address, "placement: spam", timed=False)
    else:
        alert_once(ctx, f"placement_spam:{address}", f"Spam check: a test email from {address} landed in Spam at {seed}.")


def _after_round(ctx, address: str) -> None:
    from .caps import _restart, mailbox_row
    if _p(ctx, "missing_twice_alert", True) and last_rounds(ctx, address, 2) == ["missing", "missing"]:
        alert_once(ctx, f"placement_missing:{address}",
                   f"Spam check: test emails from {address} went missing twice in a row (not in Inbox or Spam).")
    _restart(ctx, mailbox_row(ctx, address), today(ctx), persist=True)
