# CAPTCHA assist (agent 14)

Ray asked for this on 15 Dec:

- *"just show me the captcha, I fill it, then you submit"*
- *"as easy as possible… like 250 a day as well"*
- *"i want everything on web3 bot on telegram"*

He tried the phone picture flow live at 16:56 and said: *"captchas dont work at all and even if they do need to
waste like 5 minutes on each"*.

The forms lane skips every form with a CAPTCHA. CAPTCHA assist lets Ray clear those forms himself. The form is filled
in honestly, exactly like the forms lane does it. Ray does the CAPTCHA, and the form is sent once.

**Since 17:01, the main way is Ray's own Edge on his laptop, with agent 15's "ConstFix helper" extension.** It runs
on his home connection and Google sign-in, so most CAPTCHAs are "just press Send" or one tick, and the extension asks
for the easiest first. The server side is the **Edge extension API** below.

The phone picture flow is now only a backup. It is off unless Ray sends `/assist phone`, and it has two drivers with
the same Mini App screens:

| Where | Browser | Good for |
|---|---|---|
| **Edge** (default) | Ray's Edge + the ConstFix helper extension | Everything, easiest first |
| **Server** (backup) | Headless Chromium on the server (data-centre IP) | Typed CAPTCHAs (letters, sums) and tick boxes that pass |
| **My PC** (backup) | Ray's PC through agent 15's home worker | Picture flow on a home connection |

**What never happens:**

- No one but Ray ever solves, guesses or bypasses a CAPTCHA.
- No solving service is ever used.
- One CAPTCHA can't "solve all": a token belongs to one site, works once and expires, and reusing one would be a
  bypass.

## How it works for Ray

1. Send `/assist on` to the bot. Then send `/assist pc` to get a key, and paste it into the ConstFix helper in Edge
   once. The key is shown only that once; the bot keeps just a fingerprint.
2. Up to twice a day, inside the send window, the bot says: "🧩 N CAPTCHA forms ready – open Edge on your laptop and
   press Start in the ConstFix helper."
3. In Edge, press **Start**. The helper:
   - asks for up to 3 forms, easiest first ("just press Send", then "one tick", then "type the answer");
   - opens and fills each one;
   - you do the CAPTCHA and press Send;
   - it tells the bot what happened, with a screenshot.

   Each form is reserved for you for 10 minutes, so nothing else touches it.
4. Every send counts as a normal form send, so the firm joins the 2-week rotation, and it shows in the 18:00 report.

Assisted forms have **their own daily limit**: 100 by default, up to 250 with `/assist max 250`, on top of the bot's
own 250 forms.

**Telegram commands:**

- `/assist` shows the status, today's numbers and how well each kind of CAPTCHA works.
- `/assist on` / `/assist off` turns it on or off (off is the default).
- `/assist max 100` sets the daily limit (0–250).
- `/assist pc` creates a new key for the Edge helper (shown once). `/assist pc off` removes all keys.
- `/assist phone` turns on the phone picture backup (Open → tap the CAPTCHA picture). `/assist edge` goes back to
  Edge.

**Phone backup:** in the Mini App, "Where to run" is set to Auto, Server or My PC; "Edge" is the default. Tap
**Solve**, then tap or type on the picture of the CAPTCHA, then tap ✅ Done — submit. A form whose CAPTCHA only shows
up when sending is now skipped at once, with the reason "do this one in Edge".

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
- It wasn't sent, failed or skipped today, and nobody holds its claim lock (an Edge job or an open phone session,
  10 minutes; kv `assist_claim:<firm>`).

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

## Edge extension API

This is the contract for agent 15's ConstFix helper in Ray's Edge (`/home/claude/agent15/extension`).

**Address:** `https://<dashboard host>/api/assist/ext/<op>`. Today that is
`https://srv2272028.hstgr.cloud/api/assist/ext/<op>`. Caddy proxies every path to the dashboard, which forwards
`/api/assist/ext/*` to the bot's assist API.

**Auth:** the header `X-Assist-Key: cfx_<8 hex>_<secret>`. Ray creates the key with `/assist pc` or "Connect a PC" in
the Mini App; only its SHA-256 is stored. Telegram initData is **not** accepted here.

**Where to call from:** the extension's background service worker, or its own pages, with `host_permissions` for the
dashboard host. No CORS headers are sent, so content scripts must not call the API directly.

**Rate limits:**

| Call | Per minute, per key |
|---|---|
| `next`, `release` | 30 |
| `result`, `skip`, `summary`, `sending` | 60 |

**Answers:**

