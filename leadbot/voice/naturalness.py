"""How Sarah sounds natural on a call (B4, 16 Dec; Ray 23:31: on his own test calls it should be hard to tell the caller
is automated - a QUALITY target only: the always-rules in script.py / session.py are unchanged - truth when asked, no
personal life or job title, no prices, the PECR close).

Pure pieces, unit-tested without Pipecat or Twilio:
  - split_sentences(): the model's streamed words -> whole sentences, each checked (script.check_reply) and spoken as
    soon as it is complete (the first sentence is heard while the model is still writing the rest);
  - FillerPolicy: an occasional short, neutral acknowledgement ('Right.', 'Okay.') said at once while the model
    thinks - never two turns running, never before a fixed line (the truth, the close ...), about one turn in four;
  - Backchannel: 'Mm.', 'Yeah.', 'Right.' while the caller talks for a while (SIP line only: Twilio's
    ConversationRelay sends us the caller's words only when they stop);
  - pipeline_settings(): the speech settings (limits voice.*) - barge-in on (the caller can interrupt: Sarah stops
    within ~300 ms: VAD start <= 0.2 s), a short end-of-turn pause, the speech-to-text model, the voice;
  - Latency: per-turn timings (ms) for voice_calls.metrics and the test-call report. No audio is stored (unless
    limits voice.record, which stays false).
"""
from __future__ import annotations

import random
import re
import time

# lead 16 Dec 23:31: the most natural British female voice on each transport (limits voice.tts_voice /
# voice.twilio_voice). Piper en_GB 'cori' (high quality model); 'en_GB-cori-medium' is the faster fallback if the
# CPU can't keep the first-audio target. Twilio ConversationRelay: Amazon Polly 'Amy' (British English, generative).
DEFAULTS = {"tts_voice": "en_GB-cori-high", "stt_model": "base.en", "vad_start_s": 0.2, "vad_stop_s": 0.7,
            "fillers": 0.25, "backchannels": True, "twilio_tts_provider": "Amazon", "twilio_voice": "Amy-Generative",
            "first_audio_target_ms": 800, "tts_provider": "auto",
            # STT-LATENCY 17 Dec (Ray's call 7: 9 'Mm, okay.' clips in 14 turns sounded canned): the acknowledgement
            # plays only if nothing is ready this long after the caller's last sound, and at most 1 turn in ack_every
            "ack_at_s": 1.2, "ack_every": 3,
            # SARAH-TIMING 18 Dec: ... at ack_slow_at_s while a slow model (Opus 5.5: ~1.7 s to first words) thinks
            "ack_slow_at_s": 0.8,
            # SARAH-TIMING 18 Dec: a carried-on sound whose words never come holds her answer this long at most
            "carry_nowords_s": 0.9,
            # DEEPGRAM-STT 17 Dec: hearing the caller - hearing.py. stt_provider auto | scribe | deepgram | whisper
            # (auto: ElevenLabs Scribe v2 Realtime on the ElevenLabs key -> Deepgram only with its own key -> whisper);
            # stt_endpointing 'vad' (the VAD's stop ends the turn); one monthly cap for hosted hearing
            "stt_provider": "auto", "scribe_model": "scribe_v2_realtime", "scribe_language": "en",
            "deepgram_model": "nova-3", "deepgram_language": "en-GB", "deepgram_endpointing_ms": 300,
            "stt_endpointing": "vad", "stt_monthly_cap_gbp": 10, "usd_gbp": 0.79,
            "cartesia_voice": "79a125e8-cd45-4c13-8a67-188112f4dd22",     # Cartesia 'British Lady'
            "elevenlabs_voice": "LZAcK8Cx5QjdQhfBsJQZ",                    # ElevenLabs 'Grace' (British, conversational)
            "elevenlabs_model": "eleven_v4_turbo",                        # 17 Dec: expressive; else flash v2.5
            "deepgram_voice": "aura-2-pandora-en",                        # Deepgram Aura-2 'Pandora' (British)
            # HUMAN-B 17 Dec (Ray 09:42: 'really robotic'): ElevenLabs voice settings for a natural phone voice -
            # a little less stable than the default 0.5 = more expressive; style 0 keeps latency down
            "elevenlabs_stability": 0.4, "elevenlabs_similarity": 0.75, "elevenlabs_style": 0.0,
            "elevenlabs_speaker_boost": True, "elevenlabs_speed": 1.0,
            "speak_normalise": True,                                      # speak_text() before the voice
            # SMART-TURN 17 Dec: the end of the caller's turn - 'smart' = Pipecat's Smart Turn v3 (a small local model
            # that hears whether a sentence is finished) decides once the VAD hears a short pause (smart_vad_stop_s);
            # a turn never waits more than turn_cap_s of silence. 'vad' = the plain 0.7 s pause (vad_stop_s).
            "turn_detector": "smart", "smart_vad_stop_s": 0.25, "turn_cap_s": 1.5,
            # LATENCY 17 Dec: Scribe's words go on the moment they arrive after the turn's end; a bare reaction first
            # ('Right.') waits at most reaction_join_s for the sentence after it (said in one breath)
            "stt_flush_at_once": True, "reaction_join_s": 0.3, "short_answer_s": 0.6, "short_nowords_s": 0.9,
            "short_voice_s": 0.8, "stt_trim": True,
            # SARAH-TIMING 17 Dec: the callee's greeting before the opening ends after this much silence (<= 2 s of voice)
            "greet_pause_s": 0.5, "greet_voice_s": 2.0}
