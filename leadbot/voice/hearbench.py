"""HEARING-10 17 Dec (Ray 16:44 UK: "Hearing needs to be 10/10 so improve that"): a fixed hearing benchmark, so 10/10 is
a number and every change to how Sarah hears is measured before it is kept.

  `python -m leadbot.voice.hearbench --report [--run] [--set quick|hosted|local|full] [--wait N]`
  (the leadbot container) --run asks the voice-agent to run the bench in the background; --report prints the last
  result (and the progress of a run). It never dials, never touches a call, and stops while a real call is on.

What it plays: LINES - ~60 caller lines a block-management office really says (trade words, firm names incl. Urang /
Reactik / GPPM, email addresses said and spelled, postcodes and numbers, short answers), each in one of the robot's
British accents and moods (robot_voices: Piper / VCTK), through exactly the robot -> Sarah path of a call: 8 kHz, the
caller's room (clean / traffic or office babble behind them), G.711 a-law encode + decode, up to 16 kHz.

What hears it (OPTIONS): ElevenLabs Scribe v2 Realtime as live (keyterms, manual commit), Scribe v3 Live, the same with
the per-turn context keyterms, Scribe batch (v2 / v3), Deepgram Nova-3 only with its key, the local whisper (base.en /
small.en, with the vocabulary prompt; also with a high-pass and a light denoise in front). Derived rows: every option
after the vocabulary fixes (hearing.fix_words, with what Sarah asked), and the two-pass final words (realtime, then the
batch answer for a segment with a name / email / number if it comes within the budget).

What it reports, per option and condition: word error rate (email lines left out - they are scored as addresses),
entity accuracy (firm names, email addresses through the call's own parser, postcodes, numbers, short answers), and
the time from the end of the audio to the final words (median / p90). Hosted spend: seconds of audio x price.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("leadbot.voice.hearbench")

KV_REQUEST = "voice.hearbench.request"
KV_STATUS = "voice.hearbench.status"
KV_RESULT = "voice.hearbench.result"

# ---------------------------------------------------------------- the lines (synthetic - no real person or number)
# ctx: what Sarah had just asked ('firm' = who / which company, 'email' = the address, 'yesno', 'open')
LINES: list[dict] = [
    # trade words
    {"id": "t01", "cat": "trade", "ctx": "open", "text": "We've got an approved contractors list, you'd need to send your insurance and RAMS."},
    {"id": "t02", "cat": "trade", "ctx": "open", "text": "Is that for the block management side or the lettings side?"},
    {"id": "t03", "cat": "trade", "ctx": "open", "text": "Our managing agent handles all the repairs and maintenance."},
    {"id": "t04", "cat": "trade", "ctx": "open", "text": "We're an RMC, so the directors decide on contractors."},
    {"id": "t05", "cat": "trade", "ctx": "open", "text": "It's an RTM company, all leasehold flats."},
    {"id": "t06", "cat": "trade", "ctx": "open", "text": "Do you do EICRs and fire door inspections?"},
    {"id": "t07", "cat": "trade", "ctx": "open", "text": "We've had damp and mould complaints from the leaseholders."},
    {"id": "t08", "cat": "trade", "ctx": "open", "text": "Are you CHAS or SafeContractor accredited?"},
    {"id": "t09", "cat": "trade", "ctx": "open", "text": "There's asbestos in the basement, so we need a survey first."},
    {"id": "t10", "cat": "trade", "ctx": "open", "text": "The section 20 consultation is still running on that one."},
    {"id": "t11", "cat": "trade", "ctx": "open", "text": "We use Constructionline for our supply chain."},
    {"id": "t12", "cat": "trade", "ctx": "open", "text": "The service charge budget is already set for this year."},
    # firm names
    {"id": "c01", "cat": "firm", "ctx": "firm", "text": "We mostly use Urang for that.", "ents": {"firm": ["Urang"]}},
    {"id": "c02", "cat": "firm", "ctx": "firm", "text": "It's Reactik who do our maintenance.", "ents": {"firm": ["Reactik"]}},
    {"id": "c03", "cat": "firm", "ctx": "firm", "text": "GPPM look after a few of our blocks.", "ents": {"firm": ["GPPM"]}},
    {"id": "c04", "cat": "firm", "ctx": "firm", "text": "We've got XL Property doing the repairs at the moment.", "ents": {"firm": ["XL Property"]}},
    {"id": "c05", "cat": "firm", "ctx": "open", "text": "Mayfords manage that building now.", "ents": {"firm": ["Mayfords"]}},
    {"id": "c06", "cat": "firm", "ctx": "open", "text": "Northwood sent someone round last week.", "ents": {"firm": ["Northwood"]}},
    {"id": "c07", "cat": "firm", "ctx": "firm", "text": "Fuller Gilbert are our managing agents.", "ents": {"firm": ["Fuller Gilbert"]}},
    {"id": "c08", "cat": "firm", "ctx": "firm", "text": "We use Rightio for the emergencies.", "ents": {"firm": ["Rightio"]}},
    {"id": "c09", "cat": "firm", "ctx": "open", "text": "Serviceteam do the cleaning for us.", "ents": {"firm": ["Serviceteam"]}},
    {"id": "c10", "cat": "firm", "ctx": "firm", "text": "Rendall and Rittner manage most of the estate.", "ents": {"firm": ["Rendall & Rittner"]}},
    {"id": "c11", "cat": "firm", "ctx": "open", "text": "HML Group took over the block last year.", "ents": {"firm": ["HML Group"]}},
    {"id": "c12", "cat": "firm", "ctx": "firm", "text": "We work with FirstPort on the bigger blocks.", "ents": {"firm": ["FirstPort"]}},
    {"id": "c13", "cat": "firm", "ctx": "firm", "text": "Urang.", "ents": {"firm": ["Urang"]}},
    {"id": "c14", "cat": "firm", "ctx": "firm", "text": "Reactik, mostly.", "ents": {"firm": ["Reactik"]}},
    {"id": "c15", "cat": "firm", "ctx": "open", "text": "Is this ConstFix? I think we spoke before.", "ents": {"firm": ["ConstFix"]}},
    # email addresses - said and spelled ('say' = how the caller says it; the address is what must come out)
    {"id": "e01", "cat": "email", "ctx": "email", "text": "Send it to contractors at oakblock dot co dot uk.",
     "ents": {"email": "contractors@oakblock.co.uk"}},
    {"id": "e02", "cat": "email", "ctx": "email", "text": "It's maintenance at greenway property dot com.",
     "ents": {"email": "maintenance@greenwayproperty.com"}},
    {"id": "e03", "cat": "email", "ctx": "email", "text": "The email is B, L, O, C, K, S at hallmark dot co dot uk.",
     "ents": {"email": "blocks@hallmark.co.uk"}},
    {"id": "e04", "cat": "email", "ctx": "email", "text": "Info at K, L, M lettings dot com.",
     "ents": {"email": "info@klmlettings.com"}},
    {"id": "e05", "cat": "email", "ctx": "email", "text": "It's repairs at hotel, alpha, lima, echo dot co dot uk.",
     "ents": {"email": "repairs@hale.co.uk"}},
    {"id": "e06", "cat": "email", "ctx": "email", "text": "Works dot orders at maple court dot org dot uk.",
     "ents": {"email": "works.orders@maplecourt.org.uk"}},
    {"id": "e07", "cat": "email", "ctx": "email", "text": "Contractors underscore london at abc estates dot co dot uk.",
     "ents": {"email": "contractors_london@abcestates.co.uk"}},
    {"id": "e08", "cat": "email", "ctx": "email", "text": "Maintenance hyphen team at riverside homes dot com.",
     "ents": {"email": "maintenance-team@riversidehomes.com"}},
    {"id": "e09", "cat": "email", "ctx": "email", "text": "Facilities at the pembroke group dot co dot uk, all one word.",
     "ents": {"email": "facilities@thepembrokegroup.co.uk"}},
    {"id": "e10", "cat": "email", "ctx": "email", "text": "It's admin, A, D, M, I, N, at westgate dot london.",
     "ents": {"email": "admin@westgate.london"}},
    # postcodes and numbers
    {"id": "n01", "cat": "number", "ctx": "open", "text": "The block is at SE1 7PB.", "ents": {"postcode": "SE1 7PB"}},
    {"id": "n02", "cat": "number", "ctx": "open", "text": "It's postcode N7 9DP, flat 12.", "ents": {"postcode": "N7 9DP", "number": ["12"]}},
    {"id": "n03", "cat": "number", "ctx": "open", "text": "We've got 48 units across three buildings.", "ents": {"number": ["48", "3"]}},
    {"id": "n04", "cat": "number", "ctx": "open", "text": "About 120 flats in total.", "ents": {"number": ["120"]}},
    {"id": "n05", "cat": "number", "ctx": "open", "text": "The postcode is E14 5AB.", "ents": {"postcode": "E14 5AB"}},
    {"id": "n06", "cat": "number", "ctx": "open", "text": "We manage 15 blocks in Croydon.", "ents": {"number": ["15"]}},
    {"id": "n07", "cat": "number", "ctx": "open", "text": "W1D 4FA, that's the office.", "ents": {"postcode": "W1D 4FA"}},
    {"id": "n08", "cat": "number", "ctx": "open", "text": "Unit 7, postcode NW10 6RE.", "ents": {"postcode": "NW10 6RE", "number": ["7"]}},
    {"id": "n09", "cat": "number", "ctx": "open", "text": "There are 6 floors and 2 lifts.", "ents": {"number": ["6", "2"]}},
    {"id": "n10", "cat": "number", "ctx": "open", "text": "Flat 34, Harbour House, CR0 2AB.", "ents": {"postcode": "CR0 2AB", "number": ["34"]}},
    # short answers
    {"id": "s01", "cat": "short", "ctx": "yesno", "text": "Yes.", "ents": {"short": "yes"}},
    {"id": "s02", "cat": "short", "ctx": "yesno", "text": "No.", "ents": {"short": "no"}},
    {"id": "s03", "cat": "short", "ctx": "yesno", "text": "Go on.", "ents": {"short": "go on"}},
    {"id": "s04", "cat": "short", "ctx": "yesno", "text": "Yeah, go on then.", "ents": {"short": "yeah go on then"}},
    {"id": "s05", "cat": "short", "ctx": "yesno", "text": "No thanks.", "ents": {"short": "no thanks"}},
    {"id": "s06", "cat": "short", "ctx": "yesno", "text": "Not interested.", "ents": {"short": "not interested"}},
    {"id": "s07", "cat": "short", "ctx": "open", "text": "Sorry?", "ents": {"short": "sorry"}},
    {"id": "s08", "cat": "short", "ctx": "open", "text": "Who is this?", "ents": {"short": "who is this"}},
    {"id": "s09", "cat": "short", "ctx": "yesno", "text": "Okay.", "ents": {"short": "okay"}},
    {"id": "s10", "cat": "short", "ctx": "open", "text": "Hang on a sec.", "ents": {"short": "hang on a sec"}},
    # longer, open answers
    {"id": "o01", "cat": "open", "ctx": "open", "text": "We already have someone for that, but send me an email and I'll have a look."},
    {"id": "o02", "cat": "open", "ctx": "open", "text": "I'm not the right person, you'd need to speak to the property manager."},
    {"id": "o03", "cat": "open", "ctx": "open", "text": "Can you call back after Christmas? Everyone's off this week."},
    {"id": "o04", "cat": "open", "ctx": "open", "text": "Are you a real person or a robot?"},
    {"id": "o05", "cat": "open", "ctx": "open", "text": "We're quite happy with who we've got at the moment, thanks."},
    {"id": "o06", "cat": "open", "ctx": "open", "text": "What sort of jobs do you actually do?"},
]
# the robot's voices for the bench: British regional + common London accents, a few moods (fixed per line)
VOICES = ("london_m", "northern_m", "scottish_f", "indian_f", "welsh_f", "belfast_m", "essex_m", "southern_f",
          "birmingham_m", "dublin_m", "yorkshire_f", "english_f")
MOODS = ("neutral", "rushed", "neutral", "tired", "hesitant", "neutral", "annoyed", "cheerful")
CONDITIONS = ("clean", "noise")                          # noise: traffic behind even lines, office babble behind odd
PRICE_USD_H = {"rt_v2": 0.22, "rt_v3": 0.22, "rt_v2_ctx": 0.22, "rt_v2_fb": 0.22, "batch_v2": 0.20, "batch_v3": 0.20,
               "deepgram": 0.0077 * 60}
KEYTERM_USD_H = 0.05                                     # ElevenLabs: keyterm prompting, per hour of audio
OPTION_SETS = {
    "quick": ("whisper_base", "rt_v2", "rt_v2_fb", "batch_v2"),     # HEARING-11: + background filter
    "local": ("whisper_base", "whisper_small", "whisper_base_hp", "whisper_base_dn"),
    "hosted": ("rt_v2", "rt_v3", "rt_v2_ctx", "rt_v2_fb", "batch_v2", "batch_v3", "deepgram"),
    "full": ("whisper_base", "whisper_small", "whisper_base_hp", "whisper_base_dn", "rt_v2", "rt_v3", "rt_v2_ctx",
             "rt_v2_fb", "batch_v2", "batch_v3", "deepgram"),
}
TWO_PASS_BUDGETS_MS = (400, 800, 1500)
MAX_HOSTED_AUDIO_S = 3000                                # a run never sends more than 50 min of audio (~$0.22)


# ---------------------------------------------------------------- scoring (pure Python: testable anywhere)
_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_WORD_NUM = {w: i for i, w in enumerate(_ONES)} | {w: 10 * i for i, w in enumerate(_TENS) if w}


def num_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if not rest else " and " + num_words(rest))
    return " ".join(_ONES[int(d)] for d in str(n))


def words_to_digits(text: str) -> str:
    """'forty eight' -> '48', 'a hundred and twenty' -> '120' (numbers under 1,000; for entity checks)."""
    toks = re.findall(r"[a-z0-9]+|[^a-z0-9\s]", str(text or "").lower())
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t in _WORD_NUM or (t in ("a", "one") and i + 1 < len(toks) and toks[i + 1] == "hundred"):
            val, j = 0, i
            if toks[j] in ("a",) or (toks[j] in _WORD_NUM and j + 1 < len(toks) and toks[j + 1] == "hundred"):
                val = (1 if toks[j] == "a" else _WORD_NUM[toks[j]]) * 100
                j += 2
                if j < len(toks) and toks[j] == "and":
                    j += 1
            if j < len(toks) and toks[j] in _WORD_NUM:
                v = _WORD_NUM[toks[j]]
                j += 1
                if v >= 20 and v % 10 == 0 and j < len(toks) and toks[j] in _WORD_NUM and _WORD_NUM[toks[j]] < 10:
                    v += _WORD_NUM[toks[j]]
                    j += 1
                val += v
            if j == i:
                out.append(t)
                i += 1
                continue
            out.append(str(val))
            i = j
            continue
        out.append(t)
        i += 1
    return " ".join(out)


def norm_words(text: str) -> list[str]:
    """Words for the error rate: lower case, '&' = 'and', punctuation gone, digits said as words, letters next to
    digits split ('SE1' = 's e one'), a dotted / at address said the way it is spoken."""
    t = str(text or "").lower().replace("&", " and ").replace("’", "'")
    t = re.sub(r"(\S+)@(\S+)", lambda m: m.group(1) + " at " + m.group(2).replace(".", " dot "), t)
    t = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", t)
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    out = []
    for w in t.split():
        w = w.strip("'")
        if not w:
            continue
        if re.fullmatch(r"\d+", w):
            out += num_words(int(w)).split()
        elif re.search(r"\d", w):                        # se1, 7pb, nw10: said letter by letter / digit by digit
            for part in re.findall(r"[a-z]+|\d+", w):
                out += list(part) if part.isalpha() else num_words(int(part)).split()
        else:
            out.append(w)
    return out


def edit_distance(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> tuple[int, int]:
    """(word errors, reference words)."""
    r, h = norm_words(ref), norm_words(hyp)
    return edit_distance(r, h), max(1, len(r))


def _compact(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def entity_hits(line: dict, hyp: str, email_parser=None) -> dict:
    """{kind: (hits, total)} for the line's entities in the words heard."""
    ents = line.get("ents") or {}
    out: dict = {}
    if "firm" in ents:
        h = " " + " ".join(norm_words(hyp)) + " "
        names = ents["firm"]
        out["firm"] = (sum(1 for n in names if " " + " ".join(norm_words(n)) + " " in h), len(names))
    if "email" in ents:
        if email_parser is None:
            from .script import email_in as email_parser
        got = email_parser(hyp) or ""
        out["email"] = (int(got.lower() == ents["email"].lower()), 1)
    if "postcode" in ents:
        out["postcode"] = (int(_compact(ents["postcode"]) in _compact(_spoken_digits(hyp))), 1)
    if "number" in ents:
        digits = " " + words_to_digits(hyp) + " "
        nums = ents["number"]
        out["number"] = (sum(1 for n in nums if re.search(rf"(?<![0-9]){n}(?![0-9])", digits)), len(nums))
    if "short" in ents:
        filler = {"um", "uh", "er", "erm", "ah", "oh"}
        got = " ".join(w for w in norm_words(hyp) if w not in filler)
        out["short"] = (int(got == " ".join(norm_words(ents["short"]))), 1)
    return out


