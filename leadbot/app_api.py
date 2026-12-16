"""The Mini App's own pages (IMP5): Messages, Reports (failures, AI spend, supply), Quotes, Reply kit and Settings.

Served by the leadbot container's internal API (assist/server.py, port 8091, compose network only). The dashboard
container proxies /api/app/* here (webapp/app_view.py). Every request needs BOTH the internal token (HMAC of the bot
token) AND Telegram's signed initData from the bot's owner, checked again here, like the CAPTCHA API. The one
exception is /app/hello: the dashboard telling the bot its own https address (internal token only, nothing else).

Nothing here ever contacts a lead: settings change the bot's own behaviour, quotes are Ray's notes, the reply kit only
sends documents to Ray's own chat for him to forward.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs

from . import appsettings, notify

log = logging.getLogger("leadbot.app")

GET_OPS = {"settings", "inbox", "report/failures", "report/ai", "report/supply", "quotes", "kit", "voice"}
POST_OPS = {"settings/set", "settings/undo", "settings/reset", "quotes/add", "quotes/close", "kit/send", "inbox/act",
            "inbox/done", "voice/upload", "voice/mark", "voice/test_call"}
UPLOAD_BODY = 2_100_000          # B4: the AI-calls consent list (xlsx / csv as base64, <= 1.5 MB)
INT = re.compile(r"^\d{1,9}$")


class BadRequest(ValueError):
    pass


def who(user: dict | None) -> str:
    u = user or {}
    name = str(u.get("first_name") or u.get("username") or "Ray")[:30]
    return f"{name} ({u.get('id', '?')})"


def _int(v, lo: int, hi: int, default: int | None = None) -> int:
    if v is None or v == "":
        if default is None:
            raise BadRequest("Bad request.")
        return default
    s = str(v)
    if not INT.match(s):
        raise BadRequest("Bad request.")
    n = int(s)
    if not lo <= n <= hi:
        raise BadRequest("Bad request.")
    return n


# ------------------------------------------------------------------ GET
def get(ctx, op: str, query: str) -> tuple[int, dict]:
    q = {k: v[0] for k, v in parse_qs(query or "", keep_blank_values=True).items()}
    if op == "settings":
        out = appsettings.snapshot(ctx)
        out["app_address"] = bool(notify.app_url(ctx.db))
        return 200, out
    if op == "inbox":
        mid = _int(q.get("m"), 1, 10**9, 0) or None
        return 200, notify.inbox(ctx.db, 60, mid)
    if op == "report/failures":
        from .tools import failure_report as fr
        hours = _int(q.get("hours"), 1, 168, 24)
        rep = fr.build(ctx.db, hours, datetime.now(timezone.utc).replace(tzinfo=None), fr.load_seen(ctx.db))
        return 200, {"text": fr.render(rep, top=15), "hours": hours, "tries": rep["tries"], "failed": rep["failed"],
                     "sent": rep["sent"], "sides": rep["sides"],
                     "groups": [{k: g[k] for k in ("key", "label", "side", "n", "examples", "words", "new")}
                                for g in rep["groups"][:30]]}
    if op == "report/ai":
        from . import ai_guard
        cap = float(ctx.limits.get("llm", "monthly_cap_usd", default=5) or 0)
        st = ai_guard.status(ctx.db, cap)
        return 200, {"text": ai_guard.render(st), "spent": st["spent"], "cap": st["cap"], "pct": round(st["pct"], 4),
                     "pace": st["pace"], "last24": st["last24"],
                     "runs_out": st["runs_out"].strftime("%a %d %b") if st["runs_out"] else None,
                     "by_use": [{"purpose": ai_guard.PURPOSE_WORDS.get(p, p), "calls": c, "usd": round(u, 2)}
                                for p, c, u in st["by_use"][:10]]}
    if op == "report/supply":
        from . import supply
        try:
            text = supply.report(ctx)
        except Exception as e:
            log.warning("supply report: %s", type(e).__name__)
            text = "The supply report isn't available right now."
        return 200, {"text": text}
    if op == "voice":
        return 200, voice_view(ctx)
    if op == "quotes":
        return 200, quotes_view(ctx)
    if op == "kit":
        return 200, kit_view(ctx)
    return 404, {"error": "Not found."}


def voice_view(ctx) -> dict:
    """B4: the AI-calls card - the consent rows (numbers masked), whether calls could run now and why not."""
    from .voice import calls, consent
    calls.ensure(ctx.db)
    out = consent.listing(ctx)
    out["why_off"] = calls.gate(ctx) or ""
    out["report"] = calls.report(ctx.db)
    return out


def voice_post(ctx, op: str, body: dict, by: str) -> tuple[int, dict]:
    from .voice import consent
    try:
        if op == "voice/upload":
            res = consent.upload(ctx, str(body.get("name") or "")[:120], str(body.get("data") or ""), by)
            return 200, {"ok": True, "text": f"Imported {res['imported']} numbers ({res['held_mobiles']} mobiles held "
                                             f"until you mark them company lines), updated {res['updated']}, skipped "
                                             f"{res['no_consent']} without consent and {res['bad_number']} unreadable "
                                             f"numbers; team briefed (from your column) {res.get('team_briefed', 0)}.",
                         **res}
        if op == "voice/test_call":                      # one call to the number Ray marked 'test'
            from .voice import calls
            res = calls.test_call_now(ctx)
            return 200, {"ok": bool(res.get("placed")),
                         "text": "Calling your test number now." if res.get("placed") else
                         f"No test call: {res.get('why') or 'not placed'}."}
        cid = _int(body.get("id"), 1, 10**9)
        what = str(body.get("what") or "")
        return 200, {"ok": True, "row": consent.mark(ctx, cid, what, bool(body.get("value")), by)}
    except consent.UploadError as e:
        return 400, {"error": str(e)}


def quotes_view(ctx) -> dict:
    from . import quotes as Q
    Q.ensure_table(ctx.db)
    rows = ctx.db.all("SELECT q.*, f.name AS fname FROM quotes q LEFT JOIN firms f ON f.id=q.firm_id "
                      "ORDER BY (q.outcome IS NULL) DESC, q.id DESC LIMIT 60")
    items = [{"id": r["id"], "firm": r["firm_text"], "linked": r["fname"] or "", "amount": r["amount"],
              "amount_text": Q._money(float(r["amount"])), "job": r["job_type"] or "", "quoted": r["quoted_at"],
              "outcome": r["outcome"] or "", "reason": r["reason"] or "", "closed": r["outcome_at"] or ""}
             for r in rows]
    return {"items": items, "summary": Q.report(ctx.db)}


def kit_view(ctx) -> dict:
    from .outreach_mail import reply_kit as K
    try:
        docs, held = K.documents()
    except Exception as e:
        log.warning("reply kit documents: %s", type(e).__name__)
        docs, held = [], False
    return {"docs": [{"key": d["key"], "label": d["label"]} for d in docs],
            "safecontractor_note": K.SAFECONTRACTOR_NOTE if held else "",
            "recent": K.recent(ctx), "on": K.on(ctx),
            "answers": [{"label": "Documents asked for", "text": K.SUGGEST_DOCS},
                        {"label": "Interested", "text": K.SUGGEST_INTERESTED}]}


# ------------------------------------------------------------------ POST
def post(ctx, op: str, body: dict, user: dict | None) -> tuple[int, dict]:
    by = who(user)
    try:
        if op == "settings/set":
            return 200, appsettings.set_value(ctx, body.get("id"), body.get("value"), by, fix=body.get("fix"))
        if op == "settings/undo":
            return 200, appsettings.undo(ctx, body.get("log_id"), by)
        if op == "settings/reset":
            return 200, appsettings.reset(ctx, body.get("id"), by)
    except appsettings.SettingError as e:            # APP1: the page offers e.fix as one tap
        return 400, {"error": str(e), **({"fix": e.fix} if getattr(e, "fix", None) else {})}
    if op in ("voice/upload", "voice/mark", "voice/test_call"):
        return voice_post(ctx, op, body, by)
    if op == "quotes/add":
        return quote_add(ctx, body)
    if op == "quotes/close":
        return quote_close(ctx, body)
    if op == "kit/send":
        return kit_send(ctx, body)
    if op == "inbox/act":
        return inbox_act(ctx, body)
    if op == "inbox/done":
        mid = _int(body.get("id"), 1, 10**9)
        notify.ensure(ctx.db)
        ctx.db.execute("UPDATE app_inbox SET done_at=datetime('now'), done_note=COALESCE(done_note, 'done') "
                       "WHERE id=? AND done_at IS NULL", (mid,))
        return 200, {"ok": True}
    return 404, {"error": "Not found."}


def quote_add(ctx, body: dict) -> tuple[int, dict]:
    """Ray's in-app /quote: firm or site, amount, job type. Stored only (never sent anywhere)."""
    from . import quotes as Q
    firm = re.sub(r"\s+", " ", str(body.get("firm") or "")).strip()[:80]
    job = re.sub(r"\s+", " ", str(body.get("job") or "")).strip(" -,.")[:60] or None
    amount = Q._amount(str(body.get("amount") or "").replace(" ", ""))
    if not firm or len(firm) < 2:
        return 400, {"error": "Enter the firm or its website."}
    if amount is None or not 0 < amount <= 10_000_000:
        return 400, {"error": "Enter the amount, like 1250 or £1,250."}
    Q.ensure_table(ctx.db)
    fid, fname = Q.match_firm(ctx.db, firm)
    qid = ctx.db.insert("INSERT INTO quotes(firm_id, firm_text, amount, job_type) VALUES (?, ?, ?, ?)",
                        (fid, firm, amount, job))
    ctx.db.log_event("quote_logged", fid, source="webapp", data={"id": qid, "amount": amount, "job": job})
    return 200, {"ok": True, "id": qid, "linked": fname or "",
                 "text": f"Quote logged: {Q._money(amount)} for {firm}" + (f" ({job})" if job else "")}


