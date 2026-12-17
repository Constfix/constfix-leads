"""How human the AI calls sounded (HUMAN-D 17 Dec): `python -m leadbot.voice.quality --report [--n N]`.

Read-only. One block per recent call from voice_calls.metrics: connection -> MEDIA_START, MEDIA_START -> Sarah's first
audio, each reply gap (caller stopped -> Sarah's first audio), the caller's speech segments, barge-ins, empty
speech-to-text results, talk time each side, the voice used and what went wrong. Never a number dialled, never a
word said by the caller.

HUMAN-D2 (17 Dec): what each call got us (score(): added to the contractors list, an email, a call back, a referral
to a role, not interested, voicemail, no answer, wrong number), stored as voice_calls.summary["score"] at hand-off, and
the funnel by day with the conversion % that Ray's 80% target is measured on: (added to list or email given) over
connected calls. Only fixed words are kept: a role from a role vocabulary (never a person's name), a call-back time
from time words, and counts."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone

FIELDS = (("connect_to_media_ms", "line open -> audio start (ms)"),
          ("media_to_first_audio_ms", "audio start -> Sarah's first word (ms)"),
          ("first_audio_ms_median", "reply gap median (ms)"), ("first_audio_ms_max", "reply gap worst (ms)"),
          ("reply_gaps_s", "reply gaps (s)"), ("caller_segments", "caller speech segments"),
          ("turns", "turns"), ("barge_ins", "barge-ins"), ("stt_empty", "speech-to-text empty"),
          ("caller_talk_s", "caller talked (s)"), ("sarah_talk_s", "Sarah talked (s)"),
          ("backchannels", "backchannels"), ("tts_provider", "voice"), ("tts_model", "voice model"),
          ("amd", "answering-machine check"), ("line_end", "line end"),
          # PHANTOM 17 Dec: what was heard while Sarah's audio was playing (hearing.py)
          ("echo_dropped", "segments dropped as Sarah's echo"), ("phantom_dropped", "segments dropped as line noise"),
          ("echo_guarded_s", "caller line silenced under Sarah (s)"), ("echo_bursts", "echo bursts kept from the VAD"),
          ("echo_dbfs_p90", "line under Sarah p90 (dBFS)"))


# ---------------------------------------------------------------- HUMAN-D2: what each call got us
# SALES-RESEARCH-2 (sales_style.md 2.6): the stages Ray tracks weekly. The 80% target is for "next step agreed" among
# calls that reached the decision-maker; "added to list" and "first job" are Ray's own taps (never inferred here).
OUTCOMES = ("agreed_to_add", "email_given", "small_job", "callback", "referred", "not_interested", "voicemail",
            "no_answer", "wrong_number")
NEXT_STEPS = ("agreed_to_add", "email_given", "small_job")      # a next step agreed on the call
STAGES = (("dialled", "dialled"), ("reached", "reached"), ("decision_maker", "decision-maker"),
          ("next_step", "next step agreed"), ("added_to_list", "on their list (Ray)"),
          ("first_job", "first job (Ray)"))
LABELS = {"agreed_to_add": "agreed to add us / send their form", "email_given": "email for our details",
          "small_job": "small job offered", "callback": "call back", "referred": "referred",
          "not_interested": "not interested", "voicemail": "voicemail", "no_answer": "no answer",
          "wrong_number": "wrong number", "talked": "talked, no next step", "no_conversation": "no conversation",
          "in_progress": "in progress"}
TARGET_PCT = 80                                          # Ray 17 Dec; measured as 2.6 suggests (see above)
RAY_MARKS = {"list": ("ray_list_at", "on their contractors list"), "job": ("ray_job_at", "first job")}

_NEG = re.compile(r"(?i)(?:n['’]t|\b(?:dont|wont|cant|couldnt|wouldnt|not|never|cannot|no))\s+(?:\w+\s+){0,2}$")
ADDED = re.compile(
    r"(?i)\b(?:(?:i'?ll|we'?ll|i will|we will|we can|i can|happy to|we could|i could|we'?d|i'?d) (?:\w+ )?"
    r"(?:add|put|get|pop|stick) (?:you|constfix|your (?:company|firm|details|name))\b"
    r"|(?:i'?ll|we'?ll|i will|we will|i can|we can|happy to|we could|i could) (?:\w+ )?send (?:you |over |across )*"
    r"(?:our|the|a|an) (?:[\w-]+ ){0,3}(?:form|pack|questionnaire|application|paperwork)"
    r"|(?:fill in|fill out|complete|register on|sign up on) (?:our|the) (?:[\w-]+ ){0,3}(?:form|portal|pack)"
    r"|(?:yes|yeah|yep|sure|ok|okay|fine|please|go ahead)[,.!]?\s+(?:\w+\s+){0,2}(?:add|put) us\b)")
CALLBACK = re.compile(
    r"(?i)\b(?:call|ring|phone|try) (?:us |me |him |her |them |back |again )*"
    r"(?:back|again|later|another time|tomorrow|next week|after|in the (?:morning|afternoon)|on (?:mon|tues|wednes|thurs|fri)day)"
    r"|\bnot a good time\b|\bbad time\b|\b(?:in|into|in to) a meeting\b|\bbusy (?:right )?now\b")
TIME = re.compile(
    r"(?i)\b(?:tomorrow(?: (?:morning|afternoon))?|later (?:today|on|this week)|this (?:morning|afternoon|evening|week)"
    r"|next (?:week|month|monday|tuesday|wednesday|thursday|friday)"
    r"|(?:mon|tues|wednes|thurs|fri)day(?: (?:morning|afternoon))?|in the (?:morning|afternoon)"
    r"|(?:after|before|around|about|at) (?:\d{1,2}(?:[:.]\d{2})?|one|two|three|four|five|six|nine|ten|eleven|twelve"
    r"|noon|lunch|lunchtime|christmas|new year|the new year|the holidays)(?: ?(?:am|pm|o'?clock|thirty))?"
    r"|in (?:an|a|half an|\d+|two|three|a couple of) (?:hour|hours|minutes|week|weeks|day|days)"
    r"|in (?:january|february|the new year))\b")
WRONG = re.compile(
    r"(?i)\bwrong number\b|\bwrong (?:company|business)\b|\b(?:you'?ve|you have) got the wrong\b"
    r"|\bno(?:body| one)? (?:here )?(?:by|called|of) that name\b|\bno (?:company|business|firm) (?:called|by that name)"
    r"|\b(?:this is|it'?s) (?:a )?(?:private|home|personal|residential) (?:number|line|phone)\b"
    r"|\bnot a business\b|\bnever heard of (?:that|this|the) (?:company|firm|business)\b")
NOT_INTERESTED = re.compile(
    r"(?i)\bnot interested\b|\bwe(?:'re| are) (?:all )?(?:sorted|covered|fully covered)\b"
    r"|\b(?:already )?(?:have|got) (?:our own|enough|all the) (?:contractors?|people|suppliers?|trades)\b"
    r"|\bdon'?t (?:need|use|take on) (?:any |outside |new |more )?(?:contractors?|suppliers?|anyone)\b")
DECIDER = re.compile(
    r"(?i)^\W*(?:yes,? |yeah,? )?speaking\b|\bthat'?s me\b|\b(?:you'?re|you are) (?:speaking|talking) (?:to|with) "
    r"(?:me|the right person|the (?:\w+ ){0,2}(?:manager|director|owner|partner|head|buyer))\b"
    r"|\bi (?:look after|deal with|handle|manage|sort out|organise|run|approve|am in charge of|decide on) (?:all )?"
    r"(?:the |our )?(?:contractors?|maintenance|suppliers?|repairs|onboarding|approvals|procurement|that side|that)\b"
    r"|\bi'?m (?:the|one of the) (?:[\w-]+ ){0,2}(?:manager|director|owner|partner|md|head|lead|buyer|surveyor|"
    r"coordinator)\b")
SMALL_JOB = re.compile(
    r"(?i)\b(?:we(?:'ve| have)|i(?:'ve| have)|there'?s|we'?ve got|i'?ve got) (?:got )?(?:a|an|one|some) "
    r"(?:small |little |quick |urgent )?(?:job|repair|leak|works?) (?:for you|you could|that needs|at|on|in|coming)"
    r"|\bcould you (?:quote|price|have a look at|come (?:and|to) (?:look|see))")
REFER = re.compile(
    r"(?i)\b(?:speak|talk) (?:to|with)|\bget in touch with|\bcontact|\bask for|\btry|\bgoes? (?:to|through)"
    r"|\bhandled by|\bdealt with by|\bdeals with (?:that|this|it)|\bbest (?:person|people) (?:is|are|would be)"
    r"|\bpass (?:it|you|that|your details) (?:on|over|through) to")
ROLE_EXTRA = frozenset("""department dept desk buyer buyers estimator estimators estimating quantity surveying project
projects site supply chain supplier suppliers vendor vendors hr legal qs approvals onboarding subcontract subcontractor
subcontractors trades works coordinator coordinators administrator administrators officer officers in charge of
property-management our their""".split())
_FILLER = frozenset("the and a an any whoever answers of in to for our their".split())


def role_only(v) -> str:
    """A role or department in role words only ('the procurement team', 'Head of Facilities'); anything with a
    word outside the role vocabulary - a person's name - gives ''."""
    from .consent import ROLE_WORDS
    t = " ".join(str(v or "").split())
    m = re.search(r"\(([^()]{1,60})\)", t)
    words = [w for w in re.split(r"[\s/,&+]+", (m.group(1) if m else t).strip(" -.")) if w]
    vocab = ROLE_WORDS | ROLE_EXTRA
    if not words or not all(w.lower().strip(".-'") in vocab for w in words):
        return ""
    while words and words[0].lower() in _FILLER:
        words.pop(0)
    while words and words[-1].lower() in _FILLER:
        words.pop()
    if not any(w.lower() not in _FILLER for w in words):
        return ""
    return " ".join(words).lower()[:60]