def _spoken_digits(text: str) -> str:
    """'S E one seven P B' -> 'SE17PB' for the postcode check (digits said as words)."""
    toks = str(text or "").split()
    return " ".join(str(_WORD_NUM[t.lower().strip(",.")]) if t.lower().strip(",.") in _WORD_NUM and
                    _WORD_NUM[t.lower().strip(",.")] < 10 else t for t in toks)


def summarise(rows: list[dict]) -> dict:
    """rows: {option, cond, id, cat, hyp, ms, ref, ents...} -> per (option, cond) and per option: WER (email lines
    left out), entity accuracy by kind, latency median / p90."""
    by: dict = {}
    for r in rows:
        for key in ((r["option"], r["cond"]), (r["option"], "all")):
            s = by.setdefault(key, {"err": 0, "n": 0, "ents": {}, "ms": [], "lines": 0, "empty": 0, "tail": 0,
                                    "lost": 0})
            s["lines"] += 1
            s["empty"] += int(not str(r.get("hyp") or "").strip())
            if r["cat"] != "email":
                e, n = wer(r["ref"], r.get("hyp") or "")
                s["err"] += e
                s["n"] += n
                t, lo = tail_and_lost(r["ref"], r.get("hyp") or "")     # SARAH-HEARING 3/: room tails, lost words
                s["tail"] += t
                s["lost"] += lo
            for k, (h, t) in (r.get("hits") or {}).items():
                a = s["ents"].setdefault(k, [0, 0])
                a[0] += h
                a[1] += t
            if r.get("ms") is not None:
                s["ms"].append(r["ms"])
    out = {}
    for (opt, cond), s in by.items():
        ms = sorted(s["ms"])
        ents = {k: round(h / t, 3) if t else None for k, (h, t) in s["ents"].items()}
        tot = [h for h, _ in s["ents"].values()], [t for _, t in s["ents"].values()]
        out.setdefault(opt, {})[cond] = {
            "wer": round(s["err"] / s["n"], 3) if s["n"] else None, "ents": ents,
            "entity_acc": round(sum(tot[0]) / sum(tot[1]), 3) if sum(tot[1]) else None,
            "ms_median": ms[len(ms) // 2] if ms else None, "ms_p90": ms[min(len(ms) - 1, int(len(ms) * 0.9))] if ms else None,
            "lines": s["lines"], "empty": s["empty"], "tail_words": s["tail"], "lost_words": s["lost"]}
    return out


def tail_and_lost(ref: str, hyp: str) -> tuple[int, int]:
    """SARAH-HEARING 3/: (words heard after the caller's line was over - the room's words added to the end, 'No,
    thanks. Bye.' - and the caller's own words lost), from the best word alignment. Email lines are left out by the
    caller (the parser scores those)."""
    r, h = norm_words(ref), norm_words(hyp)
    n, m = len(r), len(h)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (r[i - 1] != h[j - 1]))
    i, j, tail, lost, ended = n, m, 0, 0, True
    while i or j:
        if j and d[i][j] == d[i][j - 1] + 1 and (not i or d[i][j] != d[i - 1][j - 1] + (r[i - 1] != h[j - 1])):
            tail += ended                                # an inserted word; at the very end of the line: a tail
            j -= 1
        elif i and (not j or d[i][j] == d[i - 1][j] + 1) and \
                (not j or d[i][j] != d[i - 1][j - 1] + (r[i - 1] != h[j - 1])):
            lost += 1
            i -= 1
        else:
            ended = False
            i, j = i - 1, j - 1
    return tail, lost