# HUMAN-B 17 Dec: British female ElevenLabs voices Ray can pick by name (limits voice.elevenlabs_voice: a name below or
# a voice id). Grace is the default since 17 Dec (Ray: 'the most humanly'): casual, calm, clear and one of the most
# used British conversational voices in the Voice Library. Lily / Alice are ElevenLabs 'default' voices (ElevenLabs:
# default voices are replaced by Infinity voices and expire 31 Dec 2026); the others are Voice Library voices that sit
# in 'My Voices' on Ray's ElevenLabs account first. A voice the key can't use falls back to Lily (agent.eleven_pick),
# so a wrong pick never silences Sarah.
ELEVENLABS_VOICES = {
    "lily": "pFZP5JQG7iQjIQuC4Bku",      # default voice: British, calm, narration (live until 17 Dec; the fallback)
    "alice": "Xb7hH8MSUJpSbSDYk0k2",     # default voice: British, confident, news
    "grace": "LZAcK8Cx5QjdQhfBsJQZ",     # library: British, casual, calm, clear - conversational (THE DEFAULT)
    "ophelia": "YCMgeo2Dvws6xwm7kQNN",   # library: clear British customer-support voice
    "olivia": "hirW4m9pmnP4XSEykXGe",    # library: British, conversational, pleasant
    "ella": "kzu3kyvzVxdPA7NdrgD7",      # library: British, friendly, warm, articulate
    # RESEARCH-3 17 Dec (Ray on ElevenLabs Creator: library voices work through the API) - to A/B against Grace
    "lucy": "lcMyyd2HUfFzxdCaC4Ta",      # library: British, 'Fresh & Casual'
    "georgia": "bGnz83yTAb7caZSC7BBz",   # library: Georgia K, British customer care
    "amelia": "ZF6FPAbjXT4488VcRRnw",    # library: British, young, conversational
}
ELEVENLABS_MODELS = ("eleven_flash_v2_5", "eleven_v4_turbo", "eleven_flash_v2", "eleven_multilingual_v2")


def elevenlabs_voice_id(name_or_id: str | None) -> str:
    """'grace' -> its id; an id stays an id; blank -> Lily."""
    v = str(name_or_id or "").strip()
    return ELEVENLABS_VOICES.get(v.lower(), v) or ELEVENLABS_VOICES["lily"]


def elevenlabs_voice_settings(cfg: dict | None) -> dict:
    """ElevenLabs voice_settings for a natural phone voice (limits voice.elevenlabs_*), clamped to the API's ranges."""
    c = settings(cfg)

    def num(k, lo, hi):
        try:
            return max(lo, min(hi, float(c[k])))
        except (TypeError, ValueError):
            return float(DEFAULTS[k])
    return {"stability": num("elevenlabs_stability", 0.0, 1.0), "similarity_boost": num("elevenlabs_similarity", 0.0, 1.0),
            "style": num("elevenlabs_style", 0.0, 1.0), "use_speaker_boost": bool(c["elevenlabs_speaker_boost"]),
            "speed": num("elevenlabs_speed", 0.7, 1.2)}


# ---------------------------------------------------------------- how Sarah SAYS the words (HUMAN-B 17 Dec)
# Applied only on the way to the voice (the transcript, the checks and the approved wording are unchanged): numbers,
# prices, dates, phone numbers and the name are spoken the way a Londoner says them, not read out symbol by symbol.
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
        "twelve": "twelfth"}


