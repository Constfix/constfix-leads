"""After an AI call (B4, 16 Dec): the summary + transcript go to sales@ (never info@) and a short Telegram alert to
Ray. Runs in the leadbot process (job voice_handoff), whichever process carried the call, so mail and Telegram are
sent from one place. A call that was a real conversation (not an opt-out) makes the matching firm 'replied': it is
Ray's conversation now and the bot sends that firm nothing more. Dry run: nothing is emailed (stored only).
"""
from __future__ import annotations

import json
import re

from . import consent, script

# Ray 23:19: the call asks whether they'd add ConstFix to their contractors list
FIELDS = ("who_looks_after_contractors", "notes")
# HUMAN-D2 17 Dec: the same call also gives the outcome score (quality.score) - no second model call
SCORE_KEYS = ("decision_maker", "agreed_to_add", "small_job", "callback_when", "referred_role")
SUMMARY_SYSTEM = ("From this phone call transcript, take ONLY what the caller said (never guess). Keys: "
                  + ", ".join(FIELDS) + ", interested (yes/no/unclear), decision_maker (yes/no/unclear: the person "
                  "on the phone looks after contractors or suppliers, or decides who is added), agreed_to_add "
                  "(yes/no/unclear: yes only if they agreed to add ConstFix to their contractors / suppliers list or "
                  "portal, or to send their supplier or onboarding form), small_job (yes/no: they offered or asked "
                  "about a specific job), callback_when (when they asked us to call back, in time words only such as "
                  "'tomorrow morning'; 'yes' if no time was said), referred_role (the role or department they said to "
                  "contact, such as 'procurement team'; NEVER a person's name). who_looks_after_contractors is a role or "
                  "department only and notes never name a person (say their role). Empty string when not said.")
OUTCOME_WORDS = {"talked": "talked", "opted_out": "asked not to be called (do-not-call set)", "voicemail":
                 "voicemail left", "no_answer": "no answer", "no_conversation": "hung up before talking",
                 "error": "ended on a line / AI problem", "failed": "call not placed"}


def role_of(v) -> str:
    """who_looks_after_contractors, role words only (Ray's NDA: never a person's name): consent.who_role, else the
    wider role vocabulary on each part ('Jane, our office manager' -> 'office manager', 'Jane in procurement' ->
    'procurement'); a bare name -> ''."""
    from .quality import role_only
    t = " ".join(str(v or "").split())[:200]
    if not t:
        return ""
    tail = re.search(r"(?i)\b(?:in|from|at|on|runs|heads|leads)\s+(.+)$", t)
    for cand in (t, *re.split(r"[,;()]|\s-\s", t), tail.group(1) if tail else ""):
        got = consent.who_role(cand) or role_only(cand)
        if got:
            return got[:60]
    return ""


def summarise(ctx, transcript: list[dict], llm=None) -> dict:
    if not any(t["who"] == "them" for t in transcript):
        return {}
    text = "\n".join(f"{'Assistant' if t['who'] == 'ai' else 'Caller'}: {t['text']}" for t in transcript)
    try:
        if llm is not None:
            obj = llm(SUMMARY_SYSTEM, text)
        else:
            from ..llm import LLM
            m = str(ctx.limits.get("voice", "model", default="claude-haiku-5-5") or "claude-haiku-5-5")
            obj = LLM(ctx.settings.llm_provider, ctx.settings.llm_key, m, db=ctx.db).json(
                SUMMARY_SYSTEM, text, 300, purpose="voice_summary")
        if not isinstance(obj, dict):
            return {}
        out = {k: str(obj.get(k) or "")[:200] for k in (*FIELDS, "interested")}
        out["who_looks_after_contractors"] = role_of(out["who_looks_after_contractors"])    # never a name
        from .quality import (  # role words / time words only: never a name
            role_only,
            when_words,
        )
        yn = {k: str(obj.get(k) or "").strip().lower() for k in SCORE_KEYS[:3]}
        extra = {**{k: v for k, v in yn.items() if v in ("yes", "no", "unclear")},
                 "callback_when": when_words(obj.get("callback_when")), "referred_role": role_only(obj.get("referred_role"))}
        return {**out, **{k: v for k, v in extra.items() if v}}
    except Exception as e:                               # noqa: BLE001 - the transcript is sent anyway
        ctx.db.log_event("voice_error", None, "voice", {"summary": type(e).__name__})
        return {}


