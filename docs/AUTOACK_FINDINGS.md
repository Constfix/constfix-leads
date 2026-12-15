# Why so few automatic "thanks for your enquiry" emails come back (agent 4, 15 Dec)

**What we saw.** From 14:34 on 15 Dec the bot sent about 70 contact forms. Only 2 automatic replies (auto-acks)
reached sales@: House of Havre at 16:56 (Fluent Forms, "Hello Ray") and Oliver James Surveyors at 17:06. On 10–11 Dec,
Ray filled forms by hand in his own browser, with the same sales@ address. That brought about 25 auto-acks, mostly
from bigger firms that run a CRM.

**Short answer.** There is most likely more than one cause, and the biggest is probably *who* the bot writes to. The
bot mostly reaches small firms on WordPress (Contact Form 7, Elementor), and those send no auto-reply unless the
owner switches one on. When they do send one, it is often unauthenticated mail from a cheap web host, and Google
treats it badly. Two things are worth checking first because they cost nothing: auto-replies that did arrive but went
to sales@ **Spam** or were archived, and auto-replies that put *our* address in From. The bot never looks at either.

Run this on the server to see the numbers (read-only, changes nothing):

```
docker compose exec -T leadbot python -m leadbot.tools.ack_audit --days 2 --imap
```

---

## Hypotheses, most likely first

Each one has a test. "Ray" means something Ray (or whoever has the Google Admin login) checks by hand. "Tool" means
`leadbot.tools.ack_audit`.

### 1. The firms the bot reaches mostly don't send auto-replies at all (sample mix)

- **Why it's likely.** None of the common WordPress form tools sends an auto-reply until the site owner sets it up:
  Contact Form 7's "Mail (2)", Elementor's "Email 2", and the confirmation emails in WPForms, Gravity and Fluent Forms
  all start switched off. Small agents and surveyors leave the defaults. Ray's hand-picked firms were bigger and run
  CRMs (HubSpot, Salesforce, Zendesk, their own portals), and those always confirm. So the two samples are not alike.
- **Base rate.** We have no measured rates yet. The tool uses rough guesses (`ASSUMED_ACK` in `ack_audit.py`): about
  6% for Contact Form 7 and Elementor, 10–12% for WPForms, Fluent, Ninja and Gravity, 20–40% for Wix, Jotform and
  HubSpot, and 8% for an unknown tool.
- **Expected acks for today.** For a mix of around 70 forms, mostly CF7, Elementor and unidentified, that gives about
  **4–6 expected**. 2 or fewer would then be unlucky, between about a 1-in-4 and a 1-in-16 chance, but not
  impossible. So the mix probably explains most of the gap, though maybe not all of it.
