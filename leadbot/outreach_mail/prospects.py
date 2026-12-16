"""send_prospect_batch: the 30 Ray-reviewed drafts in data/seed/prospects-2026-12-14.md, after Ray's Telegram OK.

Ray's wording is kept; only the ending is brought up to today's rules (opt-out line before "Kind regards," and the
exact signature). Form-only and blocked ones go to Ray's queue. Each firm is checked by the checker (corporate,
quote) and passes send_gate right before sending; the exact address then passes address_rules.send_hold like the main
lane's (REVIEW1 S6: never a director's named address, Companies House officers, fails closed). A held draft is parked
(kv prospect:<n> = 'held: <reason>', its message 'blocked' with the reason, Ray's prospect list) and never re-routed
to another address. Sent from sales@ inside its cap, at most
email.sales_mailbox.prospects_per_day a day, generic inboxes at most a third, spread through the window.
"""
from __future__ import annotations

import re

from leadbot.db import norm_domain
from leadbot.facts import OPT_OUT_LINE, SIGN_OFF, SIGNATURE, check_text

from .caps import daily_caps
from .common import cold_sent_today, due_by_now, email_gap_ok, in_window, now_uk, utc_str
from .sender import deliver, gate, mark

FILE = "prospects-2026-12-14.md"
HEAD = re.compile(r"^### (\d+)\. (.+?)\s+->\s+(\S.*?)\s*$", re.M)
ROW = re.compile(r"^\|\s*(\d+)\s*\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|\s*$", re.M)


def parse_prospects(path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    rows = {int(m.group(1)): [x.strip() for x in m.groups()[1:]] for m in ROW.finditer(text)}
    subj = re.search(r"^Subject for all:\s*(.+)$", text, re.M)
    tpl = subj.group(1).strip() if subj else "Repairs contractor for <name>"
    out = []
    for m in HEAD.finditer(text):
        n, name, to = int(m.group(1)), m.group(2).strip(), m.group(3).strip()
        block = re.search(r"```\n(.*?)\n```", text[m.end():], re.S)
        _, type_area, _, hook = rows.get(n, ["", "", "", ""])
        form = to.lower().startswith("form:")
        out.append({"n": n, "name": name, "email": None if form else to.lower(),
                    "form_url": to[5:].strip() if form else None, "type_area": type_area, "hook": hook,
                    "raw": block.group(1) if block else "", "subject": tpl.replace("<name>", name)})
    return out


def normalise(raw: str) -> str:
    """Keep Ray's text; replace the old ending with the opt-out line, 'Kind regards,' and the exact signature."""
    main = raw.split(f"\n{SIGN_OFF}")[0]
    main = re.sub(r"\n*If you'd rather not hear from us[^\n]*", "", main).rstrip()
    return f"{main}\n\n{OPT_OUT_LINE}\n\n{SIGN_OFF}\n{SIGNATURE}"


def _first_name(p: dict) -> str | None:
    m = re.match(r"(?:Hi|Hello)\s+([A-Z][a-z]+),", p["raw"])
    if not (m and p["email"].split("@")[0].startswith(m.group(1).lower())):
        return None
    from leadbot.checker.rules import person_first_name          # B4: never a role / department / place word
    return person_first_name(m.group(1), p["email"])


def _ensure_firm(ctx, p: dict) -> int:
    dom = norm_domain(p["email"])
    f = ctx.db.one("SELECT id FROM firms WHERE domain=?", (dom,))
    if f:
        fid = f["id"]
    else:
        typ, _, area = p["type_area"].partition(",")
        fid = ctx.db.insert(
            "INSERT INTO firms(name, domain, website, segment, firm_type, area, source, status, fact_text, angle) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", (p["name"], dom, f"https://{dom}", "core", typ.strip(), area.strip(),
                                             "seed_prospects", "found", p["hook"], "approved_contractor"))
    if not ctx.db.one("SELECT 1 FROM contacts WHERE email=?", (p["email"],)):
        first = _first_name(p)
        ctx.db.insert("INSERT INTO contacts(firm_id, email, first_name, is_generic, source_url, source_kind) "
                      "VALUES (?,?,?,?,?,?)", (fid, p["email"], first, 0 if first else 1, f"seed:{FILE}#{p['n']}", "seed"))
    return fid


def _park(ctx, key: str, p: dict, why: str, firm_id: int | None = None, status: str = "queued") -> None:
    ctx.db.queue_for_ray("prospect", f"Prospect {p['n']}: {p['name']} not sent", why, firm_id=firm_id,
                         url=("https://" + p["form_url"].split("://")[-1]) if p["form_url"] else None)
    ctx.db.kv_set(key, status)


RETRY_LATER = ("mail server lookup failed just now",)      # send_hold's own 'tried again later' reasons


def address_hold(ctx, c: dict, firm_id: int) -> str | None:
    """REVIEW1 S6 (16 Dec): the exact address this draft goes to, judged like the main lane's (common.pick_contact):
    address_rules.send_hold - the address rules, never a director's named address (Companies House officers, fails
    closed), MX now, the site checked recently. send_gate alone only asks whether ANY of the firm's addresses is
    sendable. A rule error holds."""
    try:
        from .address_rules import send_hold
        firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (firm_id,))
        return send_hold(ctx, c, firm)
    except Exception as e:                                  # noqa: BLE001 - a rule error never sends
        return f"address rule error ({type(e).__name__}): held"


