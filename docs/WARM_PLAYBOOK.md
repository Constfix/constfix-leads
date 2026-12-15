# Warm leads playbook (leadbot/warm.py)

Forms and emails bring replies. The money is in turning a reply into "you're on our approved list" and then jobs.
`leadbot/warm.py` keeps every live conversation in front of Ray. It never sends anything on its own and never
contacts anyone cold.

## Stages

| Stage | Meaning | What happens |
|---|---|---|
| new | They really replied and we haven't answered yet | After 24 working hours: one ⏰ reminder (with "Send draft" if the bot drafted one, and "✅ Answered already") |
| waiting_on_us | They replied again after our answer | Same reminder rule |
| waiting_on_them | Our answer is the latest message | After 5 working days: one 🤝 offer of a follow-up draft (buttons "📝 Make follow-up draft" / "✖ Leave it") |
| onboarding | They sent a supplier form, PQQ, portal link or contractor application | A "Register on …" task in Ray's queue (with the link); one 📝 reminder after 3 working days |
| approved | They approved us (reply, Ray's "Approved" button, or /approved) | Crossed off cold outreach; no more follow-ups |
| lost | Stop/complaint, Ray marked not interested / wrong contact, do-not-contact, or 20 working days of silence after a follow-up was offered | Nothing more |

"Real" replies only: bounces, out-of-office, automatic acknowledgements and newsletters never start or move a
warm lead. Working time skips weekends (Friday 16:00 to Monday 16:00 = 24 working hours).

What counts as "we answered": a reply the bot sent for Ray (the "Send draft" button), Ray's own mail from sales@
(contact_history rows with channel `email_ray`, filled by ray_sync), or Ray tapping "✅ Answered already".

## Follow-up drafts

Only when Ray taps "📝 Make follow-up draft". The draft goes to sales@ Drafts in the same thread (the existing
draft mechanism; dry run keeps it in the database only). Ray reads it and sends it himself from Gmail. Wording is
short, honest and passes the phrase checker: no prices, no promises, no links, no exclamation marks. Never made for
anyone on the do-not-contact list, or for approved/lost leads.

## Documents checklist (when a firm asks for paperwork)

Sent to Ray once per reply, pre-filled from docs/MEMORY.md only:
- Capability statement
- Insurance certificate 2026-27: £5m public liability, £10m employers' liability (Zurich), PL to 04/07/2027; PI £100k
- CHAS certificate (CHAS-29025871, valid to 01/04/2027)
- SafeContractor certificate (UP0952, valid to 01/04/2027); public check on the SSIP Portal ("Constfix")
- On request: H&S Policy, Waste carrier licence
- Public contractor pack: constfix.co.uk/wp-content/uploads/2026/12/ConstFix-contractor-pack.zip
- Known details: ConstFix Ltd, company no. 12550743, registered office 71-75 Shelton Street, London WC2H 9JQ

Only Ray: RAMS/method statements (not in our document list), references (ask the client first), bank/VAT/UTR
details (he types these himself), terms or agreements to sign.

## Supplier portals

Recognised from links or by name: Fixflo, Delta eSourcing, Atamis, In-Tend, ProContract, Constructionline (paid:
skipped before), CHAS / SafeContractor / SSIP (we're already accredited: usually they only need our certificate),
Achilles, Avetta, Alcumus, Builders' Profile, SMAS Worksafe, Acclaim, Jaggaer, Proactis, SAP Ariba, Coupa,
Arthur Online, plus any "supplier/contractor registration" page and Microsoft/Google/Jotform/Typeform forms sent with
supplier wording. MEMORY: Ray signs up to portals and accepts terms himself, so these are tasks for him, never done
by the bot.

## Hooks (owners apply)

- main.py (job list): `Job("warm", job_warm, every=timedelta(minutes=30), when=_in_window),` with
  `def job_warm(ctx): from .warm import run; run(ctx)`
- outreach_mail/replies.py, in the lead branch right after `out["lead"] += 1`:
  `from leadbot.warm import on_reply; on_reply(ctx, rid, clean)`
- telegram_bot.py, in handle_callback before the final else:
  `elif data.startswith("warm_"): from .warm import handle_callback as warm_cb; self.n.send(warm_cb(ctx, data))`
- report.py (daily report): `from .warm import summary as warm_summary` then `lines.append(warm_summary(ctx))`
- webapp/data.py (dashboard): `from leadbot.warm import list_leads` → one row per warm lead with stage, waiting
  time, last message, portals and next action.
