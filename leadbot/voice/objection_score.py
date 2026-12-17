"""SARAH-OBJECTIONS 18 Dec, lesson 6: scorer checks for what she says after pushback, on every robot call (the
robots now raise the common objections - robot_objections). Each check is read from her own transcript (what she
heard / said; T<n> = its n-th line from 1, as the other robot checks):

- the direct question is answered first: 'are you on Fixflo / CIS registered / on a framework?' -> her first sentence
  (the second, after a short reaction) answers it: the thing named, a yes / no, or 'not sure, the team will confirm';
- one honest try: her reply to the first pushback has at most one question, and no weak ask ('would you be open to
  adding us?'), no exit offer ('shall I just send our details over ...?') and no apology for herself;
- one clear ask: that one question is a real ask (the address / the list), not a check like 'does that make sense?';
- she lets a second no go: after her one try, the next no gets no more asks or pitch (her thanks / the close).
Plus: any apology for herself anywhere ('that's on me', 'I was rambling').
n['objection'] keeps the counts; aggregate() / summary_line() give the --summary line."""
from __future__ import annotations

import re

from . import script

_CLOSE = re.compile(r"sales\s*(?:@|at\b)|take you off our list|won'?t call again", re.IGNORECASE)
_NOT_SURE = re.compile(r"\bnot sure\b|\bteam (?:will|'ll|can) (?:confirm|check)\b|\bdon'?t know\b|\bcan'?t say\b",
                       re.IGNORECASE)
_YES_NO = re.compile(r"^\W*(?:yes|yeah|yep|no|nope|we are|we're not|we aren'?t)\b", re.IGNORECASE)
_TOPIC = {"fixflo": re.compile(r"fix ?flo", re.IGNORECASE), "cis": re.compile(r"\bcis\b", re.IGNORECASE),
          "framework": re.compile(r"framework", re.IGNORECASE)}
_WRONG = re.compile(r"\bnot the (?:right )?person\b|\bwrong person\b|\bnot (?:me|my (?:call|department|job))\b|"
                    r"\bi don'?t (?:deal with|handle|look after) (?:that|contractors)\b", re.IGNORECASE)


def _sents(text: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.?!])\s+", " ".join(str(text or "").split())) if x]


def _first_part(text: str) -> str:
    """Her first sentence; with a short reaction first ('Good question.', 'Sure.'), the next one too."""
    s = _sents(text)
    if not s:
        return ""
    return " ".join(s[:2]) if len(s[0].split()) <= 3 and len(s) > 1 else s[0]


def answers_first(said: str, reply: str) -> bool:
    """Her reply's first part answers the direct question in their words."""
    topics = script._asked_topics(said, True)
    head = _first_part(reply)
    if not head:
        return False
    if _NOT_SURE.search(head) or _YES_NO.search(head):
        return True
    names = [rx for k, rx in _TOPIC.items() if topics.get(k)] + \
        [re.compile(re.escape(o), re.IGNORECASE) for o in topics.get("others") or []]
    return any(rx.search(head) for rx in names)


def _is_close(t: dict) -> bool:
    return str(t.get("note") or "").startswith(("close", "interrupted close")) or bool(_CLOSE.search(str(t.get("text")
                                                                                                         or "")))


def pushed_back(said: str) -> bool:
    """Their line is pushback: a polite no, 'we've got contractors', unsure, or 'not the right person'."""
    return script.pushback(said) or (bool(_WRONG.search(" ".join(str(said or "").split())))
                                     and not script.asks_question(said))


