"""Telegram side of CAPTCHA assist. telegram_bot.py calls these with a few hook lines (see docs/CAPTCHA_ASSIST.md):

  /assist [on|off|max N|where auto|server|pc|pc [off]]   settings (off by default; daily max 100, never above 250)
  callback 'assist_*'           buttons below
  plain text while a typed CAPTCHA is waiting   -> typed into the CAPTCHA box only
  maybe_prompt()                at most twice a day, inside the send window, only when forms are ready

Typed CAPTCHAs (letters from a picture, small sums) can be done right in the chat: the bot sends the picture of the
CAPTCHA, Ray replies with what he sees, the bot shows the new picture, Ray taps ✅ Done - submit. Picture puzzles
(reCAPTCHA / hCaptcha grids, tick boxes) open in the Mini App, where taps are forwarded.
"""
from __future__ import annotations

import json
import logging
import os
import threading

from . import core
from .session import TERMINAL, AssistError, manager

log = logging.getLogger("leadbot.assist")
PROMPT_SLOTS = ("10:00", "14:30")          # Ray: never spam - at most these two prompts a day
WAIT_KEY = "assist_wait"                   # kv: the session waiting for Ray's typed answer


def webapp_url(ctx) -> str | None:
    url = (os.environ.get("WEBAPP_URL") or ctx.db.kv_get("webapp_url") or "").strip()
    return url.rstrip("/") + "/assist" if url.startswith("https://") else None


def _open_markup(ctx, n_text: int) -> dict:
    rows = []
    url = webapp_url(ctx)
    if url:
        rows.append([{"text": "🧩 Open", "web_app": {"url": url}}])
    if n_text:
        rows.append([{"text": f"⌨️ Type the {n_text} text one{'s' if n_text != 1 else ''} here",
                      "callback_data": "assist_chat"}])
    return {"inline_keyboard": rows}


def _post(notifier, method: str, data: dict, files: dict | None = None) -> bool:
    """Raw Bot API call (inline web_app buttons and photos with buttons). Never logs the URL (it holds the token)."""
    client, base, owner = getattr(notifier, "client", None), getattr(notifier, "base", None), getattr(notifier, "owner", None)
    if not (client and base and owner):
        return False
    try:
        r = client.post(f"{base}/{method}", data={"chat_id": owner, **data}, files=files)
        return r.status_code == 200
    except Exception as e:
        log.warning("assist telegram %s: %s", method, type(e).__name__)
        return False


def _say(notifier, text: str, markup: dict | None = None) -> None:
    if markup and _post(notifier, "sendMessage", {"text": text, "reply_markup": json.dumps(markup)}):
        return
    notifier.send(text)


def _photo(notifier, png: bytes, caption: str, buttons: list[list[tuple[str, str]]]) -> None:
    kb = {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons]}
    if not _post(notifier, "sendPhoto", {"caption": caption[:1000], "reply_markup": json.dumps(kb)},
                 files={"photo": ("captcha.png", png, "image/png")}):
        notifier.send(caption + "\n(I couldn't send the picture: open 🧩 in the dashboard instead.)")


