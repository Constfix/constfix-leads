# ConstFix form helper: CAPTCHA forms in your own Edge

**What it does:** it opens each firm's contact form with everything already filled in. You tick the "I'm not a
robot" box (or type the letters), the helper sends the form once, and the next firm is already waiting. On your own
laptop most of them are one tick or just "press Send". It takes a few seconds each.

## Set it up once (about 5 minutes)

1. **Get the folder.** Put the `extension` folder somewhere it can stay, for example
   `Documents\ConstFix-form-helper`. Don't delete it afterwards, because Edge uses it from there.
2. **Turn on Developer mode in Edge.** Type `edge://extensions` in the address bar and press Enter. Switch on
   **Developer mode** (bottom left).
3. **Add the helper.** Click **Load unpacked** and choose that folder. "ConstFix form helper" appears in the list.
   Click the puzzle piece next to the address bar, then the pin next to "ConstFix form helper", so its blue tick
   icon is always there.
4. **Get your key from Telegram.** Send **/assist pc** to the ConstFix bot. It replies with a key that starts with
   `cfx_`. Copy it. It is like a password for this laptop, so don't share it.
5. **Paste the key.** Click the blue tick icon, then **Open settings**. Paste the key and press **Save**. It should
   say **Connected ✓**. You won't see the key again. If you ever need a new one, send /assist pc again and paste
   the new key.

## Every day

Click the blue tick icon. It shows how many forms are ready, for example "37 ready: 12 just press Send · 20 one
tick · 5 type letters". Press **Start CAPTCHA forms**.

Each form opens with a blue bar at the top, for example "Firm 3 of 37 · Acme Lettings · tick the box (it sends by
itself) · avg 6 s". Do what the bar says:

| The bar says | You do |
|---|---|
| tick the box | Tick "I'm not a robot" on the page. If pictures pop up, pick them. It sends by itself. |
| type the answer | Type the letters or the sum's answer in the box, then press **Enter** |
| nothing to solve, press Send | Press **Send** on the bar |

The buttons on the bar:

- **Send**: sends this form now. It only works once the CAPTCHA is done, or when there's nothing to solve.
- **Skip**: not this one. Nothing is sent, and the bot won't offer it again today.
- **Stop**: stops for now. Nothing more is sent, and the forms you didn't do stay for next time.

**Colours:** green means **Sent ✓** (it shows the website's own thank-you words). Orange means "probably sent" or a
message for you. Red means not sent. Then the next form comes up by itself. When there are none left you see
**All done ✓** with today's numbers.

## Good to know

- The bot checks each firm one last time just before sending. If that check can't be done, for example with no
  internet, **nothing is sent** and the bar tells you. Press Send to try again, or Skip.
- Each form is sent only once, even if you click twice.
- The helper never ticks or solves a CAPTCHA for you, never fills hidden "spam trap" boxes, and never ticks
  newsletter or marketing boxes.
- It only works in the tabs it opened itself. Your other tabs are left alone.
- A picture of each result goes to the bot as proof.
