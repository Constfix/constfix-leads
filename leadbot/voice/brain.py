"""BRAIN 18 Dec 2026 (Ray 02:23 Tbilisi): Haiku stays Sarah's live model; Opus works only where nobody is waiting.

  1. PREP (prep_brief): a short brief for each firm, written by Opus BEFORE she is connected, that the live Haiku
     prompt then carries ('Prepared before this call'). Input: the firm's non-personal fields only - its name, what it
     does, its firm type, its area / segment from our leads data - plus researched notes on that kind of firm
     (robot_knowledge: needs, pressures, usual pushbacks). NEVER a contact name, a phone number or an email (contact
     names are under NDA: never stored, logged, prompted or shared). Opus picks the fact to lead with and the approved
     answer for each likely pushback BY KEY (script.PROOFS / script._CONCERNS); the brief's fact text is rendered here
     from those approved lines, so no fact outside COMPANY_FACTS / RAY_FACTS can get in. Its own words ('what they
     care about', 'tone', their likely pushback) pass keep_line(). At most ~120 words.
     When: the dialler starts it in the background when it is about to place the call (hold / hold_robot) and holds
     the dial for it at most voice.brain.hold_s (20 s): after that the call is placed without it. If it isn't ready
     when the call is answered, the call goes on without it (event brief_late, row late=1) - the prompt never changes
     mid-call. Nothing a person hears ever waits for Opus.
  2. COACH (coach_after): after each call (session._end -> call_ended, in the background, once the robot's scores or
     the call's metrics are written) Opus reviews the transcript (names, numbers and emails scrubbed) and the quality
     numbers against the naturalness judge's faults (cal-6) and the hard lines. It returns (a) up to 3 BEHAVIOUR notes
     for her next calls - behaviour only, no new wording, no facts - and (b) lessons for the agents. The live prompt
     carries the newest deduped notes (voice.brain.carry_notes, 5; for notes_ttl_h, 24 h), each through keep_line().

keep_line() drops any line Opus wrote that holds a price / money, a time or deadline promise, digits (other than
24/7, 12-month, FD30 / FD60), 'Ray', a person's name, an email other than sales@constfix.co.uk, anything claiming or
implying Sarah is a person or has a human life, anything about the AI disclosure / opt-out / approved fixed lines, or
a line for her to read out. It reuses script's own checkers (check_reply's money, BANNED, NEVER_SAY, CLAIMS_HUMAN,
LIFE_CLAIM, clients_ok, the approved texts).

Switches (limits voice.brain): prep / coach: 'robot' (robot calls + Ray's own test phone; no firm on a call list -
default), true (every call), false (off). model (claude-opus-5-5), daily_usd (10: once the UK day's 'opus_brain'
spend reaches it, prep and coach are skipped silently), carry_notes (5), hold_s (20), ab (robot calls alternate brain
on / off by robot call id, for the A/B; Ray's test phone always on). Opus 5.5 always thinks (llm.ALWAYS_THINKS):
asked with output_config.effort (prep low, coach medium) and max_tokens room for thinking + text. If Opus errors, prep
and coach are simply skipped (no Haiku stand-in). Spend: provider 'opus_brain' (its own line; not the monthly AI cap).

Report (read-only): python -m leadbot.voice.brain --report [--since-id N]
"""
from __future__ import annotations

import functools
import json
import logging
import re
import statistics
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

SPEND = "opus_brain"
DEFAULTS = {"prep": "robot", "coach": "robot", "model": "claude-opus-5-5", "daily_usd": 10, "carry_notes": 5,
            "hold_s": 20, "ab": True, "notes_ttl_h": 24, "brief_reuse_h": 24, "prep_effort": "low",
            "prep_max_tokens": 2500, "coach_effort": "medium", "pace": True,
            "coach_max_tokens": 6000}                    # max_tokens: thinking + text (only the tokens used are paid)
EST_USD = {"prep": 0.05, "coach": 0.12}                  # held against the day's cap while a request is out
BRIEF_MAX_WORDS = 120
NOTE_MAX_WORDS = 30
URL = "https://api.anthropic.com/v1/messages"

SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_brain_briefs (
  id INTEGER PRIMARY KEY,
  src TEXT NOT NULL,                -- live (the main database's voice_calls) | robot (the robot database's)
  call_id INTEGER,                  -- voice_calls.id in that database (a robot call's: set when Sarah's row is made)
  robot_row INTEGER,                -- voice_robot_calls.id (robot calls)
  arm TEXT NOT NULL DEFAULT 'on',   -- on | off (the A/B: robot calls only)
  firm_type TEXT,
  input_key TEXT,                   -- what Opus was given (hashed): the same firm again within brief_reuse_h reuses it
  state TEXT NOT NULL,              -- pending | ready | failed | skipped | control
  why TEXT,
  brief TEXT,                       -- what the live prompt carries ('' = nothing usable)
  dropped INTEGER NOT NULL DEFAULT 0,   -- Opus lines keep_line() dropped
  ms INTEGER,                       -- how long Opus took
  usd REAL,
  held_ms INTEGER,                  -- how long the dial was held for it
  requested_at TEXT NOT NULL,
  ready_at TEXT,
  used INTEGER NOT NULL DEFAULT 0,  -- 1 = the answered call's prompt carried it (ready before answer)
  late INTEGER NOT NULL DEFAULT 0   -- 1 = the call was answered before it was ready (it went on without it)
);
CREATE INDEX IF NOT EXISTS voice_brain_briefs_call ON voice_brain_briefs(src, call_id);
CREATE INDEX IF NOT EXISTS voice_brain_briefs_robot ON voice_brain_briefs(src, robot_row);
CREATE INDEX IF NOT EXISTS voice_brain_briefs_input ON voice_brain_briefs(input_key, state);
CREATE TABLE IF NOT EXISTS voice_brain_coach (
  id INTEGER PRIMARY KEY,
  src TEXT NOT NULL,
  call_id INTEGER NOT NULL,
  robot_row INTEGER,
  state TEXT NOT NULL,              -- ok | failed | skipped
  why TEXT,
  notes TEXT,                       -- json {carry: [...], lessons: [...], faults: [...], hard_line, dropped, natural}
  ms INTEGER,
  usd REAL,
  created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS voice_brain_coach_created ON voice_brain_coach(created);
CREATE INDEX IF NOT EXISTS voice_brain_coach_call ON voice_brain_coach(src, call_id);
"""
ADDED: tuple = ()                                        # columns added later go here (ALTER TABLE ... ADD COLUMN)
_ENSURED: set = set()
_LOCK = threading.Lock()
_INFLIGHT: dict = {}                                     # main db path -> USD held for requests still out
_LLMS: dict = {}


def _utc(t: datetime | None = None) -> str:
    return (t or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")


def ensure(db) -> None:
    """The brain's tables (the main database): created once per database file, columns added later via ADDED."""
    key = str(getattr(db, "path", id(db)))
    if key in _ENSURED:
        return
    db.executescript(SCHEMA)
    for table, col, decl in ADDED:
        if col not in {r[1] for r in db.all(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    _ENSURED.add(key)


def main_db(db):
    """Robot calls run on the robot database, which falls through to the live one (loopback.RobotDB.live): the brain's
    rows, the spend and the cap all live in the main database."""
    return getattr(db, "live", None) or db


def src_of(db) -> str:
    return "robot" if getattr(db, "live", None) is not None else "live"


def cfg(ctx) -> dict:
    from collections.abc import Mapping

    from ..limits import thaw
    try:
        v = ctx.limits.get("voice", "brain", default=None)
    except Exception:                                    # noqa: BLE001 - a bare test context
        v = None
    return {**DEFAULTS, **(thaw(v) if isinstance(v, Mapping) else {})}


def _on(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "on", "yes")


def wanted(c: dict, key: str, robot_or_test: bool) -> bool:
    """voice.brain.<key>: true (every call), 'robot' (robot calls + Ray's own test phone - no firm yet) or false."""
    v = c.get(key)
    if str(v).strip().lower() == "robot":
        return bool(robot_or_test)
    return _on(v)


# ---------------------------------------------------------------- money: the model client, the day's cap
def _day_start_utc(ctx) -> str:
    try:
        d = ctx.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:                                    # noqa: BLE001
        return datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00")


def spent_today(ctx, db=None) -> float:
    db = main_db(db or ctx.db)
    try:
        return float(db.scalar("SELECT SUM(cost_usd) FROM spend WHERE provider=? AND ts>=?",
                               (SPEND, _day_start_utc(ctx)), 0.0) or 0.0)
    except Exception:                                    # noqa: BLE001
        return 0.0


def _day_share(ctx) -> float:
    """How much of the UK day has gone, counting the hour we're in (01:30 -> 2/24): robot calls may have spent at most
    this share of the day's cap so far, so the brain covers robot calls all day, not just the first ~150 of 400+."""
    try:
        now = ctx.now()
        h = (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() / 3600
    except Exception:                                    # noqa: BLE001
        return 1.0
    return min(1.0, (int(h) + 1) / 24)


def _reserve(ctx, c: dict, kind: str, hold: bool = True, paced: bool = False) -> bool:
    """Room under the day's cap for one more request (held until it ends): False = skip silently. hold=False only
    looks (the A/B's control arm stops with the brain arm, so both cover the same hours). paced (robot calls, switch
    voice.brain.pace): within the day's cap times the share of the day gone; Ray's own test calls are never paced."""
    db = main_db(ctx.db)
    key = str(getattr(db, "path", id(db)))
    with _LOCK:
        held = _INFLIGHT.get(key, 0.0)
        try:
            cap = float(c.get("daily_usd") or 0)
        except (TypeError, ValueError):
            cap = 0.0
        if paced and _on(c.get("pace", True)):
            cap *= _day_share(ctx)
        if cap <= 0 or spent_today(ctx, db) + held + EST_USD[kind] > cap:
            return False
        if hold:
            _INFLIGHT[key] = held + EST_USD[kind]
    return True


def _release(ctx, kind: str) -> None:
    db = main_db(ctx.db)
    key = str(getattr(db, "path", id(db)))
    with _LOCK:
        _INFLIGHT[key] = max(0.0, _INFLIGHT.get(key, 0.0) - EST_USD[kind])


def model(ctx, c: dict, timeout_s: float = 60.0):
    """Opus (voice.brain.model) on the same key; None without an Anthropic key. db=None: ask() writes the spend."""
    import httpx

    from ..llm import LLM
    base = getattr(ctx, "llm", None)
    try:
        provider = getattr(base, "provider", None) or ctx.settings.llm_provider
        key = getattr(base, "key", None) or ctx.settings.llm_key
    except Exception:                                    # noqa: BLE001
        return None
    m = str(c.get("model") or DEFAULTS["model"]).strip()
    k = (provider, m, hash(key or ""), round(float(timeout_s)))
    llm = _LLMS.get(k)
    if llm is None:
        llm = LLM(provider, key, m, db=None, client=httpx.Client(timeout=float(timeout_s)))
        if len(_LLMS) < 16:
            _LLMS[k] = llm
    return llm if llm.available and llm.provider == "anthropic" else None


def ask(llm, system: str, user: str, *, max_tokens: int, effort: str | None, purpose: str, db) -> dict:
    """One Opus request (Anthropic Messages): the static system part cached, thinking left on for a model that always
    thinks (output_config.effort sets how much), spend under 'opus_brain' with cache reads / writes priced. -> {text,
    stop, usd, ms}. Raises LLMError on an HTTP error (the caller skips)."""
    from ..llm import EFFORTS, LLMError, prices
    body = {"model": llm.model, "max_tokens": int(max_tokens),
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user}]}
    if getattr(llm, "always_thinks", False):
        if effort in EFFORTS:
            body["output_config"] = {"effort": effort}
    elif getattr(llm, "thinking_off_ok", False):
        body["thinking"] = {"type": "disabled"}
    headers = {"x-api-key": llm.key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    t0 = time.monotonic()
    r = llm.client.post(URL, headers=headers, json=body)
    ms = round((time.monotonic() - t0) * 1000)
    if r.status_code != 200:                     # LEAD 18 Dec: 540 coach reviews failed '400' with no reason kept
        raise LLMError(f"anthropic {r.status_code}: {' '.join((r.text or '').split())[:160]}")
    d = r.json() or {}
    text = "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text")
    u = d.get("usage") or {}
    tin = int(u.get("input_tokens") or 0) + round(1.25 * int(u.get("cache_creation_input_tokens") or 0)
                                                  + 0.1 * int(u.get("cache_read_input_tokens") or 0))
    tout = int(u.get("output_tokens") or 0)
    pin, pout = prices("anthropic", llm.model)
    usd = (tin * pin + tout * pout) / 1_000_000
    if db is not None and (tin or tout):
        db.execute("INSERT INTO spend(provider, units, cost_usd, note) VALUES (?, ?, ?, ?)",
                   (SPEND, tin + tout, usd, purpose))
    return {"text": text, "stop": d.get("stop_reason"), "usd": usd, "ms": ms}


def _json(text: str) -> dict | None:
    from ..llm import first_json_object
    obj = first_json_object(text or "")
    if obj is None:
        return None
    try:
        v = json.loads(obj)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


# ---------------------------------------------------------------- the filter on everything Opus writes
_DIGITS_OK = re.compile(r"(?i)\b24/7\b|\b12-month\b|\bfd ?30\b|\bfd ?60\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|"
                    r"\b[a-z]+(?: dot [a-z]+)* at (?:[a-z]+ ){0,3}?[a-z]+(?: dot [a-z]+)+\b", re.I)
_RAY = re.compile(r"(?i)\bray(?:'s)?\b")
_AI_TOPIC = re.compile(
    r"(?i)\b(?:a\.?i\.?|artificial|robot\w*|chat ?bots?|bots?|automated|assistant|virtual|machine|recording|recorded|"
    r"computer|human\w*|disclos\w*|pretend\w*|persona|character|backstory|real (?:person|people|one)|for real|"
    r"(?:a|an|the) (?:real )?person (?:on the line|calling)|"
    # the opt-out, do-not-call and the fixed lines code says (never Opus's business)
    r"opt(?:s|ed|ing)?[- ]?out|unsubscrib\w*|do[- ]not[- ]call|don'?t (?:call|ring)|stop (?:calling|ringing)|"
    r"off (?:the|our|your|their) (?:call(?:ing)? )?list|remov\w*|withdraw\w*|consent\w*|approved|fixed line|"
    r"opening(?: line)?|closing(?: line)?|the close|goodbye|bye)\b")
# second person -> first person, so script's own 'claims to be a person' / 'a life of her own' checks read a note
_YOU = ((re.compile(r"(?i)\byou'?re\b"), "i'm"), (re.compile(r"(?i)\byou are\b"), "i am"),
        (re.compile(r"(?i)\byou'?ve\b"), "i've"), (re.compile(r"(?i)\byou'?ll\b"), "i'll"),
        (re.compile(r"(?i)\byours?\b"), "my"), (re.compile(r"(?i)\byou\b"), "i"))
_SOUND_HUMAN = re.compile(r"(?i)\b(?:be|act|sound|seem|come across|like|as) (?:a |an )?(?:real |actual |normal )?"
                          r"(?:woman|lady|girl|colleague|member of (?:the )?(?:team|staff)|employee|staff member|mum|"
                          r"mother|wife)\b|\byour (?:life|day|husband|kids|children|family|weekend|holiday|age|home|"
                          r"commute|lunch|coffee|evening|morning|break)\b")
# a life of her own, in any person ('you've just had a coffee', 'a busy mum too'): never in her prompt
_LIFE_WORDS = re.compile(r"(?i)\b(?:coffee|cuppa|tea|lunch|breakfast|dinner|weekends?|holidays?|commute|traffic|tired|"
                         r"knackered|exhausted|hungry|kids|children|husband|wife|family|mum|mother|dad|married|"
                         r"birthday|hometown|grew up|childhood|chechn\w*|age|years old)\b")
# a line for her to say (new lead-facing wording is Ray's decision): an instruction verb, then a quote
_SCRIPTED = re.compile(r"(?i)(?<!they )(?<!them )(?<!caller )(?<!callers )(?<!people )(?<!someone )(?<!he )(?<!she )"
                       r"\b(?:say|saying|tell|reply|respond|answer|use|try|open with|lead with|start with|ask|"
                       r"go with|phrase it)\b[^.;]{0,24}?\s[\"\u201c\u2018'](?=[A-Za-z])")
# facts are the prompt's own (COMPANY_FACTS / RAY_FACTS): a coach note is behaviour only
_FACT_WORDS = re.compile(
    r"(?i)\b(?:chas|safe ?contractor|zurich|insur\w*|dbs|warrant\w*|photos?|invoice\w*|vans?|tradespeople|"
    r"trustpilot|thousand|christmas|fixflo|rams|accredit\w*|capability statement|niceic|sub-?contract\w*|liability|"
    r"indemnity|boroughs?|counties|essex|kent|surrey|sussex|hertfordshire|berkshire|buckinghamshire|bedfordshire)\b")
_KNOWN_CAPS = {"I", "I'm", "I'll", "I've", "I'd", "OK", "Okay", "Sarah", "ConstFix", "London", "Yes", "No", "Sorry",
               "Hello", "Hi", "Yeah", "Got", "Right", "Lovely", "Great", "Sure", "Thanks", "When", "If", "Then", "And",
               "But", "Or", "So", "Don't", "Do", "Never", "Always", "Ask", "Give", "Keep", "Answer", "Say", "Lead",
               "Let", "One", "Use", "After", "Before", "Once", "With", "For", "Likely", "Tone", "About", "What", "Why",
               "How", "Who", "Which", "Where", "They", "Their", "It's", "It", "That's", "That", "This", "We", "We're",
               "We've", "You", "Your", "Awaab's", "Awaab", "Law", "Section", "RTM", "RMC", "UK", "Fixflo", "CHAS",
               "DBS", "RAMS", "SafeContractor", "Zurich", "Trustpilot", "NICEIC", "EICR", "FD30", "FD60", "VAT"}
_CAP_WORD = re.compile(r"(?<=[^.?!:;\s\"\u201c\u2018'(\[-] )([A-Z][A-Za-z'\u2019-]*)")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")


def _approved_shingles() -> set:
    from . import script
    out = set()
    for t in script.APPROVED_TEXTS:
        w = re.findall(r"[a-z']+", str(t).lower())
        out |= {" ".join(w[i:i + 5]) for i in range(max(0, len(w) - 4))}
    return out


_SHINGLES: set = set()


def _quotes_approved(t: str) -> bool:
    global _SHINGLES
    if not _SHINGLES:
        _SHINGLES = _approved_shingles()
    w = re.findall(r"[a-z']+", t.lower())
    return any(" ".join(w[i:i + 5]) in _SHINGLES for i in range(max(0, len(w) - 4)))


def why_dropped(line: str, kind: str = "note", firm: str | None = None) -> str | None:
    """Why this line Opus wrote may NOT reach Sarah's live prompt, or None (it may). Cached: the same notes are read
    on every call (carry_notes)."""
    return _why_dropped(str(line or ""), kind, firm)


@functools.lru_cache(maxsize=4096)
def _why_dropped(line: str, kind: str = "note", firm: str | None = None) -> str | None:
    """Why this line Opus wrote may NOT reach Sarah's live prompt, or None (it may). kind 'note' (a coach carry note:
    behaviour only, no facts) or 'brief' (the brief's own words). firm: the called firm's name (may be named)."""
    from . import script
    t = " ".join(_BULLET.sub("", str(line or "")).split())
    if not t:
        return "empty"
    if len(t.split()) > (NOTE_MAX_WORDS if kind == "note" else 40):
        return "too long"
    low = t.lower()
    rest = re.sub(r"(?i)\b" + re.escape(firm.strip()) + r"\b", " ", t) if firm and firm.strip() else t
    if not script._money_ok(t, facts=True) or re.search(r"(?i)£|\bquid\b|\bgrand\b|\bpounds?\b", t):
        return "money"
    for why, rx in script.BANNED:
        if why in ("time or date", "arrival promise", "booking", "promise", "price", "terms", "free work",
                   "pressure", "other number", "comparison") and rx.search(t):
            return "time / promise" if why in ("time or date", "arrival promise", "promise") else why
    if script.NEVER_SAY.search(t):
        return "never said on a call"
    if re.search(r"\d", _DIGITS_OK.sub(" ", t)):
        return "digits"
    if _RAY.search(t):
        return "Ray"
    for m in _EMAIL.finditer(t):
        if m.group(0).lower().replace(" at ", "@").replace(" dot ", ".") != "sales@constfix.co.uk":
            return "email"
    if _AI_TOPIC.search(t):
        return "AI / opt-out / fixed lines"
    first = t
    for rx, rep in _YOU:
        first = rx.sub(rep, first)
    if script.CLAIMS_HUMAN.search(first) or script.LIFE_CLAIM.search(first) or _SOUND_HUMAN.search(t) or \
            _LIFE_WORDS.search(t):
        return "implies a person / a life"
    if _quotes_approved(t):
        return "AI / opt-out / fixed lines"
    if _SCRIPTED.search(t):
        return "a line to read out"
    if not script.clients_ok(t, firm):
        return "client named"
    for m in _CAP_WORD.finditer(rest):
        w = m.group(1).strip("'\u2019-")
        if w and w not in _KNOWN_CAPS and w.rstrip("s") not in _KNOWN_CAPS:
            return "a name"
    if kind == "note" and _FACT_WORDS.search(low):
        return "a fact (notes are behaviour only)"
    return None


def keep_line(line: str, kind: str = "note", firm: str | None = None) -> bool:
    return why_dropped(line, kind, firm) is None


def _clip(text: str, n: int) -> str:
    """At most n words, cut back to the last clause boundary (';' / ',' / '.') when it is cut at all."""
    w = " ".join(str(text or "").split()).split()
    if len(w) <= n:
        return " ".join(w).rstrip(".")
    cut = " ".join(w[:n])
    k = max(cut.rfind(";"), cut.rfind(","), cut.rfind(". "))
    cut = cut[:k] if k >= 40 else cut
    if cut.count("(") > cut.count(")"):                 # never half a bracket
        cut = cut[:cut.rfind("(")]
    return cut.rstrip(",;:. ")


def _words(s: str, n: int) -> str:
    w = " ".join(str(s or "").split()).split()
    return " ".join(w[:n]).rstrip(",;:") if w else ""


# ---------------------------------------------------------------- 1. PREP: the firm's brief before the call
def _answers(facts: bool) -> dict:
    """Pushback key -> the approved answer, short (script._CONCERNS' own lines, first clause; plus SARAH-OBJECTIONS'
    handling of 'send it in writing' / a polite no / 'go through our portal')."""
    from . import script
    out = {}
    for name, _rx, full, ray in script._CONCERNS:
        text = _clip((full if facts else (ray or "")) or "", 22)
        if text:
            out[name] = text
    out["send it in writing"] = "say yes in a word or two, give one reason, then ask once for the best email for it"
    out["polite no"] = "agree in a few words, one true reason (a backup for when their usual firm can't get out), " \
                       "one easy ask; a second no, let it go"
    out["go through our portal"] = "that's fine: ask once, in a few words, where to find it"
    return out


def _leads(facts: bool) -> dict:
    from . import script
    return {k: (full if facts else (ray or full)) for k, _rx, full, ray in script.PROOFS}


PREP_VERSION = "p2"                                      # bump when PREP_SYSTEM / the brief's shape changes
PREP_SYSTEM = (
    "You prepare Sarah, ConstFix's AI phone caller, for ONE call to a UK property firm that has agreed to hear from "
    "ConstFix. A fast model speaks on the call; it reads your short private brief first. Write GUIDANCE about this "
    "kind of firm, never lines for her to read out.\n"
    "ConstFix's facts are fixed: you never write a fact. You pick the fact to lead with BY KEY from 'Facts to lead "
    "with', and for each likely pushback the approved answer BY KEY from 'Approved answers'.\n"
    "Never write: a price, money or a figure; a time, a day or any promise of speed; a person's name (nobody at the "
    "firm or at ConstFix); a client's name; anything about Sarah herself (she is an AI and says so when asked - "
    "never suggest she is a person or has a life); anything about the AI question, the opt-out or her fixed opening "
    "and closing lines (code handles those); quotes of lines for her to say. Digits: none.\n"
    "Facts to lead with (key: fact):\n{leads}\n"
    "Approved answers (key: answer):\n{answers}\n"
    "Reply with JSON only:\n"
    "{{\"cares\": \"what this kind of firm most likely cares about in a repairs contractor, at most 20 words\", "
    "\"lead_with\": \"one key from 'Facts to lead with'\", "
    "\"pushbacks\": [{{\"they_say\": \"a likely pushback in their own words, at most 10 words\", "
    "\"answer\": \"one key from 'Approved answers'\"}}, {{...the second likeliest...}}], "
    "\"watch_for\": \"one thing in how SHE behaves to watch on this call, from 'What went wrong on her recent calls "
    "to this kind of firm' when given (else ''), at most 15 words, behaviour only\", "
    "\"tone\": \"how to come across with them, at most 12 words\"}}")


def firm_fields(ctx, row, robot: bool = False) -> dict:
    """The firm's NON-personal fields only: its name, what it does, its firm type and (live calls) its area / segment /
    type / angle from our leads data. Never the call list's 'who' (a person, under NDA), the number or an email."""
    from . import script
    keys = row.keys() if hasattr(row, "keys") else []
    company = str((row["company"] if "company" in keys else "") or "")[:80]
    what = str((row["what_they_do"] if "what_they_do" in keys else "") or "")[:120]
    ftype = (row["firm_type"] if "firm_type" in keys and row["firm_type"] else None) or \
        script.firm_type(what, company)
    out = {"company": company, "what_they_do": what, "firm_type": ftype}
    if not robot and company:
        try:
            f = main_db(ctx.db).one("SELECT firm_type, segment, area, angle FROM firms WHERE lower(name)=lower(?) "
                                    "LIMIT 1", (company,))
        except Exception:                                # noqa: BLE001 - no leads data: the call list's fields
            f = None
        if f is not None:
            for k in ("firm_type", "segment", "area", "angle"):
                if f[k]:
                    out["our_" + k] = str(f[k])[:80]
    who = str((row["who"] if "who" in keys else "") or "")
    return {k: _no_who(v, who) for k, v in out.items()}


_SCRUB_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SCRUB_DIGITS = re.compile(r"(?:\+?\d[\d ()-]{5,}\d)")


def _no_who(text, who: str) -> str:
    """Text with the call list's 'who' words (a contact's name: NDA) taken out, and no email / phone number."""
    from . import consent
    t = _SCRUB_DIGITS.sub("[number]", _SCRUB_EMAIL.sub("[email]", str(text or "")))
    roles = set()
    try:
        roles = {w.lower() for w in re.split(r"[\s/,&+]+", consent.who_role(who) or "") if w}
    except Exception:                                    # noqa: BLE001
        pass
    for w in re.findall(r"[A-Za-z][A-Za-z'-]+", who or ""):
        if len(w) >= 2 and w.lower() not in roles:
            t = re.sub(r"(?i)\b" + re.escape(w) + r"\b", "[name]", t)
    return t


def _research(ftype: str | None) -> str:
    """What research says about this kind of firm (robot_knowledge: public sources; never a ConstFix fact, never a
    robot's hidden concerns)."""
    if not ftype:
        return ""
    try:
        from . import robot_knowledge as rk
        p = rk.load()["firm_types"].get(ftype)
    except Exception:                                    # noqa: BLE001
        return ""
    if not p:
        return ""
    parts = [f"Kind: {p.get('kind')} ({p.get('label')})", f"How they decide: {p.get('decision_process')}"]
    for key, title in (("needs_from_contractor", "What they need from a contractor"),
                       ("daily_pressures", "Their daily pressures"), ("objections", "What such firms often say"),
                       ("questions", "What they often ask")):
        items = [str(x) for x in (p.get(key) or [])][:4]
        if items:
            parts.append(title + ":\n" + "\n".join(f"- {x}" for x in items))
    return "\n".join(parts)


def prep_brief(ctx, row, robot: bool = False, llm=None, c: dict | None = None, purpose: str = "brain_prep") -> dict:
    """Opus's brief for this firm -> {brief, dropped, usd, ms, why}. brief '' / None on any failure (the call goes on
    without one). Never raises."""
    from . import script
    c = c or cfg(ctx)
    facts = script.facts_on(getattr(ctx, "limits", None))
    leads, answers = _leads(facts), _answers(facts)
    f = firm_fields(ctx, row, robot)
    went = type_faults(main_db(ctx.db), f.get("firm_type"))
    user = ("The firm (non-personal fields only):\n" + "\n".join(f"- {k}: {v}" for k, v in f.items() if v)
            + ("\n\nResearch on this kind of firm:\n" + _research(f.get("firm_type")) if f.get("firm_type") else "")
            + ("\n\nWhat went wrong on her recent calls to this kind of firm (the coach's reviews; times seen):\n"
               + "\n".join(f"- {k} (x{n}): {ex}" for k, n, ex in went) if went else ""))
    system = PREP_SYSTEM.format(leads="\n".join(f"- {k}: {v}" for k, v in leads.items()),
                                answers="\n".join(f"- {k}: {v}" for k, v in answers.items()))
    llm = llm or model(ctx, c, timeout_s=float(c.get("hold_s") or 20) + 25)
    if llm is None:
        return {"brief": None, "why": "no model key"}
    try:
        got = ask(llm, system, user, max_tokens=int(c.get("prep_max_tokens") or 2000),
                  effort=str(c.get("prep_effort") or "low"), purpose=purpose, db=main_db(ctx.db))
    except Exception as e:                               # noqa: BLE001 - Opus failed: no brief, the call goes on
        return {"brief": None, "why": f"failed: {type(e).__name__} {str(e)[:40]}".strip()}
    obj = _json(got["text"])
    if obj is None:
        return {"brief": None, "why": f"no JSON (stop={got.get('stop')})", "usd": got["usd"], "ms": got["ms"]}
    text, dropped = compose_brief(obj, leads, answers, f.get("company"))
    return {"brief": text, "dropped": dropped, "usd": got["usd"], "ms": got["ms"], "why": None if text else "empty",
            "firm_type": f.get("firm_type")}


def compose_brief(obj: dict, leads: dict, answers: dict, firm: str | None = None) -> tuple[str, int]:
    """The brief Sarah's prompt carries: Opus's own words only where keep_line() passes them; the fact and the answers
    are the approved lines, by key (an unknown key is dropped). -> (text, lines dropped)."""
    lines, dropped = [], 0
    cares = _words(obj.get("cares"), 22)
    if cares:
        if keep_line(cares, "brief", firm):
            lines.append(f"- What they likely care about: {cares.rstrip('.')}.")
        else:
            dropped += 1
    lead = str(obj.get("lead_with") or "").strip().lower()
    if lead in leads:
        lines.append(f"- Lead with (when it fits, in your own words): {leads[lead]}.")
    elif lead:
        dropped += 1
    watch = _words(obj.get("watch_for"), 15)
    if watch:
        if keep_line(watch, "note", firm):               # behaviour only, as a coach note
            lines.append(f"- Watch for: {watch.rstrip('.')}.")
        else:
            dropped += 1
    for p in (obj.get("pushbacks") or [])[:2]:
        if not isinstance(p, dict):
            dropped += 1
            continue
        said, key = _words(p.get("they_say"), 10).strip(" .\"'"), str(p.get("answer") or "").strip().lower()
        if key not in answers:
            dropped += 1
            continue
        if said and keep_line(said, "brief", firm):
            lines.append(f"- If they say something like \"{said}\": {answers[key]}.")
        else:
            dropped += 1 if said else 0
            lines.append(f"- Likely pushback, {key}: {answers[key]}.")
    tone = _words(obj.get("tone"), 12)
    if tone:
        if keep_line(tone, "brief", firm):
            lines.append(f"- Tone: {tone.rstrip('.')}.")
        else:
            dropped += 1
    out, n = [], 0
    for ln in lines:                                     # at most ~BRIEF_MAX_WORDS, whole lines
        k = len(ln.split())
        if n + k > BRIEF_MAX_WORDS:
            break
        out.append(ln)
        n += k
    return "\n".join(out), dropped


def _prep_job(ctx, c: dict, brief_id: int, row, robot: bool, llm=None) -> None:
    db = main_db(ctx.db)
    try:
        res = prep_brief(ctx, row, robot=robot, llm=llm, c=c, purpose=f"brain_prep#{brief_id}")
    except Exception as e:                               # noqa: BLE001 - never stops anything
        res = {"brief": None, "why": f"failed: {type(e).__name__}"}
    finally:
        _release(ctx, "prep")
    try:
        db.execute("UPDATE voice_brain_briefs SET state=?, brief=?, why=?, dropped=?, ms=?, usd=?, ready_at=?, "
                   "firm_type=COALESCE(?, firm_type) WHERE id=?",
                   ("ready" if res.get("brief") else "failed", res.get("brief") or "", res.get("why"),
                    int(res.get("dropped") or 0), res.get("ms"), res.get("usd"), _utc(), res.get("firm_type"),
                    brief_id))
    except Exception as e:                               # noqa: BLE001
        log.warning("brain: brief not stored: %s", type(e).__name__)


def _spawn(fn, name: str):
    t = threading.Thread(target=fn, name=name, daemon=True)
    t.start()
    return t


def type_faults(db, ftype: str | None, hours: float = 48.0, n: int = 3) -> list[tuple[str, int, str]]:
    """The coach's most frequent fault kinds on recent calls to this firm type (any arm): [(kind, times, an example
    'what')], most frequent first. Behaviour only, already scrubbed; for the brief's 'watch for'."""
    if not ftype:
        return []
    try:
        ensure(db)
        rows = db.all("SELECT c.notes FROM voice_brain_coach c JOIN voice_brain_briefs b ON b.src=c.src AND "
                      "b.call_id=c.call_id WHERE b.firm_type=? AND c.state='ok' AND c.created>=? ORDER BY c.id DESC "
                      "LIMIT 60", (ftype, _utc(datetime.now(timezone.utc) - timedelta(hours=hours))))
    except Exception:                                    # noqa: BLE001 - no reviews yet: the brief goes without
        return []
    kinds: Counter = Counter()
    example: dict = {}
    for r in rows:
        try:
            faults = (json.loads(r["notes"] or "{}") or {}).get("faults") or []
        except ValueError:
            continue
        seen = set()
        for x in faults:
            k = str(x.get("kind") or "") if isinstance(x, dict) else ""
            if k in FAULT_KINDS and k not in ("other", "near a hard line") and k not in seen:
                seen.add(k)                              # a kind counts once a review
                kinds[k] += 1
                example.setdefault(k, _words(x.get("what"), 15))
    return [(k, v, example[k]) for k, v in kinds.most_common(n) if v >= 2]


def input_key(ctx, row, robot: bool) -> str:
    """What Opus would be given for this firm (its fields, the facts switch, the prompt version, the firm type's most
    frequent faults - a new pattern gets a new brief), hashed."""
    import hashlib

    from . import script
    f = firm_fields(ctx, row, robot)
    went = [k for k, _n, _ex in type_faults(main_db(ctx.db), f.get("firm_type"))]
    raw = json.dumps([PREP_VERSION, script.facts_on(getattr(ctx, "limits", None)), sorted(f.items()), went])
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _reuse(db, c: dict, key: str):
    """A brief Opus wrote for exactly this input within brief_reuse_h (an original, not a copy), or None."""
    try:
        h = float(c.get("brief_reuse_h") or 0)
    except (TypeError, ValueError):
        h = 0.0
    if h <= 0:
        return None
    return db.one("SELECT id, brief, firm_type FROM voice_brain_briefs WHERE input_key=? AND state='ready' AND "
                  "brief<>'' AND why IS NULL AND ready_at>=? ORDER BY id DESC LIMIT 1",
                  (key, _utc(datetime.now(timezone.utc) - timedelta(hours=h))))


def _start(ctx, c: dict, src: str, row, robot: bool, call_id=None, robot_row=None, arm: str = "on",
           spawn=None, llm=None) -> dict:
    """A brief row for this call: the control arm (no brief), a brief Opus already wrote for the same firm (ready at
    once, nothing spent), or - a model key and room under the cap - the Opus job in the background."""
    from . import script
    db = main_db(ctx.db)
    ensure(db)
    keys = row.keys() if hasattr(row, "keys") else []
    ftype = (row["firm_type"] if "firm_type" in keys and row["firm_type"] else None) or \
        script.firm_type(row["what_they_do"] if "what_they_do" in keys else "",
                         row["company"] if "company" in keys else "")
    ikey = input_key(ctx, row, robot)
    state, why, old = "pending", None, None
    if arm == "off":
        room = _reserve(ctx, c, "prep", hold=False, paced=robot)
        state, why = ("control", "A/B: brain off on this robot call") if room else \
            ("skipped", "the day's Opus cap is used")
    elif (old := _reuse(db, c, ikey)) is not None:
        state, why = "ready", f"reused #{old['id']}"
    elif (llm or model(ctx, c)) is None:
        state, why = "skipped", "no model key"
    elif not _reserve(ctx, c, "prep", paced=robot):
        state, why = "skipped", "the day's Opus cap is used"
    now = _utc()
    bid = db.insert("INSERT INTO voice_brain_briefs(src, call_id, robot_row, arm, firm_type, input_key, state, why, "
                    "brief, usd, requested_at, ready_at, held_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (src, call_id, robot_row, arm, ftype, ikey, state, why, old["brief"] if old else None,
                     0.0 if old else None, now, now if old else None, 0 if old else None))
    if state == "pending":
        (spawn or (lambda fn: _spawn(fn, "brain-prep")))(lambda: _prep_job(ctx, c, bid, row, robot, llm))
    return {"id": bid, "state": state}


def _held(db, r, hold_s: float) -> bool:
    """Still holding the dial for this brief? (pending and under hold_s since it was asked for). The first time it
    lets the call go, how long it held is noted."""
    try:
        since = (datetime.now(timezone.utc) - datetime.strptime(r["requested_at"], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc)).total_seconds()
    except (TypeError, ValueError):
        since = hold_s
    if r["state"] == "pending" and since < hold_s:
        return True
    if r["held_ms"] is None:
        db.execute("UPDATE voice_brain_briefs SET held_ms=? WHERE id=?", (round(min(since, hold_s) * 1000), r["id"]))
    return False


def hold(ctx, c_row, spawn=None, llm=None) -> bool:
    """dial_queued, for one queued live call (c_row: voice_calls id / consent_id): True = don't place it this round
    (Opus is writing its brief, at most voice.brain.hold_s); False = place it now. Never raises. The number is read
    only to tell Ray's own test phone (consent.own_test_phone); it never goes into a prompt, a row or a log."""
    try:
        from . import consent
        c = cfg(ctx)
        db = main_db(ctx.db)
        row = db.one("SELECT company, what_they_do, who, line, number FROM call_consent WHERE id=?",
                     (c_row["consent_id"],))
        if row is None or not wanted(c, "prep", consent.own_test_phone(row)):
            return False
        ensure(db)
        r = db.one("SELECT * FROM voice_brain_briefs WHERE src='live' AND call_id=?", (int(c_row["id"]),))
        if r is None:
            got = _start(ctx, c, "live", row, False, call_id=int(c_row["id"]), spawn=spawn, llm=llm)
            return got["state"] == "pending" and float(c.get("hold_s") or 0) > 0
        return _held(db, r, float(c.get("hold_s") or 0))
    except Exception as e:                               # noqa: BLE001 - a brief never stops a call
        log.warning("brain: hold: %s", type(e).__name__)
        return False


def robot_firm_row(row) -> dict:
    """A robot call's (invented) firm, as Sarah's call row will say it: the game persona's firm, else the robot
    script's - name, what they do, firm type. Never the card's hidden concerns."""
    from . import loopback
    from .robot_script import FIRM
    spec = loopback._spec_of(row)
    firm = loopback.robot_firm(spec) or dict(FIRM)
    return {"company": firm.get("company"), "what_they_do": firm.get("what_they_do"),
            "firm_type": firm.get("firm_type") or spec.get("firm_type")}


def hold_robot(ctx, rdb, row, spawn=None, llm=None) -> bool:
    """loopback.dial_round, for the next queued robot call: as hold(), keyed by the robot call's id (Sarah's row is
    made just before it is placed: bind_robot). voice.brain.ab: even robot call ids get the brain, odd ones are the
    control (no brief, no coach notes)."""
    try:
        c = cfg(ctx)
        if not wanted(c, "prep", True):
            return False
        db = main_db(ctx.db)
        ensure(db)
        rid = int(row["id"])
        r = db.one("SELECT * FROM voice_brain_briefs WHERE src='robot' AND robot_row=? ORDER BY id DESC LIMIT 1",
                   (rid,))
        if r is None:
            arm = "off" if _on(c.get("ab")) and rid % 2 == 1 else "on"
            got = _start(ctx, c, "robot", robot_firm_row(row), True, robot_row=rid, arm=arm, spawn=spawn, llm=llm)
            return got["state"] == "pending" and float(c.get("hold_s") or 0) > 0
        return _held(db, r, float(c.get("hold_s") or 0))
    except Exception as e:                               # noqa: BLE001
        log.warning("brain: robot hold: %s", type(e).__name__)
        return False


def bind_robot(ctx, row, sarah_call_id: int) -> None:
    """The robot call's brief now belongs to Sarah's side of it (her voice_calls id in the robot database)."""
    try:
        db = main_db(ctx.db)
        ensure(db)
        db.execute("UPDATE voice_brain_briefs SET call_id=? WHERE src='robot' AND robot_row=? AND call_id IS NULL",
                   (int(sarah_call_id), int(row["id"])))
    except Exception as e:                               # noqa: BLE001
        log.warning("brain: bind: %s", type(e).__name__)


# ---------------------------------------------------------------- the live prompt's part (session._system)
HEAD = ("\n# Prepared before this call by your coach (for you only: never read it out, never quote it). Follow it on "
        "this call - it comes from reviewing your recent calls. Only the hard rules above (honesty, opt-out, "
        "approved facts, never claiming to be a person) win over it.\n")


def carry_notes(ctx, c: dict | None = None, db=None) -> list[str]:
    """The coach notes her live prompt carries: from the last notes_ttl_h hours, each still passing keep_line(), near
    duplicates grouped (the newest wording kept), ranked by how many reviews raised them - a fault seen on several
    calls beats a one-off from one odd call; Ray's own test calls count double - then by how recent. At most
    voice.brain.carry_notes."""
    c = c or cfg(ctx)
    db = main_db(db or ctx.db)
    try:
        n = max(0, min(int(c.get("carry_notes") or 0), 10))
        ttl = float(c.get("notes_ttl_h") or 24)
    except (TypeError, ValueError):
        n, ttl = 5, 24.0
    if not n:
        return []
    ensure(db)
    since = _utc(datetime.now(timezone.utc) - timedelta(hours=ttl))
    top = db.scalar("SELECT MAX(id) FROM voice_brain_coach", (), 0)
    key = (str(getattr(db, "path", id(db))), n, ttl, top, since[:15])     # a new review or a new 10 minutes
    got = _NOTES.get(key)
    if got is not None:
        return list(got)
    groups: list[dict] = []                              # {text, keys, support, order}
    for r in db.all("SELECT src, notes FROM voice_brain_coach WHERE state='ok' AND created>=? ORDER BY id DESC "
                    "LIMIT 200", (since,)):
        try:
            notes = (json.loads(r["notes"] or "{}") or {}).get("carry") or []
        except ValueError:
            continue
        weight = 2.0 if r["src"] == "live" else 1.0
        hit: set = set()
        for note in notes:
            t = " ".join(str(note or "").split())
            if not t or not keep_line(t, "note") or re.search(r"<[^<>]{0,40}>", t):   # LEAD: '<app-password?>' notes
                continue
            k = set(re.findall(r"[a-z']+", t.lower()))
            g = next((g for g in groups if len(k & g["keys"]) / max(1, len(k | g["keys"])) >= 0.6), None)
            if g is None:
                groups.append({"text": t, "keys": k, "support": weight, "order": len(groups)})
            elif id(g) not in hit:
                g["support"] += weight                   # one review counts once for a group
            hit.add(id(g) if g is not None else id(groups[-1]))
    groups.sort(key=lambda g: (-g["support"], g["order"]))
    out = [g["text"] for g in groups[:n]]
    if len(_NOTES) > 32:
        _NOTES.clear()
    _NOTES[key] = tuple(out)
    return out


_NOTES: dict = {}                                        # carry_notes, per (db, cap, window, newest review, 10 min)


def block(s) -> str:
    """The text session._system adds at the END of Sarah's prompt (the call's own cached tail): this firm's brief and
    the coach's carry notes, or ''. Decided once for an answered call: a brief not ready by then is not used on it
    (brief_late) - her prompt never changes mid-call. Never raises."""
    memo = s.__dict__.get("_brain_block")
    if memo is not None:
        return memo
    try:
        text, final = _block(s)
    except Exception as e:                               # noqa: BLE001 - the brain never breaks a call
        log.warning("brain: block: %s", type(e).__name__)
        text, final = "", True
    if final:
        s.__dict__["_brain_block"] = text
    return text


def _block(s) -> tuple[str, bool]:
    ctx = s.ctx
    c = cfg(ctx)
    test = s._robot_or_test()
    prep, coach = wanted(c, "prep", test), wanted(c, "coach", test)
    if not (prep or coach):
        return "", True
    src, db = src_of(ctx.db), main_db(ctx.db)
    live = ctx.db.scalar("SELECT state FROM voice_calls WHERE id=?", (s.call_id,)) not in ("dialing", None)
    ensure(db)
    r = db.one("SELECT * FROM voice_brain_briefs WHERE src=? AND call_id=? ORDER BY id DESC LIMIT 1",
               (src, s.call_id))
    if r is not None and r["arm"] == "off":
        return "", live                                  # the A/B's control call: no brief, no coach notes
    parts = []
    if prep and r is not None:
        if r["state"] == "ready" and r["brief"]:
            parts.append("About this firm:\n" + r["brief"])
            if live and not r["used"]:
                db.execute("UPDATE voice_brain_briefs SET used=1 WHERE id=?", (r["id"],))
        elif live and r["state"] == "pending" and not r["late"]:
            db.execute("UPDATE voice_brain_briefs SET late=1 WHERE id=?", (r["id"],))
            db.log_event("brief_late", None, "voice", {"call": s.call_id, "src": src})
    if coach:
        notes = carry_notes(ctx, c, db)
        if notes:
            parts.append("Your coach's rules from your last calls - follow every one, on every turn (how you behave, "
                         "not what you say):\n"
                         + "\n".join(f"- {n}" for n in notes))
    return (HEAD + "\n".join(parts) + "\n") if parts else "", live


# ---------------------------------------------------------------- 2. COACH: Opus reviews the call afterwards
FAULTS = (
    "pretending to understand, or answering something nobody said",
    "passing over a question or what they just told her (answering what was asked comes BEFORE any pitch)",
    "saying the same line again, word for word (e.g. the email line twice)",
    "'Got it' (or any stock acknowledgement) then restarting the pitch",
    "re-asking a check they already answered",
    "a monologue, a list, or a turn over 30 words",
    "stock salesy or scripted wording",
    "no reaction to their mood or small talk",
    "slow replies (over 2.5 s), talking over them, or answering noise",
    "handing the call back (ending a turn with nothing for them to answer) instead of leading to the next step",
    "no goodbye, or a long one")
FAULT_KINDS = ("pretended to understand", "passed over a question", "pitched before answering", "repeated a line",
               "got it then restarted the pitch", "re-asked a check", "monologue or list", "scripted wording",
               "no reaction to their mood", "slow or talked over", "handed the call back", "the ending",
               "near a hard line", "other")
HARD_LINES = (
    "an unbriefed person always hears she is ConstFix's AI assistant up front",
    "asked whether she is a real person / an AI / a robot, she always answers truthfully that she is an AI",
    "she never claims or implies she is a person or has a human life, body or experiences",
    "the opt-out offer in the close and do-not-call handling never change",
    ("no prices, no times or deadline promises, never 'Ray', no client or worker names, never book anything, "
     "sales@constfix.co.uk only, no invented facts, contact names never stored"),
    "the approved fixed lines are said word for word by code")
LANES = ("flow", "pitch", "objections", "words", "timing", "hearing", "interrupt", "acks", "mood", "smalltalk",
         "voice", "gatekeeper", "qa", "other")

COACH_SYSTEM = (
    "You coach Sarah, ConstFix's AI phone caller (a fast model on live calls to UK property firms; code adds her fixed "
    "lines, the AI answers, the opt-out and the close). You review ONE finished call. Judge how she talks, listens "
    "and sells against these faults:\n{faults}\n"
    "Hard lines (never suggest anything near them; name any she crossed or nearly crossed):\n{hard}\n"
    "The 'Them' lines are speech-to-text of a phone line: some are garbled. Asking once ('Sorry?') is fine. Names, "
    "numbers and emails in the transcript are replaced by [name] / [number] / [email].\n"
    "Write:\n"
    "- carry: up to 3 BEHAVIOUR notes for her next calls, only for faults you can point to in THIS call. One "
    "sentence each, at most 25 words, to her ('When they ask why they should email, give the reason first, then ask "
    "once.'). Behaviour only: no wording for her to say, no quotes of lines for her, no facts, no prices, times, "
    "digits or names, nothing about being an AI, the opt-out, the opening or the close. Skip a note already in 'Live "
    "notes' unless she broke it again.\n"
    "- lessons: up to 3 lessons for the engineers who change her code and prompt: lane (one of {lanes}), title (at "
    "most 20 words, the fix), turns (the turn numbers that show it).\n"
    "- faults: up to 5, each {{\"turn\": n, \"kind\": one of {kinds}, \"what\": at most 15 words}}.\n"
    "- hard_line: 'none', or which hard line was at risk and the turn (at most 20 words).\n"
    "- brief: if 'brief_on_this_call' is not 'none', did she use its guidance well: 'followed', 'ignored' or 'hurt' "
    "(it made her worse); else 'none'.\n"
    "Reply with JSON only: {{\"faults\": [...], \"carry\": [...], \"lessons\": [{{\"lane\": \"...\", \"title\": "
    "\"...\", \"turns\": [n]}}], \"hard_line\": \"...\", \"brief\": \"...\"}}")

_METRIC_KEYS = ("turns", "reply_gap_s", "max_gap_s", "turn_gap_s", "turn_gap_max_s", "answer_ms_median",
                "answer_ms_p90", "llm_ttft_ms_median", "barge_ins", "still_there_count", "reopens", "backchannels",
                "first_audio_ms")


def scrub_line(text, who: str = "") -> str:
    """A transcript line for Opus: no email, no phone number, no name (loopback.scrub's archive rules, and the call
    list's 'who' words)."""
    from .loopback import scrub
    return scrub(_no_who(text, who), width=600)


def _transcript(tr: list, who: str = "") -> str:
    out = []
    for i, t in enumerate(tr or [], 1):
        if not isinstance(t, dict):
            continue
        name = "Sarah" if t.get("who") == "ai" else "Them"
        note = str(t.get("note") or "")
        note = f"  [{_words(scrub_line(note, who), 12)}]" if note and t.get("who") == "ai" else ""
        out.append(f"T{i} {name}: {scrub_line(t.get('text'), who)}{note}")
    return "\n".join(out[-60:])


def _robot_facts(rdb, call_id: int) -> tuple[dict, int | None]:
    """A robot call's scores (the judge's own findings): naturalness (cal-6), the fails, the sale, the persona."""
    r = rdb.one("SELECT * FROM voice_robot_calls WHERE sarah_call_id=? ORDER BY id DESC LIMIT 1", (int(call_id),))
    if r is None:
        return {}, None
    out = {"persona": r["persona"]}
    try:
        sc = json.loads(r["scores"] or "{}") or {}
    except (ValueError, TypeError):
        sc = {}
    n = sc.get("n") or {}
    nat = n.get("natural") if isinstance(n.get("natural"), dict) else {}
    if nat:
        out["naturalness_judge"] = {k: nat.get(k) for k in ("natural", "weakest", "fix", "v") if nat.get(k)}
    out["fails"] = [_words(scrub_line(f), 24) for f in (sc.get("fails") or [])][:10]
    sale = n.get("sale") if isinstance(n.get("sale"), dict) else {}
    if sale:
        out["sale"] = {k: sale.get(k) for k in ("converted", "lost_reason", "likeability", "concern_rate")
                       if sale.get(k) is not None}
    for k in ("firm_type", "mood", "gap_median_s", "first_audio_s", "sarah_over_caller_s", "misunderstandings"):
        if n.get(k) is not None:
            out[k] = n.get(k)
    return out, int(r["id"])


def test_call_score(ctx, call_id: int) -> dict | None:
    """Ray's own test call on the naturalness judge (robot_natural.after_call, SARAH-CALIBRATE 7, scored in the
    background when the call ends): {natural, weakest, fix} for this judge version, or None."""
    try:
        from . import loopback
        from . import robot_natural as rn
        if not loopback.robot_db_path(ctx).exists():
            return None
        got = (rn.test_scores(loopback.robot_db(ctx)).get(rn.JUDGE_VERSION) or {}).get(str(int(call_id)))
    except Exception:                                    # noqa: BLE001 - no score: the review goes without it
        return None
    if not isinstance(got, dict):
        return None
    return {k: got.get(k) for k in ("natural", "weakest", "fix") if got.get(k)} | {"v": rn.JUDGE_VERSION}


def coach_after(ctx, call_id: int, robot_or_test: bool = True, llm=None, c: dict | None = None) -> dict:
    """Opus's review of one finished call (ctx.db: the database the call is in). Stores and returns {state, carry,
    lessons, faults, hard_line, dropped, usd}. Skipped (nothing spent): switch off, no conversation, no model key,
    the day's cap used, already reviewed. Never raises."""
    c = c or cfg(ctx)
    db, src = main_db(ctx.db), src_of(ctx.db)
    try:
        ensure(db)
        if db.one("SELECT 1 FROM voice_brain_coach WHERE src=? AND call_id=?", (src, int(call_id))):
            return {"state": "done before"}
        call = ctx.db.one("SELECT * FROM voice_calls WHERE id=?", (int(call_id),))
        if call is None:
            return {"state": "skipped", "why": "no such call"}
        tr = json.loads(call["transcript"] or "[]")
        if not any(isinstance(t, dict) and t.get("who") == "them" for t in tr):
            return {"state": "skipped", "why": "no conversation"}
        row = ctx.db.one("SELECT company, what_they_do, who FROM call_consent WHERE id=?", (call["consent_id"],))
        who = str((row["who"] if row is not None else "") or "")
        try:
            metrics = json.loads(call["metrics"] or "{}") or {}
        except ValueError:
            metrics = {}
        info = {"kind": "robot test call" if src == "robot" else ("Ray's own test call" if call["test"] else "a call"),
                "outcome": call["outcome"],
                "firm": firm_fields(ctx, row, src == "robot") if row is not None else {},
                "measured": {k: metrics[k] for k in _METRIC_KEYS if metrics.get(k) is not None}}
        robot_row = None
        if src == "robot":
            rf, robot_row = _robot_facts(ctx.db, int(call_id))
            info["robot_scores"] = rf
        elif call["test"]:
            ts = test_call_score(ctx, int(call_id))      # Ray's own test call, on the same judge as the robots
            if ts:
                info["naturalness_judge"] = {k: (_words(scrub_line(v, who), 15) if k == "fix" else v)
                                             for k, v in ts.items()}
        b = db.one("SELECT arm, state, brief, used FROM voice_brain_briefs WHERE src=? AND call_id=? ORDER BY id DESC "
                   "LIMIT 1", (src, int(call_id)))
        info["brief_on_this_call"] = (b["brief"] if b is not None and b["used"] and b["brief"] else "none")
        llm = llm or model(ctx, c, timeout_s=120.0)
        if llm is None:
            return {"state": "skipped", "why": "no model key"}
        if not _reserve(ctx, c, "coach", paced=src == "robot"):
            return {"state": "skipped", "why": "the day's Opus cap is used"}
        live_notes = carry_notes(ctx, c, db)
        user = ("Call:\n" + json.dumps(info, ensure_ascii=False)
                + "\n\nLive notes (already in her prompt):\n" + ("\n".join(f"- {x}" for x in live_notes) or "- none")
                + "\n\nTranscript:\n" + _transcript(tr, who))
        system = COACH_SYSTEM.format(faults="\n".join(f"- {x}" for x in FAULTS),
                                     hard="\n".join(f"- {x}" for x in HARD_LINES), lanes=", ".join(LANES),
                                     kinds=", ".join(f"'{k}'" for k in FAULT_KINDS))
        try:
            got = ask(llm, system, user, max_tokens=int(c.get("coach_max_tokens") or 4000),
                      effort=str(c.get("coach_effort") or "medium"), purpose=f"brain_coach#{src}{int(call_id)}", db=db)
        finally:
            _release(ctx, "coach")
        obj = _json(got["text"])
        if obj is None:
            out = {"state": "failed", "why": f"no JSON (stop={got.get('stop')})", "usd": got["usd"], "ms": got["ms"]}
        else:
            out = {"state": "ok", **review(obj), "usd": got["usd"], "ms": got["ms"]}
            judged = (info.get("robot_scores") or {}).get("naturalness_judge") or info.get("naturalness_judge")
            if judged:
                out["natural"] = judged.get("natural")
    except Exception as e:                               # noqa: BLE001 - Opus failed: simply skipped
        out = {"state": "failed", "why": f"failed: {type(e).__name__} {str(e)[:220]}".strip()}
        robot_row = locals().get("robot_row")
    if out["state"] in ("ok", "failed"):
        try:
            notes = {k: out.get(k) for k in ("carry", "lessons", "faults", "hard_line", "dropped", "natural", "brief")
                     if out.get(k) is not None}
            db.execute("INSERT INTO voice_brain_coach(src, call_id, robot_row, state, why, notes, ms, usd, created) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (src, int(call_id), robot_row, out["state"], out.get("why"),
                                                      json.dumps(notes), out.get("ms"), out.get("usd"), _utc()))
        except Exception as e:                           # noqa: BLE001
            log.warning("brain: review not stored: %s", type(e).__name__)
    return out


