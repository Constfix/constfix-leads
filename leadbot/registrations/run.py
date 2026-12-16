"""Process found registration pages (forms lane, inside the send window).

form     -> open it in the bot's browser; fill it from the profile. If nothing required is left for Ray (no required
            bank / tax / ID / password box, no account sign-up, no required declaration or terms, no CAPTCHA), the bot
            sends it itself (send_gate kind 'registration': once per firm, DNC / excluded / 30-day / Gmail checks)
            with proof, exactly like a contact form. Optional sensitive boxes stay blank. Otherwise it is queued for
            Ray with the list of boxes he fills himself; nothing he types ever goes through the bot.
portal   -> queued for Ray (sign-up is his) with copy-ready answers.
document -> a filled copy (.docx) or answers sheet is prepared; Ray checks, signs and sends it.
email    -> an email draft is prepared for Ray to send (never sent by the bot).
One Telegram message lists newly waiting forms in a batch (at most every 2 hours).
"""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import nullcontext
from datetime import timezone

from ..forms import browser as B
from .fields import classify_registration, values_for
from .profile import documents, get_profile
from .store import counts, ensure_table, set_status

log = logging.getLogger("leadbot.registrations")
PER_RUN = 3
DAILY_MAX = 20                      # bot-sent registrations per day (kv registrations_daily_max overrides, max 40)
PAGE_BUDGET_S = 75
SUBJECT = "Supplier / contractor registration"
BATCH_EVERY_S = 2 * 3600
REG_FORM = re.compile(r"supplier|contractor|subcontract|registration|register|application|apply|onboard|trade|"
                      r"pre[\s-]?qualif|pqq|approved", re.I)
NOT_FORM = re.compile(r"search|newsletter|subscribe|log\s*in|sign\s*in|comment", re.I)


def _utc(ctx) -> str:
    return ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def daily_max(ctx) -> int:
    try:
        return max(0, min(40, int(ctx.db.kv_get("registrations_daily_max") or DAILY_MAX)))
    except ValueError:
        return DAILY_MAX


def sent_today(ctx) -> int:
    day = ctx.now().astimezone(timezone.utc).date().isoformat()
    return ctx.db.scalar("SELECT COUNT(*) FROM messages WHERE kind='registration' AND status IN ('sent','sending','failed') "
                         "AND sent_at >= ?", (f"{day} 00:00:00",), 0)


def pick_form(forms: list[dict]) -> dict | None:
    """The registration form: visible, at least 3 visible boxes, not a search / newsletter / login form; a form that
    says 'supplier / contractor / registration' wins, then the biggest."""
    best, score = None, -1
    for f in forms:
        vis = [x for x in f["fields"] if x["vis"] and x["type"] not in ("hidden", "submit", "button", "image", "reset")]
        if not f["vis"] or len(vis) < 3:
            continue
        meta = " ".join((f["id"], f["cls"], f["action"], f["heading"], f["text"][:400]))
        if NOT_FORM.search(f["id"] + " " + f["cls"] + " " + f["action"]) and len(vis) < 5:
            continue
        s = len(vis) + (20 if REG_FORM.search(meta) else 0)
        if s > score:
            best, score = f, s
    return best


def _fill(page, plan: list[dict]) -> None:
    for st in plan:
        loc = page.frames[st["frame"]].locator(f'[data-lb="{st["i"]}"]')
        if st["act"] == "fill":
            loc.fill(st["value"])
        elif st["act"] == "select":
            loc.select_option(value=st["value"])
        elif st["act"] in ("tick", "radio"):
            try:
                loc.check(timeout=5000)
            except Exception:
                loc.check(force=True, timeout=5000)
        elif st["act"] == "upload":
            loc.set_input_files(st["files"])


def _prefill(plan: list[dict]) -> list[dict]:
    """Non-sensitive answers for Ray's finish (label -> what the bot would put): no file paths, no secrets."""
    out = []
    for st in plan:
        if st["act"] == "fill":
            out.append({"label": st["label"], "value": st["value"][:300]})
        elif st["act"] == "upload":
            out.append({"label": st["label"], "value": f"attach: {st.get('doc')}"})
        elif st["act"] in ("select", "radio", "tick"):
            out.append({"label": st["label"], "value": "(choose as on file)" if st["act"] != "tick" else "tick"})
    return out[:80]