def num_words(n: int, a_hundred: bool = False) -> str:
    """British English: 120 -> 'one hundred and twenty' ('a hundred and twenty' with a_hundred), 1500 -> 'one
    thousand five hundred'. 0 <= n < 1,000,000."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _TENS[t] + ("-" + _ONES[o] if o else "")
    if n < 1000:
        h, r = divmod(n, 100)
        head = "a hundred" if (a_hundred and h == 1) else _ONES[h] + " hundred"
        return head + (" and " + num_words(r) if r else "")
    th, r = divmod(n, 1000)
    head = "a thousand" if (a_hundred and th == 1) else num_words(th) + " thousand"
    if not r:
        return head
    return head + (" and " if r < 100 else " ") + num_words(r)


def ordinal_words(n: int) -> str:
    """31 -> 'thirty-first', 2 -> 'second', 20 -> 'twentieth'."""
    w = num_words(n)
    last = re.split(r"[- ]", w)[-1]
    if last in _ORD:
        o = _ORD[last]
    elif last.endswith("y"):
        o = last[:-1] + "ieth"
    else:
        o = last + "th"
    return w[: len(w) - len(last)] + o


def _digits_spoken(group: str) -> str:
    return "-".join("oh" if d == "0" else _ONES[int(d)] for d in group)


_PHONE = re.compile(r"(?<![\w+])(?:\+44\s?\(?0?\)?\s?|0)\d{2,4}(?:[ -]?\d{3,4}){1,2}\b")
_MONEY = re.compile(r"£\s?(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d{2}))?(?!\d)")
_ORDINAL = re.compile(r"\b(\d{1,3})(?:st|nd|rd|th)\b", re.IGNORECASE)
_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_AMPM = re.compile(r"\b(1[0-2]|0?[1-9])(?:[.:]([0-5]\d))?\s?([ap])\.?m\b\.?", re.IGNORECASE)
_MONTHS = ("January February March April May June July August September October November December").split()
_MON = {m[:3].lower(): m for m in _MONTHS} | {"sept": "September"}
_DAYS = {d[:3].lower(): d for d in "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()} | {
    "tues": "Tuesday", "weds": "Wednesday", "thur": "Thursday", "thurs": "Thursday"}
_MONTH_RX = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|" \
            r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DAY_RX = r"(?:(mon|tues?|wed(?:s)?|thu(?:rs?)?|fri|sat|sun)(?:day|nesday|urday|rsday|sday)?\.?,?\s+)?"
_DATE_DM = re.compile(r"\b" + _DAY_RX + r"(?:the\s+)?([0-3]?\d)(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH_RX +
                      r"\b(?:\.(?=\s+[a-z0-9]))?(?:,?\s+((?:19|20)\d\d))?", re.IGNORECASE)
_DATE_NUM = re.compile(r"\b([0-3]?\d)/([01]?\d)/((?:19|20)?\d\d)\b")


def _phone_spoken(m: re.Match) -> str:
    raw = m.group(0)
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+44"):
        digits = "0" + digits[2:].lstrip("0")
    if not 10 <= len(digits) <= 11:
        return raw
    body = raw.removeprefix("+44")
    groups = [g for g in re.split(r"[ -]+", body.replace("(0)", "").replace("(", "").replace(")", "").strip()) if g]
    if raw.startswith("+44") and groups:
        groups[0] = "0" + groups[0].lstrip("0")
    if "".join(re.sub(r"\D", "", g) for g in groups) != digits or len(groups) < 2:
        groups = [digits[:3], digits[3:7], digits[7:]] if digits.startswith("02") else \
                 [digits[:5], digits[5:8], digits[8:]]
    return ", ".join(_digits_spoken(re.sub(r"\D", "", g)) for g in groups if g)


def _money_spoken(m: re.Match) -> str:
    pounds = int(m.group(1).replace(",", ""))
    pence = int(m.group(2)) if m.group(2) else 0
    if pounds >= 1_000_000:
        return m.group(0)
    words = num_words(pounds, a_hundred=True) + (" pound" if pounds == 1 else " pounds")
    if pence:
        words += " " + num_words(pence)
    return words


def _time_spoken(m: re.Match) -> str:
    h, mm = int(m.group(1)), int(m.group(2))
    if mm == 0 and h in (0, 12):
        return "midnight" if h == 0 else "midday"
    h12 = h % 12 or 12
    words = num_words(h12) + (" o'clock" if mm == 0 else " " + ("oh " + _ONES[mm] if mm < 10 else num_words(mm)))
    if h >= 13:                                   # 17:00 stays 5 p.m., never just 'five' (meaning unchanged)
        words = words.replace(" o'clock", "") + " p.m."
    return words


def year_words(y: int) -> str:
    """2026 -> 'twenty twenty-six', 2005 -> 'two thousand and five', 1999 -> 'nineteen ninety-nine'."""
    if 2000 <= y < 2010:
        return num_words(y)
    hi, lo = divmod(y, 100)
    return num_words(hi) + " " + ("hundred" if lo == 0 else ("oh " + _ONES[lo] if lo < 10 else num_words(lo)))


def _date_words(day: int, month: str, year=None, weekday=None) -> str | None:
    if not 1 <= day <= 31:
        return None
    words = "the " + ordinal_words(day) + " of " + month
    if weekday:
        words = weekday + " " + words
    if year:
        words += ", " + year_words(int(year))
    return words


def _date_dm(m: re.Match) -> str:
    wd = _DAYS.get((m.group(1) or "").lower()[:5]) or _DAYS.get((m.group(1) or "").lower()[:3])
    month = _MON.get(m.group(3).lower()[:4]) or _MON.get(m.group(3).lower()[:3])
    return _date_words(int(m.group(2)), month, m.group(4), wd) or m.group(0)


def _date_num(m: re.Match) -> str:
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if not 1 <= mo <= 12:
        return m.group(0)
    y = int(y) + (2000 if len(y) == 2 else 0)
    return _date_words(d, _MONTHS[mo - 1], y) or m.group(0)       # UK order: 21/12/2026 is the 21st of December


def _ampm_spoken(m: re.Match) -> str:
    h, mm = int(m.group(1)), int(m.group(2) or 0)
    words = num_words(h) + ("" if mm == 0 else " " + ("oh " + _ONES[mm] if mm < 10 else num_words(mm)))
    return words + (" a.m." if m.group(3).lower() == "a" else " p.m.")


# SARAH-VOICE 18 Dec: addresses, web addresses and postcodes the way a person reads them out. Real people say an email
# at about half their usual pace, with a small break in one gap in four or five (AIxBlock calls): one comma before the
# 'dot co dot uk' is that break (v4 has no speed setting; a comma is its pause).
_ADDR_SYM = {".": " dot ", "_": " underscore ", "-": " dash ", "+": " plus "}
_EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9][\w.+-]*)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_TLD = r"(?:co|org|gov|ac|ltd|me|net)\.uk|com|net|org|uk|io|london"
_WEB = re.compile(r"(?<![\w@.-])((?:www\.)?[A-Za-z0-9-]+)\.(" + _TLD + r")(?![\w-])((?:/[A-Za-z0-9-]+)*)/?",
                  re.IGNORECASE)
_SAID_EMAIL = re.compile(r"\b([\w]+) at ([\w-]+(?: dash [\w]+)*) dot (co dot uk|org dot uk|com|net|org)\b", re.IGNORECASE)
_POSTCODE = re.compile(r"\b([A-Z]{1,2})(\d{1,2}|\d[A-Z]) ?(\d)([A-Z]{2})\b")
_BRAND = re.compile(r"\bconstfix\b", re.IGNORECASE)


def _label_spoken(s: str) -> str:
    return " ".join("".join(_ADDR_SYM.get(c, c) for c in s).split())


def _email_spoken(m: re.Match) -> str:
    local, labels = m.group(1), m.group(2).split(".")
    return f"{_label_spoken(local)} at {_label_spoken(labels[0])}, dot {' dot '.join(labels[1:])}"


def _web_spoken(m: re.Match) -> str:
    name, tld = m.group(1), m.group(2)
    www = name.lower().startswith("www.")
    name = name[4:] if www else name
    path = "".join(" slash " + _label_spoken(p) for p in (m.group(3) or "").split("/") if p)
    return ("w w w dot " if www else "") + _label_spoken(name) + " dot " + " dot ".join(tld.lower().split(".")) + path


def _postcode_spoken(m: re.Match) -> str:
    """'WC2H 9JQ' -> 'W C two H, nine J Q'; 'SE16 4AB' -> 'S E sixteen, four A B' (letters one by one, numbers as
    words, a breath between the two halves)."""
    area, dist, sector, unit = m.groups()
    d = num_words(int(dist)) if dist.isdigit() else f"{_ONES[int(dist[0])]} {dist[1]}"
    return f"{' '.join(area)} {d}, {_ONES[int(sector)]} {' '.join(unit)}"


def _aliases(skip: tuple) -> list[tuple[str, str]]:
    """The Sarah UK dictionary's respellings (pronounce.RULES) said in the text itself - on v4's Text to Dialogue voice
    the dictionary is not attached, so 'CHAS' was read letter by letter. ConstFix has its own rule; VAT stays (both
    'vat' and 'V A T' are British); a word the attached dictionary covers (skip) is left to it."""
    from .pronounce import RULES
    return [(w, a) for w, a in RULES if w not in ("ConstFix", "Constfix", "VAT") and w not in skip]


# SARAH-VOICE lesson 3: a question the model ended with a full stop ('Could you tell me the one you use most often.')
# is read with a falling, statement tune - the voice only rises on '?'. A sentence that opens (after a reaction:
# 'Right, so ...') with a yes/no question ('could you', 'is that', 'have you') or a who/what/which/how question, or
# ends with a tag ('..., is that right.'), gets its '?' back. Rhetorical openers ('do you know what, ...', 'can I just
# say ...') and trailing-off '...' stay as they are. Only the voice gets this.
_Q_LEAD = (r"(?:\[[a-z ]{2,30}\]\s*)*(?:(?:right|okay|ok|so|and|but|sorry|great|lovely|brilliant|perfect|sure|yeah|"
           r"yes|no|oh|ah|well|um|uh|erm|then|just|quick one|got it|thanks|thank you|fair enough)\W+)*")
_AUX = (r"(?:could|would|can|do|does|did|is|are|was|were|have|has|will|shall|may|should|isn't|aren't|don't|doesn't|"
        r"didn't|haven't|hasn't|won't|wouldn't|couldn't|can't|shouldn't)")
_SUBJ = r"(?:you|we|i|it|that|this|there|they|he|she|your|the|someone|anyone|anybody|somebody|everyone)"
_RHETORIC = r"(?:just say|say|tell you|believe|know what|imagine|see what i mean)"
_YESNO = re.compile(r"(?i)^\W*" + _Q_LEAD + _AUX + r"\s+" + _SUBJ + r"\b(?!\s+" + _RHETORIC + r"\b)")
_WHQ = re.compile(r"(?i)^\W*" + _Q_LEAD + r"(?:(?:who|what|where|when|which|how|why)(?:'s|'re|\s+(?:is|are|was|were|"
                  r"do|does|did|can|could|would|will|should|has|have)\b)|(?:which|what)\s+(?!(?:we|i|you|they|he|she|it|that|"
                  r"this)\b)\w+\s+(?:is|are|do|does|did|"
                  r"would|should|can|could|will)\b|who\s+(?:\w+s|else)\b|how\s+(?:about|many|much|long|often)\b)")
_TAGQ = re.compile(r"(?i)^\W*(?:\S+\s+){2,}\S+,\s*(?:is that right|is that okay|is that alright|isn't it|is it|right|yeah|okay|alright|"
                   r"does that work|does that sound okay|does that make sense|don't you|aren't you|haven't you|do you)"
                   r"\s*\.$")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\[A-Z\"'])")
_IF_SHOULD = re.compile(r"(?i)^\W*should\s+(?:you|they|anyone)\s+(?:need|want|require|wish|have|like)\b")   # 'if


def question_tune(text: str) -> str:
    """Each sentence that is plainly a question but ends with '.' -> '?' (the words never change)."""
    out = []
    for s in _SENT_SPLIT.split(text):
        st = s.rstrip()
        if st.endswith(".") and not st.endswith("..") and not _IF_SHOULD.match(st) and (
                _YESNO.match(st) or _WHQ.match(st) or _TAGQ.search(st)):
            s = st[:-1] + "?" + s[len(st):]
        out.append(s)
    return " ".join(out)


def list_tune(text: str) -> str:
    """Lists the way they are said, not read off a page: bullet lines and semicolons become commas (each item gets its
    own rise), a slash between two words is said 'or' ('doors/windows'), brackets become a comma-break aside."""
    t = re.sub(r"\s*\n\s*(?:[-*\u2022]|\d+[.)])\s+", ", ", text)
    t = re.sub(r"\s*\n+\s*", " ", t)
    t = re.sub(r"\s*;\s+", ", ", t)
    t = re.sub(r"\b([A-Za-z]{3,})/([A-Za-z]{3,})\b", r"\1 or \2", t)
    t = re.sub(r"\s*\(([^()]{1,80})\)", r", \1,", t)
    t = re.sub(r":\s*,\s*", ": ", t)
    return re.sub(r",\s*([,.?!])(?!\.)", r"\1", t)


# SARAH-VOICE lesson 8 (Teacher #12, Ray: "mumbling, bumbling"): 9.5-10.6 little pauses per 100 words on Ray's calls
# #21 / #22 vs real people's ~6. v4 pauses at nearly every comma and ellipsis; real people pause (>= 0.15 s) at fewer
# than 1 comma in 5 (AIxBlock calls). The commas that make it bumble are around a filler ('So, um, who ...' = two
# pauses for one 'um') and after a sentence-opening marker ('Yeah, so, basically, ...'); a hesitation '...' mid-
# sentence is a long stop. Lists, names, numbers and addresses keep theirs.
_FILLER = r"(?:um+|uh+|erm+|er)"
_MARKER = r"(?:so|and|but|well|yeah|yep|okay|ok|right|oh|ah|now|then|basically|honestly|actually|look|anyway)"
_COMMA_FILLER = re.compile(r"(?i),?\s*\b(" + _FILLER + r")\b(?:,|\.\.\.|\u2026)?(?=\s+[a-z])")
_REACT = (r"(?:fair (?:point|enough|question)|(?:that )?makes sense|okay|ok|sure|thanks|thank you|no worries|"
          r"no problem|of course|got it|brilliant|lovely|great|perfect|right|absolutely|cheers|alright|all right|"
          r"mm|ah|oh|yeah|sorry)")
_LEAD_REACT = re.compile(r"(?i)(^|(?<=[.!?]\s)|(?<=\]\s))(" + _REACT + r"(?:,? " + _REACT + r")?),\s+(?=[a-z]|I\b|I')")
_LEAD_MARKER = re.compile(r"(?i)(^|(?<=[.!?]\s)|(?<=\]\s))((?:" + _MARKER + r"\s*,\s*)+)(?=[A-Za-z])")
_MID_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|\u2026)\s+(?=[a-z])")


def light_pauses(text: str) -> str:
    """Fewer little pauses, the words unchanged: 'So, um, who looks after it?' -> 'So um who looks after it?',
    a short reaction runs into its sentence ('Fair point, I'll be quicker.' -> 'Fair point I'll be quicker.'),
    'Yeah, so, basically, we do ...' -> 'Yeah so basically we do ...', 'we, um... do' -> 'we um do', a mid-sentence
    '...' -> ','. 'No, ...', 'Yes, I am.' and every list / name / number comma are left alone."""
    t = _COMMA_FILLER.sub(lambda m: " " + m.group(1), text)
    t = _LEAD_MARKER.sub(lambda m: m.group(1) + re.sub(r"\s*,\s*", " ", m.group(2)), t)
    t = _LEAD_REACT.sub(lambda m: m.group(1) + m.group(2).replace(",", "") + " ", t)   # 'Fair point I'll ...' 
    t = _MID_ELLIPSIS.sub(", ", t)
    return re.sub(r"^\s+|(?<=[.!?\]])\s{2,}", lambda m: "" if m.start() == 0 else " ", t)


def pause_cues(text: str) -> tuple[int, int]:
    """(pause cues the voice is given - commas, ellipses, dashes, semicolons, colons inside a sentence - , words)."""
    t = _TAG.sub(" ", str(text or ""))
    return (len(re.findall(r",|\.\.\.|\u2026|\s[-\u2013\u2014]\s|;|:", t)), len(re.findall(r"[A-Za-z0-9']+", t)))


def speak_addresses(text: str) -> str:
    """Emails, web addresses and postcodes as a person reads them out (only the voice gets this)."""
    t = _EMAIL.sub(_email_spoken, text)
    t = _SAID_EMAIL.sub(lambda m: f"{m.group(1)} at {m.group(2)}, dot {m.group(3)}", t)
    t = _WEB.sub(_web_spoken, t)
    return _POSTCODE.sub(_postcode_spoken, t)


# SARAH-VOICE lesson 4: 'Const-fix' (the hyphen) came out of Grace as 'Constevix' / 'Constafix' - a vowel at the
# hyphen - in 7 of 7 robot-call openings; Piper's 'Const Fix' (LOOPBACK6) was heard right 258 of 316 times. Two plain
# words, behind limits voice.brand_respell (robot | true | false).
BRAND_TWO_WORDS = "Const Fix"


def lesson_on(cfg: dict | None, key: str, default="robot") -> bool:
    """limits voice.<key> for the voice built for this call: true (every call) | 'robot' (robot calls - cfg
    robot_call, loopback.call_cfg - and Ray's own test phone - cfg robot_or_test, agent.on_call; never a firm yet,
    TESTPHONE-SWITCHES) | false."""
    c = cfg or {}
    v = c.get(key, default)
    mode = "true" if v is True else "false" if v is False else str(v).strip().lower()
    return mode in ("true", "on", "yes", "1") or (mode == "robot" and bool(c.get("robot_call") or
                                                                           c.get("robot_or_test")))


def brand_said(cfg: dict | None) -> str | None:
    """How this call's voice says ConstFix: BRAND_TWO_WORDS where limits voice.brand_respell is on (lesson_on:
    true, or 'robot' - the default - on robot calls and Ray's own test phone); None = the usual respelling."""
    return BRAND_TWO_WORDS if lesson_on(cfg, "brand_respell") else None


