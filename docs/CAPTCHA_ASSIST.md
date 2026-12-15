# CAPTCHA assist (agent 14)

Ray asked for this on 15 Dec:

- *"just show me the captcha, I fill it, then you submit"*
- *"as easy as possible… like 250 a day as well"*
- *"i want everything on web3 bot on telegram"*

The forms lane skips every form with a CAPTCHA. CAPTCHA assist lets Ray clear those forms from the Telegram Mini
App. The form is filled in honestly, exactly like the forms lane does it. Ray solves the CAPTCHA himself. The form's
own send button is then pressed once.

The form can open in one of two browsers. Both use the **same** Mini App screens:

| Where | Browser | Good for |
|---|---|---|
| **Server** | Headless Chromium on the server (data-centre IP) | Typed CAPTCHAs (letters, sums) and tick-box CAPTCHAs that pass |
| **My PC** | Ray's own Edge at home (home IP), through agent 15's home worker | reCAPTCHA / hCaptcha / Turnstile. These are usually one tick on a home connection, but hard puzzles or refusals on a data-centre IP. |

**What never happens:**

- The bot (or the worker) never solves, guesses, bypasses or outsources a CAPTCHA.
- It never calls a solving service.
- One CAPTCHA can't "solve all": a token belongs to one site, works once and expires, and reusing one would be a
  bypass.
- Only Ray's own taps and typing ever touch a CAPTCHA.

## How it works for Ray

1. Send `/assist on` to the bot.
2. Up to twice a day, inside the send window, the bot sends one message when CAPTCHA forms are ready, for example
   "🧩 7 CAPTCHA forms ready, about 30 s each". Tap **🧩 Open**.
3. In the Mini App, **Where to run** is *Auto* by default: My PC while the home worker is online, otherwise Server.
   You can pin it to Server or My PC.
4. Tap **Solve** on a firm. A picture of only the CAPTCHA appears; the rest of the form is already filled in.
   - Tap the picture where you'd tap the real CAPTCHA.
   - Or type the letters or the answer to the sum.
5. Tap **✅ Done — submit**. The form's send button is pressed once, and you see "Sent", "Probably sent" or
   "Not sent".

**How well it works (14 days)** shows, per place and per kind of CAPTCHA, how many of the forms you worked on were
sent. That tells you which place works better for which kind.

**💻 My PC → Connect a PC** shows a key once. Paste it into the home worker. Only a fingerprint is kept.
"Disconnect all" removes every key.

**Typed CAPTCHAs in the chat:** use **⌨️ Type the text ones here**. The bot sends the picture, you reply with what
you see, and you tap ✅ Done — submit.

A form you close, or leave for 5 minutes, stays for later. Assisted forms have **their own daily limit**: 100 by
default, up to 250 with `/assist max 250`, on top of the bot's own 250 forms. Each one counts as a normal form send,
so the firm joins the 2-week rotation. The 18:00 report shows how many you helped with.

**Telegram commands:**

- `/assist` shows the status, today's numbers and the pass rates.
- `/assist on` / `/assist off` turns it on or off (off is the default).
- `/assist max 100` sets the daily limit (0–250).
- `/assist where auto|server|pc` chooses where forms open.
- `/assist pc` creates a home-worker key (shown once). `/assist pc off` removes all keys.

## Design

### Queue and safety (`leadbot/assist/core.py`)

A firm is offered only if **all** of the following hold:

- Assist is on (kv `assist_on`, off by default).
- Today's room is left: kv `assist_daily_max`, default **100**, ceiling **250**. This is **counted separately**: with
  `forms_cap_assist.patch`, the forms lane's `done_today` ignores rows with variant `assist`.
- The firm's status is verified or contacted, it is a corporate subscriber, and it has a form URL.
- Its channel is `form`, or `assist` (set by the checker hook).
- Its form notes say `captcha`.
- `form_ok_but_captcha(notes)`: the same rules as `usable_form`, except for the CAPTCHA. That means no "no sales"
  notice, no residents' or careers form, nothing required that we can't fill honestly, and no multi-step form. A
  privacy tick is allowed only when Ray allows ticking.