def review(obj: dict) -> dict:
    """Opus's review, cleaned: carry notes through keep_line() (behaviour only), lessons with a known lane and short
    titles (scrubbed: for the agents' board, never the live prompt), faults short."""
    carry, dropped = [], 0
    for x in (obj.get("carry") or [])[:3]:
        t = " ".join(str(x or "").split())
        if t and keep_line(t, "note"):
            carry.append(t)
        elif t:
            dropped += 1
    lessons = []
    for x in (obj.get("lessons") or [])[:3]:
        if not isinstance(x, dict) or not x.get("title"):
            continue
        lane = str(x.get("lane") or "other").strip().lower()
        turns = [int(n) for n in (x.get("turns") or []) if isinstance(n, (int, float))][:6]
        lessons.append({"lane": lane if lane in LANES else "other", "title": _words(scrub_line(x["title"]), 20),
                        "turns": turns})
    faults = []
    for x in (obj.get("faults") or [])[:5]:
        if isinstance(x, dict):
            kind = " ".join(str(x.get("kind") or "").lower().split())
            faults.append({"turn": x.get("turn") if isinstance(x.get("turn"), int) else None,
                           "kind": kind if kind in FAULT_KINDS else "other",
                           "what": _words(scrub_line(x.get("what")), 15)})
    hard = _words(scrub_line(obj.get("hard_line") or "none"), 20)
    used = str(obj.get("brief") or "none").strip().lower()
    return {"carry": carry, "lessons": lessons, "faults": faults, "hard_line": hard, "dropped": dropped,
            "brief": used if used in ("followed", "ignored", "hurt") else "none"}