def speak_text(text: str, skip: tuple = (), brand: str | None = None, light: bool = False) -> str:
    """The words as Sarah should SAY them (only the voice gets this; meaning never changes):
    '31st' -> 'thirty-first', '£120 + VAT' -> 'a hundred and twenty pounds plus VAT', '020 3290 8568' -> 'oh-two-oh,
    three-two-nine-oh, eight-five-six-eight', 'ConstFix' -> 'Const-fix', '24/7' -> 'twenty-four seven', '9:30' -> 'nine
    thirty', '9.30am' -> 'nine thirty a.m.', 'Mon 21 Dec' -> 'Monday the twenty-first of December', '21/12/2026' ->
    'the twenty-first of December, twenty twenty-six', '&' -> 'and', ' - ' -> ', ' (a breath, not a hyphen read out).
    skip: words the ElevenLabs pronunciation dictionary already says (pronounce.COVERED, while it's attached)."""
    t = str(text or "")
    if not t.strip():
        return t
    t = speak_addresses(t)                               # SARAH-VOICE: before the brand, so no 'Const dash fix'
    t = _BRAND.sub("ConstFix", t)                        # one spelling, so the respelling / the dictionary meets it
    if brand:                                            # SARAH-VOICE: said as two words (the dictionary, if any,
        t = re.sub(r"\bConstFix\b", brand, t, flags=re.IGNORECASE)   # no longer meets it)
    elif "ConstFix" not in skip:
        t = re.sub(r"\bConstFix\b", "Const-fix", t, flags=re.IGNORECASE)
    for w, a in _aliases(skip):                          # SARAH-VOICE: 'CHAS' -> 'Chaz' where no dictionary says it
        t = re.sub(r"\b" + re.escape(w) + r"\b", a, t)
    t = re.sub(r"\bLtd\b", "Limited", t)
    t = re.sub(r"\bLimited\.(?=\s+[a-z])", "Limited", t)
    t = re.sub(r"\b24\s?/\s?7\b", "twenty-four seven", t)
    t = _PHONE.sub(_phone_spoken, t)
    t = _MONEY.sub(_money_spoken, t)
    t = re.sub(r"\s*\+\s*VAT\b", " plus VAT", t)
    t = _DATE_NUM.sub(_date_num, t)
    t = _DATE_DM.sub(_date_dm, t)
    t = _ORDINAL.sub(lambda m: ordinal_words(int(m.group(1))), t)
    t = _AMPM.sub(_ampm_spoken, t)
    t = _TIME.sub(_time_spoken, t)
    t = re.sub(r"\be\.g\.", "for example", t, flags=re.IGNORECASE)
    t = re.sub(r"\bi\.e\.", "that is", t, flags=re.IGNORECASE)
    t = re.sub(r"\bapprox\.?(?=\s)", "approximately", t, flags=re.IGNORECASE)
    t = re.sub(r"\bw/c\b", "week commencing", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(\d+)\s?hrs?\b(\.(?=\s+[a-z]))?", lambda m: m.group(1) + (" hour" if m.group(1) == "1" else " hours"), t)
    t = re.sub(r"\b(\d+)\s?mins?\b(\.(?=\s+[a-z]))?", lambda m: m.group(1) + (" minute" if m.group(1) == "1" else " minutes"), t)
    t = re.sub(r"\s&\s", " and ", t)
    t = re.sub(r"\s+[-\u2013\u2014]\s+", ", ", t)
    t = list_tune(t)                                     # SARAH-VOICE: lists said, not read off a page
    if light:                                            # SARAH-VOICE lesson 8: fewer little pauses (voice.light_pauses)
        t = light_pauses(t)
    t = question_tune(t)                                 # SARAH-VOICE: a question ends with '?' so the tune rises
    return re.sub(r"[ \t]{2,}", " ", t)
# lead 16 Dec (Ray's test calls): the built-in Piper voice may sound robotic. A natural British voice from a hosted
# text-to-speech service is used when Ray has saved its key on the Settings page (he signs up himself); the first key
# present wins, in this order, unless limits voice.tts_provider names one ('piper' = never a hosted one). Only Sarah's
# words go to the service - the caller's audio stays on the server (faster-whisper). Voice ids: limits voice.*_voice.
TTS_KEYS = (("cartesia", "CARTESIA_API_KEY"), ("elevenlabs", "ELEVENLABS_API_KEY"), ("deepgram", "DEEPGRAM_API_KEY"))


def tts_choice(cfg: dict | None, env=None) -> dict:
    """{'provider', 'voice', 'key_env'}: the hosted voice whose key is saved, else Piper (no key needed)."""
    import os
    c, env = settings(cfg), (os.environ if env is None else env)
    want = str(c.get("tts_provider") or "auto").lower()
    if want != "piper":
        for name, key in TTS_KEYS:
            if want in ("auto", name) and str(env.get(key) or "").strip():
                return {"provider": name, "voice": str(c[f"{name}_voice"]), "key_env": key}
    return {"provider": "piper", "voice": str(c["tts_voice"]), "key_env": None}
FILLERS = ("Right.", "Okay.", "Mm, okay.", "I see.", "Right, okay.")
BACKCHANNELS = ("Mm.", "Yeah.", "Right.", "Mm-hm.")
_END = re.compile(r"(?<=[.!?])[\"')\]]?\s+")


def settings(cfg: dict | None) -> dict:
    c = dict(DEFAULTS)
    for k in DEFAULTS:
        if cfg and cfg.get(k) not in (None, ""):
            c[k] = cfg[k]
    return c


def pipeline_settings(cfg: dict | None) -> dict:
    """What the SIP agent's Pipecat pipeline is built with. Barge-in: allow_interruptions + a VAD that notices the
    caller within vad_start_s (<= 0.2 s) -> the bot's speech is cut within ~300 ms; vad_stop_s: how long a pause ends
    the caller's turn (HUMAN-A 17 Dec: 0.7 s, kept to 0.5-1.0 - 0.35 s cut callers off mid-sentence and Sarah answered
    half a thought; much longer feels slow)."""
    c = settings(cfg)
    return {"allow_interruptions": True, "vad_start_s": min(float(c["vad_start_s"]), 0.2),
            "vad_stop_s": min(max(float(c["vad_stop_s"]), 0.5), 1.0), "stt_model": str(c["stt_model"]), "stt_beam_size": 1,
            "tts_voice": str(c["tts_voice"]), "backchannels": bool(c["backchannels"])}


def turn_settings(cfg: dict | None) -> dict:
    """SMART-TURN 17 Dec: how the end of the caller's turn is decided. detector 'smart' | 'vad'; vad_stop_s: the short
    pause after which Smart Turn is asked (0.15-0.5 s); cap_s: the most silence a turn ever waits (0.8-2.0 s)."""
    c = settings(cfg)
    det = str(c.get("turn_detector") or "vad").strip().lower()
    try:
        stop = min(max(float(c.get("smart_vad_stop_s") or 0.25), 0.15), 0.5)
    except (TypeError, ValueError):
        stop = 0.25
    try:
        cap = min(max(float(c.get("turn_cap_s") or 1.5), 0.8), 2.0)
    except (TypeError, ValueError):
        cap = 1.5
    cap = max(cap, stop + 0.3)
    try:                                                 # LATENCY: 0 = off; else within [the pause + 0.1 s, the cap]
        short = float(c.get("short_answer_s") if c.get("short_answer_s") not in (None, "") else 0.6)
    except (TypeError, ValueError):
        short = 0.6
    short = 0.0 if short <= 0 else min(max(short, stop + 0.1, 0.3), cap)
    try:                                                 # LATENCY: no words to go by (whisper) - a short voice after
        nowords = float(c.get("short_nowords_s") if c.get("short_nowords_s") not in (None, "") else 0.9)
        voice = float(c.get("short_voice_s") if c.get("short_voice_s") not in (None, "") else 0.8)
    except (TypeError, ValueError):                      # her question ends the turn after short_nowords_s
        nowords, voice = 0.9, 0.8
    nowords = 0.0 if nowords <= 0 else min(max(nowords, stop + 0.1, 0.3), cap)
    try:                                                 # SARAH-TIMING: their greeting before the opening ('Hello?')
        greet = float(c.get("greet_pause_s") if c.get("greet_pause_s") not in (None, "") else 0.5)
        greet_voice = float(c.get("greet_voice_s") if c.get("greet_voice_s") not in (None, "") else 2.0)
    except (TypeError, ValueError):                      # is over after greet_pause_s of silence (0 = off: the
        greet, greet_voice = 0.5, 2.0                    # usual rules, up to the cap)
    greet = 0.0 if greet <= 0 else min(max(greet, stop + 0.1, 0.3), cap)
    return {"detector": det if det in ("smart", "vad") else "vad", "vad_stop_s": stop, "cap_s": cap,
            "short_answer_s": short, "short_nowords_s": nowords, "short_voice_s": min(max(voice, 0.2), 2.0),
            "greet_pause_s": greet, "greet_voice_s": min(max(greet_voice, 0.5), 4.0)}


# LATENCY 17 Dec: a whole short answer - 'Yes.', 'Not really.', 'Yeah, go on.', 'No, not at the moment.' - is a finished
# turn after short_answer_s of silence even when Smart Turn hears it as unfinished (it waited the full turn_cap_s for
# 'Yes.' on the bench). Only these words, at most 6 of them; anything else ('Yes, but', 'Well', 'So the') waits as before.
_SHORT_ANSWER = re.compile(
    r"(?i)^\W*(?:(?:yes|yeah|yep|yup|yes please|no|nope|nah|not really|not at the moment|not right now|not now|"
    r"not at all|sure|okay|ok|alright|all right|fine|go on|go ahead|carry on|that's right|that's me|speaking|"
    r"correct|right|of course|definitely|absolutely|we do|we don't|i do|i don't|we have|we haven't|it is|it's not|"
    r"no thanks|no thank you|thanks|thank you|cheers|i think so|i don't think so|not sure|i'm not sure|"
    r"hello|hi|sorry|pardon)\W*){1,3}$")


# BYE-TURN 17 Dec (CALL-TEST bench 'goodbye': after 'No thanks, we're not interested. Bye.' Smart Turn held the turn
# ~1.5 s before the words were even transcribed - ~3 s to her goodbye on whisper): words that end the call - a goodbye
# at the end of what they said, or any opt-out (script.wants_out) - end the caller's turn at once, never held
_FAREWELL = re.compile(r"(?i)\b(?:bye(?:[- ]?bye)?(?: now| then)?|good ?bye|cheerio|ta[- ]?ra|see (?:you|ya)(?: later)?|"
                       r"take care|have a (?:good|nice|lovely) (?:day|one|afternoon|evening))\W*$")


def farewell(text: str | None) -> bool:
    """The caller's words end the call: they end with a goodbye, or say they want out ('not interested', 'take me
    off', 'don't call again', 'no thanks')."""
    t = " ".join(str(text or "").split())
    if not t:
        return False
    if _FAREWELL.search(t):
        return True
    from . import script                                 # (script imports this module)
    return script.wants_out(t)


def short_answer(text: str | None) -> bool:
    t = " ".join(str(text or "").split())
    return bool(t) and len(t.split()) <= 6 and bool(_SHORT_ANSWER.match(t))


# HUMAN-B 17 Dec: never cut a sentence after an abbreviation ('9 a.m. tomorrow', 'e.g. a lock') or before a
# lowercase word: the voice gets whole sentences, so the pitch falls at the end and a question rises (Ray's benchmark)
_ABBREV = {"a.m", "p.m", "am", "pm", "e.g", "i.e", "etc", "approx", "mr", "mrs", "ms", "dr", "st", "no", "vs", "ltd",
           "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "mon", "tue", "tues",
           "wed", "thu", "thur", "thurs", "fri", "sat", "sun", "w/c", "ref", "tel", "inc", "co"}


def split_sentences(buf: str) -> tuple[list[str], str]:
    """(the whole sentences in buf, what is left over). '[END]' stays with its sentence for the caller to strip.
    Splits only at a real sentence end (. ! ?), never at a comma, after an abbreviation or before a lowercase word."""
    done, start = [], 0
    for m in _END.finditer(buf):
        word = buf[start:m.start()].rsplit(None, 1)[-1] if buf[start:m.start()].strip() else ""
        word = word.rstrip("\"')]").lower()
        nxt = buf[m.end():m.end() + 1]
        if word.endswith(".") and word[:-1].lstrip("(\"'") in _ABBREV or nxt.islower():
            continue
        piece = buf[start:m.start()].strip()
        if piece:
            done.append(piece)
        start = m.end()
    if not done and start == 0:
        return [], buf
    return done, buf[start:]


# ---------------------------------------------------------------- emotion (Ray 17 Dec 10:33: 'our sarah should have
# emotions'). Eleven v4 Turbo follows inline audio tags ('[warmly] Oh, lovely.'), each colouring the next ~4-5 words;
# Flash reads them out loud, so on any other model every tag is removed before the voice. Only this allowlist is ever
# spoken; never next to a number, price or email address; at most one a sentence and two a turn; never in the
# transcript, never what check_reply sees, never on Ray's fixed lines. limits voice.emotion_tags narrows the list
# (a tag that sounds wrong on a test call is taken out there, no code change); voice.emotion: false turns tags off.
EMOTION_TAGS = ("[warmly]", "[cheerfully]", "[laughs softly]", "[chuckles]", "[sympathetic]", "[apologetically]",
                "[curious]", "[relieved]", "[thoughtful]")
TAGS_PER_TURN = 2
_TAG = re.compile(r"\[(?!END\])([^\[\]]{0,40})\]")
_FACT = re.compile(r"\d|£|@|\bdot\b|\bpounds?\b", re.IGNORECASE)


def model_takes_tags(model: str | None) -> bool:
    """Eleven v4 / v4 Turbo (and v3) follow audio tags; Flash, Turbo v2.5, Multilingual v2 read them out."""
    return str(model or "").strip().lower().startswith(("eleven_v4", "eleven_v3"))


def emotion_tags(cfg: dict | None = None) -> tuple:
    """The tags this deployment speaks: EMOTION_TAGS, narrowed by limits voice.emotion_tags, none if voice.emotion
    is false. Never anything outside EMOTION_TAGS."""
    c = dict(cfg or {})
    if c.get("emotion") is False or str(c.get("emotion", "")).lower() in ("false", "off", "0"):
        return ()
    want = c.get("emotion_tags")
    if not want:
        return EMOTION_TAGS
    norm = {"[" + " ".join(str(w).strip("[] ").lower().split()) + "]" for w in want}
    return tuple(t for t in EMOTION_TAGS if t in norm)


def _allowed(tag: str, allow=EMOTION_TAGS) -> str | None:
    t = "[" + " ".join(tag.lower().split()) + "]"
    return t if t in allow else None


def strip_tags(text: str | None) -> str:
    """Every [tag] gone ('[END]' stays for the session), and any stray bracket; spacing tidied."""
    t = _TAG.sub(" ", str(text or ""))
    if "[" in t or "]" in t:
        t = t.replace("[END]", "\x00").replace("[", " ").replace("]", " ").replace("\x00", "[END]")
    return re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split()))


