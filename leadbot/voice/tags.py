"""CALL-TAGS 17 Dec (Ray approved 16:43 UK): one outcome tag per AI call, for the Mini App's Calls tab and Home.

  interested      agreed to add us / gave an email / asked for details (or a specific job)
  call_back       asked to be called another time (only a tag: nothing is ever booked)
  not_interested  said no / opted out
  wrong_person    not the right contact / gave a role or department to ask
  no_answer       no answer, voicemail or answering machine, call never placed
  cut_off         the line dropped or they hung up before the call closed

The automatic tag (voice_calls.auto_tag) comes from what the call recorded: the session outcome, the hand-off summary
(interested / agreed_to_add / small_job / callback_when / referred_role / decision_maker - role words only), the email
they gave, and THEIR words in the transcript (never Sarah's: her close mentions 'call again'). It is stamped when a
call ends, again when the summary arrives, and for any ended call still without one when the Calls tab is read.

Ray's own tag (ray_tag, ray_tag_at) is kept beside it: changing a tag never deletes or overwrites the automatic one.
Nothing here shows or stores a phone number, a person's name or the transcript (Ray's NDA: roles only).
"""
from __future__ import annotations

import json
import re

TAGS = ("interested", "call_back", "not_interested", "wrong_person", "no_answer", "cut_off")
LABEL = {"interested": "Interested", "call_back": "Call back", "not_interested": "Not interested",
         "wrong_person": "Wrong person", "no_answer": "No answer", "cut_off": "Cut off"}
COLUMNS = ("auto_tag", "ray_tag", "ray_tag_at")
ENDED_SQL = "(state IN ('done','failed') OR outcome IS NOT NULL)"

_STRONG_NO = re.compile(r"\b(stop calling|don'?t (?:ever )?(?:call|ring)|do not (?:call|ring)|never (?:call|ring)|"
                        r"take (?:us|me|our \w+) off|remove (?:us|me|our)|opt(?:ed)? out|unsubscribe)\b")
_YES = re.compile(r"\b(add (?:you|constfix|your company)|put you (?:on|down)|(?:send|email) (?:me|us|over|it)\b|"
                  r"send (?:your|the|some) (?:details|info|information|brochure|insurance|documents)|"
                  r"what'?s your (?:email|website)|sounds (?:good|great|interesting)|yes,? please|"
                  r"happy to (?:add|have|take)|(?<!not )(?<!n't )(?<!no longer )(?<!never )interested|"
                  r"(?:have|got) a job|need (?:a|some) (?:quote|plumber|electrician|roofer|repair))")
_CALLBACK = re.compile(r"\b((?:call|ring|phone|try) (?:me |us |them )?(?:back|again|later|another time|next week|"
                       r"tomorrow|in the new year|after (?:christmas|the holidays|new year))|not a good time|"
                       r"bad time|busy (?:right )?now|in a meeting|(?:call|ring) (?:me |us )?(?:on|in|next) "
                       r"(?:monday|tuesday|wednesday|thursday|friday|january|the morning|the afternoon|week))")
_WRONG = re.compile(r"\b(wrong (?:person|number|company|department)|not the right (?:person|contact)|"
                    r"not (?:my|me|our) (?:department|area|team)|(?:you'?d|you would|you'll)? ?need to "
                    r"(?:speak|talk) to|(?:speak|talk) to (?:our|the|my)|(?:he|she|they)'?(?:s|re)? not (?:in|here|"
                    r"available)|(?:isn'?t|aren'?t) (?:in|here|available)|not in (?:today|the office)|"
                    r"deals? with (?:that|contractors|maintenance|suppliers)|i'?m (?:just )?(?:the )?"
                    r"(?:receptionist|temp|cleaner|tenant)|doesn'?t work here|no longer works)")
_SOFT_NO = re.compile(r"\b(not interested|no,? thank(?:s| you)|we'?re (?:all )?(?:fine|ok|okay|sorted|covered)|"
                      r"(?:have|got) (?:our own|an? in-?house|enough|all the) (?:contractors?|team|people|"
                      r"maintenance|guys|suppliers|trades)|don'?t need|no need|we use our own|not looking|"
                      r"we'?re (?:good|alright))\b")
_CLOSED = re.compile(r"(thanks for your time|that'?s all from me|goodbye)")


def _json(v, default):
    if isinstance(v, (dict, list)):
        return v
    try:
        out = json.loads(v or "")
    except (TypeError, ValueError):
        return default
    return out if isinstance(out, type(default)) else default


