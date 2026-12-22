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

GET_OPS = {"settings", "inbox", "report/failures", "report/ai", "report/supply", "quotes", "kit", "voice", "decisions"}
POST_OPS = {"settings/set", "settings/undo", "settings/reset", "quotes/add", "quotes/close", "kit/send", "inbox/act",
            "inbox/done", "voice/upload", "voice/mark", "voice/test_call", "voice/keys", "decisions/answer",
            "voice/tag"}
UPLOAD_BODY = 2_100_000          # B4: the AI-calls consent list (xlsx / csv as base64, <= 1.5 MB)
KEYS_BODY = 8192                 # B4: the AI-calls keys form (a dozen short values)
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
    if op == "decisions":
        from . import decisions
        return 200, decisions.listing(ctx)
    return 404, {"error": "Not found."}


def voice_view(ctx) -> dict:
    """B4: the AI-calls card - the consent rows (numbers masked), whether calls could run now and why not."""
    from .voice import calls, consent
    calls.ensure(ctx.db)
    out = consent.listing(ctx)
    out["why_off"] = calls.gate(ctx) or ""
    out["report"] = calls.report(ctx.db)
    out["keys"] = voice_keys_view(ctx)
    try:
        out["calls"] = calls_summary(ctx)
    except Exception as e:                               # noqa: BLE001 - the page works without these numbers
        log.warning("calls summary: %s", type(e).__name__)
        out["calls"] = {}
    try:                                                 # LOOPBACK6: the Sarah coach card on Home (robot calls)
        from .voice import loopback
        out["coach"] = loopback.coach(ctx)["lines"]
    except Exception as e:                               # noqa: BLE001 - Home works without it
        log.warning("sarah coach: %s", type(e).__name__)
        out["coach"] = []
    return out


OUTCOME_WORDS = {"talked": "Talked", "opted_out": "Asked not to be called", "voicemail": "Voicemail",
                 "no_answer": "No answer", "no_conversation": "No conversation", "error": "Error", "failed": "Failed",
                 "dialing": "Ringing", "in_call": "On the call", "done": "Ended"}


def calls_summary(ctx, recent: int = 30) -> dict:
    """DESIGNER 17 Dec: the Calls tab's numbers - calls since midnight UK and the last calls: when, test or not, how it
    ended, how long, the firm. CALL-TAGS 17 Dec: each call's outcome tag (Ray's if he changed it, else the automatic
    one) and today's count per tag. Never a phone number, a person's name or the transcript."""
    from zoneinfo import ZoneInfo
    from .voice import tags
    uk = ZoneInfo("Europe/London")
    tags.ensure(ctx.db)
    tags.stamp_ended(ctx.db)                             # calls ended by the line / sweep / a failure get theirs now
    day0 = ctx.now().astimezone(uk).replace(hour=0, minute=0, second=0, microsecond=0)
    since = day0.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    today = ctx.db.one("SELECT COUNT(*) n, SUM(CASE WHEN outcome='talked' THEN 1 ELSE 0 END) t FROM voice_calls "
                       "WHERE started_at>=?", (since,))
    today_tags = {t: 0 for t in tags.TAGS}
    for r in ctx.db.all("SELECT COALESCE(ray_tag, auto_tag) tg, COUNT(*) n FROM voice_calls WHERE started_at>=? "
                        "AND COALESCE(ray_tag, auto_tag) IS NOT NULL GROUP BY tg", (since,)):
        if r["tg"] in today_tags:
            today_tags[r["tg"]] = int(r["n"])
    rows = ctx.db.all("SELECT v.id, v.started_at, v.test, v.state, v.outcome, v.duration_s, v.auto_tag, v.ray_tag, "
                      "c.company FROM voice_calls v LEFT JOIN call_consent c ON c.id=v.consent_id "
                      "ORDER BY v.id DESC LIMIT ?", (int(recent),))
    out = []
    for r in rows:
        try:
            when = datetime.strptime(r["started_at"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) \
                .astimezone(uk).strftime("%d %b %H:%M")
        except (TypeError, ValueError):
            when = ""
        o = r["outcome"] or r["state"] or ""
        tg = tags.shown(r)
        out.append({"id": int(r["id"]), "when": when, "test": bool(r["test"]), "outcome": o,
                    "words": OUTCOME_WORDS.get(o, o), "duration_s": int(r["duration_s"] or 0),
                    "company": (r["company"] or "")[:80], "tag": tg, "tag_label": tags.LABEL.get(tg, ""),
                    "auto_tag": r["auto_tag"] or "", "ray_tag": r["ray_tag"] or ""})
    return {"today": int(today["n"] or 0) if today else 0, "today_talked": int(today["t"] or 0) if today else 0,
            "today_tags": today_tags, "tags": [[t, tags.LABEL[t]] for t in tags.TAGS], "recent": out}


# ------------------------------------------------------------------ AI-calls keys from the phone (Ray 17 Dec 01:06)
# Ray can't reach the localhost settings page from his phone: the AI-calls line and voice keys can also be saved here.
# Same file and same writer as settings_page.py (secrets.env, chmod 600, atomic); the bot restarts by itself when the
# file changes and the updater restarts the voice containers (never during a call). A saved value is NEVER sent back:
# only set / not set (the udp/tcp-style choices, and the last 3 digits of Ray's own two numbers). Only these keys can
# be written from the app - never the bot token or any mailbox. Values never go into a log or an event.
# AI KEY 22 Dec (Ray 11:20 UK: 'send me a link on server to paste it'): the AI key too, write-only like the others.
VOICE_KEYS = ("LLM_KEY", "SIP_SERVER", "SIP_USER", "SIP_PASSWORD", "SIP_CALLER_ID", "SIP_TRANSPORT", "SIP_REGISTER",
              "SIP_ROBOT_INBOUND", "VOICE_TEST_NUMBER", "ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "DEEPGRAM_API_KEY",
              "ASTERISK_ARI_PASSWORD")
SHOW_END = ("SIP_CALLER_ID", "VOICE_TEST_NUMBER")     # Ray's own numbers: the last 3 digits, so he can check them
TYPED_HIDDEN = ("SIP_USER",)                         # half of the line's login: typed like a password too
GENERATE = ("ASTERISK_ARI_PASSWORD",)                # 'make one for me' (only the bot and its phone box use it)
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_AI_KEY = {"anthropic": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), "openai": re.compile(r"sk-(?!ant-)[A-Za-z0-9_-]{20,}")}
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::\d{1,5})?")
_CALLER = re.compile(r"\+?\d[\d ()-]{5,22}")