def take_tag(sentence: str, allow=EMOTION_TAGS) -> tuple[str | None, str]:
    """('[warmly]', the sentence without any tag): the first allowlisted tag of a model sentence, for the voice only;
    the bare sentence is what check_reply, the transcript and the rest of the call see."""
    tag = next((a for a in (_allowed(m.group(1), allow) for m in _TAG.finditer(sentence or "")) if a), None)
    return tag, strip_tags(sentence)


def tagged(sentences):
    """(tag, bare sentence) for each model sentence (session.hear_stream)."""
    for snt in sentences:
        yield take_tag(snt)


def with_tag(tag: str | None, words: str) -> str:
    """The checked words with their tag in front, for the voice (no tag next to a number / price / email)."""
    return f"{tag} {words}" if tag and words and not _FACT.search(words) else words


def voice_tags(text: str, can_tag: bool, budget: list | None = None, allow=EMOTION_TAGS) -> tuple[str, int, int]:
    """(text for the voice, tags kept, tags dropped). Not can_tag (Flash...): every tag removed. Else: allowlisted
    tags only, at most one a sentence, none in a sentence with a number / price / email, and only while the turn's
    budget ([n left]) lasts."""
    text = str(text or "")
    if "[" not in text and "]" not in text:
        return text, 0, 0
    found = len(_TAG.findall(text)) or 1
    if not can_tag or not allow:
        return strip_tags(text), 0, found
    out, kept = [], 0
    done, rest = split_sentences(text + " ")
    for snt in [*done, rest.strip()]:
        if not snt:
            continue
        tag, bare = take_tag(snt, allow)
        if tag and not _FACT.search(bare) and (budget is None or budget[0] > 0):
            if budget is not None:
                budget[0] -= 1
            kept += 1
            bare = f"{tag} {bare}"
        out.append(bare)
    return " ".join(out), kept, max(0, found - kept)