def score_rows(raw: list[dict], email_parser=None, fix=True) -> list[dict]:
    """Each heard line scored; with fix=True also a '<option>+fix' row (hearing.fix_words with what Sarah asked)."""
    from . import hearing
    by_id = {ln["id"]: ln for ln in LINES}
    out = []
    for r in raw:
        ln = by_id.get(r["id"])
        if ln is None:
            continue
        base = {**r, "cat": ln["cat"], "ref": ln["text"]}
        out.append({**base, "hits": entity_hits(ln, r.get("hyp") or "", email_parser)})
        if fix and not r["option"].endswith("+fix"):
            fixed, _ = hearing.fix_words(r.get("hyp") or "", expect_firm=ln["ctx"] == "firm")
            out.append({**base, "option": r["option"] + "+fix", "hyp": fixed,
                        "hits": entity_hits(ln, fixed, email_parser)})
    return out


def needs_second_pass(text: str, ctx: str | None = None) -> bool:
    from .hearing import needs_second_pass as n
    return n(text, ctx)


def two_pass_rows(raw: list[dict], first: str, second: str, budget_ms: int, every: bool = False) -> list[dict]:
    """The two-pass final words, from the measured runs: `first` (realtime) at its time; when the segment needs it
    (every=True: any segment) and `second` (batch, started at the same moment) answered within budget_ms, its words
    instead."""
    by = {(r["option"], r["cond"], r["id"]): r for r in raw}
    ctx = {ln["id"]: ln["ctx"] for ln in LINES}
    out = []
    for (opt, cond, lid), r in by.items():
        if opt != first:
            continue
        s = by.get((second, cond, lid))
        row = {**r, "option": f"two_pass{'_all' if every else ''}_{second}@{budget_ms}"}
        if s is not None and (every or needs_second_pass(r.get("hyp") or "", ctx.get(lid))) and s.get("ms") is not None \
                and s["ms"] <= budget_ms and (s.get("hyp") or "").strip():
            row["hyp"] = s["hyp"]
            row["ms"] = max(r.get("ms") or 0, s["ms"])
            row["second"] = True
        out.append(row)
    return out