- `next_form_kind()` gives `first` or `rotation`.
- **`send_gate(…, assist=True)` clears it.** That covers corporate only, suppression and DNC, Ray's 30-day rule,
  the 2-week rotation, never after a reply, forms paused, and the live Gmail check of sales@.
- It wasn't sent, failed or skipped today, and it isn't open in another session.

The gate runs:

- for lists, at most once per firm per day;
- **fresh** when a form is opened;
- **fresh again right before "Done"** is acted on, whichever browser is used.

**Fail closed:** without the gate hook, the queue is empty and nothing opens.

The message comes from the forms lane's `write_message` plus `check_form_message`. The row has variant `assist`, and
today's unsent assist draft for a firm is reused.

### Engine: one session model, two drivers (`leadbot/assist/session.py`, `remote.py`)

A **session** is driven by Ray's actions and produces **frames** and a **result**:

- Actions:
  - `tap(x, y)`: fractions 0–1 of the last frame, plus that frame's number;
  - `type(text)`: 1–64 printable characters;
  - `key(Backspace)`;
  - `refresh`;
  - `submit` (Done);
  - `close` (skip).
- Frames: a cropped CAPTCHA PNG.
- Result: `sent` / `sent_unconfirmed` / `failed`, or the session closed without a send.

`Manager.open(firm, where)` picks the driver. The Mini App, the API and Telegram see the same `public()` state:
`starting → loading → ready → submitting → done | failed | closed`.

**Rules the server enforces for both drivers:**

- A tap outside 0–1, or on an older frame, is refused.
- Text is one line of at most 64 printable characters. Enter is never allowed (it could send the form).
- Done:
  1. `_not_now` (send window, bank holidays, pause) and a fresh `send_gate`.
  2. The message is written down as `sending` **before** the click.
  3. The result is recorded exactly like a lane send: message `sent` with `sent_at` (or `failed`, which is not a
     contact), firm `contacted`, the 2-week rotation, the `form_sent` / `form_sent_unconfirmed` / `form_failed`
     event (source `assist`, `where`), and an after-screenshot.
  4. Done works only once.
- In dry run, nothing is ever submitted.
- 5 minutes without an action closes the session. The message becomes `blocked`, and the firm stays for later.
- Inputs are logged as `assist_input` events: the operation, the tap fractions and the typed length (never the
  text).
- Every session ends with an `assist_closed` event recording where, the CAPTCHA kind, whether it was opened, and
  the outcome. The pass rates come from these events.

**Driver (a) Server (`ServerSession`):**

- Own thread and own Chromium, at most 2 at a time.
- Fresh context: no cookies or storage kept, service workers blocked, downloads refused, new tabs closed.
- The form is filled with the forms lane's own code: `inspect_page`, the identity with the `never_use` check,
  `_fit_fields`, `dismiss_consent` (reject only), and `_fill` (privacy-only ticks, honeypots and hidden fields
  untouched, the CAPTCHA box never filled by the bot).
- The frame is a clip of only the CAPTCHA area: widget boxes, CAPTCHA iframes including challenge pop-ups, and the
  maths or "type the letters" box with its question.
- Before every click, the bot checks what is under the point. It refuses the send button, links, tick boxes that
  aren't the CAPTCHA's own, and dropdowns.
- Navigation to another website is answered with a 204 until the submit click.
- The submit is the forms lane's `_submit` (judging included).

**Driver (b) My PC (`RemoteSession`):** the same session, but the browser is agent 15's home worker on Ray's PC. It
connects out over HTTPS long-poll (see the protocol below):

- The server prepares the job (gate, message, identity, rules). The worker fills the form and sends frames, and
  only presses send after a `done` action.
- The server tracks what it delivered:
  - if `done` never reaches the PC within 45 s, nothing was clicked, so the message goes back and the session ends;
  - if the PC took `done` but doesn't answer within 150 s, it is recorded as probably sent (no double sends);
  - if the PC reports a send without Done, the truth is recorded and an `assist_worker_error` event is logged.

### Remote view (`leadbot/webapp/assist_view.py` + `leadbot/assist/server.py`)