ACK_TAGGED = {"Mm, okay.": "[warmly]", "Okay.": "[warmly]"}          # SARAH-ACKS 7/: 'Okay.' (was 'Got it.')


def ack_tts_text(text: str, model: str | None, cfg: dict | None = None) -> str:
    """What an acknowledgement clip is made from: 'Mm, okay.' / 'Okay.' warmly on a tag model, else as written."""
    tag = ACK_TAGGED.get(text)
    return f"{tag} {text}" if tag and model_takes_tags(model) and tag in emotion_tags(cfg) else text


REACTION_JOIN_S = 0.3                                    # a reaction waits this long for the sentence after it


def is_reaction(text: str) -> bool:
    """A short reaction said before the answer ('Right.', 'Got it. Um,', 'Mm, okay.'): up to 4 words. It goes to the
    voice together with the first sentence when that is ready within REACTION_JOIN_S, so it is said in one breath."""
    t = str(text or "").strip()
    return bool(t) and len(t.split()) <= 4 and not t.endswith("?")


class FillerPolicy:
    """An occasional neutral acknowledgement before a model reply - masks the model's thinking time."""

    def __init__(self, rate: float = 0.25, rng: random.Random | None = None):
        self.rate = max(0.0, min(float(rate or 0), 0.5))
        self.rng = rng or random.Random()
        self.last_turn: int | None = None

    def pick(self, turn: int) -> str | None:
        if self.rate <= 0 or turn <= 1 or (self.last_turn is not None and turn - self.last_turn < 2):
            return None
        if self.rng.random() >= self.rate:
            return None
        self.last_turn = turn
        return self.rng.choice(FILLERS)