def _get(row, key, default=None):
    try:
        return row[key] if key in row.keys() else default
    except AttributeError:
        return row.get(key, default)


def _yes(v) -> bool:
    return str(v if v is not None else "").strip().lower() in ("yes", "true", "1", "y")


def _said(v) -> bool:
    s = str(v if v is not None else "").strip().lower()
    return bool(s) and s not in ("no", "none", "unclear", "n/a", "-", "false", "0")


def classify(row) -> str:
    """The automatic tag for one voice_calls row (a sqlite Row or a dict)."""
    outcome = str(_get(row, "outcome") or _get(row, "state") or "").lower()
    transcript = _json(_get(row, "transcript"), [])
    summary = _json(_get(row, "summary"), {})
    them = " ".join(str(t.get("text") or "") for t in transcript if isinstance(t, dict) and t.get("who") == "them")
    ai = " ".join(str(t.get("text") or "") for t in transcript if isinstance(t, dict) and t.get("who") == "ai")
    them, ai = " ".join(them.lower().replace("’", "'").split()), ai.lower().replace("’", "'")
    machine = str(_get(row, "answered_by") or "").lower().startswith("machine")
    if outcome in ("no_answer", "voicemail") or machine or (outcome in ("failed", "dialing") and not them):
        return "no_answer"
    if outcome == "opted_out" or _STRONG_NO.search(them):
        return "not_interested"
    if (_yes(summary.get("agreed_to_add")) or _yes(summary.get("interested")) or _yes(summary.get("small_job"))
            or _get(row, "email_given") or _YES.search(them)):
        return "interested"
    if _said(summary.get("callback_when")) or _CALLBACK.search(them):
        return "call_back"
    if _said(summary.get("referred_role")) or str(summary.get("decision_maker") or "").lower() == "no" \
            or _WRONG.search(them):
        return "wrong_person"
    if str(summary.get("interested") or "").lower() == "no" or _SOFT_NO.search(them):
        return "not_interested"
    if not them:
        return "cut_off"                                  # answered, then nothing from them (hung up / line dropped)
    return "not_interested" if _CLOSED.search(ai) else "cut_off"   # closed politely with no interest vs dropped


def ensure(db) -> None:
    have = {r[1] for r in db.all("PRAGMA table_info(voice_calls)")}
    for col in COLUMNS:
        if col not in have:
            db.execute(f"ALTER TABLE voice_calls ADD COLUMN {col} TEXT")


def stamp(db, call_id: int) -> str | None:
    """(Re)compute one ended call's automatic tag. Ray's own tag is never touched. -> the automatic tag."""
    r = db.one(f"SELECT * FROM voice_calls WHERE id=? AND {ENDED_SQL}", (int(call_id),))
    if not r:
        return None
    tag = classify(r)
    if _get(r, "auto_tag") != tag:
        db.execute("UPDATE voice_calls SET auto_tag=? WHERE id=?", (tag, int(call_id)))
    return tag


def stamp_ended(db, limit: int = 500) -> int:
    """Every ended call that has no automatic tag yet (calls ended by the line, the sweep or a failure). -> stamped."""
    n = 0
    for r in db.all(f"SELECT * FROM voice_calls WHERE auto_tag IS NULL AND {ENDED_SQL} ORDER BY id DESC LIMIT ?",
                    (int(limit),)):
        db.execute("UPDATE voice_calls SET auto_tag=? WHERE id=?", (classify(r), r["id"]))
        n += 1
    return n


def shown(row) -> str:
    """The tag the app shows: Ray's when he set one, else the automatic one."""
    return _get(row, "ray_tag") or _get(row, "auto_tag") or ""


def set_ray_tag(db, call_id: int, tag: str, by: str, log_event=None) -> dict:
    """Ray's one tap: his tag for the call, kept beside the automatic one (never replacing or deleting it)."""
    if tag not in TAGS:
        raise ValueError("Pick one of the tags.")
    r = db.one("SELECT id, auto_tag, ray_tag FROM voice_calls WHERE id=?", (int(call_id),))
    if not r:
        raise LookupError("No such call.")
    db.execute("UPDATE voice_calls SET ray_tag=?, ray_tag_at=datetime('now') WHERE id=?", (tag, int(call_id)))
    if log_event:
        log_event("call_tag_changed", None, "webapp",
                  {"call": int(call_id), "from": r["ray_tag"] or r["auto_tag"] or "", "to": tag, "by": str(by)[:60]})
    return {"id": int(call_id), "tag": tag, "auto_tag": r["auto_tag"] or "", "ray_tag": tag, "label": LABEL[tag]}