def email_verdict(ctx, call, row) -> str:
    """The contractors' address the caller gave, and whether the details may be emailed to it: a company / role
    address yes; a named person's address only when the email lane's director check passes (officers.director_hold:
    never a director's address, fail closed); free-mail was refused on the call and is never stored."""
    keys = call.keys() if hasattr(call, "keys") else ()
    email = call["email_given"] if "email_given" in keys else None
    if not email:
        return "Email for contractors: none given"
    if "email_confirmed_at" in keys and not call["email_confirmed_at"]:      # EMAILFIX 17 Dec: never mail an address
        return (f"Email for contractors: {email} - NOT CONFIRMED on the call (her read-back was corrected or not "
                "answered): check it before sending anything")
    if (call["email_kind"] if "email_kind" in keys else None) != "person":
        return f"Email for contractors: {email} (company / role address: OK to send the details)"
    from ..checker.officers import director_hold
    fid = _link_firm(ctx, row)
    firm = ctx.db.one("SELECT * FROM firms WHERE id=?", (fid,)) if fid else None
    try:
        why = director_hold(ctx, {"email": email}, firm)
    except Exception as e:                               # noqa: BLE001 - fail closed
        why = f"the director check failed ({type(e).__name__})"
    if why:
        return (f"Email for contractors: {email} - HELD, do not email it: {why}. Ask them for a company address "
                "(contractors@ / maintenance@).")
    return f"Email for contractors: {email} (a named address; the director check passed: OK to send the details)"


def email_text(call, row, summary: dict, ctx=None) -> tuple[str, str]:
    company = (row["company"] if row else None) or "a consented firm"
    outcome = OUTCOME_WORDS.get(call["outcome"] or "", call["outcome"] or "?")
    subject = f"AI call{' (TEST)' if call['test'] else ''}: {company} - {outcome}"
    lines = [f"Company: {company}", f"Who to ask for: {(consent.who_role(row['who']) if row else '') or '-'}",
             f"Number called: {(row['number'] if row else '') or '-'}",
             f"When (UTC): {call['started_at']} - {call['ended_at'] or '?'}", f"Outcome: {outcome}",
             f"Consent: {(row['consent_source'] if row else '') or '-'}"]
    if ctx is not None:
        lines.append(email_verdict(ctx, call, row))
        keys = call.keys() if hasattr(call, "keys") else ()
        if "email_given" in keys and call["email_given"]:   # FOLLOWUP 17 Dec: the bot's own details email to them
            from .followup import words
            lines.append("Details email from the bot: " + (words(call) or "not decided yet (it goes about a minute "
                                                                         "after the call)"))
    lines.append("")
    if summary:
        lines += ["What they told us:"] + [f"  {k.replace('_', ' ')}: {v}" for k, v in summary.items() if v] + [""]
    lines += ["Transcript:"] + [f"  {'AI' if t['who'] == 'ai' else 'Them'}: {t['text']}"
                                + (f"  [{t['note']}]" if t.get("note") else "")
                                for t in json.loads(call["transcript"] or "[]")]
    lines += ["", "The AI quoted no price and booked nothing. Ray replies from sales@."]
    return subject, "\n".join(lines)


def _send_mail(ctx, subject: str, body: str) -> bool:
    from email.message import EmailMessage

    from ..outreach_mail.common import smtp_send
    mb = getattr(ctx.settings, "sales_mailbox", None)
    if ctx.dry_run or mb is None:
        return False
    m = EmailMessage()
    m["From"] = mb.address
    m["To"] = mb.address                                  # sales@ itself (never info@)
    m["Subject"] = subject
    m.set_content(body)
    smtp_send(mb, m)
    return True


