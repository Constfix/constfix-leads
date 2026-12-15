# Home browser worker (agent 15)

> **Backup only since 17:01 on 15 Dec.** Ray does CAPTCHA forms in his own Edge with the **ConstFix form helper**
> extension (`extension/`, contract in `extension/API.md`). This Python worker and the picture relay remain only for
> agent 14's "My PC" phone mode. Both share the bot's form rules: `extension/formrules.js` and
> `homeworker/formrules.js` are the same file, and a test checks that.

Ray's only screen is the Telegram Mini App. The CAPTCHA forms open in a real Edge window on Ray's own Windows PC:
home connection, its own profile folder, a visible window, no stealth or fingerprint tricks. The PC connects **out**
to the bot over HTTPS and opens no port.

| File | What it is |
|---|---|
| `homeworker/worker.py` | the worker (Python 3.9+, Playwright, stdlib HTTP) |
| `homeworker/formrules.js` | the bot's own form rules, ported from `leadbot/forms/inspect.py` and `browser.py`, plus the page helper `CFH` |
| `homeworker/ConstFix-Form-Worker.bat` | first run makes `.venv` and installs Playwright; then it starts the worker |
| `homeworker/README-RAY.md` | 5 plain steps for Ray |
| `tests/test_home_worker.py` + `tests/fixtures/homeworker/` | tests |

The worker speaks **agent 14's wire protocol**: `leadbot/assist/remote.py` behind `leadbot/webapp/assist_view.py`.
Both sides are summarised below, so this file is the contract.

## Hard rules (enforced on the PC)

**CAPTCHA**
- The worker never touches a CAPTCHA by itself. The only CAPTCHA input is Ray's:
  - `tap`: one mouse click where Ray tapped the picture;
  - `type`: Ray's text, into the CAPTCHA's own answer box;
  - `key`: Backspace, only when the CAPTCHA box or frame has the cursor.
- No solving service. An answer is never reused.
- **Tap guard.** Before a click, `CFH.tapTarget(x, y)` checks what is under the point. Links, the send button,
  dropdowns, non-CAPTCHA tick boxes and our own filled-in boxes are never clicked. Ray gets a note in the picture
  instead ("that spot is a link - nothing was clicked").
- **Stay on site.** If a click leaves `allowed_hosts`, the page goes back and Ray gets a note. A form page that
  redirects to another site is skipped.

**Sending**
- **Nothing is sent without Ray's `done`.** Done sends only when one of these holds:
  - the site's own CAPTCHA has written its answer into its response field (`g-recaptcha-response`,
    `h-captcha-response`, `cf-turnstile-response`, `frc-captcha-solution`, `mtcaptcha-verifiedtoken`);
  - Ray has typed into every CAPTCHA answer box;
  - the CAPTCHA is invisible (`recaptcha_invisible`).

  Otherwise the worker sends nothing and reports `not_solved`. If the server doesn't accept that status, it reports
  `closed` with the detail "not sent: Done was tapped before the CAPTCHA was solved".
- **One click per job, ever.** The job id goes into `%LOCALAPPDATA%\ConstFixFormWorker\submitted.json` *before* the
  click. A second `done`, a re-delivered action, or the same job offered again after a restart never clicks
  twice: the worker reports `unconfirmed` ("send was already clicked on this PC earlier").
- A form with no CAPTCHA at all is handed back as `no_captcha`. The forms lane sends those.