- **Test (tool).** `ack_audit --days 2` lists sends by form tool (read from the site's own server answer) with the
  acks per tool. It prints the expected count and the chance of seeing this few acks. Run `--days 30` after a couple of
  weeks to get real per-tool rates and replace the guesses.
- **Test (Ray).** Look at the senders of the 25 acks from 10–11 Dec. If most are CRM or ticket systems (no-reply
  senders plus hubspot / zendesk / freshdesk / salesforce / the firm's portal), this hypothesis holds.

### 2. Auto-replies arrived but sit where nobody looked

- **Spam folder.** Small-site WordPress mail often lands in sales@ Spam. The bot's reply reader only reads the
  **INBOX** (`outreach_mail/replies.py`, `_poll_mailbox`). A Gmail connector search also leaves out Spam unless you
  add `in:spam` or `in:anywhere`.
- **Our own address in From.** Many forms send the auto-reply as "From: Ray" with our own sales@ address, copying the
  sender's address. The bot's reply reader **skips anything "from" its own mailboxes**, and a Gmail search for
  `from:<firm domain>` misses these too.
- **Archived.** A Gmail filter on sales@ that skips the inbox would hide them from the bot as well.
- **Test (tool).** `ack_audit --imap` opens sales@ read-only. It counts mail from the firms we sent forms to in the
  inbox, archived, and in Spam, with each message's DMARC result. It also counts mail that claims to be from sales@
  but came from another server. This is the cheapest test and the one to run first.
- **Test (Ray, in Gmail as sales@).** Search these:
  - `in:spam newer_than:3d`
  - `in:anywhere newer_than:3d -in:inbox -in:sent`
  - `in:anywhere newer_than:3d from:me -in:sent`
  - Check Settings → Filters and blocked addresses.
- **If true.** The fix is on our side: let the reply reader also look in Spam and at self-addressed mail that came
  from outside. That is a reply-lane change, not done here.

### 3. Their auto-replies are refused or quarantined by Google before they reach sales@

- **Why.** WordPress on shared hosting sends with PHP `mail()`, usually as `wordpress@<their domain>` or as our
  address. There is often no SPF that includes the web host and no DKIM.
  - If *their* domain has DMARC `p=reject`, Google refuses the message at the door (error 5.7.26). An approved-senders
    list cannot override that: Google says the sender's DMARC `p=reject` takes priority.
  - If the From is **our** domain: constfix.co.uk's DMARC record says `p=none` (with aggregate reports, `rua=`), so
    Google won't reject on our policy. But Workspace's *Spoofing and authentication* protection ("inbound emails
    spoofing your domain", "any unauthenticated emails") can send such mail to spam or to admin quarantine.
  - Mail from servers with a poor reputation can show as **Dropped**.
- **Test (Ray, Google Admin).** See the checklist below: Email Log Search, admin quarantine, the Safety settings, and
  the DMARC reports.

### 4. The site's own spam check quietly binned our form, so they never got it and nothing came back

- **Possible causes.**
  - Time traps: Akismet's `ak_js` time stamp, WP Armour, CleanTalk, Antispam Bee. They catch forms sent within seconds
    of the page loading.
  - JavaScript check fields left empty.
  - reCAPTCHA v3 low scores.
  - A data-centre IP: the bot runs on the VPS.
  - Headless Chromium: the browser announces itself as `HeadlessChrome`.
  - Values typed in without key presses.
  - Near-identical wording on many sites.
- **What we can already see from our side.**
  - **Contact Form 7** reports the spam verdict to the browser. The plugins that hook into it (Akismet, CleanTalk,
    WP Armour, reCAPTCHA) turn a binned message into `status: spam`, which the bot records as **failed** ("the site's
    spam filter rejected it"). So every CF7 form saved as **sent** with `Contact Form 7: mail_sent` passed those checks,
    and the site's server handed the email on. For those, cause 4 is mostly ruled out.
  - For **unconfirmed / page-only** sends (no server answer) we can't tell. The tool splits acks by proof level.
  - `ack_audit` counts forms the site turned down after the click: "their spam filter said no", "their own email is
    broken (they never got it)" (CF7 `mail_failed`), and "their hidden CAPTCHA said no".
  - Before 15 Dec, forms were often sent seconds after the page loaded, whenever pacing had already passed (after
    skips). The tool shows the active time per form, and dwell buckets from now on.
- **What was changed (honest fixes, no disguise), with tests.**
  - **Minimum dwell time.** The form page now stays open at least `forms.min_dwell_seconds` (20) plus 0–75% random
    extra, so about 20–35 s, before Send. That is how long a person takes. It overlaps the 45 s pacing wait, so it only
    adds time when pacing was shorter, and it rarely slows the lane. Set it to 0 to turn it off.
  - **The site's own hidden check fields.**
    - Right before Send, the bot looks for the site's own hidden check fields in our form: nonces, CSRF tokens,
      Akismet `ak_js`, CleanTalk `ct_checkjs` and its bot-detector token, time stamps. It waits up to
      `forms.hidden_token_wait_seconds` (8) for the **site's own script** to fill them.
    - If one is still empty, the bot doesn't click. It retries another day once, and the second time it sends,
      flagged (`forms.empty_token_action: retry | send | off`).
    - The bot **never fills those fields itself**, and honeypots are never touched.
    - Every form event now logs `dwell`, `tokens` and `tokens_empty`. A `form_token_empty` event says what happened.
- **Deliberately not done.** No fingerprint or user-agent spoofing, no stealth plugins, no IP rotation or proxies, and
  no CAPTCHA solving. These would disguise the bot, and Ray ruled them out.
  - Running from a home connection is possible with the home worker (`docs/HOME_WORKER.md`), but Ray says the laptop
    will be off.
  - Typing with real key presses instead of setting values is an option for later. It would need an A/B test, because
    it changes how input masks behave.
- **Tests.**
  - (a) After 2–3 days, compare ack rate by dwell bucket in `ack_audit` (under 10 s before vs 20–40 s now).
  - (b) Check the "turned down by the site" and "check fields left empty" lines.
  - (c) Look up our sales address and the VPS IP on CleanTalk's public blacklist pages (cleantalk.org/blacklists) and
    on stopforumspam.com. Many WordPress anti-spam plugins check these lists.
  - (d) Optional control test: a WordPress test site of our own (Hostinger can host one) with Akismet and CleanTalk
    switched on, a CF7 auto-reply set up, and a real autoresponder. Send the bot at it and see what gets through.

### 5. Sending the same details to many sites in one day is building up a reputation

- **Why.** CleanTalk and Akismet share data across every site that uses them. If the same email address, phone number
  and IP fill dozens of forms within hours, those services can start marking them as spam. The site still says "thank
  you" but quietly bins the message.
- **Test.**
  - Compare the ack rate of the day's first sends with its last ones; `ack_audit --days 1` run at different times
    shows this.
  - Check the blacklist lookups from cause 4(c).
  - If the numbers say so, a lower daily volume is the honest fix. Changing the address or rotating IPs is not an
    option.

### 6. Their copy of our message is junked because it pretends to come from us (hurts replies more than acks)

- **Why.** Many forms email the site owner "From: Ray" with our sales@ address, sent by *their* web host. To their mail
  provider (Google or Microsoft 365) that is mail from constfix.co.uk failing SPF and DKIM. With our DMARC at `p=none`
  it usually isn't refused, but it often goes to their junk folder. Then nobody reads our message and nobody replies.
- **Test (Ray).** Read the DMARC aggregate reports (the `rua=` address in constfix.co.uk's DMARC record). Look at
  reports from google.com and outlook.com dated 15–16 Dec. Each row with a source IP that isn't Google, and SPF or
  DKIM failing, is a form notification or auto-reply that used our address. The row count shows how widespread this is.
- **Important.** While forms are the main channel, **do not tighten constfix.co.uk to DMARC `p=quarantine` or
  `p=reject`.** That would make receivers bin every one of those notifications.

### 7. The email box: no box, the wrong box, or a typo (unlikely)

- **Why it's unlikely.** The address comes from `config/limits.yaml` (`identity.form_email`), and tests check the
  posted value exactly.
- **What remains.**
  - Forms with no email box at all, which can't send an auto-reply. The tool counts them.
  - "Confirm email" boxes.
  - A box the bot misread.
- **Test.** The "Forms with no email box we filled" line in the tool. For a sample, look at the proof screenshots
  (`filled` stage).

### 8. Timing (unlikely)

- Auto-replies come within minutes, whatever the time of day, so sending 24/7 shouldn't matter. Some "acks" are
  really a person's first reply the next working day, so give the 15 Dec sends until about 17 Dec.
- The tool counts anything back within 72 h.

---

## What Ray can check in Google Admin (admin.google.com, as an admin)

1. **Email Log Search.**
   - Where: Menu → Reporting → Email log search.
   - What to search: Date = 15 Dec to today, Recipient = the sales@ address. Add the Sender domain of a few firms the
     bot wrote to (the tool lists them).
   - Look at the status:
     - **Marked spam** and **Quarantined** mean the mail arrived and Google hid it.
     - **Dropped** means a poor-reputation sender.
     - **Bounced / Rejected** means refused.
   - Open a row to see SPF, DKIM and DMARC.
   - If a firm's domain has **no rows at all**, their server never sent anything, or it was refused at the door.
   - ELS keeps 30 days.
2. **Admin quarantine.** Apps → Google Workspace → Gmail → Manage quarantines → open the quarantine (or go to
   email-quarantine.google.com/adminreview) and filter on sales@. If real firm auto-replies are there, release them.
3. **Safety settings.** Apps → Google Workspace → Gmail → Safety → *Spoofing and authentication*. See whether
   "inbound emails spoofing your domain" and "any unauthenticated emails" are on, and whether the action is spam or
   quarantine. That explains where self-addressed auto-replies went. **Leave the protection on.** It guards against
   real phishing that pretends to be us.
4. **Safe ways to let good mail through.**
   - Under Spam, phishing and malware → Spam, an **approved senders list** can include specific firm domains once we
     know they're real. Keep **"Require sender authentication"** switched on for each entry, so only authenticated mail
     bypasses the spam filter.
   - Don't add whole providers or turn off spam scanning.
   - Mail from a domain with DMARC `p=reject` that fails can't be let through this way. Google refuses it whatever the
     list says.
5. **DMARC reports.** These go to the `rua=` address in the DMARC record (see cause 6).
6. **Gmail filters on sales@.** Check Settings → Filters and blocked addresses for anything that archives, deletes or
   blocks.

## Files

- `leadbot/forms/submit.py`:
  - `_dwell_target`, `_dwell` and `_token_check`.
  - Wired into `_process` after pacing and before the click.
  - Events now carry `dwell`, `tokens` and `tokens_empty`; new `form_token_empty` event.
- `leadbot/forms/browser.py`: `hidden_tokens()` reads the site's own hidden check fields (`TOKEN_EXPECT` /
  `TOKEN_SKIP`).
- `config/limits.yaml`, `forms:` section: `min_dwell_seconds: 20`, `dwell_jitter: 0.75`,
  `hidden_token_wait_seconds: 8`, `empty_token_action: retry`.
- `leadbot/tools/ack_audit.py`: the read-only audit, with `--days`, `--db` and `--imap`.
- Tests:
  - `tests/test_autoack_dwell.py` and `tests/test_ack_audit.py`.
  - `tests/conftest.py` turns the dwell off for the other tests (they use the real `time.sleep`) unless marked
    `dwell_on`.
- Fixtures: `tests/fixtures/forms/tokens.html` and `tokens_dead.html`.