- The Mini App page `/assist` (plus `/assist.js`) holds no data.
- The dashboard proxies `/api/assist/*` to `http://leadbot:8091/assist/*` on the compose network. That port is not
  published.
- The leadbot side always checks an internal token, `HMAC(bot token, "constfix-assist-internal")`, plus one of:
  - **Mini App calls:** the dashboard checks the owner's Telegram initData first, and the bot checks it again.
  - **Home worker calls:** the device key (`X-Assist-Key`). Only its SHA-256 is stored (kv `assist_device_keys`).
- Failure limiters are per client, so Ray's valid requests are never blocked.
- Mini App actions are limited to 40 a minute per session. The worker is limited to 120 polls and frames a minute
  and 30 results a minute per device.
- Bodies are limited to 2 KB, or 2.2 MB for a frame or result.

## Home worker protocol

This is the contract between this server and agent 15's worker (`/home/claude/agent15/docs/HOME_WORKER.md` follows
it). All calls are `POST`, with a JSON body and JSON answers, to `https://<dashboard host>/api/assist/worker/<op>`,
with the header `X-Assist-Key: cfx_<8 hex>_<secret>`. Ray creates the key with "Connect a PC" in the Mini App or with
`/assist pc`.

The answers:

| Answer | Meaning | What the worker does |
|---|---|---|
| 200 | OK | Carry on |
| 403 | Bad or removed key | Stop and ask Ray for a new key |
| 400 | Malformed request (for example an unknown `status`) | Fall back (agent 15's worker uses `closed`) |
| 409 | Refused, with `{"error": "..."}` (not your job, job closed, bad picture, already recorded) | Drop the job |
| 413 | Body too big | Send a smaller picture |
| 429 | Slow down | Wait, then retry |
| 503 | Bot down | Retry with back-off |

The worker should call from a normal HTTPS client. No CORS headers are sent.

### 1. `poll`: get work (long-poll)

The worker calls this in a loop.

```json
→ {"wait": 20, "worker": {"name": "Ray-PC", "version": "1.0"}, "jobs": ["<open job ids>"], "free": 2}
← {"job": null | JOB, "actions": [ACTION, ...], "server_time": 1765800000}
```

- `wait` is 0–20 s. The answer comes as soon as something is waiting, otherwise after `wait`.
- Polling keeps the worker **online**. It counts as online for 45 s after the last poll; Auto uses My PC while it
  is online.
- A device gets one job at a time. A new job is offered only when its previous one has finished. `jobs` and
  `free` are accepted; jobs filled in advance are a possible later addition.

JOB fields:

| Field | Contents |
|---|---|
| `id` | The job id: send it back in `frame` and `result` |
| `firm_id`, `firm` | The firm's id and name |
| `form_url` | The form to open |
| `allowed_hosts` | Hosts the window may be on until Done |
| `kind` | `first` or `rotation` |
| `captcha_kind` | `reCAPTCHA`, `hCaptcha`, `Cloudflare check`, `Friendly Captcha`, `text` or `other` |
| `subject` | The subject line |
| `message` | The exact text for the message box |
| `message_fits` | `{"2000": "...", "1000": "...", "500": "...", "300": "...", "200": "..."}`: the message shortened honestly for boxes with that `maxlength`. Use the largest key that is ≤ the box's limit. |
| `identity` | `name`, `first_name`, `last_name`, `company`, `email`, `phone`, `phone_digits`, `website`, `job_title`: exactly as the forms lane uses them (from `limits.yaml` identity) |
| `privacy_tick_allowed` | Bool |
| `field_notes` | The checker's field list `[{label, type, role, required}]` |
| `tickbox_label` | The privacy tick box's label |
| `captcha_signals` | Up to 6 signals |
| `rules` | The plain-English rules below (show or log them) |
| `dry_run` | Bool |
| `limits` | `{"max_frame_bytes": 1500000, "idle_s": 300}` |

ACTION fields: `{"job": id, "n": 1, "op": ..., ...}`. The number `n` goes up with every action. The operations:

| `op` | Extra fields | What the worker does |
|---|---|---|
| `tap` | `x`, `y` (0–1 fractions of frame number `frame`) | Map into the crop you sent as that frame. If `frame` isn't your latest frame, ignore it and send a fresh frame. |
| `type` | `text` | Type into the CAPTCHA's own answer box, or the CAPTCHA widget Ray tapped into. Nothing else. |
| `key` | `key` (always `Backspace`) | Press it |
| `refresh` | — | Send a fresh frame |
| `done` | — | Press the form's **own** send button **once**, judge the result, then call `result`. Sent only after the server's gate and only outside dry run. |
| `close` | — | Ray closed it, it timed out, or it was a dry run: close the window without sending. No `result` is needed. |

After every `tap`, `type`, `key` and `refresh`, send a `frame`.

### 2. `frame`: send what Ray should see

```json
→ {"job": "<id>", "png": "<base64 PNG>", "ack": 3, "text_field": true, "note": "optional short text for Ray"}
← {"ok": true, "seq": 4}
```

- `png` is the **cropped CAPTCHA area only**: at most 1.5 MB, up to 4000×8000 px. The first frame turns the job
  `ready` on Ray's screen.
- `seq` is this frame's number. Taps refer to it as `frame`.
- `ack` is the last action number you carried out.
- `text_field` is true if the CAPTCHA has a box to type into.
- Optional extras: `rect` is ignored. From `state`, only `solved` (a bool) is used: when it is false, the Mini App
  shows "Your PC says the CAPTCHA isn't solved yet" under Done.

### 3. `result`: how it ended

```json
→ {"job": "<id>", "status": "sent|unconfirmed|failed|skipped|closed|no_captcha",
   "detail": "≤200 chars", "proof_text": "≤500 chars, e.g. the thank-you text", "screenshot": "<base64 PNG ≤1.5 MB>"}
← {"ok": true, "state": "done|failed|closed"}
```

| `status` | When | What the server records |
|---|---|---|
| `sent` / `unconfirmed` / `failed` | Only after a `done` action | Like a forms-lane send. `unconfirmed` means the form cleared but no thank-you or error appeared. `failed` means an error or validation message showed. |
| `skipped` | The form couldn't be done: no form, site blocked, a required field we can't fill honestly, multi-step… | Not offered again today |
| `no_captcha` | The form has no CAPTCHA any more | Nothing is sent; the forms lane picks it up |
| `closed` | The worker gave up without sending | The session closes |
| `not_solved` | **Not final.** The PC refused a `done` because the CAPTCHA isn't solved, so nothing was clicked | The message goes back from `sending`, the session returns to `ready` with the detail for Ray, and he can tap Done again. A send without Done is never possible. |

The optional `screenshot` is the after-picture of the form page. It is stored under
`<data>/screenshots/forms/<day>/` and shown as proof. A second `result` for a job gets 409.

### Worker rules (also in `JOB.rules`)

- Open `form_url` in a fresh window. Stay on `allowed_hosts` until Done; never follow links off the site.
- Fill only what the job describes:
  - the identity values exactly as given;
  - the message (or `message_fits[N]`) and the subject;
  - an enquiry-type choice of General / Other / Enquiry.
- Never:
  - fill hidden fields or honeypots;
  - tick marketing or newsletter boxes;
  - type passwords, bank details, VAT or UTR numbers.
- A required privacy box may be ticked only when `privacy_tick_allowed` is true.
- **Never solve, guess or bypass the CAPTCHA, and never call a solving service.** Only Ray's taps and typing touch
  it.
- Send only crops of the CAPTCHA area as frames, plus one after-picture of the form page with the result.
- Never pass a tap to the form's send button, a link, a tick box that isn't the CAPTCHA's own, or a dropdown.
- Press the form's own send button exactly once, and only after `done`.

## Hooks for files other agents own

1. **`leadbot/checker/gate.py`:** `git apply docs/patches/gate_assist.patch`. It adds the keyword `assist=False`.
   With `assist=True`, the only changes are:
   - a CAPTCHA is allowed;
   - the form must pass `form_ok_but_captcha`;
   - a firm whose channel is `form` or `assist` is accepted.

   Everything else is unchanged (proven on a patched copy in `tests/test_assist_patch.py`).
2. **`leadbot/checker/check.py`:** `git apply docs/patches/check_assist.patch`. While assist is on, a firm whose
   only general form has a CAPTCHA, and that has no sendable email, gets channel `assist` instead of a rejection.
   `/assist on` also puts firms already rejected for that reason back to `found` (status change only).
3. **`leadbot/forms/submit.py`:** `git apply docs/patches/forms_cap_assist.patch`. `done_today()` stops counting
   variant `assist` rows, so the two caps are separate (Ray 15:35).
4. **`leadbot/main.py`**, in `run()`, right after `TelegramBot(ctx, notifier).start_thread()`:
   ```python
           from .assist.server import start_server as start_assist_api
           start_assist_api(ctx)
   ```
5. **`leadbot/telegram_bot.py`:**
   - `handle_update`, just before the final `self.handle_command(text)`:
     ```python
             from .assist.telegram import handle_text as assist_text
             if assist_text(self.ctx, self.n, text):
                 return
     ```
   - `handle_command`, a new branch before the final `else:`:
     ```python
             elif cmd == "/assist":
                 from .assist.telegram import command as assist_command
                 reply = assist_command(ctx, arg)
     ```
   - `handle_callback`, first lines:
     ```python
             from .assist.telegram import handle_callback as assist_cb
             if assist_cb(ctx, self.n, data):
                 return
     ```
   - `tick()`, after the `_pulse()` try block:
     ```python
             try:
                 from .assist.telegram import maybe_prompt as assist_prompt
                 assist_prompt(self.ctx, self.n)
             except Exception:
                 log.exception("assist prompt failed")
     ```
   - `HELP`, under Controls: `/assist on|off|max 100|where auto|pc - CAPTCHA forms: you solve, I press send`
6. **`leadbot/webapp/server.py`:**
   - Change the import to `from . import assist_view, auth, cards, data, live`.
   - Add these first lines of `do_GET` **and** of `do_POST`:
     ```python
                 if assist_view.handle(self, cfg):
                     return None
     ```
7. **`leadbot/report.py`**, in `daily_report()` after the forms lines:
   ```python
       from .assist.core import is_on as assist_on, report_line as assist_line, sent_today as assist_sent
       if assist_on(ctx) or assist_sent(ctx):
           lines.append(assist_line(ctx))
   ```

No compose change is needed:

- The webapp reaches `leadbot:8091` on the default compose network (override with `ASSIST_URL`).
- Inside Docker the API binds to `0.0.0.0:8091`, with no published port. Override with `ASSIST_BIND`.
- The leadbot container reads `WEBAPP_URL` from `.env` for the 🧩 Open button.
- The home worker reaches the API through the dashboard's public HTTPS address (Caddy).

## Tests

- **`tests/test_assist.py`** uses local pages only: a text CAPTCHA, a maths question, and a fake tick-box widget that
  also tries to leave the site. The test plays Ray's part, and agent 15's worker is faked through the real API.
  - Queue and safety: the queue rules, fail closed, the separate cap.
  - Server driver: fill and submit end to end, browser validation, then a wrong answer, then no second click.
  - Tap and type guards: out-of-range and stale taps, the link and tick-box guards, the navigation block, and Enter
    refused.
  - Limits: the 5-minute timeout, the session limit, dry run, the send window and pause.
  - The Telegram typed flow, the Mini App in a real browser, and owner-only access on both HTTP layers.
  - Device keys: hashed and revocable.
  - The whole home-worker protocol: job contents, frames, taps, Done, the result and screenshot, Done never
    delivered, no answer after Done, sent without Done, no_captcha, close, dry run, long-poll, and HTTP limits.
  - Per-kind pass rates.
- **Integration test:** agent 15's real `homeworker/worker.py` against this real server, through the dashboard
  proxy, on a local text CAPTCHA. The PC fills the form, Ray types the answer, then Done gives exactly one POST,
  recorded as sent with `where` = pc.
- **`tests/test_assist_patch.py`** checks, on a patched copy:
  - all three patches apply;
  - the real `send_gate` clears a CAPTCHA form only with `assist=True` and still blocks suppression, PECR,
    "no sales", the 30-day rule and forms paused;
  - the forms lane's cap no longer counts assisted sends.