def _queue_for_ray(ctx, firm, reg, why: str, left: list[dict], prefill: list[dict]) -> None:
    lines = [f"{firm['name']}: {why}", f"Form: {reg['url']}", ""]
    if left:
        lines.append("You fill / tick these yourself:")
        lines += [f"• {x['label'] or x.get('name') or 'box'} ({x['why']})" for x in left[:12]]
        lines.append("")
    if prefill:
        lines.append("Everything else (copy-ready):")
        lines += [f"• {p['label']}: {p['value']}" for p in prefill[:25]]
    ctx.db.queue_for_ray("registration", f"Supplier form: {firm['name']}", "\n".join(lines)[:3800], url=reg["url"],
                         firm_id=firm["id"])


def process_form(ctx, browser, reg, firm, prof: dict, docs: dict) -> str:
    """One registration form, start to finish. Never raises. -> outcome word."""
    fid = firm["id"]
    from leadbot.checker import send_gate
    ok, reason = send_gate(ctx, fid, "registration", "registration")
    if not ok:
        set_status(ctx.db, reg["id"], "skipped", f"send_gate: {reason}")
        return "skipped"
    page, mid, state = None, None, {"clicked": False}
    try:
        page = B.new_page(browser)
        status, blocked, err = B.goto(page, reg["url"])
        if blocked or err or status >= 400:
            ctx.db.execute("UPDATE registrations SET attempts=attempts+1, updated_at=datetime('now') WHERE id=?",
                           (reg["id"],))
            set_status(ctx.db, reg["id"], "found", f"page not loading ({err or status})")
            return "retry_later"
        B.dismiss_consent(page)
        info = B.analyse(page)
        form = pick_form(info["forms"])
        if form is None:
            set_status(ctx.db, reg["id"], "skipped", "no registration form on the page")
            return "skipped"
        try:
            from ..forms import captcha as CAP
            info["captcha_form"] = CAP.classify_live(page, form)
        except Exception:
            info.pop("captcha_form", None)
        notes, plan = classify_registration(info, form, prof, docs,
                                            allow_privacy_tick=getattr(ctx.settings, "allow_privacy_tickbox", None))
        prefill = _prefill(plan)
        if not notes["auto"]:
            why = notes["why_not_auto"] or "needs you"
            _queue_for_ray(ctx, firm, reg, why, notes["left_for_ray"], prefill)
            set_status(ctx.db, reg["id"], "waiting_ray", why,
                       left_json=json.dumps(notes["left_for_ray"]), prefill_json=json.dumps(prefill))
            ctx.db.log_event("registration_waiting_ray", fid, "registrations",
                             {"reg": reg["id"], "why": why[:200], "left": len(notes["left_for_ray"])})
            return "waiting_ray"
        body = "Registration form filled from the ConstFix profile:\n" + "\n".join(
            f"• {p['label']}: {p['value']}" for p in prefill)
        mid = ctx.db.insert("INSERT INTO messages(firm_id, channel, kind, mailbox, subject, body, status) "
                            "VALUES (?,?,?,?,?,?,?)", (fid, "registration", "registration", reg["url"], SUBJECT,
                                                       body[:6000], "drafted"))
        _fill(page, plan)
        from ..forms import captcha as CAP
        if CAP.live_signals(page, form):
            ctx.db.execute("UPDATE messages SET status='blocked', blocked_reason='CAPTCHA appeared' WHERE id=?", (mid,))
            _queue_for_ray(ctx, firm, reg, "CAPTCHA on the form", [], prefill)
            set_status(ctx.db, reg["id"], "waiting_ray", "CAPTCHA on the form", prefill_json=json.dumps(prefill))
            return "waiting_ray"
        from ..forms import submit as S
        filled = S._shot(ctx, page, firm, "reg-filled", form=form)
        if ctx.dry_run:
            ctx.db.execute("UPDATE messages SET status='dry_run', screenshot_path=? WHERE id=?", (filled, mid))
            set_status(ctx.db, reg["id"], "dry_run", "filled (dry run: not sent)", message_id=mid,
                       prefill_json=json.dumps(prefill))
            return "dry_run"
        ctx.db.execute("UPDATE messages SET status='sending', sent_at=? WHERE id=?", (_utc(ctx), mid))
        fields = [st["i"] for st in plan if st["act"] == "fill" and st["frame"] == form["frame"]]
        from ..forms import proof as P
        main_s, extra_s = P.wait_s(S.SUBMIT_BUDGET_S)
        st, detail, submitted = S._submit(page, form, wait_s=main_s, state=state, fields=fields, extra_s=extra_s)
        sent_like = st in ("sent", S.UNCONFIRMED)
        ctx.db.execute("UPDATE messages SET status=?, sent_at=?, blocked_reason=? WHERE id=?",
                       ("sent" if sent_like else "failed", _utc(ctx) if sent_like else None,
                        None if st == "sent" else (f"{S.UNCONFIRMED}: {detail}" if st == S.UNCONFIRMED else detail), mid))
        proof = (state.get("before") or {}).get("proof") or {"level": "unconfirmed" if st == S.UNCONFIRMED
                                                             else "failed" if not sent_like else "page", "text": None,
                                                             "net": ""}
        try:
            after = S._shot(ctx, page, firm, "reg-after", form=form)
            ctx.db.execute("UPDATE messages SET screenshot_path=?, full_shot_path=? WHERE id=?",
                           (after, P.full_path_of(after), mid))
        except Exception:
            pass
        ctx.db.execute("UPDATE messages SET proof_level=?, proof_text=?, proof_net=? WHERE id=?",
                       (proof["level"], (proof.get("text") or None) and str(proof["text"])[:140],
                        (proof.get("net") or None) and str(proof["net"])[:200], mid))
        word = "sent" if st == "sent" else "unconfirmed" if st == S.UNCONFIRMED else "failed"
        set_status(ctx.db, reg["id"], word, detail, message_id=mid, prefill_json=json.dumps(prefill))
        ctx.db.log_event("registration_" + word, fid, "registrations",
                         {"reg": reg["id"], "message_id": mid, "detail": (detail or "")[:200], "proof": proof["level"],
                          "blank_optional_sensitive": len(notes["sensitive_optional_blank"])})
        return word
    except Exception as e:                       # one bad site never stops the run
        reason = f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("registration %s failed: %s", reg["id"], reason)
        if state.get("clicked") and mid:
            ctx.db.execute("UPDATE messages SET status='sent', sent_at=COALESCE(sent_at, ?), blocked_reason=? "
                           "WHERE id=? AND status IN ('drafted','sending')",
                           (_utc(ctx), f"sent_unconfirmed: result unknown ({reason})"[:300], mid))
            set_status(ctx.db, reg["id"], "unconfirmed", f"result unknown ({reason})", message_id=mid)
            return "unconfirmed"
        if mid:
            ctx.db.execute("UPDATE messages SET status='blocked', sent_at=NULL, blocked_reason=? WHERE id=? "
                           "AND status IN ('drafted','sending')", (f"not sent: {reason}"[:300], mid))
        ctx.db.execute("UPDATE registrations SET attempts=attempts+1, updated_at=datetime('now') WHERE id=?",
                       (reg["id"],))
        return "error"
    finally:
        if page is not None:
            B.close_page(page)