**Filling (the bot's rules)**
- Honeypots are never filled: hidden, off-screen, `tabindex=-1`, `aria-hidden`, honeypot classes, "leave blank".
- Marketing, newsletter and third-party boxes are never ticked. A required privacy box is ticked only with
  `privacy_tick_allowed`.
- "I am / enquiry type": general, contractor, supplier, other or "something else". Never resident, tenant,
  managing agent, buyer or seller.
- Skipped without sending, as `skipped` with a reason:
  - residents' repair forms, careers forms, "no sales" sites;
  - multi-step forms, forms inside a frame;
  - forms with a required field we can't fill honestly;
  - forms whose message box is too small for every version in `message_fits`.

**Privacy**
- The key is pasted once without echo into `device.key` and sent only as `X-Assist-Key`.
- `worker.log` holds no key, message text or form values. Test: `test_bad_key_is_refused_and_never_logged`.

## Wire protocol

All requests are `POST https://srv2272028.hstgr.cloud/api/assist/worker/<op>` with a JSON body and the header
`X-Assist-Key: <device key>`. The dashboard proxy adds its internal token, and the bot checks both
(`server._device`).
- **403 / 429:** the key is wrong or the limit was hit. The worker backs off (2 s doubling to 60 s). On 401/403 it
  tells Ray to make a new key.
- **Network error:** the same back-off.

### `poll`
Request: `{"worker": {"name": "<PC name>", "version": "1.0"}, "wait": 0..20, "jobs": ["<open job ids>"], "free": n}`

Reply: `{"job": {...} | null, "actions": [{"job": "<id>", "n": <per-job number>, "op": "...", ...}], "server_time": t}`

- `wait` is 20 s when idle and 0 while a result is being checked.
- The worker also accepts `"jobs": [...]` (several at once), so it can keep up to 3 tabs: the form Ray is on plus
  2 filled in advance. Today's server hands out one job at a time; offering 2 more ahead would save Ray waiting
  time (optional).
- Actions are carried out in `n` order per job. Any `n` the worker has already handled is ignored, so re-delivery is
  safe.

| op | fields | worker does |
|---|---|---|
| `tap` | `x, y, frame` | `x`,`y` are fractions (0–1) of picture number `frame`. An old `frame` gets a fresh picture with the note "that picture was old". Otherwise: restore the picture's scroll position, map to a page point (`map_tap`), apply the tap guard, one mouse click, then a new picture after 0.9 s |
| `type` | `text` (`field` optional) | ≤ 64 printable characters into the CAPTCHA answer box that has the cursor (else box 0). If a CAPTCHA frame has the cursor, it is typed there. Otherwise the note "tap the CAPTCHA's answer box first". Then a new picture |
| `key` | `key: "Backspace"` | only when a CAPTCHA box or frame has the cursor. Then a new picture |
| `refresh` | | new picture: the CAPTCHA area found again and scrolled into view |
| `done` | | the send rules above |
| `close` | | the server ended the job: close the tab, report nothing |
| `skip` | `reason` (optional) | close the tab and report `closed` with the reason |
| `focus` | | bring the tab to the front and send a new picture (optional, for pre-filled tabs) |

The job (from `RemoteSession._prepare`), as the worker uses it:
- `id`, `firm`, `form_url` and `allowed_hosts`;
- `identity`: `{name, first_name, last_name, company, email, phone, website, job_title}`;
- `subject`, `message`, `message_fits {"2000": …, "500": …}`, `privacy_tick_allowed`;
- `dry_run`: the server never sends `done` in a dry run.

### `frame`
```json
{"job": "<id>", "png": "<base64 PNG ≤ 1.5 MB>", "ack": <last n carried out>, "text_field": true|false, "note": "≤120 chars",
 "rect": {"x":268, "y":400, "w":330, "h":230, "sx":0, "sy":1269, "vw":1280, "vh":900, "dpr":1},
 "state": {"kind": "recaptcha|hcaptcha|turnstile|friendly|recaptcha_invisible|other|none",
           "solved": false, "challenge": false, "answer_boxes": 0, "stage": "ready|challenge|waiting"}}
```

- The server replies `{"ok": true, "seq": n}`. The worker stores `seq` as the picture number that taps must name,
  and the server counts pictures the same way.
- The picture is `rect` (viewport CSS px) at `dpr`. It covers the visible CAPTCHA widgets, the image-grid pop-up,
  CAPTCHA answer boxes with labels and pictures, plus 12 px. With no visible puzzle it shows the area around the send
  button.
- The first picture of a job tells the server the form is filled and ready.
- `rect` and `state` are extras the server can ignore. `state.solved` is useful: the Mini App could grey out Done
  until it is true.

### `result`
```json
{"job": "<id>", "status": "...", "detail": "≤200", "proof_text": "the site's own words ≤500",
 "screenshot": "<base64 PNG of the result area, after a click>", "level": "server|page", "seconds": 41.2, "url": "..."}
```

| status | meaning |
|---|---|
| `sent` | the site confirmed it. `level=server`: Contact Form 7 `wpcf7mailsent` and similar. `level=page`: new thank-you text near the form, or a thank-you redirect |
| `unconfirmed` | form cleared or gone, or left the page, with no thank-you and no error. Also: send was already clicked on this PC before |
| `failed` | error or validation message, spam filter rejected it (`wpcf7spam`), or the site's mail is broken (`wpcf7mailfailed`) |
| `skipped` | not usable (reason in `detail`). Nothing was sent |
| `closed` | closed without sending (skip, or Done before solved on a server without `not_solved`) |
| `no_captcha` | the form has no CAPTCHA now. Nothing was sent, and the forms lane can send it |
| `not_solved` | *(non-final, needs server support)* Done came before the CAPTCHA was solved. Nothing was sent and the tab stays open |

## Requests to agent 14 (small, optional)

1. **Accept `not_solved` in `remote.result`.**
   - Effect: un-mark `sending` (`core.unmark_sending`), put the session back to `ready`, and show
     `detail` to Ray.
   - Why: today the worker falls back to `closed`. That costs Ray the filled-in tab, and the message row stays
     `sending` unless `_end` clears it. Please check that `_end("closed")` after `mark_sending` un-marks it.
   - Better still: send `done` only when the last frame's `state.solved` is true, or `state.kind` is
     `recaptcha_invisible`.
2. **Optional:** offer up to `free` jobs per poll (`"jobs": [...]`), so the next 2 forms are already filled when
   Ray finishes one.

## Tests

`tests/test_home_worker.py` has 8 tests. It uses a fake server that behaves like `remote.py`: one job per poll,
actions delivered once, picture numbers counted per job, and only `remote.RESULTS` accepted (plus `not_solved` when
switched on). It runs local fixture forms in Playwright's Chromium at device pixel ratio 2.

**Contact Form 7-like form** (fake reCAPTCHA that accepts only trusted clicks):
- picture size = crop × dpr;
- Done before solving sends nothing;
- a far tap does nothing;
- a tap on an old picture is refused;
- a tap on a link inside the crop is refused, and the page doesn't navigate;
- a mapped tap on the tick box solves it, with the page scrolled and dpr 2;
- Done sends exactly one POST with the right values: honeypot empty, marketing box unticked, privacy box
  ticked, "Something else" chosen, and the CAPTCHA answer from Ray's tap;
- a second Done, re-delivered actions and a re-offer of the same job never send again.

**Older server:** Done before solving gives `closed` ("not sent…"), with no send and no entry in the ledger.

**Text CAPTCHA:** Done with nothing typed sends nothing. Ray types "77", then "7"; the box holds only his last
answer. Then Done gives one POST, a redirect to a thank-you page, and `sent` with the proof text.

**Several tabs:** jobs are filled in advance in separate tabs:
- the resident page gets its general form, with "Something else" picked and the repair form untouched;
- the "no sales" site is `skipped`;
- the no-CAPTCHA form becomes `no_captcha`;
- `close` closes the tab without a report, and `skip` reports `closed`;
- nothing is sent.

**Unit tests:**
- `map_tap`, `on_site`, `safe_url`, the ledger, `normalise_job`;
- falling back to Playwright's Chromium when Edge is missing;
- a bad key gives 403 and the key never appears in logs.

Run: `python -m pytest -q tests/test_home_worker.py` (about 15 s).
