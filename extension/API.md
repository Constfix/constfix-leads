# ConstFix form helper ↔ bot: what the extension uses

The contract is agent 14's **"Edge extension API"** in `docs/CAPTCHA_ASSIST.md`. This file lists exactly what the
extension calls, plus three small extras it uses *when the server has them*. Every call is made in one function,
`api()` in `background.js`, from the service worker only (never from page scripts). Each call sends the header
`X-Assist-Key`. The key is never logged or shown.

| Call | When | Extension does with the answer |
|---|---|---|
| `GET summary` | popup opens; Start | Shows `ready.total + mine` and `ready.by_effort[].label/n`. Start is refused when `on` is false or `not_now` is set |
| `POST next {"n": 3, "open": [ids]}` | Start, and after every finished form | The bot returns this key's unfinished jobs first, so the extension always asks for 3 and opens only ids it doesn't have open. It never reopens an id it finished earlier in this session (the report may still be in flight). An id in the local "clicked" ledger is reported `unconfirmed` ("send was already clicked on this PC earlier") and never opened. No new ids: the session ends after the open forms and shows a summary page |
| `POST result {job, status, detail, proof_text, level, screenshot}` | Each form ends with `sent` / `unconfirmed` / `failed` / `no_captcha` | Screenshot: JPEG of the visible tab with the green "Sent ✓" bar, ≤ 800 KB, quality dropped to 30 if bigger. Retried on network trouble, 429 and 5xx. 409 is dropped |
| `POST skip {job, reason, permanent: false}` | Ray presses Skip or closes the tab, the form isn't usable (no sales, residents, careers, multi-step, can't fill honestly, page didn't load in 45 s), or `dry_run` | Same retries |

## Extras the extension uses when present (404/405 → carries on without them)

1. **`POST sending {"job": id}` → `{"ok": true}` or `{"ok": false, "reason": "…"}`**
   - The extension asks this right before it clicks the form's send button. Asked to the bot: run `send_gate`
     again and mark the message `sending` (as `remote._submit` does). On `ok: false`, end the job yourself; the
     extension won't report it.
   - Why: a reply or a "stop" can land in the 10 minutes after `next`. It also lets a crash after the click count
     as probably sent.
   - Ray pressing the site's own send button sends `{"job": id, "by_ray": true}`. That form has already gone, so
     the server should just mark it `sending`.
   - Without this call, the extension relies on the gate at hand-out.
2. **`POST release {"jobs": [ids]}`** on Stop. It hands unfinished jobs back at once. Without it they stay Ray's,
   come back first on the next Start, or expire after 10 minutes.
3. **`open` in `next`.** The ids the extension has open, so the server can leave them out. Without it, the
   extension filters them itself.

## Never twice

The job id goes into `chrome.storage.local.clicked` **before** the page is allowed to click (and after `sending`
says yes). A job in that ledger is never opened again on this PC, and the page also keeps its own "already sending"
flag.

## Dry run

With `dry_run: true`, the form is filled and Ray does the CAPTCHA, but there is no click and no `sending` call. The
bar shows "Dry run: filled in, not sent", then `skip` with reason `dry run`.