def _voice_fields() -> list[tuple[str, str, str, str]]:
    from .settings_page import FIELDS
    f = {k: (label, help_, kind) for k, label, help_, kind in FIELDS}
    return [(k, *f[k]) for k in VOICE_KEYS if k in f]


def _choices(kind: str) -> list[str]:
    return [o for o in kind.split(":", 1)[1].split("|") if o] if kind.startswith("choice") else []


def _secrets_file(ctx):
    from .config import secrets_path
    return secrets_path(ctx.settings.data_dir)


def voice_keys_view(ctx) -> list[dict]:
    """The AI-calls keys for the app: label, help, set or not - never a saved value."""
    from .settings_page import read_secrets
    cur = read_secrets(_secrets_file(ctx))
    out = []
    for key, label, help_, kind in _voice_fields():
        v = cur.get(key, "")
        item = {"key": key, "label": label, "help": help_, "set": bool(v),
                "input": "choice" if kind.startswith("choice") else
                         "password" if kind == "secret" or key in TYPED_HIDDEN else "text",
                "generate": key in GENERATE}
        if kind.startswith("choice"):
            item["choices"] = _choices(kind)
            item["value"] = v if v in item["choices"] else ""      # udp / tcp, yes / no: not secret
        if key in SHOW_END and v:
            item["ends"] = re.sub(r"\D", "", v)[-3:]
        out.append(item)
    return out


