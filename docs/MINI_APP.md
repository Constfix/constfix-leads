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
- APP1 (Ray 16 Dec 05:18, '500 -> 1000 still says 500'; live logs: his 1000 was never sent): a typed box stays typed
  when another row is saved ('Not saved yet' + a banner with 'Save it now'), one Save with other boxes typed asks to
  save those too, the keyboard's Done saves the box, an empty box is never sent (it used to save as 0). A refused
  value stays in its box with a red reason next to it saying what to change; pair rules (target <= attempts ceiling,
  start <= most a day, window start < end) also hold for undo and reset, and the target/ceiling and email pairs offer
  one tap ('Set Attempts ceiling to 1500 and save 1000': ceiling = 1.5 x target for failed tries). After a save the
  row says where it applies. The dashboard reads the overrides on every request, so Forms / Today / Live show a new
  target at once. Today and its pace line count ACCEPTED forms against the target (as Forms, Live and the bot do);
  a day added to 'Email days' gets the daily quota (Saturday used to stay at 0); Live names the real email days and
  the forms' own hours (24/7), not 'Sending window 08:00-17:30: closed now'.
- Settings that need a newer config (IMP4's email window, big-manager threshold, Fixflo/Dwellant to email,
  block-count line) appear by themselves once their keys are in config/limits.yaml.
- Rules are shown read-only and can't be switched: no CAPTCHA solving, no firewall/anti-spam evasion, corporate
  subscribers only, the bot never replies to leads, never info@ / the 8113 number. Passwords and keys stay on the
  separate settings page.

## What's new (APP1, 16 Dec)
Each deploy writes the release note (the release commit: title, 'area:' line, text) with its UK deploy time
(deploy/write-changelog.sh + deploy/changelog_notes.py). Notes are kept whole (title 160, text 1500 characters, cut
only at a word), the areas notes use ('checker', 'finder', 'app') are mapped, and at every deploy the whole list is
filled in again from the updater's git mirror, with any deployed release missing from it added from the updater's
history. The page shows Today / Yesterday first (newest first, times UK) and folds older updates; the header says
which update is running (its UK deploy time and version).