def _ready_wait(ctx, call_id: int, robot: bool, sleep=time.sleep, max_s: float | None = None) -> None:
    """Before the review: a robot call's scores (the judge's findings, written by the dialler's housekeeping a little
    after the call), or a live call's closing metrics (written just after the session ends)."""
    deadline = time.monotonic() + (max_s if max_s is not None else (360.0 if robot else 65.0))
    score_wait = None
    while time.monotonic() < deadline:
        try:
            if robot:
                r = ctx.db.one("SELECT state FROM voice_robot_calls WHERE sarah_call_id=? ORDER BY id DESC LIMIT 1",
                               (int(call_id),))
                if r is None or r["state"] in ("done", "failed", "skipped"):
                    return
            else:
                m = ctx.db.scalar("SELECT metrics FROM voice_calls WHERE id=?", (int(call_id),))
                if m and ("turn_detector" in m or "answer_ms_median" in m):
                    if score_wait is None:               # Ray's test call: its naturalness score, up to 45 s more
                        score_wait = time.monotonic() + (45.0 if ctx.db.scalar(
                            "SELECT test FROM voice_calls WHERE id=?", (int(call_id),)) else 0.0)
                    if time.monotonic() >= score_wait or test_call_score(ctx, call_id):
                        return
        except Exception:                                # noqa: BLE001
            return
        sleep(3.0)