# ---------------------------------------------------------------- the report (leadbot container: no numpy here)
def table(result: dict) -> list[str]:
    s = result.get("summary") or {}
    lines = []
    conds = result.get("conditions") or list(CONDITIONS)
    head = f"{'option':<32}" + "".join(f"{c + ' WER':>11}{c + ' ents':>11}" for c in conds) + \
        f"{'all WER':>9}{'all ents':>9}{'ms med':>8}{'ms p90':>8}"
    lines.append(head)
    order = sorted(s, key=lambda o: ((s[o].get("all") or {}).get("wer") or 9, o))
    for opt in order:
        row = f"{opt:<32}"
        for c in conds:
            x = s[opt].get(c) or {}
            row += f"{_pct(x.get('wer')):>11}{_pct(x.get('entity_acc')):>11}"
        a = s[opt].get("all") or {}
        row += f"{_pct(a.get('wer')):>9}{_pct(a.get('entity_acc')):>9}{_ms(a.get('ms_median')):>8}{_ms(a.get('ms_p90')):>8}"
        lines.append(row)
    lines.append("")                                     # SARAH-HEARING 3/: what a background filter must cut / keep
    lines.append("words added after the caller's line (room tails) / caller words lost, per condition:")
    for opt in order:
        lines.append(f"{opt:<32}" + "".join(
            f"{c:>7} {(s[opt].get(c) or {}).get('tail_words', '-')!s:>3} / {(s[opt].get(c) or {}).get('lost_words', '-')!s:<4}"
            for c in conds))
    lines.append("")
    lines.append("entity accuracy by kind (all conditions):")
    kinds = ("firm", "email", "postcode", "number", "short")
    lines.append(f"{'option':<32}" + "".join(f"{k:>10}" for k in kinds))
    for opt in order:
        e = (s[opt].get("all") or {}).get("ents") or {}
        lines.append(f"{opt:<32}" + "".join(f"{_pct(e.get(k)):>10}" for k in kinds))
    return lines