def prepare_other(ctx, reg, firm, prof: dict) -> str:
    """portal / document / email pages: nothing is sent; Ray gets what he needs."""
    if reg["kind"] == "portal":
        why = reg["note"] or "supplier portal: needs an account"
        prefill = [{"label": k, "value": v} for k, v in _sheet_values(prof)]
        _queue_for_ray(ctx, firm, reg, f"{why} (you sign up; answers below)", [], prefill)
        set_status(ctx.db, reg["id"], "waiting_ray", why, prefill_json=json.dumps(prefill))
        return "waiting_ray"
    if reg["kind"] == "document":
        from .pqq import prepare
        url = reg["doc_url"] or reg["url"]
        path, filled, left = prepare(ctx, firm, url, prof)
        ctx.db.queue_for_ray("registration", f"Supplier PQQ: {firm['name']}",
                             f"{firm['name']}: application document {url}\nFilled copy ready: /regdoc {reg['id']}\n"
                             "You add: " + "; ".join(left[:8]), url=url, firm_id=firm["id"])
        set_status(ctx.db, reg["id"], "prepared", f"filled copy ready ({len(filled)} answers; {len(left)} for you)",
                   file_path=str(path), left_json=json.dumps([{"label": x, "why": "you fill it"} for x in left[:20]]))
        return "prepared"
    if reg["kind"] == "email":
        v = values_for(prof)
        draft = (f"Hello,\n\nWe'd like to join your approved contractor list. ConstFix Ltd (company no. "
                 f"{v['company_number']}) is a London repairs and maintenance contractor, CHAS and SafeContractor "
                 "accredited, with £5m public liability and £10m employers' liability insurance.\n\nAttached: "
                 "capability statement, insurance certificate and CHAS certificate.\n\nKind regards,\nRay\n"
                 "Manager, ConstFix Ltd\nCall or WhatsApp 020 3290 8568\nEmail sales@constfix.co.uk")
        ctx.db.queue_for_ray("registration", f"Supplier email: {firm['name']}",
                             f"{firm['name']} asks for details by email ({reg['url']}). Draft for you to send "
                             f"from sales@ (the bot never sends it):\n\n{draft}", url=reg["url"], firm_id=firm["id"])
        set_status(ctx.db, reg["id"], "prepared", "email draft ready for you")
        return "prepared"
    return "info"


