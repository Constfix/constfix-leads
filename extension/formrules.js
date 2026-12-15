// ConstFix form helper: the bot's own form rules, ported from leadbot/forms/inspect.py and browser.py so the helper
// fills a form exactly the way the bot would. Pure functions over the page DOM; no network, no storage.
// It never touches a CAPTCHA widget: CAPTCHA fields are found only so they can be left for Ray.
(function (root) {
  "use strict";
  if (root.CFRules) return;

  const W = "(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)";
  const re = (s, f = "i") => new RegExp(s, f);

  const CONTACT_LINK = /contact|enquir|inquir|get[\s_-]?in[\s_-]?touch/i;
  const QUIZ = re(
    "captcha|anti[\\s-]?spam|spam\\s+(?:check|question|protection)|are\\s+you\\s+(?:a\\s+)?human|" +
    "not\\s+a\\s+(?:ro)?bot|prove\\s+you(?:'re|\\s+are)\\s+(?:a\\s+)?human|human\\s+(?:check|verification)|" +
    "security\\s+(?:question|code|check)|verification\\s+code|enter\\s+the\\s+(?:code|characters|letters)|" +
    "type\\s+the\\s+(?:code|characters|letters|word)|" +
    "\\b\\d{1,2}\\s*(?:\\+|×|\\*|plus|minus|times)\\s*\\d{1,2}\\b|" +
    "\\b\\d{1,2}\\s*(?:-|−|x)\\s*\\d{1,2}\\s*(?:=|\\?)|" +
    `\\b(?:${W}|\\d{1,2})\\s+(?:plus|minus|times|multiplied\\s+by|added\\s+to)\\s+(?:${W}|\\d{1,2})\\b|` +
    `(?:what\\s+is|how\\s+much\\s+is|solve|calculate)\\s+(?:${W}|\\d{1,2})\\s*(?:-|−|x)\\s*(?:${W}|\\d{1,2})\\b|` +
    `sum\\s+of\\s+(?:${W}|\\d{1,2})\\s+and\\s+(?:${W}|\\d{1,2})`);
  const MARKETING = re(
    "marketing|newsletter|mailing\\s+list|e-?mail\\s+list|subscri|promotion|promotional|special\\s+offers?|\\boffers?\\b|" +
    "discount|keep\\s+me\\s+(?:informed|updated|posted|in\\s+the\\s+loop)|latest\\s+(?:news|offers|updates|properties|listings)|" +
    "\\bnews\\b|hear\\s+(?:about|more\\s+about)|third[\\s-]+part(?:y|ies)|\\bpartners?\\b|carefully\\s+selected|" +
    "selected\\s+(?:companies|organisations|organizations)|\\bevents\\b|products?\\s+(?:and|&)\\s+services|" +
    "(?:receive|send\\s+me|get)\\s+(?:occasional\\s+|regular\\s+|future\\s+)?(?:e-?mails?|information|communications?|updates|" +
    "news|messages|texts?|sms|offers)|\\bsms\\b|text\\s+messages?|\\bby\\s+post\\b|property\\s+alerts?|\\balerts?\\b|" +
    "opt[\\s-]?in|similar\\s+(?:products|services)|other\\s+(?:products|services)");
  const PRIVACY = re(
    "privacy\\s+(?:policy|notice|statement)|\\bprivacy\\b|terms(?:\\s+(?:and|&)\\s+conditions|\\s+of\\s+(?:use|service|business))?|" +
    "data\\s+protection|\\bgdpr\\b|" +
    "(?:stor|process|us|hold|retain|record|collect|keep)\\w*\\s+(?:of\\s+)?my\\s+(?:personal\\s+)?(?:data|details|information)|" +
    "i\\s+(?:have\\s+read|accept|agree|consent)|" +
    "(?:respond|reply|deal|handle|answer)\\w*\\s+(?:to\\s+|with\\s+)?(?:my|this|the)\\s+(?:enquiry|inquiry|request|message|query)|" +
    "contact(?:ed)?\\s+(?:me\\s+)?(?:about|regarding|in\\s+relation\\s+to|in\\s+response\\s+to)\\s+(?:my|this)\\s+" +
    "(?:enquiry|inquiry|request|message|query)");
  const tickKind = t => MARKETING.test(t || "") ? "marketing" : PRIVACY.test(t || "") ? "privacy" : "other";

  const NEVER = [
    ["flat_number", "\\b(?:flat|apartment|unit)\\s*(?:no\\.?|number|#)?\\b"],
    ["property_address", "property\\s+(?:address|postcode|post\\s+code|location|details|town|city|area)|\\byour\\s+property\\b|block\\s+name|development\\s+name"],
    ["postcode", "post\\s*code|postal\\s*code|\\bzip\\b"],
    ["address", "\\baddress\\b|\\bstreet\\b|\\baddr\\b|address\\s*line|line\\s*[12]\\b|house\\s+(?:no|number|name)|\\bbuilding\\b|\\bcounty\\b"],
    ["date_of_birth", "date\\s+of\\s+birth|\\bdob\\b|birth\\s*day|\\bage\\b"],
    ["budget", "budget|price\\s+range|how\\s+much|\\bspend\\b|\\bamount\\b|£"],
    ["password", "password"],
  ].map(([c, p]) => [c, re(p)]);
  const KINDS = [
    ["heard", "hear\\s+(?:about|of)\\s+us|how\\s+did\\s+you\\s+(?:hear|find|come\\s+across)|where\\s+did\\s+you\\s+(?:hear|find)|find\\s+out\\s+about\\s+us|\\breferr(?:al|ed)\\b|\\blead\\s+source\\b|\\bsource\\b"],
    ["contact_method", "(?:preferred|best)\\s+(?:method|way|means)|contact\\s+(?:method|preference)|how\\s+(?:should|would|can|do)\\s+(?:we|you\\s+like\\s+us\\s+to)\\s+(?:contact|reach|get\\s+in\\s+touch)|(?:contact|reply|respond)\\s+(?:me\\s+)?(?:by|via)\\b|preferred\\s+contact"],
    ["best_time", "best\\s+time|time\\s+to\\s+(?:call|contact|ring)|when\\s+(?:should|can|is\\s+best\\s+to)\\s+(?:we\\s+)?call|convenient\\s+time|\\bavailability\\b|call\\s*back\\s+time"],
    ["country", "\\bcountry\\b"],
    ["city", "\\btown\\b|\\bcity\\b"],
    ["who", "are\\s+you\\s+an?\\b|\\bi\\s+am\\s+an?\\b|\\bi'?m\\s+an?\\b|who\\s+are\\s+you|your\\s+role|you\\s+are\\s+an?\\b|type\\s+of\\s+(?:customer|client|enquir\\w*|contact)|\\benquirer\\b|customer\\s+type|client\\s+type|interested\\s+in\\s+(?:buying|selling|letting|renting)|\\brelationship\\b"],
  ].map(([k, p]) => [k, re(p)]);
  const KIND_TEXT = { heard: "Online search", contact_method: "Email", best_time: "Any time", country: "United Kingdom",
                      city: "London", who: "Contractor" };
  const KIND_PREF = {
    heard: ["search\\s*engine|google|bing|internet|online|web\\s*search|\\bweb\\b|website", "^other\\b|\\bother\\b"],
    contact_method: ["e-?mail", "phone|telephone|call"],
    best_time: ["\\bany\\s*time|anytime|no\\s+preference|flexib|whenever|all\\s+day|either"],
    country: ["united\\s+kingdom|^\\s*uk\\s*$|great\\s+britain|^\\s*gb\\s*$|^\\s*england\\s*$|^\\s*britain\\s*$"],
    // 'who are you / I am a…': supplier / contractor / other first; never resident, tenant, landlord, buyer, seller
    who: ["\\bcontractors?\\b|\\bsuppliers?\\b|\\btrades?(?:people|person|man|men)?\\b|service\\s+provider",
          "^other\\b|\\bother\\b|something\\s+else", "business|company|commercial|corporate|organi[sz]ation",
          "partner|professional"],
  };
  const NO_SOLICIT = re(
    "\\bno\\s+(?:sales|solicitations?|soliciting|marketing|cold[\\s-]?call\\w*)\\b|\\bunsolicited\\b|\\bsolicitations?\\b|" +
    "\\b(?:not|never)\\s+(?:for|accept\\w*|welcome|want|respond\\s+to|reply\\s+to)\\s+(?:any\\s+)?(?:sales|marketing|solicit\\w*|cold)|" +
    "(?:don't|do\\s+not)\\s+(?:use\\s+this\\s+form\\s+)?(?:for\\s+)?(?:send\\s+(?:us\\s+)?)?(?:sales|marketing|solicit)|" +
    "\\bsales\\s+(?:enquiries|inquiries|calls|emails|pitches)\\s+(?:will|are|is)\\s+(?:not|be\\s+ignored|ignored)");
  const OWN_MAILINGS = /\bwe\s+(?:will\s+)?(?:never|not|won't|do\s+not|don't)\s+(?:send|share|sell|pass)/i;
  const RESIDENT = re(
    "report\\s+(?:a|an)\\s+(?:repair|fault|problem|issue|defect|maintenance)|repairs?\\s+request|maintenance\\s+request|" +
    "request\\s+a\\s+repair|repairs?\\s+reporting|tenant\\s+(?:portal|login|repair)|resident\\s+(?:portal|login|repair)|fixflo");
  const RESIDENT_FIELD = re("\\b(?:flat|apartment|unit)\\s*(?:no\\.?|number|#)?\\b|property\\s+address|block\\s+name|" +
                            "development\\s+name|tenancy|your\\s+landlord|tenant\\s+(?:name|ref)");
  const CAREERS = /careers?\b|vacanc|job\s+application|apply\s+for\s+(?:this|a|the)\s+(?:job|position|role)|\bcv\b|curriculum\s+vitae|r[ée]sum[ée]/i;
  const ROLES = [
    ["email", "e-?mail"],
    ["phone", "phone|\\btel(?:e|ephone)?\\b|\\btel\\.|\\bmob(?:ile)?\\b|mobile|contact\\s*(?:no|number|tel)"],
    ["website", "website|web\\s*site|\\burl\\b|web\\s*address"],
    ["company", "compan|organi[sz]ation|business\\s+name|\\bbusiness\\b|\\bfirm\\b|employer"],
    ["first_name", "first[\\s_-]?name|\\bfname|given|forename"], ["last_name", "last[\\s_-]?name|\\blname|surname|family[\\s_-]?name"],
    ["name", "\\bname\\b|full[\\s_-]?name|your[\\s_-]?name"], ["subject", "subject|topic|regarding"],
    ["job_title", "job[\\s_-]?title|\\bposition\\b"],
    ["message", "message|enquiry|inquiry|comment|details|how\\s+can\\s+we\\s+help|question"],
  ].map(([r, p]) => [r, re(p)]);
  const SELECT_PREF = ["^general(?:\\s+(?:enquiry|enquiries|inquiry|inquiries|question|query|questions))?$",
    "\\bgeneral\\s+(?:enquir|inquir|query|question)",
    "\\bcontractors?\\b|\\bsuppliers?\\b|\\btrades?(?:people|person|man|men)?\\b|\\bpartnership|" +
    "\\bbusiness\\s+(?:enquir|inquir|opportunit|development)|\\bnew\\s+business\\b|\\bb2b\\b|work\\s+with\\s+us",
    "^other\\b|\\bother\\b|something\\s+else|not\\s+listed", "\\bgeneral\\b",
    "^(?:enquiry|inquiry|question|query|contact|information|info)$", "enquir|inquir"];
  const RADIO_PREF = ["\\bgeneral\\b", "\\bcontractors?\\b|\\bsuppliers?\\b", "^other\\b|\\bother\\b|something\\s+else",
                      "enquir|inquir", "e-?mail"];
  const LAST_RESORT = ["\\blandlords?\\b", "\\b(?:property|home)\\s*owners?\\b|\\bowners?\\b", "\\bleaseholders?\\b",
    "\\btenants?\\b", "\\bapplicants?\\b", "\\blettings?\\b|\\brent(?:al|als|ing)?\\b", "\\bsales?\\b",
    "\\bbuy(?:er|ers|ing)?\\b|\\bpurchas", "\\bsell(?:er|ers|ing)?\\b|\\bvendors?\\b", "valuation"];
  const UNFIT = re("report\\s+(?:a\\s+)?(?:repair|fault|defect|issue|problem)|repair\\s+request|maintenance\\s+(?:request|issue)|" +
    "\\bemergenc|\\bcomplain|\\bcareers?\\b|\\bjobs?\\b|vacanc|recruit|\\bpress\\b|\\bmedia\\b|\\bviewings?\\b|" +
    "book(?:ing)?\\s+(?:a\\s+)?(?:viewing|appointment|valuation)|\\bpay(?:ment|ing)?\\b|\\barrears\\b|\\brent\\s+account|" +
    "unsubscribe|\\bi\\s+am\\s+a\\s+(?:resident|tenant|leaseholder)|\\bresidents?\\b|reporting\\s+an?\\s+issue|" +
    "\\bbuyers?\\b|\\bsellers?\\b|\\bvendors?\\b|managing\\s+agent");
  const TEXT_TYPES = new Set(["text", "email", "tel", "url", "search", "textarea", "", "input"]);
  const HONEYPOT = re("validation\\s+purposes|leave\\s+(?:this|it)\\s+(?:field\\s+)?(?:blank|empty)|" +
    "\\b(?:do\\s+not|don'?t)\\s+fill\\b|if\\s+you\\s+are\\s+(?:a\\s+)?human|humans?\\s+(?:should|must)\\s+leave|" +
    "\\bhoneypot\\b|\\bhp[_-]?field\\b");
  const HP_CLS = '.gform_validation_container, [class*="honeypot"], [id*="honeypot"], [class*="hp-field"], ' +
                 '.ohnohoney, .akismet-fields-container, .wpforms-field-hp, .nf-field-hp, [class*="-hp-"]';
  const FILLER = new Set(["your", "required", "please", "enter", "the", "a"]);
  const FIRST_WORDS = new Set(["first", "forename", "forenames", "given", "name", "names"]);
  const FIRST_NEED = new Set(["first", "forename", "forenames", "given"]);
  const LAST_WORDS = new Set(["last", "surname", "family", "name", "names"]);
  const LAST_NEED = new Set(["last", "surname", "family"]);
  // thank-you redirect (whole words only, so '/consent' never counts) and plain success / error wording
  const THANKS_URL = /(?:^|[/?&#._=-])(?:thank(?:s|[-_]?you)?|success(?:ful(?:ly)?)?|sent|submitted|confirm(?:ation|ed)?|received|complete[d]?|done)(?:$|[/?&#._=-])/i;
  const SUCCESS = /thank\s*(?:you|s)\b|has\s+been\s+(?:sent|received|submitted)|was\s+sent|message\s+sent|sent\s+successfully|successfully\s+(?:sent|submitted|received)|be\s+in\s+touch|get\s+back\s+to\s+you|\bsubmitted\b|we\s+have\s+received/i;
  const ERROR = /\berror\b|\binvalid\b|is\s+required|required\s+field|please\s+(?:fill|complete|enter|check|correct)|failed\s+to\s+send|could\s+not\s+be\s+sent|couldn't\s+be\s+sent|was\s+a\s+problem|try\s+again|captcha|robot|spam/i;
  const SUCCESS_SEL = ".wpforms-confirmation-container, .wpforms-confirmation-container-full, .gform_confirmation_message, " +
    "[id^='gform_confirmation_message'], .elementor-message-success, .nf-response-msg, .frm_message, .form-submission-text, " +
    ".w-form-done, .submitted-message, .hs-form__thankyou-message, [data-testid='formSuccessMessage'], " +
    "[data-hook='form-success-message'], .alert-success, .form-success, .success-message, .message-success, .contact-success, " +
    ".wpcf7 form.sent .wpcf7-response-output";
  const ERROR_SEL = ".wpforms-error-container, label.wpforms-error, .gform_validation_errors, .validation_error, " +
    ".elementor-message-danger, .nf-error-msg, .frm_error_style, .w-form-fail, .hs-error-msgs .hs-error-msg, " +
    ".form-submission-error, .alert-danger, .form-error, .error-message, .message-error, .contact-error, " +
    ".wpcf7 form.invalid .wpcf7-response-output, .wpcf7 form.failed .wpcf7-response-output, .wpcf7 form.spam .wpcf7-response-output";
  const INVALID_SEL = '[aria-invalid="true"], .wpcf7-not-valid, .gfield_error, .wpforms-error, .has-error, .is-invalid';
  const SUBMIT_SEL = "button[type=submit], input[type=submit], input[type=image], button:not([type])";
  // CAPTCHA response fields the site's own CAPTCHA writes into once Ray has solved it (read, never written)
  const CAPTCHA_RESPONSE = 'textarea[name="g-recaptcha-response"], textarea.g-recaptcha-response, ' +
    'textarea[name="h-captcha-response"], input[name="cf-turnstile-response"], input[name="frc-captcha-solution"], ' +
    'textarea[name="frc-captcha-solution"], input[name="mtcaptcha-verifiedtoken"]';
  const CAPTCHA_WIDGET = '.g-recaptcha, .h-captcha, .cf-turnstile, .frc-captcha, .mtcaptcha, #mtcaptcha, ' +
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[title*="captcha" i], [data-sitekey]';
  const CONSENT_BOX = /cookie|consent|gdpr|cmp|onetrust|cookiebot|cybot|didomi|cky|cmplz|osano|iubenda|termly|qc-cmp|sp_message|truste|usercentrics|cookiescript|moove|borlabs|privacy-banner|cn-|cookie-notice/i;
  const REJECT = /\b(?:reject|decline|deny|refuse|disagree)\b|do\s*n[o']t\s+agree|\bnot\s+agree|(?:only|strictly)\s+(?:necessary|essential)|(?:necessary|essential)(?:\s+cookies)?\s+only|use\s+(?:only\s+)?necessary|without\s+accepting|continue\s+without/i;
  const ACCEPTISH = /^\s*(?:accept|allow|agree|ok|okay|got\s+it|i\s+understand|yes)\b|accept\s+all|allow\s+all/i;

  // ---------------------------------------------------------------- DOM helpers
  const clean = s => (s || "").replace(/\s+/g, " ").trim();
  const txt = el => el ? clean(el.innerText || el.textContent) : "";
  const vis = el => {
    if (!el || !el.getClientRects().length) return false;
    const s = getComputedStyle(el);
    return s.visibility !== "hidden" && s.display !== "none" && parseFloat(s.opacity || "1") > 0.05;
  };
  const labelOf = el => {
    let t = el.labels && el.labels.length ? Array.from(el.labels).map(txt).join(" ") : "";
    if (!t && el.closest("label")) t = txt(el.closest("label"));
    if (!t) t = clean(el.getAttribute("aria-label"));
    if (!t && el.getAttribute("aria-labelledby"))
      t = el.getAttribute("aria-labelledby").split(/\s+/).map(i => txt(document.getElementById(i))).join(" ");
    if (!t) {
      let w = el.parentElement;
      for (let k = 0; k < 3 && w && w.tagName !== "FORM"; k++, w = w.parentElement) {
        if (w.querySelectorAll("input:not([type=hidden]), select, textarea").length > 1) break;
        t = txt(w); if (t) break;
      }
    }
    return t.slice(0, 200);
  };
  const ownWrap = el => {
    let w = el.parentElement, best = null;
    for (let k = 0; k < 4 && w && w.tagName !== "FORM"; k++, w = w.parentElement) {
      if (w.querySelectorAll("input:not([type=hidden]), select, textarea").length > 1) break;
      best = w;
    }
    return best;
  };
  const hpOf = (el, box) => {
    if (el.closest(HP_CLS) || el.closest('[aria-hidden="true"]')) return true;
    if (box) return false;
    if (el.getAttribute("tabindex") === "-1") return true;
    const r = el.getBoundingClientRect();
    if (r.width < 2 && r.height < 2) return true;
    if (r.right < 0 || r.bottom < -500 || r.left > (window.innerWidth || 1280) + 1000) return true;
    return false;
  };
  const groupOf = el => {
    const g = el.closest("fieldset, [role=radiogroup], .form-group, .gfield, .wpforms-field");
    const lg = g && g.querySelector("legend, .gfield_label, .wpforms-field-label");
    return (lg ? txt(lg) : (g ? txt(g) : "")).slice(0, 200);
  };
  const REQ = ".gfield_contains_required, .wpforms-field-required, .required, .is-required, " +
              ".wpcf7-validates-as-required, .wpcf7-acceptance:not(.optional)";
  const headingBefore = f => {
    let h = "";
    for (const e of document.querySelectorAll("h1,h2,h3,h4"))
      if (e.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING) h = txt(e);
    return h.slice(0, 200);
  };

  function describeField(el, i) {
    const type = (el.type || el.tagName).toLowerCase(), label = labelOf(el);
    const box = type === "checkbox" || type === "radio";
    const cls = typeof el.className === "string" ? el.className : "";
    const w = ownWrap(el);
    return {
      el, i, tag: el.tagName.toLowerCase(), type, name: el.name || "", id: el.id || "",
      ph: el.getAttribute("placeholder") || "", ac: el.getAttribute("autocomplete") || "", label,
      group: box ? groupOf(el) : "", value: el.value || "",
      req: !!(el.required || el.getAttribute("aria-required") === "true" || /required/i.test(cls) ||
              el.closest(REQ) || /\*/.test(label)),
      vis: vis(el) || (box && (Array.from(el.labels || []).some(vis) || vis(el.closest("label")))),
      hp: hpOf(el, box), note: w ? txt(w).slice(0, 200) : "",
      maxlen: el.maxLength > 0 ? el.maxLength : null, minlen: el.minLength > 0 ? el.minLength : null,
      pattern: el.getAttribute("pattern") || "",
      options: el.tagName === "SELECT" ? Array.from(el.options).map(o => ({ v: o.value, t: clean(o.text) })) : null,
    };
  }

  function describeForm(f, k) {
    const c = f.cloneNode(true);
    c.querySelectorAll("select, script, style, noscript").forEach(x => x.remove());
    const fields = Array.from(f.elements).filter(e => /^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName)).map(describeField);
    const btns = Array.from(f.querySelectorAll("button, input[type=button], input[type=submit], a, [role=button]"));
    const NEXT = /^(?:next|continue|next\s+step|proceed|go\s+to\s+step\s*\d+|step\s*\d+)\b/i;
    return {
      el: f, index: k, id: f.id || "", cls: typeof f.className === "string" ? f.className : "",
      action: f.getAttribute("action") || "", text: clean(c.textContent).slice(0, 3000), heading: headingBefore(f),
      vis: vis(f), fields, has_textarea: !!f.querySelector("textarea"),
      next_vis: btns.some(b => vis(b) && b.type !== "submit" && NEXT.test(clean(b.innerText || b.value || ""))),
    };
  }

  // ---------------------------------------------------------------- rules (inspect.py)
  function isHoneypot(f) {
    return !!f.hp || HONEYPOT.test([f.label, f.name, f.id, f.note].join(" "));
  }
  function namePart(f) {
    const words = ((f.label || f.ph || "").toLowerCase().match(/[a-z]+/g) || []).filter(w => !FILLER.has(w));
    if (!words.length || words.length > 4) return null;
    const set = new Set(words), sub = (a, b) => [...a].every(x => b.has(x)), meet = (a, b) => [...a].some(x => b.has(x));
    if (sub(set, FIRST_WORDS) && meet(set, FIRST_NEED)) return "first_name";
    if (sub(set, LAST_WORDS) && meet(set, LAST_NEED)) return "last_name";
    return null;
  }
  function role(f) {
    if (f.type === "email") return "email";
    if (f.type === "tel") return "phone";
    const ac = (f.ac || "").toLowerCase();
    if (/\bgiven-name\b/.test(ac)) return "first_name";
    if (/\bfamily-name\b/.test(ac)) return "last_name";
    if (/\btel\b/.test(ac)) return "phone";
    const part = namePart(f);
    if (part) return part;
    const key = [f.label, f.name, f.id, f.ph, f.ac].join(" ").toLowerCase();
    for (const [r, p] of ROLES) if (p.test(key)) return r;
    return "unknown";
  }
  const realOptions = opts => opts.filter(o => o.v !== "" && (o.t || "").trim() &&
    !/^\s*(?:-+|please|select|choose|pick|\(?none\)?$|n\/?a$)/i.test(o.t));
  function pickOption(opts, prefs) {
    const real = realOptions(opts);
    for (const p of prefs) {
      const rx = re(p);
      for (const o of real) if (rx.test(o.t) && !UNFIT.test(o.t)) return o.v;
    }
    return null;
  }
  function pickChoice(opts, prefs, required) {
    const pick = pickOption(opts, prefs);
    if (pick !== null) return [pick, "preferred"];
    if (!required) return [null, "none"];
    const real = realOptions(opts);
    const neutral = real.filter(o => !UNFIT.test(o.t) && !LAST_RESORT.some(p => re(p).test(o.t)));
    if (neutral.length) return [neutral[0].v, "neutral"];
    for (const p of LAST_RESORT) for (const o of real) if (re(p).test(o.t) && !UNFIT.test(o.t)) return [o.v, "last_resort"];
    return [null, "none"];
  }
  const kindOf = key => { for (const [k, p] of KINDS) if (p.test(key)) return k; return null; };
  const neverOf = key => { for (const [c, p] of NEVER) if (p.test(key)) return c; return null; };

  function phoneValue(identity, f) {
    const uk = identity.phone || "";
    const digits = uk.replace(/\D/g, "");
    if (!digits) return null;
    const intl = "+44 " + uk.replace(/^0+/, ""), intlD = "+44" + digits.slice(1);
    const ph = (f.ph || "").trim();
    let order;
    if (f.type === "number") order = [digits.startsWith("0") ? digits.slice(1) : digits, digits];
    else if (ph.startsWith("+") || ph.includes("+44")) order = [intl, intlD, uk, digits];
    else if (/^\d{9,}$/.test(ph)) order = [digits, intlD, uk, intl];
    else order = [uk, digits, intl, intlD, "44" + digits.slice(1)];
    let rx = null;
    try { rx = f.pattern ? new RegExp("^(?:" + f.pattern + ")$") : null; } catch (e) { rx = null; }
    for (const v of order) {
      if (f.maxlen && v.length > f.maxlen) continue;
      if (f.minlen && v.length < f.minlen) continue;
      if (rx && !rx.test(v)) continue;
      return v;
    }
    return null;
  }

  function noSolicitation(text) {
    return (text || "").split(/(?<=[.!?])\s+|\n/).some(s => NO_SOLICIT.test(s) && !OWN_MAILINGS.test(s));
  }

  function pickForm(forms) {
    let best = null, bestScore = -99;
    for (const f of forms) {
      const textareaNow = f.fields.some(x => x.tag === "textarea" && x.vis);
      if (!f.vis || !(textareaNow || (f.has_textarea && f.next_vis))) continue;
      if (/wp-comments-post/.test(f.action) || f.id === "commentform") continue;
      const meta = [f.id, f.cls, f.action, f.heading, f.text.slice(0, 300)].join(" ");
      const score = (CONTACT_LINK.test(meta) ? 2 : 0) - (RESIDENT.test(meta) || CAREERS.test(meta) ? 3 : 0);
      if (score > bestScore) { best = f; bestScore = score; }
    }
    return best;
  }

  // -> {notes, plan, form}. plan: [{el, act: fill|select|radio|tick, role?, value?, maxlen?}]
  // CAPTCHA text fields ("what is 3 + 4?", "type the code") go to notes.captcha_fields and are left for Ray.
  function classify(form, identity, opts) {
    const plan = [], fieldsOut = [], unfillable = [], blockers = [], captchaFields = [];
    let tickboxLabel = "", marketing = 0, messageSeen = false, residentField = false;
    const radios = new Map();
    const block = (label, cat) => { unfillable.push(label); blockers.push(cat); };
    for (const f of form.fields) {
      const t = f.type;
      if (["hidden", "submit", "button", "image", "reset"].includes(t) || !f.vis || isHoneypot(f)) continue;
      const label = f.label || f.ph || f.name;
      const key = [f.label, f.name, f.id, f.ph, f.group].join(" ").toLowerCase();
      const step = { el: f.el, label: label.slice(0, 80) };
      if (t !== "checkbox" && t !== "radio" && QUIZ.test(key) && !/g-recaptcha|h-captcha|turnstile/.test(f.name)) {
        captchaFields.push({ el: f.el, label: label.slice(0, 80) });       // Ray types this one himself
        continue;
      }
      let r;
      if (t === "checkbox") {
        r = tickKind(key);
        marketing += r === "marketing" ? 1 : 0;
        if (f.req && r === "privacy") { tickboxLabel = tickboxLabel || label; plan.push({ ...step, act: "tick" }); }
        else if (f.req) block(label, r === "marketing" ? "marketing_tickbox" : "other_tickbox");
      } else if (t === "radio") {
        const k = f.name || String(f.i);
        if (!radios.has(k)) radios.set(k, []);
        radios.get(k).push(f);
        continue;
      } else if (t === "file") {
        r = "file";
        if (f.req) block(label, "file_upload");
      } else if (f.tag === "select") {
        r = role(f);
        const kind = kindOf(key), never = neverOf(key);
        let choice = null;
        if (/title|salutation/.test(key) && f.options.some(o => o.t.toLowerCase() === "mr")) {
          choice = f.options.find(o => o.t.toLowerCase() === "mr").v;
        } else if (never) {
          r = never;
          if (f.req) block(label, never);
        } else if (KIND_PREF[kind]) {
          r = kind;
          if (f.req || kind === "country" || kind === "who") {
            choice = pickOption(f.options, KIND_PREF[kind]);
            if (choice === null && kind === "best_time") { const real = realOptions(f.options); choice = real.length ? real[0].v : null; }
          }
          if (choice === null && f.req) block(label, { who: "who_are_you", heard: "heard_about" }[kind] || kind);
        } else {
          const [c, how] = pickChoice(f.options, SELECT_PREF, !!f.req);
          choice = c;
          if (choice === null && f.req) block(label, "dropdown");
          if (how === "last_resort") step.last_resort = true;
        }
        if (choice !== null) plan.push({ ...step, act: "select", value: choice });
      } else if (TEXT_TYPES.has(t) || (t === "number" && role(f) === "phone")) {
        r = role(f);
        const never = ["email", "phone", "website"].includes(r) ? null : neverOf(key);
        if (f.tag === "textarea" && !never) { r = messageSeen ? "unknown" : "message"; messageSeen = true; }
        if (f.req && RESIDENT_FIELD.test(key)) residentField = true;
        if (r === "email") plan.push({ ...step, act: "fill", role: "email", maxlen: f.maxlen });
        else if (r === "phone") {
          const v = phoneValue(identity, f);
          if (v !== null) plan.push({ ...step, act: "fill", role: "phone", value: v, maxlen: f.maxlen });
          else if (f.req) block(label, "phone_format");
        } else if (r === "website") {
          plan.push({ ...step, act: "fill", role: "website", value: t === "url" ? "https://constfix.co.uk" : "constfix.co.uk", maxlen: f.maxlen });
        } else if (never) {
          r = never;
          if (f.req) block(label, never);
        } else if (["message", "name", "first_name", "last_name", "company", "subject", "job_title"].includes(r)) {
          if (r === "last_name" && !identity.last) { if (f.req) block(label, "last_name"); }
          else if (r === "job_title" && !f.req) { /* left empty */ }
          else {
            const st = { ...step, act: "fill", role: r, maxlen: f.maxlen };
            if (r === "name" && /full\s*name/.test(key) && identity.last) st.value = identity.full || `${identity.first} ${identity.last}`.trim();
            plan.push(st);
          }
        } else {
          const kind = kindOf(key);
          if (kind && f.req) { r = kind; plan.push({ ...step, act: "fill", role: kind, value: KIND_TEXT[kind], maxlen: f.maxlen }); }
          else if (f.req) block(label, "unknown_text");
        }
      } else {
        const never = neverOf(key);
        r = never || t;
        if (f.req) block(label, never || (["date", "datetime-local", "month", "week", "time"].includes(t) ? "date" : t));
      }
      fieldsOut.push({ label: label.slice(0, 80), type: t, role: r, required: !!f.req });
    }
    for (const [name, group] of radios) {
      const choices = group.map((g, n) => ({ v: String(n), t: g.label }));
      const glabel = group[0].group.slice(0, 80) || name;
      const key = (group[0].group + " " + name).toLowerCase();
      const req = group.some(g => g.req);
      const kind = kindOf(key);
      let pick = null;
      if (KIND_PREF[kind]) {
        pick = pickOption(choices, KIND_PREF[kind]);
        if (pick === null && kind === "best_time") { const real = realOptions(choices); pick = real.length ? real[0].v : null; }
        if (pick === null && req) block(`${glabel} (no fitting option)`, { who: "who_are_you", heard: "heard_about" }[kind] || kind);
      } else if (req) {
        const [p] = pickChoice(choices, RADIO_PREF, true);
        pick = p;
        if (pick === null) block(`${glabel} (no fitting option)`, "radio");
      } else {
        pick = pickOption(choices, RADIO_PREF);       // optional 'I am…' groups still get the right answer if offered
      }
      if (pick !== null) plan.push({ el: group[+pick].el, act: "radio", label: glabel });
      fieldsOut.push({ label: glabel, type: "radio", role: kind || "choice", required: req });
    }
    const meta = [form.text, form.heading, form.id, form.cls, form.action].join(" ");
    const path = location.pathname.replace(/[-_/]+/g, " ") + " " + location.search.replace(/[-_=&?]+/g, " ");
    const notes = {
      tickbox: !!tickboxLabel, tickbox_label: tickboxLabel.slice(0, 120), marketing_optins: marketing,
      no_solicitation: noSolicitation(document.body ? document.body.innerText : "") || noSolicitation(form.text),
      resident_repair_form: RESIDENT.test(meta) || RESIDENT.test(path) || residentField,
      careers: CAREERS.test(form.heading + " " + form.text.slice(0, 500) + " " + path + " " + document.title),
      unfillable_required: [...new Set(unfillable)].sort().slice(0, 10), blockers: [...new Set(blockers)].sort(),
      fields: fieldsOut, multi_step: !!form.next_vis, captcha_fields: captchaFields.map(c => c.label),
    };
    if (notes.tickbox && !opts.privacyTickAllowed) {
      notes.unfillable_required.push("privacy tick box (not allowed in settings)");
      notes.blockers.push("privacy_tickbox_not_allowed");
    }
    return { notes, plan, captchaFields };
  }

  // ---------------------------------------------------------------- message fitting (submit.py fit_message, simplified)
  const boxLen = s => s.length + (s.match(/\n/g) || []).length;
  function fitText(role, values, maxlen) {
    const v = values[role];
    if (!maxlen || boxLen(v || "") <= maxlen) return v;
    const alts = {
      message: values.message_variants || [],
      subject: ["Repairs and maintenance contractor", "Contractor enquiry", "Enquiry"],
      company: [values.company, "ConstFix"],
      phone: [values.phone, (values.phone || "").replace(/\D/g, "")],
      website: [values.website, "constfix.co.uk"],
    }[role] || [];
    return alts.find(a => a && boxLen(a) <= maxlen) || null;   // never cut mid-sentence: shorter honest versions only
  }

  // ---------------------------------------------------------------- cookie banners: reject / necessary only, never accept
  function dismissConsent() {
    const inBox = el => {
      for (let w = el; w && w !== document.body; w = w.parentElement) {
        const id = (w.id || "") + " " + (typeof w.className === "string" ? w.className : "") + " " + (w.getAttribute("aria-label") || "");
        if (CONSENT_BOX.test(id)) return true;
      }
      return false;
    };
    for (const el of document.querySelectorAll("button, a, [role=button], input[type=button], input[type=submit]")) {
      const t = clean(el.innerText || el.value || el.getAttribute("aria-label") || "");
      if (!t || t.length > 60 || !vis(el) || !inBox(el) || el.closest("form[data-cfh]")) continue;
      if (REJECT.test(t) && !ACCEPTISH.test(t)) { el.click(); return t; }
    }
    return null;
  }

  // ---------------------------------------------------------------- CAPTCHA state (read only)
  function captchaInfo(form) {
    const scope = form && form.el ? form.el : document;
    const widgets = Array.from(document.querySelectorAll(CAPTCHA_WIDGET)).filter(w => vis(w) || w.tagName === "IFRAME");
    const near = widgets.filter(w => scope === document || scope.contains(w) || (form && form.el && form.el.parentElement && form.el.parentElement.contains(w)));
    const responses = Array.from(document.querySelectorAll(CAPTCHA_RESPONSE));
    const kind = document.querySelector(".h-captcha, iframe[src*='hcaptcha']") ? "hcaptcha"
      : document.querySelector(".cf-turnstile, iframe[src*='turnstile'], input[name='cf-turnstile-response']") ? "turnstile"
      : document.querySelector(".g-recaptcha[data-size='invisible']") ? "recaptcha_invisible"
      : document.querySelector(".g-recaptcha, iframe[src*='recaptcha/api2/anchor'], iframe[src*='recaptcha/enterprise/anchor']") ? "recaptcha"
      : document.querySelector(".grecaptcha-badge") ? "recaptcha_invisible"
      : document.querySelector(".frc-captcha") ? "friendly"
      : responses.length ? "other" : "none";
    return { kind, widget: (near[0] || widgets[0] || null), responses };
  }
  // Solved = the site's own CAPTCHA has written its answer into its own response field (or Ray typed the text answer).
  function captchaSolved(info, captchaFields) {
    const tokens = info.responses.some(r => (r.value || "").trim().length > 20);
    const typed = captchaFields.length > 0 && captchaFields.every(c => (c.el.value || "").trim().length > 0);
    const needsWidget = ["recaptcha", "hcaptcha", "turnstile", "friendly", "other"].includes(info.kind);
    if (needsWidget && captchaFields.length) return tokens && typed;
    if (needsWidget) return tokens;
    if (captchaFields.length) return typed;
    return false;                                     // invisible / none: only Ray's explicit Send counts
  }

  // ---------------------------------------------------------------- result reading (browser.py JUDGE_JS)
  function judge(form, before) {
    const near = form && form.el && document.contains(form.el) ? (form.el.closest("section, article, main, .elementor-widget-container, .wpcf7, div") || form.el) : document.body;
    const okEls = Array.from(document.querySelectorAll(SUCCESS_SEL)).filter(e => vis(e) && txt(e));
    const badEls = Array.from(document.querySelectorAll(ERROR_SEL)).filter(e => vis(e) && txt(e));
    const out = { ok: okEls.map(e => txt(e).slice(0, 140)), bad: badEls.map(e => txt(e).slice(0, 140)), okEl: okEls[0] || null };
    const f = form && form.el;
    if (f && f.classList) {
      if (f.classList.contains("sent")) out.ok.push("cf7:sent");
      for (const c of ["invalid", "failed", "spam", "aborted", "unaccepted"]) if (f.classList.contains(c)) out.bad.push("cf7:" + c);
    }
    out.form_present = !!(f && document.contains(f) && vis(f));
    out.invalid = document.querySelectorAll(INVALID_SEL).length;
    const nowText = txt(near);
    out.newText = before && before.nearText !== undefined ? nowText.replace(before.nearText, " ") : "";
    out.cleared = !!(before && before.filled && before.filled.length && before.filled.every(el => !(el.value || "").trim()));
    return out;
  }

  root.CFRules = {
    clean, txt, vis, describeForm, pickForm, classify, isHoneypot, role, pickChoice, pickOption, tickKind, phoneValue,
    fitText, dismissConsent, captchaInfo, captchaSolved, judge, noSolicitation,
    THANKS_URL, SUCCESS, ERROR, SUBMIT_SEL, CAPTCHA_RESPONSE, MARKETING, PRIVACY, UNFIT,
  };

  // ================================================================ page API used by worker.py
  // Elements are marked with data attributes so the worker can act on them with real (trusted) Playwright input:
  //   form[data-cfh="1"]      the form we use
  //   [data-cfh-i="n"]        plan step n (fill / select / radio / tick) - never a honeypot, never a marketing box
  //   [data-cfh-cap="n"]      a CAPTCHA text box: only Ray's typing goes in here
  const formEl = () => document.querySelector('form[data-cfh="1"]');
  let lastForm = null;

  // the server's job -> the names used here (agent 14's identity keys: name / first_name / last_name ...)
  function normaliseJob(job) {
    const id = job.identity || {};
    const first = id.first || id.first_name || id.name || "";
    const last = id.last != null ? id.last : (id.last_name || "");
    const variants = (job.message_variants || []).slice();
    const fits = job.message_fits || {};
    Object.keys(fits).sort((a, b) => +b - +a).forEach(k => { if (fits[k] && !variants.includes(fits[k])) variants.push(fits[k]); });
    return { ...job, message_variants: variants, identity: {
      first, last, full: id.full || id.name || [first, last].filter(Boolean).join(" "), company: id.company || "",
      email: id.email || "", phone: id.phone || "", website: id.website || "https://constfix.co.uk",
      job_title: id.job_title || "Manager" } };
  }

  // set a value the way typing would (works with React / Vue controlled inputs too)
  function setValue(el, v) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
      : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const d = Object.getOwnPropertyDescriptor(proto, "value");
    if (d && d.set) d.set.call(el, v); else el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new FocusEvent("blur"));
  }
  // carry out prepare()'s plan in the page (the extension; the PC worker uses Playwright input instead)
  function fillPlan(steps) {
    let n = 0;
    for (const st of steps || []) {
      const el = document.querySelector(`[data-cfh-i="${st.i}"]`);
      if (!el) continue;
      if (st.act === "fill" || st.act === "select") { setValue(el, st.value); n++; }
      else if ((st.act === "radio" || st.act === "tick") && !el.checked) { el.click(); if (!el.checked) el.checked = true; n++; }
    }
    return n;
  }

  function prepare(rawJob) {
    const job = normaliseJob(rawJob || {});
    dismissConsent();
    document.querySelectorAll("[data-cfh],[data-cfh-i],[data-cfh-cap]").forEach(e => {
      e.removeAttribute("data-cfh"); e.removeAttribute("data-cfh-i"); e.removeAttribute("data-cfh-cap"); });
    const forms = Array.from(document.forms).map(describeForm);
    const form = pickForm(forms);
    if (!form) {
      const framed = Array.from(document.querySelectorAll("iframe")).some(f => vis(f) && /form|hsforms|hubspot|jotform|typeform|wufoo|cognito|zoho/i.test(f.src || ""));
      return { ok: false, reason: framed ? "the form is inside a frame (not supported)" : "no general enquiry form on the page" };
    }
    lastForm = form;
    const identity = job.identity || {};
    const { notes, plan, captchaFields } = classify(form, identity, { privacyTickAllowed: !!job.privacy_tick_allowed });
    const stop = notes.no_solicitation ? "the site says no sales / solicitation"
      : notes.resident_repair_form ? "this is a residents' repair form, not a general enquiry form"
      : notes.careers ? "this is a careers form"
      : notes.multi_step ? "multi-step form (not supported)"
      : notes.unfillable_required.length ? "required fields we can't fill honestly: " + notes.unfillable_required.join(", ")
      : null;
    if (stop) return { ok: false, reason: stop, notes };
    const values = {
      name: identity.first || identity.full || "", first_name: identity.first || "", last_name: identity.last || "",
      company: identity.company || "", email: identity.email || "", phone: identity.phone || "",
      website: identity.website || "https://constfix.co.uk", subject: job.subject || "Repairs and maintenance contractor",
      message: job.message || "", message_variants: job.message_variants || [], job_title: identity.job_title || "Manager",
    };
    if (!values.message || !values.email) return { ok: false, reason: "no message or email to send" };
    form.el.setAttribute("data-cfh", "1");
    const steps = [];
    for (const st of plan) {
      let value = st.value;
      if (st.act === "fill" && value === undefined) {
        value = fitText(st.role, values, st.maxlen);
        if (value === null || value === undefined) {
          const box = st.role.replace(/_/g, " ");
          return { ok: false, reason: st.role === "message" ? `message box too small (max ${st.maxlen} characters)`
                                                        : `the ${box} box is too small (max ${st.maxlen} characters)`, notes };
        }
      }
      st.el.setAttribute("data-cfh-i", String(steps.length));
      steps.push({ i: steps.length, act: st.act, value: value === undefined ? null : value, role: st.role || null });
    }
    captchaFields.forEach((c, n) => c.el.setAttribute("data-cfh-cap", String(n)));
    const cap = captchaInfo(form);
    return { ok: true, plan: steps, notes, captcha: { kind: cap.kind, fields: captchaFields.map(c => c.label) } };
  }

  function currentForm() {
    const el = formEl();
    if (!el) return null;
    if (lastForm && lastForm.el === el) return lastForm;
    return { el };
  }

  // The CAPTCHA area in viewport CSS pixels: visible CAPTCHA widgets / challenge pop-ups / CAPTCHA text boxes (with
  // their labels and pictures), padded. Optionally scrolled into view first.
  function captchaRect(scroll) {
    const capBoxes = Array.from(document.querySelectorAll("[data-cfh-cap]"));
    const els = [];
    for (const e of document.querySelectorAll(
      ".g-recaptcha, .h-captcha, .cf-turnstile, .frc-captcha, .mtcaptcha, #mtcaptcha, [data-sitekey], " +
      "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], iframe[title*='captcha' i], " +
      "img[src*='captcha' i], img[alt*='captcha' i], canvas[id*='captcha' i]")) {
      if (!vis(e)) continue;
      const r = e.getBoundingClientRect();
      if (r.width < 4 || r.height < 4) continue;                    // invisible badges and 0-size holders
      if (e.classList && e.classList.contains("grecaptcha-badge")) continue;
      els.push(e);
    }
    for (const c of capBoxes) {
      els.push(c);
      const w = c.closest("p, label, .form-group, .wpcf7-form-control-wrap, div") || c;
      els.push(w);
      if (c.labels) for (const l of c.labels) els.push(l);
    }
    if (!els.length) return null;
    if (scroll) {
      const target = els[0];
      target.scrollIntoView({ block: "center", inline: "nearest" });
    }
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const e of els) {
      const r = e.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      x1 = Math.min(x1, r.left); y1 = Math.min(y1, r.top); x2 = Math.max(x2, r.right); y2 = Math.max(y2, r.bottom);
    }
    if (!isFinite(x1)) return null;
    const pad = 12, vw = window.innerWidth, vh = window.innerHeight;
    x1 = Math.max(0, x1 - pad); y1 = Math.max(0, y1 - pad);
    x2 = Math.min(vw, x2 + pad); y2 = Math.min(vh, y2 + pad);
    if (x2 - x1 < 40) { const c = (x1 + x2) / 2; x1 = Math.max(0, c - 160); x2 = Math.min(vw, c + 160); }
    if (y2 - y1 < 40) { const c = (y1 + y2) / 2; y1 = Math.max(0, c - 60); y2 = Math.min(vh, c + 60); }
    return { x: Math.floor(x1), y: Math.floor(y1), w: Math.ceil(x2 - x1), h: Math.ceil(y2 - y1),
             sx: window.scrollX, sy: window.scrollY, vw, vh, dpr: window.devicePixelRatio || 1 };
  }

  function challengeVisible() {
    return Array.from(document.querySelectorAll("iframe[src*='recaptcha/api2/bframe'], iframe[src*='recaptcha/enterprise/bframe'], " +
      "iframe[src*='hcaptcha'][src*='challenge'], iframe[title*='challenge' i]")).some(f => {
        if (!vis(f)) return false; const r = f.getBoundingClientRect(); return r.width > 50 && r.height > 50; });
  }

  function state() {
    const form = currentForm();
    const cap = captchaInfo(form);
    const capFields = Array.from(document.querySelectorAll("[data-cfh-cap]")).map(el => ({ el }));
    return { kind: cap.kind, solved: captchaSolved(cap, capFields), challenge: challengeVisible(),
             form_present: !!(form && document.contains(form.el) && vis(form.el)),
             typed: capFields.map(c => (c.el.value || "").length) };
  }

  function beforeSubmit() {
    const form = currentForm();
    if (!form) return { ok: false, reason: "the form has gone from the page" };
    if (typeof form.el.checkValidity === "function" && !form.el.checkValidity())
      return { ok: false, reason: "browser validation stopped the form (a required box is empty)" };
    window.__cfhCf7 = null;
    if (!window.__cfhHooked) {
      window.__cfhHooked = true;
      const on = (ev, v) => document.addEventListener(ev, () => { window.__cfhCf7 = v; }, true);
      on("wpcf7mailsent", "sent"); on("wpcf7mailfailed", "mailfailed"); on("wpcf7invalid", "invalid"); on("wpcf7spam", "spam");
    }
    const near = form.el.closest("section, article, main, .elementor-widget-container, .wpcf7") || form.el.parentElement || form.el;
    const before = {
      nearText: txt(near), invalid: document.querySelectorAll(INVALID_SEL).length,
      ok: Array.from(document.querySelectorAll(SUCCESS_SEL)).filter(e => vis(e) && txt(e)).map(txt),
      bad: Array.from(document.querySelectorAll(ERROR_SEL)).filter(e => vis(e) && txt(e)).map(txt),
      filled: Array.from(form.el.querySelectorAll("[data-cfh-i]")).filter(e => /^(INPUT|TEXTAREA)$/.test(e.tagName) && !/checkbox|radio/.test(e.type)),
      url: location.href,
    };
    window.__cfhBefore = before;
    window.__cfhNear = near;
    return { ok: true };
  }

  const outline = el => { try { el.scrollIntoView({ block: "center" }); el.style.outline = "4px solid #e11"; el.style.outlineOffset = "4px"; } catch (e) {} };

  // -> {verdict: 'sent'|'failed'|null, detail, proof_text}. null = keep waiting.
  function result() {
    const b = window.__cfhBefore;
    if (!b) return { verdict: null };
    const form = currentForm();
    if (window.__cfhCf7 === "sent") { const o = document.querySelector(".wpcf7-response-output"); if (o) outline(o);
      return { verdict: "sent", level: "server", detail: "Contact Form 7: mail sent", proof_text: o ? txt(o).slice(0, 140) : "mail sent" }; }
    if (window.__cfhCf7) return { verdict: "failed", detail: { spam: "the site's spam filter rejected it", mailfailed: "the site's own email is broken - they never got it",
                                                               invalid: "the site said a box was wrong" }[window.__cfhCf7] || "Contact Form 7: " + window.__cfhCf7 };
    const okNow = Array.from(document.querySelectorAll(SUCCESS_SEL)).filter(e => vis(e) && txt(e));
    const newOk = okNow.filter(e => !b.ok.includes(txt(e)));
    const badNow = Array.from(document.querySelectorAll(ERROR_SEL)).filter(e => vis(e) && txt(e));
    const newBad = badNow.filter(e => !b.bad.includes(txt(e)));
    if (newBad.length) return { verdict: "failed", detail: "error shown: " + txt(newBad[0]).slice(0, 120) };
    if (newOk.length) { outline(newOk[0]); return { verdict: "sent", level: "page", detail: "confirmation shown", proof_text: txt(newOk[0]).slice(0, 140) }; }
    const near = window.__cfhNear && document.contains(window.__cfhNear) ? window.__cfhNear : document.body;
    const added = txt(near).replace(b.nearText, " ");
    if (ERROR.test(added) || document.querySelectorAll(INVALID_SEL).length > b.invalid) {
      const m = added.match(ERROR); return { verdict: "failed", detail: "error or validation message" + (m ? ": " + clean(added.slice(Math.max(0, m.index - 40), m.index + 80)) : "") };
    }
    const sm = added.match(SUCCESS);
    if (sm) {
      const proof = clean(added.slice(Math.max(0, sm.index - 60), sm.index + 100)).slice(0, 140);
      const el = Array.from(near.querySelectorAll("*")).reverse().find(e => vis(e) && SUCCESS.test(txt(e)) && txt(e).length < 400);
      if (el) outline(el);
      return { verdict: "sent", level: "page", detail: "success message seen", proof_text: proof };
    }
    return { verdict: null };
  }

  function greyZone() {
    const b = window.__cfhBefore || {};
    const form = currentForm();
    const present = !!(form && document.contains(form.el) && vis(form.el));
    const cleared = (b.filled || []).length && (b.filled || []).every(el => !(el.value || "").trim());
    if (!present) return { verdict: "unconfirmed", detail: "form disappeared, no confirmation and no error" };
    if (cleared) return { verdict: "unconfirmed", detail: "form cleared, no confirmation and no error" };
    return { verdict: "failed", detail: "no confirmation and the form is unchanged" };
  }

  // after a full page load (thank-you page / reload) the old page's state is gone: read the new page as a whole
  function afterNavigation(prevUrl) {
    const t = document.body ? txt(document.body) : "";
    const u = location.pathname + location.search;
    if (location.href !== prevUrl && THANKS_URL.test(u)) {
      const h = document.querySelector("h1, h2"); if (h) outline(h);
      return { verdict: "sent", level: "page", detail: "redirected to " + u.slice(0, 100), proof_text: h ? txt(h).slice(0, 140) : u.slice(0, 140) };
    }
    const sm = t.match(SUCCESS);
    if (sm) { const el = Array.from(document.querySelectorAll("h1,h2,h3,p,div")).find(e => vis(e) && SUCCESS.test(txt(e)) && txt(e).length < 300);
      if (el) outline(el);
      return { verdict: "sent", level: "page", detail: "success message seen", proof_text: clean(t.slice(Math.max(0, sm.index - 60), sm.index + 100)).slice(0, 140) }; }
    const em = t.match(ERROR);
    if (em) return { verdict: "failed", detail: "error shown: " + clean(t.slice(Math.max(0, em.index - 40), em.index + 80)) };
    return { verdict: "unconfirmed", detail: "left the form page, no confirmation and no error" };
  }

  function proofRect() {
    const o = document.querySelector("[style*='outline: 4px solid']") || formEl() || document.body;
    const r = o.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const w = Math.min(vw, 1000), h = Math.min(vh, 700);
    const x = Math.max(0, Math.min(vw - w, cx - w / 2)), y = Math.max(0, Math.min(vh - h, cy - h / 2));
    return { x: Math.floor(x), y: Math.floor(y), w: Math.floor(w), h: Math.floor(h) };
  }

  // What is under Ray's tap? Only the CAPTCHA may be clicked: never a link, the send button, a dropdown or a
  // tick box that isn't the CAPTCHA's (same rules as the server browser's guard).
  function tapTarget(x, y) {
    const el = document.elementFromPoint(x, y);
    if (!el) return "none";
    if (el.tagName === "IFRAME") return /captcha|challenge|turnstile|recaptcha|hcaptcha/i.test((el.src || "") + " " + (el.title || "")) ? "ok" : "frame";
    if (el.closest("a[href]")) return "link";
    const b = el.closest("button, input");
    if (b && b.form && (b.type === "submit" || b.type === "image" || (b.tagName === "BUTTON" && !b.getAttribute("type")))) return "submit";
    if (el.closest("select")) return "select";
    const lab = el.closest("label");
    const box = el.tagName === "INPUT" ? el : (lab ? lab.control : null);
    if (box && (box.type === "checkbox" || box.type === "radio")) {
      const key = [box.name, box.id, typeof box.className === "string" ? box.className : "",
                   ...Array.from(box.labels || []).map(l => l.innerText || "")].join(" ");
      if (!/captcha|robot|human/i.test(key)) return "tickbox";
    }
    if (box && box.hasAttribute && box.hasAttribute("data-cfh-i")) return "field";   // our own filled-in boxes
    if (el.closest("[data-cfh-i]")) return "field";
    return "ok";
  }

  // CAPTCHA answer boxes, and whether Ray has put the cursor in one (or in a CAPTCHA frame) by tapping
  function textTarget() {
    const ok = e => e && e.tagName === "INPUT" && /^(text|number|tel|search|)$/.test(e.type) && vis(e) && !e.readOnly && !e.disabled;
    const boxes = Array.from(document.querySelectorAll("[data-cfh-cap]")).filter(ok);
    for (const e of document.querySelectorAll('input[name*="captcha" i], input[id*="captcha" i], input[class*="captcha" i]'))
      if (ok(e) && !boxes.includes(e) && !e.hasAttribute("data-cfh-i")) { e.setAttribute("data-cfh-cap", String(boxes.length)); boxes.push(e); }
    const a = document.activeElement;
    return { n: boxes.length, focused: boxes.indexOf(a),
             iframe: !!(a && a.tagName === "IFRAME" && /captcha|challenge|turnstile/i.test((a.src || "") + " " + (a.title || ""))) };
  }

  root.CFH = { prepare, captchaRect, state, beforeSubmit, result, greyZone, afterNavigation, proofRect, challengeVisible,
               tapTarget, textTarget, fillPlan, normaliseJob, SUBMIT_SEL };
})(typeof window !== "undefined" ? window : globalThis);
