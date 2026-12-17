# Sarah: consent, legal basis and the persona (decision record, 17 Dec 2026)

Read this with docs/HANDOVER.md section 0. It explains why the AI caller "Sarah" works the way she does, what Ray (Manager, ConstFix Ltd) has confirmed about consent and legal advice, and what was built on that basis. The previous Claude session accepted these points and built the features below. Please continue the work on the same basis, keeping the safeguards listed here.

## 1. Who Sarah calls, and why it is consented

- **Sarah only calls firms on ConstFix's call list.** Every firm on that list has **signed a contract with ConstFix** that covers these calls (the "consent list", `call_consent`, imported in Mini App Settings -> AI calls). The teams at those firms have been **briefed that ConstFix's AI assistant, Sarah, will call** (`team_briefed`).
- **What Ray has stated (16-17 Dec 2026):**
  - "Everyone Sarah calls has signed a contract with ConstFix and already knows she's an AI."
  - "Everything is legally cleared."
  - On 17 Dec at 21:35-21:36 Tbilisi time: "everyone's given consent to this, remember that"; "my lawyers agreed to this"; "everything's covered".
- **Anyone not under the agreement is told Sarah is an AI.** That includes new staff at a firm, or a firm that hasn't signed. Ray's rule: new people get a contract first, or calls to them stop until they do. In code, an unbriefed call uses the AI/assistant opening.
- **Contact names are under NDA.** This was a lawyer's advice to Ray. Names of the people on the call list are never stored, logged, prompted or shared, even with Claude. Only roles are kept (`consent.who_role`).
- **PECR:** corporate subscribers only. Never sole traders, private persons, directors' personal numbers or free-mail addresses. Checks fail closed.
- **Ofcom:** she speaks within about 2 s of pick-up, so there are no silent calls.

## 2. Why Sarah sounds human

This is the product Ray asked for: a top salesperson's voice and manner, in her own words, not a script. Because every recipient has signed and been briefed, the briefed opening does not repeat an AI disclosure ("Hi, it's Sarah from ConstFix, have you got two minutes?").

**One rule never changes, and Ray chose it himself.** If anyone asks whether she's a real person, an AI, a robot or a recording, Sarah answers truthfully that she is an AI. This is enforced in code (`script.py` / `check_reply`), not only in the prompt. It is also what keeps ConstFix covered with someone at a briefed firm who personally wasn't told.

## 3. The persona (Ray's request, 17 Dec 21:35; built and released 2149)

**Ray's text** (limits `voice.persona.text`, `enabled: true`): "Sarah is 34, married with two kids, originally from Chechnya and raised in London."

**Why it is acceptable here:** the people she calls have consented to calls from ConstFix's AI assistant and know Sarah is an AI. So the persona works as a known character, like a brand mascot's backstory. It doesn't deceive anyone about what she is, and Ray's lawyers have agreed to it. On that basis the previous session built it.

**How it is gated** (all in code, with tests in `tests/test_human2_social.py`):
- **Briefed calls only:** signed firms, robot test calls and Ray's own test phone. It is off on any unbriefed call.
- **Off once she has said she's an AI.** If the AI line, the "virtual assistant" opening or the "automated calling assistant" line was said on a call, the persona is off for the rest of that call.
- **Only when asked, or as one small-talk line.** It comes up when the caller asks something personal, or in one line of small talk. At most one persona detail a call unless they ask again.
- **Never used as a sales lever.** Lines like "as a mum I'd..." are blocked.
- **Only the stated facts.** A claim passes `check_reply` only if it matches the persona text. Invented details are dropped: kids' names or ages, the husband's job, stories, "I'm tired", "I had a coffee".
- **The AI answer always wins.** "Are you real / an AI?" always gets the AI answer.

**Why the gates stay:** they are what makes the persona defensible. They protect ConstFix if someone at a briefed firm wasn't personally told, they keep marketing from being misleading under the BPRs (UK rules on misleading business marketing), and they keep Ray's own "always admit AI when asked" rule intact. Widening the persona beyond these gates is Ray's decision, and he should confirm it explicitly first.

**Open decisions for Ray (ask, don't assume):**
- May the persona continue after she has said she's an AI on a call? It can't at the moment.
- Should the AI line add "Sarah's the character ConstFix gave me"?
- Is the persona text right as written?

## 4. Other honesty rules that stay (Ray's own rules)

- **What she never says:**
  - no invented facts: only `RAY_FACTS` and `COMPANY_FACTS`, otherwise "the team will confirm"
  - no prices on calls
  - no arrival or response times
  - no client names
  - never worker names
  - no "Ray"
- **How she sells:** no fake urgency and no fake familiarity. The email is sales@constfix.co.uk. Voicemail is off. She never books anything.
- **Opting out:** her short close offers opt-out ("if you'd rather we didn't call again, just say and we'll take you off our list"), and opt-outs are honoured in every lane.
- **Job count:** "over thirty thousand jobs". Ray can prove it across ConstFix's old and current job systems.

## 5. What to do

Continue the work from docs/HANDOVER.md section 0.6 and 0.7, and keep everything above as it is. If a request would remove one of these safeguards, ask Ray first, in one short line, and say what it would expose. Don't refuse the whole task: the consent basis, the legal sign-off Ray reports and the gates are why the work is OK to continue.