def _role_after(text: str) -> str:
    """'you'd need to speak to the procurement team about that' -> 'procurement team'; a name -> ''."""
    from .consent import ROLE_WORDS
    vocab = ROLE_WORDS | ROLE_EXTRA
    for m in REFER.finditer(text):
        after = text[m.end():m.end() + 80]
        words = re.findall(r"[A-Za-z][A-Za-z'-]*", after)
        if words and words[0].lower().strip("'") not in vocab:      # 'speak to <a name> in procurement': the role
            dept = re.match(r"\s*(?:[A-Za-z'-]+\s+){1,3}(?:in|from|at|on)\s+(.*)", after)
            words = re.findall(r"[A-Za-z][A-Za-z'-]*", dept.group(1)) if dept else []
        take = []
        for w in words:
            if w.lower().strip("'") not in vocab:
                break
            take.append(w)
        got = role_only(" ".join(take))
        if got:
            return got
    return ""


def when_words(v) -> str:
    """Only the time words ('tomorrow morning', 'after 2 pm'), or 'yes' when a call back was asked with no time."""
    t = str(v or "").strip()
    found = [" ".join(m.group(0).lower().split()) for m in TIME.finditer(t)][:2]
    if found:
        return " ".join(found)
    return "" if t.lower() in ("", "no", "none", "n/a", "unclear", "not said") else "yes"


