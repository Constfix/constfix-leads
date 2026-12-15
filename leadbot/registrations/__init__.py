"""Contractor / supplier registration forms (agent 7, 15 Dec 2026).

Ray: "lets fill contractor forms... ask me in the bot one time... then use that data". The bot finds firms'
"become a supplier" / "contractor registration" pages, fills them from ConstFix's company profile and sends the
simple ones itself. Hard limits (agreed with Ray, never built around):
  * bank account numbers, sort codes, IBAN/BIC, UTR, passwords, NI / passport / driving-licence numbers and dates of
    birth are never stored, typed or relayed by the bot;
  * no account sign-ups, no legal declarations or terms ticked (a plain privacy-policy tick only, when Ray allows it);
  * a form that needs any of those (as a required box) is left for Ray to finish himself, with everything else ready.
"""
from .profile import get_profile, missing_questions  # noqa: F401