def _pct(v) -> str:
    return "-" if v is None else f"{100 * v:.1f}%"


def _ms(v) -> str:
    return "-" if v is None else str(int(v))


def report(ctx, show_worst: int = 12, cat: str | None = None) -> str:
    db = ctx.db
    out = ["HEARING BENCH (HEARING-10): fixed caller lines, robot voices, G.711 a-law; numbers only"]
    st = db.kv_get(KV_STATUS)
    if st:
        out.append(f"status: {st}")
    raw = db.kv_get(KV_RESULT)
    if not raw:
        out.append("no result yet - run it with --run")
        return "\n".join(out)
    try:
        res = json.loads(raw)
    except ValueError:
        return "\n".join(out + ["the stored result is unreadable"])
    out.append(f"run {res.get('finished_at')} ({res.get('took_s')} s): {res.get('lines')} lines x "
               f"{len(res.get('conditions') or [])} conditions; options {', '.join(res.get('options') or [])}")
    if res.get("skipped"):
        out.append("skipped: " + "; ".join(f"{k} ({v})" for k, v in res["skipped"].items()))
    spend = res.get("spend") or {}
    if spend:
        out.append("hosted audio and spend: " + "; ".join(f"{k} {v['audio_s']:.0f} s ${v['usd']:.3f}"
                                                          for k, v in spend.items()) +
                   f" - total ${sum(v['usd'] for v in spend.values()):.3f}")
    out.append("")
    out += table(res)
    if cat:
        out.append("")
        return "\n".join(out + detail(ctx, cat))
    worst = res.get("worst") or {}
    for opt, items in list(worst.items())[:4]:
        out.append("")
        out.append(f"worst lines for {opt}:")
        for it in items[:show_worst]:
            out.append(f"  {it['id']} [{it['cond']}] said: {it['ref']} | heard: {it['hyp']}")
    return "\n".join(out)


def request_run(ctx, opts: list[str], conditions: list[str], lines: int | None = None) -> str:
    req = {"options": opts, "conditions": conditions, "lines": lines, "at": time.time()}
    ctx.db.kv_set(KV_REQUEST, json.dumps(req))
    ctx.db.kv_set(KV_STATUS, f"requested {time.strftime('%H:%M:%S')}: {', '.join(opts)}")
    return "queued: the voice-agent starts it within a few seconds (never during a real call)"


# ---------------------------------------------------------------- the run (voice-agent: numpy, Piper, whisper, keys)
_RUN: dict = {"thread": None}


def poll(ctx, start=None) -> bool:
    """The voice-agent's dialler loop, every few seconds: a requested bench starts in a background thread (one at a
    time, never while a real call is on). True = started."""
    t = _RUN.get("thread")
    if t is not None and t.is_alive():
        return False
    try:
        raw = ctx.db.kv_get(KV_REQUEST)
    except Exception:                                    # noqa: BLE001
        return False
    if not raw:
        return False
    if _live_call(ctx):
        return False
    ctx.db.kv_set(KV_REQUEST, "")
    try:
        req = json.loads(raw)
    except ValueError:
        return False

    def go():
        try:
            run(ctx, req)
        except Exception as e:                           # noqa: BLE001 - never stops the agent
            log.warning("hearing bench failed: %s", type(e).__name__)
            _status(ctx, f"failed: {type(e).__name__}: {str(e)[:120]}")
    if start is not None:
        start(go)
        return True
    th = threading.Thread(target=go, name="hearbench", daemon=True)
    _RUN["thread"] = th
    th.start()
    return True


def running() -> bool:
    t = _RUN.get("thread")
    return bool(t is not None and t.is_alive())


def _live_call(ctx) -> bool:
    try:
        return bool(ctx.db.scalar("SELECT COUNT(*) FROM voice_calls WHERE state IN ('dialing','in_call')", (), 0))
    except Exception:                                    # noqa: BLE001
        return False


def _status(ctx, text: str) -> None:
    try:
        ctx.db.kv_set(KV_STATUS, f"{time.strftime('%H:%M:%S')} {text}")
    except Exception:                                    # noqa: BLE001
        pass


def render(line: dict, cond: str, idx: int):
    """One line as Sarah's side of a robot call hears it: the robot voice at 8 kHz (accent + mood fixed per line),
    the room behind them, G.711 a-law, then 16 kHz int16."""
    import numpy as np

    from . import robot, robot_voices as rv
    voice = rv.MoodVoice(VOICES[idx % len(VOICES)], MOODS[idx % len(MOODS)], seed=1000 + idx)
    x = voice.synth(line["text"]).astype(np.float64)
    act = x[np.abs(x) > 300]
    level = float(np.sqrt(np.mean(act * act))) if act.size else 1.0
    x = x * (32768 * 10 ** (-22 / 20.0) / max(level, 1.0))           # the caller at about -22 dBFS
    pad = np.zeros(int(rv.RATE * 0.3))
    x = np.concatenate([pad, x, pad])
    if cond == "noise":
        kind = "traffic" if idx % 2 == 0 else "babble"
        bg = rv.Background(kind, db=-12.0, seed=2000 + idx)
        if kind == "babble":
            bg.prepare([rv.MoodVoice(k, "neutral", seed=3000 + i) for i, k in enumerate(("london_m", "english_f",
                                                                                       "northern_m", "welsh_f"))])
        x = x + bg.frame(len(x))
    pcm8 = np.clip(np.round(x), -32768, 32767).astype(np.int16)
    line8 = robot.g711_decode(robot.g711_encode(pcm8, "alaw"), "alaw")
    return robot.resample(line8, 8000, 16000)


CLIP_VERSION = "1"                                       # bump when LINES / VOICES / MOODS / render change