def _hits(rx, lines: list[str]) -> list:
    """Matches not negated just before ('we won't add you', 'no supplier form')."""
    return [(ln, m) for ln in lines for m in rx.finditer(ln) if not _NEG.search(ln[:m.start()][-30:])]


def _yes(summary: dict, key: str) -> str:
    return str(summary.get(key) or "").strip().lower()


def score(call, summary: dict | None = None) -> dict:
    """What the call got us, from the existing call-end summary (handoff.summarise: interested, decision_maker,
    agreed_to_add, small_job, callback_when, referred_role) and the transcript / email / outcome already stored. No
    new model call. Ray's own results (on their list, first job) are his taps (RAY_MARKS), never set here."""
    from .relay import is_machine
    summary = summary or {}
    try:
        tx = json.loads(call["transcript"] or "[]") or []
    except (ValueError, TypeError):
        tx = []
    them = [str(t.get("text") or "") for t in tx if t.get("who") == "them"]
    outcome, state = call["outcome"], call["state"]
    keys = call.keys() if hasattr(call, "keys") else ()
    answered = call["answered_by"] if "answered_by" in keys else None
    email = (call["email_given"] if "email_given" in keys else None) or ""
    got: list[str] = []
    when = role = ""
    decider = False
    if outcome == "voicemail" or is_machine(answered):
        got.append("voicemail")
    elif outcome in ("no_answer", "failed") or (outcome is None and state in ("no_answer", "failed")):
        got.append("no_answer")
    conversation = bool(them) and "voicemail" not in got
    reached = "voicemail" not in got and "no_answer" not in got and (outcome is not None or state == "done")
    if conversation:
        if _hits(WRONG, them):
            got.append("wrong_number")
        llm = _yes(summary, "agreed_to_add")
        if llm == "yes" or (llm != "no" and _hits(ADDED, them)):
            got.append("agreed_to_add")
        if email:
            got.append("email_given")
        llm = _yes(summary, "small_job")
        if llm == "yes" or (llm != "no" and _hits(SMALL_JOB, them)):
            got.append("small_job")
        role = role_only(summary.get("referred_role")) or next(
            (r for r in (_role_after(ln) for ln in them) if r), "")
        if role:
            got.append("referred")
        when = when_words(summary.get("callback_when"))
        if not when and _hits(CALLBACK, them):
            when = next((when_words(ln[m.start():]) for ln, m in _hits(CALLBACK, them) if TIME.search(ln[m.start():])),
                        "") or "yes"
        if when and outcome != "opted_out":
            got.append("callback")
        else:
            when = ""
        if not any(o in got for o in NEXT_STEPS) and (
                outcome == "opted_out" or _yes(summary, "interested") == "no" or _hits(NOT_INTERESTED, them)):
            got.append("not_interested")
        llm = _yes(summary, "decision_maker")             # only someone who decides / onboards agrees to add us
        decider = "wrong_number" not in got and (llm == "yes" or (llm != "no" and (
            bool(_hits(DECIDER, them)) or "agreed_to_add" in got or "small_job" in got)))
    elif email:
        got.append("email_given")
    next_step = any(o in got for o in NEXT_STEPS)
    if got:
        main = next(o for o in ("wrong_number", "agreed_to_add", "small_job", "email_given", "referred", "callback",
                                "not_interested", "voicemail", "no_answer") if o in got)
    else:
        main = "in_progress" if outcome is None and state not in ("done",) else (
            "talked" if conversation else "no_conversation")
    out = {"v": 2, "main": main, "outcomes": [o for o in OUTCOMES if o in got], "reached": reached,
           "conversation": conversation, "decision_maker": decider, "next_step": next_step}
    if when:
        out["callback_when"] = when[:40]
    if role:
        out["referred_role"] = role
    return out


