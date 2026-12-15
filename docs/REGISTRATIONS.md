# Supplier / contractor registration forms (agent 7, 15 Dec 2026)

Ray: "lets fill contractor forms… ask me in the bot one time… then use that data". The bot now finds firms'
"become a supplier" / "contractor registration" pages, fills them from ConstFix's company profile and sends the
simple ones itself.

## Hard limits (agreed with Ray; never built around)

- The bot never stores, types or relays bank account numbers, sort codes, IBAN/BIC, UTR, passwords,
  NI / passport / driving-licence numbers or dates of birth. The questionnaire refuses them; the field map never
  puts a value in such a box.
- No account sign-ups, no legal declarations / terms / codes of conduct ticked. A plain privacy-policy tick only when
  Ray allows privacy ticks (`ALLOW_PRIVACY_TICKBOX`). Marketing boxes are never ticked.
- A form with a *required* box of that kind, an account sign-up, a required declaration or a CAPTCHA is queued for
  Ray, with everything else listed copy-ready. *Optional* bank / tax boxes are left blank and the form is sent.
- Company number is always **12550743**. The SafeContractor certificate prints 07618138 by mistake, so it is not
  attached anywhere until SafeContractor reissues it (CHAS covers SSIP).

## Pieces

| Part | File |
|---|---|
| Facts on file (each with its source) | `config/company_profile.yaml` |
| Profile, one-time questionnaire, never-stored checks | `leadbot/registrations/profile.py` |
| Field map (pure) | `leadbot/registrations/fields.py` |
| Finding pages (polite fetcher, robots.txt) | `leadbot/registrations/discover.py` |
| Filling / sending / queueing | `leadbot/registrations/run.py` |
| PQQ Word copy / answers sheet | `leadbot/registrations/pqq.py` (needs `python-docx`) |
| Table `registrations` (created on first use) | `leadbot/registrations/store.py` |
| Telegram `/profile`, `/registrations`, `/regdoc N`, `/reg_done N` | `leadbot/registrations/telegram.py` |
| Dashboard card (read-only) | `leadbot/webapp/registrations_card.py` |
| Send gate kind `registration` | `leadbot/checker/gate.py` (`_registration_gate`) |
| Documents attached | `docs/company/*.pdf` (shipped in the image) |

Jobs (`leadbot/main.py`): `registrations_find` every 4 h in the send window (find lane, 40 firms a run, each firm
looked at once per 60 days); `registrations` every 30 min in the send window (forms lane, 3 a run, at most 20
bot-sent a day; kv `registrations_daily_max`, max 40).

Send gate kind `registration`: once per firm; never DNC / suppressed / excluded; never after they replied; never
within 30 days of any touch (ours or Ray's); forms not paused; live sales@ Gmail check. No fact / channel / corporate
rule (it isn't cold marketing, and councils / housing associations are allowed). A sent registration is a touch:
cold forms and emails then respect the 30-day rule, and no cold form follows it.

## For agent 15 (laptop helper): opening a "finish yourself" registration

`registrations.prefill_json` holds the non-sensitive answers per box: `[{"label": "...", "value": "..."}]`
(uploads appear as `attach: insurance|chas|capability`). `registrations.left_json` lists the boxes Ray fills himself:
`[{"label", "name", "why", "required"}]` (labels and field names only, never values). A helper on Ray's own
laptop could open `registrations.url`, fill the prefill boxes by label, attach the PDFs from `docs/company/`, and
leave the `left_json` boxes for Ray and his own password manager. The bot never receives what Ray types there.
Nothing in this repo sends those values through the server.

## Contractor networks and marketplaces (agent 5, 15 Dec)

`leadbot/registrations/networks.py` (job `registrations_networks`, find lane, every 12 h) adds registration pages
of insurer repair networks (Sedgwick UK, Davies), home-emergency trade networks (HomeServe UK, 24|7 Home Rescue,
CORGI HomePlan), maintenance marketplaces (Plentific, Fixflo Contractor Marketplace), London repairs main
contractors' supply chains (Mears, Wates, Ian Williams, Fortem, United Living, Osborne, Rydon, Mulalley, Equans)
and housing associations with open approved-contractor lists (Co-op Homes) to this table. The page must name the
network; home pages are only followed to their join / supply-chain links; networks get a firms row with status
'rejected' ("contractor network: registrations only") so no sales lane contacts them. Switch one off with tunables
`network_targets_off: [key, ...]`. Research and the ranked list: docs/IDEAS_CHANNELS.md.