def quote_close(ctx, body: dict) -> tuple[int, dict]:
    from . import quotes as Q
    qid = _int(body.get("id"), 1, 10**9)
    outcome = body.get("outcome")
    if outcome not in ("won", "lost"):
        return 400, {"error": "Won or lost?"}
    reason = re.sub(r"\s+", " ", str(body.get("reason") or "")).strip()[:120] or None
    Q.ensure_table(ctx.db)
    row = ctx.db.one("SELECT * FROM quotes WHERE id=?", (qid,))
    if not row:
        return 404, {"error": "No such quote."}
    if row["outcome"]:
        return 409, {"error": f"Already marked {row['outcome']}."}
    ctx.db.execute("UPDATE quotes SET outcome=?, outcome_at=datetime('now'), reason=? WHERE id=? AND outcome IS NULL",
                   (outcome, reason if outcome == "lost" else None, qid))
    ctx.db.log_event("quote_outcome", row["firm_id"], source="webapp", data={"id": qid, "outcome": outcome})
    return 200, {"ok": True, "summary": Q.summary_line(ctx.db, 90) or ""}


def kit_send(ctx, body: dict) -> tuple[int, dict]:
    """One reply-kit document to Ray's OWN chat (to forward from Telegram). Only the files the kit lists."""
    from .outreach_mail import reply_kit as K
    key = str(body.get("key") or "")
    docs, _ = K.documents()
    doc = next((d for d in docs if d["key"] == key), None)
    if doc is None:
        return 404, {"error": "No such document."}
    send_file = getattr(ctx.notifier, "send_file", None)
    if not send_file or not send_file(doc["path"], K.caption(doc)):
        return 502, {"error": "Telegram didn't take the file. Try again in a minute."}
    ctx.db.log_event("reply_kit_doc", source="webapp", data={"doc": key})
    return 200, {"ok": True, "text": f"Sent {doc['label']} to your chat: forward it from there."}