def send_prospect_batch(ctx) -> int:
    if ctx.paused or ctx.db.kv_get("prospects_ok") != "1":
        return 0
    path = ctx.settings.seed_dir / FILE
    if not path.exists():
        return 0
    items = parse_prospects(path)
    ns = "prospect_dry" if ctx.dry_run else "prospect"     # a dry run never uses up the real batch
    for p in items:
        if p["form_url"] and not ctx.db.kv_get(f"{ns}:{p['n']}"):
            _park(ctx, f"{ns}:{p['n']}", p, f"Form only ({p['form_url']}); Ray's draft is in data/seed/{FILE}.")
    sales = ctx.settings.sales_mailbox
    sent = 0
    if sales and in_window(ctx):
        cap = daily_caps(ctx).get(sales.address, 0)
        per_day = int(ctx.limits.get("email", "sales_mailbox", "prospects_per_day", default=10))
        room = min(due_by_now(ctx, cap) - cold_sent_today(ctx, sales.address),
                   per_day - cold_sent_today(ctx, sales.address, kind="prospect"),
                   int(ctx.limits.get("email", "total_daily_cap", default=250)) - cold_sent_today(ctx))
        room = min(room, 1) if email_gap_ok(ctx, sales.address, cap) else 0      # paced like every cold email
        generic_max = int(cap * float(ctx.limits.get("email", "sales_mailbox", "max_generic_share", default=0.34)))
        never = set(ctx.limits.get("email", "verification", "never", default=()) or ())
        for p in items:
            key = f"{ns}:{p['n']}"
            if room <= 0 or ctx.paused:
                break
            if ctx.db.kv_get(key):
                continue
            fid = _ensure_firm(ctx, p)
            status = ctx.db.scalar("SELECT status FROM firms WHERE id=?", (fid,))
            if status in ("found", "checking"):
                try:
                    from leadbot.checker import check_firm
                    status = check_firm(ctx, fid)
                except ImportError:
                    continue
                except Exception as e:
                    ctx.db.log_event("prospect_check_error", fid, "outreach_mail", {"error": type(e).__name__})
                    continue
            if status not in ("verified", "contacted"):
                reason = ctx.db.scalar("SELECT reject_reason FROM firms WHERE id=?", (fid,)) or status
                _park(ctx, key, p, f"Checker: {reason}", fid)
                continue
            c = dict(ctx.db.one("SELECT * FROM contacts WHERE email=?", (p["email"],)))
            if c["dead"] or c["verify_status"] in never or ctx.db.is_suppressed("email", c["email"]):
                _park(ctx, key, p, f"Address {c['email']} is dead, bad or on the do-not-contact list", fid)
                continue
            if c["is_generic"] and cold_sent_today(ctx, sales.address, generic=True) >= generic_max:
                continue   # generic inbox share used up today; try a named one or wait for tomorrow
            body = normalise(p["raw"])
            chk = check_text(body, p["subject"], max_words=None)
            mid = ctx.db.insert(
                "INSERT INTO messages(firm_id, contact_id, channel, kind, subject, body, variant, status, "
                "blocked_reason, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (fid, c["id"], "email", "prospect", p["subject"], body, "prospect", "drafted" if chk.ok else "blocked",
                 "; ".join(chk.problems) or None, utc_str(now_uk(ctx))))
            if not chk.ok:
                _park(ctx, key, p, "Phrase checker: " + "; ".join(chk.problems), fid)
                continue
            ok, reason = gate(ctx, fid, "prospect")
            if not ok:
                mark(ctx, mid, "blocked", reason=f"send_gate: {reason}")
                _park(ctx, key, p, f"Send gate: {reason}", fid)
                continue
            held = address_hold(ctx, c, fid)                # S6: the director check on THIS address, fails closed
            if held:
                later = held.startswith(RETRY_LATER)
                mark(ctx, mid, "blocked", reason=f"{'held for now' if later else 'held'}: {held}"[:300])
                ctx.db.log_event("prospect_held", fid, "outreach_mail", {"n": p["n"], "to": c["email"],
                                                                          "why": held[:200], "retry": later})
                if not later:                               # parked: never re-routed to another address
                    _park(ctx, key, p, f"Held at send time ({c['email']}): {held}", fid, status=f"held: {held}"[:200])
                continue
            res = deliver(ctx, sales, mid, c["email"], c["id"])
            if res == "mailbox_error":
                break
            ctx.db.kv_set(key, res)
            if res in ("sent", "dry_run"):
                sent += 1
                room -= 1
    if all(ctx.db.kv_get(f"{ns}:{p['n']}") for p in items) and not ctx.dry_run:
        ctx.db.kv_set("prospects_done", "1")
        ctx.db.execute("UPDATE ray_queue SET status='done' WHERE kind='prospect' AND title LIKE '30 drafted prospects%'")
    return sent
