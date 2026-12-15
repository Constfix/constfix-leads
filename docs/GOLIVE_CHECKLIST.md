# Go-live checklist (run on the server right after Ray sends /golive)

All read-only. One command runs checks 1-10 and prints PASS / WARN / FAIL:

```
cd /docker/constfix-leads && docker compose exec -T leadbot python -m leadbot.golive_check
```

Run it once straight after the restart, again after the first cold email / form goes out, and once at the end
of the first day. **Any FAIL: send /pause in Telegram first, then look.**

| # | Check | PASS means | If not |
|---|-------|------------|--------|
| 1 | Live mode | `dry_run=False`, not paused. Telegram said "ConstFix Leads started." with no "DRY RUN". | Settings page: DRY_RUN must be 0; /resume if paused. |
| 2 | Settings | sales@, Telegram, Companies House and the spam-check inbox are all set (names only). | Settings page; never paste a value into chat. |
| 3 | Spam check today | A test email from sales@ landed in **Inbox** today, none in Spam. Before that, sales@ sends **no** cold email (cap 0). | /spamcheck; if Spam: the mailbox is already stopped, tell Ray. |
| 4 | Caps | sales@ ≤ 70 a day (50 on day 1), weekends 0, all email ≤ 250, forms 250 (never above 300). | /caps; stop with /pause if anything is above. |
| 5 | Gate before every send | Every cold email / form sent today has a `send_gate` OK event before it. | /pause. A send without the gate is a bug. |
| 6 | No info@ / 020 8144 8113 | Zero messages today contain info@constfix.co.uk or 020 8144 8113 in any spelling. (SMTP also refuses them.) | /pause; find the message id in the output. |
| 7 | Signature + opt-out | Every cold email ends with the exact signature; every email and form has the opt-out line. | /pause. |
| 8 | No double sends | No firm got two cold messages today; no message stuck in `sending` for more than 10 minutes. | A `sending` row older than 10 min is recorded as sent (result unknown) on the next run and never re-sent. |
| 9 | Send window | Nothing sent outside Mon-Fri 08:00-17:30 (UK). | /pause. |
| 10 | Prospects | The 30 seed prospects only go after Ray taps OK, one per firm, at most 10 a day. | Ray's Telegram OK (`prospects_ok`) must be there. |

Extra, by hand:

- **/pause works:** send /pause, wait 60 s, check that `SELECT COUNT(*) FROM messages WHERE sent_at > datetime('now','-1 minute')` stays 0, then /resume.
- **Redeploys are safe:** `docker compose up -d` now gives the bot up to 3 minutes (`stop_grace_period`) to finish the email or form in flight; it never re-sends one it may have sent.
- **Opt-outs:** a reply saying "stop" puts the firm on do-not-contact and gets one apology (never two).
