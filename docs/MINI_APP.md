# The Mini App is the bot's home (IMP5, 16 Dec)

Ray, 03:36: "keep everything over to the web app ... all these settings, add them within the web app with a
settings page".

## Chat = launcher
- The menu button (next to where Ray types) opens the app: "ConstFix Leads" (webapp/server.py menu_button_loop).
- The visible command list is cleared (deleteMyCommands: default, all private chats, Ray's chat). The old
  /commands still work if typed, and are answered in full as before.
- Anything else typed in the chat gets one short reply with an "Open ConstFix Leads" button.

## Notifications = one line + Open
- Every message the bot sends on its own becomes one short line with an "Open" button to the right page
  (`?p=<tab>&s=<sub>&m=<message id>`; the CAPTCHA prompt opens /assist). The full text, with the buttons it had,
  is kept in the app's Messages (table `app_inbox`); the buttons work from there too.
- Settings -> Notifications: per kind Ping / Silent / App only. Defaults: a person replied, complaints, spam or
  health stops, CAPTCHAs waiting and other alerts ping; reports, pulse, failure report, AI spend, supply, reply kit
  and the rest are silent.
- No https app address known (env WEBAPP_URL, or the address the dashboard announces to the bot: kv `webapp_url`),
  or Telegram refuses the short line: the full text is sent as before. Nothing is lost.

## Pages
Messages, Reports (form failures, AI spend, supply/forecast), Quotes (log a quote, mark won/lost), Reply kit
(documents: "Send to my chat" to forward; suggested answers), Settings. API: dashboard `/api/app/*` ->
leadbot `/app/*` (leadbot/app_api.py), owner's Telegram sign-in checked on both sides plus the internal token.

## Settings (leadbot/appsettings.py)
- Whitelist only (REGISTRY), each with a fixed range; stored in `app_settings`, applied to the running bot within
  seconds (Limits.attach_overlay; the dashboard re-reads every 10 s). config/limits.yaml itself never changes.
- Every change is logged in `app_settings_log` (who, when, old -> new) and can be undone (the latest change of a
  setting) or reset to the file's value.
- Pauses: whole bot (kv paused), contact forms (kv forms_paused), cold emails (kv emails_paused, new).
- Settings that need a newer config (IMP4's email window, big-manager threshold, Fixflo/Dwellant to email,
  block-count line) appear by themselves once their keys are in config/limits.yaml.
- Rules are shown read-only and can't be switched: no CAPTCHA solving, no firewall/anti-spam evasion, corporate
  subscribers only, the bot never replies to leads, never info@ / the 8113 number. Passwords and keys stay on the
  separate settings page.
