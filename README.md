# ConstFix Leads

A bot that finds new firms in London and the towns within about an hour of it, checks them, and contacts them by email or website form. It handles opt-outs and sends every real reply to Ray on Telegram. The rules come from `docs/BRIEF.md` and `docs/MEMORY.md`.

## Pause it
- In Telegram: **/pause** stops everything within a minute. **/resume** starts it again.
- **/stop example.co.uk** adds a firm to the do-not-contact list for good (several at once: `/stop a.co.uk b.com`, or a company name).
- Emergency stop on the server: `cd /opt/constfix-leads && docker compose stop`

## Where things are (on the VPS)
- Code: `/opt/constfix-leads`
- Settings and keys: `/opt/constfix-leads/.env` (only Ray edits it; never paste it into a chat)
- Locked limits: `config/limits.yaml`. The bot reads it but can't write to it.
- Data: `/opt/constfix-leads/data-run/`
  - database: `leadbot.sqlite3`
  - daily backups: `backups/`
  - form screenshots: `screenshots/`
- Logs: `docker compose logs --tail 200 leadbot`

## Going live
`DRY_RUN=1` (the default) does everything except actually sending emails or submitting forms. Set `DRY_RUN=0` in `.env`, then run `docker compose up -d`.

## Telegram commands
Send **/help** in the chat: it lists every command with one line on what it does (`HELP` in `leadbot/telegram_bot.py`).
Read-only lookups include /today, /replies (today's and yesterday's replies by type) and /calls (the AI-call list and
the last calls, numbers masked).

## Code map
- Core: `leadbot/` (db, config, limits, facts + phrase checker, http, llm, budget, importer, telegram_bot, main, brain, report)
- Modules:
  - `finder/`: discovery and tenders
  - `checker/`: verification, dedupe and the send gate
  - `outreach_mail/`: writing, sending, deliverability and replies
  - `forms/`: contact forms

Run the tests with `python -m pytest -q`.


## Ray's dashboard in Telegram (Mini App)

A read-only dashboard opens from the **Dashboard** button next to the message box in @ConstFixLeadsBot:
forms today vs the 250 target (new vs 2-week rotation), emails vs cap, replies and approvals, spam-check results,
success rates by channel / type of firm / email subject, the pipeline, what's waiting for Ray (CAPTCHA forms with
links), the rotation, and free-search / AI spend. It shows a DRY RUN banner until /golive.

- Code: `leadbot/webapp/` (service `webapp`, no published port). It opens the database read-only (`mode=ro`,
  read-only mount) and reads only `TELEGRAM_TOKEN` and `DRY_RUN` from secrets.env. Every API call must carry
  Telegram's signed initData for the bot's owner (checked with the bot token, max 24 h old); nobody else gets data.
- HTTPS: `caddy` (automatic Let's Encrypt for `WEBAPP_HOST`, default srv2272028.hstgr.cloud) on ports 80/443.
  Fallbacks: `Caddyfile.altport` (443 taken: serve on 8443, certificate via port 80) or the `tunnel` service
  (Cloudflare quick tunnel, no account, when port 80 is taken; the dashboard re-points the menu button itself).
- Setup (once, on the server): `cd /docker/constfix-leads && bash deploy/webapp-setup.sh` (or `--check` first).
  It picks the mode from the free ports, writes `COMPOSE_PROFILES` + `WEBAPP_*` into `.env`, starts the services
  and checks `https://<host>/healthz`. The menu button is set automatically for the owner's chat.
