# Contact form fields on block-manager and letting-agent sites (15 Dec 2026, agent 6)

> **17 Dec (ENH-B, from Ray's sales@ inbox and the live skips since BUG1).**
>
> - **A quote request for the firm's own services is never filled** (`inspect.quote_form`, part of `booking_form`):
>   a quote page (`/quote`, `/get-a-quote`, `/request-a-quote` ...) or a quote heading ("Request a free quote") AND a
>   question about the job (service required, building / property type, number of floors / units, floor area ...).
>   Live: noorfire.co.uk/quote, hertscompliance.co.uk/quote. The site's general contact page is tried first; a quote
>   page link is never an alternative. A contact form that only mentions quotes, or "Get a quote" over name / email /
>   message, is still used. A Jotform / Typeform-style form that requires the job from a list with no General /
>   Other option counts too. Switch: `inspect.QUOTE_REQUESTS_ARE_REQUESTS` (OPEN DECISION for Ray).
> - **A drop-down's options are not its question**: "Subject: General enquiry / Book a viewing / Valuation" is a
>   contact form (the bot picks General enquiry), no longer skipped as a booking form (8 of 25 'booking' skips since
>   BUG1 were such contact forms). A list of nothing but bookings / client requests is still a booking form.

> **16 Dec update (Ray 15 Dec 23:50 "many of these shouldn't be blocking"; 23:53 "yes click them i agree";
> 16 Dec 00:13 "send by hand", no automatic email moves).**
>
> - **Multi-page forms** are filled page by page (`submit._next_step`): the same answers on every page, Next /
>   Continue pressed, a page that won't move on gets its empty boxes answered and one more press. A later page with a
>   CAPTCHA goes to Ray's CAPTCHA queue; one with bank / tax / ID / password boxes or an account sign-up is skipped.
> - **Required consent / terms boxes are ticked** (`forms.tick_required_consents: true`, `inspect.CONSENT`):
>   privacy, "I agree to be contacted", terms and conditions, "my details are correct", GDPR. Never optional
>   marketing / newsletter boxes, never a declaration / credit check / signature box, never anything on a sign-up,
>   account or payment page. `ALLOW_PRIVACY_TICKBOX=no` still turns all ticking off. Ticked boxes are listed in
>   `auto_answered` (proof).
> - A required group of check boxes ("Services you're interested in") gets the closest option, like a radio group;
>   a reference / job number box gets "New enquiry"; a required "prove you're human" question makes it a CAPTCHA
>   form (Ray's queue).
> - One-page sites: a page-wide `aria-hidden` or a theme class like `section-hp-contact` no longer makes every box a
>   "honeypot"; reveal-on-scroll boxes are shown by a quick scroll before the form is read.
> - **Their side, never evaded** (no other IP, user agent or fingerprint, no retries meant to slip past a block):
>   firewall 403 / 406 / 429 or a block page, and "their own email is broken" (SMTP errors, CF7 mail_failed, "please
>   email us at …") go to Ray's **📮 Send by hand** list (Mini App Forms tab, `/assist hand`; max 30 a day, best firms
>   first; he taps Sent or Skip; nothing is sent automatically, nobody is moved to email). An expired page (WordPress
>   `rest_cookie_invalid_nonce`, "Please refresh the page", HTTP 404 / 409 from the form's endpoint) gets one more try
>   on a freshly loaded page (`?_cb=`) 15 minutes later. HTTP 5xx: "we can't tell whether it arrived", one more try
>   6 hours later, then the form is marked broken.
> - Pacing happens before the page loads, so a form is loaded, filled and sent within seconds (never minutes later).
> - `python -m leadbot.forms.requeue_fixed` (dry run; `--apply`) gives firms skipped or failed for these reasons one
>   more try; the forms lane runs it once by itself after this release.


> **Current rule (Ray, 15 Dec 17:34), which replaces the "skip the form" advice further down.**
> *"asks for property address then put our office address; a required question we can't answer > answer what u
> think using our data; who are you > doesn't mean u need to put contractor, put anything… we just want their
> attention to see our message; all these type of questions… make it relatable to us and answer, don't ignore them"*
>
> The forms lane never skips or fails a form because of a **required** box it could fill. The code is in
> `leadbot/forms/answers.py`, used by `inspect.classify` and by `unblock.fill_empty` (for boxes the site asks for only
> after the click, e.g. ASP.NET "All fields are required").
>
> | Required box | Answer |
> |---|---|
> | Address / property address / site address / location of the property | our registered office **71-75 Shelton Street, London WC2H 9JQ** (from `config/company_profile.yaml`; shortened to "71-75 Shelton Street" for small boxes) |
> | Street / address line 1 · house or building number · address line 2 · town / city · county · postcode | 71-75 Shelton Street · 71-75 · Covent Garden · London · Greater London · WC2H 9JQ |
> | Flat / unit number · block or development name | N/A (a *required* flat number or tenancy box still marks a residents' repair form, which the wrong-form guard avoids) |
> | "Who are you" / I am a / you are / enquiry type / reason (select or radio) | Other / Something else, then Supplier / Contractor / Maintenance, then Business / Commercial / Partnership, then General enquiry. If none exists: the option closest to a property-maintenance business (Managing agent, Freeholder, Developer, Landlord, Property owner…). Tenant / buyer / applicant only if nothing else exists. Never "Unsubscribe". |
> | How did you hear about us | Online search (or Search engine / Google / Website / Other in a list) |
> | Budget / price range | "Not sure" if offered, else the lowest range; a text box gets "Not sure - every job is quoted" |
> | Dates (move-in, viewing, start, preferred day) | the next working day (date boxes in their own format, text boxes dd/mm/yyyy; "ASAP" / "Flexible" in a list) |
> | Number of properties / units / bedrooms | the smallest option, or 1 |
> | Company / business name · job title · website · subject | ConstFix Ltd · Manager · constfix.co.uk · "Repairs and maintenance contractor" |
> | Title | Mr |
> | Any other required free text | "Repairs and maintenance contractor - London" (shorter versions for small boxes) |
>
> **Still never filled:** honeypots, marketing / newsletter boxes, CAPTCHAs, and bank, tax, ID or password boxes:
> sort code, account number, IBAN, card, UTR, VAT number, NI number, passport, driving licence, date of birth,
> password. A form that **requires** one of these is skipped with that reason. A required file upload, a privacy tick
> Ray hasn't allowed, and a phone box whose pattern our number can't match are also still skipped. A CAPTCHA or
> anti-spam *question* box ("What is 3 + 4?", "Type the characters shown", a CF7 quiz) is never answered by the bot,
> not even with "a line about us": it stays empty for the CAPTCHA rules (`answers.is_captcha_box`).
>
> Every send logs what was answered for us in the `form_sent` event: `auto_answered: [{label, as}]`, where `as` is
> the kind of answer (e.g. "our office address"), never the long value. `python -m leadbot.forms.proof_audit`
> prints it per send ("answered for us: …").

This is for agent 2, to widen field matching. It was prompted by the live skip *"required fields we can't fill
honestly: Your Tele (required)"*.

**Method.** I sampled 39 firms that Ray's 8–10 Dec run marked **Sent** with route `form`
(`data/seed/forms_used.csv`):

- 18 tagged `block`, 1 tagged `letting`;
- 20 untagged block / lettings / management firms.

I read each contact page with WebFetch on 15 Dec and submitted nothing. WebFetch shows the **rendered text only**: labels, helper
text, select/radio options and required markers, but **not** `name` / `id` / `type` attributes or placeholders,
and nothing from forms built by JavaScript. So:

| Result | Sites |
|---|---|
| Form with readable labels | **27** |
| Form present but rendered by JavaScript / placeholder-only (no labels in the text) | 7 (everpresent.london, lmssheridans.com, cecpm.biz, joandcoprop.com, tyersyanmanagement.com, aspire-management.co.uk; msestates.co.uk now shows a CAPTCHA image) |
| No form found on the site's contact page, or site unreachable | 5 (pbmlimited.co.uk, sussexblockmanagement.com, langford-rae.co.uk, ccpropman.com, ultraestates.co.uk robots.txt unreachable) |

Counts below are **out of the 27 readable forms**. A partly readable form counts only for what was visible.

## 1. Field families: how often, and the labels seen

| Field | Forms (of 27) | Required where shown | Labels seen (verbatim) |
|---|---|---|---|
| Message / free text | **23** | 8 | Message · Your message · Your Message · Comment or Message · Additional Notes · How can we help? · Your requirements · Tell us about your building or situation · Message (Details on the property you have) · Message + helper "Please give us a brief description about your enquiry" · Message (validation: "at least 10 characters") |
| Email | **22** | 14 | Email · Email address · Email Address · E-Mail Address · Your email address |
| Name: one field | 15 | 6 | Name · Your name · Full name · Full Name |
| Name: First + Last | 7 | 5 | First name + Last name · First Name + Surname · Name with **First / Last sub-fields** (Gravity Forms style; placeholder "First Last") |
| **Phone** | **14** | **7** | Phone · Phone number · Phone number (optional) · Telephone · Telephone Number · Contact Number · Phone No. · Phone / Mobile. Live skip on 15 Dec: **"Your Tele (required)"** |
| Enquiry type / service (select) | 4 | 1 | What do you need? · Enquiry type · I'm interested in · Subject (select) |
| "I am a" / role (select) | 1 | – | I am a: Freeholder / RMC director / Leaseholder / RTM company member / Other |
| Property / building location or address | 5 | 1 | Property location (select of towns + "Other (please specify in message)") · Building location · Location · Property address · Site Address (if relevant) |
| Number of units / flats | 2 | – | Number of units · Approximate number of flats |
| Property type (select) | 1 | – | Type: Room To Let / Studio / Flat / … / Garage |
| Nearest branch | 1 | ? | Nearest Branch? |
| Preferred contact method | 5 | 2 | Preferred method of contact? (Either / Email / Telephone) ×2 · Preferred Method (radio: Call me / E-mail me) ×2 · checkboxes "contact me by telephone / email / SMS" ("You must select at least one method of contact") |
| Title (select) | 3 | 0 | Mr, Mrs, Ms, Miss, Dr … also **Mx, Misc, Other** on two of them |
| Subject (text) | 1 | – | Subject |
| File upload | 2 | 0 | Attach Files ("Attachments (0)") |
| "Website" field | 2 | 0 | Website: the **first** field on one form (before Your name), the last on another. Probably a honeypot (see §2) |
| Explicit honeypot | 2 | – | "Do not fill this in" · "Instagram" with the note *"This field is for validation purposes and should be left unchanged."* |
| **Company / organisation** | **0** | – | not seen on any of the 27 |
| **How did you hear about us** | **0** | – | not seen on any of the 27 |

## 2. What this means for matching (suggestions for agent 2; facts only, per docs/MEMORY.md)

### Phone
- **Phone is on about half the forms and required on a quarter.** Match by label **prefix**, not the whole word.
- Suggested label regex:
  `(?i)\b(tel|tele|teleph\w*|phone|ph\.?|mobile|mob\.?|contact (no|number)|phone no\.?|call(back)? number)\b`
  - Truncated labels: "Your Tele (required)".
  - Mixed labels: "Phone / Mobile".
- Suggested attribute checks:
  - `type="tel"`;
  - `name` / `id` matching `(?i)^(your-)?tel(-\d+)?$|phone|mobile|telephone`. Contact Form 7's default name for a `[tel]` tag is `tel-NNN`, or `your-tel` in many themes.
  - The `autocomplete="tel"` attribute.
- **Fill only with a number docs/MEMORY.md allows.** Never 020 8144 8113.
  - With no allowed number, the field can only be left empty when it is optional (7 of the 14).
  - Optional phone fields often say so in the label, e.g. "Phone number (optional)".

### Honeypots (do NOT fill)
Of the 27 forms, 2 had an explicit honeypot and 2 more had a suspicious "Website" field. One more site, outside the
sample (a council page found by web search), used the same Gravity Forms note as Keys Residential with the label **"Phone"**. Rules:
- **Never fill a field that isn't visible to a person.** That means any of:
  - `display:none`, `visibility:hidden`, zero size or off-screen;
  - `aria-hidden="true"`;
  - inside a hidden parent.
- Skip fields whose label or description says "do not fill", "leave this empty" / "leave … unchanged", or
  "for validation purposes".
- Skip containers with class `gform_validation_container`. Gravity Forms gives its honeypot a random label such as
  Name, Email, Phone, Comments, Company or Instagram. So **a label match on "Phone" is not enough: check
  visibility first.**
- Common honeypot names: `website` / `url` when hidden; `honeypot`, `hp`, `bot-field`, `_wpcf7_ak_hp`,
  `fax`, `address2` when hidden.
- A visible "Website" field that is optional: leave it empty. ConstFix's site may be a fact in MEMORY.md, but
  filling an optional field gains nothing and risks a honeypot.

### Selects and radios: honest neutral choices
| Field | Pick (if present) | If none fits |
|---|---|---|
| Enquiry type / What do you need / Subject / I'm interested in | **General enquiry** / "General Enquiry" / **Other** | If required with only service options (e.g. "Full Property Management"), skip the form: claiming one would be dishonest |
| "I am a" (Freeholder / RMC director / Leaseholder / RTM member / Other) | **Other** | skip if no "Other" |
| Property location (towns + "Other (please specify in message)") | **Other**, and the message already says who we are | skip if no "Other" |
| Preferred contact method | **Email** (Either / Email / Telephone; "E-mail me") | – |
| Contact-method checkboxes (telephone / email / SMS, at least one) | tick **email** only | – |
| Title (Mr/Mrs/…/Mx/Misc/Other) | leave unset when optional (all 3 seen were optional) | if required: the sender's real title only if MEMORY.md has one, else skip |
| Property type / Nearest branch / Number of units | leave unset when optional | if required: skip the form (no honest answer for a supplier enquiry) |
| Property address / Building location / Site address | leave empty when optional | if required: skip, or "N/A – supplier introduction" only if agent 2's rules allow free-text N/A |

### Name / email / message
- Name comes in three shapes:
  - one field (15);
  - First + Last as separate fields (5);
  - one "Name" label over two sub-inputs (2, Gravity Forms: `input_N.3` first, `input_N.6` last).
- Email labels are all variants of "email" / "e-mail": `(?i)e-?mail`.
- Message wording varies widely. Match by element (`textarea`) first, then the label:
  `(?i)message|comment|notes|enquiry|requirements|how can we help|tell us|details`.
  - One form validates "at least 10 characters".

### Consent / privacy wording
| Kind | Forms (of 27) | Examples (first words) |
|---|---|---|
| Consent **checkbox** | 2 (+1 outside the 27: lmssheridans.com) | "I agree to Atlas using my details to respond to this enquiry" · "I consent to having this website store my submitted information so they can…" (Gravity Forms GDPR field, marked required) · "I consent to LMS Sheridan's Ltd contacting me via email or telephone…" |
| **Notice only** (no checkbox) | 6 | "By submitting this form, you agree that we may contact you about…" · "By submitting this form, you agree to our Privacy Policy and Terms & Conditions." · "By submitting this form, you agree to be contacted regarding your enquiry" · "By submitting this form you agree to our privacy policy." · "Please read our privacy notice for information on how we use your details." (×2, same agency platform) |
| reCAPTCHA notice ("This site is protected by reCAPTCHA and the Google Privacy Policy…") | 3 | The text that goes with invisible reCAPTCHA (v3 / badge). Listed in §5: Sent on 8–10 Dec, but **skipped from now on** (Ray's no-CAPTCHA rule) |

Consent checkboxes that only allow a **reply to this enquiry** (or storing the details for that) can be ticked
honestly. **Marketing / newsletter opt-ins: leave unticked.**

## 3. Two form shapes worth special-casing
1. **"Preferred method of contact? / Nearest Branch? / Additional Notes" + privacy-notice link** (southernbrook.co.uk,
   circaproperty.co.uk). This is an estate-agency platform form. Name / email / phone are **not labelled in the
   page text**, so they're probably placeholder-only. Match by placeholder and `type`.
2. **"Preferred Method (Call me / E-mail me) / Title / First Name* / Surname* / E-Mail Address* / Phone No.* /
   Message"** (locusestates.com, propsis.com). Another agency platform. **Phone is required**, so these can only
   be sent with an allowed number.

## 4. Per-site notes (27 readable forms)
| Site | Fields in order (* = required where shown) |
|---|---|
| estemanagement.co.uk | Name*, Email* (+ reCAPTCHA notice) |
| blockag.co.uk | Full name, Email address, Telephone, Number of units, Property address, Your requirements |
| rentmyblock.co.uk | Name*, Email*, Message (Details on the property you have) |
| ashdeanmanagement.com | Your name*, Phone number*, Email address*, Property location* (select), What do you need?* (select), Your message |
| conceptpropertymanagement.co.uk | Name, Phone, Email, Message |
| fortemproperty.co.uk | Name*, Email*, Phone, Building location, Message* |
| amanahassets.co.uk | Name, Email*, Attach Files (+ reCAPTCHA notice) |
| atlas-management.co.uk | Website (first!), Your name, Email, Telephone, Enquiry type (select), Location, Approximate number of flats, How can we help?, consent checkbox |
| coadyphillips.co.uk | Name, Email, Message |
| southernbrook.co.uk | Preferred method of contact? (Either/Email/Telephone), Additional Notes (+ unlabelled fields), privacy-notice link |
| ltpsl.com | "Do not fill this in" (honeypot), Your name, Email address, Phone number (optional), I am a (select), Tell us about your building or situation |
| rubican.co.uk | First name*, Last name*, Email*, Phone* (country flag), Message* |
| spaceestates.com | Title (select), contact details (unlabelled), notice "By submitting this form, you agree that we may contact you…" |
| cutteridgeyork.com | Name, Email*, Subject, Comment or Message*, Website |
| defriespm.com | Name* (First/Last), Email*, Phone*, Your Message* |
| lessel.co.uk | First Name, Surname, Contact Number, Email Address, Message |
| propertymanagementcompany.uk | Message* (other fields not in the page text) |
| keysresidential.co.uk | "Instagram" honeypot ("…should be left unchanged"), Name* (First/Last), Phone*, Email*, Message*, notice |
| nexusppm.co.uk | Your name*, Phone number*, Your email address*, Your message*, notice |
| samuelestates.com | Name*, Email*, Phone number, I'm interested in (select), Message, notice |
| vxblockmanagement.co.uk | Name, Email*, Site Address (if relevant), Attach Files (+ reCAPTCHA notice) |
| circaproperty.co.uk | Preferred method of contact?* (Either/Email/Telephone), Nearest Branch?, Additional Notes, privacy-notice link |
| locusestates.com | Preferred Method (Call me/E-mail me), Title (select incl. Mx/Misc), First Name*, Surname*, E-Mail Address*, Phone No.*, Message |
| barroque.co.uk | Full Name, Email Address, Subject (select: Sales / Lettings / Commercial / Property Valuation / Other), Message (min 10 chars) |
| propsis.com | as locusestates.com; plus a Gravity Forms form: Name* (First/Last), Email*, Phone / Mobile*, Comment or Message*, GDPR Agreement* |
| blackhorseestates.co.uk | Type (property-type select), Personal Info (unlabelled), Your Message, contact-method checkboxes (telephone/email/SMS, ≥1) |
| oakblock.uk | First Name, Last Name, Email, Message |

## 5. Forms with the invisible-reCAPTCHA notice that were Sent on 8–10 Dec (skipped from now on: intended)

**Ray's rule is no CAPTCHA forms.** The checker and the forms lane treat reCAPTCHA v3 / invisible reCAPTCHA as a
CAPTCHA, so these firms are **skipped from now on**. That is intended, not a bug to fix. They show that some
reCAPTCHA-v3 forms did go through by hand on 8–10 Dec. A wider CAPTCHA rule therefore loses a few real form leads,
but it keeps Ray's rule.

| Firm (forms_used.csv) | Site | Status, date | How the notice appears (page text, 15 Dec) | Form |
|---|---|---|---|---|
| Este Management (block) | estemanagement.co.uk | Sent, 9 Dec | One line under the form: "This site is protected by reCAPTCHA and the Google Privacy Policy and Terms of Service apply." No checkbox or challenge in the page text: the badge-only (v3 / invisible) style | Name*, Email*, Send |
| Amanah Asset Management (block) | amanahassets.co.uk | Sent, 9 Dec | The same notice line under the form | Name, Email*, Attach Files ("Attachments (0)"), Send / Cancel |
| VX Block Management | vxblockmanagement.co.uk | Sent, 8 Dec | The same notice line under the form (and a separate cookie banner, Decline / Accept) | Name, Email*, Site Address (if relevant), Attach Files ("Attachments (0)"), Send |

- Amanah and VX share the same widget layout ("Attach Files", "Attachments (0)", "Send"). It looks like one hosted
  website-builder form; that is an inference from the page text. Este has the same notice and "Send" button
  without the attachment control.
- **msestates.co.uk** (MS Estates, Sent 8 Dec) now shows a **visible CAPTCHA image** on its contact page. It is
  skipped either way.
- How to recognise them in HTML is agent 2's checker: `www.google.com/recaptcha/api.js?render=<sitekey>`,
  `grecaptcha.execute`, the `.grecaptcha-badge` element, or this notice text.