class Backchannel:
    """'Mm.' / 'Yeah.' while the caller has been talking for after_s, at most every every_s."""

    def __init__(self, clock=time.monotonic, after_s: float = 4.0, every_s: float = 6.0,
                 rng: random.Random | None = None, on: bool = True):
        self.clock, self.after_s, self.every_s, self.on = clock, after_s, every_s, on
        self.rng = rng or random.Random()
        self.started: float | None = None
        self.last: float | None = None
        self.count = 0

    def caller_started(self) -> None:
        if self.started is None:
            self.started = self.clock()

    def caller_stopped(self) -> None:
        self.started = None

    def due(self) -> str | None:
        if not self.on or self.started is None:
            return None
        now = self.clock()
        if now - self.started < self.after_s or (self.last is not None and now - self.last < self.every_s):
            return None
        self.last = now
        self.count += 1
        return self.rng.choice(BACKCHANNELS)


class Latency:
    """Per-turn timings in ms: heard (the caller's words reached us) -> first words ready; and, on the SIP line,
    caller stopped -> first audio out. Summarised in voice_calls.metrics; never audio, never words."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.turns: list[dict] = []
        self._cur: dict | None = None

    def stopped(self) -> None:
        self._cur = {"stopped": self.clock()}

    def heard(self) -> None:
        if self._cur is None:
            self._cur = {}
        self._cur["heard"] = self.clock()

    def first_words(self) -> None:
        if self._cur is not None and "words" not in self._cur:
            self._cur["words"] = self.clock()

    def first_audio(self) -> None:
        c = self._cur
        if c is None or "words" not in c:
            return
        c["audio"] = self.clock()
        self._done()

    def turn_done(self) -> None:
        """Twilio: their side does speech; our part ends when the first words are sent."""
        if self._cur is not None and "words" in self._cur:
            self._done()

    def _done(self) -> None:
        c, out = self._cur or {}, {}
        if "heard" in c and "words" in c:
            out["reply_ms"] = round((c["words"] - c["heard"]) * 1000)
        if "stopped" in c and "audio" in c:
            out["first_audio_ms"] = round((c["audio"] - c["stopped"]) * 1000)
        if "stopped" in c and "heard" in c:
            out["stt_ms"] = round((c["heard"] - c["stopped"]) * 1000)
        if out:
            self.turns.append(out)
        self._cur = None

    def summary(self, target_ms: int = 800) -> dict:
        def stats(key):
            v = sorted(t[key] for t in self.turns if key in t)
            if not v:
                return {}
            return {f"{key}_median": v[len(v) // 2], f"{key}_max": v[-1],
                    **({f"{key}_over_target": sum(1 for x in v if x > target_ms)} if key == "first_audio_ms" else {})}
        return {"latency_turns": len(self.turns), **stats("reply_ms"), **stats("first_audio_ms"), **stats("stt_ms")}