# ---------------------------------------------------------------- /assist
def command(ctx, arg: str) -> str:
    a = (arg or "").strip().lower().split()
    if a and a[0] == "on":
        core.set_on(ctx, True)
        back = core.requeue_captcha_rejects(ctx)
        hooked = core.gate_hooked()
        return ("🧩 CAPTCHA help is on. When CAPTCHA forms are ready I'll send one short message (at most twice a "
                f"day). Do them in Edge on your laptop with the ConstFix helper (/assist pc gives its key). "
                f"Daily max {core.daily_max(ctx)}."
                + (f" {back} CAPTCHA-only firms go back for a re-check." if back else "")
                + ("" if hooked else "\n⚠️ The send gate hook isn't installed yet, so the list stays empty."))
    if a and a[0] == "off":
        core.set_on(ctx, False)
        manager(ctx).close_all()
        ctx.db.kv_set(WAIT_KEY, None)
        return "🧩 CAPTCHA help is off. CAPTCHA forms are skipped again."
    if a and a[0] == "pc":
        if len(a) > 1 and a[1] == "off":
            return f"💻 {core.revoke_device_keys(ctx)} PC key(s) removed: the home worker can't connect until you add a new key."
        key = core.new_device_key(ctx, "Ray's PC")
        return ("💻 Key for the ConstFix helper in Edge (paste it there once; I only keep a fingerprint, so I can't "
                f"show it again):\n\n{key}\n\nYou can delete this message afterwards. /assist pc off removes all PC keys.")
    if a and a[0] in ("phone", "edge"):
        core.set_where(ctx, "auto" if a[0] == "phone" else "extension")
        return ("🧩 Phone pictures on (backup): Open shows each CAPTCHA as a picture to tap. /assist edge to go back."
                if a[0] == "phone" else
                "🧩 CAPTCHA forms are done in Edge on your laptop: press Start in the ConstFix helper.")
    if a and a[0] == "where":
        if len(a) < 2 or a[1] not in core.WHERES:
            return "Usage: /assist where extension|auto|server|pc"
        core.set_where(ctx, a[1])
        return f"🧩 CAPTCHA forms: {_where_words(ctx)}."
    if a and a[0] in ("hand", "byhand"):            # 📮 forms the bot must not send: Ray sends them from his phone
        return hand_list(ctx, notifier=getattr(ctx, "notifier", None))
    if a and a[0] == "max":
        try:
            n = core.set_max(ctx, int(a[1]))
        except (IndexError, ValueError):
            return f"Usage: /assist max 100 (0 to {core.HARD_MAX})."
        return f"🧩 Daily max for CAPTCHA forms: {n}."
    from .remote import worker_status
    on = core.is_on(ctx)
    ready = len(core.candidates(ctx, 30)) if on else 0
    w = worker_status(manager(ctx))
    rates = core.stats_text(ctx)
    try:
        from leadbot.forms import by_hand
        hand = by_hand.summary_line(ctx)
    except Exception:
        hand = None
    return ((hand + "\n" if hand else "") + f"🧩 CAPTCHA help is {'ON' if on else 'off'}. Today: {core.sent_today(ctx)} sent, "
            f"{core.done_today(ctx)}/{core.daily_max(ctx)} used, {ready}{'+' if ready >= 30 else ''} ready.\n"
            f"Where: {_where_words(ctx)} · home worker {'online' if w['online'] else 'offline'}\n"
            + (rates + "\n" if rates else "")
            + "/assist on|off · /assist max 100 · /assist pc (key for the Edge helper) · /assist phone (picture backup)")


def hand_list(ctx, notifier=None, n: int = 5) -> str:
    """📮 The 'send by hand' list: one message per form (firm, link, why, the ready message to copy) with
    ✅ Sent / ✖ Skip buttons. Best firms first, at most today's cap (forms.by_hand_per_day)."""
    from leadbot.forms import by_hand
    t = by_hand.todays(ctx.db.conn, ctx.limits, ctx.now())
    if not t["items"]:
        return ("📮 Nothing to send by hand." if not t["waiting"] else
                f"📮 Today's {t['cap']} are done ({t['waiting']} more tomorrow).")
    if notifier is not None:
        for it in t["items"][:n]:
            text = (f"📮 {it['firm']}\n{it['url']}\nWhy the bot couldn't: {it['why']}"
                    + (f"\nTheir address: {', '.join(it['emails'])}" if it["emails"] else "")
                    + f"\n\nMessage to paste:\n{it['message']}")[:3900]
            _say(notifier, text, {"inline_keyboard": [[{"text": "✅ Sent", "callback_data": f"assist_hand:{it['id']}"},
                                                       {"text": "✖ Skip", "callback_data": f"assist_handx:{it['id']}"}]]})
    return (f"📮 {t['waiting']} form{'s' if t['waiting'] != 1 else ''} to send by hand; today's {len(t['items'])} "
            f"(best firms first, max {t['cap']} a day)" + (f" – first {n} above." if notifier is not None else "."))


