# ConstFix Leads

A bot that finds new firms in London and the towns within about an hour of it, checks them, and contacts them by email or website form. It handles opt-outs and sends every real reply to Ray on Telegram. The rules come from `docs/BRIEF.md` and `docs/MEMORY.md`.

## Pause it
- In Telegram: **/pause** stops everything within a minute. **/resume** starts it again.
- **/stop example.co.uk** adds a firm to the do-not-contact list for good.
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
/status /today /queue /caps /pause /resume /resume_forms /stop <domain> /budget <usd> /hunter_on /hunter_off

## Code map
- Core: `leadbot/` (db, config, limits, facts + phrase checker, http, llm, budget, importer, telegram_bot, main, brain, report)
- Modules:
  - `finder/`: discovery and tenders
  - `checker/`: verification, dedupe and the send gate
  - `outreach_mail/`: writing, sending, deliverability and replies
  - `forms/`: contact forms

Run the tests with `python -m pytest -q`.