def _cached(line: dict, cond: str, idx: int, render_fn):
    """A rendered clip from the voice cache (the same audio every run: the bench compares like with like)."""
    import os

    import numpy as np
    if render_fn is not render:
        return render_fn(line, cond, idx)
    folder = Path(os.environ.get("XDG_CACHE_HOME") or "/data/voice-cache") / "hearbench" / f"clips-v{CLIP_VERSION}"
    f = folder / f"{line['id']}-{cond}.npy"
    try:
        return np.load(f)
    except (OSError, ValueError):
        pass
    x = render(line, cond, idx)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        np.save(f, x)
    except OSError:
        pass
    return x


def highpass(x, rate: int = 16000, hz: float = 120.0):
    """A gentle 2nd-order high-pass (rumble / hum under the voice)."""
    import numpy as np

    from .phoneaudio import rbj
    b0, b1, b2, a1, a2 = rbj("hp", hz, rate)
    y = np.zeros(len(x))
    x1 = x2 = y1 = y2 = 0.0
    xs = np.asarray(x, dtype=np.float64)
    for i in range(len(xs)):
        v = xs[i]
        o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, o
        y[i] = o
    return np.clip(np.round(y), -32768, 32767).astype(np.int16)


def denoise(x, rate: int = 16000, frame: int = 512, reduce_db: float = 10.0):
    """A light spectral gate: the quietest 20% of frames set the noise floor per frequency; bins near it are turned
    down by reduce_db (never to zero - no musical noise)."""
    import numpy as np
    xs = np.asarray(x, dtype=np.float64)
    if len(xs) < frame * 4:
        return np.asarray(x, dtype=np.int16)
    hop = frame // 2
    win = np.hanning(frame)
    n = 1 + (len(xs) - frame) // hop
    spec = np.stack([np.fft.rfft(xs[i * hop:i * hop + frame] * win) for i in range(n)])
    mag = np.abs(spec)
    energy = mag.sum(axis=1)
    quiet = mag[energy <= np.percentile(energy, 20)]
    floor = quiet.mean(axis=0) if len(quiet) else mag.min(axis=0)
    g_min = 10 ** (-reduce_db / 20.0)
    gain = np.clip((mag - 1.5 * floor) / np.maximum(mag, 1e-9), g_min, 1.0)
    out = np.zeros(len(xs))
    norm = np.zeros(len(xs))
    for i in range(n):
        seg = np.fft.irfft(spec[i] * gain[i], n=frame) * win
        out[i * hop:i * hop + frame] += seg
        norm[i * hop:i * hop + frame] += win * win
    out = out / np.maximum(norm, 1e-6)
    tail = n * hop + hop
    out[tail:] = xs[tail:]
    return np.clip(np.round(out), -32768, 32767).astype(np.int16)


def _wav(pcm16k) -> bytes:
    import io
    import wave
    import numpy as np
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.asarray(pcm16k, dtype=np.int16).tobytes())
    return b.getvalue()


def hear_whisper(name: str, audio, prompt: str) -> tuple[str, int]:
    import numpy as np

    from . import agent
    m = agent.shared_whisper(name)
    bare = getattr(m, "_m", m)
    fw = agent._FastWhisper(bare, 1, prompt)
    t = time.monotonic()
    segs, _ = fw.transcribe(np.asarray(audio, dtype=np.float32) / 32768.0, language="en")
    text = " ".join(s.text.strip() for s in segs if s.no_speech_prob < agent.NO_SPEECH_MAX and s.text.strip())
    return text.strip(), round((time.monotonic() - t) * 1000)


def hear_batch(model: str, audio, key: str, terms: list[str], http=None) -> tuple[str, int]:
    import httpx
    t = time.monotonic()
    data = {"model_id": model, "language_code": "en", "tag_audio_events": "false", "timestamps_granularity": "none"}
    files = [("file", ("line.wav", _wav(audio), "audio/wav"))] + [("keyterms", (None, k)) for k in terms[:100]]
    r = (http or httpx).post("https://api.elevenlabs.io/v1/speech-to-text", headers={"xi-api-key": key}, data=data,
                             files=files, timeout=30)
    ms = round((time.monotonic() - t) * 1000)
    if r.status_code >= 400:
        raise RuntimeError(f"batch {model} HTTP {r.status_code}")
    return str((r.json() or {}).get("text") or "").strip(), ms


def hear_deepgram(audio, key: str, terms: list[str], http=None) -> tuple[str, int]:
    import httpx
    from urllib.parse import urlencode
    q = urlencode([("model", "nova-3"), ("language", "en-GB"), ("smart_format", "true")] +
                  [("keyterm", k) for k in terms[:50]])
    t = time.monotonic()
    r = (http or httpx).post(f"https://api.deepgram.com/v1/listen?{q}", headers={"Authorization": f"Token {key}",
                             "Content-Type": "audio/wav"}, content=_wav(audio), timeout=30)
    ms = round((time.monotonic() - t) * 1000)
    if r.status_code >= 400:
        raise RuntimeError(f"deepgram HTTP {r.status_code}")
    alts = (((r.json() or {}).get("results") or {}).get("channels") or [{}])[0].get("alternatives") or [{}]
    return str(alts[0].get("transcript") or "").strip(), ms


def context_terms(base: list[str], ctx: str | None) -> list[str]:
    from .hearing import context_terms as c
    return c(base, ctx)