def voice_keys_save(ctx, body: dict, by: str) -> tuple[int, dict]:
    """Ray's AI-calls keys from the app -> secrets.env. Empty box = keep the saved value."""
    import secrets as _secrets
    from .settings_page import read_secrets, write_secrets
    vals, gen = body.get("values") or {}, body.get("generate") or []
    if not isinstance(vals, dict) or not isinstance(gen, list) or len(vals) > 20 or len(gen) > 2:
        raise BadRequest("Bad request.")
    fields = {k: (label, kind) for k, label, _h, kind in _voice_fields()}
    new: dict[str, str] = {}
    for key, v in vals.items():
        if key not in fields or not isinstance(v, str):
            raise BadRequest("Bad request.")         # only the AI-calls keys: never another setting
        label, kind = fields[key]
        v = v.strip()
        if v == "":
            continue
        if len(v) > 300 or _CTRL.search(v):
            return 400, {"error": f"{label}: too long or has a line break. Paste it again."}
        if kind.startswith("choice"):
            v = v.lower()
            if v not in _choices(kind):
                return 400, {"error": f"{label}: choose {' or '.join(_choices(kind))}."}
        if key == "LLM_KEY":                             # a half-copied or wrong key would stop the bot's AI work
            who = read_secrets(_secrets_file(ctx)).get("LLM_PROVIDER") or "anthropic"
            if who in _AI_KEY and not _AI_KEY[who].fullmatch(v):
                return 400, {"error": f"{label}: that doesn't look like a whole key. It starts with "
                                      f"{'sk-ant-' if who == 'anthropic' else 'sk-'}. Copy it again."}
        if key == "SIP_SERVER" and not _HOST.fullmatch(v):
            return 400, {"error": f"{label}: the server name only, like sip.telnyx.com."}
        if key == "SIP_CALLER_ID":
            if "2081448113" in re.sub(r"\D", "", v):
                return 400, {"error": f"{label}: 020 8144 8113 is never used for AI calls."}
            if not _CALLER.fullmatch(v):
                return 400, {"error": f"{label}: one of your numbers with country code, like +44 20 ... or +1 ..."}
        if key == "VOICE_TEST_NUMBER":
            from .voice import consent
            if not consent.norm_any_number(v):
                return 400, {"error": f"{label}: your own phone with country code, like +995 5xx xxx xxx."}
        new[key] = v
    for key in gen:
        if key not in GENERATE or key not in fields:
            raise BadRequest("Bad request.")
        new[key] = _secrets.token_urlsafe(24)
    if not new:
        return 400, {"error": "Nothing to save: type in a box first."}
    path = _secrets_file(ctx)
    cur = read_secrets(path)
    changed = sorted(k for k, v in new.items() if cur.get(k) != v)
    if not changed:
        return 200, {"ok": True, "changed": [], "text": "No change: those are already saved.",
                     "keys": voice_keys_view(ctx)}
    cur.update(new)
    write_secrets(cur, path)                         # chmod 600; the bot and the voice containers restart on it
    ctx.db.log_event("voice_keys_saved", None, "webapp", {"keys": changed, "by": by[:60]})   # names, never values
    names = ", ".join(fields[k][0].replace("AI calls: ", "").replace("AI calls voice: ", "") for k in changed)
    return 200, {"ok": True, "changed": changed, "keys": voice_keys_view(ctx),
                 "text": f"Saved: {names}. The bot restarts by itself in about a minute; the call line picks the "
                         "new keys up within a few minutes (never during a call)."}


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
    if op == "voice/keys":
        return voice_keys_save(ctx, body, by)
    if op == "voice/tag":                                # CALL-TAGS: Ray's tag, beside the automatic one
        from .voice import calls as _calls, tags
        _calls.ensure(ctx.db)
        try:
            out = tags.set_ray_tag(ctx.db, _int(body.get("id"), 1, 10**9), str(body.get("tag") or ""), by,
                                   log_event=ctx.db.log_event)
        except ValueError as e:
            return 400, {"error": str(e)}
        except LookupError as e:
            return 404, {"error": str(e)}
        return 200, {"ok": True, **out, "text": f"Tagged: {out['label']}."}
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
    if op == "decisions/answer":
        return decision_answer(ctx, body)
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


def decision_answer(ctx, body: dict) -> tuple[int, dict]:
    """DESIGNER 17 Dec: Yes / No / Later from the app's Decisions page - recorded exactly like the chat's buttons
    (kv decision:<id> + event decision_answered). Nothing else changes until the lead applies it in a release."""
    from . import decisions
    did, answer = str(body.get("id") or ""), str(body.get("answer") or "")
    if decisions.text_of(did) is None:
        return 404, {"error": "That decision isn't open any more."}
    if answer not in decisions.WORDS:
        return 400, {"error": "Yes, No or Later?"}
    decisions.record(ctx, did, answer, source="webapp")
    tail = decisions.LATER_NOTE if answer == "later" else decisions.NOTED
    return 200, {"ok": True, "id": did, "answer": answer, "text": f"{decisions.WORDS[answer]}. {tail}"}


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
    if method == "POST" and op == "keylink":             # AI KEY LINK 22 Dec: the one-time page (leadbot/keylink.py)
        if not h._internal_only():
            return None
        body = h._body(KEYS_BODY)
        if body is None:
            return None
        from . import keylink
        code, out = keylink.save(ctx, body)
        return h._json(code, out)
    if (method == "GET" and op not in GET_OPS) or (method == "POST" and op not in POST_OPS):
        return h._send(404, b"not found", "text/plain")
    if not h._authed():
        return None
    try:
        if method == "GET":
            code, out = get(ctx, op, query)
        else:
            body = h._body(UPLOAD_BODY) if op == "voice/upload" else h._body(KEYS_BODY) if op == "voice/keys" \
                else h._body()
            if body is None:
                return None
            code, out = post(ctx, op, body, getattr(h, "_user", None))
    except BadRequest as e:
        return h._json(400, {"error": str(e)})
    except Exception as e:
        log.warning("app api %s: %s", op, type(e).__name__)
        return h._json(500, {"error": "Something went wrong. Try again."})
    return h._json(code, json.loads(json.dumps(out, default=str)))