class _Capture:
    """Collects what a chat button would have answered, for the app to show (nothing goes to the chat)."""

    def __init__(self, real):
        self.sent: list[str] = []
        self.db = getattr(real, "db", None)
        self.owner = getattr(real, "owner", None)

    def send(self, text: str, **kw) -> None:
        self.sent.append(str(text))

    def alert(self, text: str, **kw) -> None:
        self.sent.append(str(text))

    def send_file(self, path: str, caption: str = "") -> bool:
        return False


def inbox_act(ctx, body: dict) -> tuple[int, dict]:
    """A tap on one of the buttons a message carried (same action as tapping it in the chat). Only those buttons."""
    mid = _int(body.get("id"), 1, 10**9)
    data = str(body.get("data") or "")
    it = notify.item(ctx.db, mid)
    if not it:
        return 404, {"error": "No such message."}
    if it["done"]:
        return 409, {"error": "Already done."}
    if not data or data not in [b[1] for b in it["buttons"]]:
        return 400, {"error": "That button isn't on this message."}
    from .telegram_bot import TelegramBot
    cap = _Capture(ctx.notifier)
    bot = TelegramBot.__new__(TelegramBot)          # no polling, no owner claim: only the button handler
    bot.ctx, bot.n = ctx, cap
    with notify.direct():
        bot.handle_callback(data)
    answer = " ".join(cap.sent)[:500] or "Done."
    label = next((b[0] for b in it["buttons"] if b[1] == data), "")
    ctx.db.execute("UPDATE app_inbox SET done_at=datetime('now'), done_note=? WHERE id=?",
                   (f"{label}: {answer}"[:300], mid))
    return 200, {"ok": True, "text": answer}


