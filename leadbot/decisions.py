"""DECIDE1 17 Dec: Ray answers the bot's open decisions from Telegram (/decisions, or the morning digest's
'Answer decisions' button).

The decisions themselves are kept in ONE place: morning.OPEN_DECISIONS (a stable id + one line each). A later release
retires a decision by removing its line (and says in the commit what Ray decided).

A tap ONLY records Ray's answer: kv 'decision:<id>' (answer + when) and an event 'decision_answered' (id, answer, at).
It never changes a setting, a switch or a tunable - the lead applies answered decisions in a release. The reply says
so: "Noted - Claude will apply it in the next update."

Answers: yes / no close the decision (it is no longer listed as open); 'later' is recorded but keeps it open (asked
again in the next digest). Button data: 'dec_list' (open the list) and 'dec:<id>:<y|n|l>' (<= 64 bytes).
"""
from __future__ import annotations

import json
from datetime import timezone

KV_PREFIX = "decision:"
ANSWERS = {"y": "yes", "n": "no", "l": "later"}
WORDS = {"yes": "✅ Yes", "no": "❌ No", "later": "⏸ Later"}
NOTED = "Noted - Claude will apply it in the next update."
LATER_NOTE = "I'll ask again in the next morning digest."
LIST_BUTTON = ("🧭 Answer decisions", "dec_list")


def all_decisions() -> tuple[tuple[str, str], ...]:
    from .morning import OPEN_DECISIONS
    return OPEN_DECISIONS


def text_of(did: str) -> str | None:
    return dict(all_decisions()).get(did)


def answer_of(ctx, did: str) -> dict | None:
    """Ray's recorded answer {'answer': yes|no|later, 'at': ...}, else None."""
    raw = ctx.db.kv_get(KV_PREFIX + did)
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except ValueError:
        return None
    return got if isinstance(got, dict) and got.get("answer") in WORDS else None


def open_decisions(ctx) -> list[tuple[str, str]]:
    """The decisions still waiting for Ray: not answered, or answered 'later'."""
    out = []
    for did, text in all_decisions():
        a = answer_of(ctx, did)
        if a is None or a["answer"] == "later":
            out.append((did, text))
    return out


def buttons_for(did: str) -> list[list[tuple[str, str]]]:
    return [[(WORDS["yes"], f"dec:{did}:y"), (WORDS["no"], f"dec:{did}:n"), (WORDS["later"], f"dec:{did}:l")]]


def items(ctx) -> list[tuple[str, list]]:
    """One (text, buttons) per open decision, numbered - what /decisions sends."""
    return [(f"🧭 {i}. {text}", buttons_for(did)) for i, (did, text) in enumerate(open_decisions(ctx), 1)]


def header(ctx) -> str:
    n = len(open_decisions(ctx))
    if not n:
        return "🧭 No decisions waiting for you."
    return (f"🧭 {n} decision{'s' if n != 1 else ''} waiting for you - tap an answer under each. A tap only records "
            "your answer; nothing changes until Claude's next update.")


def parse(data: str) -> tuple[str, str] | None:
    """'dec:<id>:<y|n|l>' -> (id, 'yes'|'no'|'later'), else None (unknown id or answer)."""
    parts = str(data or "").split(":")
    if len(parts) != 3 or parts[0] != "dec" or parts[2] not in ANSWERS or text_of(parts[1]) is None:
        return None
    return parts[1], ANSWERS[parts[2]]


def record(ctx, did: str, answer: str, source: str = "telegram") -> str:
    """Store Ray's answer (kv + event) and return the text the decision's message is edited to. Changes nothing
    else - no setting, switch or tunable. source: 'telegram' (chat buttons) or 'webapp' (the app's Decisions page)."""
    at = ctx.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ctx.db.kv_set(KV_PREFIX + did, json.dumps({"answer": answer, "at": at}))
    ctx.db.log_event("decision_answered", source=source, data={"id": did, "answer": answer, "at": at})
    text = text_of(did) or did
    tail = LATER_NOTE if answer == "later" else NOTED
    return f"🧭 {text}\n\nYour answer: {WORDS[answer]}. {tail}"


def handle(ctx, data: str) -> str | None:
    """A decision button -> the text to show (edited into its message), or None when it isn't a decision tap."""
    got = parse(data)
    if got is None:
        return "That decision isn't open any more." if str(data or "").startswith("dec:") else None
    return record(ctx, *got)


def listing(ctx) -> dict:
    """DESIGNER 17 Dec: every decision in OPEN_DECISIONS with Ray's answer so far (for the app's Decisions page)."""
    items = []
    for did, text in all_decisions():
        a = answer_of(ctx, did) or {}
        items.append({"id": did, "text": text, "answer": a.get("answer", ""), "at": a.get("at", "")})
    n = sum(1 for x in items if x["answer"] in ("", "later"))
    return {"items": items, "open": n, "note": header(ctx), "noted": NOTED}
