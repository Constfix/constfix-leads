# CAPTCHA forms: what went wrong, what's measured, what to do first

Agent 6 (CAPTCHA QA), 15 Dec 2026. Ray's words (17:01): "captchas dont work at all and even if they do need to waste
like 5 minutes on each". The plan since 17:01: Ray does them in his own Edge on his laptop with agent 15's ConstFix
helper extension, talking to agent 14's "Edge extension API". The target is no more than 10 s of Ray's time per form.

## 1. What Ray hit on the phone screen (live, 16:53–17:01)

Source: step 40 log (bot and dashboard logs). The step's event query failed because it used `created_at`; the
column is `events.ts`. Only the log lines were available. The query to rerun is at the end of this section.

| # | What Ray saw | Cause | Fix |
|---|---|---|---|
| 1 | "Form didn't open / too late" in his first session | The bot was restarted at about 16:53, part-way through his session, by a deploy that ran twice by mistake. Every open server browser closed. | Never deploy while assist events are newer than 15 minutes. Add that check to the deploy script (`ops`). |
| 2 | He tapped a firm (id 999) at 16:57:39 and waited 5 s for "I can't see the CAPTCHA on the page. Close this one." At 16:59:56 the **same firm** was offered again and failed the same way. | The server's browser found no CAPTCHA area to photograph (`REGION_JS` returned nothing). A data-centre headless browser often gets no rendered widget from reCAPTCHA or Cloudflare, or gets it late; invisible / v3 CAPTCHAs have no box at all. The failure didn't mark the firm as tried, so the list showed it again. | In Edge mode the CAPTCHA renders in Ray's real browser, so this goes away. Phone mode (backup only): on "can't see the CAPTCHA", mark the firm tried for today (`assist_try`). If the form has a v3 / invisible token field, offer "just press Send" instead of failing. |
| 3 | 4–5 s from a tap to anything on screen (16:57:39 → 16:57:44; 17:00:09 → first picture 17:00:13) | Each firm is opened from cold on the server only when Ray taps: page load, cookie banner, fill, screenshot, all one after another. Nothing is prepared in advance. | Edge mode fills the next 2 forms ahead. Measured wait between forms: 0.25–0.44 s (section 2). Phone mode would need to pre-open the next firm while Ray works on the current one. |
| 4 | "Images don't open": after the first picture (17:00:13) he pressed 🔄 four times (17:00:25, :41, :42, :43) and never got to tap the CAPTCHA (no tap or Done calls in the log) | The picture shown wasn't a usable challenge. Google's image grid either doesn't load for a data-centre headless browser or shows "automated queries / try again later". | Edge mode. Phone mode: detect reCAPTCHA's "automated queries" / "try again later" text in the challenge frame. Close straight away with "this one won't work from the server", and skip it for today. |
| 5 | Phone felt slow and laggy | The Mini App asks the server for the state every 1.5 s for the whole session, about 40 calls a minute, even when nothing changes. Every 🔄 also downloads the same picture twice (two identical `GET /api/assist/shot` calls each time). | Poll only after an action, or back off to 5 s when nothing changed. Load the picture once per refresh. |
| 6 | Per-session timings and CAPTCHA kinds are missing from our diagnostics | The step's SQL used `events.created_at`; the column is `ts`. | Rerun: `SELECT ts, type, firm_id, substr(data,1,220) FROM events WHERE type LIKE 'assist%' AND ts >= datetime('now','-3 hours') ORDER BY id` |

**Bottom line:** the phone screen can't reach 10 s per form, because the CAPTCHA runs on the server's data-centre
browser. Edge mode on Ray's laptop does reach it (section 2). Keep the phone screen only as a backup for
type-the-letters CAPTCHAs.

One thing outside CAPTCHAs, from the same log: 49 firms in 6 h were rejected with "checker error (FeatureNotFound),
retry later". That is BeautifulSoup's "parser not installed" error, seen since the 16:44 deploy. The checker side
should look at it.

## 2. Speed test (`tests/test_captcha_e2e.py`)

**How to run:**

```
python -m pytest -q tests/test_captcha_e2e.py -s                          # all (about 1 minute)
CONSTFIX_EXTENSION_DIR=/path/to/extension python -m pytest -q tests/test_captcha_e2e.py -k extension
CAPTCHA_E2E_REPORT=/tmp/e2e.json ...                                     # save the numbers
CAPTCHA_E2E_THINK_S=1.5                                                  # Ray's own time per form (default 1.5 s)
```

**What it is:**

- `tests/captcha_e2e_fake.py` is one local server that plays both:
  - agent 14's Edge extension API: `X-Assist-Key`, 403 for a bad key, no CORS, `next` with `n` 1–3 that returns this
    key's unfinished jobs first and then new ones easiest-first, `result` / `skip` with 409 on a second result,
    rate limits of 30 / 60 a minute;
  - 10 firm forms in `tests/fixtures/captcha_e2e/`.
- **The 10 forms:**
  - three reCAPTCHA-style tick boxes, using Contact Form 7, a plain POST with a thank-you page, and Elementor;
  - an invisible / v3 form where Ray presses Send;
  - a type-the-letters CAPTCHA;
  - a maths question;
  - a site whose own email is broken (must come back "failed");
  - a site that takes 3 s to load;
  - a form with a honeypot;
  - a residents' repair form (must be skipped, never sent).
- **Only real input counts as solving it.** A tick box only fills its answer on a real click. A typed answer or
  Ray's own Send only counts as a real key press or click. A script click never solves anything. The server
  records every real solve and every form sent.