# ------------------------------------------------------------------ the dashboard's address
def hello(ctx, body: dict) -> tuple[int, dict]:
    """The dashboard (same server) tells the bot its https address, so chat messages can carry an Open button even
    when the address changes (Cloudflare quick tunnel). Only an https root address is kept."""
    url = str(body.get("url") or "").strip()
    if not re.fullmatch(r"https://[A-Za-z0-9.-]{3,253}(?::\d{2,5})?/?", url):
        return 400, {"error": "Bad address."}
    url = url if url.endswith("/") else url + "/"
    if ctx.db.kv_get("webapp_url") != url:
        ctx.db.kv_set("webapp_url", url)
        ctx.db.log_event("webapp_url", source="webapp", data={"host": url.split("/")[2]})
    return 200, {"ok": True}


def handle(h, ctx, method: str, path: str, query: str) -> None:
    """Called by assist/server.py for /app/*: checks, then answers JSON."""
    op = path[len("/app/"):]
    if method == "POST" and op == "hello":
        if not h._internal_only():
            return None
        body = h._body()
        if body is None:
            return None
        code, out = hello(ctx, body)
        return h._json(code, out)
    if (method == "GET" and op not in GET_OPS) or (method == "POST" and op not in POST_OPS):
        return h._send(404, b"not found", "text/plain")
    if not h._authed():
        return None
    try:
        if method == "GET":
            code, out = get(ctx, op, query)
        else:
            body = h._body(UPLOAD_BODY) if op == "voice/upload" else h._body()
            if body is None:
                return None
            code, out = post(ctx, op, body, getattr(h, "_user", None))
    except BadRequest as e:
        return h._json(400, {"error": str(e)})
    except Exception as e:
        log.warning("app api %s: %s", op, type(e).__name__)
        return h._json(500, {"error": "Something went wrong. Try again."})
    return h._json(code, json.loads(json.dumps(out, default=str)))
