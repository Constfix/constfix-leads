"""Re-classify stored replies with the current (INV2-fixed) automated-mail detector (IMP2c, 16 Dec).

Live, 15 Dec: the Mostyn my-webform.com "Submission Confirmation" echoed our own form message back ("... SafeContractor
and CHAS accredited ...") and was stored as 'certs' - a person asking about accreditation. Firm 1756 was set to
'replied' (so it dropped out of the 2-week rotation) and 'certs' counts as interested on the wording card.

Dry run by default: every stored person-reply (LEAD_CATS + approved) received in the last --days is checked again.
- With the mailbox reachable: the original mail is fetched READ-ONLY (EXAMINE + BODY.PEEK, by Message-ID, then UID)
  and replies.automated_kind() runs on it exactly as the live poller does.
- Otherwise (or if the mail is gone): the stored snippet - a reply whose only 'ask' sits inside the echo of our own
  details (constfix / sales@ / our phone / our pitch) is our own words coming back, i.e. a form system's copy.
A reply that is now 'autoack' / 'newsletter' / 'ooo' is an automated misread.
--apply: replies.category -> that kind (handled=1, snippet tagged), and the firm goes back from 'replied' to
'contacted' when it has no other real reply and Ray hasn't recorded an outcome for it (his judgement wins).
NEVER sends anything to anyone; no alerts; mail is only read.

ENH-C 17 Dec (version 2): also a person's polite NO stored as a lead ('other' / 'question' ...; live: The Royal Parks'
'awarded via a competitive procurement process', 16 Dec) -> 'declined': the firm goes to do-not-contact in every lane
(replies._dnc: domain + company name), never back into rotation; and a system's booking confirmation (live: Defoe's
'Valuation confirmed') -> 'autoack', the firm left as it is (NOT back into rotation: its form books valuations).

Automatic (job 'reclassify'): once per RECLASSIFY_VERSION - the dry run; if it finds fewer than APPLY_MAX misreads it
applies them, otherwise it only logs (event reclassify_held) for the lead/Ray to look at.

    python -m leadbot.outreach_mail.reclassify [--days 30] [--apply]
"""
from __future__ import annotations

import argparse
import email
import json
from email import policy

from . import replies as R
from .common import all_mailboxes, imap_close, imap_fetch, imap_open, imap_search

RECLASSIFY_VERSION = "2"            # bump when the automated-mail detector changes again (2: ENH-C declines, bookings)
APPLY_MAX = 50                      # the automatic run applies only below this many changes; else it just logs
KV_DONE = "reclassify_done"
PERSON_CATS = tuple(R.LEAD_CATS) + ("approved",)
AUTOMATED = ("autoack", "newsletter", "ooo")
FOLDERS = ("INBOX", "[Gmail]/All Mail", "[Gmail]/Spam")


def _fetch(M, row) -> email.message.Message | None:
    """The stored reply's original mail, read-only, or None."""
    rfc = (row["rfc_message_id"] or "").strip()
    for folder in FOLDERS:
        try:
            typ, _ = M.select(f'"{folder}"', readonly=True)
        except Exception:
            continue
        if typ != "OK":
            continue
        uids = imap_search(M, "HEADER", "Message-ID", f'"{rfc}"') if rfc else []
        if not uids and folder == "INBOX" and row["imap_uid"]:
            uids = [row["imap_uid"]]
        for uid in uids[:1]:
            raw = imap_fetch(M, uid, "BODY.PEEK[]")
            if raw:
                msg = email.message_from_bytes(raw, policy=policy.default)
                if not rfc or (msg.get("Message-ID") or "").strip() == rfc:
                    return msg
    return None


def snippet_kind(row) -> str | None:
    """No mail to look at: 'autoack' when the stored text's only ask is our own echoed words (a form system's copy
    of our submission), else None (leave it as a person's reply)."""
    text = row["snippet"] or ""
    if not R._OUR_ECHO.search(text):
        return None
    theirs = R._before_our_echo(text)
    if R.HUMAN_ASK.search(theirs) or R.approved_us(text) or R.STOP_RE.search(theirs) or \
            R.COMPLAINT_RE.search(theirs):
        return None
    if R.HUMAN_ASK.search(text) or "submission" in text.lower() or "your message" in text.lower() or \
            "thank you for" in text.lower() or "thanks for" in text.lower():
        return "autoack"            # the only 'question' is inside our own echoed message
    return None


def candidates(ctx, days: int = 30) -> list:
    marks = ",".join("?" * len(PERSON_CATS))
    return ctx.db.all(f"SELECT * FROM replies WHERE category IN ({marks}) AND received_at >= datetime('now', ?) "
                      "ORDER BY id", (*PERSON_CATS, f"-{int(days)} days"))