def _where_words(ctx) -> str:
    w = core.get_where(ctx)
    if w == "extension":
        return "in Edge on your laptop (ConstFix helper)"
    return "phone pictures, " + {"auto": "auto", "server": "server browser", "pc": "home worker"}[w]


# ---------------------------------------------------------------- prompt (twice a day at most)
def maybe_prompt(ctx, notifier) -> bool:
    from leadbot.forms.submit import _not_now
    if not core.is_on(ctx) or not getattr(notifier, "owner", None) or _not_now(ctx):
        return False
    now, day = ctx.now().strftime("%H:%M"), ctx.now().date().isoformat()
    due = [s for s in PROMPT_SLOTS if now >= s and ctx.db.kv_get(f"assist_prompt:{day}:{s}") != "1"]
    if not due:
        return False
    for s in due:                                     # a missed earlier slot is folded into this one
        ctx.db.kv_set(f"assist_prompt:{day}:{s}", "1")
    items = core.candidates(ctx, 30)
    if not items:
        return False
    n, n_text = len(items), sum(1 for i in items if i["captcha"] == "text")
    if core.get_where(ctx) == "extension":          # Ray 17:01: his own Edge, no picture flow unless he asks
        easy = sum(1 for i in items if i.get("effort") in ("press_send", "tick"))
        notifier.send(f"🧩 {n}{'+' if n >= 30 else ''} CAPTCHA form{'s' if n != 1 else ''} ready"
                      + (f" ({easy} just Send or one tick)" if easy else "")
                      + " – open Edge on your laptop and press Start in the ConstFix helper.", kind="captcha")
        ctx.db.log_event("assist_prompt", source="assist", data={"ready": n, "where": "extension"})
        return True
    text = (f"🧩 {n}{'+' if n >= 30 else ''} CAPTCHA form{'s' if n != 1 else ''} ready, about 30 s each. "
            "You solve the CAPTCHA, I press send."
            + ("" if webapp_url(ctx) else "\nOpen the Dashboard (menu button) → 🧩 CAPTCHA."))
    from leadbot import notify as _notify
    from leadbot.telegram_bot import TelegramNotifier
    if isinstance(notifier, TelegramNotifier) and _notify.app_url(notifier.db):
        notifier.send(text, kind="captcha")           # IMP5: one short line + Open (the CAPTCHA page), Ray's ping choice
    else:
        _say(notifier, text, _open_markup(ctx, n_text))
    ctx.db.log_event("assist_prompt", source="assist", data={"ready": n, "text": n_text})
    return True


# ---------------------------------------------------------------- buttons
def _bg(fn, *a) -> None:
    threading.Thread(target=fn, args=a, name="assist-tg", daemon=True).start()


def _chat_next(ctx, notifier) -> None:
    """Open the next typed-answer CAPTCHA and send its picture."""
    mgr = manager(ctx)
    try:
        items = [i for i in core.candidates(ctx, 15, exclude={s.firm_id for s in mgr.running()})
                 if i["captcha"] == "text"]
        if not items:
            notifier.send("No typed-answer CAPTCHAs right now. Picture ones are in 🧩 Open (Dashboard).")
            return
        s = mgr.open(items[0]["firm_id"], via="telegram")
        st = mgr.wait(s.sid, 110)
        if st["state"] != "ready":
            notifier.send(f"🧩 {st['firm'] or 'That form'}: {st['msg']}")
            if st["state"] not in TERMINAL:
                mgr.action(s.sid, "close")
            return
        if not st["text_field"]:
            mgr.action(s.sid, "close")
            notifier.send(f"{st['firm']}: that one needs taps, not typing. Use 🧩 Open in the Dashboard.")
            return
        ctx.db.kv_set(WAIT_KEY, s.sid)
        _photo(notifier, s.png, f"🧩 {st['firm']}\nReply with the characters you see (or the answer to the sum).",
               [[("🔄 New picture", f"assist_new:{s.sid}"), ("✖ Close", f"assist_x:{s.sid}")]])
    except AssistError as e:
        notifier.send(f"🧩 {e}")
    except Exception as e:
        log.warning("assist chat: %s", type(e).__name__)
        notifier.send("🧩 Something went wrong opening that form. Try again in a minute.")


