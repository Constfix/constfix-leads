"""Reply kit (IMP2c, 16 Dec): when a PERSON replies interested / approved / with a job or a call request, or asks for
certificates, insurance or documents, Ray's Telegram gets the ConstFix documents ready to forward (capability
statement, insurance certificate, CHAS certificate) plus a one-line suggested answer built only from docs/MEMORY.md
facts. Everything goes to Ray's OWN chat (notifier.send_file -> the owner); the bot never sends anything to the lead
(REPLIES_TO_LEADS stays False). The SafeContractor certificate is never attached: it prints the wrong company number,
so the kit says so and points to the SSIP Portal instead.

Once per firm per KIT_DAYS (kv 'reply_kit:<firm_id>'), so a long thread doesn't resend the PDFs every time.
Switch: config/limits.yaml contact_rules.reply_kit (on by default).
"""
from __future__ import annotations

import re
from datetime import timedelta

from .common import now_uk, utc_str

KIT_CATS = ("interested", "certs", "approved", "job", "call")
KIT_DAYS = 30
CORRECT_COMPANY_NO = "12550743"          # MEMORY / Companies House
_ASKS_DOCS = re.compile(r"insurance|certificate|\bcerts?\b|accreditation|\bchas\b|safe\s?contractor|capability|\bpqq\b|"
                        r"supplier form|contractor (?:form|application)|documents?|paperwork|\brams\b|policy", re.I)

# One-line suggested answers: MEMORY facts only (accreditations, insurance, SSIP check, supplier-form offer).
SUGGEST_DOCS = ("Thanks for your reply. I've attached our insurance certificate (£5m public liability and £10m "
                "employers' liability with Zurich), our CHAS certificate and our capability statement; our "
                "SafeContractor accreditation can be checked on the SSIP Portal by searching for Constfix.")
SUGGEST_INTERESTED = ("Thanks for getting back to me. I've attached our capability statement, insurance certificate "
                      "and CHAS certificate; if you have a contractor application or supplier form, send it over and "
                      "I'll complete it so we can be added to your approved contractor list.")
SAFECONTRACTOR_NOTE = ("SafeContractor certificate NOT attached: it prints the wrong company number (07618138; ours is "
                       f"{CORRECT_COMPANY_NO}). Point them to the SSIP Portal (search 'Constfix') until SafeContractor "
                       "reissues it.")


def on(ctx) -> bool:
    try:
        return bool(ctx.limits.get("contact_rules", "reply_kit", default=True))
    except Exception:
        return True


def wanted(cat: str, text: str = "") -> bool:
    """A person's reply that's worth a kit: interested / approved / job / call / certs, or any reply asking for docs."""
    return cat in KIT_CATS or bool(_ASKS_DOCS.search(text or ""))


def suggestion(cat: str, text: str = "") -> str:
    return SUGGEST_DOCS if (cat == "certs" or _ASKS_DOCS.search(text or "")) else SUGGEST_INTERESTED


def documents() -> tuple[list[dict], bool]:
    """([{key, path, label}], safecontractor_held_back). Attachable files from the registrations profile."""
    from leadbot.registrations import profile
    docs = [{"key": k, **v} for k, v in profile.documents().items()]
    order = {"capability": 0, "insurance": 1, "chas": 2}
    docs.sort(key=lambda d: order.get(d["key"], 9))
    held = False
    try:
        raw = (profile._load_file().get("documents") or {}).get("safecontractor") or {}
        held = bool(raw) and raw.get("attach", True) is False
    except Exception:
        held = False
    return docs, held


def caption(d: dict) -> str:
    return f"{d['label']} (ConstFix Ltd, company no. {CORRECT_COMPANY_NO})"


def in_app_mode(ctx) -> bool:
    """IMP5: with the Mini App's address known, the kit's documents wait in the app's Reply kit page."""
    try:
        from leadbot.notify import app_url
        return bool(app_url(ctx.db)) and hasattr(ctx.notifier, "client")
    except Exception:
        return False


def recent(ctx, n: int = 15) -> list[dict]:
    """The last kits offered (for the app's Reply kit page): who, when, the suggested answer."""
    import json as _json
    out = []
    for r in ctx.db.all("SELECT e.ts, e.firm_id, e.data, f.name FROM events e LEFT JOIN firms f ON f.id=e.firm_id "
                        "WHERE e.type='reply_kit' ORDER BY e.id DESC LIMIT ?", (int(n),)):
        try:
            d = _json.loads(r["data"] or "{}")
        except ValueError:
            d = {}
        out.append({"ts": r["ts"], "firm": r["name"] or d.get("who") or "", "who": d.get("who") or r["name"] or "",
                    "suggest": d.get("suggest") or suggestion(d.get("cat") or "interested"), "docs": d.get("docs") or []})
    return out


def offer(ctx, firm_id: int | None, cat: str, text: str, who: str) -> dict:
    """Send Ray the kit for this reply (once per firm per KIT_DAYS). -> {'sent': n files, 'docs': [...], 'why': ...}"""
    out = {"sent": 0, "docs": [], "why": ""}
    if not on(ctx):
        out["why"] = "off"
        return out
    if not firm_id or not wanted(cat, text):
        out["why"] = "not a kit reply"
        return out
    key = f"reply_kit:{firm_id}"
    last = ctx.db.kv_get(key)
    now = now_uk(ctx)
    if last and last > utc_str(now - timedelta(days=KIT_DAYS)):
        out["why"] = "kit already sent for this firm"
        return out
    docs, held = documents()
    in_app = in_app_mode(ctx)                 # IMP5: the documents wait in the app (Reply kit), not in the chat
    lines = [f"📎 Reply kit for {who}: ready to forward from sales@ (the bot hasn't sent anything to them).",
             f"Suggested answer: \"{suggestion(cat, text)}\""]
    if docs:
        lines.append(("Documents in the app (Reply kit, 'Send to my chat' to forward): " if in_app else
                      "Documents below: ") + ", ".join(d["label"] for d in docs) + ".")
    else:
        lines.append("No company documents are on file in the bot yet.")
    if held:
        lines.append("⚠️ " + SAFECONTRACTOR_NOTE)
    ctx.notifier.send("\n".join(lines), kind="kit")
    sent = 0
    for d in ([] if in_app else docs):
        if ctx.notifier.send_file(d["path"], caption(d)):
            sent += 1
    ctx.db.kv_set(key, utc_str(now))
    ctx.db.log_event("reply_kit", firm_id, data={"cat": cat, "docs": [d["key"] for d in docs], "sent": sent,
                                                  "safecontractor_held": held, "who": who[:120],
                                                  "suggest": suggestion(cat, text), "in_app": in_app})
    out.update(sent=sent, docs=[d["key"] for d in docs])
    return out