def hear_realtime(model: str, clips: list, key: str, terms: list[str], ctxs: list | None = None,
                  pace: float = 2.0, filter_bg: bool = False) -> list[tuple[str, int | None]]:
    """One realtime session for all clips (like a call): each clip streamed in 100 ms chunks (pace x real time), then
    committed; the time from the commit to the committed words. ctxs: update_keyterms before each clip."""
    import asyncio
    import base64

    from urllib.parse import urlencode

    from .hearing import SCRIBE_LISTEN, _ws_connect
    q = urlencode({"model_id": model, "audio_format": "pcm_16000", "commit_strategy": "manual",
                   "language_code": "en", **({"keyterms": terms} if terms else {}),
                   **({"filter_background_audio": "true"} if filter_bg else {})}, doseq=True)

    async def go():
        out = []
        async with _ws_connect(f"{SCRIBE_LISTEN}?{q}", {"xi-api-key": key}, 10) as ws:
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if got.get("message_type") == "session_started":
                    break
                if got.get("error"):
                    raise RuntimeError(str(got.get("message_type")))
            for i, pcm in enumerate(clips):
                if ctxs is not None:
                    await ws.send(json.dumps({"message_type": "update_keyterms",
                                              "keyterms": context_terms(terms, ctxs[i])}))
                b = pcm.tobytes()
                step = 3200                              # 100 ms of 16 kHz 16-bit
                for j in range(0, len(b), step):
                    await ws.send(json.dumps({"message_type": "input_audio_chunk", "commit": False,
                                              "sample_rate": 16000,
                                              "audio_base_64": base64.b64encode(b[j:j + step]).decode()}))
                    await asyncio.sleep(0.1 / pace)
                t = time.monotonic()
                await ws.send(json.dumps({"message_type": "input_audio_chunk", "commit": True, "sample_rate": 16000,
                                          "audio_base_64": ""}))
                text, ms = "", None
                deadline = t + 8
                while time.monotonic() < deadline:
                    try:
                        got = json.loads(await asyncio.wait_for(ws.recv(), max(0.1, deadline - time.monotonic())))
                    except (asyncio.TimeoutError, TimeoutError):
                        break
                    kind = str(got.get("message_type") or "")
                    if kind.startswith("committed_transcript"):
                        text, ms = str(got.get("text") or "").strip(), round((time.monotonic() - t) * 1000)
                        break
                    if kind.endswith("error") and kind != "commit_throttled":
                        raise RuntimeError(kind)
                out.append((text, ms))
                await asyncio.sleep(0.3)                 # a breath between turns
        return out
    return asyncio.run(go())


def run(ctx, req: dict, render_fn=None, engines=None, env=None) -> dict:
    """The bench: render every line in every condition, hear it with each option, score, store the result."""
    import os
    from . import agent, hearing
    env = os.environ if env is None else env
    t0 = time.monotonic()
    opts = [o for o in (req.get("options") or OPTION_SETS["quick"])]
    conds = [c for c in (req.get("conditions") or CONDITIONS) if c in CONDITIONS]
    lines = LINES[: int(req["lines"])] if req.get("lines") else LINES
    render_fn = render_fn or render
    _status(ctx, f"rendering {len(lines)} lines x {len(conds)} conditions")
    clips = {}
    idx = {ln["id"]: i for i, ln in enumerate(LINES)}
    order = sorted(((c, ln) for c in conds for ln in lines), key=lambda x: idx[x[1]["id"]] % len(VOICES))
    for c, ln in order:                                  # one voice's lines together: fewer Piper model loads
        clips[(c, ln["id"])] = _cached(ln, c, idx[ln["id"]], render_fn)
    terms = hearing.vocab_terms({}, None, None)
    prompt = hearing.whisper_prompt(agent.STT_PROMPT, terms)
    xi, dg = str(env.get("ELEVENLABS_API_KEY") or "").strip(), str(env.get("DEEPGRAM_API_KEY") or "").strip()
    raw, skipped, spend = [], {}, {}
    sent_s = 0.0
    eng = engines or {}
    for opt in opts:
        if _live_call(ctx):
            skipped[opt] = "a real call came in"
            break
        _status(ctx, f"hearing with {opt}")
        hosted = opt.startswith(("rt_", "batch_")) or opt == "deepgram"
        if hosted and not (dg if opt == "deepgram" else xi):
            skipped[opt] = "no key"
            continue
        secs = sum(len(clips[(c, ln["id"])]) / 16000 for c in conds for ln in lines)
        if hosted and sent_s + secs > MAX_HOSTED_AUDIO_S:
            skipped[opt] = "over the run's hosted-audio cap"
            continue
        try:
            got = {}
            if opt.startswith("rt_"):
                model = "scribe_v3_live" if opt.startswith("rt_v3") else "scribe_v2_realtime"
                for c in conds:
                    pcs = [clips[(c, ln["id"])] for ln in lines]
                    fn = eng.get("realtime") or hear_realtime
                    res = fn(model, pcs, xi, terms, [ln["ctx"] for ln in lines] if opt.endswith("_ctx") else None,
                             **({"filter_bg": True} if opt.endswith("_fb") else {}))
                    for ln, (text, ms) in zip(lines, res):
                        got[(c, ln["id"])] = (text, ms)
            else:
                for c in conds:
                    for ln in lines:
                        a = clips[(c, ln["id"])]
                        if opt.startswith("batch_"):
                            got[(c, ln["id"])] = (eng.get("batch") or hear_batch)(
                                "scribe_v3" if opt == "batch_v3" else "scribe_v2", a, xi, terms)
                        elif opt == "deepgram":
                            got[(c, ln["id"])] = (eng.get("deepgram") or hear_deepgram)(a, dg, terms)
                        else:
                            name = "small.en" if opt.startswith("whisper_small") else "base.en"
                            if opt.endswith("_hp"):
                                a = highpass(a)
                            elif opt.endswith("_dn"):
                                a = denoise(a)
                            got[(c, ln["id"])] = (eng.get("whisper") or hear_whisper)(name, a, prompt)
            for (c, lid), (text, ms) in got.items():
                raw.append({"option": opt, "cond": c, "id": lid, "hyp": text, "ms": ms})
            if hosted:
                sent_s += secs
                price = PRICE_USD_H.get(opt, 0.22) + (KEYTERM_USD_H if opt != "deepgram" else 0.0)
                spend[opt] = {"audio_s": round(secs, 1), "usd": round(secs / 3600 * price, 4)}
        except Exception as e:                           # noqa: BLE001 - one option failing never ends the bench
            skipped[opt] = f"{type(e).__name__}: {str(e)[:80]}"
            log.warning("hearing bench: %s failed (%s)", opt, type(e).__name__)
    try:
        _folder().mkdir(parents=True, exist_ok=True)
        (_folder() / f"raw-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(
            {"options": opts, "conditions": conds, "lines": len(lines), "skipped": skipped, "spend": spend,
             "raw": raw}))
    except OSError:
        pass
    result = scored(raw, opts, conds, len(lines), skipped, spend)
    result["took_s"] = round(time.monotonic() - t0)
    ctx.db.kv_set(KV_RESULT, json.dumps(result))
    _status(ctx, f"done in {result['took_s']} s")
    return result


