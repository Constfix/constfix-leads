# ConstFix form helper (your PC)

You do the CAPTCHA forms in Telegram, and the forms themselves open in Edge on your PC, on your home internet,
like a normal visit. That usually means the CAPTCHA is just one tick.

You only ever use the Telegram bot. This helper just has to be running on the PC.

## Set it up (once, about 5 minutes)

1. Copy the `homeworker` folder anywhere on the PC, for example `Documents\ConstFix-Form-Worker`.
2. Double-click **ConstFix-Form-Worker.bat**. The first time, it sets itself up (about 2 minutes). If it says
   Python isn't installed, get "Python 3.12" from the Microsoft Store, then double-click the file again.
3. In Telegram open **CAPTCHA forms > My PC > new key**. Paste the key into the black window and press Enter. It
   won't show on screen, and it's saved on this PC only.
4. An Edge window opens with its own profile. Leave it and the black window open; you can minimise both.
5. In Telegram open **CAPTCHA forms** and choose **My PC**. Each firm's form is already filled in on the PC. You see
   the CAPTCHA part: tap it the way you would on the website, then tap **Done**. The helper sends the form once and
   shows you the result.

## Good to know

- The helper never ticks, solves or skips past a CAPTCHA by itself, and never sends a form without your Done.
- It never fills hidden "spam trap" boxes and never ticks newsletter or marketing boxes.
- If a form has no CAPTCHA any more, it hands it back and the bot sends it normally.
- To stop it, close the black window. To start again later, double-click the .bat file.
- If the PC sleeps or loses internet, it carries on when it's back.
- Its files are in `%LOCALAPPDATA%\ConstFixFormWorker`: the key, its own Edge profile, and a log with no key or
  messages in it. Delete that folder to reset it.