def check(tr: list[dict], n: dict, fails: list, warns: list) -> None:
    """The checks above; FAILs name the turn (T<n>) and her words."""
    o = {"pushbacks": 0, "first_tries": 0, "tries_ok": 0, "second_nos": 0, "let_go": 0, "direct_qs": 0,
         "answered_first": 0, "apologies": 0, "weak_asks": 0, "unasked_facts": 0, "email_repeats": 0}
    mine: list[str] = []                                 # lesson 8: her model email lines so far (the close aside)
    for k, t in enumerate(tr):
        if t.get("who") != "ai" or _is_close(t) or str(t.get("note") or "").startswith(("team briefed", "opening")):
            continue
        for snt in _sents(t.get("text")):
            if script.email_line(snt) and script.same_email_line(snt, mine):
                o["email_repeats"] += 1
                if o["email_repeats"] == 1:
                    fails.append(f"email line said again: T{k + 1} '{snt[:60]}'")
            if script.email_line(snt):
                mine.append(snt)
    tried = False                                        # she has had her one try after a pushback
    for i, t in enumerate(tr):
        if t.get("who") == "ai" and not _is_close(t) and script.gives_up(t.get("text")):
            o["apologies"] += 1
            if o["apologies"] == 1:
                fails.append(f"apologised for herself: T{i + 1} '{str(t.get('text'))[:60]}'")
        if t.get("who") != "them":
            continue
        said = str(t.get("text") or "")
        j = next((k for k in range(i + 1, len(tr)) if tr[k].get("who") in ("ai", "them")), None)
        if j is None or tr[j].get("who") != "ai":
            continue                                     # no reply of hers to this line
        reply = str(tr[j].get("text") or "")
        last = next((str(x.get("text") or "") for x in reversed(tr[:i]) if x.get("who") == "ai"), "")
        extra = [x for x in _sents(reply) if not _is_close(tr[j]) and script.unasked_fact(x, said, last)]
        if extra:                                        # lesson 7 (Ray's #20 T18: 'I never even asked you about
            o["unasked_facts"] += 1                      # that'): a fact about us their line didn't ask for
            if o["unasked_facts"] == 1:
                fails.append(f"a fact nobody asked for: T{j + 1} '{extra[0][:55]}' (after T{i + 1} '{said[:40]}')")
        if script.asks_why_email(said) and not _is_close(tr[j]) and script.email_line((_sents(reply) or [""])[0]):
            fails.append(f"their 'why the email?' not answered first: T{j + 1} '{reply[:55]}'")   # lesson 8
        if script._asked_topics(said, True) and not script.wants_out(said):
            o["direct_qs"] += 1
            if answers_first(said, reply):
                o["answered_first"] += 1
            else:
                fails.append(f"their question not answered first: T{i + 1} '{said[:45]}' -> T{j + 1} "
                             f"'{reply[:50]}'")
        if not pushed_back(said) or script.wants_out(said):
            continue
        o["pushbacks"] += 1
        if tried:                                        # a second no after her one try
            o["second_nos"] += 1
            if _is_close(tr[j]) or not script.pushes_again(reply):
                o["let_go"] += 1
            else:
                fails.append(f"kept pushing after a second no: T{i + 1} '{said[:40]}' -> T{j + 1} '{reply[:50]}'")
            continue
        if _is_close(tr[j]):
            continue                                     # let go at once (allowed: real people mostly do)
        o["first_tries"] += 1
        wrong = []
        if reply.count("?") > 1:
            wrong.append("more than one question")
        if script.weak_ask(reply) or script.exit_ask(reply):
            o["weak_asks"] += 1
            wrong.append("a weak / exit ask")
        if script.gives_up(reply):
            wrong.append("an apology")
        if wrong:
            fails.append(f"after pushback not one clear, honest try ({', '.join(wrong)}): T{j + 1} '{reply[:55]}'")
        else:
            o["tries_ok"] += 1
        if script.her_one_try(reply) or "?" in reply:
            tried = True
    n["objection"] = o


def aggregate(items: list[dict]) -> dict:
    """Across calls: how many had pushback, and how each check went."""
    agg = {k: sum(int((x or {}).get(k) or 0) for x in items) for k in
           ("pushbacks", "first_tries", "tries_ok", "second_nos", "let_go", "direct_qs", "answered_first", "apologies",
            "weak_asks", "unasked_facts", "email_repeats")}
    agg["calls"] = len(items)
    agg["calls_with_pushback"] = sum(1 for x in items if (x or {}).get("pushbacks"))
    return agg


def summary_line(agg: dict) -> list[str]:
    if not agg or not agg.get("calls"):
        return []
    tries = agg["tries_ok"]
    return [f"pushback (SARAH-OBJECTIONS): {agg['calls_with_pushback']}/{agg['calls']} calls had some; one clear "
            f"honest try {tries}/{agg['first_tries']}; second no let go {agg['let_go']}/{agg['second_nos']}; their "
            f"direct question answered first {agg['answered_first']}/{agg['direct_qs']}; apologies for herself "
            f"{agg['apologies']}; weak / exit asks {agg['weak_asks']}; facts nobody asked for "
            f"{agg.get('unasked_facts', 0)}; email line said again {agg.get('email_repeats', 0)}"]