def _sheet_values(prof: dict) -> list[tuple[str, str]]:
    v = values_for(prof)
    keys = [("Company", "company_name"), ("Company number", "company_number"), ("VAT", "vat_number"),
            ("Registered office", "address_line1"), ("Postcode", "postcode"), ("Contact", "contact_name"),
            ("Email", "email"), ("Phone", "phone"), ("Accounts email", "accounts_email"),
            ("Accreditations", "accreditations"), ("Public liability", "public_liability"),
            ("Employers' liability", "employers_liability"), ("Trades", "trades"), ("Areas", "areas")]
    out = []
    for label, k in keys:
        val = v.get(k) or ""
        if k in ("public_liability", "employers_liability") and val:
            val = f"£{int(val):,}"
        if val:
            out.append((label, val))
    return out


def batch_notice(ctx) -> str | None:
    """One Telegram message for newly waiting forms (at most every 2 hours)."""
    last = float(ctx.db.kv_get("registrations_notice_ts") or 0)
    if time.time() - last < BATCH_EVERY_S:
        return None
    since = ctx.db.kv_get("registrations_notice_id") or "0"
    rows = ctx.db.all("SELECT r.id, f.name, r.detail FROM registrations r JOIN firms f ON f.id=r.firm_id "
                      "WHERE r.status IN ('waiting_ray','prepared') AND r.id > ? ORDER BY r.id", (int(since),))
    if not rows:
        return None
    text = (f"📝 {len(rows)} supplier form{'s' if len(rows) != 1 else ''} need you: "
            + "; ".join(f"{r['name']} ({(r['detail'] or '')[:60]})" for r in rows[:6])
            + (" …" if len(rows) > 6 else "") + "\nSend /registrations for the list and what to fill.")
    ctx.db.kv_set("registrations_notice_ts", str(time.time()))
    ctx.db.kv_set("registrations_notice_id", str(max(r["id"] for r in rows)))
    if getattr(ctx, "notifier", None) is not None:
        ctx.notifier.send(text, kind="byhand")
    return text


def run(ctx, *, browser=None, max_n: int = PER_RUN) -> dict:
    """Forms lane, send window only. Up to max_n registrations per run; the bot's own sends within daily_max."""
    ensure_table(ctx.db)
    out = {"sent": 0, "unconfirmed": 0, "failed": 0, "waiting_ray": 0, "prepared": 0, "skipped": 0, "dry_run": 0,
           "error": 0, "retry_later": 0, "info": 0}
    if ctx.paused or ctx.forms_paused:
        return out
    prof, docs = get_profile(ctx), documents()
    room = daily_max(ctx) - sent_today(ctx)
    rows = ctx.db.all("SELECT r.*, f.name AS firm_name FROM registrations r JOIN firms f ON f.id=r.firm_id "
                      "WHERE r.status='found' AND r.attempts < 3 ORDER BY (r.kind='form') DESC, r.id LIMIT ?",
                      (max_n * 3,))
    done = 0
    with (B.managed_session() if browser is None else nullcontext(None)) as sess:
        for reg in rows:
            if done >= max_n:
                break
            firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (reg["firm_id"],))
            if firm is None:
                continue
            if reg["kind"] == "form":
                if room <= 0:
                    continue
                br = browser if browser is not None else sess.get()
                word = process_form(ctx, br, reg, firm, prof, docs)
                room -= word in ("sent", "unconfirmed", "failed")
            elif reg["kind"] in ("portal", "document", "email"):
                word = prepare_other(ctx, reg, firm, prof)
            else:
                continue
            out[word] = out.get(word, 0) + 1
            done += 1
    batch_notice(ctx)
    ctx.db.log_event("registrations_run", source="registrations", data=out)
    return out


def report_line(ctx) -> str | None:
    try:
        c = counts(ctx.db)
    except Exception:
        return None
    if not c:
        return None
    today = sent_today(ctx)
    return (f"🏗 Supplier registrations: {today} sent today · {c.get('sent', 0) + c.get('unconfirmed', 0)} sent in all · "
            f"{c.get('waiting_ray', 0) + c.get('prepared', 0)} waiting for you · {c.get('found', 0)} found, not started "
            "(/registrations)")