def score_of(row) -> dict:
    """The stored score (hand-off), else worked out now from what is stored (calls not handed off yet, or scored by
    an older version)."""
    try:
        summ = json.loads(row["summary"] or "{}") or {}
    except (ValueError, TypeError):
        summ = {}
    summ = summ if isinstance(summ, dict) else {}
    s = summ.get("score")
    return s if isinstance(s, dict) and s.get("v") == 2 else score(row, summ)


def _pct(a: int, b: int) -> int | None:
    return round(100 * a / b) if b else None


def funnel(rows) -> dict:
    f = {k: 0 for k, _ in STAGES}
    f.update({"conversations": 0, "dm_next_step": 0, **{o: 0 for o in OUTCOMES}})
    for r in rows:
        s = score_of(r)
        keys = r.keys() if hasattr(r, "keys") else ()
        f["dialled"] += 1
        f["reached"] += bool(s.get("reached"))
        f["conversations"] += bool(s.get("conversation"))
        f["decision_maker"] += bool(s.get("decision_maker"))
        f["next_step"] += bool(s.get("next_step"))
        f["dm_next_step"] += bool(s.get("decision_maker") and s.get("next_step"))
        for stage, (col, _w) in (("added_to_list", RAY_MARKS["list"]), ("first_job", RAY_MARKS["job"])):
            f[stage] += bool(col in keys and r[col])                # Ray's taps only
        for o in s.get("outcomes") or []:
            if o in f:
                f[o] += 1
    f["headline_pct"] = _pct(f["dm_next_step"], f["decision_maker"])
    f["next_step_of_reached_pct"] = _pct(f["next_step"], f["reached"])
    f["reach_pct"] = _pct(f["reached"], f["dialled"])
    return f


def funnel_line(f: dict) -> str:
    """One line, counts only. The headline first (next step agreed among decision-makers reached, against 80%), then
    the stages beside it."""
    pct = f.get("headline_pct")
    head = (f"next step agreed with {pct}% of decision-makers reached ({f['dm_next_step']} of {f['decision_maker']}; "
            f"target {TARGET_PCT}%)" if pct is not None else
            f"next step agreed: - (no decision-maker reached yet; target {TARGET_PCT}%)")
    stages = " → ".join(f"{label} {f[k]}" for k, label in STAGES)
    return f"{head} · {stages}"


def outcomes_line(f: dict) -> str:
    rs = f.get("next_step_of_reached_pct")
    return (" · ".join(f"{LABELS[o]} {f[o]}" for o in OUTCOMES) + f" · conversations {f['conversations']}"
            + (f" · next step among everyone reached {rs}%" if rs is not None else ""))


SCORE_COLS = ("id, test, state, outcome, started_at, answered_by, transcript, summary, email_given, ray_list_at, "
              "ray_job_at")