| Answer | Meaning | What the extension does |
|---|---|---|
| 200 | OK | Carry on |
| 400 | Bad request (unknown `status`, bad `n`, bad screenshot) | Fix the request |
| 403 | Bad or removed key | Ask Ray for a new key (`/assist pc`) |
| 409 | `{"error": ...}`: unknown job, not your job, or already recorded | Drop the job |
| 413 | Too big | Send a smaller screenshot |
| 429 | Slow down | Wait, then retry |
| 503 | Bot unreachable | Retry with back-off |

### `GET /api/assist/ext/summary`

```json
← {"on": true, "where": "extension", "dry_run": false, "not_now": null | "outside send window" | "paused" | ...,
   "today": {"sent": 12, "failed": 1, "used": 13, "max": 100, "left": 87},
   "mine": 2,
   "ready": {"total": 140, "by_effort": [{"effort": "press_send", "label": "just press Send", "n": 30},
                                         {"effort": "tick", "label": "one tick (sometimes a picture puzzle)", "n": 90},
                                         {"effort": "type", "label": "type the letters or the answer", "n": 15},
                                         {"effort": "unknown", "label": "a CAPTCHA we can't name", "n": 5}]}}
```

- `mine` is the number of jobs this key holds now.
- `ready` is a quick count from cheap checks. The full send gate runs when a job is handed out.
- Efforts come from agent 5's `leadbot.forms.captcha` (`notes_kind`, `EFFORT_LABEL`).

### `POST /api/assist/ext/next`

```json
→ {"n": 3, "open": ["<job ids the extension has open>"]}      (n 1–3; open optional, up to 20 ids)
← {"jobs": [JOB, ...], "left_today": 85, "note": "only when no jobs: why (off / not now / nothing ready / limit)"}
```

- **`open`** (QA bug B1): those jobs are left out of the reply and their locks are renewed. The reply holds only
  jobs the extension doesn't have yet, filled up to `n` with new ones. Zero jobs (or a `note`) means nothing new is
  ready right now.

How jobs are chosen:

- This key's unfinished jobs come first, re-claimed for another 10 minutes. After a browser restart you get the same
  job ids.
- New jobs come in **easiest-first** order (`easiest_first`: just press Send, one tick, type, unknown), and by score
  within the same effort.
- Each new job has passed a **fresh** `send_gate(assist=True)`: corporate only, suppression and DNC, Ray's 30 days,
  the 2-week rotation, never after a reply, forms paused, and the Gmail check.
- Each job then gets a **10-minute claim lock** (kv `assist_claim:<firm>`). While it holds, no other key, no phone
  session and no lane works on that firm, and the forms lane leaves it alone today.
- The daily limit counts live claims.
- Nothing is handed out outside the send window, on bank holidays, while paused, or while assist is off.

JOB fields:

| Field | Contents |
|---|---|
| `job` | The job id: send it back in `result` / `skip` |
| `firm_id`, `firm` | The firm's id and name |
| `form_url` | The form to open |
| `allowed_hosts` | Hosts the tab may be on |
| `kind` | `first` or `rotation` |
| `captcha` | `{"type": "recaptcha_v2_checkbox", "label": "reCAPTCHA tick box", "effort": "tick", "effort_label": "one tick (sometimes a picture puzzle)"}` |
| `subject` | The subject line |
| `message` | The exact text for the message box |
| `message_fits` | `{"2000": "...", "1000": ..., "500": ..., "300": ..., "200": ...}`: the message shortened honestly. Use the largest key ≤ the box's `maxlength`. |
| `identity` | `name`, `first_name`, `last_name`, `company`, `email`, `phone`, `phone_digits`, `website`, `job_title`: exactly as the forms lane uses them |
| `privacy_tick_allowed` | Bool |
| `field_notes` | `[{label, type, role, required}]` from the checker |
| `tickbox_label` | The privacy tick box's label |
| `claim_until` | Unix time when the lock ends |
| `dry_run` | Bool: when true, fill the form but **never** send it, then report `skipped` with detail `dry run` |
| `rules` | The rules below, in words |

### `POST /api/assist/ext/result`

```json
→ {"job": "<id>", "status": "sent|unconfirmed|failed|skipped|not_solved|no_captcha",
   "detail": "≤200", "proof_text": "the site's own words ≤500", "level": "server|page",
   "screenshot": "<base64 JPEG ≤800 KB, the result area after Send>", "permanent": false}
← {"ok": true, "recorded": "sent", "today": {...}}
```

