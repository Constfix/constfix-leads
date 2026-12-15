"""MODULE CONTRACTS. Every agent builds against these. Do not change signatures without Agent 1.

All functions take `ctx: leadbot.context.Context` first. All DB access goes through ctx.db (see db.py SCHEMA).
Never delete rows: mark them. Respect ctx.paused (do nothing) and ctx.dry_run (do everything except the
irreversible step: no email sent, no form submitted, no external write; record status 'dry_run').

---------------------------------------------------------------------------------------------------
FIRM LIFECYCLE (firms.status):  found -> checking -> verified | rejected ; verified -> contacted -> replied ; any -> dnc
---------------------------------------------------------------------------------------------------

AGENT 2  leadbot/finder/        (discovery)
  def run_discovery(ctx, max_new: int) -> list[int]
      Find up to max_new NEW firms (domain not already in firms, not suppressed) and insert them with
      status='found', source, keyword, segment, firm_type, area, website, domain, place_id (Places only).
      Uses free sources first, paid only if ctx.budget.can_spend(); records paid usage with ctx.budget.record().
      Updates keywords table stats (runs, found). Returns new firm ids.
  def run_tenders(ctx) -> int
      Read Stotles alert emails / Contracts Finder / Find a Tender (free) and put good repairs & maintenance
      tenders in Ray's queue (ctx.db.queue_for_ray('tender', ...)). Returns number queued.

AGENT 3  leadbot/checker/       (verification, dedupe, compliance)
  def check_firm(ctx, firm_id: int) -> str
      Sets status to 'verified' or 'rejected' (reject_reason). On verified fills: company_no, company_type,
      company_status, is_corporate=1, segment/firm_type/area if missing, score, angle, fact_text, fact_quote,
      fact_url (quote must appear verbatim in the fetched page text), contacts rows (published only, with
      source_url, mx_ok, verify_status via MillionVerifier when budget allows), form_url + form_notes,
      channel ('email' if a sendable contact exists, else 'form' if a usable form exists, else 'none').
      Returns the new status.
  def send_gate(ctx, firm_id: int, channel: str, kind: str = 'first') -> tuple[bool, str]
      The LAST check right before any send (email or form). Re-checks: suppression (domain/email/name/phone),
      exclude lists, MEMORY-named firms, contact_history 30-day rule, max unanswered, one channel per touch,
      corporate-only, fact quote present, and a live Gmail search of sales@ (sent+received) for the domain.
      Returns (ok, reason). Must be called by Agents 4 and 5 immediately before sending.
      Only clears kinds 'first', 'followup', 'prospect' (never apologies/draft replies). Fact quote required.
  def next_touch(ctx, firm_id: int) -> str | None    # 'first' | 'followup' | None
  def gmail_seen_domain(ctx, domain: str) -> bool     # raises GmailError when it can't tell (gate blocks)
      True if sales@ has any sent or received mail involving the domain (IMAP X-GM-RAW search).

AGENT 4  leadbot/outreach_mail/  (writing, sending, deliverability, replies)
  def write_message(ctx, firm_id: int, kind: str = 'first', channel: str = 'email') -> int
      Writes subject+body (body for forms) using only leadbot.facts, the firm's fact, segment angle; runs
      leadbot.facts.check_text / check_form_message; inserts into messages with status 'drafted' or 'blocked'.
      Returns message id. (Agent 5 calls this with channel='form'.)
  def daily_caps(ctx) -> dict[str, int]          # mailbox address -> sends allowed today (after health rules)
  def send_due(ctx, max_n: int | None = None) -> dict
      Sends due emails inside the UK send window, spread through the day, respecting caps and send_gate.
  def poll_replies(ctx) -> dict
      Reads sales@ + outreach mailboxes, classifies replies, handles bounce/ooo/stop (apology + DNC),
      alerts Ray (ctx.notifier.alert) and saves a draft in sales@ Drafts for the rest. Never deletes.
  def health_check(ctx) -> dict
      Daily: DNS (SPF/DKIM/DMARC/MX) for sending domains, blocklists, bounce/complaint rates, mailbox
      state changes (halve/stop/restart), returns a summary for the report.
  def send_prospect_batch(ctx) -> int            # the 30 prospects, only after Ray taps OK in Telegram
  def send_draft_reply(ctx, reply_id: int) -> bool
      Ray tapped "Send" in Telegram: send the saved draft reply from sales@ in the same thread.
  On any complaint about a firm last contacted by form, call leadbot.forms.on_complaint(ctx, firm_id).

AGENT 5  leadbot/forms/          (contact forms)
  def inspect_form(ctx, firm_id: int) -> dict
      Load the firm's contact page with Playwright, find the general enquiry form, return/store form_notes:
      {has_form, captcha, tickbox, no_solicitation, resident_repair_form, fields}. Used by Agent 3.
  def submit_due_forms(ctx, max_n: int) -> dict
      For verified firms with channel='form': send_gate -> write_message(channel='form') -> fill honestly ->
      submit (unless dry_run) -> confirm success text -> screenshot -> messages row. CAPTCHA forms and
      tick-box forms (when Ray said no) go to Ray's queue. Respect forms cap and pace.
  def on_complaint(ctx, firm_id: int) -> None
      Firm to DNC, halve today's form cap, alert Ray; 2 complaints in 7 days -> kv forms_paused=1 until /resume_forms.
  def forms_cap_today(ctx) -> int

AGENT 1  core: db, config, limits, facts (signature + phrase checker), http, llm, budget, importer,
  telegram_bot, scheduler, brain (weekly learning + source trial), report.
"""