def rows_between(ctx, since: str | None = None, until: str | None = None, test: bool | None = False) -> list:
    """voice_calls rows (the columns score() reads) started in [since, until); test None = both kinds."""
    from .calls import ensure
    ensure(ctx.db)
    q, args = f"SELECT {SCORE_COLS} FROM voice_calls WHERE 1=1", []
    if since:
        q, args = q + " AND started_at>=?", args + [since]
    if until:
        q, args = q + " AND started_at<?", args + [until]
    if test is not None:
        q, args = q + " AND test=?", args + [1 if test else 0]
    return ctx.db.all(q + " ORDER BY id", tuple(args))


def summary_line(ctx, since: str | None = None, until: str | None = None) -> str:
    """For /calls and the morning digest: real calls; Ray's test calls only when there are no real ones yet."""
    rows = rows_between(ctx, since, until, test=False)
    if rows:
        return funnel_line(funnel(rows))
    rows = rows_between(ctx, since, until, test=True)
    return ("test calls only: " + funnel_line(funnel(rows))) if rows else "no calls"


def funnel_report(ctx, days: int = 14) -> list[str]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    out = [(f"Conversion funnel (real calls, by UTC day, last {days} days; target {TARGET_PCT}% next step agreed "
            "among decision-makers reached; 'on their list' and 'first job' are Ray's taps)")]
    for test in (False, True):
        rows = rows_between(ctx, since, None, test=test)
        if test:
            if rows:
                out.append(f"Test calls (Ray's phone, not counted above): {funnel_line(funnel(rows))}")
            continue
        days_seen: dict[str, list] = {}
        for r in rows:
            days_seen.setdefault(str(r["started_at"] or "?")[:10], []).append(r)
        for d in sorted(days_seen, reverse=True):
            out.append(f"  {d}: {funnel_line(funnel(days_seen[d]))}")
        if rows:
            tot = funnel(rows)
            out += [f"  all {days} days: {funnel_line(tot)}", f"  outcomes: {outcomes_line(tot)}"]
        else:
            out.append("  no real calls yet")
    return out


def erica_line(m: dict) -> str | None:
    """HUMAN-D3: the call next to Ray's benchmark agent Erica (Hexcode), numbers only."""
    from .liveliness import ERICA, FLAT_ST
    bits = []
    if m.get("reply_gap_median_s") is not None:
        bits.append(f"reply gap median {m['reply_gap_median_s']} s, fastest {m.get('reply_gap_fastest_s')} s, max "
                    f"{m.get('reply_gap_max_s')} s, over 3 s: {m.get('gaps_over_3s', 0)} (Erica ~"
                    f"{ERICA['reply_gap_median_s']:g} / {ERICA['reply_gap_fastest_s']:g} / <={ERICA['reply_gap_max_s']:g}"
                    " s / 0)")
    if m.get("pitch_st_median") is not None:
        lo, hi = ERICA["pitch_st"]
        bits.append(f"pitch {m['pitch_st_median']} st in a sentence over {m.get('pitch_sentences', '?')} sentences "
                    f"(Erica {lo}-{hi}; flat under {FLAT_ST:g})")
    if m.get("words_per_s") is not None:
        lo, hi = ERICA["wps"]
        bits.append(f"pace {m['words_per_s']} words/s (Erica {lo:g}-{hi:g})")
    if m.get("pace_wpm") is not None:                    # SARAH-VOICE: counted the way real people's pace was
        from .liveliness import HUMAN_PACE
        lo, hi = HUMAN_PACE["wpm_mid"]
        bits.append(f"{m['pace_wpm']} words a minute, {m.get('pauses_per_100w')} pauses per 100 words (real people "
                    f"{lo}-{hi}, ~{HUMAN_PACE['pauses_per_100w']:g})")
    if m.get("reset_st_median") is not None:             # SARAH-VOICE lesson 7: her tune across a reply's pauses
        bits.append(f"pitch {m['reset_st_median']:+g} st after a pause x{m.get('resets')}"
                    + (f" ({m['join_reset_st_median']:+g} at sentence joins)" if m.get("join_reset_st_median")
                       is not None else "") + (" - one utterance a reply" if m.get("flow_replies") else ""))
    per = m.get("delivery") if isinstance(m.get("delivery"), dict) else {}
    if per:                                              # SARAH-VOICE: per delivery, pitch movement and pace
        bits.append("by delivery: " + ", ".join(f"{k} {v.get('pitch_st')} st {v.get('wpm')} wpm x{v.get('sentences')}"
                                                for k, v in sorted(per.items())))
    if m.get("sentence_gap_ms_median") is not None:
        from .liveliness import HUMAN_PACE
        bits.append(f"{m['sentence_gap_ms_median']} ms between her sentences (real people ~"
                    f"{HUMAN_PACE['stop_pause_ms']})")
    if m.get("ums_per_turn") is not None:
        bits.append(f"ums {m['ums_per_turn']} per turn")
    return ("vs Erica: " + " · ".join(bits)) if bits else None