- **"Ray"** (the test) only clicks the tick box, types the answer and presses Enter, or clicks Send on the
  invisible kind. He waits 1.5 s per form, and works only on the tab the helper is showing (`chrome.tabs` active tab).

**Must be 0:** double sends, sends without Ray's solve, honeypot filled, newsletter box ticked, residents' form sent,
bad-key calls, rate-limited calls, a second result for the same job, the same form opened twice.

### Results (15 Dec, about 17:25)

| Run | 10 forms took | Ray's wait after each form | Safety counts | All 10 recorded right |
|---|---|---|---|---|
| Reference helper written in the test (3 forms filled ahead) | 18.3 s, of which 15 s was Ray's own time | max 0.08 s | all 0 | yes |
| Agent 15's extension (uncommitted version in /home/claude/agent15/extension) | 17.6–19.0 s, of which 15 s was Ray's own time | 0.16–0.47 s | all 0 | 5 runs of 6 (1 stalled: bug B1) |

When it works, the extension is as fast as the ideal:

- The next form is on screen about 0.3 s after Ray's tick sends the last one.
- The 3 s slow site never made Ray wait, because it was loaded in advance.
- The broken-mail site came back "failed".
- The residents' form was skipped by itself.
- The honeypot and the newsletter box were never touched.
- Every send came after Ray's own solve, and only once.
- Proof screenshots arrived with the results ("Contact Form 7: mail sent", level `server`).

## 3. Bugs for agents 14 and 15

- **B1 (both, must fix): the helper can stop early and say "all done" while forms are still waiting.**
  Seen in 1 run of 6: the last form was never handed out.
  - Race: when a form finishes, the extension reports the result *without waiting* and straight away calls
    `next {n: 3, open: [...]}`. The server still counts the just-finished job as this key's unfinished job, and
    returns this key's unfinished jobs first, up to `n`. So it gets back only jobs the extension already has open.
    The extension filters those out, sees "nothing new", sets `S.empty = true` and never asks again.
  - Fix in agent 15's extension: wait for the result report before `refill()`. Only treat "nothing left" as final
    when the server returns zero jobs (or a `note`), never when it returns only jobs already open. Retry `next`
    after 10 s anyway.
  - Fix in agent 14's API: honour `open` in `next`. Leave the listed ids out of the reply and fill up to `n` with
    *new* jobs. Document `open` in the contract.
- **B2 (agent 14, safety): the extension calls `POST /api/assist/ext/sending` right before clicking Send**, as a
  last send-gate check. It isn't in the contract, so the server answers 404. The extension then treats 404 as "OK"
  and sends anyway, which means **the last-moment gate check never runs**. Add `sending`: run the gate again, and
  answer `{ok: false, reason}` when the firm may no longer be contacted. `release` is also called on Stop and is
  missing too.
- **B3 (agent 15): the harness needs a stable test hook.** Today it reaches the extension's internals:
  `chrome.storage.local {server, key}` and the global `start()` / `status()`. Please add, in the service worker,
  `globalThis.__constfixTest = { configure(base, key), start(), status() }`. The test uses it first when it exists.
- **B4 (agent 15, minor):** about 16 jobs are handed back for every 10 forms, because it always asks for `n = 3` and
  gets its own open jobs back. That's under the 30-a-minute limit at Ray's pace, but asking for
  `n = (forms it needs) + (open ones)` (or fixing B1 on the server) halves the calls.
- **B5 (agent 14, phone mode, if kept as a backup):** items 2–5 in section 1. Mark tried after "can't see the CAPTCHA";
  detect Google's "automated queries" page; poll less; fetch the picture once.

## 4. Which CAPTCHA forms Ray should do first, and which to skip

Live audit (15 Dec 16:49), 264 real CAPTCHA forms:

| Kind | Count | Ray's effort |
|---|---|---|
| reCAPTCHA v3 (no box) | 62 | just press Send |
| invisible reCAPTCHA | 20 | just press Send |
| reCAPTCHA tick box | 78 | one tick (sometimes a picture puzzle) |
| other, not named | 67 | ? |
| picture code | 22 | type the letters |
| Cloudflare check | 11 | usually passes by itself |
| maths | 4 | type the answer |

66–227 are ready for Ray today: 66 first-time ones, plus the rest as the re-checks finish.

**Order (agent 14's `next` already gives "just press Send" first, then tick, then type):**

1. **Just press Send** (v3 + invisible, 82). About 3 s each. In Ray's own browser these nearly always go through.
   Do all of them every day.
2. **Cloudflare check** (11). Wait for the green tick (1–3 s), then press Send. If it loops "verify you are
   human" more than once, Skip.
3. **reCAPTCHA tick box** (78). One tick, about 5 s. On a home connection most pass with the tick alone. **If a
   picture grid appears, press Skip** rather than solving it: a puzzle costs 20–60 s and often repeats. The
   helper should show a Skip button right beside the CAPTCHA.
4. **Maths** (4). About 5 s: type the answer, then Enter.
5. **Picture code / type the letters** (22). 10–15 s each. Do these last, and only on days with time left.
6. **Not named** (67). Leave these until agent 5's classifier names them. Many will turn out to be one of the
   kinds above. Opening one blind costs time.

**Rough time for Ray:**

- 100 forms ≈ 82 × 3 s + 18 × 6 s ≈ 6 minutes.
- 250 forms, once supply allows (adds ticks and some letters), ≈ 25–30 minutes.
- Picture grids skipped, not solved.

**Never:** solve a picture grid more than once for the same form, or retry a form that showed "automated queries".
Skip it; it isn't offered again today.