def find_misreads(ctx, days: int = 30, use_imap: bool = True) -> list[dict]:
    rows = candidates(ctx, days)
    boxes = {mb.address: mb for mb in all_mailboxes(ctx)} if use_imap else {}
    conns: dict = {}
    out = []
    try:
        for r in rows:
            msg, how = None, "snippet"
            mb = boxes.get(r["mailbox"])
            if mb is not None:
                try:
                    if r["mailbox"] not in conns:
                        conns[r["mailbox"]] = imap_open(mb)
                    msg = _fetch(conns[r["mailbox"]], r)
                except Exception:
                    msg = None
            if msg is not None:
                how = "mail"
                subject = str(msg.get("Subject", "") or r["subject"] or "")
                full = R.body_text(msg)
                clean = R.strip_quoted(full)
                kind, why = R.automated_kind(msg, r["from_addr"] or "", subject, full, clean)
            else:
                clean = r["snippet"] or ""
                kind = snippet_kind(r)
                why = "our own words echoed back (stored text)" if kind else ""
            if kind is None and r["category"] != "approved" and R.declined(clean):
                kind, why = "declined", "a polite no (own contractors / procurement only / not for them)"
            if kind in AUTOMATED + ("declined",):
                out.append({"reply_id": r["id"], "firm_id": r["firm_id"], "from": r["from_addr"],
                            "old": r["category"], "new": kind, "how": how, "why": why})
    finally:
        for M in conns.values():
            imap_close(M)
    return out


def _restore_firm(ctx, firm_id: int | None, reply_id: int) -> str | None:
    """'replied' -> 'contacted' when no other real reply exists and Ray recorded no outcome. -> new status or None."""
    if not firm_id:
        return None
    f = ctx.db.one("SELECT status FROM firms WHERE id=?", (firm_id,))
    if f is None or f["status"] != "replied":
        return None
    marks = ",".join("?" * len(PERSON_CATS + ("stop", "complaint")))
    other = ctx.db.scalar(f"SELECT COUNT(*) FROM replies WHERE firm_id=? AND id!=? AND category IN ({marks})",
                          (firm_id, reply_id, *PERSON_CATS, "stop", "complaint"), 0)
    if other:
        return None
    try:
        if ctx.db.scalar("SELECT COUNT(*) FROM outcomes WHERE firm_id=?", (firm_id,), 0):
            return None
    except Exception:
        pass
    ctx.db.execute("UPDATE firms SET status='contacted', updated_at=datetime('now') WHERE id=? AND status='replied'",
                   (firm_id,))
    return "contacted"


def run(ctx, days: int = 30, apply: bool = False, use_imap: bool = True) -> dict:
    found = find_misreads(ctx, days, use_imap)
    res = {"days": days, "apply": apply, "checked": len(candidates(ctx, days)), "misreads": len(found),
           "changed": 0, "firms_restored": 0, "items": found[:20]}
    if apply:
        for it in found:
            cur = ctx.db.execute("UPDATE replies SET category=?, handled=1, snippet=substr('[re-classified: ' || ? || "
                                 "'] ' || COALESCE(snippet, ''), 1, 500) WHERE id=? AND category=?",
                                 (it["new"], it["why"][:60] or it["new"], it["reply_id"], it["old"]))
            if not cur.rowcount:
                continue                                  # changed since we looked: leave it
            res["changed"] += 1
            if it["new"] == "declined":                   # ENH-C: do-not-contact in every lane, never back in rotation
                R._dnc(ctx, it["firm_id"], [it["from"]] if it["from"] else [], R.DECLINED_REASON)
                ctx.db.log_event("declined", it["firm_id"], "reclassify", {"reply": it["reply_id"]})
                it["firm_status"] = "dnc"
                continue
            if it["why"] == R.BOOKING_WHY:
                continue                                  # its form books valuations: never back into rotation
            if _restore_firm(ctx, it["firm_id"], it["reply_id"]):
                res["firms_restored"] += 1
                it["firm_status"] = "contacted"
        ctx.db.log_event("reclassify_applied", data={k: v for k, v in res.items() if k != "items"} |
                         {"version": RECLASSIFY_VERSION, "items": found[:20]})
    return res


def auto(ctx) -> dict | None:
    """Once per RECLASSIFY_VERSION: dry run; apply if fewer than APPLY_MAX misreads, else log and hold."""
    if ctx.db.kv_get(KV_DONE) == RECLASSIFY_VERSION:
        return None
    dry = run(ctx, apply=False)
    if dry["misreads"] < APPLY_MAX:
        res = run(ctx, apply=True)
    else:
        res = dry
        ctx.db.log_event("reclassify_held", data={"misreads": dry["misreads"], "limit": APPLY_MAX,
                                                  "version": RECLASSIFY_VERSION, "items": dry["items"]})
    ctx.db.kv_set(KV_DONE, RECLASSIFY_VERSION)
    return res


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Re-classify stored replies with the fixed automated-mail detector "
                                             "(dry run unless --apply; never sends anything)")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    from ..context import build_context
    res = run(build_context(), days=a.days, apply=a.apply)
    print(f"Stored person replies checked (last {res['days']} days): {res['checked']}")
    print(f"Automated mail misread as a person: {res['misreads']}" + ("" if a.apply else " (dry run: nothing changed)"))
    for it in res["items"]:
        print(f"  reply {it['reply_id']} firm {it['firm_id']} {it['from']}: {it['old']} -> {it['new']} "
              f"({it['how']}: {it['why']})" + (f", firm back to {it['firm_status']}" if it.get("firm_status") else ""))
    if a.apply:
        print(f"Changed: {res['changed']} replies, {res['firms_restored']} firms back in rotation")
    print(json.dumps({k: v for k, v in res.items() if k != "items"}))


if __name__ == "__main__":
    main()
