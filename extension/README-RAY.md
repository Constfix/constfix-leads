# ConstFix form helper for Edge

You do the CAPTCHA forms in your own Edge, on your laptop. The helper opens each firm's form already filled in and
shows a slim blue bar at the top. You tick the CAPTCHA (on your own Edge it's usually just one tick), the form sends
by itself, and the next one is already waiting.

## Set it up (once)

1. Copy the `extension` folder somewhere it can stay, for example `Documents\ConstFix-form-helper`.
2. In Edge go to `edge://extensions` and turn on **Developer mode** (bottom left).
3. Click **Load unpacked** and pick that folder.
4. In Telegram send **/assist pc** to the bot and copy the key it sends you.
5. Click the helper's icon (puzzle piece, then the blue tick; you can pin it), open **Settings**, paste the key and
   press **Save**. It says "Connected ✓".

## Every day

Click the helper's icon, then **Start CAPTCHA forms**. On each form:

- **"tick the box"**: tick the CAPTCHA. It sends by itself.
- **"type the answer"**: type it in the box and press **Enter**.
- **"press Send"**: there's nothing to solve, so press **Send** on the bar.
- **Skip** leaves that firm for later. **Stop** stops for now, and the rest stay for later.

The bar shows which form you're on and your average seconds per form. Each form is sent only once, with the bot's
final OK, and the result goes straight to the bot. Proof is kept with it.

The helper never ticks or solves a CAPTCHA for you, never fills hidden "spam trap" boxes, never ticks newsletter or
marketing boxes, and only works in the tabs it opened itself.
