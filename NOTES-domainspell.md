# DOMAINSPELL (17 Dec 2026, wip/domainspell, from main 210a2c6)

HEARING-11 "Next" step 2: emails are capped by misheard domains (bench ~60%; "oakblock" -> "allblock"/"oplot").

## What changed
- A read-back the caller says is wrong ("No, that's not right.") now gets **"Sorry, could you spell that for me?"**
  (`script.EMAIL_SPELL`) once a call, instead of "Sorry, I didn't catch that address. Could you say it again, slowly?".
  - The words are already Ray-approved: they are the prompt's own second ask for an email (`SPOKEN_TIPS`, PROMPT-35).
    `APPROVED_TEXTS` / `APPROVED_SHA` are untouched (test pins this).
  - A second denied read-back on the same call gets the old `EMAIL_UNCLEAR` (never the same ask twice).
- `script.domain_in(said, previous)`: after the spell ask, a domain spelled on its own ("O, A, K, block, dot co dot
  uk", "oscar, alpha, kilo, block ...", Scribe's "o-a-kblock.co.uk", "after the at it's ...") is joined to the part
  before the "at" from the address read back. A whole address said again still goes through `email_in`.
  The result goes through the same rules as any address (`_take_email`: free-mail refused, named-person ask, stored,
  read back). Nothing is kept unless the read-back is confirmed (the follow-up email rule is unchanged).
- Switch `limits voice.email_spell_after_deny`: **`robot`** (robot calls only, by `loopback.is_robot_token`) |
  `true` (every call) | `false` (old behaviour). Live file: `robot`. Real calls are unchanged until Ray says yes.

## Tests
- `tests/test_domainspell.py` (19): 16 fail on the old code.
- Voice suite (28 files, ~940 tests, the 3 usual deselects from HANDOVER 0.3) green on Python 3.13 with real deps.

## For the lead
- Merge `wip/domainspell` and release with the next bundle. Then after robot calls: count transcripts with note
  "email: spell asked" and whether the next read-back was confirmed (`--summary` / `--call N`).
- If robots confirm more addresses: ask Ray "Robots: after a wrong read-back Sarah now asks 'Sorry, could you spell
  that for me?' (your prompt's own line) - OK for real calls?" -> set `email_spell_after_deny: true`.
- Seen while testing (not changed, `email_in` is HEARING-11's): a whole address with commas between NATO words
  ("contractors at oscar, alpha, kilo, block dot co dot uk") returns None; without commas it works. `domain_in` turns
  commas into spaces first; `email_in` could do the same for the part after the "at".
