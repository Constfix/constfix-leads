# HUMAN2 - Sarah's social skills, kept honest (17 Dec 2026)

Branch `wip/human2`; github/main 2664c0c (hearing10 + bughunt + byeturn) is merged in. Not released yet.
Status: done and pushed. All 61 voice test files pass (1527 passed, 5 skipped, the 3 known shim deselects:
test_b4_voice.py::test_relay_refuses_unsigned_requests_and_unknown_tokens, ::test_twilio_and_sip_transports,
test_b4_voice_natural.py::test_llm_stream_yields_pieces_and_records_spend).

Ray's request (21:30): "sarah should have all types of knowledge, real life daily tasks, everything a human has:
expressions, emotions, feelings, humour, happy, sad".

## What's done

Files:
- `leadbot/voice/social.py` (new): the code.
- `leadbot/voice/social.yaml` (new): the data, Ray can edit it.
- Changed: `script.py`, `session.py`, `config/limits.yaml` (voice.social, voice.persona).
- Tests: `tests/test_human2_social.py` (59 tests). Small expectation updates in `tests/test_b4_voice.py` and
  `tests/test_b4_voice_approved.py`. `tests/test_prompt35.py`: the prompt cap goes from 2320 to 2860.

1. **Moods.** `social.mood(said)` reads the caller's mood from their words: annoyed, sad, joking, stressed, rushed or
   happy.
   - Each turn the model gets a note on how to match it.
   - Code picks the v4 emotion tag:
     - stressed or sad: [sympathetic]
     - a joke: [laughs softly], once a call
     - happy: [cheerfully], once a call
     - annoyed or rushed: no tag
   - A model tag that clashes is dropped (a laugh nobody joked for; cheer or warmth at an annoyed caller).
   - No "um" when they're annoyed, rushed or sad.
2. **Small talk.** Topics: weather, Christmas, traffic, school holidays, Monday or Friday, football.
   - The model is told to give one friendly line, then why she called, in the same turn.
   - Code drops a second chat sentence in that turn.
   - She never starts small talk.
   - A job is not small talk: "our pipes are freezing" and "are you open over Christmas?" are business.
3. **Never said** (`social.changing_fact` / `opinion` / `put_down` / `repeats_phrase`):
   - scores, results, forecasts, news or prices stated as true
   - opinions on politics or religion
   - put-downs or sarcasm
   - a stock phrase twice in one call (the `once_a_call` list in social.yaml)
4. **Personal questions** (weekend, how are you, kids, age, where from, Christmas plans): a note to answer warmly and
   honestly as an AI, then turn it back to them.
5. **Example bank.** social.yaml holds:
   - a tone-only character brief
   - the rules
   - 10 example exchanges by mood or situation
   It goes into the shared, cached part of the prompt, before "Why you called:".
6. **Honesty, enforced in code.** `script.LIFE_CLAIM` makes check_reply return `('', 'human life')`, so the sentence
   is not said. It covers:
   - family: my husband, my kids, two kids
   - biography: I grew up, I'm from somewhere, I'm 34 or my age
   - experiences and feelings: I had a coffee, I'm tired, I watched the match, my weekend, plans, "keeps me busy"
   If nothing is left of the reply:
   - after a personal question: an honest line from social.yaml, e.g. "Ha, I'm an AI, so no weekend for me, but
     thanks for asking."
   - otherwise: the approved AI_TRUTH line.
   Claiming to be a person, staff, at a desk, or a name other than Sarah still gets AI_TRUTH. "Are you real / an AI /
   a robot?" is still answered in code on every call.
7. **Goodbye fix.** "Did you have a good weekend?" used to count as a goodbye and closed the call (`script._BYE`).
   A question no longer matches; "Have a good weekend." still does.

## The persona gates (Ray: everyone on the list signed and knows Sarah is an AI; lawyers agreed)

Setting `limits voice.persona`: enabled true, text "Sarah is 34, married with two kids, originally from Chechnya
and raised in London."
- **Briefed calls only.** `session.persona()` checks consent.team_briefed, which covers robot calls and Ray's test
  phone.
- **Off for the rest of the call** once the opening said "virtual assistant", or the "automated calling assistant"
  line or the AI disclosure was said. It never comes after "I'm an AI".
- **When it may be used:** only when they ask something personal, or in one small-talk line. At most one persona
  detail a call unless they ask again.
- **Never to sell:** not next to a pitch ("as a mum…", "I know the area").
- **Only what the text says passes** (`social.Persona.allows`). Still dropped:
  - "I'm 35", "I'm from Kent", "born in Chechnya" (the text says originally from)
  - kids' names or ages, the husband's job
  - "they keep me on my toes", "I had a coffee"
- **Unbriefed calls** never get a persona claim.
- **In the prompt:** the call's own tail gets "About you". With the persona on, it holds the persona plus its rules.
  Otherwise it says "you're an AI with no life of your own".

## Settings (config/limits.yaml, voice)
- `social: true`. false = as before. Human-life claims are still dropped in check_reply either way.
- `persona: {enabled: true, text: "..."}`. Ray edits the text; Persona reads age, married, kids, origin and raised
  from it.
- In tests, social is off unless a test is marked `@pytest.mark.social_on` (a tests/conftest.py fixture, the same
  pattern as style_on).

## Prompt size
- Briefed call: 2324 words before, 2777 with social, 2838 with the persona.
- The social block is 422 words, in the cached shared part.
- The cap in tests/test_prompt35.py is now 2860.

## What's left
- Release it (the lead merges it into the next int/release).
- After release: listen on a live or robot call for how v4 Grace says [sympathetic], [laughs softly] and
  [cheerfully]. Check tags_spoken / tags_off in voice_calls.metrics, and first-token time with the bigger prompt
  (mostly cached).
- Robot callers (BUG-HUNT / LOOPBACK) could test it: small-talk traps, "how old are you?", "are you real?" after a
  persona detail, and politics bait.

## Open decisions for Ray
1. Should the approved AI line add "Sarah's the character ConstFix gave me"? It's approved wording (APPROVED_SHA),
   so it's unchanged.
2. Is the persona text right as written? Edit voice.persona.text.
3. May the persona continue after she has said she's an AI on a call? Currently it can't.
4. Remaining risk: someone at a briefed firm who personally wasn't told could take the persona facts as real. They
   get the truth the moment they ask. The off switch is voice.persona.enabled: false.