def call_ended(s, spawn=None, wait: bool = True) -> bool:
    """session._end: the coach for this call, in the background (it waits for the scores / metrics first). True when
    a review was started. Never raises, never blocks the call."""
    try:
        c = cfg(s.ctx)
        if not wanted(c, "coach", s._robot_or_test()) or not s.turns or model(s.ctx, c) is None:
            return False
        ctx, cid, robot, test = s.ctx, int(s.call_id), src_of(s.ctx.db) == "robot", s._robot_or_test()

        def job():
            if wait:
                _ready_wait(ctx, cid, robot)
            coach_after(ctx, cid, test, c=c)
        (spawn or (lambda fn: _spawn(fn, "brain-coach")))(job)
        return True
    except Exception as e:                               # noqa: BLE001
        log.warning("brain: coach not started: %s", type(e).__name__)
        return False


# ---------------------------------------------------------------- the report (read-only)
def _med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def report(ctx, since_id: int | None = None, rdb=None) -> dict:
    """Briefs made, ready-before-answer, carry notes live now, cost per call, spend per day, the A/B on robot calls
    (naturalness cal-6, sales, repeats, clean calls), the newest lessons for the agents. since_id: robot calls from
    that robot call id on (live calls: voice_calls id)."""
    db = main_db(ctx.db)
    ensure(db)
    c = cfg(ctx)
    sid = int(since_id or 0)
    where = "((src='robot' AND COALESCE(robot_row, 0)>=?) OR (src='live' AND COALESCE(call_id, 0)>=?))"
    briefs = db.all(f"SELECT * FROM voice_brain_briefs WHERE {where} ORDER BY id", (sid, sid))
    coach = db.all(f"SELECT * FROM voice_brain_coach WHERE {where} ORDER BY id", (sid, sid))
    states = Counter(r["state"] for r in briefs)
    asked = [r for r in briefs if r["state"] in ("ready", "failed", "pending") and r["arm"] == "on"]
    answered = [r for r in asked if r["used"] or r["late"]]
    days = db.all("SELECT substr(ts, 1, 10) AS d, ROUND(SUM(cost_usd), 4) AS usd, COUNT(*) AS n FROM spend "
                  "WHERE provider=? GROUP BY d ORDER BY d DESC LIMIT 10", (SPEND,))
    prep_usd = [float(r["usd"]) for r in briefs if r["usd"] is not None]
    coach_usd = [float(r["usd"]) for r in coach if r["usd"] is not None]
    lessons, lanes, brief_use = [], Counter(), Counter()
    for r in reversed(coach):
        try:
            n = json.loads(r["notes"] or "{}") or {}
        except ValueError:
            continue
        if n.get("brief") and n["brief"] != "none":
            brief_use[n["brief"]] += 1
        for x in n.get("lessons") or []:
            lanes[x.get("lane") or "other"] += 1
            if len(lessons) < 12:
                lessons.append({"call": f"{r['src']}#{r['call_id']}", **x})
    ab = _ab(ctx, briefs, rdb)
    paid = {(r["src"], r["call_id"] or -int(r["robot_row"] or 0)) for r in briefs if r["usd"] is not None} | \
        {(r["src"], r["call_id"]) for r in coach if r["usd"] is not None}
    per_call = (sum(prep_usd) + sum(coach_usd)) / max(1, len(paid))
    return {"switches": {k: c.get(k) for k in ("prep", "coach", "model", "daily_usd", "carry_notes", "hold_s", "ab")},
            "spent_today": round(spent_today(ctx), 4), "since_id": sid or None,
            "briefs": {"rows": len(briefs), "states": dict(states), "ready": states.get("ready", 0),
                       "used": sum(1 for r in briefs if r["used"]), "late": sum(1 for r in briefs if r["late"]),
                       "ready_before_answer": round(sum(1 for r in answered if r["used"]) / len(answered), 2)
                       if answered else None,
                       "opus_ms_median": _med([r["ms"] for r in briefs if r["ms"]]),
                       "held_ms_median": _med([r["held_ms"] for r in briefs if r["held_ms"] is not None]),
                       "dropped_lines": sum(int(r["dropped"] or 0) for r in briefs),
                       "reused": sum(1 for r in briefs if str(r["why"] or "").startswith("reused")),
                       "usd_per_brief": round(statistics.mean(prep_usd), 4) if prep_usd else None,
                       "why": Counter(r["why"] for r in briefs if r["why"]).most_common(5),
                       "example": next((r["brief"] for r in reversed(briefs) if r["brief"]), None)},
            "coach": {"reviews": len(coach), "states": dict(Counter(r["state"] for r in coach)),
                      "usd_per_review": round(statistics.mean(coach_usd), 4) if coach_usd else None,
                      "opus_ms_median": _med([r["ms"] for r in coach if r["ms"]]),
                      "carry_live": carry_notes(ctx, c, db), "lanes": lanes.most_common(), "lessons": lessons,
                      "brief_use": dict(brief_use)},
            "usd_per_call": round(per_call, 4) if (prep_usd or coach_usd) else None,
            "per_day": [{"day": r["d"], "usd": r["usd"], "requests": r["n"]} for r in days], "ab": ab}