def _link_firm(ctx, row) -> int | None:
    from ..finder.store import Store
    key = Store.norm_name(row["company"]) if row and row["company"] else None
    if not key:
        return None
    ids = [f["id"] for f in ctx.db.all("SELECT id, name FROM firms") if Store.norm_name(f["name"]) == key]
    return ids[0] if len(ids) == 1 else None


def hand_off(ctx, call_id: int, llm=None, send=None) -> dict:
    call = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (call_id,))
    if call is None or call["handed_off"] or call["state"] not in ("done", "failed"):
        return {"sent": False}
    row = ctx.db.one("SELECT * FROM call_consent WHERE id=?", (call["consent_id"],))
    summary = summarise(ctx, json.loads(call["transcript"] or "[]"), llm)
    subject, body = email_text(call, row, summary, ctx)
    sent = False
    if call["outcome"] not in ("no_answer", "failed"):
        try:
            sent = (send or _send_mail)(ctx, subject, body)
        except Exception as e:                           # noqa: BLE001 - tried again on the next run
            ctx.db.log_event("voice_error", None, "voice", {"call": call_id, "mail": type(e).__name__})
            return {"sent": False, "error": type(e).__name__}
        company = (row["company"] if row else None) or "a consented firm"
        from .quality import mark_buttons
        talked = any(t.get("who") == "them" for t in json.loads(call["transcript"] or "[]"))
        btn = mark_buttons(call_id) if talked else None   # HUMAN-D2: Ray's taps, the only way these are set
        ctx.notifier.alert(f"📞 AI call{' (test)' if call['test'] else ''}: {company} - "
                           f"{OUTCOME_WORDS.get(call['outcome'], call['outcome'])}. Summary and transcript in sales@."
                           + (" Tap when they've added us to their list or given us a first job." if btn else ""),
                           **({"buttons": btn, "quick": btn[0]} if btn else {}))
    firm = _link_firm(ctx, row)
    if firm and call["outcome"] == "talked" and not call["test"]:
        ctx.db.execute("UPDATE firms SET status='replied', updated_at=datetime('now') WHERE id=? AND status IN "
                       "('found','checking','verified','contacted')", (firm,))
    from .quality import score
    try:                                                 # HUMAN-D2: what the call got us, kept with the summary
        summary = {**summary, "score": score(call, summary)}
    except Exception as e:                               # noqa: BLE001 - the hand-off never fails on the score
        ctx.db.log_event("voice_error", None, "voice", {"call": call_id, "score": type(e).__name__})
    ctx.db.execute("UPDATE voice_calls SET handed_off=1, summary=? WHERE id=?", (json.dumps(summary), call_id))
    try:                                                 # CALL-TAGS: the summary sharpens the automatic tag
        from . import tags
        tags.stamp(ctx.db, call_id)
    except Exception as e:                               # noqa: BLE001
        ctx.db.log_event("voice_error", None, "voice", {"call": call_id, "tag": type(e).__name__})
    ctx.db.log_event("voice_call_done", firm, "voice", {"call": call_id, "outcome": call["outcome"], "mailed": sent})
    return {"sent": sent, "summary": summary}


def pending(ctx, llm=None, send=None) -> int:
    """Job voice_handoff: every finished call not handed over yet."""
    try:
        ids = [r["id"] for r in ctx.db.all("SELECT id FROM voice_calls WHERE handed_off=0 AND state IN "
                                           "('done','failed') ORDER BY id LIMIT 20")]
    except Exception:                                    # noqa: BLE001 - no table yet: nothing to do
        return 0
    return sum(1 for i in ids if hand_off(ctx, i, llm, send).get("sent"))


assert "8144" not in script.VOICEMAIL and "info@" not in script.close() and "8144" not in script.close()   # Ray's rule