def _submit(ctx, notifier, sid: str) -> None:
    mgr = manager(ctx)
    try:
        st = mgr.action(sid, "submit", timeout=90)
    except AssistError as e:
        notifier.send(f"🧩 {e}")
        return
    if st["state"] == "ready":                       # the form wasn't complete: nothing was clicked
        ctx.db.kv_set(WAIT_KEY, sid)
        _photo(notifier, mgr.get(sid).png, st["msg"], [[("🔄 New picture", f"assist_new:{sid}"),
                                                         ("✖ Close", f"assist_x:{sid}")]])
        return
    ctx.db.kv_set(WAIT_KEY, None)
    _say(notifier, f"🧩 {st['firm']}: {st['msg']}",
         {"inline_keyboard": [[{"text": "⌨️ Next one", "callback_data": "assist_chat"}]]})


def handle_callback(ctx, notifier, data: str) -> bool:
    """True when the button was an assist one (owner-only: telegram_bot checks the sender first)."""
    if not data.startswith("assist_"):
        return False
    mgr = manager(ctx)
    op, _, sid = data.partition(":")
    if op == "assist_chat":
        _bg(_chat_next, ctx, notifier)
    elif op == "assist_list":
        items = core.candidates(ctx, 30)
        _say(notifier, f"🧩 {len(items)} CAPTCHA form{'s' if len(items) != 1 else ''} ready.",
             _open_markup(ctx, sum(1 for i in items if i["captcha"] == "text")))
    elif op == "assist_ok":
        _bg(_submit, ctx, notifier, sid)
    elif op == "assist_new":
        try:
            st = mgr.action(sid, "refresh")
            ctx.db.kv_set(WAIT_KEY, sid)
            _photo(notifier, mgr.get(sid).png, f"🧩 {st['firm']}: new picture. Reply with what you see.",
                   [[("🔄 New picture", f"assist_new:{sid}"), ("✖ Close", f"assist_x:{sid}")]])
        except AssistError as e:
            notifier.send(f"🧩 {e}")
    elif op in ("assist_hand", "assist_handx"):
        from leadbot.forms import by_hand
        try:
            r = by_hand.mark(ctx, int(sid), op == "assist_hand")
        except ValueError:
            r = {"ok": False, "error": "Bad button."}
        notifier.send("📮 " + ("Marked as sent. Thanks!" if r.get("status") == "done" else
                               "Skipped." if r.get("status") == "dismissed" else
                               f"Already {r['already']}." if r.get("already") else r.get("error", "Done.")))
    elif op == "assist_x":
        try:
            mgr.action(sid, "close")
        except AssistError:
            pass
        if ctx.db.kv_get(WAIT_KEY) == sid:
            ctx.db.kv_set(WAIT_KEY, None)
        notifier.send("🧩 Closed. That form stays for later.")
    return True


def handle_text(ctx, notifier, text: str) -> bool:
    """Ray's reply to a typed CAPTCHA picture. False (not consumed) for commands or when nothing is waiting."""
    sid = ctx.db.kv_get(WAIT_KEY)
    if not sid or not text or text.startswith("/"):
        return False
    mgr = manager(ctx)
    try:
        st = mgr.action(sid, "type", {"text": text})
    except AssistError as e:
        if "isn't open" in str(e) or "closed" in str(e):
            ctx.db.kv_set(WAIT_KEY, None)
            return False
        notifier.send(f"🧩 {e}")
        return True
    _photo(notifier, mgr.get(sid).png, f"🧩 {st['firm']}: is that right? Then tap ✅ Done — submit.",
           [[("✅ Done — submit", f"assist_ok:{sid}")],
            [("🔄 New picture", f"assist_new:{sid}"), ("✖ Close", f"assist_x:{sid}")]])
    return True