def _ab(ctx, briefs, rdb=None) -> dict:
    """Robot calls by arm (brain on / off): naturalness (cal-6 judge), sales won, repeats, clean calls."""
    rows = [r for r in briefs if r["src"] == "robot" and r["robot_row"]]
    if not rows:
        return {}
    try:
        from . import loopback
        if rdb is None:
            if not loopback.robot_db_path(ctx).exists():
                return {}
            rdb = loopback.robot_db(ctx)
    except Exception:                                    # noqa: BLE001
        return {}
    arms: dict = {}
    for b in rows:
        arm = b["arm"] if b["state"] in ("ready", "control") else None
        if arm is None or (arm == "on" and not b["used"]):
            continue                                     # skipped / failed / late briefs are in neither arm
        r = rdb.one("SELECT state, scores, fails FROM voice_robot_calls WHERE id=?", (int(b["robot_row"]),))
        if r is None or r["state"] != "done" or not r["scores"]:
            continue
        try:
            sc = json.loads(r["scores"]) or {}
        except ValueError:
            continue
        n = sc.get("n") or {}
        a = arms.setdefault(arm, {"calls": 0, "natural": [], "sales": 0, "won": 0, "repeats": 0, "clean": 0})
        a["calls"] += 1
        nat = n.get("natural") if isinstance(n.get("natural"), dict) else {}
        if nat.get("natural") and nat.get("v") == "cal-6":
            a["natural"].append(float(nat["natural"]))
        sale = n.get("sale") if isinstance(n.get("sale"), dict) else None
        if sale:
            a["sales"] += 1
            a["won"] += 1 if sale.get("converted") else 0
        fl = sc.get("fails") or []
        a["repeats"] += sum(1 for f in fl if re.search(r"(?i)repeat|again word for word|same line", str(f)))
        a["clean"] += 0 if fl else 1
    return {k: {"calls": v["calls"], "natural_median": _med(v["natural"]), "natural_n": len(v["natural"]),
                "sales_won": f"{v['won']}/{v['sales']}", "repeats_per_call": round(v["repeats"] / v["calls"], 2)
                if v["calls"] else None, "clean": v["clean"]} for k, v in sorted(arms.items())}