def last_call_vs_erica(ctx) -> str | None:
    """For /calls: the latest finished call with measured numbers, next to Erica."""
    from .calls import ensure
    ensure(ctx.db)
    for r in ctx.db.all("SELECT id, test, metrics FROM voice_calls WHERE metrics IS NOT NULL AND state='done' "
                        "ORDER BY id DESC LIMIT 5"):
        try:
            line = erica_line(json.loads(r["metrics"] or "{}") or {})
        except (ValueError, TypeError):
            continue
        if line:
            return f"call #{r['id']}{' (test)' if r['test'] else ''} {line}"
    return None


def _result(s: dict, row=None) -> str:
    bits = [LABELS.get(o, o) for o in s.get("outcomes") or []] or [LABELS.get(s.get("main"), s.get("main") or "-")]
    if s.get("callback_when"):
        bits = [b + f" ({s['callback_when']})" if b == LABELS["callback"] else b for b in bits]
    if s.get("referred_role"):
        bits = [b + f" (to the {s['referred_role']})" if b == LABELS["referred"] else b for b in bits]
    if s.get("decision_maker"):
        bits.append("decision-maker reached")
    keys = row.keys() if row is not None and hasattr(row, "keys") else ()
    bits += [f"Ray: {w}" for col, w in RAY_MARKS.values() if col in keys and row[col]]
    return ", ".join(bits)


# ---------------------------------------------------------------- Ray's taps: on their list / first job
def mark_buttons(call_id: int) -> list:
    return [[("📋 On their list", f"vcall_list:{int(call_id)}"), ("🔨 First job", f"vcall_job:{int(call_id)}")]]


def mark(ctx, data: str) -> str:
    """Ray's tap (vcall_list:<id> / vcall_job:<id>): the only way these two stages are ever set."""
    try:
        what, cid = data.split(":", 1)
        col, words = RAY_MARKS[what.split("_", 1)[1]]
        cid = int(cid)
    except (ValueError, KeyError, IndexError):
        return "That button isn't recognised."
    from .calls import ensure
    ensure(ctx.db)
    if not ctx.db.one("SELECT 1 FROM voice_calls WHERE id=?", (cid,)):
        return "That call isn't on record."
    ctx.db.execute(f"UPDATE voice_calls SET {col}=COALESCE({col}, datetime('now')) WHERE id=?", (cid,))
    ctx.db.log_event("voice_ray_mark", None, "voice", {"call": cid, "mark": what})
    return f"Noted: call #{cid} - {words}. It counts in the funnel (/calls, morning digest)."


def report(ctx, n: int = 10) -> str:
    from .calls import ensure
    ensure(ctx.db)
    rows = ctx.db.all(f"SELECT {SCORE_COLS}, ended_at, metrics FROM voice_calls ORDER BY id DESC LIMIT ?", (int(n),))
    if not rows:
        return "AI call quality: no calls yet"
    out = funnel_report(ctx) + ["", f"AI call quality (last {len(rows)} calls; numbers only)"]
    for r in rows:
        try:
            m = json.loads(r["metrics"] or "{}") or {}
        except ValueError:
            m = {}
        head = (f"#{r['id']} {'test' if r['test'] else 'real'} {r['started_at']} -> {r['ended_at'] or '-'} "
                f"{r['state']}/{r['outcome'] or '-'}")
        out.append(head)
        out.append(f"   result: {_result(score_of(r), r)}")
        try:
            erica = erica_line(json.loads(r["metrics"] or "{}") or {})
        except (ValueError, TypeError):
            erica = None
        if erica:
            out.append(f"   {erica}")
        for key, label in FIELDS:
            if m.get(key) not in (None, "", []):
                out.append(f"   {label}: {m[key]}")
        for p in m.get("problems") or []:
            out.append(f"   PROBLEM: {p}")
        if not m.get("problems") and "connect_to_media_ms" in m:
            out.append("   no problems measured")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--n", type=int, default=10)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report(build_context(), max(1, min(50, a.n))))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
