# ConstFix form helper ↔ bot: what the extension calls

The contract is agent 14's **"Edge extension API"** in `docs/CAPTCHA_ASSIST.md`. This file lists exactly what the
extension calls and how it behaves.
- Every call goes through `api()` in `background.js`, from the service worker only, never from page scripts.
- Each call carries the header `X-Assist-Key`. The key is never logged or shown.

| Call | When | Extension does with the answer |
|---|---|---|
| `GET summary` | The popup opens; Start | Shows `ready.total + mine` and `ready.by_effort[].label/n`. Start is refused while `on` is false or `not_now` is set |
| `POST next {"n", "open": [ids]}` | Start, and later as described below | Opens new ids in background tabs, so 3 forms are open at once |
| `POST sending {"job"}` | Right before every send (QA B2) | Clicks only on `{"ok": true}`. `{"ok": false, reason}` ends the job (reported with `skip`, "bot said no: …"). See "Fail closed" below for errors and a missing call |
| `POST result {job, status, detail, proof_text, level, screenshot}` | A form ends `sent` / `unconfirmed` / `failed` / `no_captcha` | The screenshot is a JPEG of the visible tab with the green "Sent ✓" bar, ≤ 800 KB (quality drops to 30 if bigger) |
| `POST skip {job, reason, permanent: false}` | See below | Nothing was sent |
| `POST release {"jobs"}` | Stop (optional) | 404 is fine. The bot hands unfinished jobs back on the next Start anyway, or frees them after 10 minutes |

**When `next` is called (QA B1, B4):**
- only when fewer than 2 forms are filled in advance;
- only once every result report has landed, so the bot never hands back a job that just finished;
- once more right after each report lands, so finished forms are replaced at once;
- otherwise at most every 10 s while waiting.

**How `next` answers are handled:**
- `n` is the number of tabs to fill.
- If the bot hands back ids from `open` (it doesn't honour the list), the extension remembers that and asks for
  `n + open` from then on.
- A job finished earlier in the session is never reopened. If the bot hands it out again after its report landed,
  the report is sent again, at most twice.
- A job in the local "clicked" ledger is reported `unconfirmed` ("send was already clicked on this PC earlier") and
  never opened.
- The session ends ("All done") **only** when the bot answers with no jobs at all **and** nothing is open.
- Errors: 403 stops (new key needed). 429 waits 15 s. Other errors or no network wait 5 s.

**When `skip` is sent:** Ray presses Skip or closes the tab; the form isn't usable (no sales, residents, careers,
multi-step, can't fill honestly); the page didn't load within 45 s; or it was a `dry_run`.

**Retries for `result` and `skip`:** on network trouble, 429 and 5xx (5 tries, backing off). A 409 is dropped.

## Fail closed (QA B2)

If `sending` can't be asked, nothing is sent:
- it errors (network, 5xx);
- it is missing (404 or 405);
- it gives any answer other than `{"ok": true}`.

The bar says "Can't check with the bot (…) - not sent. Press Send to try again, or Skip." The helper doesn't retry
by itself, so only Ray's Send tries again.

This covers Ray pressing **the site's own Send button** too. The extension holds back that submit, so the site's
scripts don't see it. It asks `sending`, then sends once.

One exception: a site script that leaves the page without a submit event (`form.submit()` after an invisible
CAPTCHA). The form has then already gone, so the extension marks it in the ledger, calls
`sending {"job", "by_ray": true}` to let the bot know, and reads the new page for the result.

## Never twice

- The job id goes into `chrome.storage.local.clicked` **before** the click, after `sending` says yes. A job in that
  ledger is never opened again on this PC.
- In the page, every submit except the extension's own single, already-checked one is held back. Ray's extra
  clicks never send again.

## Dry run

With `dry_run: true`, the form is filled and Ray does the CAPTCHA, but there is no click and no `sending` call. The
bar shows "Dry run: filled in, not sent", then the extension sends `skip` with reason `dry run`.

## Test hook

The service worker exposes `globalThis.__constfixTest = {configure(server, key), start(), stop(), status(),
clicked()}`. `tests/test_edge_extension.py` and `tests/test_captcha_e2e.py` use only this hook.