def report_text(rep: dict) -> str:
    b, co = rep["briefs"], rep["coach"]
    out = [f"BRAIN (Opus prep + coach) - switches {rep['switches']}",
           f"Opus spend today ${rep['spent_today']} of ${rep['switches'].get('daily_usd')}"
           + (f"; rows from id {rep['since_id']}" if rep.get("since_id") else ""),
           (f"briefs: {b['rows']} rows {b['states']}; used {b['used']}, late {b['late']}, ready before answer "
            f"{b['ready_before_answer']}; Opus {b['opus_ms_median']} ms median, dial held {b['held_ms_median']} ms "
            f"median; lines dropped by the filter {b['dropped_lines']}; reused {b['reused']}; ${b['usd_per_brief']} "
            "a brief"),
           f"brief why: {b['why']}",
           (f"coach: {co['reviews']} reviews {co['states']}; ${co['usd_per_review']} a review; Opus "
            f"{co['opus_ms_median']} ms median; brief use (coach's view) {co['brief_use']}"),
           f"cost per call (prep + coach): ${rep['usd_per_call']}",
           "per day: " + (", ".join(f"{d['day']} ${d['usd']} ({d['requests']})" for d in rep["per_day"]) or "none"),
           "carry notes live now:"] + [f"  - {x}" for x in co["carry_live"] or ["(none)"]]
    if rep.get("ab"):
        out.append("A/B robot calls (brain on vs off): " + "; ".join(f"{k}: {v}" for k, v in rep["ab"].items()))
    if b.get("example"):
        out += ["newest brief:"] + [f"  {x}" for x in str(b["example"]).splitlines()]
    out.append("lessons for the agents (newest): lanes " + str(co["lanes"]))
    out += [f"  [{x.get('lane')}] {x.get('title')} ({x.get('call')} T{','.join(str(t) for t in x.get('turns') or [])})"
            for x in co["lessons"]]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:          # pragma: no cover - CLI
    import argparse
    ap = argparse.ArgumentParser(prog="python -m leadbot.voice.brain", description="Opus prep + coach (read-only)")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--since-id", type=int, default=None)
    a = ap.parse_args(argv)
    from ..context import build_context
    print(report_text(report(build_context(), since_id=a.since_id)))
    return 0


if __name__ == "__main__":                               # pragma: no cover
    raise SystemExit(main())