def _folder() -> Path:
    import os
    return Path(os.environ.get("XDG_CACHE_HOME") or "/data/voice-cache") / "hearbench"


def scored(raw: list[dict], opts: list[str], conds: list[str], n_lines: int, skipped: dict | None = None,
           spend: dict | None = None) -> dict:
    """Measured rows -> the result: derived rows (two-pass on the segments that need it and on every segment, at
    each budget; the vocabulary fixes; the old email parser), the summary, the worst lines per option."""
    raw = [r for r in raw if not r["option"].startswith("two_pass")]
    for first in [o for o in opts if o.startswith("rt_") and not o.endswith("_ctx")]:
        for second in [o for o in opts if o.startswith("batch_")]:
            if any(r["option"] == first for r in raw) and any(r["option"] == second for r in raw):
                for b in TWO_PASS_BUDGETS_MS:
                    raw = raw + two_pass_rows(raw, first, second, b) + two_pass_rows(raw, first, second, b, every=True)
    rows = score_rows(raw)
    from .script import email_in_v0
    rows += [{**r, "option": r["option"] + "+email_v0", "hits": entity_hits(
        next(ln for ln in LINES if ln["id"] == r["id"]), r.get("hyp") or "", email_in_v0)}
        for r in rows if r["cat"] == "email" and "+" not in r["option"]]
    summary = summarise(rows)
    worst: dict = {}
    for opt in summary:
        bad = [r for r in rows if r["option"] == opt and (r["cat"] == "email" and not all(
            h == t for h, t in (r.get("hits") or {}).values()) or (r["cat"] != "email" and wer(r["ref"], r.get(
                "hyp") or "")[0] > 0))]
        worst[opt] = [{"id": r["id"], "cond": r["cond"], "ref": r["ref"], "hyp": r.get("hyp") or ""} for r in bad[:15]]
    return {"finished_at": time.strftime("%Y-%m-%d %H:%M:%S"), "options": opts, "conditions": conds,
            "lines": n_lines, "skipped": skipped or {}, "spend": spend or {}, "summary": summary,
            "worst": {k: v for k, v in worst.items() if k in opts}, "rows": [
                {k: r.get(k) for k in ("option", "cond", "id", "hyp", "ms")} for r in raw
                if not r["option"].startswith("two_pass")]}


def rescore(ctx) -> str:
    """The last run scored again with today's code (parser, fixes, derived rows) - free: no audio is heard again."""
    raw = None
    try:
        files = sorted(_folder().glob("raw-*.json"))
        if files:
            raw = json.loads(files[-1].read_text())
    except (OSError, ValueError):
        raw = None
    if raw is None:                                      # the first run kept only the scored rows: read them back
        try:
            prev = json.loads(ctx.db.kv_get(KV_RESULT) or "{}")
            files = sorted(_folder().glob("rows-*.json"))
            rows = json.loads(files[-1].read_text()) if files else []
            base = [r for r in rows if "+" not in r["option"] and not r["option"].startswith("two_pass")]
            raw = {"options": prev.get("options") or sorted({r["option"] for r in base}),
                   "conditions": prev.get("conditions") or list(CONDITIONS), "lines": prev.get("lines"),
                   "skipped": prev.get("skipped"), "spend": prev.get("spend"),
                   "raw": [{k: r.get(k) for k in ("option", "cond", "id", "hyp", "ms")} for r in base]}
        except (OSError, ValueError, IndexError):
            return "nothing to score again: run the bench first"
    if not raw.get("raw"):
        return "nothing to score again: run the bench first"
    res = scored(raw["raw"], raw["options"], raw["conditions"], raw.get("lines") or 0, raw.get("skipped"),
                 raw.get("spend"))
    res["rescored"] = True
    ctx.db.kv_set(KV_RESULT, json.dumps(res))
    return f"scored again: {len(raw['raw'])} heard lines"


def detail(ctx, cat: str, options: list[str] | None = None) -> list[str]:
    """What each option heard on one kind of line (both conditions) - the bench's own synthetic lines only."""
    try:
        res = json.loads(ctx.db.kv_get(KV_RESULT) or "{}")
    except ValueError:
        return ["the stored result is unreadable"]
    rows = res.get("rows") or []
    by = {ln["id"]: ln for ln in LINES}
    want = options or [o for o in (res.get("options") or []) if not o.startswith("whisper_base_")]
    out = [f"what was heard on the '{cat}' lines:"]
    for ln in [x for x in LINES if x["cat"] == cat]:
        out.append(f"{ln['id']} said: {ln['text']}")
        for r in sorted((r for r in rows if r["id"] == ln["id"] and r["option"] in want),
                        key=lambda r: (r["option"], r["cond"])):
            ok = ""
            if cat == "email":
                from .script import email_in
                ok = " OK" if (email_in(r.get("hyp") or "") or "") == by[ln["id"]]["ents"]["email"] else " MISS"
            out.append(f"   {r['option']:<14} {r['cond']:<6} {r.get('ms') or '-':>5} ms  {r.get('hyp') or '(nothing)'}{ok}")
    return out


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    ap = argparse.ArgumentParser(description="Sarah's hearing measured on fixed caller lines")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--set", choices=sorted(OPTION_SETS), default="quick")
    ap.add_argument("--clean-only", action="store_true")
    ap.add_argument("--lines", type=int, default=0)
    ap.add_argument("--wait", type=int, default=0)
    ap.add_argument("--rescore", action="store_true")
    ap.add_argument("--detail", choices=sorted({ln["cat"] for ln in LINES}))
    a = ap.parse_args(argv)
    from ..context import build_context
    ctx = build_context()
    if a.rescore:
        print(rescore(ctx))
    if a.run:
        print(request_run(ctx, list(OPTION_SETS[a.set]), ["clean"] if a.clean_only else list(CONDITIONS),
                          a.lines or None))
    deadline = time.time() + max(0, a.wait)
    while a.wait and time.time() < deadline:
        st = ctx.db.kv_get(KV_STATUS) or ""
        if "done" in st or "failed" in st:
            break
        time.sleep(10)
    print(report(ctx, cat=a.detail))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