| `status` | When | What the server records |
|---|---|---|
| `sent` | The site confirmed it | Recorded exactly like a forms-lane send: message (variant `assist`, channel form) `sent` with `sent_at`, firm `contacted`, the 2-week rotation, `proof_level` = `level` (`server` for e.g. Contact Form 7's own event, `page` for thank-you text or a redirect; default `page`), `proof_text` (first 140 characters), screenshot saved under `<data>/screenshots/forms/<day>/<firm>-<domain>-ext-after.jpg`, and the `form_sent` event (source `assist`, where `extension`) |
| `unconfirmed` | The form cleared or left the page with no thank-you and no error | Probably sent: `sent` + `sent_unconfirmed`, `proof_level` `unconfirmed` |
| `failed` | An error or validation message showed after Send | `failed`, no `sent_at`, so it is not a contact |
| `skipped` | Not usable, or Ray skipped it | Nothing sent. Not offered again today, or for 14 days with `"permanent": true` |
| `not_solved` | Ray couldn't get through the CAPTCHA | Nothing sent. Not offered again today |
| `no_captcha` | The form has no CAPTCHA now | Nothing sent; the bot's forms lane will send it |

Every result releases the lock, and a second result for the same job gets 409. Results also feed the "how well it
works" numbers (where = extension, per CAPTCHA type).

### `POST /api/assist/ext/sending`: the last-moment check, right before clicking Send (QA bug B2)

```json
→ {"job": "<id>"}                     or  {"job": "<id>", "by_ray": true}
← {"ok": true}                        or  {"ok": false, "reason": "they replied before: never cold-message"}
```

- The server runs `_not_now` and the **send gate again**, and checks that nobody else holds the firm's lock.
- `ok: true`: the message is written down as `sending` before the click, and the lock is renewed. If the result
  never arrives, the forms lane's `recover_unfinished` counts it as probably sent after 10 minutes, so it is never
  sent twice.
- `ok: false`: **do not click.** The server has already ended the job: message closed, lock released, not offered
  again for a day if the gate said no. Don't report it.
- `by_ray: true` means Ray already pressed the site's own button. The form has gone, so the server only writes
  down `sending`.
- In dry run the answer is always `ok: false`.
- A 404 here would mean an old server. Since this version it never returns 404, so don't treat 404 as "OK".

### `POST /api/assist/ext/release`: Stop

```json
→ {"jobs": ["<id>", ...]}             (up to 20)
← {"ok": true, "released": 2}
```

Unfinished jobs of this key go straight back to the queue. They are not marked tried, and their message drafts are
reused. A job already marked `sending` is never released (it may have gone). A late `result` for a released job is
still recorded.

### `POST /api/assist/ext/skip`

```json
→ {"job": "<id>", "reason": "≤200", "permanent": false}
```

The same as a `result` with status `skipped`.

### Extension rules (also in `JOB.rules`)

- Fill only what the job describes:
  - the identity values exactly as given;
  - the message (or `message_fits[N]`) and the subject;
  - an enquiry-type choice of General / Other / Enquiry.
- Never:
  - fill hidden fields or honeypots;
  - tick marketing or newsletter boxes;
  - type passwords, bank details, VAT or UTR numbers.
- A required privacy box may be ticked only when `privacy_tick_allowed` is true.
- **Never solve, guess or bypass the CAPTCHA, and never use a solving service.** Ray does it himself.
- The form is sent once, by Ray pressing its Send button, or by the helper right after Ray says so.
- When `dry_run` is true, fill the form but never send it.
- Report each job within `claim_until`. Calling `next` again keeps your unfinished jobs.

## Home worker protocol

This protocol is now a backup. It is used only in "My PC" phone mode. This is the contract between this server and agent 15's worker (`/home/claude/agent15/docs/HOME_WORKER.md` follows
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

All of these are already applied on master since `901837f`. They are kept here for reference.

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
- **Edge extension API tests:**
  - jobs come easiest first, each after a fresh gate, under the claim lock (no double work with a phone session or
    another key), and the same jobs come back after a restart;
  - the daily limit, the send window and dry run are respected;
  - results are recorded like a lane send (`proof_level` / `proof_text`, JPEG screenshot, rotation), and the lock
    is released;
  - `not_solved`, skip (and permanent skip), a second result, another key's job, a bad status and a bad
    screenshot are all handled;
  - the public path through the dashboard proxy accepts only device keys.
- **`tests/test_assist_patch.py`** checks, on a patched copy:
  - all three patches apply;
  - the real `send_gate` clears a CAPTCHA form only with `assist=True` and still blocks suppression, PECR,
    "no sales", the 30-day rule and forms paused;
  - the forms lane's cap no longer counts assisted sends.
